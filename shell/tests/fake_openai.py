"""測試用的假模型端點：模擬 OpenAI 相容的 /chat/completions 串流回覆，並記下收到的請求。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

Reply = dict[str, Any]  # {"text": str} 或 {"tool_calls": [{"name": str, "arguments": dict}]}，可加 "delay": 秒


class FakeOpenAI:
    def __init__(self, responder: Callable[[dict, int], Reply]) -> None:
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # 測試時不印存取紀錄
                return

            def do_POST(self) -> None:  # noqa: N802 - http.server 規定的名稱
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                outer.requests.append({"headers": dict(self.headers), "body": body})
                reply = responder(body, len(outer.requests) - 1)
                if reply.get("delay"):
                    threading.Event().wait(reply["delay"])
                calls = reply.get("tool_calls", [])
                # "finish" 可以指定結束原因（例如 "length"：輸出被上限截斷）；"cut_call" 模擬寫到一半被截斷的工具呼叫。
                finish = reply.get("finish") or ("tool_calls" if calls else "stop")
                if body.get("stream") is not True:
                    message = {"role": "assistant", "content": reply.get("text", "")}
                    data = json.dumps({"id": "fake", "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": finish}]}).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()

                def chunk(delta: dict, finish_reason: str | None = None) -> None:
                    payload = {"id": "fake", "object": "chat.completion.chunk", "created": 0, "model": "fake",
                               "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}
                    self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
                    self.wfile.flush()

                chunk({"role": "assistant", "content": ""})
                reasoning = reply.get("reasoning", "")
                for start in range(0, len(reasoning), 6):
                    chunk({"reasoning_content": reasoning[start:start + 6]})
                text = reply.get("text", "")
                for start in range(0, len(text), 8):
                    chunk({"content": text[start:start + 8]})
                if reply.get("hang"):   # 回答寫到一半就不動了：連線開著，但不再送任何東西
                    threading.Event().wait(reply["hang"])
                for index, call in enumerate(calls):
                    chunk({"tool_calls": [{"index": index, "id": f"call_{len(outer.requests)}_{index}", "type": "function",
                                           "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}))}}]})
                cut = reply.get("cut_call")
                if cut:
                    chunk({"tool_calls": [{"index": 0, "id": f"call_{len(outer.requests)}_cut", "type": "function",
                                           "function": {"name": cut["name"], "arguments": cut["arguments_text"]}}]})
                chunk({}, finish)
                usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
                self.wfile.write(f"data: {json.dumps({'id': 'fake', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'fake', 'choices': [], 'usage': usage})}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
