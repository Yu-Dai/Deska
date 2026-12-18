"""把一份來源從知識庫移除：不需要模型判斷的部分。

移除一份來源要動到的頁面分兩種：只引用這份來源的頁面整頁刪除；還引用其他來源的頁面，只拿掉出自這份來源的內容
（這一種要模型讀過才知道哪些句子出自哪份來源）。這裡負責分類、刪頁、把其他頁面連到被刪頁面的連結拿掉。
最後的收尾（刪來源檔、清紀錄、重建索引、commit）由 kb source remove 做。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import briefs

_PROVENANCE = ".kb/provenance.json"
_LINE_REF = re.compile(r"^(raw/.+):L\d+(?:-L\d+)?$")
_SECTION_REF = re.compile(r"^(raw/[^#]+)#.+$")
_LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]")
_LIST_ITEM_ONLY_LINKS = re.compile(r"^\s*[-*+]\s*$")


def ref_path(reference: str) -> str:
    """來源引用指到哪個檔案，例如 raw/spec.md#3.2 → raw/spec.md。寫法不對的回傳原文。"""
    reference = reference.strip()
    found = _LINE_REF.match(reference) or _SECTION_REF.match(reference)
    return found[1] if found else reference


def _pages(root: str) -> dict[str, str]:
    """頁面代號 → 內容。"""
    base, found = Path(root) / "wiki", {}
    for path in sorted(base.glob("*/*.md")) if base.is_dir() else []:
        try:
            found[f"{path.parent.name}/{path.stem}"] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return found


def known(root: str, source: str) -> bool:
    """這份來源在不在知識庫裡：檔案還在，或來源紀錄裡有它。"""
    if (Path(root) / source).is_file():
        return True
    try:
        return source in json.loads((Path(root) / _PROVENANCE).read_text(encoding="utf-8")).get("sources", {})
    except (OSError, ValueError):
        return False


def citing(root: str, source: str) -> tuple[list[str], list[str]]:
    """引用這份來源的頁面：（只引用它的, 還引用其他來源的）。"""
    sole, shared = [], []
    for page, text in _pages(root).items():
        cited = [ref_path(reference) for reference in briefs.page_sources(text)]
        if source in cited:
            (sole if all(path == source for path in cited) else shared).append(page)
    return sole, shared


def page_refs(root: str, page: str, source: str) -> list[str]:
    """這一頁引用這份來源的哪些位置。"""
    try:
        text = (Path(root) / "wiki" / f"{page}.md").read_text(encoding="utf-8")
    except OSError:
        return []
    return [reference for reference in dict.fromkeys(briefs.page_sources(text)) if ref_path(reference) == source]


def _title(text: str, fallback: str) -> str:
    found = re.search(r"^title:\s*(.+?)\s*$", text, re.M)
    return found[1].strip("\"'") if found else fallback


def page_title(root: str, page: str) -> str:
    try:
        return _title((Path(root) / "wiki" / f"{page}.md").read_text(encoding="utf-8"), page)
    except OSError:
        return page


def delete_pages(root: str, pages: list[str]) -> dict[str, str]:
    """刪除這些頁面。回傳 代號 → 標題（之後把連到它們的連結換成文字時用）。"""
    titles = {}
    for page in pages:
        path = Path(root) / "wiki" / f"{page}.md"
        try:
            titles[page] = _title(path.read_text(encoding="utf-8"), page)
            path.unlink()
        except OSError:
            continue
        if not any(path.parent.iterdir()):
            path.parent.rmdir()
    return titles


def unlink(root: str, gone: dict[str, str]) -> list[str]:
    """把其他頁面裡連到已刪除頁面的 [[連結]] 換成文字；整個清單項目只剩那個連結時，整行拿掉。回傳改過的頁面。"""
    changed = []
    for page, text in _pages(root).items():
        lines, touched = [], False
        for line in text.split("\n"):
            if not any(found[1].strip() in gone for found in _LINK.finditer(line)):
                lines.append(line)
                continue
            touched = True
            if _LIST_ITEM_ONLY_LINKS.match(_LINK.sub(lambda found: "" if found[1].strip() in gone else found[0], line)):
                continue
            lines.append(_LINK.sub(lambda found: ((found[2] or "").strip() or gone[found[1].strip()]) if found[1].strip() in gone else found[0], line))
        if touched:
            (Path(root) / "wiki" / f"{page}.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
            changed.append(page)
    return changed


def existing_pages(root: str) -> set[str]:
    return set(_pages(root))
