"""開機自動啟動：寫在目前使用者的登錄檔（Run），不需要系統管理員權限。只有 Windows 有作用。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger("deska")

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "Deska"


def launch_command() -> str:
    """開機時要執行的指令。打包後是 Deska.exe 本身；開發時用不會跳出黑色視窗的 pythonw 執行啟動檔。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    runner = Path(sys.executable).with_name("pythonw.exe")
    script = Path(__file__).resolve().parents[1] / "run_deska.py"
    return f'"{runner if runner.exists() else sys.executable}" "{script}"'


def apply(enabled: bool) -> str | None:
    """設定或取消開機自動啟動。失敗時回傳原因。

    每次啟動都會照設定重寫一次：Deska 資料夾搬到別的位置後，登錄檔裡的路徑才會跟著更新。"""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(key, _RUN_NAME)
                except FileNotFoundError:
                    pass
    except OSError as err:
        log.warning("無法設定開機自動啟動", exc_info=True)
        return f"開機自動啟動沒有設定成功：{err}"
    return None
