"""進入點：python -m deska（開發）或打包後的 Deska.exe。"""
from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler

from . import __version__, paths, singleinstance

LOG_MAX_BYTES = 1_000_000


def main() -> int:
    parser = argparse.ArgumentParser(prog="deska", description="Deska 知識庫助理")
    parser.add_argument("--ask", action="store_true", help="啟動後（或對已在執行的 Deska）叫出輸入框")
    parser.add_argument("--settings", action="store_true", help="開啟設定頁")
    parser.add_argument("--check", action="store_true", help="檢查這台電腦的環境並產生報告，不啟動 Deska")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.check:
        from . import envcheck

        return envcheck.main()

    command = {"action": "settings" if args.settings else "ask"}
    if singleinstance.send_to_running(command):
        return 0

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(paths.log_file(), maxBytes=LOG_MAX_BYTES, backupCount=2, encoding="utf-8")],
    )
    from . import winapp  # 延後匯入：pywebview 只有真的要開視窗時才需要

    pending = [command] if (args.ask or args.settings) else []
    winapp.run_with_commands(pending)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
