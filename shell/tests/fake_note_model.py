"""測試用的假模型端點（OpenAI 相容）。回應內容由測試給的函式決定。"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

# 回應函式收到請求內容，回傳要給的文字，或 dict 指定特殊行為：
#   {"status": 500, "body": "…"}  回覆錯誤
#   {"stall": 秒數}                送出標頭後停住不動
#   {"content": "…", "finish": "length", "reasoning": "…", "cut": True}
#   {"tool_calls": [{"name": "…", "arguments": {…}}]}  呼叫工具（筆記助理用）
Responder = Callable[[dict[str, Any]], Any]


class FakeOpenAI:
    def __init__(self, responder: Responder) -> None:
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                outer.requests.append({"path": self.path, "headers": {key.lower(): value for key, value in self.headers.items()}, "body": body})
                answer = responder(body)
                spec = answer if isinstance(answer, dict) else {"content": answer}
                if spec.get("status"):
                    data = str(spec.get("body", "")).encode("utf-8")
                    self.send_response(spec["status"])
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                content, finish = spec.get("content", ""), spec.get("finish", "stop")
                if not body.get("stream"):
                    data = json.dumps({"choices": [{"message": {"content": content}, "finish_reason": finish}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if spec.get("stall"):
                    self.wfile.flush()
                    time.sleep(spec["stall"])
                    return

                def event(delta: dict[str, Any], reason: str | None = None) -> None:
                    chunk = {"choices": [{"delta": delta, "finish_reason": reason}]}
                    self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                if spec.get("reasoning"):
                    event({"reasoning_content": spec["reasoning"]})
                    time.sleep(spec.get("slow", 0))   # 思考完停一下再開始寫，畫面的檢查才看得到
                calls = spec.get("tool_calls") or []
                for index, call in enumerate(calls):
                    event({"tool_calls": [{"index": index, "id": f"call_{len(outer.requests)}_{index}", "type": "function",
                                           "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}), ensure_ascii=False)}}]})
                if calls:
                    time.sleep(spec.get("slow", 0))
                    event({}, "tool_calls")
                    self.wfile.write(b"data: [DONE]\n\n")
                    return
                half = len(content) // 2
                event({"content": content[:half]})
                if spec.get("cut"):
                    return  # 回應到一半就斷線
                event({"content": content[half:]})
                event({}, finish)
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
