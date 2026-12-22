"""知識庫掛載的管理。全部透過 llm-wiki 的 kb 指令完成，這裡不自己改設定檔的內容。"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from . import paths

COMMAND_TIMEOUT_SECONDS = 120
_CREATE_NO_WINDOW = 0x08000000
_ENTRY = re.compile(r"^- (?P<name>.+?)  (?P<kind>本機|共享|無效)  (?P<rest>.+)$")
_DETAIL = re.compile(r"^(?P<target>.+?)  （(?P<title>.*)，機密等級 (?P<level>\w+)）$")
_SECTION_ENABLED = "已掛載"
_SECTION_DISABLED = "已停用"
_UNKNOWN_NAME = "（代號不明）"
_PROBLEM_PREFIX = "[有問題] "
_TITLE_PREFIX = "名稱："
# llm-wiki 對「格式比這個程式新」的知識庫給的原因（packages/llm-wiki/src/core/kbjson.js）。
_NEWER_FORMAT = re.compile(r"格式是第 (\d+) 版，這個程式只讀得懂到第 (\d+) 版")


@dataclass
class KnowledgeBase:
    name: str
    kind: str  # "local" 本機資料夾；"shared" 共享儲存庫
    target: str
    title: str
    confidentiality: str
    enabled: bool
    problem: str
    note: str
    # 這個知識庫是用比較新的程式建立的（格式第幾版）。0 表示沒有這個問題。
    needs_update: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class KbResult:
    ok: bool
    message: str


def ensure_config() -> None:
    """kb 指定 --config 時不會自動建立設定檔，所以由這裡建立空的。"""
    config = paths.wiki_config_file()
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"max_confidentiality": "internal", "knowledge_bases": []}, indent=2) + "\n", encoding="utf-8")


def _run(*args: str) -> KbResult:
    node = paths.node_exe()
    script = paths.kb_cli_script()
    if not node or not script.exists():
        return KbResult(False, f"找不到知識庫工具（llm-wiki）。預期位置：{script}")
    ensure_config()
    try:
        done = subprocess.run(  # noqa: S603 - 內附的 node 與固定的腳本，參數以清單傳遞，不經過 shell
            [node, str(script), "--config", str(paths.wiki_config_file()), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return KbResult(False, "知識庫工具沒有在時限內完成。共享資料夾可能連不上，請確認網路後再試")
    output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    return KbResult(done.returncode == 0, output)


def parse_mount_list(text: str) -> list[KnowledgeBase]:
    """解析 kb mount list 的輸出。認不得的行直接略過，不會讓清單整個失敗。"""
    found: list[KnowledgeBase] = []
    enabled = True
    for line in text.splitlines():
        if line.startswith(_SECTION_ENABLED):
            enabled = True
        elif line.startswith(_SECTION_DISABLED):
            enabled = False
        elif line.startswith("- "):
            entry = _ENTRY.match(line)
            if not entry:
                continue
            detail = _DETAIL.match(entry["rest"])
            name = entry["name"]
            found.append(KnowledgeBase(
                name="" if name == _UNKNOWN_NAME else name,
                kind="shared" if entry["kind"] == "共享" else "local",
                target=(detail["target"] if detail else entry["rest"]).strip(),
                title=detail["title"] if detail else "",
                confidentiality=detail["level"] if detail else "",
                enabled=enabled, problem="", note="",
            ))
        elif line.startswith("    ") and found:
            extra = line.strip()
            if extra.startswith(_PROBLEM_PREFIX):
                found[-1].problem = extra[len(_PROBLEM_PREFIX):]
                newer = _NEWER_FORMAT.search(found[-1].problem)
                found[-1].needs_update = int(newer.group(1)) if newer else 0
            elif extra.startswith(_TITLE_PREFIX) and found[-1].problem:
                found[-1].title = extra[len(_TITLE_PREFIX):]
            else:
                found[-1].note = extra
    return found


def list_knowledge_bases() -> tuple[list[KnowledgeBase], str]:
    """回傳（清單, 錯誤訊息）。成功時錯誤訊息是空字串。"""
    result = _run("mount", "list")
    if not result.ok:
        return [], result.message
    return parse_mount_list(result.message), ""


def add(path: str, trust: bool = False) -> KbResult:
    target = path.strip().strip('"')
    if not target:
        return KbResult(False, "請填入知識庫資料夾，或共享資料夾上 .git 結尾的路徑")
    return _run("mount", "add", target, *(["--trust"] if trust else []))


def trust(place: str) -> KbResult:
    """把一個位置加進 git 的信任清單（網路磁碟機上的儲存庫，git 常以無法確認擁有者為由拒絕讀取）。"""
    return _run("trust", place)


def set_enabled(target: str, enabled: bool) -> KbResult:
    return _run("mount", "enable" if enabled else "disable", target)


def remove(target: str) -> KbResult:
    return _run("mount", "remove", target)


# ---- 建立知識庫、取得共享知識庫的可編輯複本 ----

CONFIDENTIALITY_LEVELS = ("public", "internal", "confidential")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _git(*args: str, cwd: str | None = None) -> tuple[int, str]:
    try:
        done = subprocess.run(  # noqa: S603, S607 - 固定的 git 指令，參數以清單傳遞
            ["git", "-c", "core.quotepath=false", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        return 1, str(err)
    return done.returncode, (done.stdout or done.stderr).strip()


def git_identity() -> dict[str, str]:
    """git 用來標示 commit 作者的名稱與信箱。建立知識庫與入庫都需要。"""
    return {"name": _git("config", "--global", "user.name")[1] if _git("config", "--global", "user.name")[0] == 0 else "",
            "email": _git("config", "--global", "user.email")[1] if _git("config", "--global", "user.email")[0] == 0 else ""}


def set_git_identity(name: str, email: str) -> str:
    """寫進這個 Windows 使用者的 git 設定。成功回傳空字串。只在原本沒有設定時由建立表單呼叫。"""
    name, email = name.strip(), email.strip()
    if not name or "@" not in email:
        return "請填寫 git 的名稱，以及含有 @ 的電子郵件（會記錄在知識庫的每一筆變更上）"
    for key, value in (("user.name", name), ("user.email", email)):
        code, output = _git("config", "--global", key, value)
        if code != 0:
            return f"無法寫入 git 設定：{output}"
    return ""


def default_folder(name: str) -> str:
    return str(paths.knowledge_home() / name) if name else str(paths.knowledge_home())


def create(folder: str, name: str, title: str, description: str, owner: str, category: str, confidentiality: str) -> KbResult:
    """建立新的知識庫（kb init）並掛載。欄位的正確性由 kb 檢查，這裡只先擋掉明顯的問題，訊息比較好懂。"""
    fields = {"代號": name, "名稱": title, "一句話描述": description, "擁有者": owner, "分類": category}
    missing = [label for label, value in fields.items() if not value.strip()]
    if missing:
        return KbResult(False, f"還沒填：{'、'.join(missing)}")
    if not _SLUG.match(name.strip()) or not _SLUG.match(category.strip()):
        return KbResult(False, "代號與分類只能用小寫英數與連字號，例如 uart-driver")
    if confidentiality not in CONFIDENTIALITY_LEVELS:
        return KbResult(False, "機密等級只能是 public、internal、confidential 其中之一")
    identity = git_identity()
    if not identity["name"] or not identity["email"]:
        return KbResult(False, "git 還沒設定名稱與電子郵件，無法建立知識庫。請在下方填寫")
    target = Path(folder.strip() or default_folder(name.strip()))
    if target.exists() and any(target.iterdir()):
        return KbResult(False, f"{target} 已經存在而且不是空的，請換一個資料夾")
    target.parent.mkdir(parents=True, exist_ok=True)
    made = _run("init", str(target), "--name", name.strip(), "--title", title.strip(), "--description", description.strip(),
                "--owner", owner.strip(), "--category", category.strip(), "--confidentiality", confidentiality)
    if not made.ok:
        return made
    mounted = add(str(target))
    if not mounted.ok:
        return KbResult(False, f"知識庫已建立在 {target}，但沒有掛載成功：{mounted.message}")
    return KbResult(True, str(target))


def clone_shared(remote: str, folder: str, trust: bool = False) -> KbResult:
    """把共享知識庫取回成可以編輯的本機複本，並把掛載從唯讀的共享位置換成這個複本。"""
    target = Path(folder.strip())
    if not folder.strip():
        return KbResult(False, "請選擇要放複本的資料夾")
    if target.exists() and any(target.iterdir()):
        return KbResult(False, f"{target} 已經存在而且不是空的，請換一個資料夾")
    target.parent.mkdir(parents=True, exist_ok=True)
    cloned = _run("clone", remote, str(target), *(["--trust"] if trust else []))
    if not cloned.ok:
        return cloned
    # 先移除共享的掛載再加入複本：兩者代號相同，不能同時掛載。加入失敗就把原本的掛載加回去。
    removed = remove(remote)
    mounted = add(str(target))
    if not mounted.ok:
        if removed.ok:
            add(remote, trust)
        return KbResult(False, f"複本已取回到 {target}，但沒有掛載成功：{mounted.message}")
    return KbResult(True, str(target))


# ---- 共享：分享、更新、推送、維護金鑰 ----

_KEY_LINE = re.compile(r"^(?:新的)?維護金鑰：(\S+)$", re.MULTILINE)
_UNTRUSTED_MARK = "git 拒絕讀取這個位置的儲存庫"


def _in(root: str, *args: str) -> KbResult:
    return _run("--kb", root, *args)


def link_state(root: str) -> dict | None:
    """這個本機知識庫和共享位置的關係，只看本機已知的狀態（不連共享資料夾，很快，離線也能用）。沒有共享位置回傳 None。
    key：none 沒有維護金鑰、unlocked 已解鎖、locked 要輸入金鑰才能入庫與推送。"""
    code, origin = _git("-C", root, "remote", "get-url", "origin")
    if code != 0 or not origin:
        return None
    ahead = behind = 0
    code, counts = _git("-C", root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if code == 0 and len(counts.split()) == 2:
        ahead, behind = (int(part) for part in counts.split())
    required = _git("-C", root, "config", "--local", "--get", "kb.maintainRequired")[1] == "true"
    unlocked = _git("-C", root, "config", "--local", "--get", "kb.maintainUnlocked")[0] == 0
    return {"origin": origin, "ahead": ahead, "behind": behind, "reachable": None, "error": "",
            "key": "none" if not required else "unlocked" if unlocked else "locked"}


def check_remote(root: str) -> dict | None:
    """連到共享位置看最新的狀態（會比較慢，共享資料夾連不上時要等到逾時）。沒有共享位置回傳 None。"""
    result = _in(root, "remote", "--json")
    if not result.ok:
        return None
    try:
        info = json.loads(result.message.splitlines()[-1])
    except (ValueError, IndexError):
        return None
    if not info.get("origin"):
        return None
    return {"origin": info["origin"], "ahead": int(info.get("ahead") or 0), "behind": int(info.get("behind") or 0),
            "reachable": bool(info.get("reachable")), "error": str(info.get("error") or ""), "key": str(info.get("key") or "none")}


def share_target(folder: str, name: str) -> str:
    """共享位置的慣例路徑：<共享資料夾>/<代號>.git。使用者已經填到 .git 結尾就照用。"""
    folder = folder.strip().strip('"')
    if not folder:
        return ""
    return folder if folder.lower().endswith(".git") else str(Path(folder) / f"{name}.git")


def share(root: str, folder: str, trust: bool = False) -> tuple[KbResult, str]:
    """第一次把本機知識庫放上共享資料夾。回傳（結果, 維護金鑰）；金鑰只有這一次拿得到。"""
    kb = find_local(root)
    if kb is None or not kb.name:
        return KbResult(False, "找不到這個本機知識庫，可能已經被移除"), ""
    target = share_target(folder, kb.name)
    if not target:
        return KbResult(False, "請選擇共享資料夾"), ""
    result = _in(root, "share", target)
    if not result.ok and trust and _UNTRUSTED_MARK in result.message:
        # git 以無法確認擁有者為由拒絕（常見於網路磁碟機）：使用者勾了信任，就把位置加進信任清單再做一次。
        for place in (target, str(Path(target).parent)):
            if Path(place).exists() and _run("trust", place).ok:
                break
        result = _in(root, "share", target)
    if not result.ok:
        return result, ""
    found = _KEY_LINE.search(result.message)
    return KbResult(True, target), found.group(1) if found else ""


def push(root: str) -> KbResult:
    return _in(root, "push")


def pull(root: str) -> KbResult:
    return _in(root, "pull")


def unlock(root: str, key: str) -> KbResult:
    return _in(root, "unlock", key.strip())


def key_check(remote: str, key: str) -> KbResult:
    return _run("key", "check", remote, key.strip())


def renew_key(root: str) -> tuple[KbResult, str]:
    """換一把新的維護金鑰（或替還沒有金鑰的共享位置設定第一把）。回傳（結果, 新金鑰）。"""
    result = _in(root, "key", "new")
    found = _KEY_LINE.search(result.message) if result.ok else None
    if result.ok and not found:
        return KbResult(False, f"金鑰已經更換，但讀不到新的金鑰：{result.message}"), ""
    return result, found.group(1) if found else ""


def kb_command(*args: str) -> str:
    """給使用者自己在終端機執行的 kb 指令。打包後電腦上沒有 kb 這個指令，所以寫出內附程式的完整路徑。"""
    node, script = paths.node_exe() or "node", paths.kb_cli_script()
    return " ".join([f'"{node}"', f'"{script}"', *args])


def unpushed(root: str) -> dict | None:
    """這個本機知識庫有沒有還沒推送到共享位置的變更。沒有共享位置或沒有未推送的變更回傳 None。
    只看本機已知的狀態，不連共享資料夾，所以很快，離線也能用。"""
    code, origin = _git("-C", root, "remote", "get-url", "origin")
    if code != 0 or not origin:
        return None
    code, count = _git("-C", root, "rev-list", "--count", "@{upstream}..HEAD")
    if code != 0:
        # 還沒有上游分支（剛 kb share 之前）或其他狀況：不提醒。
        return None
    try:
        ahead = int(count)
    except ValueError:
        return None
    if ahead <= 0:
        return None
    change_dir = f'cd /d "{root}"' if os.name == "nt" else f'cd "{root}"'
    return {"count": ahead, "origin": origin, "path": root, "commands": [change_dir, kb_command("push")]}


# ---- 刪除本機知識庫 ----

_MIN_PATH_PARTS = 3  # 例如 C:\Users\x：比這更淺的路徑（磁碟根目錄、使用者資料夾）一律不刪


def find_local(target: str) -> KnowledgeBase | None:
    """在掛載清單裡找這個本機知識庫。只有清單裡的才能刪，不接受任意路徑。"""
    found, _ = list_knowledge_bases()
    wanted = os.path.normcase(os.path.abspath(target))
    return next((kb for kb in found if kb.kind == "local" and os.path.normcase(os.path.abspath(kb.target)) == wanted), None)


def delete_info(target: str) -> dict:
    """刪除前給使用者看的資訊：位置、有幾頁、有沒有還沒推送的變更。"""
    kb = find_local(target)
    if kb is None:
        return {"ok": False, "message": "找不到這個本機知識庫，可能已經被移除"}
    root = Path(kb.target)
    pages = sum(1 for _ in (root / "wiki").rglob("*.md")) if (root / "wiki").is_dir() else 0
    sources = sum(1 for item in (root / "raw").rglob("*") if item.is_file() and item.name != ".gitkeep") if (root / "raw").is_dir() else 0
    return {"ok": True, "name": kb.name, "title": kb.title or kb.name, "path": str(root), "pages": pages, "sources": sources,
            "unpushed": unpushed(kb.target), "recycle": os.name == "nt"}


def _move_to_trash(folder: Path) -> str:
    """把資料夾移到資源回收筒（Windows），誤刪時還救得回來。成功回傳空字串，失敗回傳原因。"""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class FileOperation(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                        ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                        ("lpszProgressTitle", wintypes.LPCWSTR)]

        fo_delete, allow_undo, no_confirmation, silent, no_error_ui = 0x0003, 0x0040, 0x0010, 0x0004, 0x0400
        # 路徑清單要用兩個結尾的空字元表示結束。
        operation = FileOperation(None, fo_delete, str(folder) + "\0\0", None, allow_undo | no_confirmation | silent | no_error_ui, False, None, None)
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        if code != 0 or operation.fAnyOperationsAborted or folder.exists():
            return f"Windows 沒有完成刪除（代碼 {code}）。可能有程式正在使用裡面的檔案"
        return ""
    # 其他作業系統只用於開發與測試：移到 Deska 資料夾底下的 trash。
    import shutil
    import time

    trash = paths.data_dir() / "trash"
    trash.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(folder), str(trash / f"{folder.name}-{time.strftime('%Y%m%d-%H%M%S')}"))
    except OSError as err:
        return str(err)
    return ""


def delete(target: str, typed_name: str) -> KbResult:
    """刪除本機知識庫：先從清單移除，再把資料夾移到資源回收筒。

    typed_name 是使用者在確認對話框裡親手輸入的代號，必須和知識庫的代號完全一樣，避免誤按。
    呼叫前，使用這個知識庫的服務要先停掉或重啟（由 shellcore 處理），否則檔案可能被佔用。"""
    kb = find_local(target)
    if kb is None:
        return KbResult(False, "找不到這個本機知識庫，可能已經被移除")
    if not kb.name or typed_name.strip() != kb.name:
        return KbResult(False, f"輸入的代號不對。要刪除請輸入：{kb.name}")
    root = Path(kb.target).resolve()
    if len(root.parts) < _MIN_PATH_PARTS or not (root / "kb.json").exists() or root == Path.home().resolve():
        return KbResult(False, f"{root} 看起來不是一個獨立的知識庫資料夾，為了安全不刪除。請自行確認後手動處理")
    removed = remove(kb.target)
    if not removed.ok:
        return KbResult(False, f"無法從清單移除：{removed.message}")
    problem = _move_to_trash(root)
    if problem:
        return KbResult(False, f"已經從清單移除，但資料夾沒有刪掉：{problem}。請關閉正在使用它的程式後，自己刪除 {root}")
    where = "資源回收筒" if os.name == "nt" else "Deska 資料夾的 trash"
    return KbResult(True, f"已刪除「{kb.title or kb.name}」，資料夾在{where}，需要時可以還原")


def supported_format() -> int:
    """這個 Deska 內附的 llm-wiki 讀得懂的知識庫格式（第幾版）。讀不到時回傳 0。"""
    constants = paths.kb_cli_script().parents[1] / "core" / "constants.js"
    try:
        found = re.search(r"SUPPORTED_SCHEMA_VERSIONS\s*=\s*\[([^\]]*)\]", constants.read_text(encoding="utf-8"))
    except OSError:
        return 0
    numbers = [int(item) for item in re.findall(r"\d+", found.group(1))] if found else []
    return max(numbers, default=0)
