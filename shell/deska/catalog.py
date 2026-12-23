"""放進問答服務系統提示的「知識庫清單」（每個知識庫有哪些頁面：標題與一句摘要，沒有內文）。

讓模型一開始就知道有哪些知識庫、裡面有哪些頁面，常常可以跳過搜尋直接讀對的頁面。
但系統提示每一次模型呼叫都會重送，所以有預算上限，每個知識庫依大小分三級：

  full     完整目錄：每一頁的代號、標題、一句話摘要（小的知識庫）
  outline  分類大綱：分類名稱與頁數（頁數多，或完整目錄會超過預算）
  name     只有代號與名稱（讀不到目錄，例如共享知識庫還沒下載；或連大綱都放不下）

頁數門檻沿用 llm-wiki 的 GetWikiInfo：超過 100 頁就只列大綱。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import kbmanager, paths

FLAT_MAX_PAGES = 100            # 與 llm-wiki 的 indexFlatMaxPages 相同
BUDGET_RATIO = 0.15             # 目錄最多佔上下文長度的比例
DEFAULT_BUDGET_TOKENS = 8_000   # 沒填上下文長度時的預算
# 估算用：中英混合時一個 token 大約 2 個字元。寧可高估用量，不要撐爆上下文。
CHARS_PER_TOKEN = 2
LEVEL_FULL, LEVEL_OUTLINE, LEVEL_NAME = "full", "outline", "name"
_PAGE_LINE = re.compile(r"^- \[\[(?P<id>[^\]|]+)\]\]\s*(?P<rest>.*)$")
_UNSAFE_CACHE_CHARS = re.compile(r"[^A-Za-z0-9._-]")


# watched：上次整理目錄時看了哪些 index.md；written：當時這些檔案的狀態。
_state: dict = {"watched": [], "written": None}


@dataclass
class Entry:
    name: str
    title: str
    categories: dict[str, list[str]] = field(default_factory=dict)  # 分類 → 該分類的頁面行（已是要輸出的文字）
    description: str = ""   # kb.json 的 description：這個知識庫在講什麼
    level: str = LEVEL_NAME

    @property
    def pages(self) -> int:
        return sum(len(lines) for lines in self.categories.values())

    def render(self, level: str | None = None) -> str:
        level = level or self.level
        head = f"## 知識庫 {self.name}：{self.title}" + (f" — {self.description}" if self.description else "")
        if level == LEVEL_FULL:
            body = [f"分類 {category}：\n" + "\n".join(lines) for category, lines in self.categories.items()]
            return "\n".join([f"{head}（共 {self.pages} 頁）", *body])
        if level == LEVEL_OUTLINE:
            outline = "、".join(f"{category}（{len(lines)} 頁）" for category, lines in self.categories.items())
            return f"{head}（共 {self.pages} 頁，頁面太多，這裡只列分類；用搜尋找頁面）\n分類：{outline}"
        return f"{head}（頁面沒有列在這裡；用搜尋找頁面）"


def parse_index(text: str) -> dict[str, list[str]]:
    """解析 kb 產生的 index.md：## 分類 底下是「- [[分類/名稱]] 標題 — 摘要」。"""
    categories: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = categories.setdefault(line[3:].strip(), [])
        elif current is not None:
            page = _PAGE_LINE.match(line)
            if page:
                current.append(f"- {page['id']}：{page['rest'].strip()}")
    return {category: lines for category, lines in categories.items() if lines}


def _cache_dir() -> Path:
    """共享知識庫的本機快取位置，算法與 wiki MCP 相同。"""
    try:
        config = json.loads(paths.wiki_config_file().read_text(encoding="utf-8"))
        configured = str(config.get("cache_dir") or "").strip()
    except (OSError, ValueError, AttributeError):
        configured = ""
    if configured:
        return (paths.wiki_config_file().parent / configured).resolve()
    return Path(os.environ.get("LLM_WIKI_CACHE") or Path.home() / ".llm-wiki" / "cache")


def _root_of(kb: kbmanager.KnowledgeBase) -> Path:
    if kb.kind == "local":
        return Path(kb.target)
    base = _UNSAFE_CACHE_CHARS.sub("_", re.sub(r"\.git$", "", Path(re.sub(r"[\\/]+$", "", kb.target)).name, flags=re.IGNORECASE)) or "kb"
    return _cache_dir() / f"{base}-{hashlib.sha1(kb.target.encode('utf-8')).hexdigest()[:8]}"  # noqa: S324 - 只是資料夾名稱


def budget_chars(context_length: int | None) -> int:
    tokens = int(context_length * BUDGET_RATIO) if context_length else DEFAULT_BUDGET_TOKENS
    return tokens * CHARS_PER_TOKEN


def plan(entries: list[Entry], budget: int) -> list[Entry]:
    """決定每個知識庫用哪一級，讓總長度不超過預算。超過時從最佔空間的開始降級。"""
    for entry in entries:
        if entry.pages == 0:
            entry.level = LEVEL_NAME
        else:
            entry.level = LEVEL_FULL if entry.pages <= FLAT_MAX_PAGES else LEVEL_OUTLINE

    def total() -> int:
        return sum(len(entry.render()) for entry in entries)

    for level, lower in ((LEVEL_FULL, LEVEL_OUTLINE), (LEVEL_OUTLINE, LEVEL_NAME)):
        while total() > budget:
            candidates = [entry for entry in entries if entry.level == level]
            if not candidates:
                break
            max(candidates, key=lambda entry: len(entry.render())).level = lower
    return entries


def collect() -> list[Entry]:
    found, error = kbmanager.list_knowledge_bases()
    if error:
        return []
    entries = []
    watched: list[Path] = []
    _state["watched"] = watched
    for kb in found:
        if not kb.enabled or not kb.name or kb.problem:
            continue
        index = _root_of(kb) / "index.md"
        watched.append(index)
        try:
            categories = parse_index(index.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            categories = {}
        try:
            description = str(json.loads((_root_of(kb) / "kb.json").read_text(encoding="utf-8")).get("description") or "").strip()
        except (OSError, ValueError, AttributeError):
            description = ""
        entries.append(Entry(name=kb.name, title=kb.title or kb.name, categories=categories, description=description))
    return entries


def build(context_length: int | None) -> str:
    """產生要放進系統提示的目錄。沒有掛載任何知識庫時回傳空字串。"""
    entries = plan(collect(), budget_chars(context_length))
    return "\n\n".join(entry.render() for entry in entries)


def write(context_length: int | None) -> Path:
    """把目錄寫成檔案交給問答服務。不用環境變數直接帶，是因為 Windows 的環境變數有長度上限。"""
    target = paths.data_dir() / "kb-catalog.md"
    target.write_text(build(context_length), encoding="utf-8")
    _state["written"] = fingerprint()
    return target


def fingerprint() -> str:
    """目前各知識庫目錄檔的狀態（修改時間與大小）。只看檔案資訊、不讀內容，可以常常呼叫。"""
    parts = []
    for index in _state["watched"]:
        try:
            info = index.stat()
            parts.append(f"{index}|{info.st_mtime_ns}|{info.st_size}")
        except OSError:
            parts.append(f"{index}|missing")
    return "\n".join(parts)


def is_stale() -> bool:
    """上次寫出目錄之後，有沒有知識庫的目錄檔變了（例如在 Deska 以外入庫，或共享知識庫同步到新版）。"""
    return _state["written"] is not None and fingerprint() != _state["written"]
