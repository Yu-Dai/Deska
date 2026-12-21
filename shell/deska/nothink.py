"""看圖這類「照著抄」的工作不需要模型思考：思考只會拖時間，有時還會繞圈把輸出額度用光。
各家端點關掉思考的寫法不一樣，這裡實際送幾個很小的請求試出這個端點認哪一種，結果記在資料夾裡，同一個端點與模型只試一次。
試不出來就照實記成「關不掉」，不假裝有效。"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Callable

from . import paths
from .notes import modelclient
from .settings import ModelSettings

log = logging.getLogger(__name__)

NOT_NEEDED = "not_needed"      # 這個模型本來就不思考
UNSUPPORTED = "unsupported"    # 試過的寫法都關不掉
BUILT_IN = "built_in"          # Anthropic 格式：思考多寡由模型自己拿捏，不另外關
# 依序試。每一種是（代號, 要放進請求的欄位, 給使用者看的說明）。
METHODS: list[tuple[str, dict[str, Any], str]] = [
    ("chat_template_kwargs", {"chat_template_kwargs": {"enable_thinking": False}}, "chat_template_kwargs.enable_thinking=false"),
    ("enable_thinking", {"enable_thinking": False}, "enable_thinking=false"),
    ("reasoning_effort", {"reasoning_effort": "none"}, "reasoning_effort=none"),
    ("reasoning", {"reasoning": {"enabled": False}}, "reasoning.enabled=false"),
]
_PROBE = "17 乘以 23 等於多少？只回答數字。"
_PROBE_TOKENS = 400
_PROBE_TIMEOUT_SECONDS = 60
_lock = threading.Lock()


def _file():
    return paths.data_dir() / "model-probe.json"


def _key(model: ModelSettings) -> str:
    return f"{model.base_url.strip().rstrip('/')}|{model.model.strip()}"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def known(model: ModelSettings) -> str:
    """之前試出來的結果：某一種寫法的代號、NOT_NEEDED、UNSUPPORTED；沒試過回傳空字串。"""
    if modelclient.is_anthropic(model):
        return BUILT_IN  # 要試的那幾種寫法都是 OpenAI 相容端點的，Anthropic 格式不用試
    value = _load().get(_key(model))
    return value if isinstance(value, str) else ""


def _remember(model: ModelSettings, method: str) -> None:
    with _lock:
        data = _load()
        data[_key(model)] = method
        target = _file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _thinks(model: ModelSettings, extra: dict[str, Any], cancel: modelclient.Cancel | None) -> bool:
    """送一個小問題，看模型有沒有思考。請求本身失敗會丟出 ModelError。"""
    details: dict[str, Any] = {}
    modelclient.chat(model, [{"role": "user", "content": _PROBE}], max_tokens=_PROBE_TOKENS, timeout=_PROBE_TIMEOUT_SECONDS, retries=0,
                     cancel=cancel, extra=extra, details=details)
    raw = str(details.get("raw") or "")
    thought = bool(details.get("thinking")) or "<think" in raw.lower()
    if not thought and not raw.strip():
        raise modelclient.ModelError("模型沒有回覆內容")
    return thought


def detect(model: ModelSettings, cancel: modelclient.Cancel | None = None, on_step: Callable[[str], None] | None = None) -> str:
    """試出這個端點怎麼關掉思考並記下來。連第一個請求都失敗時丟出 ModelError（什麼都不記，下次再試）。"""
    if modelclient.is_anthropic(model):
        return BUILT_IN
    if on_step:
        on_step("看模型平常會不會思考")
    if not _thinks(model, {}, cancel):
        _remember(model, NOT_NEEDED)
        return NOT_NEEDED
    for name, extra, label in METHODS:
        if on_step:
            on_step(f"試 {label}")
        try:
            thought = _thinks(model, extra, cancel)
        except modelclient.Cancelled:
            raise
        except modelclient.ModelError as err:
            log.info("nothink: %s 這個端點不接受：%s", label, err)
            continue
        if not thought:
            log.info("nothink: 用 %s 可以關掉思考", label)
            _remember(model, name)
            return name
    log.info("nothink: 試過的寫法都關不掉思考")
    _remember(model, UNSUPPORTED)
    return UNSUPPORTED


def extra_body(method: str) -> dict[str, Any]:
    """要放進請求的欄位。沒有可用的寫法時是空的。"""
    return next((dict(extra) for name, extra, _ in METHODS if name == method), {})


def describe(method: str) -> str:
    if method == NOT_NEEDED:
        return "這個模型不會先思考，看圖時不用另外處理。"
    if method == BUILT_IN:
        return "Anthropic 格式的模型自己決定要思考多少，看圖時不另外關掉。"
    if method == UNSUPPORTED:
        return "這個端點關不掉模型的思考（試過的寫法都沒有作用）。精準轉檔看圖會比較慢，每張圖有輸出上限，超過的那張不會有描述。"
    label = next((label for name, _, label in METHODS if name == method), "")
    return f"精準轉檔看圖時會關掉模型的思考（{label}），比較快。" if label else ""
