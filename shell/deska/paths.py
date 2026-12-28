"""所有路徑集中在這裡決定，其他模組不自己拼路徑。

開發時資源在倉庫裡；打包後在安裝資料夾裡，兩邊的資料夾結構相同（shell/、ui/、agent/、runtime/）。
打包後不是單一執行檔：安裝資料夾帶一份官方的 Python（python/），由它執行 shell/run_deska.py。
使用者資料一律放在使用者目錄，不放安裝資料夾。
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
    return Path(__file__).resolve().parents[2]


def launcher_script() -> Path:
    """啟動 Deska 的 Python 檔。開機自動啟動與右鍵選單都執行它。"""
    return Path(__file__).resolve().parents[1] / "run_deska.py"


def launch_prefix() -> str:
    """啟動 Deska 的指令開頭（已加引號），後面可以再接參數。

    用不會跳出黑色視窗的 pythonw.exe；-I 讓它不受這台電腦的 PYTHONPATH 與使用者自己裝的套件影響。"""
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return f'"{windowless if windowless.exists() else python}" -I "{launcher_script()}"'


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


def node_flags() -> list[str]:
    """啟動 node 時一律帶的選項。--use-system-ca：信任 Windows 憑證庫裡的憑證，
    公司內部網站（自家簽的憑證）才連得上，例如使用者加入的 MCP。Node 22.15 起支援。"""
    return ["--use-system-ca"]


def _package(name: str) -> Path:
    """隨 Deska 一起帶的套件。開發時直接用倉庫裡 packages/ 的那一份；打包後沒有 packages/，用 runtime/ 裡帶進來的。"""
    source = resource_root() / "packages" / name
    return source if source.exists() else resource_root() / "runtime" / name


def wiki_dir() -> Path:
    """llm-wiki（kb CLI 與 wiki MCP）的位置。"""
    override = os.environ.get("DESKA_LLM_WIKI")
    return Path(override) if override else _package("llm-wiki")


def wiki_mcp_script() -> Path:
    return wiki_dir() / "src" / "mcp" / "server.js"


def kb_cli_script() -> Path:
    return wiki_dir() / "src" / "cli" / "kb.js"


def tomd_dir() -> Path:
    """to-markdown 轉檔工具的位置。"""
    override = os.environ.get("DESKA_TOMD")
    return Path(override) if override else _package("to-markdown")


def knowledge_home() -> Path:
    """使用者的知識庫預設放這裡：看得到、路徑短，方便自己開終端機推送。
    和 data_dir() 分開是刻意的：那裡是程式自己管的資料（設定、暫存），清掉可以重建；知識庫是使用者的內容。"""
    override = os.environ.get("DESKA_KB_HOME")
    return Path(override) if override else Path.home() / APP_NAME / "知識庫"


def default_notes_dir() -> Path:
    """筆記預設放這裡，和知識庫同一層：看得到、可以直接用其他軟體開。"""
    override = os.environ.get("DESKA_NOTES_HOME")
    return Path(override) if override else Path.home() / APP_NAME / "筆記"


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


def note_sessions_dir() -> Path:
    """筆記助理的對話紀錄與暫存的修改。和問答的對話分開放。"""
    return data_dir() / "note-sessions"


def wiki_config_file() -> Path:
    """Deska 自己的知識庫掛載設定，不與其他工具共用 ~/.llm-wiki/config.json。"""
    return data_dir() / "wiki-config.json"


def ingest_dir() -> Path:
    """入庫用的暫存區：轉檔輸出、git worktree、入庫服務的對話紀錄。"""
    target = data_dir() / "ingest"
    target.mkdir(parents=True, exist_ok=True)
    return target


def log_file() -> Path:
    return data_dir() / "deska.log"
