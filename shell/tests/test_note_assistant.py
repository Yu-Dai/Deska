"""筆記助理：暫存的修改怎麼變成清單、確定寫入、放棄、復原；以及真的啟動服務（Node）用假模型走一輪。"""
from __future__ import annotations

import json
import shutil
import threading
import time

import pytest

from fake_openai import FakeOpenAI

from deska import paths
from deska.notes.assistant import AssistantError, NoteAssistant, plain_line
from deska.notes.store import Store
from deska.settings import Settings, apply_update

IMG = "![圖](../../assets/a.png)"
VPN = f"## 現象\n\nVPN 連不上，錯誤碼 809。\n\n## 解法\n\n重設網路卡。\n\n{IMG}"
MEET = "## 週會\n\n討論排程。\n\n## VPN 補充\n\n改用 UDP 4500 埠。\n\n## 其他\n\n訂便當。"
SID = "s1"


class Rig:
    def __init__(self, tmp_path, settings: Settings | None = None):
        self.store = Store(tmp_path / "筆記")
        self.vpn = self.store.write_note({"title": "VPN", "category": "IT", "tags": ["網路"], "summary": "連線問題", "md": VPN})
        self.meet = self.store.write_note({"title": "週會", "category": "雜記", "md": MEET})
        self.posted: list[tuple[str, dict]] = []
        self.refreshed = 0
        self.settings = settings or Settings()
        self.assistant = NoteAssistant(lambda: self.store, lambda: self.settings, threading.RLock(),
                                       lambda event, payload: self.posted.append((event, payload)), self._changed)

    def _changed(self):
        self.refreshed += 1

    def stage(self, pages: dict, sid: str = SID):
        folder = paths.note_sessions_dir() / sid / "workspace"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "changes.json").write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")

    def page(self, rel, md=None, **more):
        note = self.store.read_note(rel)
        return {"base": rel, "baseMd": note["md"], "category": note["meta"]["category"], "title": note["meta"]["title"],
                "md": note["md"] if md is None else md, "deleted": False, **more}


def test_plain_line_matches_what_the_tools_compare():
    assert plain_line("- **改用** `UDP` 4500 埠。") == "改用udp4500埠。"
    assert plain_line("## 標題") == "" and plain_line("| --- | --- |") == "" and plain_line("```") == "" and plain_line("好") == ""
    assert plain_line(f"說明 {IMG}") == "說明"


def test_changes_list_shows_what_moved_and_what_disappeared(tmp_path):
    rig = Rig(tmp_path)
    assert rig.assistant.changes(SID) == []
    rig.stage({
        rig.vpn: rig.page(rig.vpn, VPN + "\n\n## 改用 UDP\n\n改用 UDP 4500 埠。"),
        rig.meet: rig.page(rig.meet, "## 週會\n\n討論排程。"),
        "new:IT/印表機": {"base": None, "baseMd": "", "category": "IT", "title": "印表機", "md": "裝驅動。", "deleted": False},
    })
    rows = {row["key"]: row for row in rig.assistant.changes(SID)}
    assert [rows[rig.vpn]["op"], rows[rig.meet]["op"], rows["new:IT/印表機"]["op"]] == ["modify", "modify", "create"]
    assert rows[rig.vpn]["name"] == "IT/VPN" and rows[rig.vpn]["lost"] == [] and rows[rig.vpn]["conflict"] == ""
    assert rows[rig.meet]["lost"] == ["訂便當。"], "搬到別頁的不算不見，真的被拿掉的才列出來"
    assert rows[rig.vpn]["oldMd"] == VPN and rows[rig.vpn]["newMd"].endswith("改用 UDP 4500 埠。")

    # 改名、刪除
    rig.stage({rig.vpn: rig.page(rig.vpn, category="網路", title="VPN 連線"), rig.meet: rig.page(rig.meet, deleted=True)})
    rows = {row["key"]: row for row in rig.assistant.changes(SID)}
    assert rows[rig.vpn]["op"] == "move" and rows[rig.vpn]["renamed"] and (rows[rig.vpn]["oldName"], rows[rig.vpn]["name"]) == ("IT/VPN", "網路/VPN 連線")
    assert rows[rig.meet]["op"] == "delete" and rows[rig.meet]["name"] == "雜記/週會" and rows[rig.meet]["newMd"] == ""
    assert "訂便當。" in rows[rig.meet]["lost"]


