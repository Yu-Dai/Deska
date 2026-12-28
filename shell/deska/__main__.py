"""進入點：python -m deska（開發）或打包後的 Deska.bat（它用內附的 pythonw.exe 執行 run_deska.py）。"""
from __future__ import annotations

import argparse
import logging
import os
from logging.handlers import RotatingFileHandler

from . import __version__, paths, singleinstance

LOG_MAX_BYTES = 1_000_000


def main() -> int:
    parser = argparse.ArgumentParser(prog="deska", description="Deska 知識庫助理")
    parser.add_argument("--ask", action="store_true", help="啟動後（或對已在執行的 Deska）叫出輸入框")
    parser.add_argument("--note", action="store_true", help="叫出隨手記")
    parser.add_argument("--notebook", action="store_true", help="開啟筆記本")
    parser.add_argument("--settings", action="store_true", help="開啟設定頁")
    parser.add_argument("--add", nargs="+", metavar="路徑", help="把檔案或資料夾加入知識庫（會開啟選擇知識庫的視窗）")
    parser.add_argument("--install-menu", action="store_true", help="在檔案總管的右鍵選單加入「加入我的知識庫」")
    parser.add_argument("--uninstall-menu", action="store_true", help="移除右鍵選單的項目")
    parser.add_argument("--check", action="store_true", help="檢查這台電腦的環境並產生報告，不啟動 Deska")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()

    if args.check:
        from . import envcheck

        return envcheck.main()

    if args.install_menu or args.uninstall_menu:
        from . import contextmenu

        problem = contextmenu.install() if args.install_menu else contextmenu.uninstall()
        print(problem or "完成")
        return 1 if problem else 0

    if args.add:
        command = {"action": "add", "paths": [os.path.abspath(path) for path in args.add]}
    elif args.settings:
        command = {"action": "settings"}
    elif args.ask:
        command = {"action": "ask"}
    elif args.note or args.notebook:
        command = {"action": "note" if args.note else "notebook"}
    else:
        command = {"action": "show"}

    if not singleinstance.acquire():
        # 已經有一個 Deska 在執行（或正在啟動）：把要做的事交給它。
        singleinstance.hand_off(command)
        return 0

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(paths.log_file(), maxBytes=LOG_MAX_BYTES, backupCount=2, encoding="utf-8")],
    )
    from . import winapp  # 延後匯入：pywebview 只有真的要開視窗時才需要

    pending = [] if command["action"] == "show" else [command]
    winapp.run_with_commands(pending)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
