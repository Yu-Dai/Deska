"""Deska 的圖示（.ico）。視窗標題列、工作列、檔案總管的右鍵選單都用這一份。"""
from __future__ import annotations

import logging

from . import paths

log = logging.getLogger(__name__)
ICON_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)]


def app_icon() -> str | None:
    """Windows 要 .ico 格式，所以從 ui/assets/logo.png 轉一份放在使用者資料夾，回傳它的路徑。
    換了 logo.png 之後重新啟動就會跟著換。轉檔失敗時回傳 None，使用的地方會改用預設圖示或不顯示圖示。"""
    try:
        from PIL import Image

        source = paths.ui_dir() / "assets" / "logo.png"
        target = paths.data_dir() / "app.ico"
        if not target.exists() or target.stat().st_mtime < source.stat().st_mtime:
            Image.open(source).convert("RGBA").save(target, format="ICO", sizes=ICON_SIZES)
        return str(target)
    except Exception:  # noqa: BLE001 - 圖示只是外觀，失敗不影響功能
        log.warning("無法產生圖示", exc_info=True)
        return None
