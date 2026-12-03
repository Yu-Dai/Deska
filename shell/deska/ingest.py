"""「加入我的知識庫」的背景流程：轉檔 → 在獨立的 git worktree 入庫 → 等使用者確認後合併。

整個流程不碰知識庫的主工作區（問答正在讀的那一份），直到使用者按下合併。
合併只做快轉（fast-forward）；主工作區在這段期間被別的方式改過時不會硬合，改請使用者決定。

分工照 wiki-maintain skill：派工者是這裡的程式（只排順序、派工、收回報），
作者與檢查者各是入庫服務上一段全新的對話。同一個知識庫一次只處理一份來源（llm-wiki 的規則：後處理的要看得到先處理的頁面）；
不同的知識庫可以同時進行，數量上限由設定決定。

一份來源一筆 commit，所以工作被停止或 Deska 被關掉之後，已完成的來源都還在，可以從下一份接著做。
"""
from __future__ import annotations

import json
import logging
import os
import queue
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import converter, kbmanager, paths, skillparts
from .client import AgentClient, ApiError
from .service import AgentService, ServiceError, build_ingest_env
from .settings import Settings

log = logging.getLogger("deska")

STATE_QUEUED = "queued"
STATE_CONVERTING = "converting"
STATE_WORKING = "working"
STATE_STOPPED = "stopped"    # 使用者按了停止，或 Deska 關閉時還在進行。可以繼續或放棄
STATE_READY = "ready"        # 入庫完成，等使用者決定要不要合併
STATE_FAILED = "failed"      # 沒有任何一份來源成功。可以重試或放棄
STATE_MERGED = "merged"
STATE_DISCARDED = "discarded"
ACTIVE_STATES = (STATE_QUEUED, STATE_CONVERTING, STATE_WORKING)
FINAL_STATES = (STATE_MERGED, STATE_DISCARDED)
MAX_PARALLEL_LIMIT = 5
STOP_BY_USER = "你按了停止"
STOP_BY_SHUTDOWN = "Deska 上次關閉時這筆工作還在進行"
GIT_TIMEOUT_SECONDS = 120
KB_TIMEOUT_SECONDS = 300
REPORT_CHARS = 1200
# 模型回應到一半中斷（網路或閘道的問題）時，接續同一段對話再試幾次。接續不會重做已經完成的步驟。
ERROR_RESUMES = 2
TROUBLE_CHARS = 700
_INGEST_STATE_FILE = ".kb/ingest-state.json"
_CREATE_NO_WINDOW = 0x08000000

# 任務的前半是交辦事項，後半附上 wiki-maintain 技能裡這個角色需要的章節（由 skillparts 取出）。
AUTHOR_TASK = (
    "你是作者。請照下面的「規則」與「處理一份來源的步驟」處理這一份來源：`{source}`。\n"
    "只處理這一份，做到 kb ingest commit 顯示「ingest 完成」。不要處理其他來源，不要再派工。\n"
    "kb ingest start 的第一行會顯示來源「共 N 行」。超過 5000 行時，先不要寫頁面：執行 kb ingest abort，回報「來源太長」。\n"
    "kb ingest commit 連續 3 次沒通過時，執行 kb ingest abort，回報失敗與最後一次的錯誤訊息。\n"
    "完成後只回報這幾項：來源檔、新增的頁面代號、修改的頁面代號、成功或失敗、沒解決的問題。"
)
CHECKER_TASK = (
    "你是檢查者。作者剛處理完來源 `{source}`，新增或修改了這些頁面：{pages}。\n"
    "請照下面的「規則」與「檢查者的步驟」檢查這些頁面。不要處理其他來源，不要再派工。\n"
    "完成後只回報這幾項：檢查了哪些頁面、修正了什麼（哪一頁、哪一句、為什麼）、新增了哪些檢索測試、沒解決的問題。"
)


@dataclass
class SourceResult:
    name: str
    ok: bool = False
    pages_added: list[str] = field(default_factory=list)
    pages_modified: list[str] = field(default_factory=list)
    author_report: str = ""
    checker_report: str = ""
    error: str = ""


