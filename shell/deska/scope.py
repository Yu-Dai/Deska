"""提問範圍：這場對話只查哪幾個知識庫。

範圍是知識庫代號的清單，空的代表全部。實際的限制在 Agent 服務與 wiki 工具那一層做（範圍外的知識庫當作不存在），
這裡只負責三件事：整理畫面送來的清單、記住上次用過的範圍、讀出一段對話目前的範圍給畫面顯示。
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import paths

_LAST_FILE = "scope-last.json"
_SESSION_FILE = "scope.json"   # 與 agent/tools/scope.ts 寫的檔名相同
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")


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


def _read(path: Any, key: str) -> list[str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return clean(raw.get(key)) if isinstance(raw, dict) else []


def last() -> list[str]:
    """上次用過的範圍（熱鍵輸入框的「上次用的範圍」）。"""
    return _read(paths.data_dir() / _LAST_FILE, "knowledgeBases")


def remember(names: list[str]) -> None:
    (paths.data_dir() / _LAST_FILE).write_text(json.dumps({"knowledgeBases": names}, ensure_ascii=False), encoding="utf-8")


def of_session(session_id: str) -> list[str]:
    """這段對話目前的範圍。空的代表全部。"""
    if not _SESSION_ID.match(session_id):
        return []
    return _read(paths.sessions_dir() / session_id / _SESSION_FILE, "knowledgeBases")
