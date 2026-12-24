"""筆記的行為：什麼時候顯示哪個視窗、資料變了要通知誰、提醒什麼時候跳。

這裡不直接碰視窗（由 Ui 的實作負責：Windows 上是 winapp.WinUi，開發與測試時是 devserver.BrowserUi），
也不自己存設定：設定是 Deska 設定檔裡的「筆記」那一段，模型用的是「模型」那一段，都由 ShellCore 交進來。
"""
from __future__ import annotations

import logging
import re
import threading
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol

from ..settings import NOTE_LEVEL_DEFAULT as LEVEL_DEFAULT, NoteSettings, Settings
from . import kblink, modelclient, osutil
from .assistant import NoteAssistant
from .organizer import Organizer
from .store import DUE_FORMAT, Store

log = logging.getLogger("deska")

WINDOW_STICKY = "sticky"
WINDOW_NOTEBOOK = "notebook"
WINDOW_ALERT = "alert"  # 提醒時間到了跳出來的小視窗
WINDOWS = (WINDOW_STICKY, WINDOW_NOTEBOOK, WINDOW_ALERT)

EVENT_PROGRESS = "organize:progress"
ACTIVITY_SEND_SECONDS = 0.4   # 模型的動靜多久送一次到畫面
EVENT_DATA_CHANGED = "data:changed"
EVENT_STICKY_SHOWN = "sticky:shown"
EVENT_COMMAND = "notebook:command"
LOG_ROWS_FOR_UI = 60
REMINDER_CHECK_SECONDS = 20
SNOOZE_MAX_MINUTES = 7 * 24 * 60


class Ui(Protocol):
    def show(self, name: str, focus: bool = True) -> None: ...
    def hide(self, name: str) -> None: ...
    def is_visible(self, name: str) -> bool: ...
    def emit(self, name: str, event: str, payload: Any) -> None: ...
    def set_note_hotkey(self, hotkey: str) -> str | None: ...
    def resize_sticky(self, width: int, height: int) -> None: ...


class KbHost(Protocol):
    """筆記要用到的知識庫功能，由 ShellCore 提供。"""

    def targets(self) -> list[dict[str, Any]]: ...          # 可以選的知識庫：target、title、writable、reason
    def submit(self, folder: Path, target: str) -> str: ...  # 交給入庫流程，回傳工作編號。不能加入時丟出 ValueError
    def job_state(self, job_id: str) -> str | None: ...      # 工作目前的狀態；找不到回傳 None
    def open_progress(self) -> None: ...                     # 打開整理進度
    def ask(self) -> None: ...                               # 叫出提問的輸入框
    def open_chat(self) -> None: ...                         # 開啟對話視窗
    def export_dir(self) -> Path: ...                        # 匯出暫存檔放哪裡