@dataclass
class Job:
    id: str
    kb_name: str
    kb_title: str
    kb_root: str
    inputs: list[str]
    mode: str
    state: str = STATE_QUEUED
    step: str = "排隊中"
    # 讓使用者看得出來還在動：目前這一步從什麼時候開始、模型最近做了什麼。
    step_started_at: float = 0.0
    activity: str = ""
    messages: list[str] = field(default_factory=list)
    sources: list[SourceResult] = field(default_factory=list)
    branch: str = ""
    worktree: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    # 還沒處理的來源（放進 raw/ 之後的相對路徑）。一份來源一筆 commit，所以中斷後從這裡接著做就好。
    pending: list[str] = field(default_factory=list)
    prepared: bool = False       # 檔案是否已經檢查並轉檔完成
    stop_reason: str = ""        # 為什麼停下來（給使用者看）
    queue_note: str = ""         # 排隊中的說明，例如前面還有幾個

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class IngestError(Exception):
    """這次入庫做不下去。訊息已經寫成可以給使用者看的文字。"""


def _run(command: list[str], cwd: str | None = None, timeout: int = GIT_TIMEOUT_SECONDS) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603 - 固定的程式（git、內附的 node），參數以清單傳遞
            command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return 1, f"指令沒有在 {timeout} 秒內完成：{' '.join(command[:3])}"
    except OSError as err:
        return 1, f"無法執行 {command[0]}：{err}"
    return done.returncode, "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())


def git(root: str, *args: str) -> tuple[int, str]:
    return _run(["git", "-c", "core.quotepath=false", "-C", root, *args])


def kb(root: str, *args: str) -> tuple[int, str]:
    node = paths.node_exe()
    if not node:
        return 1, "找不到 Node.js"
    return _run([node, str(paths.kb_cli_script()), "--kb", root, *args], timeout=KB_TIMEOUT_SECONDS)


def writable_check(root: str) -> str:
    """這個知識庫能不能入庫。可以回傳空字串，不行回傳原因。"""
    path = Path(root)
    if not (path / "kb.json").exists():
        return "找不到 kb.json"
    if not (path / ".git").exists():
        return "不是 git 儲存庫（知識庫要用 kb init 建立）"
    if (path / _INGEST_STATE_FILE).exists():
        return "這個知識庫有一份來源正在別處處理中（例如 Kilo Code）。請先完成或放棄（kb ingest abort）"
    code, name = git(root, "config", "user.name")
    code2, email = git(root, "config", "user.email")
    if code != 0 or code2 != 0 or not name.strip() or not email.strip():
        return "git 還沒設定 user.name 與 user.email，無法建立 commit。請在終端機執行 git config --global user.name 與 user.email"
    return ""


def targets() -> list[dict[str, Any]]:
    """可以選的知識庫清單。純掛載的共享知識庫是唯讀的，列出來但不能選。"""
    found, error = kbmanager.list_knowledge_bases()
    if error:
        raise IngestError(error)
    result = []
    for item in found:
        if item.kind != "local":
            reason = "共享知識庫是唯讀的。要加入內容，請先到設定頁的「知識庫」，在這個知識庫按「取得可編輯的複本」"
        elif item.problem:
            reason = item.problem
        else:
            reason = writable_check(item.target)
        result.append({"name": item.name, "title": item.title or item.name, "target": item.target, "kind": item.kind,
                       "enabled": item.enabled, "writable": reason == "", "reason": reason})
    return result


