"""從 wiki-maintain 技能取出入庫時真正需要的章節，直接放進交辦給模型的任務裡。

整份技能是寫給「有終端機、能開 subagent、由人主導」的環境用的；入庫服務裡的模型只扮演作者或檢查者，
只需要「規則」加上自己那個角色的步驟。只給需要的部分，模型不會被無關的指示誤導，也省下每段對話載入技能的那一輪。

章節是靠標題找的。找不到時直接報錯、不退回載入整份技能：技能改了標題就該在這裡被發現並修正，
悄悄退回只會把問題蓋掉。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import paths

SKILL_NAME = "wiki-maintain"
# 要取的章節標題（不含 # 號）。技能改了這些標題時，這裡要跟著改。
HEADING_RULES = "規則"
HEADING_AUTHOR = "處理一份來源的步驟（ingest）"
HEADING_CHECKER = "檢查者的步驟"
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


class SkillError(Exception):
    """技能檔不存在，或找不到需要的章節。訊息寫明是哪個檔案、缺哪個標題、怎麼修。"""


@dataclass
class SkillParts:
    rules: str
    author: str
    checker: str


def skill_file() -> Path:
    return paths.wiki_skills_dir() / SKILL_NAME / "SKILL.md"


def _sections(text: str) -> dict[str, str]:
    """標題 → 該章節的內容（含標題那一行，到下一個同級或更高級的標題為止，所以子章節會包含在內）。"""
    lines = text.splitlines()
    headings = [(index, len(match[1]), match[2]) for index, line in enumerate(lines) if (match := _HEADING.match(line))]
    found: dict[str, str] = {}
    for position, (start, level, title) in enumerate(headings):
        end = next((index for index, other_level, _ in headings[position + 1:] if other_level <= level), len(lines))
        found.setdefault(title, "\n".join(lines[start:end]).strip())
    return found


def load() -> SkillParts:
    path = skill_file()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise SkillError(f"找不到 wiki-maintain 技能：{path}。入庫需要它。請確認 llm-wiki 的 skills 資料夾裡有 wiki-maintain/SKILL.md") from err
    sections = _sections(text)
    missing = [title for title in (HEADING_RULES, HEADING_AUTHOR, HEADING_CHECKER) if title not in sections]
    if missing:
        available = "、".join(f"「{title}」" for title in sections) or "（沒有任何標題）"
        raise SkillError(
            f"wiki-maintain 技能（{path}）裡找不到這些章節標題：{'、'.join(f'「{title}」' for title in missing)}。"
            f"Deska 靠標題取出要給模型的內容。請把技能裡對應的標題改回這個名稱，或修改 Deska 的 shell/deska/skillparts.py 讓兩邊一致。"
            f"技能目前的標題有：{available}"
        )
    return SkillParts(rules=sections[HEADING_RULES], author=sections[HEADING_AUTHOR], checker=sections[HEADING_CHECKER])
