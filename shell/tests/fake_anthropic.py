"""測試用的假模型端點：模擬 Anthropic 格式的 /v1/messages（串流與非串流），並記下收到的請求。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

Reply = dict[str, Any]  # {"text": str}，可加 "thinking": str、"stop": 結束原因（預設 end_turn）


class FakeAnthropic:
    def __init__(self, responder: Callable[[dict, int], Reply]) -> None:
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # 測試時不印存取紀錄
                return

            def do_POST(self) -> None:  # noqa: N802 - http.server 規定的名稱
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                outer.requests.append({"path": self.path, "headers": {name.lower(): value for name, value in self.headers.items()}, "body": body})
                reply = responder(body, len(outer.requests) - 1)
                stop = reply.get("stop", "end_turn")
                text = reply.get("text", "")
                if body.get("stream") is not True:
                    data = json.dumps({"id": "msg_fake", "type": "message", "role": "assistant", "model": body.get("model"),
                                       "content": [{"type": "text", "text": text}], "stop_reason": stop,
                                       "usage": {"input_tokens": 10, "output_tokens": 5}}).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()

                def event(payload: dict[str, Any]) -> None:
                    self.wfile.write(f"event: {payload['type']}\ndata: {json.dumps(payload)}\n\n".encode())
                    self.wfile.flush()

                event({"type": "message_start", "message": {"id": "msg_fake", "type": "message", "role": "assistant", "content": [],
                                                              "stop_reason": None, "usage": {"input_tokens": 10, "output_tokens": 0}}})
                index = 0
                thinking = reply.get("thinking", "")
                if thinking:
                    event({"type": "content_block_start", "index": index, "content_block": {"type": "thinking", "thinking": ""}})
                    for start in range(0, len(thinking), 6):
                        event({"type": "content_block_delta", "index": index, "delta": {"type": "thinking_delta", "thinking": thinking[start:start + 6]}})
                    event({"type": "content_block_stop", "index": index})
                    index += 1
                event({"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
                event({"type": "ping"})
                for start in range(0, len(text), 8):
                    event({"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": text[start:start + 8]}})
                event({"type": "content_block_stop", "index": index})
                event({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}})
                event({"type": "message_stop"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
