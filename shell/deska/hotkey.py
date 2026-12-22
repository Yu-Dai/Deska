"""全域熱鍵。用 Win32 的 RegisterHotKey，不裝鍵盤掛鉤。

parse_hotkey 是純函式，任何平台都能呼叫（設定驗證與測試會用到）；
HotkeyListener 只在 Windows 上運作。
"""
from __future__ import annotations

import sys
import threading
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 1

_MODIFIERS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
_NAMED_KEYS = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "`": 0xC0, ";": 0xBA, "/": 0xBF,
}
_FIRST_FUNCTION_KEY = 0x70
_FUNCTION_KEY_COUNT = 24


def parse_hotkey(text: str) -> tuple[int, int]:
    """把 "Ctrl+Alt+Space" 轉成 (修飾鍵, 虛擬鍵碼)。格式不對時丟出說明原因的 ValueError。"""
    parts = [part.strip().lower() for part in text.split("+") if part.strip()]
    if not parts:
        raise ValueError("熱鍵是空的，請填例如 Ctrl+Alt+Space")
    modifiers = 0
    key: int | None = None
    for part in parts:
        if part in _MODIFIERS:
            modifiers |= _MODIFIERS[part]
            continue
        if key is not None:
            raise ValueError(f"熱鍵「{text}」有兩個以上的主要按鍵，只能有一個（其餘要是 Ctrl、Alt、Shift、Win）")
        if len(part) == 1 and (part.isascii() and part.isalnum()):
            key = ord(part.upper())
        elif part in _NAMED_KEYS:
            key = _NAMED_KEYS[part]
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= _FUNCTION_KEY_COUNT:
            key = _FIRST_FUNCTION_KEY + int(part[1:]) - 1
        else:
            raise ValueError(f"熱鍵「{text}」裡的「{part}」不是認得的按鍵")
    if key is None:
        raise ValueError(f"熱鍵「{text}」只有修飾鍵，還要加一個主要按鍵，例如 Space")
    is_function_key = _FIRST_FUNCTION_KEY <= key < _FIRST_FUNCTION_KEY + _FUNCTION_KEY_COUNT
    if modifiers == 0 and not is_function_key:
        # F1–F24 平常打字用不到，可以單獨當熱鍵；其他按鍵單獨用會讓打字時一直跳出視窗。
        raise ValueError(f"熱鍵「{text}」至少要有一個修飾鍵（Ctrl、Alt、Shift、Win），否則會蓋掉一般打字（F1–F12 可以單獨用）")
    return modifiers, key


class HotkeyListener:
    """在自己的執行緒註冊熱鍵並等待。RegisterHotKey 與訊息迴圈必須在同一個執行緒。"""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self.error: str | None = None

    def start(self, hotkey: str) -> str | None:
        """註冊熱鍵。成功回傳 None；失敗回傳原因（例如被其他程式佔用），程式仍可繼續用系統匣操作。"""
        self.stop()
        if sys.platform != "win32":
            self.error = "全域熱鍵只支援 Windows"
            return self.error
        try:
            modifiers, key = parse_hotkey(hotkey)
        except ValueError as err:
            self.error = str(err)
            return self.error
        self.error = None
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, args=(modifiers, key, hotkey), name="deska-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3)
        return self.error

    def stop(self) -> None:
        if self._thread and self._thread.is_alive() and self._thread_id:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=2)
        self._thread = None
        self._thread_id = 0

    def _run(self, modifiers: int, key: int, label: str) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, modifiers | MOD_NOREPEAT, key):
            self.error = f"熱鍵 {label} 註冊失敗，可能已被其他程式使用。請到設定換一組"
            self._ready.set()
            return
        self._ready.set()
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and message.wParam == HOTKEY_ID:
                    try:
                        self._on_trigger()
                    except Exception:  # noqa: BLE001 - 回呼出錯不能讓熱鍵執行緒結束
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)
