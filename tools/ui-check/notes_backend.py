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


def assistant_reply(body):
    """筆記助理：第一步把「隨手亂記」的內容加到另一頁並刪掉它，第二步回報。"""
    last = body["messages"][-1]
    if last["role"] != "user":
        return {"content": "已經把「隨手亂記」的內容整理到另一頁，並把它刪掉了。\n\n請在下面的清單看前後對照，確定之後才會寫入。", "slow": 0.3}
    if "哪幾頁" in last["content"]:
        return {"reasoning": "使用者只是想知道哪裡有提到。", "content": "有提到的頁面：**IT/隨手亂記**。", "slow": 0.2}
    notes = core.notes.store.list_notes()
    source = next(note for note in notes if note["title"] == "隨手亂記")
    target = next(note for note in notes if note["title"] != "隨手亂記")
    moved = core.notes.store.read_note(source["rel"])["md"]
    return {"reasoning": "先把內容加到目標頁，再刪掉原本那一頁。", "slow": 0.6, "tool_calls": [
        {"name": "append_note", "arguments": {"page": f"{target['category']}/{target['title']}", "content": "## 隨手亂記搬來的\n\n" + moved}},
        {"name": "delete_note", "arguments": {"page": f"{source['category']}/{source['title']}"}}]}


def responder(body):
    system = body["messages"][0]["content"]
    if "筆記助理" in system:
        return assistant_reply(body)
    if "歸檔" in system:
        page = core.notes.store.list_pages()[0]
        return {"reasoning": "使用者記了 VPN 連不上的處理方式，還有一筆和 Amy 確認帳號的待辦。現有主題裡沒有 VPN，應該開一個新主題放在 IT 底下。", "slow": 2.5, "content": json.dumps({"groups": [{"title": "VPN 連線", "category": "IT", "summary": "VPN 連不上時的處理", "tags": ["vpn"],
                                       "items": [{"page": page["id"], "text": page["md"]}],
                                       "reminders": [{"title": "跟 Amy 確認 VPN 帳號", "date": DUE_DAY, "time": "15:00"}]}]}, ensure_ascii=False)}
    return "## 現象\n\nVPN 連不上，重開 GlobalProtect 之後恢復。\n\n## 待辦\n\n- [ ] 跟 Amy 確認 VPN 帳號"


class FakeKb:
    """知識庫用假的：送出後 2 秒當作使用者確認合併了。真的入庫流程由殼層的測試走。"""

    def __init__(self):
        self.states = {}
        self.opened = 0

    def targets(self):
        return [{"target": "/kb/team", "title": "團隊手冊", "writable": True, "reason": ""},
                {"target": "/kb/shared", "title": "產品規格", "writable": False, "reason": "這個共享知識庫要有維護金鑰才能加入內容"}]

    def submit(self, folder, target):
        job = f"job-{len(self.states) + 1}"
        self.states[job] = "working"
        threading.Timer(2.0, self.finish, [job]).start()
        return job

    def finish(self, job):
        self.states[job] = "merged"
        core.notes.kb_job_changed()

    def job_state(self, job_id):
        return self.states.get(job_id)

    def open_progress(self):
        self.opened += 1

    def export_dir(self):
        from pathlib import Path
        return Path(os.environ["DESKA_DATA_DIR"]) / "notes-export"


core.notes.kb = FakeKb()
fake = FakeOpenAI(responder)
core.save_settings({"model": {"base_url": fake.url, "model": "fake-model"}})
core.notes.start()
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({"base": f"http://127.0.0.1:{server.server_address[1]}", "notes": str(core.notes.store.root), "due": DUE_DAY + "T15:00"}), flush=True)
sys.stdin.readline()
core.shutdown(); fake.close()
