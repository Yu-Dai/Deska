"""任務協調：送出問題、追蹤每段對話的進度、在完成時通知殼層。

一段對話對應 Agent 服務的一個 session。對話的內容以服務端的事件紀錄為準，
這裡只保留介面需要的即時狀態（是否執行中、尚未完成的草稿文字、有沒有未讀）。
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
import time
import urllib.error
from dataclasses import dataclass, field
from typing import Any, Callable

from . import paths
from .client import AgentClient, ApiError
from . import service as service_module
from .service import AgentService, ServiceError
from .settings import Settings

STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_STOPPED = "stopped"
log = logging.getLogger("deska")
RECONNECT_DELAY_SECONDS = 1.0
STOP_GRACE_SECONDS = 8.0   # 按了停止回答後，等問答服務自己停下來多久；超過就強制結束它
PREVIEW_CHARS = 140
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
# 模型沒回應或回應中斷時的重試只在這一層（服務那邊不重試），兩層都重試會讓等待時間相乘。
ERROR_RESUMES = 2
_MARKDOWN_NOISE = re.compile(r"```.*?```|[#*_`>|]|\[\[|\]\]", re.DOTALL)
_REASON_TEXT = {
    "max_steps": "步數達到上限，還沒做完。可以在對話中請它繼續",
    "timeout": "執行時間達到上限，還沒做完。可以在對話中請它繼續",
    "token_budget": "用量達到上限，還沒做完。可以在對話中請它繼續",
    "interrupted": "已中斷",
    "error": "執行時發生錯誤",
}


@dataclass
class Task:
    session_id: str
    title: str
    status: str = STATUS_RUNNING
    draft: str = ""
    last_text: str = ""
    error: str = ""
    unread: bool = False
    last_seq: int = 0
    error_resumes: int = 0
    stop_feed: threading.Event = field(default_factory=threading.Event)

    def summary(self) -> dict[str, Any]:
        return {
            "sessionId": self.session_id, "title": self.title, "status": self.status,
            "unread": self.unread, "error": self.error,
        }


def preview_of(text: str) -> str:
    plain = " ".join(_MARKDOWN_NOISE.sub(" ", text).split())
    return plain if len(plain) <= PREVIEW_CHARS else plain[:PREVIEW_CHARS] + "…"


class Coordinator:
    def __init__(self, service: AgentService, get_settings: Callable[[], Settings],
                 make_env: Callable[[Settings, str], dict[str, str]] | None = None) -> None:
        self._service = service
        self._get_settings = get_settings
        # 問答以外的服務（筆記助理）用自己的環境變數：給設定與這次的 token，回傳整組環境變數。
        self._make_env = make_env
        self._tasks: dict[str, Task] = {}
        self._lock = threading.RLock()
        # 以下回呼由殼層指定。都在背景執行緒被呼叫，接收端要自己處理執行緒切換。
        self.on_event: Callable[[str, dict[str, Any]], None] = lambda session_id, event: None
        self.on_activity: Callable[[int], None] = lambda running: None
        self.on_finished: Callable[[Task, str], None] = lambda task, message: None

    # ---- 服務 ----

    def client(self) -> AgentClient:
        """取得用戶端；服務沒在跑就先啟動。起不來時丟出 ServiceError。"""
        if not self._service.running:
            self._start()
        assert self._service.url is not None
        return AgentClient(self._service.url, self._service.token)

    def _start(self) -> None:
        settings = self._get_settings()
        self._service.start(settings, self._make_env(settings, service_module.new_token()) if self._make_env else None)

    def restart_service(self) -> None:
        """設定或知識庫掛載改變後呼叫。執行到一半的對話在重啟後接著做，不會遺失。"""
        with self._lock:
            running = [task for task in self._tasks.values() if task.status == STATUS_RUNNING]
        self._start()
        client = self.client()
        for task in running:
            try:
                client.resume(task.session_id)
            except ApiError as err:
                if err.code != "nothing_to_resume":
                    self._finish(task, STATUS_FAILED, f"重新啟動後無法接續這段對話：{err}")

    def stop(self) -> None:
        with self._lock:
            for task in self._tasks.values():
                task.stop_feed.set()
        self._service.stop()

    # ---- 送出與查詢 ----

    def submit(self, text: str, images: list[dict] | None = None, files: list[dict] | None = None, session_id: str | None = None,
               scope: list[str] | None = None) -> str:
        client = self.client()
        resume_from = 0
        if session_id:
            with self._lock:
                known = session_id in self._tasks
            if not known:
                # 從歷史紀錄打開的舊對話（Deska 重啟後就不在記憶裡了）：先記下它目前到第幾筆事件，之後只跟新的。
                # 不這樣做的話會從頭重播，一讀到上一輪的「結束」就以為這一輪結束而停止追蹤，畫面永遠停在等待。
                resume_from = max((event.get("seq", 0) for event in client.history(session_id)["events"]), default=0)
            described = client.send_message(session_id, text, images, files, scope)
        else:
            described = client.create_session(text, images, files, scope)
        with self._lock:
            task = self._tasks.get(described["id"])
            if task is None:
                task = Task(session_id=described["id"], title=described.get("title") or text[:60], last_seq=resume_from)
                self._tasks[task.session_id] = task
            else:
                task.stop_feed.set()
                task.stop_feed = threading.Event()
            task.status, task.draft, task.error, task.unread = STATUS_RUNNING, "", "", False
            task.error_resumes = 0
        threading.Thread(target=self._follow, args=(task, task.stop_feed), name=f"deska-feed-{task.session_id}", daemon=True).start()
        self._notify_activity()
        return task.session_id

    def interrupt(self, session_id: str) -> bool:
        return self.client().interrupt(session_id)

    def stop_answer(self, session_id: str, grace: float = STOP_GRACE_SECONDS) -> dict[str, Any]:
        """使用者按了停止回答。先請問答服務停；grace 秒內沒有停下來，就結束它的行程再重新啟動（forced）。

        強制的那條路正常不該走到：走到時把當下的狀況記進紀錄檔，那是查「為什麼停不下來」唯一的線索。
        回傳 {"stopped": 有沒有停下來, "forced": 是不是用強制的, "message": 要給使用者看的說明}。"""
        asked: Any = False
        try:
            asked = self.interrupt(session_id)
        except (ServiceError, ApiError, OSError) as err:
            asked = f"錯誤：{err}"
        task = self.task(session_id)
        deadline = time.monotonic() + grace
        while task is not None and task.status == STATUS_RUNNING and time.monotonic() < deadline:
            time.sleep(0.1)
        if task is None or task.status != STATUS_RUNNING:
            return {"stopped": True, "forced": False, "message": ""}
        try:
            described: Any = self.client().get_session(session_id)
            described = {key: described.get(key) for key in ("status", "canResume", "lastTurnEnd")}
        except (ServiceError, ApiError, OSError) as err:
            described = f"讀不到：{err}"
        log.warning("停止回答沒有生效，改用強制的：對話 %s；停止要求的回覆 %s；%.0f 秒後仍在進行；服務看到的狀態 %s；最後收到的事件序號 %d；草稿 %d 字",
                    session_id, asked, grace, described, task.last_seq, len(task.draft))
        self._finish(task, STATUS_STOPPED, _REASON_TEXT["interrupted"])   # 先標成已停止：重啟時才不會被當成要接續的
        self.restart_service()
        # 行程是被結束的，紀錄裡那一輪沒有結尾；請新的服務補上，重新讀取這段對話時才會是「已停止」
        self.interrupt(session_id)
        # 沒有人在跟這段對話的事件了，補上的結尾不會被讀到；記下現在到第幾筆，下一個問題才不會把它當成自己那一輪的結束
        task.last_seq = max((event.get("seq", 0) for event in self.client().history(session_id)["events"]), default=task.last_seq)
        return {"stopped": True, "forced": True,
                "message": "問答服務沒有回應停止的要求，已經強制重新啟動它，這段對話停在目前的地方。這不是正常情況，方便的話請到設定頁「關於與支援」匯出診斷資料。"}

    def delete_session(self, session_id: str) -> tuple[bool, str]:
        """刪除一段對話的紀錄（訊息、附圖、暫存的查詢結果）。正在回答的對話要先停止。"""
        if not _SESSION_ID.match(session_id):
            return False, "對話編號不正確"
        with self._lock:
            task = self._tasks.get(session_id)
            if task is not None and task.status == STATUS_RUNNING:
                return False, "這段對話正在回答中，請先按「停止回答」再刪除"
        # 只刪對話資料夾底下、名稱就是這個編號的那一個資料夾。
        folder = (paths.sessions_dir() / session_id).resolve()
        if folder.parent != paths.sessions_dir().resolve() or not folder.is_dir():
            return False, "找不到這段對話，可能已經刪除"
        try:
            shutil.rmtree(folder)
        except OSError as err:
            return False, f"刪除失敗：{err}"
        with self._lock:
            removed = self._tasks.pop(session_id, None)
        if removed is not None:
            removed.stop_feed.set()
        return True, ""

    def running_count(self) -> int:
        with self._lock:
            return sum(1 for task in self._tasks.values() if task.status == STATUS_RUNNING)

    def task(self, session_id: str) -> Task | None:
        with self._lock:
            return self._tasks.get(session_id)

    def mark_read(self, session_id: str) -> None:
        with self._lock:
            task = self._tasks.get(session_id)
            if task:
                task.unread = False

    def latest_session_id(self) -> str | None:
        """呼吸圖示與系統匣「開啟最近的對話」用：優先選有未讀的，其次是最後建立的。"""
        with self._lock:
            tasks = list(self._tasks.values())
        if not tasks:
            return None
        unread = [task for task in tasks if task.unread]
        return (unread or tasks)[-1].session_id

    def sessions(self) -> list[dict[str, Any]]:
        """歷史清單：服務端的全部 session，加上這次執行期間的未讀與狀態。"""
        listed = self.client().list_sessions()
        with self._lock:
            for item in listed:
                task = self._tasks.get(item["id"])
                item["unread"] = bool(task and task.unread)
                if task and task.status == STATUS_RUNNING:
                    item["status"] = "running"
        return listed

    def snapshot(self, session_id: str) -> dict[str, Any]:
        """打開聊天面板時用：已記錄的事件，加上還在產生中的草稿文字。"""
        client = self.client()
        history = client.history(session_id)
        task = self.task(session_id)
        return {
            "session": history["session"],
            "events": history["events"],
            "draft": task.draft if task else "",
            "imageBase": f"{client.url}/sessions/{session_id}/images/",
            "imageToken": client.token,
        }

    # ---- 事件 ----

    def _follow(self, task: Task, stop: threading.Event) -> None:
        """跟著一段對話的事件流直到這一輪結束。連線斷了（例如服務重啟）就重連，從上次的序號接續。"""
        while not stop.is_set() and task.status == STATUS_RUNNING:
            try:
                for event in self.client().stream_events(task.session_id, after=task.last_seq):
                    if stop.is_set():
                        return
                    self._handle(task, event)
                    if task.status != STATUS_RUNNING:
                        return
            except (ServiceError, ApiError, urllib.error.URLError, OSError, ValueError):
                pass
            if not stop.is_set() and task.status == STATUS_RUNNING:
                time.sleep(RECONNECT_DELAY_SECONDS)

    def _handle(self, task: Task, event: dict[str, Any]) -> None:
        kind = event.get("type")
        seq = event.get("seq")
        if isinstance(seq, int):
            if seq <= task.last_seq:
                return
            task.last_seq = seq
        if kind == "text.delta":
            task.draft += event.get("text", "")
        elif kind == "assistant.message":
            task.draft = ""
            if event.get("text"):
                task.last_text = event["text"]
        elif kind == "error":
            task.error = event.get("message", "")
        elif kind == "tool.approval_requested":
            # 問答服務不提供會改動東西的工具；萬一出現核准請求，一律拒絕，不讓對話卡住。
            try:
                self.client().decide(task.session_id, event["callId"], "deny")
            except (ApiError, ServiceError, OSError, KeyError):
                pass
        self.on_event(task.session_id, event)
        if kind == "turn.finished":
            reason = event.get("reason", "done")
            if reason == "error" and task.error_resumes < ERROR_RESUMES:
                # 模型回應到一半中斷：接續同一段對話再試一次，使用者不用自己重問。
                task.error_resumes += 1
                try:
                    self.client().resume(task.session_id)
                    task.error = ""
                    return
                except (ApiError, ServiceError, OSError):
                    pass
            if reason == "done":
                self._finish(task, STATUS_DONE, preview_of(task.last_text) or "已完成")
            elif reason == "interrupted":
                self._finish(task, STATUS_STOPPED, _REASON_TEXT[reason])
            else:
                detail = f"：{task.error}" if reason == "error" and task.error else ""
                self._finish(task, STATUS_FAILED, _REASON_TEXT.get(reason, reason) + detail)

    def _finish(self, task: Task, status: str, message: str) -> None:
        task.status = status
        task.draft = ""
        task.unread = True
        self._notify_activity()
        self.on_finished(task, message)

    def _notify_activity(self) -> None:
        self.on_activity(self.running_count())