def test_apply_writes_notes_and_undo_puts_them_back(tmp_path):
    rig = Rig(tmp_path)
    rig.stage({
        rig.vpn: rig.page(rig.vpn, VPN + "\n\n## 改用 UDP\n\n改用 UDP 4500 埠。", category="網路", title="VPN 連線"),
        rig.meet: rig.page(rig.meet, deleted=True),
        "new:IT/印表機": {"base": None, "baseMd": "", "category": "IT", "title": "印表機", "md": "裝驅動。", "deleted": False},
    })
    done = rig.assistant.apply(SID)
    assert done["skipped"] == [] and done["changes"] == [] and done["canUndo"] is True
    assert sorted(item["name"] for item in done["applied"]) == ["IT/印表機", "網路/VPN 連線", "雜記/週會"]
    assert rig.refreshed == 1
    notes = {note["rel"]: note for note in rig.store.list_notes()}
    assert sorted(notes) == ["notes/IT/印表機.md", "notes/網路/VPN 連線.md"]
    moved = rig.store.read_note("notes/網路/VPN 連線.md")
    assert moved["md"].endswith("改用 UDP 4500 埠。") and moved["meta"]["tags"] == ["網路"] and moved["meta"]["summary"] == "連線問題", "標籤與摘要要留著"
    assert [item["title"] for item in rig.store.list_trash()] == ["週會"], "刪除的頁面進最近刪除"

    # 下一則訊息會告訴模型使用者確定了哪些
    assert any("已經確定寫入" in note for note in rig.assistant._notes)

    undone = rig.assistant.undo(SID)
    assert sorted(undone["restored"]) == ["IT/印表機", "網路/VPN 連線", "雜記/週會"] and undone["skipped"] == []
    notes = sorted(note["rel"] for note in rig.store.list_notes())
    assert notes == ["notes/IT/VPN.md", "notes/雜記/週會.md"]
    assert rig.store.read_note("notes/IT/VPN.md")["md"] == VPN and rig.store.read_note("notes/雜記/週會.md")["md"] == MEET
    assert rig.assistant.can_undo(SID) is False
    with pytest.raises(AssistantError):
        rig.assistant.undo(SID)


def test_apply_some_pages_and_discard_the_rest(tmp_path):
    rig = Rig(tmp_path)
    rig.stage({rig.vpn: rig.page(rig.vpn, VPN + "\n\n補一句。"), rig.meet: rig.page(rig.meet, "## 週會\n\n討論排程。")})
    done = rig.assistant.apply(SID, [rig.vpn])
    assert [item["name"] for item in done["applied"]] == ["IT/VPN"] and [row["key"] for row in done["changes"]] == [rig.meet]
    assert rig.store.read_note(rig.meet)["md"] == MEET, "沒選的頁面不動"
    assert rig.assistant.discard(SID, [rig.meet]) == []
    assert rig.store.read_note(rig.meet)["md"] == MEET
    assert any("放棄了這些修改" in note and "雜記/週會" in note for note in rig.assistant._notes)


