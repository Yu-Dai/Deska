"""所有路徑集中在這裡決定，其他模組不自己拼路徑。

開發時資源在倉庫裡；打包後在安裝資料夾裡。使用者資料一律放在使用者目錄，不放安裝資料夾。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "Deska"


def resource_root() -> Path:
    """唯讀資源的根目錄：ui/、agent/、runtime/。"""
    override = os.environ.get("DESKA_RESOURCE_ROOT")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def ui_dir() -> Path:
    return resource_root() / "ui"


def agent_dir() -> Path:
    return resource_root() / "agent"


def node_exe() -> str | None:
    """內附的 node 優先；開發時退回 PATH 上的 node。找不到回傳 None。"""
    override = os.environ.get("DESKA_NODE")
    if override:
        return override
    bundled = resource_root() / "runtime" / "node" / ("node.exe" if os.name == "nt" else "bin/node")
    if bundled.exists():
        return str(bundled)
    return shutil.which("node")


def wiki_dir() -> Path:
    """llm-wiki（kb CLI 與 wiki MCP）的位置。"""
    override = os.environ.get("DESKA_LLM_WIKI")
    return Path(override) if override else resource_root() / "runtime" / "llm-wiki"


def wiki_mcp_script() -> Path:
    return wiki_dir() / "src" / "mcp" / "server.js"


def kb_cli_script() -> Path:
    return wiki_dir() / "src" / "cli" / "kb.js"


def data_dir() -> Path:
    override = os.environ.get("DESKA_DATA_DIR")
    if override:
        base = Path(override)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_file() -> Path:
    return data_dir() / "settings.json"


def sessions_dir() -> Path:
    return data_dir() / "sessions"


def wiki_config_file() -> Path:
    """Deska 自己的知識庫掛載設定，不與其他工具共用 ~/.llm-wiki/config.json。"""
    return data_dir() / "wiki-config.json"


def log_file() -> Path:
    return data_dir() / "deska.log"
