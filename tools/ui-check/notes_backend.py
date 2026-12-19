"""筆記頁面的檢查用後端：真的殼層（筆記資料夾在暫存位置），模型用假端點。由 notes-check.js 啟動。"""
import json
import os
import sys
import threading
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shell')); sys.path.insert(0, os.path.join(ROOT, 'shell', 'tests'))
from fake_note_model import FakeOpenAI
from deska.devserver import make_server

server, core, ui = make_server(0)
DUE_DAY = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")


def responder(body):
    system = body["messages"][0]["content"]
    if "歸檔" in system:
        page = core.notes.store.list_pages()[0]
        return json.dumps({"groups": [{"title": "VPN 連線", "category": "IT", "summary": "VPN 連不上時的處理", "tags": ["vpn"],
                                       "items": [{"page": page["id"], "text": page["md"]}],
                                       "reminders": [{"title": "跟 Amy 確認 VPN 帳號", "date": DUE_DAY, "time": "15:00"}]}]}, ensure_ascii=False)
    return "## 現象\n\nVPN 連不上，重開 GlobalProtect 之後恢復。\n\n## 待辦\n\n- [ ] 跟 Amy 確認 VPN 帳號"


fake = FakeOpenAI(responder)
core.save_settings({"model": {"base_url": fake.url, "model": "fake-model"}})
core.notes.start()
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({"base": f"http://127.0.0.1:{server.server_address[1]}", "notes": str(core.notes.store.root), "due": DUE_DAY + "T15:00"}), flush=True)
sys.stdin.readline()
core.shutdown(); fake.close()
