"""金鑰的保存。Windows 上用 DPAPI 加密：只有同一個 Windows 使用者在同一台電腦上能解開。

其他作業系統只用於開發與測試，沒有加密，存檔內容會標成 plain: 開頭以便辨認。
"""
from __future__ import annotations

import base64
import sys

_DPAPI_PREFIX = "dpapi:"
_PLAIN_PREFIX = "plain:"
IS_ENCRYPTED = sys.platform == "win32"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    crypt32 = ctypes.windll.crypt32
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)):
        raise OSError("DPAPI 呼叫失敗：這份金鑰可能是在另一個 Windows 帳號或另一台電腦上儲存的")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)


def protect(secret: str) -> str:
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    if IS_ENCRYPTED:
        return _DPAPI_PREFIX + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return _PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(stored: str) -> str:
    """解不開時回傳空字串，讓使用者重新輸入，而不是讓整個程式起不來。"""
    if not stored:
        return ""
    try:
        if stored.startswith(_DPAPI_PREFIX):
            return _dpapi(base64.b64decode(stored[len(_DPAPI_PREFIX):]), False).decode("utf-8")
        if stored.startswith(_PLAIN_PREFIX):
            return base64.b64decode(stored[len(_PLAIN_PREFIX):]).decode("utf-8")
    except (OSError, ValueError, AttributeError):
        return ""
    return ""
