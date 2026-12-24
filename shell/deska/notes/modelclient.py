"""整理筆記時連模型端點的方式（OpenAI 相容的 /chat/completions，或 Anthropic 格式的 /v1/messages）。用的是設定頁「模型」那一份設定，
不經過問答與入庫用的 Agent 服務：整理筆記是固定的兩步，不需要工具。做法與 Agent 服務相同：

1. 不經過系統的代理伺服器，直接連模型閘道。
2. 每個請求都開一條新連線，不重複使用閒置的連線。公司網路的設備常會悄悄切斷閒置連線，
   重複使用時請求會被送進一條已經死掉的連線，等很久才發現。
3. 連線上超過指定秒數沒有任何資料（還沒回應，或回應到一半停住）就放棄，並自動重試一次。
4. 金鑰預設放在 Authorization: Bearer（Anthropic 格式是 x-api-key）；有填 API Key Header 就放在那個 header。
5. 模型的思考內容（串流裡的 reasoning_content，或回覆裡的 <think>…</think>）不採用。
6. 模型正在做什麼（還沒回應、思考了幾個字、回覆了幾個字、最新的一小段）可以即時回報給呼叫的人，
   畫面才不會看起來像卡住。回報的函式必須立刻返回，不能讓讀取模型的速度被畫面拖慢。

每個請求的時間會寫進記錄檔，回應慢的時候可以對照。
"""
from __future__ import annotations

import contextlib
import http.client
import json
import logging
import re
import socket
import ssl
import threading
import time
import urllib.parse
from typing import Any, Callable

from ..settings import API_ANTHROPIC, DEFAULT_REQUEST_TIMEOUT_SECONDS, ModelSettings as Settings

log = logging.getLogger("deska")

RETRY_COUNT = 1
RETRY_WAIT_SECONDS = 2
TEMPERATURE = 0.2
_BODY_PREVIEW_CHARS = 300
_HTTP_OK = 200
_RETRY_STATUSES = {429, 500, 502, 503, 504, 529}
_STATUS_HINTS = {
    401: "金鑰或 API Key Header 不對",
    403: "金鑰沒有使用這個模型的權限",
    404: "URL、模型名稱或 API 格式不對（OpenAI 相容格式的 URL 只填到 /v1）",
}
ANTHROPIC_VERSION = "2023-06-01"
# Anthropic 格式一定要給輸出上限。設定頁沒填時用這個值（目前的模型都接受）。
ANTHROPIC_DEFAULT_MAX_TOKENS = 32_000
# 思考程度放在 output_config.effort，最低是 low。
ANTHROPIC_EFFORTS = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high"}
_DATA_URL = re.compile(r"^data:([^;,]+);base64,(.*)$", re.DOTALL)
ACTIVITY_TAIL_CHARS = 160
# 回報：{"stage": "waiting" | "thinking" | "replying" | "retrying", "thinking": 字數, "reply": 字數, "tail": 最新的一小段, "note": 說明}
Activity = Callable[[dict[str, Any]], None]
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_serial = 0


class ModelError(Exception):
    """給使用者看的錯誤：訊息要說明發生什麼事與怎麼處理。"""


class Cancelled(ModelError):
    """使用者按了取消。"""


class Truncated(ModelError):
    """輸出被長度上限截斷。thinking 是思考用掉的字數。"""

    def __init__(self, message: str, thinking: int = 0) -> None:
        super().__init__(message)
        self.thinking = thinking


class EmptyReply(Truncated):
    """模型有回應，但沒有寫出回覆。"""


