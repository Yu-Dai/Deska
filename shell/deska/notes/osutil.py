"""筆記用到的作業系統小功能：開資料夾、開網址、讀剪貼簿。

只有 Windows 上有完整功能；其他作業系統只用於開發與測試，做不到的就安靜地略過。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

log = logging.getLogger("deska")

IS_WINDOWS = sys.platform == "win32"
_CF_UNICODETEXT = 13


def open_folder(path: Path) -> None:
    if IS_WINDOWS:
        os.startfile(str(path))  # noqa: S606 - 路徑來自使用者自己的筆記資料夾


def reveal_file(path: Path) -> None:
    """在檔案總管中顯示並選取這個檔案。"""
    if IS_WINDOWS:
        subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603, S607


def open_url(url: str) -> None:
    if url.lower().startswith(("http://", "https://")):
        webbrowser.open(url)


def _html_fragment(raw: bytes) -> str:
    """剪貼簿的「HTML Format」開頭有一段說明，StartFragment 與 EndFragment 是內容所在的位元組位置。"""
    try:
        header = raw[:400].decode("ascii", errors="ignore")
        start = int(header.split("StartFragment:")[1].split()[0])
        end = int(header.split("EndFragment:")[1].split()[0])
        return raw[start:end].decode("utf-8", errors="replace")
    except (IndexError, ValueError):
        return ""


def read_clipboard() -> dict[str, str] | None:
    """讀剪貼簿的文字與 HTML。讀不到（或不是 Windows）回傳 None，介面會改用瀏覽器自己的方式讀。"""
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalSize.argtypes = [wintypes.HANDLE]
        html_format = user32.RegisterClipboardFormatW("HTML Format")
        if not user32.OpenClipboard(None):
            return None
        try:
            result = {"text": "", "html": ""}
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if handle:
                pointer = kernel32.GlobalLock(handle)
                if pointer:
                    result["text"] = ctypes.wstring_at(pointer)
                    kernel32.GlobalUnlock(handle)
            handle = user32.GetClipboardData(html_format) if html_format else None
            if handle:
                pointer = kernel32.GlobalLock(handle)
                if pointer:
                    result["html"] = _html_fragment(ctypes.string_at(pointer, kernel32.GlobalSize(handle)))
                    kernel32.GlobalUnlock(handle)
            return result
        finally:
            user32.CloseClipboard()
    except Exception:  # noqa: BLE001 - 讀不到就交給介面處理
        log.warning("無法讀取剪貼簿", exc_info=True)
        return None
