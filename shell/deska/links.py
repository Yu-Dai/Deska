"""把回答裡的相對連結對到知識庫裡真正的檔案。

模型寫來源時用的是知識庫內的相對路徑（uart/baud-rate、wiki/uart/baud-rate.md、raw/spec.md）。
不要求模型改寫絕對路徑（它反而容易寫錯），由這裡到已掛載的知識庫裡找。
"""
from __future__ import annotations

import base64
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from . import kbmanager

EXTERNAL_SCHEMES = ("http", "https", "mailto")
TEXT_SUFFIXES = (".md", ".markdown", ".txt")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp")
MAX_TEXT_BYTES = 2_000_000
MAX_IMAGE_BYTES = 20_000_000
GIT_TIMEOUT_SECONDS = 20
_CREATE_NO_WINDOW = 0x08000000


@dataclass
class Match:
    kb: str        # 知識庫代號
    title: str     # 知識庫名稱
    kind: str      # local 或 shared
    root: str      # 本機資料夾，或共享儲存庫的位置
    path: str      # 知識庫內的相對路徑（用 / 分隔）

    def as_dict(self) -> dict:
        return {"kb": self.kb, "title": self.title, "path": self.path}


def is_external(href: str) -> bool:
    return urlsplit(href.strip()).scheme.lower() in EXTERNAL_SCHEMES


def clean(href: str) -> str:
    """去掉 #錨點、?參數與開頭的 ./、../、/，回傳知識庫內的相對路徑。空字串表示這不是一個檔案連結。"""
    text = unquote(href.strip()).replace("\\", "/")
    for mark in ("#", "?"):
        text = text.split(mark, 1)[0]
    if len(text) > 1 and text[1] == ":" or text.startswith("file:"):
        return ""
    parts = [part for part in PurePosixPath(text).parts if part not in ("/", ".", "..")]
    return "/".join(parts)


def candidates(path: str, base: str = "") -> list[str]:
    """一條相對路徑可能指的幾個位置，依可能性排列。base 是連結所在頁面的資料夾（頁面之間互相連結時用）。"""
    stems = [path]
    if base:
        stems.insert(0, f"{base}/{path}")
    found: list[str] = []
    for stem in stems:
        for prefix in ("", "wiki/", "raw/"):
            for suffix in ("", ".md"):
                item = f"{prefix}{stem}{suffix}"
                if item not in found:
                    found.append(item)
    return found


def _git(root: str, *args: str) -> tuple[int, bytes]:
    try:
        done = subprocess.run(  # noqa: S603, S607 - 固定的 git 指令，參數以清單傳遞
            ["git", "--git-dir", root, *args], capture_output=True, timeout=GIT_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return 1, b""
    return done.returncode, done.stdout


def _exists(kb: kbmanager.KnowledgeBase, path: str) -> bool:
    if kb.kind == "local":
        target = (Path(kb.target) / path)
        return target.is_file()
    # 共享知識庫是一個沒有工作目錄的儲存庫：直接問 git 這個檔案在不在。
    return _git(kb.target, "cat-file", "-e", f"HEAD:{path}")[0] == 0


def resolve(href: str, only_kb: str = "", base: str = "") -> tuple[list[Match], list[str], str]:
    """回傳（找到的檔案, 找過的相對路徑, 錯誤訊息）。每個知識庫最多回傳一個（最可能的那一個）。"""
    path = clean(href)
    if not path:
        return [], [], "這個連結不是知識庫裡的檔案"
    listed, error = kbmanager.list_knowledge_bases()
    if error:
        return [], [], error
    usable = [kb for kb in listed if kb.enabled and not kb.problem]
    # 路徑開頭就是知識庫代號時（sample-uart/uart/baud-rate），只在那個知識庫裡找。
    head, _, rest = path.partition("/")
    named = next((kb for kb in usable if kb.name == head), None) if rest else None
    if named is not None and not only_kb:
        only_kb, path = named.name, rest
    tried = candidates(path, base)
    matches: list[Match] = []
    for kb in usable:
        if only_kb and kb.name != only_kb:
            continue
        hit = next((item for item in tried if _exists(kb, item)), None)
        if hit:
            matches.append(Match(kb.name, kb.title, kb.kind, kb.target, hit))
    return matches, tried, ""


def read_text(match: Match) -> str | None:
    """讀出檔案的文字。太大或不是文字時回傳 None。"""
    if match.kind == "local":
        target = Path(match.root) / match.path
        try:
            if target.stat().st_size > MAX_TEXT_BYTES:
                return None
            return target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    code, output = _git(match.root, "show", f"HEAD:{match.path}")
    if code != 0 or len(output) > MAX_TEXT_BYTES:
        return None
    return output.decode("utf-8", errors="replace")


def local_file(match: Match) -> Path | None:
    return Path(match.root) / match.path if match.kind == "local" else None


_IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml", ".bmp": "image/bmp"}


def image_url(match: Match) -> str | None:
    """畫面可以直接顯示的圖片位址。本機知識庫給檔案位址；共享知識庫的檔案不在這台電腦上，從共享位置讀出來包成 data: 位址。"""
    mime = _IMAGE_MIME.get(PurePosixPath(match.path).suffix.lower())
    if mime is None:
        return None
    local = local_file(match)
    if local is not None:
        return local.as_uri()
    code, output = _git(match.root, "show", f"HEAD:{match.path}")
    if code != 0 or len(output) > MAX_IMAGE_BYTES:
        return None
    return f"data:{mime};base64,{base64.b64encode(output).decode('ascii')}"
