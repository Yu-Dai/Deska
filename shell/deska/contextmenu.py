"""檔案總管的右鍵選單「加入我的知識庫」。

寫在目前使用者的登錄檔（HKEY_CURRENT_USER），不需要系統管理員權限，移除時也只刪自己加的機碼。
Windows 11 上，這種方式加入的項目會出現在右鍵選單的「顯示其他選項」裡。
"""
from __future__ import annotations

import sys
from pathlib import Path

MENU_LABEL = "加入我的知識庫"
_KEY_NAME = "DeskaAddToKnowledgeBase"
# * 是所有檔案，Directory 是資料夾。
_PARENTS = (r"Software\Classes\*\shell", r"Software\Classes\Directory\shell")


def launch_command() -> str:
    """右鍵選單要執行的指令。打包後是 Deska.exe；開發時用不會跳出主控台視窗的 pythonw。"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --add "%1"'
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    runner = Path(__file__).resolve().parents[1] / "run_deska.py"
    return f'"{windowless if windowless.exists() else python}" "{runner}" --add "%1"'


def is_supported() -> bool:
    return sys.platform == "win32"


def is_installed() -> bool:
    if not is_supported():
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_PARENTS[0]}\{_KEY_NAME}\command") as key:
            return winreg.QueryValue(key, None) == launch_command()
    except OSError:
        return False


def install() -> str:
    """加入右鍵選單。成功回傳空字串，失敗回傳原因。"""
    if not is_supported():
        return "右鍵選單只支援 Windows"
    import winreg

    from .appicon import app_icon

    icon = app_icon()
    try:
        for parent in _PARENTS:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{parent}\{_KEY_NAME}") as key:
                winreg.SetValue(key, None, winreg.REG_SZ, MENU_LABEL)
                # 選單項目左邊的圖示，和視窗用同一份（從 ui/assets/logo.png 轉出來的）。產生失敗就不顯示圖示。
                if icon:
                    winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{parent}\{_KEY_NAME}\command") as key:
                winreg.SetValue(key, None, winreg.REG_SZ, launch_command())
    except OSError as err:
        return f"無法寫入登錄檔：{err}"
    return ""


def refresh() -> None:
    """Deska 啟動時呼叫：右鍵選單已經加入的話重寫一次，舊版加入的項目才會補上圖示，換了 logo 也會跟著換。"""
    if not is_supported():
        return
    import winreg

    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_PARENTS[0]}\{_KEY_NAME}"))
    except OSError:
        return  # 沒有加入過，不主動加
    install()


def uninstall() -> str:
    if not is_supported():
        return "右鍵選單只支援 Windows"
    import winreg

    try:
        for parent in _PARENTS:
            for sub in (rf"{parent}\{_KEY_NAME}\command", rf"{parent}\{_KEY_NAME}"):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except FileNotFoundError:
                    pass
    except OSError as err:
        return f"無法修改登錄檔：{err}"
    return ""
