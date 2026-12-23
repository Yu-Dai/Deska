"""Skill：針對特定工作的操作說明，一個資料夾一個，裡面有 SKILL.md（業界通用的寫法）。

問答時模型只看得到啟用中 skill 的一行描述，要用的時候才讀全文；使用者也可以在訊息開頭打「/名稱」指定。
Deska 隨附幾個調過的；使用者自己的放在資料夾的 skills/ 底下，放進去就會出現在清單裡。同名時用使用者自己的。
Deska 不執行指令，所以需要跑腳本的 skill 不能用：清單會標出來。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths

_FILE = "skills.json"
_SKILL_FILE = "SKILL.md"
_FENCE = "---"
SOURCE_BUNDLED = "bundled"
SOURCE_USER = "user"
# 成品會用到的檔案放在 assets/，那裡的程式是給頁面用的，不算「要執行的腳本」。
_ASSETS_DIR = "assets"
_SCRIPT_DIRS = ("scripts", "bin")
_SCRIPT_SUFFIXES = (".py", ".sh", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".ts", ".rb", ".pl")


@dataclass
class Skill:
    name: str
    description: str
    source: str
    folder: Path
    enabled: bool
    needs_scripts: bool

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "source": self.source,
                "enabled": self.enabled, "needsScripts": self.needs_scripts}


def bundled_dir() -> Path:
    return paths.agent_dir() / "skills"


def user_dir() -> Path:
    folder = paths.data_dir() / "skills"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _front_matter(text: str) -> dict[str, str]:
    """只讀「key: 單行值」，和問答服務的讀法一致。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != _FENCE:
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == _FENCE:
            return fields
        key, colon, value = line.partition(":")
        if colon and key.strip():
            fields[key.strip()] = value.strip().strip("\"'")
    return {}


def _needs_scripts(folder: Path) -> bool:
    for path in folder.rglob("*"):
        parts = path.relative_to(folder).parts
        if parts[0] == _ASSETS_DIR or not path.is_file():
            continue
        if parts[0] in _SCRIPT_DIRS or path.suffix.lower() in _SCRIPT_SUFFIXES:
            return True
    return False


def disabled() -> list[str]:
    try:
        data = json.loads((paths.data_dir() / _FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = data.get("disabled") if isinstance(data, dict) else None
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def set_enabled(name: str, enabled: bool) -> None:
    names = [item for item in disabled() if item != name]
    if not enabled:
        names.append(name)
    (paths.data_dir() / _FILE).write_text(json.dumps({"disabled": sorted(names)}, ensure_ascii=False, indent=2), encoding="utf-8")


def roots() -> list[tuple[str, Path]]:
    """掃描的順序：使用者自己的在前，同名時蓋過隨附的。"""
    return [(SOURCE_USER, user_dir()), (SOURCE_BUNDLED, bundled_dir())]


def load() -> list[Skill]:
    off = set(disabled())
    found: dict[str, Skill] = {}
    for source, root in roots():
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            file = folder / _SKILL_FILE
            if not folder.is_dir() or not file.is_file():
                continue
            try:
                fields = _front_matter(file.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            name = fields.get("name") or folder.name
            if name not in found:
                found[name] = Skill(name, fields.get("description", ""), source, folder, name not in off, _needs_scripts(folder))
    return sorted(found.values(), key=lambda skill: (skill.source != SOURCE_BUNDLED, skill.name))


def env_values() -> dict[str, str]:
    """交給問答服務的兩個環境變數：要掃描的資料夾、停用的名稱。"""
    return {
        "DESKA_SKILLS_DIRS": json.dumps([str(root) for _, root in roots()], ensure_ascii=False),
        "DESKA_SKILLS_OFF": json.dumps(disabled(), ensure_ascii=False),
    }
