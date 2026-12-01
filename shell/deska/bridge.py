"""介面頁面可以呼叫的方法（pywebview 的 js_api）。

每個公開方法都對應 ui/js 裡的一個 Deska.call('名稱', …)。這一層只做轉接與防呆：
任何例外都要變成介面看得懂的回傳值，不能讓頁面的 Promise 無聲無息地失敗。
"""
from __future__ import annotations

import logging
from typing import Any

from .shellcore import ShellCore

log = logging.getLogger("deska")


class Api:
    def __init__(self, core: ShellCore) -> None:
        # 底線開頭：pywebview 只會把不是底線開頭的成員暴露給頁面。
        self._core = core

    # 提問與對話
    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._core.submit(payload if isinstance(payload, dict) else {})
        except Exception as err:  # noqa: BLE001 - 見模組說明
            log.exception("submit 失敗")
            return {"ok": False, "error": f"送出時發生未預期的錯誤：{err}"}

    def load_session(self, session_id: str) -> dict[str, Any]:
        return self._core.load_session(str(session_id))

    def list_sessions(self) -> dict[str, Any]:
        return self._core.list_sessions()

    def interrupt(self, session_id: str) -> bool:
        return self._core.interrupt(str(session_id))

    def chat_ready(self) -> dict[str, Any]:
        return {"sessionId": self._core._chat_session}  # noqa: SLF001 - 同一個套件內的轉接

    # 視窗
    def hide_window(self, name: str) -> None:
        self._core.hide_window(str(name))

    def resize_input(self, height: Any) -> None:
        try:
            self._core.ui.set_input_height(int(height))
        except (TypeError, ValueError):
            pass

    def open_chat(self, session_id: str | None = None) -> None:
        self._core.open_chat(session_id or None)

    def open_settings(self, tab: str | None = None) -> None:
        self._core.open_settings(tab or None)

    def orb_click(self) -> None:
        self._core.orb_click()

    def get_activity(self) -> dict[str, Any]:
        return self._core.activity()

    def get_toast(self) -> dict[str, Any] | None:
        return self._core.current_toast()

    def toast_action(self, action: str, session_id: str | None = None) -> None:
        self._core.toast_action(str(action), session_id or None)

    # 設定
    def get_state(self) -> dict[str, Any]:
        return self._core.state()

    def save_settings(self, update: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._core.save_settings(update)
        except Exception as err:  # noqa: BLE001
            log.exception("save_settings 失敗")
            return {"ok": False, "problems": [f"儲存時發生未預期的錯誤：{err}"]}

    def test_model(self, update: dict[str, Any]) -> dict[str, Any]:
        return self._core.test_model(update)

    # 知識庫
    def kb_list(self) -> dict[str, Any]:
        return self._core.kb_list()

    def kb_add(self, path: str, trust: bool = False) -> dict[str, Any]:
        return self._core.kb_add(path, trust)

    def kb_set_enabled(self, target: str, enabled: bool) -> dict[str, Any]:
        return self._core.kb_set_enabled(target, enabled)

    def kb_remove(self, target: str) -> dict[str, Any]:
        return self._core.kb_remove(target)

    def kb_browse(self) -> str | None:
        return self._core.ui.pick_folder()
