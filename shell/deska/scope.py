"""提問範圍：這場對話要查哪些地方。

範圍是一串文字：知識庫代號，加上兩種記號——「!kb」這場對話不查知識庫（只用 MCP）、「!tool:代號」這場對話不用這個 MCP。
空的清單代表全部都查、MCP 全部可用。實際的限制在 Agent 服務那一層做（範圍外的知識庫當作不存在，關掉的工具不提供給模型），
這裡只負責三件事：整理畫面送來的清單、記住上次用過的範圍、讀出一段對話目前的範圍給畫面顯示。
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import paths

_LAST_FILE = "scope-last.json"
_SESSION_FILE = "scope.json"   # 與 agent/tools/scope.ts 寫的檔名、格式相同
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")
NO_KB_MARK = "!kb"
TOOL_OFF_PREFIX = "!tool:"


def clean(value: Any) -> list[str]:
    """畫面送來的範圍：只留不重複的非空字串。不是清單就當成全部。"""
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        name = item.strip() if isinstance(item, str) else ""
        if name and name not in names:
            names.append(name)
    return names


def tools_off(entries: list[str]) -> list[str]:
    return [item[len(TOOL_OFF_PREFIX):] for item in entries if item.startswith(TOOL_OFF_PREFIX)]


def keep_known(entries: list[str], kb_names: set[str], tool_ids: set[str]) -> list[str]:
    """拿掉已經不存在的知識庫與 MCP。"""
    kept = [item for item in entries if item in kb_names or item == NO_KB_MARK
            or (item.startswith(TOOL_OFF_PREFIX) and item[len(TOOL_OFF_PREFIX):] in tool_ids)]
    # 沒有 MCP 可以用時，「不查知識庫」沒有意義。
    return [item for item in kept if item != NO_KB_MARK] if not tool_ids else kept


def nothing_left(entries: list[str], tool_ids: set[str]) -> bool:
    """知識庫關掉了，MCP 也全部關掉（或根本沒有）：這場對話沒有任何地方可以查。"""
    return NO_KB_MARK in entries and not (tool_ids - set(tools_off(entries)))


def _read(path: Any) -> list[str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, dict):
        return []
    entries = [] if raw.get("noKnowledgeBases") is True else clean(raw.get("knowledgeBases"))
    if raw.get("noKnowledgeBases") is True:
        entries.append(NO_KB_MARK)
    return entries + [TOOL_OFF_PREFIX + name for name in clean(raw.get("toolsOff"))]


def _split(entries: list[str]) -> dict[str, Any]:
    no_kb = NO_KB_MARK in entries
    return {"knowledgeBases": [] if no_kb else [item for item in entries if not item.startswith("!")],
            "noKnowledgeBases": no_kb, "toolsOff": tools_off(entries)}


def last() -> list[str]:
    """上次用過的範圍（熱鍵輸入框的「上次用的範圍」）。"""
    return _read(paths.data_dir() / _LAST_FILE)


def remember(entries: list[str]) -> None:
    (paths.data_dir() / _LAST_FILE).write_text(json.dumps(_split(entries), ensure_ascii=False), encoding="utf-8")


def of_session(session_id: str) -> list[str]:
    """這段對話目前的範圍。空的代表全部。"""
    if not _SESSION_ID.match(session_id):
        return []
    return _read(paths.sessions_dir() / session_id / _SESSION_FILE)
