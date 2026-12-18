"""知識庫裡入庫過哪些來源：給設定頁與「加入我的知識庫」視窗看。

只列已經成功入庫並合併進知識庫的來源，資料取自知識庫自己的來源紀錄（.kb/provenance.json）。
原始檔的位置不在知識庫裡（知識庫存的是轉檔後的檔案），由 Deska 在合併時另外記在自己的資料夾；
這份紀錄是從有這個功能之後才開始記的，更早加入的來源沒有。
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from . import kbmanager, links, paths

log = logging.getLogger("deska")
_PROVENANCE = ".kb/provenance.json"
# 整包的套件地圖是程式產生的，不是使用者給的檔案。
_MAP_PREFIX = "raw/package-map-"
_lock = threading.Lock()


def _origins_file() -> Path:
    return paths.data_dir() / "source-origins.json"


def _load_origins() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(_origins_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember_origins(kb_root: str, origins: dict[str, str]) -> None:
    """合併後記下這些來源的原始檔位置（來源在 raw/ 裡的相對路徑 → 原始檔的完整路徑）。"""
    if not origins:
        return
    with _lock:
        data = _load_origins()
        data.setdefault(str(kb_root), {}).update(origins)
        try:
            _origins_file().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            log.exception("無法記下來源的原始檔位置")


def forget_origins(kb_root: str, names: list[str]) -> None:
    """來源從知識庫移除後，原始檔位置的紀錄也拿掉。"""
    if not names:
        return
    with _lock:
        data = _load_origins()
        known = data.get(str(kb_root), {})
        if not any(name in known for name in names):
            return
        for name in names:
            known.pop(name, None)
        try:
            _origins_file().write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            log.exception("無法更新來源的原始檔位置紀錄")


def _provenance(kb: kbmanager.KnowledgeBase) -> dict[str, Any] | None:
    if kb.kind == "local":
        try:
            text = (Path(kb.target) / _PROVENANCE).read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError:
            return None
    else:
        text = links.read_text(links.Match(kb=kb.name, title=kb.title, kind=kb.kind, root=kb.target, path=_PROVENANCE))
        if text is None:
            return {}
    try:
        return json.loads(text).get("sources", {})
    except ValueError:
        return None


def describe(kb: kbmanager.KnowledgeBase) -> dict[str, Any]:
    """一個知識庫的來源清單。讀不到紀錄時 ok 是 False。"""
    sources = _provenance(kb)
    if sources is None:
        return {"ok": False, "error": "讀不到這個知識庫的來源紀錄（.kb/provenance.json）"}
    origins = _load_origins().get(str(kb.target), {})
    listed, pages = [], set()
    for key, entry in sources.items():
        if key.startswith(_MAP_PREFIX) or not key.startswith("raw/"):
            continue
        ingests = entry.get("ingests", [])
        name = key[len("raw/"):]
        own = [page for page in entry.get("pages", [])]
        pages.update(own)
        listed.append({
            "path": name,
            "date": ingests[-1].get("date", "") if ingests else "",
            "times": len(ingests),
            "pages": own,
            "origin": origins.get(name, ""),
        })
    listed.sort(key=lambda item: item["path"].lower())
    return {
        "ok": True, "kb": kb.name, "title": kb.title or kb.name, "target": kb.target,
        "count": len(listed), "pages": len(pages), "last": max((item["date"] for item in listed), default=""),
        "sources": listed,
    }


def summary(kb: kbmanager.KnowledgeBase) -> dict[str, Any] | None:
    """列表上那一行小字用的：幾份來源、幾頁、最後更新日期。讀不到就不顯示。"""
    described = describe(kb)
    return {key: described[key] for key in ("count", "pages", "last")} if described["ok"] else None


def of_target(target: str) -> dict[str, Any]:
    found, error = kbmanager.list_knowledge_bases()
    if error:
        return {"ok": False, "error": error}
    kb = next((item for item in found if item.target == target), None)
    if kb is None:
        return {"ok": False, "error": "找不到這個知識庫"}
    return describe(kb)