class Cancel:
    """讓別的執行緒可以中止進行中的請求：關掉連線，正在等資料的那一邊會立刻醒來。
    同一次整理可以同時有好幾個請求（各在自己的執行緒），取消時全部中止。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sockets: dict[int, socket.socket] = {}   # 執行緒 → 它目前那個請求的 socket
        self.stopped = False

    def attach(self, connection: http.client.HTTPConnection | None) -> None:
        # 現在就把 socket 記下來：收到回應的標頭後，http.client 會放掉它對 socket 的參照，之後就拿不到了。
        with self._lock:
            if connection is not None and connection.sock is not None:
                self._sockets[threading.get_ident()] = connection.sock
            else:
                self._sockets.pop(threading.get_ident(), None)
        if self.stopped and connection is not None:
            self.stop()

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            sockets = list(self._sockets.values())
        for sock in sockets:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def check(self) -> None:
        if self.stopped:
            raise Cancelled("已取消整理。")


class _Retryable(Exception):
    """連不上、逾時、回應到一半中斷、端點暫時性錯誤：可以再試一次。"""


def strip_think(text: str) -> str:
    return _THINK.sub("", text or "").strip()


def is_anthropic(settings: Settings) -> bool:
    return settings.api_format == API_ANTHROPIC


def endpoint(settings: Settings) -> str:
    """實際送請求的網址。Anthropic 格式的 URL 填到網域或 /v1 都可以。"""
    base = settings.base_url.strip().rstrip("/")
    if not is_anthropic(settings):
        return base + "/chat/completions"
    return base + ("/messages" if base.lower().endswith("/v1") else "/v1/messages")


def request_headers(settings: Settings) -> dict[str, str]:
    return _headers(settings)


def _anthropic_part(part: Any) -> dict[str, Any]:
    if isinstance(part, dict) and part.get("type") == "image_url":
        url = str((part.get("image_url") or {}).get("url", ""))
        match = _DATA_URL.match(url)
        if match:
            return {"type": "image", "source": {"type": "base64", "media_type": match.group(1), "data": match.group(2)}}
        return {"type": "image", "source": {"type": "url", "url": url}}
    if isinstance(part, dict) and part.get("type") == "text":
        return {"type": "text", "text": str(part.get("text", ""))}
    return {"type": "text", "text": part if isinstance(part, str) else json.dumps(part, ensure_ascii=False)}


def anthropic_body(settings: Settings, messages: list[dict[str, Any]], max_tokens: int | None, stream: bool) -> dict[str, Any]:
    """把 OpenAI 寫法的訊息換成 Anthropic 格式的請求：system 訊息搬到最上層，圖片換成 image 區塊。
    不帶 temperature（新的模型不接受），也不指定 thinking（由模型自己決定）。"""
    system: list[str] = []
    turns: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if message.get("role") == "system":
            system.append(content if isinstance(content, str) else "".join(str(part.get("text", "")) for part in content or [] if isinstance(part, dict)))
            continue
        role = "assistant" if message.get("role") == "assistant" else "user"
        turns.append({"role": role, "content": content if isinstance(content, str) else [_anthropic_part(part) for part in content or []]})
    body: dict[str, Any] = {"model": settings.model, "max_tokens": max_tokens or settings.max_output_tokens or ANTHROPIC_DEFAULT_MAX_TOKENS, "messages": turns}
    if system:
        body["system"] = "\n\n".join(part for part in system if part)
    if stream:
        body["stream"] = True
    effort = ANTHROPIC_EFFORTS.get(settings.reasoning_effort.strip().lower())
    if effort:
        body["output_config"] = {"effort": effort}
    return body


_ANTHROPIC_FINISH = {"max_tokens": "length", "model_context_window_exceeded": "length"}


def _anthropic_refused(stop: str) -> None:
    if stop == "refusal":
        raise ModelError("模型拒絕處理這段內容（Anthropic 的安全機制擋下了）。請換一種說法或拿掉敏感的內容再試。")


def _read_anthropic_stream(response: http.client.HTTPResponse, report: Activity | None = None) -> tuple[str, str, int]:
    """讀 Anthropic 格式的事件流，回傳（內容, 結束原因, 思考的字數）。結束原因換成和 OpenAI 相同的說法（length／stop）。"""
    parts: list[str] = []
    thinking = replied = 0
    recent = ""
    stop = ""
    done = False
    while True:
        line = response.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").strip()
        if not text.startswith("data:"):
            continue
        try:
            event = json.loads(text[len("data:"):].strip())
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "error":
            error = event.get("error") or {}
            message = f"模型端點回報錯誤：{str(error.get('message', error))[:_BODY_PREVIEW_CHARS]}"
            raise (_Retryable if error.get("type") in ("overloaded_error", "api_error", "rate_limit_error") else ModelError)(message)
        if kind == "content_block_delta":
            delta = event.get("delta") or {}
            stage = ""
            thought = delta.get("thinking") if delta.get("type") == "thinking_delta" else None
            piece = delta.get("text") if delta.get("type") == "text_delta" else None
            if isinstance(thought, str) and thought:
                thinking += len(thought)
                stage, recent = "thinking", (recent if replied == 0 else "") + thought
            if isinstance(piece, str) and piece:
                parts.append(piece)
                stage, recent = "replying", (recent if replied else "") + piece
                replied += len(piece)
            if stage and report:
                recent = recent[-ACTIVITY_TAIL_CHARS:]
                report({"stage": stage, "thinking": thinking, "reply": replied, "tail": recent})
        elif kind == "message_delta":
            stop = (event.get("delta") or {}).get("stop_reason") or stop
        elif kind == "message_stop":
            done = True
            break
    if not done and not stop:
        raise _Retryable("模型的回應到一半中斷了")
    _anthropic_refused(stop)
    return "".join(parts), _ANTHROPIC_FINISH.get(stop, "stop"), thinking


def _read_anthropic_json(raw: bytes) -> tuple[str, str, int]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError as err:
        raise ModelError("模型端點回覆的不是 JSON，URL 可能不是 Anthropic 格式的端點") from err
    blocks = payload.get("content") if isinstance(payload, dict) else None
    if not isinstance(blocks, list):
        raise ModelError("模型端點有回覆，但格式不是 Anthropic 的 messages。請確認設定頁的 API 格式")
    stop = str(payload.get("stop_reason") or "")
    _anthropic_refused(stop)
    text = "".join(str(block.get("text", "")) for block in blocks if isinstance(block, dict) and block.get("type") == "text")
    return text, _ANTHROPIC_FINISH.get(stop, "stop"), 0


def _headers(settings: Settings) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json", "Connection": "close"}
    if is_anthropic(settings):
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if settings.api_key:
            headers[settings.api_key_header or "x-api-key"] = settings.api_key
        return headers
    if settings.api_key_header:
        headers[settings.api_key_header] = settings.api_key
    elif settings.api_key:
        headers["Authorization"] = f"Bearer {settings.api_key}"
    return headers


def _connect(settings: Settings, timeout: float) -> tuple[http.client.HTTPConnection, str]:
    url = urllib.parse.urlsplit(endpoint(settings))
    if url.scheme == "https":
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(url.netloc, timeout=timeout, context=ssl.create_default_context())
    else:
        connection = http.client.HTTPConnection(url.netloc, timeout=timeout)
    return connection, url.path + (f"?{url.query}" if url.query else "")


def _read_stream(response: http.client.HTTPResponse, report: Activity | None = None) -> tuple[str, str, int]:
    """讀事件流，回傳（內容, 結束原因, 思考的字數）。思考內容（reasoning_content）不收，只回報進度。"""
    parts: list[str] = []
    thinking = replied = 0
    recent = ""
    finish = ""
    done = False
    while True:
        line = response.readline()
        if not line:
            break
        text = line.decode("utf-8", errors="replace").strip()
        if not text.startswith("data:"):
            continue
        data = text[len("data:"):].strip()
        if data == "[DONE]":
            done = True
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        if isinstance(chunk.get("error"), dict):
            raise ModelError(f"模型端點回報錯誤：{str(chunk['error'].get('message', chunk['error']))[:_BODY_PREVIEW_CHARS]}")
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            piece = delta.get("content")
            thought = delta.get("reasoning_content") or delta.get("reasoning")
            stage = ""
            if isinstance(thought, str) and thought:
                thinking += len(thought)
                stage, recent = "thinking", (recent if replied == 0 else "") + thought
            if isinstance(piece, str) and piece:
                parts.append(piece)
                stage, recent = "replying", (recent if replied else "") + piece
                replied += len(piece)
            if stage and report:
                recent = recent[-ACTIVITY_TAIL_CHARS:]
                report({"stage": stage, "thinking": thinking, "reply": replied, "tail": recent})
            finish = choice.get("finish_reason") or finish
    if not done and not finish:
        # 沒有結束記號就斷線：內容只到一半，不能當成完整的回覆。
        raise _Retryable("模型的回應到一半中斷了")
    return "".join(parts), finish, thinking


def _read_json(raw: bytes) -> tuple[str, str]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError as err:
        raise ModelError("模型端點回覆的不是 JSON，URL 可能不是 OpenAI 相容的端點") from err
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ModelError("模型端點有回覆，但格式不是 OpenAI 相容的 chat completions")
    content = (choices[0].get("message") or {}).get("content")
    return (content if isinstance(content, str) else ""), choices[0].get("finish_reason") or "", 0


def _once(settings: Settings, body: dict[str, Any], timeout: float, serial: int, report: Activity | None = None,
          cancel: Cancel | None = None) -> tuple[str, str, int]:
    try:
        return _request(settings, body, timeout, serial, report, cancel)
    except (ModelError, _Retryable):
        if cancel:
            cancel.check()  # 取消時連線是我們自己關的：不算連線失敗，也不重試
        raise


def _request(settings: Settings, body: dict[str, Any], timeout: float, serial: int, report: Activity | None, cancel: Cancel | None) -> tuple[str, str, int]:
    started = time.monotonic()
    elapsed = lambda: f"{time.monotonic() - started:.1f}"  # noqa: E731
    connection, path = _connect(settings, timeout)
    answered = False
    try:
        if cancel:
            connection.connect()
            cancel.attach(connection)
        connection.request("POST", path, body=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=_headers(settings))
        response = connection.getresponse()
        answered = True
        log.info("[model #%d] %s 秒後開始回應（HTTP %d）", serial, elapsed(), response.status)
        if response.status != _HTTP_OK:
            detail = response.read().decode("utf-8", errors="replace")[:_BODY_PREVIEW_CHARS]
            message = f"模型端點回覆 HTTP {response.status}。{_STATUS_HINTS.get(response.status, '請確認設定')}。端點的訊息：{detail}"
            raise (_Retryable if response.status in _RETRY_STATUSES else ModelError)(message)
        streamed = "text/event-stream" in (response.getheader("Content-Type") or "").lower()
        if is_anthropic(settings):
            result = _read_anthropic_stream(response, report) if streamed else _read_anthropic_json(response.read())
        elif streamed:
            result = _read_stream(response, report)
        else:
            result = _read_json(response.read())
        log.info("[model #%d] 完成，共 %s 秒（思考 %d 字、回覆 %d 字）", serial, elapsed(), result[2], len(result[0]))
        return result
    except (socket.timeout, TimeoutError) as err:
        state = "回應到一半停住" if answered else "送出請求後沒有任何回應"
        message = f"模型端點超過 {int(timeout)} 秒沒有回應（{state}）"
        log.warning("[model #%d] %s", serial, message)
        raise _Retryable(message) from err
    except (OSError, http.client.HTTPException) as err:
        log.warning("[model #%d] 連線失敗：%s（%s 秒）", serial, err, elapsed())
        if answered:
            raise _Retryable(f"模型的回應到一半中斷了：{err}") from err
        raise _Retryable(f"連不上模型端點：{err}。請確認 URL 與網路。注意 Deska 連模型時不經過代理伺服器") from err
    finally:
        if cancel:
            cancel.attach(None)
        connection.close()


def chat(settings: Settings, messages: list[dict[str, Any]], *, max_tokens: int | None = None, stream: bool = True,
         timeout: float | None = None, retries: int = RETRY_COUNT, on_activity: Activity | None = None,
         cancel: Cancel | None = None, extra: dict[str, Any] | None = None, strict: bool = False,
         details: dict[str, Any] | None = None) -> str:
    """送一次對話，回傳模型的回覆（已去掉思考內容）。失敗時丟出 ModelError。
    on_activity：模型有動靜時呼叫，內容見 Activity；必須立刻返回。cancel：別的執行緒呼叫它的 stop() 可以中止，這裡會丟出 Cancelled。
    extra：另外放進請求的欄位（例如關掉思考的寫法），同名的蓋掉原本的。
    strict：自己指定 max_tokens 時，被截斷或沒有回覆通常直接回傳；設成 True 就照樣丟出 Truncated／EmptyReply。
    details：給了就填入這一次的 thinking（思考字數）、finish（結束原因）、raw（還沒去掉思考標記的內容）。"""
    global _serial  # noqa: PLW0603 - 只是記錄檔裡的流水號
    if not settings.is_configured:
        raise ModelError("還沒設定模型。請到設定頁的「模型」填入模型 URL 與模型名稱。")
    if is_anthropic(settings):
        body = anthropic_body(settings, messages, max_tokens, stream)
    else:
        body = {"model": settings.model, "temperature": TEMPERATURE, "messages": messages}
        if stream:
            body["stream"] = True
        if settings.reasoning_effort.strip():
            body["reasoning_effort"] = settings.reasoning_effort.strip().lower()
        limit = max_tokens or settings.max_output_tokens
        if limit:
            body["max_tokens"] = limit
    body.update(extra or {})
    idle = float(timeout or settings.request_timeout_seconds or DEFAULT_REQUEST_TIMEOUT_SECONDS)
    for attempt in range(retries + 1):
        _serial += 1
        if on_activity:
            on_activity({"stage": "waiting", "thinking": 0, "reply": 0, "tail": ""})
        try:
            if cancel:
                cancel.check()
            content, finish, thinking = _once(settings, body, idle, _serial, on_activity, cancel)
        except _Retryable as err:
            if attempt < retries:
                if on_activity:
                    on_activity({"stage": "retrying", "thinking": 0, "reply": 0, "tail": "", "note": f"{err}，重新送出一次"})
                time.sleep(RETRY_WAIT_SECONDS)
                continue
            raise ModelError(str(err)) from err
        text = strip_think(content)
        if details is not None:
            details.update({"thinking": thinking, "finish": finish, "raw": content})
        checked = strict or not max_tokens
        if finish == "length" and checked:
            used = f"（思考用掉了 {thinking} 個字）" if thinking else ""
            raise (Truncated if text else EmptyReply)(f"模型的輸出被長度上限截斷了，內容不完整{used}。請到設定頁的「模型」調高最大輸出長度或把思考程度調低，或一次整理少一點內容。", thinking)
        if not text and checked:
            if thinking:
                raise EmptyReply(f"模型思考了 {thinking} 個字，但沒有寫出回覆。請到設定頁的「模型」把思考程度調低或調高最大輸出長度，再試一次。", thinking)
            raise EmptyReply("模型有回應，但沒有內容。請再試一次；一直發生的話請確認模型名稱。")
        return text
    raise ModelError("模型沒有回應")  # 走不到這裡，只是讓型別檢查知道一定有回傳
