"""Agent 服務的 HTTP 用戶端。只用標準函式庫，而且一律不走系統代理（對象永遠是 127.0.0.1）。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterator

REQUEST_TIMEOUT_SECONDS = 30
# 服務每 15 秒送一次 ping；超過這個時間沒有任何資料就當作連線斷了。
STREAM_IDLE_TIMEOUT_SECONDS = 45

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class AgentClient:
    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self.token = token

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            self.url + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with _OPENER.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            try:
                detail = json.loads(err.read().decode("utf-8")).get("error", {})
            except ValueError:
                detail = {}
            raise ApiError(err.code, detail.get("code", "http_error"), detail.get("message", f"HTTP {err.code}")) from err

    # scope：這場對話只查哪幾個知識庫（代號的清單）。None 表示不改，空清單表示查全部。

    def create_session(self, message: str, images: list[dict] | None = None, files: list[dict] | None = None,
                       scope: list[str] | None = None) -> dict:
        body: dict[str, Any] = {"message": message, "images": images or [], "files": files or []}
        if scope is not None:
            body["scope"] = scope
        return self._request("POST", "/sessions", body)

    def send_message(self, session_id: str, text: str, images: list[dict] | None = None, files: list[dict] | None = None,
                     scope: list[str] | None = None) -> dict:
        body: dict[str, Any] = {"text": text, "images": images or [], "files": files or []}
        if scope is not None:
            body["scope"] = scope
        return self._request("POST", f"/sessions/{session_id}/messages", body)

    def list_sessions(self) -> list[dict]:
        return self._request("GET", "/sessions")["sessions"]

    def get_session(self, session_id: str) -> dict:
        return self._request("GET", f"/sessions/{session_id}")

    def history(self, session_id: str, after: int = 0) -> dict:
        """一次取回已記錄的事件：{"session": ..., "events": [...]}。"""
        return self._request("GET", f"/sessions/{session_id}/history?after={after}")

    def interrupt(self, session_id: str) -> bool:
        return bool(self._request("POST", f"/sessions/{session_id}/interrupt")["interrupted"])

    def resume(self, session_id: str) -> dict:
        return self._request("POST", f"/sessions/{session_id}/resume")

    def decide(self, session_id: str, call_id: str, decision: str) -> None:
        self._request("POST", f"/sessions/{session_id}/approvals/{urllib.parse.quote(call_id, safe='')}", {"decision": decision})

    def image_url(self, session_id: str, file: str) -> str:
        """給 <img> 用的網址。token 放在網址參數，因為圖片標籤不能自訂 header。"""
        return f"{self.url}/sessions/{session_id}/images/{urllib.parse.quote(file)}?token={self.token}"

    def stream_events(self, session_id: str, after: int = 0) -> Iterator[dict[str, Any]]:
        """逐筆產生事件（已解析的 JSON）。連線結束時迭代也結束，由呼叫端決定要不要重連。"""
        request = urllib.request.Request(
            f"{self.url}/sessions/{session_id}/events?after={after}",
            headers={"Authorization": f"Bearer {self.token}", "Accept": "text/event-stream"},
        )
        with _OPENER.open(request, timeout=STREAM_IDLE_TIMEOUT_SECONDS) as response:
            event_name, data_lines = "", []
            for raw in response:
                line = raw.decode("utf-8").rstrip("\r\n")
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
                elif line == "":
                    if event_name and event_name != "ping" and data_lines:
                        try:
                            yield json.loads("\n".join(data_lines))
                        except ValueError:
                            pass
                    event_name, data_lines = "", []