class NotesCore:
    def __init__(self, ui: Ui, get_settings: Callable[[], Settings], persist: Callable[[], None],
                 open_settings: Callable[[str], None], kb: KbHost | None = None,
                 open_image: Callable[[str, str, Path | None], None] | None = None,
                 post: Callable[[str, str, Any], None] | None = None) -> None:
        self.kb = kb
        self._open_image = open_image
        self.ui = ui
        self.lock = threading.RLock()  # 介面的每個呼叫都在各自的執行緒，讀寫檔案要排隊
        self._get_settings = get_settings
        self._persist = persist
        self._open_settings = open_settings
        self._store: Store | None = None
        self.hotkey_error: str | None = None
        self._organizing = False
        self._activity: dict[str, Any] | None = None  # 整理時模型最新的動靜
        self._cancel: modelclient.Cancel | None = None
        self._sticky_focused = False
        self._stop = threading.Event()
        # 筆記助理（筆記本右側面板的對話）。事件從讀模型輸出的執行緒來，用 post 排進佇列，不等畫面。
        self.assistant = NoteAssistant(lambda: self.store, get_settings, self.lock,
                                       lambda event, payload: (post or ui.emit)(WINDOW_NOTEBOOK, event, payload), self.changed)

    @property
    def settings(self) -> NoteSettings:
        return self._get_settings().notes

    @property
    def store(self) -> Store:
        """筆記資料夾。設定裡換了位置就換一個。"""
        with self.lock:
            root = self.settings.notes_path()
            if self._store is None or self._store.root != root.resolve():
                try:
                    self._store = Store(root)
                except OSError as err:
                    raise ValueError(f"筆記資料夾無法使用：{root}（{err}）。請到設定頁的「筆記」換一個位置。") from err
            return self._store

    def start(self) -> None:
        """視窗都建立好之後呼叫。"""
        self.apply_hotkey()
        threading.Thread(target=self._background, name="deska-reminders", daemon=True).start()

    def apply_hotkey(self) -> None:
        self.hotkey_error = self.ui.set_note_hotkey(self.settings.hotkey)
        if self.hotkey_error:
            log.warning("隨手記的熱鍵沒有生效：%s", self.hotkey_error)

    def stop(self) -> None:
        self._stop.set()
        self.assistant.stop()

    def _background(self) -> None:
        """常駐的背景工作：啟動時清一次沒用到的圖片，之後定時看有沒有提醒到期。"""
        try:
            with self.lock:
                removed = self.store.sweep_assets()
            if removed:
                log.info("清掉 %d 個沒有用到的圖片", removed)
        except Exception:  # noqa: BLE001 - 清不掉只是多佔一點空間
            log.warning("清理圖片時出錯", exc_info=True)
        while True:
            try:
                self.check_reminders()
            except Exception:  # noqa: BLE001 - 這一輪失敗，下一輪再試
                log.warning("檢查提醒時出錯", exc_info=True)
            if self._stop.wait(REMINDER_CHECK_SECONDS):
                return

    def save_settings(self) -> None:
        self._persist()

    # ---------- 通知 ----------

    def broadcast(self, event: str, payload: Any = None, skip: str | None = None) -> None:
        for name in WINDOWS:
            if name != skip:
                self.ui.emit(name, event, payload)

    def view_image(self, src: str, title: str) -> dict[str, Any]:
        """筆記裡的圖片放大看。存在筆記資料夾 assets/ 的圖用檔案開（檢視視窗可以帶去檔案總管）；外部網址的圖照網址開。"""
        if self._open_image is None:
            return {"ok": False, "message": "這裡沒有檢視視窗可以用。"}
        if re.match(r"https?://", src, re.I) and "/data-assets/" not in src:
            self._open_image(src, title or "圖片", None)
            return {"ok": True, "message": ""}
        name = Path(urllib.parse.unquote(src.split("?")[0].replace("\\", "/"))).name
        file = self.store.asset_path(name) if name else None
        if file is None or not file.is_file():
            return {"ok": False, "message": f"找不到這張圖片的檔案：{name or src[:60]}"}
        self._open_image(file.as_uri(), title or name, file)
        return {"ok": True, "message": ""}

    def changed(self, skip: str | None = None) -> None:
        self.broadcast(EVENT_DATA_CHANGED, None, skip)

    # ---------- 視窗 ----------

    def show_sticky(self) -> None:
        self.ui.show(WINDOW_STICKY)
        self.ui.emit(WINDOW_STICKY, EVENT_STICKY_SHOWN, None)

    def toggle_sticky(self) -> None:
        """熱鍵與系統匣：隨手記正在使用中就收起，否則叫出來。"""
        if self.ui.is_visible(WINDOW_STICKY) and self._sticky_focused:
            self.ui.hide(WINDOW_STICKY)
        else:
            self.show_sticky()

    def set_sticky_focused(self, focused: bool) -> None:
        self._sticky_focused = bool(focused)

    def remember_sticky(self, x: int, y: int, width: int, height: int) -> None:
        current = (self.settings.sticky_x, self.settings.sticky_y, self.settings.sticky_width, self.settings.sticky_height)
        if current == (x, y, width, height):
            return
        self.settings.sticky_x, self.settings.sticky_y, self.settings.sticky_width, self.settings.sticky_height = x, y, width, height
        self.save_settings()

    def open_notebook(self, command: dict[str, Any] | None = None) -> None:
        self.ui.show(WINDOW_NOTEBOOK)
        if command:
            self.ui.emit(WINDOW_NOTEBOOK, EVENT_COMMAND, command)
        else:
            self.ui.emit(WINDOW_NOTEBOOK, EVENT_DATA_CHANGED, None)

    def open_settings(self) -> None:
        self._open_settings("notes")

    def open_notes_folder(self) -> None:
        osutil.open_folder(self.store.root)

    # ---------- 提醒 ----------

    def check_reminders(self, now: datetime | None = None) -> None:
        """有新到期的提醒就跳出提醒視窗；都處理完了就把視窗收起來。
        使用者關掉視窗而沒有處理的提醒不會再跳，但會留在提醒清單裡（顯示為過期）。"""
        with self.lock:
            due = self.store.alerts(now)
            fresh = [item["id"] for item in due if not item.get("shown")]
            if fresh:
                self.store.mark_alerts_shown(fresh)
        if fresh:
            self.ui.show(WINDOW_ALERT, focus=False)  # 使用者可能正在別的程式裡打字，不搶鍵盤焦點
            self.broadcast(EVENT_DATA_CHANGED)
        elif not due and self.ui.is_visible(WINDOW_ALERT):
            self.ui.hide(WINDOW_ALERT)

    def reminders_changed(self) -> None:
        self.changed()
        self.check_reminders()

    def snooze_reminder(self, reminder_id: str, minutes: int) -> None:
        minutes = min(max(int(minutes), 1), SNOOZE_MAX_MINUTES)
        self.store.snooze_reminder(reminder_id, datetime.now() + timedelta(minutes=minutes))
        self.reminders_changed()

    def open_reminder(self, reminder_id: str) -> None:
        """打開提醒對應的筆記；筆記已經不在了就打開提醒清單。"""
        item = next((entry for entry in self.store.list_reminders() if entry["id"] == reminder_id), None)
        rel = item.get("rel") if item else ""
        try:
            exists = bool(rel) and self.store.resolve_note(rel).exists()
        except ValueError:
            exists = False
        self.open_notebook({"type": "open", "rel": rel} if exists else {"type": "reminders"})

    # ---------- 整理 ----------

    def _guarded(self, work: Any) -> Any:
        with self.lock:
            if self._organizing:
                raise ValueError("上一次整理還在進行，請等它完成。")
            self._organizing = True
        self._activity, self._cancel, done = None, modelclient.Cancel(), threading.Event()
        threading.Thread(target=self._pump_activity, args=(done,), name="deska-note-activity", daemon=True).start()
        try:
            return work()
        finally:
            done.set()
            self._organizing = False
            self.broadcast(EVENT_PROGRESS, {"message": ""})

    def _organizer(self) -> Organizer:
        organizer = Organizer(self.store, self._get_settings().organize_model())
        organizer.on_activity = self._note_activity
        organizer.cancel = self._cancel
        return organizer

    def cancel_organize(self) -> None:
        """使用者不想等了：中止正在進行的整理。沒有在整理時不做事。"""
        if self._organizing and self._cancel is not None:
            self._cancel.stop()

    def _note_activity(self, activity: dict[str, Any]) -> None:
        # 讀模型的那條執行緒呼叫的：只記下最新的一筆就返回，送到畫面是另一條執行緒的事，畫面慢不會拖慢讀取。
        self._activity = activity

    def _pump_activity(self, done: threading.Event) -> None:
        sent = None
        while not done.wait(ACTIVITY_SEND_SECONDS):
            latest = self._activity
            if latest is not None and latest is not sent:
                sent = latest
                self.ui.emit(WINDOW_NOTEBOOK, EVENT_PROGRESS, {"activity": latest})

    @staticmethod
    def _options(options: Any) -> tuple[int, str]:
        options = options if isinstance(options, dict) else {}
        level = options.get("level")
        return (level if isinstance(level, int) else LEVEL_DEFAULT), str(options.get("custom") or "")

    def organize(self, page_ids: list[str] | None, options: Any) -> dict[str, Any]:
        level, custom = self._options(options)

        def work() -> dict[str, Any]:
            with self.lock:
                self.store.absorb_inline_images()
                pages = [page for page in self.store.list_pages() if page_ids is None or page["id"] in set(page_ids)]
            target = options.get("target") if isinstance(options, dict) and isinstance(options.get("target"), dict) else None
            return self._organizer().run(pages, level, custom, lambda payload: self.broadcast(EVENT_PROGRESS, payload), target)

        return self._guarded(work)

    def remerge(self, group: dict[str, Any], options: Any) -> dict[str, Any]:
        level, custom = self._options(options)

        def work() -> dict[str, Any]:
            self.broadcast(EVENT_PROGRESS, {"message": "正在用新的方式重新整理"})
            return self._organizer().merge(group, level, custom)

        return self._guarded(work)

    def place(self, group: dict[str, Any]) -> dict[str, Any]:
        """整理好的內容換個地方放（換頁面、改成新頁面）。不經過模型，所以不用排隊等。"""
        with self.lock:
            return Organizer(self.store, self._get_settings().organize_model()).place(group, str(group.get("body") or ""))

    def refine(self, rel: str, options: Any) -> dict[str, Any]:
        level, custom = self._options(options)

        def work() -> dict[str, Any]:
            with self.lock:
                note = self.store.read_note(rel)
            self.broadcast(EVENT_PROGRESS, {"message": f"正在重新整理：{note['meta']['title']}"})
            return self._organizer().refine(note, level, custom)

        return self._guarded(work)

    # ---------- 設定 ----------

    def public_settings(self) -> dict[str, Any]:
        """筆記的頁面需要知道的設定。"""
        notes = self.settings
        return {"level": notes.level, "customPrompt": notes.custom_prompt, "skipPreview": notes.skip_preview,
                "hotkey": notes.hotkey if not self.hotkey_error else "", "dataDir": str(self.store.root)}

    # ---------- 從筆記本去問知識庫 ----------

    def ask_kb(self) -> None:
        self._kb().ask()

    def open_chat(self) -> None:
        self._kb().open_chat()

    # ---------- 加入知識庫 ----------

    def _kb(self) -> KbHost:
        if self.kb is None:
            raise ValueError("這個模式不能加入知識庫。")
        return self.kb

    def kb_targets(self) -> dict[str, Any]:
        """筆記本選知識庫時看的清單，以及上次選的是哪一個。"""
        targets = [{"target": item["target"], "title": item["title"], "writable": item["writable"], "reason": item["reason"]}
                   for item in self._kb().targets()]
        chosen = next((item for item in targets if item["target"] == self.settings.default_kb), None)
        # 上次選的知識庫已經不在清單裡、或改了名稱：記的東西跟著更新。
        if (self.settings.default_kb, self.settings.default_kb_title) != ((chosen or {}).get("target", ""), (chosen or {}).get("title", "")):
            self._remember_kb(chosen)
            self.changed()
        return {"targets": targets, "defaultKb": self.settings.default_kb}

    def _remember_kb(self, choice: dict[str, Any] | None) -> None:
        self.settings.default_kb = choice["target"] if choice else ""
        self.settings.default_kb_title = choice["title"] if choice else ""
        self.save_settings()

    def kb_links(self) -> dict[str, dict[str, str]]:
        """每份筆記加入知識庫的狀態（沒加入過的不列）。順便把已經有結果的工作結算掉。"""
        with self.lock:
            if self.kb is not None:
                kblink.settle(self.store, self.kb.job_state)
            return kblink.statuses(self.store)

    def add_to_kb(self, rels: list[str], target: str | None = None) -> dict[str, Any]:
        """把這幾份筆記交給入庫流程。target 沒給就用上次選的知識庫；給了就記成下次的預設。"""
        host = self._kb()
        target = str(target or self.settings.default_kb or "")
        choice = next((item for item in host.targets() if item["target"] == target), None)
        if choice is None:
            raise ValueError("請先選擇要加入哪個知識庫。")
        if not choice["writable"]:
            raise ValueError(f"不能加入「{choice['title']}」：{choice['reason']}")
        with self.lock:
            kblink.settle(self.store, host.job_state)
            links = self.store.kb_links()
            if any((links.get(rel) or {}).get("pending") for rel in rels):
                raise ValueError("上一次加入還沒完成。請先到整理進度確認或放棄，再加入新的內容。")
            folder, sent = kblink.export(self.store, rels, host.export_dir())
        job = host.submit(folder, target)  # 會檢查知識庫，不佔著筆記的鎖
        with self.lock:
            kblink.mark_sent(self.store, sent, target, choice["title"], job)
        if (self.settings.default_kb, self.settings.default_kb_title) != (target, choice["title"]):
            self._remember_kb(choice)
        self.changed()
        return {"kb": target, "title": choice["title"], "count": len(sent)}

    def set_add_after_save(self, enabled: bool) -> None:
        if self.settings.add_after_save != bool(enabled):
            self.settings.add_after_save = bool(enabled)
            self.save_settings()

    def kb_job_changed(self) -> None:
        """入庫的工作有了結果（合併、放棄）：更新紀錄，筆記本的狀態跟著變。由 ShellCore 呼叫。"""
        if self.kb is None or self._store is None:
            return
        with self.lock:
            changed = kblink.settle(self.store, self.kb.job_state)
        if changed:
            self.changed()

    def settings_changed(self, before: NoteSettings) -> None:
        """設定頁存檔之後由 ShellCore 呼叫。"""
        if self.settings.hotkey != before.hotkey or self.hotkey_error:
            self.apply_hotkey()
        self.changed()

    def model_changed(self) -> None:
        """模型設定改了：筆記助理下次用到時照新的設定啟動。"""
        self.assistant.reset()

    def notes_state(self) -> dict[str, Any]:
        return {
            "notes": self.store.list_notes(), "pages": self.store.list_pages(), "log": self.store.list_log()[:LOG_ROWS_FOR_UI],
            "trash": self.store.list_trash(), "canUndo": self.store.can_undo(), "dataDir": str(self.store.root),
            "reminders": self.store.list_reminders(), "now": datetime.now().strftime(DUE_FORMAT),
            "kbLinks": self.kb_links(),
            "kbDefault": {"target": self.settings.default_kb, "title": self.settings.default_kb_title},
            "addAfterSave": self.settings.add_after_save and bool(self.settings.default_kb),
        }

    def category_folder(self, name: str) -> Path:
        return self.store.path("notes", Path(str(name)).name)
