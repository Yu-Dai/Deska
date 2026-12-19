import os
import sys
from pathlib import Path

import pytest

SHELL_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SHELL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """每個測試用自己的資料夾，不碰到真正的使用者設定。"""
    monkeypatch.setenv("DESKA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DESKA_NOTES_HOME", str(tmp_path / "筆記"))
    yield


def llm_wiki_dir() -> Path | None:
    """端到端測試需要 llm-wiki（含已安裝的相依套件）。預設用倉庫裡的 packages/llm-wiki，也可以用環境變數 DESKA_LLM_WIKI 指到別處。"""
    value = os.environ.get("DESKA_LLM_WIKI")
    root = Path(value) if value else Path(__file__).resolve().parents[2] / "packages" / "llm-wiki"
    return root if (root / "node_modules").exists() and (root / "src" / "mcp" / "server.js").exists() else None
