"""git 有沒有裝好、身分有沒有設定。導覽在第一步之前用它檢查，並協助使用者補上。

Deska 內附了 Node，唯一要使用者自己裝的是 git；不寫程式的同事通常沒有裝，也不知道要設定名字與 Email。
安裝程式放在哪裡由團隊預設設定檔（team-defaults.json）的 git_installer_dir 指定，Deska 只負責把那個資料夾打開。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import teamdefaults

_CREATE_NO_WINDOW = 0x08000000
_TIMEOUT_SECONDS = 15


def _usual_places() -> list[Path]:
    """Git for Windows 預設會裝在這幾個位置。剛裝好時，已經在執行的 Deska 的 PATH 還沒有它，所以要自己找。"""
    found = []
    for variable, tail in (("ProgramFiles", r"Git\cmd"), ("ProgramW6432", r"Git\cmd"), ("ProgramFiles(x86)", r"Git\cmd"),
                           ("LOCALAPPDATA", r"Programs\Git\cmd")):
        base = os.environ.get(variable)
        if base:
            found.append(Path(base) / tail)
    return found


def find_git() -> str | None:
    """git 的位置。PATH 上沒有、但在預設安裝位置找到時，把那個資料夾加進這個行程的 PATH，
    之後 Deska 自己與它啟動的問答服務執行 git 才找得到，不用重新啟動。"""
    git = shutil.which("git")
    if git:
        return git
    if os.name != "nt":
        return None
    for folder in _usual_places():
        if (folder / "git.exe").is_file():
            os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"
            return str(folder / "git.exe")
    return None


def _git(git: str, *args: str) -> tuple[int, str]:
    done = subprocess.run(  # noqa: S603 - 執行的是找到的 git，參數以清單傳遞
        [git, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=_TIMEOUT_SECONDS,
        stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    return done.returncode, (done.stdout or done.stderr).strip()


def _config(git: str, key: str) -> str:
    code, text = _git(git, "config", "--global", "--get", key)
    return text if code == 0 else ""


def state() -> dict[str, Any]:
    """導覽要顯示的狀態。ready 是 True 就不用顯示這一頁。"""
    installer = teamdefaults.git_installer_dir()
    git = find_git()
    if not git:
        return {"ok": True, "ready": False, "installed": False, "name": "", "email": "", "installerDir": installer}
    name, email = _config(git, "user.name"), _config(git, "user.email")
    return {"ok": True, "ready": bool(name and email), "installed": True, "name": name, "email": email, "installerDir": installer}


def set_identity(name: str, email: str) -> dict[str, Any]:
    """把名字與 Email 寫進這台電腦的 git 設定（全域）。失敗時回傳原因，不猜、不略過。"""
    name, email = name.strip(), email.strip()
    if not name:
        return {"ok": False, "message": "請填名字"}
    if "@" not in email or email.startswith("@") or email.endswith("@") or " " in email:
        return {"ok": False, "message": "Email 的格式不對，要像 name@example.com 這樣"}
    git = find_git()
    if not git:
        return {"ok": False, "message": "找不到 git，請先安裝再設定"}
    for key, value in (("user.name", name), ("user.email", email)):
        code, text = _git(git, "config", "--global", key, value)
        if code != 0:
            return {"ok": False, "message": f"設定 {key} 失敗：{text or f'git 結束碼 {code}'}"}
    return {"ok": True}


def open_installer_dir() -> dict[str, Any]:
    """用檔案總管打開放 Git 安裝程式的資料夾。"""
    folder = teamdefaults.git_installer_dir()
    if not folder:
        return {"ok": False, "message": "這份 Deska 沒有設定 Git 安裝程式的位置，請向 IT 或提供 Deska 的同事詢問"}
    if not Path(folder).is_dir():
        return {"ok": False, "message": f"打不開 {folder}：找不到這個位置。請確認已經連上公司網路、網路磁碟有掛上"}
    if os.name != "nt":
        return {"ok": False, "message": "只有 Windows 可以直接打開資料夾"}
    os.startfile(folder)  # noqa: S606 - 打開的是設定檔指定的資料夾
    return {"ok": True}
