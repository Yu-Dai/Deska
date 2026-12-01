"""整合測試：真的殼層 + 真的 Agent 服務 + 真的 wiki MCP，模型用假端點；用瀏覽器操作真實頁面。"""
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shell')); sys.path.insert(0, os.path.join(ROOT, 'shell', 'tests'))
from fake_openai import FakeOpenAI
from deska.devserver import make_server
from deska import kbmanager

ANSWER = "鮑率由 **BAUD** 暫存器設定（sample-uart: uart/baud-rate）。\n\n```mermaid\nsequenceDiagram\n  A->>B: 寫入 BAUD\n  B-->>A: RDY\n```"
def responder(body, index):
    last = body["messages"][-1]
    if last["role"] != "tool" and not any(m["role"] == "tool" for m in body["messages"][-3:]):
        return {"tool_calls": [{"name": "wiki__SearchWiki", "arguments": {"terms": "baud rate"}}]}
    return {"text": ANSWER}
fake = FakeOpenAI(responder)
server, core, ui = make_server(0)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({"base": f"http://127.0.0.1:{server.server_address[1]}", "model": fake.base_url, "kb": os.environ["DESKA_LLM_WIKI"] + "/examples/sample-kb"}), flush=True)
sys.stdin.readline()
core.shutdown(); fake.close()
