"""使用者設定：讀寫 settings.json。金鑰加密後才寫入，也不會交給介面。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from . import secretstore

# 送出問題後視窗怎麼辦：縮成呼吸圖示、縮起且不顯示圖示、留在畫面上。
AFTER_SEND_ORB = "orb"
AFTER_SEND_HIDE = "hide"
AFTER_SEND_STAY = "stay"
AFTER_SEND_CHOICES = (AFTER_SEND_ORB, AFTER_SEND_HIDE, AFTER_SEND_STAY)
DEFAULT_MAX_TURN_MINUTES = 30
DEFAULT_MAX_STEPS = 60
# 模型在輸出很長的內容（例如寫一整頁）時，有些閘道會整段產生完才送出，中間一兩分鐘沒有資料是正常的。
# 所以預設給得寬一點；每個請求都用新連線之後，這個時限只是最後一道防線。
DEFAULT_REQUEST_TIMEOUT_SECONDS = 300
# 空字串代表不指定。其餘是 OpenAI 相容端點常見的 reasoning_effort 值。
REASONING_EFFORTS = ("", "none", "minimal", "low", "medium", "high")
MAX_PARALLEL_INGEST = 5
DEFAULT_PARALLEL_PER_KB = 3
DEFAULT_VISION_PARALLEL = 3
DEFAULT_HOTKEY = "Ctrl+Alt+Space"
DEFAULT_NOTE_HOTKEY = "Alt+`"
# 整理筆記的程度：1 只排版歸類、2 修正語句、3 濃縮改寫、4 可自行補充、5 自訂 Prompt。
NOTE_LEVEL_DEFAULT = 2
NOTE_LEVEL_CUSTOM = 5
NOTE_LEVELS = (1, 2, 3, 4, NOTE_LEVEL_CUSTOM)
# 模型端點的格式：OpenAI 相容（/chat/completions）或 Anthropic（/v1/messages）。
API_OPENAI = "openai"
API_ANTHROPIC = "anthropic"
API_FORMATS = (API_OPENAI, API_ANTHROPIC)


@dataclass
class ModelSettings:
    api_format: str = API_OPENAI
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_header: str = ""
    context_length: int | None = None
    max_output_tokens: int | None = None
    custom_prompt: str = ""
    supports_images: bool = True
    # 請求裡帶的思考程度（reasoning_effort）。留空就不帶，由模型端自己決定。
    reasoning_effort: str = ""
    # 問答時讓模型把「要讀很多頁」的查詢交給 subagent，只收回摘要。預設關閉。
    use_subagents: bool = False
    # 一個問題最多做多久、最多呼叫模型幾次。超過就停下來，可以在對話中請它繼續。
    max_turn_minutes: int | None = DEFAULT_MAX_TURN_MINUTES
    max_steps: int | None = DEFAULT_MAX_STEPS
    # 模型端點超過這麼久沒有送來任何資料，就放棄這一次請求並重試。
    request_timeout_seconds: int | None = DEFAULT_REQUEST_TIMEOUT_SECONDS
    # 同時整理幾個知識庫（加入我的知識庫）。
    max_parallel_ingest: int | None = MAX_PARALLEL_INGEST
    # 一次加入好幾份文件時，同一個知識庫裡同時整理幾份。
    parallel_per_kb: int | None = DEFAULT_PARALLEL_PER_KB
    # 精準轉檔時同時請模型看幾張圖。在加入知識庫的視窗選，記住上次選的。
    vision_parallel: int = DEFAULT_VISION_PARALLEL

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url.strip() and self.model.strip())


# 整理用的模型可以另外指定的欄位；其餘（時間上限、同時整理幾份…）一律沿用「模型」那一份。
ORGANIZE_FIELDS = ("api_format", "base_url", "model", "api_key", "api_key_header", "context_length", "max_output_tokens",
                   "supports_images", "reasoning_effort")


@dataclass
class OrganizeSettings:
    """整理（加入知識庫、整理筆記、精準轉檔看圖）用的模型。enabled 是 False 時和對話用同一個模型。"""
    enabled: bool = False
    api_format: str = API_OPENAI
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_header: str = ""
    context_length: int | None = None
    max_output_tokens: int | None = None
    supports_images: bool = True
    reasoning_effort: str = ""


@dataclass
class WindowSettings:
    hotkey: str = DEFAULT_HOTKEY
    after_send: str = AFTER_SEND_ORB
    # 呼吸圖示被使用者拖到的位置（螢幕座標）。None 表示還沒拖過，用預設的右下角。
    orb_x: int | None = None
    orb_y: int | None = None
    # 輸入框被拖到的位置：左邊界與下邊界（輸入框變高時往上長，所以記下邊界）。
    input_x: int | None = None
    input_bottom: int | None = None
    # 登入 Windows 時自動啟動 Deska（提醒要 Deska 開著才會跳）。
    auto_launch: bool = False
    # 初次導覽看過（或略過）了沒。看過就不再自動跳出來，之後從「關於與支援」重看。
    tour_seen: bool = False


@dataclass
class NoteSettings:
    # 叫出隨手記的熱鍵。留空表示不用熱鍵，從系統匣開。
    hotkey: str = DEFAULT_NOTE_HOTKEY
    # 筆記資料夾。留空用預設位置（paths.default_notes_dir()）。
    notes_dir: str = ""
    level: int = NOTE_LEVEL_DEFAULT
    custom_prompt: str = ""
    skip_preview: bool = False
    # 隨手記上次停在哪一頁。
    last_page: str = ""
    # 隨手記視窗的位置與大小。None 表示還沒動過，用預設的右下角。
    sticky_x: int | None = None
    sticky_y: int | None = None
    sticky_width: int | None = None
    sticky_height: int | None = None
    # 筆記本裡「加入知識庫」上次選的知識庫（資料夾路徑），以及整理存檔時要不要順便加入。
    default_kb: str = ""
    default_kb_title: str = ""
    add_after_save: bool = False

    def notes_path(self) -> Path:
        from . import paths  # 延後匯入，避免循環

        return Path(self.notes_dir) if self.notes_dir.strip() else paths.default_notes_dir()


@dataclass
class Settings:
    model: ModelSettings = field(default_factory=ModelSettings)
    window: WindowSettings = field(default_factory=WindowSettings)
    notes: NoteSettings = field(default_factory=NoteSettings)
    organize: OrganizeSettings = field(default_factory=OrganizeSettings)
    # 團隊共享位置：共享資料夾上放知識庫的地方（可以有好幾個）。Deska 會列出底下的知識庫，加入檔案時也會和它們比對。
    team_roots: list[str] = field(default_factory=list)

    def organize_model(self) -> ModelSettings:
        """整理時實際用的模型設定。"""
        if not self.organize.enabled:
            return self.model
        return replace(self.model, **{name: getattr(self.organize, name) for name in ORGANIZE_FIELDS})

    def for_organizing(self) -> "Settings":
        """給入庫與整理筆記用的設定：model 換成整理用的模型，其餘相同。"""
        return replace(self, model=self.organize_model()) if self.organize.enabled else self

    def public_dict(self) -> dict[str, Any]:
        """給介面用：不含金鑰，只說有沒有設定過。"""
        data = asdict(self)
        data["model"].pop("api_key")
        data["model"]["api_key_set"] = bool(self.model.api_key)
        data["organize"].pop("api_key")
        data["organize"]["api_key_set"] = bool(self.organize.api_key)
        data["key_storage_encrypted"] = secretstore.IS_ENCRYPTED
        data["notes"]["notes_dir"] = str(self.notes.notes_path())
        return data


def _positive_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


_COORDINATE_FIELDS = ("orb_x", "orb_y", "input_x", "input_bottom", "sticky_x", "sticky_y")
_INT_FIELDS = ("context_length", "max_output_tokens", "max_turn_minutes", "max_steps", "request_timeout_seconds", "max_parallel_ingest", "parallel_per_kb",
               "sticky_width", "sticky_height")


def _fill(target: Any, source: dict[str, Any]) -> None:
    """只接受 dataclass 已定義的欄位，型別不對的值略過，舊版或手改的檔案不會讓程式壞掉。"""
    for item in fields(target):
        if item.name not in source:
            continue
        value = source[item.name]
        current = getattr(target, item.name)
        if item.name in _INT_FIELDS:
            setattr(target, item.name, _positive_int(value))
        elif item.name in _COORDINATE_FIELDS:
            # 座標可以是負數（副螢幕在主螢幕左邊或上面）。
            setattr(target, item.name, value if isinstance(value, int) and not isinstance(value, bool) else None)
        elif isinstance(current, bool):
            if isinstance(value, bool):
                setattr(target, item.name, value)
        elif isinstance(current, int):
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(target, item.name, value)
        elif isinstance(current, str):
            if isinstance(value, str):
                setattr(target, item.name, value)


def validate(settings: Settings) -> list[str]:
    """回傳問題清單，每一項都說明哪裡不對與怎麼修正。空清單代表可以儲存。"""
    from .hotkey import parse_hotkey  # 延後匯入，避免循環

    problems: list[str] = []
    checked = [("模型", settings.model)]
    if settings.organize.enabled:
        checked.append(("整理用的模型", settings.organize))
        if not (settings.organize.base_url.strip() and settings.organize.model.strip()):
            problems.append("整理用的模型要填模型 URL 與模型名稱；不想分開設定就關掉「整理用另一個模型」")
    for label, item in checked:
        url = item.base_url.strip()
        if url and not url.lower().startswith(("http://", "https://")):
            problems.append(f"{label} URL 要以 http:// 或 https:// 開頭")
        if item.api_format not in API_FORMATS:
            problems.append(f"{label}的 API 格式只能是 OpenAI 相容或 Anthropic")
        if url.rstrip("/").lower().endswith(("/chat/completions", "/messages")):
            problems.append(f"{label} URL 不要包含 /chat/completions 或 /messages：OpenAI 相容格式填到 /v1 這一層，Anthropic 格式填到網域或 /v1")
        if item.reasoning_effort.strip().lower() not in REASONING_EFFORTS:
            problems.append(f"{label}的思考程度只能填 none、minimal、low、medium、high 其中之一，或留空（不指定）")
        if item.context_length and item.max_output_tokens and item.max_output_tokens >= item.context_length:
            problems.append(f"{label}的 max output tokens 要小於 context length")
    if settings.window.after_send not in AFTER_SEND_CHOICES:
        problems.append("送出後的行為只能是「縮成呼吸圖示」「縮起」「留在畫面上」其中之一")
    if not settings.model.max_turn_minutes or not settings.model.max_steps:
        problems.append("時間上限與步數上限都要填大於 0 的整數")
    if not settings.model.request_timeout_seconds:
        problems.append("模型沒有回應的等待時間要填大於 0 的整數（秒）")
    if not settings.model.max_parallel_ingest or settings.model.max_parallel_ingest > MAX_PARALLEL_INGEST:
        problems.append(f"同時整理的知識庫數量要填 1 到 {MAX_PARALLEL_INGEST}")
    if not settings.model.parallel_per_kb or settings.model.parallel_per_kb > MAX_PARALLEL_INGEST:
        problems.append(f"每個知識庫同時整理的文件數量要填 1 到 {MAX_PARALLEL_INGEST}")
    keys = []
    for hotkey in (settings.window.hotkey, settings.notes.hotkey):
        if hotkey is settings.notes.hotkey and not hotkey:
            continue  # 隨手記可以不設熱鍵
        try:
            keys.append(parse_hotkey(hotkey))
        except ValueError as err:
            problems.append(str(err))
    if len(keys) == 2 and keys[0] == keys[1]:
        problems.append("輸入框和隨手記不能用同一組熱鍵，請改掉其中一組")
    if settings.notes.level not in NOTE_LEVELS:
        problems.append("整理程度不在可選的範圍內")
    return problems


def clean_roots(value: Any) -> list[str]:
    """團隊共享位置的清單：去掉空的與重複的（不分大小寫、斜線方向與結尾的斜線）。"""
    found: list[str] = []
    seen: set[str] = set()
    for item in value if isinstance(value, list) else []:
        text = item.strip().strip('"') if isinstance(item, str) else ""
        key = text.replace("\\", "/").rstrip("/").lower()
        if key and key not in seen:
            seen.add(key)
            found.append(text)
    return found


_SECTIONS = ("model", "window", "notes", "organize")
_KEY_SECTIONS = ("model", "organize")


def load(path: Path) -> Settings:
    settings = Settings()
    if not path.exists():
        # 第一次啟動：套用打包時附的團隊預設值（模型位址、模型名稱、共享位置）。之後一律以設定檔為準。
        from . import teamdefaults

        defaults = teamdefaults.read()
        return apply_update(settings, defaults) if defaults else settings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(raw, dict):
        return settings
    for name in _SECTIONS:
        if isinstance(raw.get(name), dict):
            _fill(getattr(settings, name), raw[name])
            if name in _KEY_SECTIONS:
                getattr(settings, name).api_key = secretstore.unprotect(str(raw[name].get("api_key_protected", "")))
    settings.team_roots = clean_roots(raw.get("team_roots"))
    return settings


def save(path: Path, settings: Settings) -> None:
    data = asdict(settings)
    for name in _KEY_SECTIONS:
        data[name]["api_key_protected"] = secretstore.protect(data[name].pop("api_key"))
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def apply_update(settings: Settings, update: dict[str, Any]) -> Settings:
    """套用介面送來的修改，回傳新的設定物件。金鑰欄位留空代表沿用原本的金鑰。"""
    merged = Settings(
        model=ModelSettings(**asdict(settings.model)),
        window=WindowSettings(**asdict(settings.window)),
        notes=NoteSettings(**asdict(settings.notes)),
        organize=OrganizeSettings(**asdict(settings.organize)),
        team_roots=clean_roots(update["team_roots"]) if "team_roots" in update else list(settings.team_roots),
    )
    for name in _SECTIONS:
        section = update.get(name)
        if not isinstance(section, dict):
            continue
        section = dict(section)
        if name in _KEY_SECTIONS:
            target = getattr(merged, name)
            new_key = section.pop("api_key", "")
            clear = section.pop("clear_api_key", False)
            if clear is True:
                target.api_key = ""
            elif isinstance(new_key, str) and new_key.strip():
                target.api_key = new_key.strip()
        _fill(getattr(merged, name), section)
    for target in (merged.model, merged.organize):
        target.base_url = target.base_url.strip().rstrip("/")
        target.model = target.model.strip()
        target.api_key_header = target.api_key_header.strip()
    merged.window.hotkey = merged.window.hotkey.strip()
    merged.notes.hotkey = merged.notes.hotkey.strip()
    merged.notes.notes_dir = merged.notes.notes_dir.strip()
    if merged.notes.notes_dir and Path(merged.notes.notes_dir) == NoteSettings().notes_path():
        merged.notes.notes_dir = ""  # 介面送回來的是預設位置：不記成固定路徑，預設位置之後改了才會跟著走
    return merged
