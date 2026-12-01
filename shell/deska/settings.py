"""使用者設定：讀寫 settings.json。金鑰加密後才寫入，也不會交給介面。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import secretstore

AFTER_SEND_HIDE = "hide"
AFTER_SEND_ORB = "orb"
DEFAULT_HOTKEY = "Ctrl+Alt+Space"


@dataclass
class ModelSettings:
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_header: str = ""
    context_length: int | None = None
    max_output_tokens: int | None = None
    custom_prompt: str = ""
    supports_images: bool = True

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url.strip() and self.model.strip())


@dataclass
class WindowSettings:
    hotkey: str = DEFAULT_HOTKEY
    after_send: str = AFTER_SEND_ORB


@dataclass
class NotifySettings:
    on_done: bool = True


@dataclass
class Settings:
    model: ModelSettings = field(default_factory=ModelSettings)
    window: WindowSettings = field(default_factory=WindowSettings)
    notify: NotifySettings = field(default_factory=NotifySettings)

    def public_dict(self) -> dict[str, Any]:
        """給介面用：不含金鑰，只說有沒有設定過。"""
        data = asdict(self)
        data["model"].pop("api_key")
        data["model"]["api_key_set"] = bool(self.model.api_key)
        data["key_storage_encrypted"] = secretstore.IS_ENCRYPTED
        return data


def _positive_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _fill(target: Any, source: dict[str, Any]) -> None:
    """只接受 dataclass 已定義的欄位，型別不對的值略過，舊版或手改的檔案不會讓程式壞掉。"""
    for item in fields(target):
        if item.name not in source:
            continue
        value = source[item.name]
        current = getattr(target, item.name)
        if item.name in ("context_length", "max_output_tokens"):
            setattr(target, item.name, _positive_int(value))
        elif isinstance(current, bool):
            if isinstance(value, bool):
                setattr(target, item.name, value)
        elif isinstance(current, str):
            if isinstance(value, str):
                setattr(target, item.name, value)


def validate(settings: Settings) -> list[str]:
    """回傳問題清單，每一項都說明哪裡不對與怎麼修正。空清單代表可以儲存。"""
    from .hotkey import parse_hotkey  # 延後匯入，避免循環

    problems: list[str] = []
    url = settings.model.base_url.strip()
    if url and not url.lower().startswith(("http://", "https://")):
        problems.append("模型 URL 要以 http:// 或 https:// 開頭")
    if url.rstrip("/").lower().endswith("/chat/completions"):
        problems.append("模型 URL 只填到 /v1 這一層，不要包含 /chat/completions")
    if settings.window.after_send not in (AFTER_SEND_HIDE, AFTER_SEND_ORB):
        problems.append("送出後的行為只能是「縮起」或「呼吸圖示」")
    try:
        parse_hotkey(settings.window.hotkey)
    except ValueError as err:
        problems.append(str(err))
    limit, output = settings.model.context_length, settings.model.max_output_tokens
    if limit and output and output >= limit:
        problems.append("max output tokens 要小於 context length")
    return problems


def load(path: Path) -> Settings:
    settings = Settings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(raw, dict):
        return settings
    for name in ("model", "window", "notify"):
        if isinstance(raw.get(name), dict):
            _fill(getattr(settings, name), raw[name])
    settings.model.api_key = secretstore.unprotect(str(raw.get("model", {}).get("api_key_protected", "")))
    return settings


def save(path: Path, settings: Settings) -> None:
    data = asdict(settings)
    data["model"]["api_key_protected"] = secretstore.protect(data["model"].pop("api_key"))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def apply_update(settings: Settings, update: dict[str, Any]) -> Settings:
    """套用介面送來的修改，回傳新的設定物件。金鑰欄位留空代表沿用原本的金鑰。"""
    merged = Settings(
        model=ModelSettings(**asdict(settings.model)),
        window=WindowSettings(**asdict(settings.window)),
        notify=NotifySettings(**asdict(settings.notify)),
    )
    for name in ("model", "window", "notify"):
        section = update.get(name)
        if not isinstance(section, dict):
            continue
        section = dict(section)
        if name == "model":
            new_key = section.pop("api_key", "")
            clear = section.pop("clear_api_key", False)
            if clear is True:
                merged.model.api_key = ""
            elif isinstance(new_key, str) and new_key.strip():
                merged.model.api_key = new_key.strip()
        _fill(getattr(merged, name), section)
    merged.model.base_url = merged.model.base_url.strip().rstrip("/")
    merged.model.model = merged.model.model.strip()
    merged.model.api_key_header = merged.model.api_key_header.strip()
    merged.window.hotkey = merged.window.hotkey.strip()
    return merged
