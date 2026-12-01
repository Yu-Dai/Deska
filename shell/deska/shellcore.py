"""殼層的行為：什麼時候顯示哪個視窗、通知怎麼出現、設定與知識庫變更後要做什麼。

這裡不直接碰 pywebview 或 Win32。視窗操作透過 Ui 介面完成，所以整個流程可以在任何平台上測試。
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Protocol

from . import __version__, kbmanager, paths
from . import settings as settings_module
from .client import ApiError
from .modeltest import test_model
from .service import AgentService, ServiceError
from .settings import AFTER_SEND_ORB, AFTER_SEND_STAY, Settings
from .tasks import STATUS_FAILED, Coordinator, Task

log = logging.getLogger("deska")

WINDOW_INPUT = "input"
WINDOW_ORB = "orb"
WINDOW_VIEWER = "viewer"
WINDOW_CHAT = "chat"
WINDOW_SETTINGS = "settings"


class Ui(Protocol):
    def show(self, name: str) -> None: ...
    def hide(self, name: str) -> None: ...
    def emit(self, name: str, event: str, payload: Any) -> None: ...
    def set_input_height(self, height: int) -> None: ...
    def pick_folder(self) -> str | None: ...
    def set_hotkey(self, hotkey: str) -> str | None: ...
    def set_tray_state(self, running: int, unread: int) -> None: ...


class ShellCore:
    def __init__(self, ui: Ui) -> None:
        self.ui = ui
        self.settings: Settings = settings_module.load(paths.settings_file())
        self.service = AgentService(on_log=lambda line: log.info("agent: %s", line))
        self.coordinator = Coordinator(self.service, lambda: self.settings)
        self.coordinator.on_event = self._on_session_event
        self.coordinator.on_activity = lambda running: self._publish_activity()
        self.coordinator.on_finished = self._on_finished
        self._chat_session: str | None = None
        self._chat_visible = False
        self._view: dict[str, Any] | None = None
        self._unread: set[str] = set()
        self._last_failed = False
        self._service_error: str | None = None
        self._hotkey_error: str | None = None
        self._initial_tab: str | None = None
        self._restart_lock = threading.Lock()

    # ---- 啟動與結束 ----

    def start(self) -> None:
        kbmanager.ensure_config()
        self._hotkey_error = self.ui.set_hotkey(self.settings.window.hotkey)
        if self.settings.model.is_configured:
            # 先把服務開起來，第一次提問就不用等。失敗不擋啟動，問題會顯示在設定頁。
            threading.Thread(target=self._start_service_quietly, name="deska-service-start", daemon=True).start()
        else:
            self.open_settings("model")

    def _start_service_quietly(self) -> None:
        try:
            self.coordinator.client()
            self._service_error = None
        except ServiceError as err:
            self._service_error = str(err)
            log.warning("服務啟動失敗：%s", err)
        self._publish_state()

    def shutdown(self) -> None:
        self.coordinator.stop()

    # ---- 視窗 ----

    def show_input(self) -> None:
        self.ui.show(WINDOW_INPUT)
        self.ui.emit(WINDOW_INPUT, "shown", {})

    def hide_window(self, name: str) -> None:
        if name not in (WINDOW_INPUT, WINDOW_ORB, WINDOW_VIEWER, WINDOW_CHAT, WINDOW_SETTINGS):
            return
        self.ui.hide(name)
        if name == WINDOW_CHAT:
            self._chat_visible = False
            self._refresh_orb()

    def open_chat(self, session_id: str | None) -> None:
        target = session_id or self.coordinator.latest_session_id()
        self._chat_session = target
        if target:
            self._mark_read(target)
        self._chat_visible = True
        self.ui.show(WINDOW_CHAT)
        self.ui.emit(WINDOW_CHAT, "open-session", {"sessionId": target})
        self.ui.hide(WINDOW_INPUT)
        self._refresh_orb()

    def open_viewer(self, payload: dict[str, Any]) -> None:
        """把一張圖（流程圖的 SVG 或圖片網址）放到可以縮放的大視窗。"""
        self._view = payload
        self.ui.show(WINDOW_VIEWER)
        self.ui.emit(WINDOW_VIEWER, "view", payload)

    def current_view(self) -> dict[str, Any] | None:
        return self._view

    def open_settings(self, tab: str | None = None) -> None:
        self._initial_tab = tab
        self.ui.show(WINDOW_SETTINGS)
        if tab:
            self.ui.emit(WINDOW_SETTINGS, "select-tab", {"tab": tab})

    # ---- 提問 ----

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload.get("text") or "")
        session_id = payload.get("sessionId") or None
        from_chat = session_id is not None or payload.get("fromChat") is True
        try:
            new_id = self.coordinator.submit(text, payload.get("images") or [], payload.get("files") or [], session_id)
        except ServiceError as err:
            self._service_error = str(err)
            self._publish_state()
            return {"ok": False, "error": str(err)}
        except ApiError as err:
            return {"ok": False, "error": f"送出失敗：{err}"}
        except OSError as err:
            return {"ok": False, "error": f"連不上背景服務：{err}。請稍後再試，或到設定頁確認"}
        self._service_error = None
        self._unread.discard(new_id)
        mode = self.settings.window.after_send
        if from_chat:
            self._chat_session = new_id
            if mode != AFTER_SEND_STAY:
                # 追問也一樣縮起，讓使用者回去做自己的事。
                self.ui.hide(WINDOW_CHAT)
                self._chat_visible = False
        else:
            self.ui.hide(WINDOW_INPUT)
            if mode == AFTER_SEND_STAY:
                # 不收起：輸入框換成聊天面板，直接在面板上看回答。
                self.open_chat(new_id)
        self._refresh_orb()
        return {"ok": True, "sessionId": new_id}

    def load_session(self, session_id: str) -> dict[str, Any]:
        try:
            snapshot = self.coordinator.snapshot(session_id)
        except (ServiceError, ApiError, OSError) as err:
            return {"ok": False, "error": f"讀取這段對話失敗：{err}"}
        self._chat_session = session_id
        self._mark_read(session_id)
        return {"ok": True, **snapshot}

    def list_sessions(self) -> dict[str, Any]:
        try:
            sessions = self.coordinator.sessions()
        except (ServiceError, ApiError, OSError) as err:
            return {"ok": False, "error": f"讀取對話紀錄失敗：{err}"}
        for item in sessions:
            item["unread"] = item["id"] in self._unread
        return {"ok": True, "sessions": sessions}

    def interrupt(self, session_id: str) -> bool:
        try:
            return self.coordinator.interrupt(session_id)
        except (ServiceError, ApiError, OSError):
            return False

    # ---- 事件 ----

    def _on_session_event(self, session_id: str, event: dict[str, Any]) -> None:
        if session_id == self._chat_session:
            self.ui.emit(WINDOW_CHAT, "session-event", {"sessionId": session_id, "event": event})

    def _on_finished(self, task: Task, message: str) -> None:
        # 使用者正看著這段對話時不算未讀。
        watching = self._chat_visible and task.session_id == self._chat_session
        if watching:
            self.coordinator.mark_read(task.session_id)
        else:
            self._last_failed = task.status == STATUS_FAILED
            self._unread.add(task.session_id)
        self._publish_activity()

    def activity(self) -> dict[str, Any]:
        return {"running": self.coordinator.running_count(), "unread": len(self._unread), "failed": self._last_failed}

    def _publish_activity(self) -> None:
        state = self.activity()
        self.ui.emit(WINDOW_ORB, "activity", state)
        self.ui.set_tray_state(state["running"], state["unread"])
        self._refresh_orb()

    def _refresh_orb(self) -> None:
        """呼吸圖示只在「設定為呼吸圖示」、聊天面板沒開著、而且有事可看（工作中或有未讀）時出現。"""
        state = self.activity()
        wanted = (self.settings.window.after_send == AFTER_SEND_ORB and not self._chat_visible
                  and (state["running"] > 0 or state["unread"] > 0))
        if wanted:
            self.ui.show(WINDOW_ORB)
        else:
            self.ui.hide(WINDOW_ORB)

    def _mark_read(self, session_id: str) -> None:
        self._unread.discard(session_id)
        self.coordinator.mark_read(session_id)
        if not self._unread:
            self._last_failed = False
        state = self.activity()
        self.ui.emit(WINDOW_ORB, "activity", state)
        self.ui.set_tray_state(state["running"], state["unread"])

    def orb_click(self) -> None:
        self.open_chat(None)

    # ---- 設定 ----

    def state(self) -> dict[str, Any]:
        tab, self._initial_tab = self._initial_tab, None
        return {
            "version": __version__, "settings": self.settings.public_dict(), "initialTab": tab,
            "serviceError": self._service_error, "warnings": list(self.service.warnings), "hotkeyError": self._hotkey_error,
        }

    def _publish_state(self) -> None:
        self.ui.emit(WINDOW_SETTINGS, "state", {
            "serviceError": self._service_error, "warnings": list(self.service.warnings), "hotkeyError": self._hotkey_error,
        })

    def save_settings(self, update: dict[str, Any]) -> dict[str, Any]:
        merged = settings_module.apply_update(self.settings, update if isinstance(update, dict) else {})
        problems = settings_module.validate(merged)
        if problems:
            return {"ok": False, "problems": problems}
        model_changed = merged.model != self.settings.model
        hotkey_changed = merged.window.hotkey != self.settings.window.hotkey
        self.settings = merged
        settings_module.save(paths.settings_file(), merged)
        if hotkey_changed:
            self._hotkey_error = self.ui.set_hotkey(merged.window.hotkey)
        if model_changed:
            self._restart_service()
        self._refresh_orb()
        return {"ok": True, "state": self.state()}

    def test_model(self, update: dict[str, Any]) -> dict[str, Any]:
        candidate = settings_module.apply_update(self.settings, update if isinstance(update, dict) else {})
        ok, message = test_model(candidate.model)
        return {"ok": ok, "message": message}

    def _restart_service(self) -> None:
        """模型設定或知識庫掛載變了就重啟服務。沒設定好模型時只停掉，等使用者補齊。"""
        with self._restart_lock:
            if not self.settings.model.is_configured:
                self.service.stop()
                return
            try:
                self.coordinator.restart_service()
                self._service_error = None
            except ServiceError as err:
                self._service_error = str(err)
        self._publish_state()

    # ---- 知識庫 ----

    def kb_list(self) -> dict[str, Any]:
        found, error = kbmanager.list_knowledge_bases()
        if error:
            return {"ok": False, "error": error}
        return {"ok": True, "knowledgeBases": [kb.as_dict() for kb in found]}

    def _kb_change(self, result: kbmanager.KbResult) -> dict[str, Any]:
        if result.ok:
            # 掛載設定要重啟知識庫服務才生效。放到背景做，設定頁不用等；進行中的回答會接續。
            threading.Thread(target=self._restart_service, name="deska-service-restart", daemon=True).start()
        return {"ok": result.ok, "message": result.message}

    def kb_add(self, path: str, trust: bool) -> dict[str, Any]:
        return self._kb_change(kbmanager.add(str(path or ""), bool(trust)))

    def kb_set_enabled(self, target: str, enabled: bool) -> dict[str, Any]:
        return self._kb_change(kbmanager.set_enabled(str(target), bool(enabled)))

    def kb_remove(self, target: str) -> dict[str, Any]:
        return self._kb_change(kbmanager.remove(str(target)))
