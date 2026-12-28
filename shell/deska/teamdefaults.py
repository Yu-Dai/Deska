"""團隊預設設定：打包時附上的一份檔案，讓新安裝的 Deska 一開始就有公司的模型位址、模型名稱與團隊共享位置。

檔案是 team-defaults.json，放在 Deska.exe 旁邊（優先）或安裝包的資源資料夾：

    {
      "model": { "base_url": "http://模型主機/v1", "model": "模型名稱", "api_format": "openai" },
      "team_roots": ["\\\\主機\\共享\\知識庫"],
      "git_installer_dir": "放 Git 安裝程式的資料夾"
    }

model 與 team_roots 只在「還沒有設定檔」的第一次啟動套用一次；之後使用者改了什麼都以使用者的為準。金鑰不放這裡，每個人自己填。
git_installer_dir 不會抄進使用者的設定：每次要用時直接讀這個檔案，所以改了檔案就生效。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from . import paths

FILE_NAME = "team-defaults.json"
_MODEL_KEYS = ("base_url", "model", "api_format", "api_key_header")


def _candidates() -> list[Path]:
    found = [paths.resource_root() / FILE_NAME]
    if getattr(sys, "frozen", False):
        found.insert(0, Path(sys.executable).parent / FILE_NAME)
    return found


def _raw() -> tuple[dict[str, Any], Path | None]:
    """讀出檔案原本的內容。沒有檔案回傳空的。讀不懂時丟出 ValueError：那是打包的人要修的問題，不能默默當成沒有。"""
    for path in _candidates():
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as err:
            raise ValueError(f"團隊預設設定檔讀不懂：{path}（{err}）") from err
        if not isinstance(raw, dict):
            raise ValueError(f"團隊預設設定檔的內容要是一個物件：{path}")
        return raw, path
    return {}, None


def git_installer_dir() -> str:
    """放 Git 安裝程式的資料夾（通常是 IT 的共享位置）。沒有設定回傳空字串。"""
    value = _raw()[0].get("git_installer_dir")
    return value.strip() if isinstance(value, str) else ""


def read() -> dict[str, Any]:
    """讀出預設值，整理成 settings.apply_update 收得下的樣子。沒有檔案回傳空的。

    檔案存在但讀不懂時丟出 ValueError：那是打包的人要修的問題，不能默默當成沒有。
    """
    raw, path = _raw()
    if path is not None:
        update: dict[str, Any] = {}
        model = raw.get("model")
        if isinstance(model, dict):
            update["model"] = {key: str(model[key]) for key in _MODEL_KEYS if isinstance(model.get(key), str) and model[key].strip()}
        if isinstance(raw.get("team_roots"), list):
            update["team_roots"] = [str(item) for item in raw["team_roots"] if isinstance(item, str)]
        return update
    return {}
