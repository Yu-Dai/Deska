"""整理筆記時連模型端點的方式（OpenAI 相容的 /chat/completions）。用的是設定頁「模型」那一份設定，
不經過問答與入庫用的 Agent 服務：整理筆記是固定的兩步，不需要工具。做法與 Agent 服務相同：

1. 不經過系統的代理伺服器，直接連模型閘道。
2. 每個請求都開一條新連線，不重複使用閒置的連線。公司網路的設備常會悄悄切斷閒置連線，
   重複使用時請求會被送進一條已經死掉的連線，等很久才發現。
3. 連線上超過指定秒數沒有任何資料（還沒回應，或回應到一半停住）就放棄，並自動重試一次。
4. 金鑰預設放在 Authorization: Bearer；有填 API Key Header 就放在那個 header。
5. 模型的思考內容（串流裡的 reasoning_content，或回覆裡的 <think>…</think>）不採用。

每個請求的時間會寫進記錄檔，回應慢的時候可以對照。
"""
from __future__ import annotations

import http.client
import json
import logging
import re
import socket
import ssl
import time
import urllib.parse
from typing import Any

from ..settings import DEFAULT_REQUEST_TIMEOUT_SECONDS, ModelSettings as Settings

log = logging.getLogger("deska")

RETRY_COUNT = 1
RETRY_WAIT_SECONDS = 2
TEMPERATURE = 0.2
_BODY_PREVIEW_CHARS = 300
_HTTP_OK = 200
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_STATUS_HINTS = {
    401: "金鑰或 API Key Header 不對",
    403: "金鑰沒有使用這個模型的權限",
    404: "URL 或模型名稱不對（URL 只填到 /v1）",
}
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_serial = 0


class ModelError(Exception):
    """給使用者看的錯誤：訊息要說明發生什麼事與怎麼處理。"""


class _Retryable(Exception):
    """連不上、逾時、回應到一半中斷、端點暫時性錯誤：可以再試一次。"""


def strip_think(text: str) -> str:
    return _THINK.sub("", text or "").strip()


def _headers(settings: Settings) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json", "Connection": "close"}
    if settings.api_key_header:
        headers[settings.api_key_header] = settings.api_key
    elif settings.api_key:
        headers["Authorization"] = f"Bearer {settings.api_key}"
    return headers


def _connect(settings: Settings, timeout: float) -> tuple[http.client.HTTPConnection, str]:
    url = urllib.parse.urlsplit(settings.base_url.rstrip("/") + "/chat/completions")
    if url.scheme == "https":
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(url.netloc, timeout=timeout, context=ssl.create_default_context())
    else:
        connection = http.client.HTTPConnection(url.netloc, timeout=timeout)
    return connection, url.path + (f"?{url.query}" if url.query else "")


def _read_stream(response: http.client.HTTPResponse) -> tuple[str, str]:
    """讀事件流，回傳（內容, 結束原因）。思考內容（reasoning_content）不收。"""
    parts: list[str] = []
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
            piece = (choice.get("delta") or {}).get("content")
            if isinstance(piece, str):
                parts.append(piece)
            finish = choice.get("finish_reason") or finish
    if not done and not finish:
        # 沒有結束記號就斷線：內容只到一半，不能當成完整的回覆。
        raise _Retryable("模型的回應到一半中斷了")
    return "".join(parts), finish


def _read_json(raw: bytes) -> tuple[str, str]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError as err:
        raise ModelError("模型端點回覆的不是 JSON，URL 可能不是 OpenAI 相容的端點") from err
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ModelError("模型端點有回覆，但格式不是 OpenAI 相容的 chat completions")
    content = (choices[0].get("message") or {}).get("content")
    return (content if isinstance(content, str) else ""), choices[0].get("finish_reason") or ""


def _once(settings: Settings, body: dict[str, Any], timeout: float, serial: int) -> tuple[str, str]:
    started = time.monotonic()
    elapsed = lambda: f"{time.monotonic() - started:.1f}"  # noqa: E731
    connection, path = _connect(settings, timeout)
    answered = False
    try:
        connection.request("POST", path, body=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=_headers(settings))
        response = connection.getresponse()
        answered = True
        log.info("[model #%d] %s 秒後開始回應（HTTP %d）", serial, elapsed(), response.status)
        if response.status != _HTTP_OK:
            detail = response.read().decode("utf-8", errors="replace")[:_BODY_PREVIEW_CHARS]
            message = f"模型端點回覆 HTTP {response.status}。{_STATUS_HINTS.get(response.status, '請確認設定')}。端點的訊息：{detail}"
            raise (_Retryable if response.status in _RETRY_STATUSES else ModelError)(message)
        if "text/event-stream" in (response.getheader("Content-Type") or "").lower():
            result = _read_stream(response)
        else:
            result = _read_json(response.read())
        log.info("[model #%d] 完成，共 %s 秒", serial, elapsed())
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
        connection.close()


def chat(settings: Settings, messages: list[dict[str, Any]], *, max_tokens: int | None = None, stream: bool = True,
         timeout: float | None = None, retries: int = RETRY_COUNT) -> str:
    """送一次對話，回傳模型的回覆（已去掉思考內容）。失敗時丟出 ModelError。"""
    global _serial  # noqa: PLW0603 - 只是記錄檔裡的流水號
    if not settings.is_configured:
        raise ModelError("還沒設定模型。請到設定頁的「模型」填入模型 URL 與模型名稱。")
    body: dict[str, Any] = {"model": settings.model, "temperature": TEMPERATURE, "messages": messages}
    if stream:
        body["stream"] = True
    if settings.reasoning_effort.strip():
        body["reasoning_effort"] = settings.reasoning_effort.strip().lower()
    limit = max_tokens or settings.max_output_tokens
    if limit:
        body["max_tokens"] = limit
    idle = float(timeout or settings.request_timeout_seconds or DEFAULT_REQUEST_TIMEOUT_SECONDS)
    for attempt in range(retries + 1):
        _serial += 1
        try:
            content, finish = _once(settings, body, idle, _serial)
        except _Retryable as err:
            if attempt < retries:
                time.sleep(RETRY_WAIT_SECONDS)
                continue
            raise ModelError(str(err)) from err
        text = strip_think(content)
        if finish == "length" and not max_tokens:
            raise ModelError("模型的輸出被長度上限截斷了，內容不完整。請到設定調高 max output tokens，或一次整理少一點內容。")
        if not text and not max_tokens:
            raise ModelError("模型有回應，但沒有內容。請再試一次；一直發生的話請確認模型名稱。")
        return text
    raise ModelError("模型沒有回應")  # 走不到這裡，只是讓型別檢查知道一定有回傳