def test_a_page_edited_meanwhile_is_not_overwritten(tmp_path):
    rig = Rig(tmp_path)
    rig.stage({rig.vpn: rig.page(rig.vpn, VPN + "\n\n補一句。"), rig.meet: rig.page(rig.meet, MEET + "\n\n再補。")})
    rig.store.write_note({"rel": rig.vpn, "title": "VPN", "category": "IT", "md": VPN + "\n\n我自己加的。"})
    rows = {row["key"]: row for row in rig.assistant.changes(SID)}
    assert "又被改過" in rows[rig.vpn]["conflict"] and rows[rig.meet]["conflict"] == ""
    done = rig.assistant.apply(SID)
    assert [item["name"] for item in done["applied"]] == ["雜記/週會"]
    assert done["skipped"] == [{"name": "IT/VPN", "message": rows[rig.vpn]["conflict"]}]
    assert rig.store.read_note(rig.vpn)["md"].endswith("我自己加的。"), "使用者自己的修改不能被蓋掉"
    assert [row["key"] for row in done["changes"]] == [rig.vpn], "沒寫入的留在清單上"

    # 寫入之後又被改過的頁面，復原時不動
    rig.store.write_note({"rel": rig.meet, "title": "週會", "category": "雜記", "md": MEET + "\n\n再補。\n\n之後又改。"})
    undone = rig.assistant.undo(SID)
    assert undone["restored"] == [] and undone["skipped"][0]["name"] == "雜記/週會"
    assert rig.store.read_note(rig.meet)["md"].endswith("之後又改。")


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
def test_assistant_runs_a_turn_with_its_own_service(tmp_path):
    """真的啟動筆記助理的服務：模型（假的）搬一個章節，筆記不動；清單出現兩頁；確定後才寫入。"""
    def responder(body, index):
        last = body["messages"][-1]
        if last["role"] == "user" and "謝謝" not in last["content"]:
            return {"tool_calls": [{"name": "move_section", "arguments": {"page": "雜記/週會", "section": "VPN 補充", "to_page": "IT/VPN"}}]}
        return {"text": "不客氣。" if last["role"] == "user" else "已經把「VPN 補充」搬到 IT/VPN。"}

    fake = FakeOpenAI(responder)
    settings = apply_update(Settings(), {"model": {"base_url": fake.base_url, "model": "fake-model", "api_key": "k"}})
    rig = Rig(tmp_path, settings)
    try:
        sid = rig.assistant.send("把週會裡 VPN 的部分搬過來", None, rig.vpn)["session"]
        deadline = time.time() + 30
        while not any(event == "assistant:state" for event, _ in rig.posted):
            assert time.time() < deadline, "等待助理完成逾時"
            time.sleep(0.05)
        state = next(payload for event, payload in rig.posted if event == "assistant:state")
        assert state["status"] == "done" and state["session"] == sid
        assert sorted(row["name"] for row in state["changes"]) == ["IT/VPN", "雜記/週會"]
        assert all(row["lost"] == [] and row["conflict"] == "" for row in state["changes"])
        assert rig.store.read_note(rig.vpn)["md"] == VPN and rig.store.read_note(rig.meet)["md"] == MEET, "確定之前筆記不能被動到"

        # 模型看得到使用者目前打開哪一頁；工具只有處理筆記的那幾個；看不到知識庫
        first = fake.requests[0]["body"]
        assert "〔目前打開的頁面：IT/VPN〕" in first["messages"][-1]["content"]
        names = sorted(tool["function"]["name"] for tool in first["tools"])
        assert names == sorted(["list_notes", "search_notes", "read_note", "move_section", "append_note", "replace_section",
                                "edit_note", "write_note", "move_note", "delete_note"])
        assert "筆記助理" in first["messages"][0]["content"] and "知識庫清單" not in first["messages"][0]["content"]

        # 面板重新打開：拿得到對話紀錄與還沒確定的修改
        snap = rig.assistant.snapshot(sid)
        assert snap["running"] is False and len(snap["changes"]) == 2
        assert [event["type"] for event in snap["events"] if event["type"] in ("user.message", "tool.result")] == ["user.message", "tool.result"]
        assert rig.assistant.snapshot("gone")["session"] is None, "紀錄不在了就當成沒有對話"

        done = rig.assistant.apply(sid)
        assert len(done["applied"]) == 2 and done["skipped"] == []
        assert rig.store.read_note(rig.vpn)["md"].endswith(f"{IMG}\n\n## VPN 補充\n\n改用 UDP 4500 埠。")
        assert "UDP" not in rig.store.read_note(rig.meet)["md"]

        # 下一則訊息帶著「使用者已經確定寫入」
        rig.posted.clear()
        rig.assistant.send("謝謝", sid, None)
        while not any(event == "assistant:state" for event, _ in rig.posted):
            assert time.time() < deadline + 30
            time.sleep(0.05)
        assert "〔使用者已經確定寫入這些修改：" in fake.requests[-1]["body"]["messages"][-1]["content"]

        # 不留對話歷史：開了新的對話，先前那一場的紀錄就刪掉；按「開新對話」也會刪
        folder = paths.note_sessions_dir()
        assert [item.name for item in folder.iterdir()] == [sid]
        rig.posted.clear()
        second = rig.assistant.send("謝謝", None, None)["session"]
        while not any(event == "assistant:state" for event, _ in rig.posted):
            assert time.time() < deadline + 60
            time.sleep(0.05)
        assert second != sid and [item.name for item in folder.iterdir()] == [second]
        rig.assistant.forget(second)
        assert list(folder.iterdir()) == [] and rig.assistant.snapshot(second)["session"] is None
    finally:
        rig.assistant.stop()
        fake.close()
