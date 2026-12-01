"""設定頁的「測試連線」：直接向模型端點送一個最小的請求，回報成功或說明哪裡不對。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .settings import ModelSettings

TEST_TIMEOUT_SECONDS = 30
_BODY_PREVIEW_CHARS = 300
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def test_model(model: ModelSettings) -> tuple[bool, str]:
    if not model.is_configured:
        return False, "請先填入模型 URL 與模型名稱"
    headers = {"Content-Type": "application/json"}
    if model.api_key_header:
        headers[model.api_key_header] = model.api_key
    elif model.api_key:
        headers["Authorization"] = f"Bearer {model.api_key}"
    body = json.dumps({"model": model.model, "messages": [{"role": "user", "content": "回覆 OK 兩個字母"}], "max_tokens": 16}).encode("utf-8")
    request = urllib.request.Request(model.base_url.rstrip("/") + "/chat/completions", data=body, headers=headers, method="POST")
    try:
        # 背景的 Agent 服務（Node）連模型時不走系統代理，所以這裡也不走，測試結果才代表實際使用時的狀況。
        with _DIRECT.open(request, timeout=TEST_TIMEOUT_SECONDS) as response:  # 網址由使用者在設定頁填入
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:_BODY_PREVIEW_CHARS]
        hints = {401: "金鑰或 API Key Header 不對", 403: "金鑰沒有使用這個模型的權限", 404: "URL 或模型名稱不對（URL 只填到 /v1）"}
        return False, f"模型端點回覆 HTTP {err.code}。{hints.get(err.code, '請確認設定')}。端點的訊息：{detail}"
    except (urllib.error.URLError, OSError) as err:
        return False, f"連不上模型端點：{getattr(err, 'reason', err)}。請確認 URL 與網路。注意 Deska 連模型時不經過代理伺服器"
    except ValueError:
        return False, "模型端點回覆的不是 JSON，URL 可能不是 OpenAI 相容的端點"
    if not isinstance(payload.get("choices"), list) or not payload["choices"]:
        return False, "模型端點有回覆，但格式不是 OpenAI 相容的 chat completions"
    return True, "連線成功，模型有回覆。"
