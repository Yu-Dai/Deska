"""回答讀過的頁面是什麼時候入庫的。

畫面把這一輪模型用 ReadWiki 讀過的頁面交過來，這裡查出每一頁的來源最近一次入庫的日期，
讓使用者看得出答案是根據多久以前的資料；本機複本落後共享位置時也一併提醒。
"""
from __future__ import annotations

import datetime
import json
import time
from typing import Any

from . import kbmanager, links, sourcelist

OLD_DAYS = 365          # 來源超過這麼久沒有再入庫，就標示「較舊」
MAX_PAGES = 20          # 一則回答最多列幾頁
_CACHE_SECONDS = 30     # 重看舊對話時每則回答都會來問一次，同一個知識庫的紀錄短時間內不重讀
_dates: dict[str, tuple[float, dict[str, str]]] = {}


def normalize(kb: str, ref: str) -> tuple[str, str]:
    """ReadWiki 接受好幾種寫法（[[分類/名稱]]、wiki/分類/名稱.md、知識庫:分類/名稱），整理成（知識庫代號, 頁面代號）。"""
    text = str(ref or "").strip().removeprefix("[[").removesuffix("]]").split("|")[0].split("#")[0].strip()
    if ":" in text and "/" not in text.split(":", 1)[0]:
        kb, text = text.split(":", 1)
    text = text.strip().strip("/").removeprefix("wiki/").removesuffix(".md")
    return str(kb or "").strip(), text


def _page_dates(kb: kbmanager.KnowledgeBase) -> dict[str, str]:
    cached = _dates.get(kb.target)
    if cached and time.time() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    dates: dict[str, str] = {}
    described = sourcelist.describe(kb)
    for source in described.get("sources", []) if described.get("ok") else []:
        for page in source["pages"]:
            dates[page] = max(dates.get(page, ""), source["date"])
    _dates[kb.target] = (time.time(), dates)
    return dates


def facts(reads: list[dict[str, Any]], today: datetime.date | None = None) -> dict[str, Any]:
    """reads：這一輪每次 ReadWiki 的參數（kb 可以沒有，pages 是字串或陣列）。
    回傳 pages：[{kb, title, page, date, old}]（知識庫裡真的有的才列），notes：要提醒使用者的話。"""
    today = today or datetime.date.today()
    mounted, _ = kbmanager.list_knowledge_bases()
    usable = {kb.name: kb for kb in mounted if kb.enabled and not kb.problem}
    wanted: list[tuple[str, str]] = []
    for read in reads if isinstance(reads, list) else []:
        if not isinstance(read, dict):
            continue
        pages = read.get("pages")
        for ref in pages if isinstance(pages, list) else [pages]:
            pair = normalize(str(read.get("kb") or ""), ref)
            if pair[1] and pair not in wanted:
                wanted.append(pair)
    listed: list[dict[str, Any]] = []
    for name, page in wanted[:MAX_PAGES]:
        matches, _, error = links.resolve(f"wiki/{page}.md", name)
        if error:
            break
        for match in matches:
            kb = usable.get(match.kb)
            if kb is None or any(item["kb"] == kb.name and item["page"] == page for item in listed):
                continue
            date = _page_dates(kb).get(page, "")
            old = False
            try:
                old = bool(date) and (today - datetime.date.fromisoformat(date[:10])).days > OLD_DAYS
            except ValueError:
                pass
            listed.append({"kb": kb.name, "title": kb.title or kb.name, "page": page, "date": date[:10], "old": old})
    notes = []
    for name in dict.fromkeys(item["kb"] for item in listed):
        kb = usable[name]
        state = kbmanager.link_state(kb.target) if kb.kind == "local" else None
        if state and state["behind"] > 0:
            notes.append(f"「{kb.title or kb.name}」的共享位置有 {state['behind']} 筆更新還沒取回，這裡讀到的可能不是最新的。到設定頁的知識庫分頁按「更新」。")
    return {"ok": True, "pages": listed, "notes": notes}


def owner_of(kb_name: str) -> str:
    """知識庫的擁有者（kb.json 的 owner）。讀不到就回空字串。"""
    mounted, _ = kbmanager.list_knowledge_bases()
    kb = next((item for item in mounted if item.name == kb_name), None)
    if kb is None:
        return ""
    text = links.read_text(links.Match(kb=kb.name, title=kb.title, kind=kb.kind, root=kb.target, path="kb.json"))
    try:
        return str(json.loads(text or "{}").get("owner") or "")
    except ValueError:
        return ""


def correction_text(note: str, pages: list[str], question: str, author: str, today: datetime.date | None = None) -> str:
    """使用者對回答的更正，寫成一份可以入庫的來源。開頭那段是給整理模型看的：這不是新主題，是要改現有的頁面。"""
    today = today or datetime.date.today()
    lines = [
        "# 內容更正", "",
        "> 這份文件是使用者對知識庫現有內容的更正，不是新的主題。整理時請修改下面「有錯的頁面」裡對應的內容，把錯的改成正確的，"
        "並把這份文件加進那些頁面的來源；不要為這份更正另外開新頁面。先搜尋知識庫，其他頁面如果也寫了同一個錯誤的內容，一併更正；和這項更正無關的內容不要動。", "",
        f"- 提出的人：{author or '未填'}", f"- 日期：{today.isoformat()}",
    ]
    if pages:
        lines += ["", "## 有錯的頁面", "", *[f"- {page}" for page in pages]]
    lines += ["", "## 更正內容", "", note.strip()]
    if question.strip():
        lines += ["", "## 當時問的問題", "", question.strip()]
    return "\n".join(lines) + "\n"