class IngestManager:
    def __init__(self, get_settings: Callable[[], Settings], on_change: Callable[[Job], None]) -> None:
        self._get_settings = get_settings
        self._on_change = on_change
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._threads: dict[str, threading.Thread] = {}
        self._services: dict[str, AgentService] = {}
        self._skills: dict[str, skillparts.SkillParts] = {}
        self._last_trouble: dict[str, str] = {}
        self._stop_requests: set[str] = set()
        self._stopping = False
        self._load()
        self._clean_orphans()

    # ---- 查詢 ----

    def jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [job.as_dict() for job in sorted(self._jobs.values(), key=lambda j: j.created_at)]

    def _count(self, *states: str) -> int:
        with self._lock:
            return sum(1 for job in self._jobs.values() if job.state in states)

    def active_count(self) -> int:
        return self._count(*ACTIVE_STATES)

    def ready_count(self) -> int:
        return self._count(STATE_READY)

    def attention_count(self) -> int:
        """需要使用者決定的工作：等確認合併、被停止、沒有完成。"""
        return self._count(STATE_READY, STATE_STOPPED, STATE_FAILED)

    def max_parallel(self) -> int:
        wanted = self._get_settings().model.max_parallel_ingest or MAX_PARALLEL_LIMIT
        return max(1, min(MAX_PARALLEL_LIMIT, wanted))

    # ---- 使用者的動作 ----

    def submit(self, inputs: list[str], kb_target: str, mode: str) -> Job:
        choice = next((item for item in targets() if item["target"] == kb_target), None)
        if choice is None:
            raise IngestError("找不到這個知識庫，請重新選擇")
        if not choice["writable"]:
            raise IngestError(f"不能加入「{choice['title']}」：{choice['reason']}")
        if not self._get_settings().model.is_configured:
            raise IngestError("還沒設定模型。請先到設定頁填入模型 URL 與模型名稱")
        try:
            # 送出時就檢查技能的章節取不取得到：有問題當場告訴使用者，而不是排隊跑到一半才失敗。
            skillparts.load()
        except skillparts.SkillError as err:
            raise IngestError(str(err)) from err
        if mode == converter.MODE_PRECISE:
            ready, reason = converter.precise_ready(self._get_settings().model)
            if not ready:
                raise IngestError(f"精準方式目前不能用：{reason}")
        job = Job(id=time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), kb_name=choice["name"], kb_title=choice["title"],
                  kb_root=kb_target, inputs=[str(item) for item in inputs], mode=mode)
        with self._lock:
            self._jobs[job.id] = job
        self._changed(job)
        self._pump()
        return job

    def stop(self, job_id: str) -> tuple[bool, str]:
        """停止一筆排隊中或進行中的工作。正在處理的那一份放棄，已完成的保留。"""
        job = self._get(job_id)
        if job is None or job.state not in ACTIVE_STATES:
            return False, "這筆工作目前不在進行中"
        with self._lock:
            running = job_id in self._threads
            if not running:
                job.state, job.stop_reason, job.step, job.queue_note = STATE_STOPPED, STOP_BY_USER, "已停止", ""
            else:
                self._stop_requests.add(job_id)
                job.step = "正在停止"
        service = self._services.get(job_id)
        if service is not None:
            # 直接結束這筆工作的入庫服務，正在等模型的那一步會立刻中斷。
            service.stop()
        self._changed(job)
        self._pump()
        return True, "已停止。已完成的來源會保留，可以之後繼續或放棄。"

    def resume(self, job_id: str) -> tuple[bool, str]:
        """繼續被停止的工作，或重試失敗的來源。"""
        job = self._get(job_id)
        if job is None or job.state not in (STATE_STOPPED, STATE_FAILED, STATE_READY):
            return False, "這筆工作目前不能繼續"
        with self._lock:
            failed = [item.name for item in job.sources if not item.ok]
            if job.state == STATE_READY and not failed:
                return False, "這筆工作沒有失敗的來源"
            # 失敗的來源放回待處理，成功的保留。
            job.sources = [item for item in job.sources if item.ok]
            job.pending = failed + [name for name in job.pending if name not in failed]
            if not job.prepared or not (paths.ingest_dir() / "work" / job.id / "raw").exists():
                job.prepared, job.pending = False, []
            job.state, job.error, job.stop_reason, job.step = STATE_QUEUED, "", "", "排隊中"
        self._changed(job)
        self._pump()
        return True, "已排入佇列。"

    def merge(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        mergeable = job is not None and (job.state == STATE_READY or (job.state == STATE_STOPPED and any(item.ok for item in job.sources)))
        if job is None or not mergeable:
            return False, "這筆工作目前沒有可以合併的內容"
        root = job.kb_root
        if (Path(root) / _INGEST_STATE_FILE).exists():
            return False, "知識庫的主工作區有一份來源正在處理中，請先完成或放棄（kb ingest abort）再合併"
        if job.worktree and (Path(job.worktree) / _INGEST_STATE_FILE).exists():
            self._reset_worktree(job)
        code, output = git(root, "merge", "--ff-only", job.branch)
        if code != 0:
            return False, ("無法自動合併：入庫期間，知識庫的主工作區有了其他變更（或有未 commit 的修改）。"
                           f"可以先處理那些變更再按一次合併，或放棄這次入庫後重新加入。git 的訊息：{output[-300:]}")
        left = len(job.pending) + sum(1 for item in job.sources if not item.ok)
        self._remove_files(job)
        job.state, job.step = STATE_MERGED, "已合併到知識庫"
        self._changed(job)
        self._pump()
        note = f"還有 {left} 份沒有整理完成，需要的話請重新加入。" if left else ""
        return True, f"已合併到「{job.kb_title}」。知識庫會自動重新載入，進行中的問答不受影響。{note}"

    def discard(self, job_id: str) -> tuple[bool, str]:
        job = self._get(job_id)
        if job is None or job.state not in (STATE_READY, STATE_FAILED, STATE_STOPPED):
            return False, "這筆工作目前不能放棄（進行中的請先按停止）"
        self._remove_files(job)
        job.state, job.step = STATE_DISCARDED, "已放棄，知識庫沒有變動"
        self._changed(job)
        self._pump()
        return True, "已放棄這次入庫，知識庫沒有變動。"

    def dismiss(self, job_id: str) -> None:
        """把已經結束的工作從清單拿掉。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job and job.state in FINAL_STATES:
                del self._jobs[job_id]
        self._save()

    def stop_all(self) -> None:
        """Deska 結束時呼叫。進行中的工作下次啟動時會以「已停止」出現。"""
        self._stopping = True
        for service in list(self._services.values()):
            service.stop()

    # ---- 排程 ----

    def _pump(self) -> None:
        """看看有沒有排隊中的工作可以開始。規則：同一個知識庫一次一筆；同時進行的總數不超過設定。"""
        if self._stopping:
            return
        started: list[Job] = []
        with self._lock:
            limit = self.max_parallel()
            queued = sorted((job for job in self._jobs.values() if job.state == STATE_QUEUED and job.id not in self._threads), key=lambda j: j.created_at)
            waiting = 0
            for job in queued:
                running_roots = {self._jobs[job_id].kb_root for job_id in self._threads if job_id in self._jobs}
                # 同一個知識庫若有被停止或失敗、還沒處理的工作，要等使用者先決定（繼續、合併或放棄），
                # 否則兩筆工作各自從同一個起點分出去，之後沒辦法都用快轉合併。
                unresolved = any(other.id != job.id and other.kb_root == job.kb_root and other.state in (STATE_STOPPED, STATE_FAILED)
                                 and other.created_at < job.created_at for other in self._jobs.values())
                if unresolved:
                    note = "等這個知識庫的前一筆工作處理完（繼續、合併或放棄）"
                elif job.kb_root in running_roots:
                    note = "等這個知識庫的前一筆工作整理完"
                elif len(self._threads) >= limit:
                    waiting += 1
                    note = f"同時整理的數量已達上限（{limit}），前面還有 {waiting - 1} 個在排隊" if waiting > 1 else f"同時整理的數量已達上限（{limit}），下一個就輪到"
                else:
                    note = ""
                    thread = threading.Thread(target=self._run_job, args=(job,), name=f"deska-ingest-{job.id}", daemon=True)
                    self._threads[job.id] = thread
                    started.append(job)
                if job.queue_note != note:
                    job.queue_note = note
                    if note:
                        job.step = "排隊中"
        for job in started:
            self._threads[job.id].start()
        self._save()

    def _run_job(self, job: Job) -> None:
        try:
            self._process(job)
        except _Stopped:
            self._settle_stopped(job)
        except IngestError as err:
            self._fail(job, str(err))
        except Exception as err:  # noqa: BLE001 - 任何未預期的錯誤都要變成這個工作的失敗，不能讓背景執行緒無聲無息地結束
            log.exception("入庫失敗")
            self._fail(job, f"發生未預期的錯誤：{err!r}")
        finally:
            service = self._services.pop(job.id, None)
            self._skills.pop(job.id, None)
            if service is not None:
                service.stop()
            with self._lock:
                self._threads.pop(job.id, None)
                self._stop_requests.discard(job.id)
            self._changed(job)
            self._pump()

    # ---- 內部 ----

    def _get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _changed(self, job: Job) -> None:
        self._save()
        try:
            self._on_change(job)
        except Exception:  # noqa: BLE001 - 介面更新失敗不能中斷入庫
            log.exception("on_change 失敗")

    def _state_file(self) -> Path:
        return paths.ingest_dir() / "jobs.json"

    def _save(self) -> None:
        """保存所有還沒結束的工作：Deska 被關掉或當掉後重新啟動，還能繼續、合併或放棄。"""
        # 好幾筆工作同時進行時會同時來存檔，整段要鎖住，否則兩邊會搶同一個暫存檔。
        with self._lock:
            keep = [job.as_dict() for job in self._jobs.values() if job.state not in FINAL_STATES]
            try:
                target = self._state_file()
                temp = target.with_suffix(".tmp")
                temp.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(target)
            except OSError:
                log.warning("無法寫入入庫狀態檔", exc_info=True)

    def _load(self) -> None:
        try:
            saved = json.loads(self._state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = {item.name for item in __import__("dataclasses").fields(Job)}
        for raw in saved if isinstance(saved, list) else []:
            try:
                raw = {key: value for key, value in raw.items() if key in known}
                raw["sources"] = [SourceResult(**item) for item in raw.get("sources", [])]
                job = Job(**raw)
            except TypeError:
                continue
            if job.state in ACTIVE_STATES:
                # 上次關閉時還在進行：不自動繼續，等使用者決定。原因可能是模型端有問題，自動重來只會再撞一次。
                job.state, job.stop_reason, job.step, job.activity, job.queue_note = STATE_STOPPED, STOP_BY_SHUTDOWN, "已停止", "", ""
            if job.state == STATE_READY and not Path(job.worktree).exists():
                continue
            self._jobs[job.id] = job

    def _clean_orphans(self) -> None:
        """清掉沒有對應工作的暫存區（例如程式當掉留下的）：轉檔結果、worktree 與它在知識庫裡的分支。"""
        with self._lock:
            kept_worktrees = {job.worktree for job in self._jobs.values() if job.worktree}
            kept_work = {job.id for job in self._jobs.values()}
        base = paths.ingest_dir() / "wt"
        for folder in base.iterdir() if base.is_dir() else []:
            if str(folder) in kept_worktrees:
                continue
            try:
                # worktree 裡的 .git 是一個檔案，內容指回知識庫：gitdir: <知識庫>/.git/worktrees/<名稱>
                pointer = (folder / ".git").read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip()
                root = str(Path(pointer).parents[2])
                git(root, "worktree", "remove", "--force", str(folder))
                git(root, "branch", "-D", f"deska/ingest-{folder.name}")
            except (OSError, IndexError):
                pass
            shutil.rmtree(folder, ignore_errors=True)
        work = paths.ingest_dir() / "work"
        for folder in work.iterdir() if work.is_dir() else []:
            if folder.name not in kept_work:
                shutil.rmtree(folder, ignore_errors=True)

    def _fail(self, job: Job, message: str) -> None:
        """沒有任何成果。worktree 清掉（裡面沒有值得保留的 commit），轉檔結果留著，重試時不用重轉。"""
        job.state, job.error, job.step, job.activity = STATE_FAILED, message, "沒有完成", ""
        self._remove_worktree(job)

    def _settle_stopped(self, job: Job) -> None:
        with self._lock:
            by_user = job.id in self._stop_requests
        if job.worktree and Path(job.worktree).exists():
            self._reset_worktree(job)
        job.state, job.step, job.activity = STATE_STOPPED, "已停止", ""
        job.stop_reason = STOP_BY_USER if by_user else STOP_BY_SHUTDOWN

    def _check_stop(self, job: Job) -> None:
        with self._lock:
            requested = job.id in self._stop_requests
        if requested or self._stopping:
            raise _Stopped()

    def _progress(self, job: Job, step: str, state: str | None = None) -> None:
        job.step = step
        job.step_started_at = time.time()
        job.activity = ""
        job.queue_note = ""
        if state:
            job.state = state
        self._changed(job)

    def _reset_worktree(self, job: Job) -> None:
        """把 worktree 還原到最後一筆 commit：放棄做到一半的那一份，已完成的不受影響。"""
        kb(job.worktree, "ingest", "abort")
        git(job.worktree, "checkout", "--", "wiki")
        git(job.worktree, "clean", "-fdq", "wiki", "assets", "raw")
        (Path(job.worktree) / _INGEST_STATE_FILE).unlink(missing_ok=True)

    def _remove_worktree(self, job: Job) -> None:
        if job.worktree:
            git(job.kb_root, "worktree", "remove", "--force", job.worktree)
            shutil.rmtree(job.worktree, ignore_errors=True)
            git(job.kb_root, "worktree", "prune")
        if job.branch:
            git(job.kb_root, "branch", "-D", job.branch)
        job.worktree, job.branch = "", ""

    def _remove_files(self, job: Job) -> None:
        self._remove_worktree(job)
        shutil.rmtree(paths.ingest_dir() / "work" / job.id, ignore_errors=True)

    # ---- 一筆入庫工作 ----

    def _process(self, job: Job) -> None:
        settings = self._get_settings()
        work_dir = paths.ingest_dir() / "work" / job.id

        if not job.prepared:
            self._progress(job, "檢查檔案並轉檔", STATE_CONVERTING)
            prepared = converter.prepare(converter.scan(job.inputs), work_dir, job.mode, settings.model)
            job.messages = prepared.messages
            finished = {item.name for item in job.sources if item.ok}
            job.pending = [name for name in prepared.sources if name not in finished]
            job.prepared = True
            if not job.pending and not finished:
                job.prepared = False
                raise IngestError("沒有可以加入的檔案。" + ("原因見下方訊息。" if prepared.messages else ""))
        self._check_stop(job)

        self._progress(job, "準備獨立的工作區", STATE_WORKING)
        problem = writable_check(job.kb_root)
        if problem:
            raise IngestError(problem)
        self._prepare_worktree(job)
        raw_dir = Path(job.worktree) / "raw"
        raw_dir.mkdir(exist_ok=True)
        # 每次開始都把準備好的檔案放進工作區：重試或繼續時，上次清掉的檔案（失敗的來源、還沒用到的圖片）會補回來。
        shutil.copytree(work_dir / "raw", raw_dir, dirs_exist_ok=True)
        # 已經整理完的來源檔要維持 commit 時的樣子：kb 在整理時會改寫裡面的圖片路徑，
        # 被上一行用原始版本蓋掉的話，kb 會認為「已處理的來源被修改」而拒絕之後的 commit，重試就永遠不會成功。
        git(job.worktree, "checkout", "--", "raw")

        try:
            job_skill = skillparts.load()
        except skillparts.SkillError as err:
            raise IngestError(str(err)) from err
        self._skills[job.id] = job_skill

        token = secrets.token_hex(24)
        service = AgentService(on_log=lambda line: log.info("ingest: %s", line), config="ingest.config.ts")
        self._services[job.id] = service
        try:
            service.start(settings, build_ingest_env(settings, token, job.worktree))
        except ServiceError as err:
            raise IngestError(f"入庫服務沒有啟動成功：{err}") from err
        self._check_stop(job)
        assert service.url is not None
        client = AgentClient(service.url, token)

        total = len(job.sources) + len(job.pending)
        while job.pending:
            self._check_stop(job)
            name = job.pending[0]
            result = SourceResult(name=name)
            self._one_source(job, client, service, result, f"（{len(job.sources) + 1}/{total}）")
            # 這一份有了結果（成功或失敗）才從待處理拿掉；中途被停止的話它還在待處理裡。
            job.pending.pop(0)
            job.sources.append(result)
            self._changed(job)

        # 沒被任何文件引用的圖片、失敗來源留下的檔案，都不該留在工作區。
        git(job.worktree, "clean", "-fdq", "raw")
        succeeded = [item for item in job.sources if item.ok]
        if not succeeded:
            raise IngestError("沒有任何一份來源整理成功。" + "；".join(f"{item.name}：{item.error}" for item in job.sources if item.error))
        code, lint = kb(job.worktree, "lint")
        if code != 0:
            job.messages.append("[提醒] 知識庫檢查（kb lint）有項目需要注意：\n" + lint[-REPORT_CHARS:])
        failed = len(job.sources) - len(succeeded)
        summary = f"完成 {len(succeeded)} 份" + (f"，{failed} 份沒有成功" if failed else "")
        self._progress(job, f"{summary}，等你確認是否合併", STATE_READY)

    def _prepare_worktree(self, job: Job) -> None:
        """準備這筆工作的 worktree。繼續或重試時沿用原本的；同一個知識庫若已有等待合併的入庫，就接在它後面一次合併。"""
        if job.worktree and Path(job.worktree).exists():
            self._reset_worktree(job)
            return
        with self._lock:
            earlier = next((other for other in self._jobs.values()
                            if other.id != job.id and other.state == STATE_READY and other.kb_root == job.kb_root), None)
            if earlier is not None:
                job.worktree, job.branch = earlier.worktree, earlier.branch
                job.sources = list(earlier.sources) + job.sources
                job.messages = earlier.messages + job.messages
                shutil.rmtree(paths.ingest_dir() / "work" / earlier.id, ignore_errors=True)
                del self._jobs[earlier.id]
                return
        job.branch = f"deska/ingest-{job.id}"
        job.worktree = str(paths.ingest_dir() / "wt" / job.id)
        Path(job.worktree).parent.mkdir(parents=True, exist_ok=True)
        git(job.kb_root, "worktree", "prune")
        git(job.kb_root, "branch", "-D", job.branch)
        code, output = git(job.kb_root, "worktree", "add", "-b", job.branch, job.worktree)
        if code != 0:
            job.worktree, job.branch = "", ""
            raise IngestError(f"無法建立獨立的工作區：{output[-300:]}")

    def _head(self, job: Job) -> str:
        return git(job.worktree, "rev-parse", "HEAD")[1].strip()

    def _one_source(self, job: Job, client: AgentClient, service: AgentService, result: SourceResult, position: str) -> None:
        source = f"raw/{result.name}"
        before = self._head(job)

        self._progress(job, f"整理 {result.name}{position}")
        skill = self._skills[job.id]
        author_task = f"{AUTHOR_TASK.format(source=source)}\n\n{skill.rules}\n\n{skill.author}"
        reason, result.author_report = self._converse(client, service, author_task, job)
        trouble = self._last_trouble.pop(job.id, "")
        self._check_stop(job)
        in_progress = (Path(job.worktree) / _INGEST_STATE_FILE).exists()
        after = self._head(job)
        if in_progress or after == before:
            # 作者沒做完：把工作區還原成乾淨的狀態，這份來源算失敗，其他來源照常進行。
            kb(job.worktree, "ingest", "abort")
            git(job.worktree, "checkout", "--", "wiki")
            git(job.worktree, "clean", "-fdq", "wiki", "assets")
            (Path(job.worktree) / source).unlink(missing_ok=True)
            summary = {
                "done": "模型說做完了，但沒有完成 kb ingest commit",
                "max_steps": "模型用完了步數還沒做完",
                "timeout": "超過這份文件的時間上限",
                "token_budget": "用量達到上限",
                "error": "模型端發生錯誤",
            }.get(reason, f"模型沒有做完（{reason}）")
            # 附上最後一次沒成功的指令與它的訊息：重試之前先看這裡，原因沒變的話重試的結果也不會變。
            result.error = summary + (f"。最後一次沒成功的動作：\n{trouble}" if trouble else "")
            return
        result.ok = True
        result.pages_added, result.pages_modified = self._changed_pages(job, before, after)

        pages = result.pages_added + result.pages_modified
        if not pages:
            return
        self._progress(job, f"對照原文檢查 {result.name}{position}")
        checker_task = f"{CHECKER_TASK.format(source=source, pages='、'.join(pages))}\n\n{skill.rules}\n\n{skill.checker}"
        _, result.checker_report = self._converse(client, service, checker_task, job)
        # 檢查到一半被停止：作者的 commit 已經在了，這一份算完成，只是少了檢查。
        if (Path(job.worktree) / _INGEST_STATE_FILE).exists():
            kb(job.worktree, "ingest", "abort")
        # 檢查者改了頁面卻沒有 commit 時替它 commit；通不過驗證就放棄那些修改，保留作者的版本。
        if git(job.worktree, "status", "--porcelain", "--", "wiki")[1].strip():
            code, _ = kb(job.worktree, "commit", f"檢查 {source}：依原文修正")
            if code != 0:
                git(job.worktree, "checkout", "--", "wiki")
                git(job.worktree, "clean", "-fdq", "wiki")
                result.checker_report += "\n（檢查者的修改沒有通過驗證，已還原成作者的版本）"

    def _changed_pages(self, job: Job, before: str, after: str) -> tuple[list[str], list[str]]:
        _, output = git(job.worktree, "diff", "--name-status", "--no-renames", before, after, "--", "wiki")
        added, modified = [], []
        for line in output.splitlines():
            status, _, path = line.partition("\t")
            if not path.endswith(".md"):
                continue
            page = path[len("wiki/"):-len(".md")]
            (added if status.startswith("A") else modified).append(page)
        return added, modified

    def _describe(self, call: dict[str, Any]) -> str:
        """把模型的一次工具呼叫寫成一句給人看的話。"""
        arguments = call.get("input") if isinstance(call.get("input"), dict) else {}
        name = call.get("name", "")
        if name == "kb":
            return f"執行 kb {str(arguments.get('args', '')).strip()[:80]}"
        if name == "write_page":
            return f"寫入頁面 {arguments.get('path', '')}"
        if name == "read_page":
            return f"閱讀 {arguments.get('path', '')}"
        if name == "load_skill":
            return "載入工作規則"
        return {"list_pages": "列出現有頁面", "read_file": "讀取較長的內容"}.get(name, f"使用 {name}")

    def _converse(self, client: AgentClient, service: AgentService, task: str, job: Job) -> tuple[str, str]:
        """開一段新的對話交辦任務，等它結束。回傳（結束原因, 最後的回覆）。被要求停止時丟出 _Stopped。"""
        try:
            session = client.create_session(task)
        except (ApiError, OSError) as err:
            self._check_stop(job)
            return "error", f"無法交辦：{err}"
        last_seq, report, error, steps, resumes = 0, "", "", 0, 0
        calls_text: dict[Any, str] = {}
        self._last_trouble.pop(job.id, None)
        job.activity = "等待模型回應"
        self._changed(job)
        while True:
            self._check_stop(job)
            try:
                for event in client.stream_events(session["id"], after=last_seq):
                    last_seq = event.get("seq", last_seq)
                    kind = event.get("type")
                    if kind == "assistant.message":
                        if event.get("text"):
                            report = event["text"]
                        calls = event.get("toolCalls") or []
                        for call in calls:
                            calls_text[call.get("id")] = self._describe(call)
                        steps += 1
                        job.activity = f"第 {steps} 步：" + (self._describe(calls[-1]) if calls else "撰寫回報")
                        self._changed(job)
                    elif kind == "tool.result":
                        output = str(event.get("output", ""))
                        if not event.get("ok", True) or "[錯誤]" in output or "結束碼 0]" not in output and "[kb 結束碼" in output:
                            self._last_trouble[job.id] = f"{calls_text.get(event.get('callId'), event.get('name', ''))}\n{output[-TROUBLE_CHARS:]}"
                    elif kind == "error":
                        error = event.get("message", "")
                    elif kind == "turn.finished":
                        reason = event.get("reason", "done")
                        if reason == "error" and resumes < ERROR_RESUMES:
                            resumes += 1
                            try:
                                client.resume(session["id"])
                            except (ApiError, OSError):
                                pass
                            else:
                                log.info("ingest: 模型回應中斷（%s），接續同一段對話重試第 %d 次", error, resumes)
                                job.activity = f"模型回應中斷，重試第 {resumes} 次"
                                self._changed(job)
                                continue
                        text = report[-REPORT_CHARS:] + (f"\n（錯誤：{error}）" if reason == "error" and error else "")
                        return reason, text
                    self._check_stop(job)
            except (urllib.error.URLError, OSError, ApiError):
                self._check_stop(job)
                if not service.running:
                    return "error", "入庫服務意外結束"
                time.sleep(1)


class _Stopped(Exception):
    """這筆工作被要求停止（使用者按了停止，或 Deska 正在結束）。"""
