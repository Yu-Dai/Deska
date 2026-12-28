"""這一份 Deska 是什麼時候打包的。版本號相同的兩份打包，靠它分辨新舊。

打包腳本會在資源資料夾（Deska.exe 旁邊的 _internal）寫一個 build-info.json；開發時沒有這個檔案，就只顯示版本號。
"""
from __future__ import annotations

import json

from . import __version__, paths

FILE_NAME = "build-info.json"


def built() -> str:
    """打包時間（例如 2026-12-28 17:05）。沒有檔案或讀不懂回傳空字串：這只是顯示用的資訊。"""
    try:
        value = json.loads((paths.resource_root() / FILE_NAME).read_text(encoding="utf-8-sig")).get("built")
    except (OSError, ValueError, AttributeError):
        return ""
    return value.strip() if isinstance(value, str) else ""


def label() -> str:
    """給人看的版本：0.1.0（2026-12-28 17:05 打包）。"""
    when = built()
    return f"{__version__}（{when} 打包）" if when else __version__
