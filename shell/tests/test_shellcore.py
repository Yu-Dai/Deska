"""殼層行為：用假的視窗層，確認每個情境下顯示了哪些視窗、送了哪些事件。"""
from __future__ import annotations

import shutil
import threading
import time

import pytest

from conftest import llm_wiki_dir
from fake_openai import FakeOpenAI

from deska import paths
from deska.bridge import Api
from deska.settings import load
from deska.shellcore import WINDOW_CHAT, WINDOW_INPUT, WINDOW_ORB, WINDOW_SETTINGS, WINDOW_TOUR, ShellCore

NEEDS_NODE = pytest.mark.skipif(not shutil.which("node") or llm_wiki_dir() is None, reason="需要 node 與 DESKA_LLM_WIKI")
WAIT_SECONDS = 30


class FakeUi:
    def __init__(self):
        self.visible: set[str] = set()
        self.emitted: list[tuple[str, str, object]] = []
        self.hotkeys: list[str] = []
        self.tray: list[tuple[int, int]] = []
        self.hotkey_error: str | None = None

    def show(self, name, focus=True):
        self.visible.add(name)
        self.focus_requests = getattr(self, "focus_requests", []) + [(name, focus)]

    def hide(self, name):
        self.visible.discard(name)

    def emit(self, name, event, payload):
        self.emitted.append((name, event, payload))

    def set_input_height(self, height):
        self.input_height = height

    def pick_folder(self):
        return "D:/kb/picked"

    def set_hotkey(self, hotkey):
        self.hotkeys.append(hotkey)
        return self.hotkey_error

    def set_note_hotkey(self, hotkey):
        self.note_hotkeys = getattr(self, "note_hotkeys", []) + [hotkey]
        return getattr(self, "note_hotkey_error", None)

    def is_visible(self, name):
        return name in self.visible

    def resize_sticky(self, width, height):
        self.sticky_size = (width, height)

    def move_orb(self, dx, dy):
        self.orb = (getattr(self, "orb", (100, 100))[0] + dx, getattr(self, "orb", (100, 100))[1] + dy)
        return self.orb

    def reset_positions(self):
        self.positions_reset = True

    def pick_files(self):
        return list(getattr(self, "picked", []))

    def pick_save_path(self, filename):
        self.save_asked = filename
        return getattr(self, "save_to", None)

    def set_tray_state(self, running, unread):
        self.tray.append((running, unread))

    def events(self, window, event):
        return [payload for name, kind, payload in self.emitted if name == window and kind == event]


@pytest.fixture
def shell():
    ui = FakeUi()
    core = ShellCore(ui)
    fakes: list[FakeOpenAI] = []

    def configure(responder, **extra):
        fake = FakeOpenAI(responder)
        fakes.append(fake)
        model = {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key"}
        model.update({key: value for key, value in extra.pop("model", {}).items() if key != "base_url"})
        result = core.save_settings({"model": model, **extra})
        assert result["ok"], result
        return fake

    yield core, ui, Api(core), configure
    core.shutdown()
    for fake in fakes:
        fake.close()


def test_first_run_opens_the_tour_then_model_settings(shell):
    core, ui, api, _ = shell
    core.start()
    # 第一次啟動：模型還沒設定，也沒看過導覽 → 開導覽，不開設定頁
    assert WINDOW_TOUR in ui.visible and WINDOW_SETTINGS not in ui.visible
    state = api.tour_state()
    assert state["ok"] and state["seen"] is False and state["model"]["hasKey"] is False
    # 第一次的導覽全部略過：記下看過了，留在設定頁，不會所有視窗都消失只剩系統匣（看起來像閃退）
    assert (state["model"]["apiFormat"], state["model"]["apiKeyHeader"]) == ("openai", "")
    assert api.tour_finish("") == {"ok": True}
    assert ui.visible == {WINDOW_SETTINGS}
    assert load(paths.settings_file()).window.tour_seen is True
    core.shutdown()

    # 之後再啟動（模型還是沒設定）：回到原本的行為，開設定頁的模型分頁
    ui = FakeUi()
    core = ShellCore(ui)
    api = Api(core)
    try:
        core.start()
        assert WINDOW_SETTINGS in ui.visible and WINDOW_TOUR not in ui.visible
        assert api.get_state()["initialTab"] == "model"
        # 從「關於與支援」重新開始導覽
        api.open_tour()
        assert WINDOW_TOUR in ui.visible and (WINDOW_TOUR, "restart", {}) in ui.emitted
        # 完成頁的卡片：關掉導覽，順便開對應的地方
        api.tour_finish("support")
        assert WINDOW_TOUR not in ui.visible and api.get_state()["initialTab"] == "about"
        # 不是第一次的導覽略過：只關掉導覽，不另外開視窗
        ui.hide(WINDOW_SETTINGS)
        api.open_tour()
        api.tour_finish("")
        assert ui.visible == set()
    finally:
        core.shutdown()


def test_first_run_with_a_model_already_set_still_opens_the_tour(shell):
    """模型已經設定好（例如設定是帶進來的）的第一次啟動：一樣開導覽，不會什麼視窗都沒有。"""
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"})
    ui.visible.clear()
    core.start()
    assert WINDOW_TOUR in ui.visible and api.tour_state()["model"]["hasKey"] is True
    api.tour_finish("ask")
    core.shutdown()
    ui = FakeUi()
    core = ShellCore(ui)
    try:
        core.start()
        assert ui.visible == set(), "看過導覽、模型也設定好了：之後啟動才是安靜地待在系統匣"
    finally:
        core.shutdown()


def test_first_run_still_reports_missing_model(shell):
    core, ui, api, _ = shell
    core.start()
    assert ui.hotkeys == ["Ctrl+Alt+Space"]
    result = api.submit({"text": "嗨"})
    assert result["ok"] is False and "設定頁" in result["error"]


def test_invalid_settings_are_rejected_with_reasons(shell):
    core, ui, api, _ = shell
    result = api.save_settings({"model": {"base_url": "not-a-url"}, "window": {"hotkey": "Space"}})
    assert result["ok"] is False and len(result["problems"]) == 2
    assert not paths.settings_file().exists()


def test_hotkey_change_is_applied_and_failure_is_reported(shell):
    core, ui, api, _ = shell
    ui.hotkey_error = "熱鍵 Ctrl+Shift+K 註冊失敗"
    result = api.save_settings({"window": {"hotkey": "Ctrl+Shift+K"}})
    assert result["ok"] and ui.hotkeys == ["Ctrl+Shift+K"]
    assert result["state"]["hotkeyError"] == "熱鍵 Ctrl+Shift+K 註冊失敗"


def wait_until(condition, seconds=WAIT_SECONDS):
    pause = threading.Event()
    for _ in range(seconds * 20):
        if condition():
            return
        pause.wait(0.05)
    raise AssertionError("等待條件逾時")


@NEEDS_NODE
def test_orb_mode_collapses_on_ask_and_on_follow_up(shell):
    core, ui, api, configure = shell
    fake = configure(lambda body, index: {"text": "答案在這裡"})
    core.show_input()
    assert WINDOW_INPUT in ui.visible and ui.events(WINDOW_INPUT, "shown")

    result = api.submit({"text": "問題", "images": [], "files": [{"name": "a.txt", "text": "內容"}]})
    assert result["ok"]
    session_id = result["sessionId"]
    assert WINDOW_INPUT not in ui.visible, "送出後輸入框要收起來"
    assert WINDOW_ORB in ui.visible, "預設是縮成呼吸圖示"
    assert WINDOW_CHAT not in ui.visible, "不打斷使用者，不自動開聊天面板"

    wait_until(lambda: api.get_activity()["running"] == 0)
    assert api.get_activity() == {"running": 0, "unread": 1, "failed": False}
    assert ui.tray[-1] == (0, 1)
    assert WINDOW_ORB in ui.visible, "有未讀時呼吸圖示留著"
    assert api.list_sessions()["sessions"][0]["unread"] is True

    api.orb_click()
    assert WINDOW_CHAT in ui.visible and WINDOW_ORB not in ui.visible
    assert ui.events(WINDOW_CHAT, "open-session")[-1] == {"sessionId": session_id}
    assert api.get_activity()["unread"] == 0

    snapshot = api.load_session(session_id)
    assert snapshot["ok"] and "<attachment name=\"a.txt\">" in snapshot["events"][1]["text"]

    # 在聊天面板追問：人就是要看這段對話，面板留著，不縮成呼吸圖示，看著的回答也不算未讀
    before = len(ui.events(WINDOW_CHAT, "session-event"))
    assert api.submit({"text": "追問", "sessionId": session_id, "fromChat": True})["ok"]
    assert WINDOW_CHAT in ui.visible and WINDOW_ORB not in ui.visible
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert api.get_activity()["unread"] == 0
    assert core.outbox.flush()
    forwarded = [payload["event"]["type"] for payload in ui.events(WINDOW_CHAT, "session-event")[before:]]
    assert "text.delta" in forwarded and forwarded[-1] == "turn.finished"
    assert "# 知識庫清單" not in fake.requests[0]["body"]["messages"][0]["content"], "沒有掛載知識庫時不該有清單"


@NEEDS_NODE
def test_stay_mode_keeps_chat_open_without_orb(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"}, window={"after_send": "stay"})
    result = api.submit({"text": "x"})
    assert result["ok"]
    assert WINDOW_INPUT not in ui.visible and WINDOW_CHAT in ui.visible, "不收起：直接開聊天面板看回答"
    assert WINDOW_ORB not in ui.visible
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert api.get_activity()["unread"] == 0, "正看著的對話不算未讀"
    assert api.submit({"text": "追問", "sessionId": result["sessionId"], "fromChat": True})["ok"]
    assert WINDOW_CHAT in ui.visible and WINDOW_ORB not in ui.visible
    wait_until(lambda: api.get_activity()["running"] == 0)

    # 關掉聊天面板後才完成的回答要算未讀
    api.hide_window(WINDOW_CHAT)
    assert api.submit({"text": "再問", "sessionId": result["sessionId"], "fromChat": True})["ok"]
    api.hide_window(WINDOW_CHAT)
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert api.get_activity()["unread"] == 1


@NEEDS_NODE
def test_hide_mode_shows_no_orb(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"}, window={"after_send": "hide"})
    assert api.submit({"text": "x"})["ok"]
    assert WINDOW_ORB not in ui.visible and WINDOW_CHAT not in ui.visible
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert WINDOW_ORB not in ui.visible
    assert api.get_activity()["unread"] == 1 and ui.tray[-1] == (0, 1), "沒有圖示也要記未讀，系統匣看得到"


@NEEDS_NODE
def test_model_error_is_reported_as_failed(shell):
    core, ui, api, configure = shell
    fake = configure(lambda body, index: {"text": "x"})
    fake.close()  # 模型端點掛掉
    result = api.submit({"text": "x"})
    assert result["ok"]
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert api.get_activity()["failed"] is True
    assert core.coordinator.task(result["sessionId"]).status == "failed"


@NEEDS_NODE
def test_limits_and_mounted_knowledge_bases_reach_the_agent(shell):
    core, ui, api, configure = shell
    from deska import kbmanager
    assert kbmanager.add(str(llm_wiki_dir() / "examples" / "sample-kb")).ok
    fake = configure(lambda body, index: {"tool_calls": [{"name": "wiki__SearchWiki", "arguments": {"terms": "uart"}}]},
                     model={"base_url": "PLACEHOLDER", "model": "fake", "api_key": "k", "max_steps": 2})
    result = api.submit({"text": "x"})
    assert result["ok"]
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert len(fake.requests) == 2, "步數上限設為 2，模型只會被呼叫兩次"
    system = fake.requests[0]["body"]["messages"][0]["content"]
    assert "## 知識庫 sample-uart：DB1 UART 範例知識庫" in system and "（共 12 頁）" in system
    assert "# 知識庫清單" in system and "完整目錄" not in system, "清單只有標題與摘要，不能說成完整"
    assert "- uart/baud-rate：鮑率計算 — UART0 鮑率的計算式" in system and "## 怎麼查" in system and "不需要先搜尋" not in system
    assert core.coordinator.task(result["sessionId"]).status == "failed"


def test_viewer_payload_round_trip(shell):
    core, ui, api, _ = shell
    api.open_viewer({"kind": "svg", "title": "圖表", "content": "<svg></svg>"})
    assert "viewer" in ui.visible and api.get_view()["kind"] == "svg"
    assert ui.events("viewer", "view")[-1]["title"] == "圖表"


@NEEDS_NODE
def test_knowledge_base_changes_restart_service(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"})
    assert api.kb_list()["knowledgeBases"] == []
    bad = api.kb_add("/no/such/folder", False)
    assert bad["ok"] is False and "找不到" in bad["message"]

    target = str(llm_wiki_dir() / "examples" / "sample-kb")
    generation = core.service.generation
    assert api.kb_add(target, False)["ok"]
    deadline = threading.Event()
    for _ in range(WAIT_SECONDS * 10):
        if core.service.generation > generation and core.service.running:
            break
        deadline.wait(0.1)
    assert core.service.generation > generation, "加入知識庫後要重啟服務才會生效"
    listed = api.kb_list()["knowledgeBases"]
    assert [kb["name"] for kb in listed] == ["sample-uart"] and listed[0]["enabled"]
    assert api.kb_browse() == "D:/kb/picked"


def test_single_instance_hands_commands_to_the_first(tmp_path):
    from deska import singleinstance

    assert singleinstance.acquire() is True
    received: list[dict] = []
    got = threading.Event()
    singleinstance.listen(lambda command: (received.append(command), got.set()))
    assert singleinstance.acquire() is False, "同一個資料夾的第二次嘗試拿不到鎖"
    assert singleinstance.hand_off({"action": "add", "paths": ["D:/a.pdf"]}, wait_seconds=3)
    assert got.wait(3) and received == [{"action": "add", "paths": ["D:/a.pdf"]}]


def test_add_window_collects_paths_and_reports_what_will_happen(shell, tmp_path):
    core, ui, api, _ = shell
    note = tmp_path / "note.md"
    note.write_text("# 筆記\n", encoding="utf-8")
    binary = tmp_path / "pic.bin"
    binary.write_bytes(b"\x00\x01\x02")
    core.open_add([str(note)])
    core.open_add([str(binary), str(note)])
    assert "addkb" in ui.visible
    state = api.add_state()
    assert state["paths"] == [str(note), str(binary)], "重複的路徑只留一筆"
    assert [(item["name"], item["kind"]) for item in state["items"]] == [("note.md", "text"), ("pic.bin", "skip")]
    assert state["needsConversion"] is False and state["precise"]["available"] is False
    assert ui.events("addkb", "add-state")[-1]["paths"] == state["paths"]

    ui.picked = [str(tmp_path / "more.txt")]
    assert len(api.add_pick(False)["paths"]) == 3
    assert api.add_remove_path(str(binary))["paths"] == [str(note), str(tmp_path / "more.txt")]
    assert api.add_submit("D:/nope", "weird")["ok"] is False
    assert api.add_clear()["paths"] == []
    assert api.add_submit("D:/nope", "fast") == {"ok": False, "error": "還沒有選擇要加入的檔案或資料夾"}
    assert api.context_menu()["supported"] is False


@NEEDS_NODE
def test_catalog_refreshes_when_knowledge_base_changes_outside_deska(shell, tmp_path):
    import shutil as files
    from deska import kbmanager

    core, ui, api, configure = shell
    kb_root = tmp_path / "kb"
    files.copytree(llm_wiki_dir() / "examples" / "sample-kb", kb_root)
    assert kbmanager.add(str(kb_root)).ok
    fake = configure(lambda body, index: {"text": "好", "delay": 1.5 if index == 1 else 0})
    core.catalog_check_seconds = 0.2
    core.start()
    wait_until(lambda: core.service.running)

    assert api.submit({"text": "第一題"})["ok"]
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert "新加的頁面" not in fake.requests[0]["body"]["messages"][0]["content"]
    generation = core.service.generation

    # 模擬在 Deska 以外入庫：目錄檔多了一頁。這時剛好有一題正在回答，要等它結束才更新。
    assert api.submit({"text": "第二題"})["ok"]
    index = kb_root / "index.md"
    index.write_text(index.read_text(encoding="utf-8") + "- [[uart/new-page]] 新加的頁面 — 在別處入庫的\n", encoding="utf-8")
    threading.Event().wait(0.8)
    assert core.service.generation == generation, "回答進行中不重啟"
    wait_until(lambda: api.get_activity()["running"] == 0)
    wait_until(lambda: core.service.generation > generation and core.service.running)

    assert api.submit({"text": "第三題"})["ok"]
    wait_until(lambda: api.get_activity()["running"] == 0)
    assert "- uart/new-page：新加的頁面 — 在別處入庫的" in fake.requests[-1]["body"]["messages"][0]["content"]
    stable = core.service.generation
    threading.Event().wait(0.8)
    assert core.service.generation == stable, "目錄沒變時不會一直重啟"


def test_orb_can_be_dragged_and_position_is_remembered(shell):
    from deska import settings as settings_module

    core, ui, api, _ = shell
    api.orb_drag(30, -12, False)
    assert ui.orb == (130, 88) and core.settings.window.orb_x is None, "拖曳途中不存檔"
    api.orb_drag(-200, 5, True)
    assert (core.settings.window.orb_x, core.settings.window.orb_y) == (-70, 93), "座標可以是負數（副螢幕在左邊）"
    assert settings_module.load(paths.settings_file()).window.orb_x == -70
    api.orb_drag("x", None, True)  # 介面送來壞資料時不出錯


def test_input_position_is_remembered_and_can_be_reset(shell):
    from deska import settings as settings_module

    core, ui, api, _ = shell
    core.remember_input_position(-1500, 900)  # 拖到左邊的第二個螢幕
    saved = settings_module.load(paths.settings_file()).window
    assert (saved.input_x, saved.input_bottom) == (-1500, 900)
    api.orb_drag(10, 10, True)
    assert api.reset_positions() == {"ok": True} and ui.positions_reset
    cleared = settings_module.load(paths.settings_file()).window
    assert (cleared.input_x, cleared.input_bottom, cleared.orb_x, cleared.orb_y) == (None, None, None, None)


@NEEDS_NODE
def test_delete_session_removes_it_but_not_while_answering(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "慢慢回答", "delay": 1.5} if index == 1 else {"text": "好"})
    first = api.submit({"text": "第一題"})["sessionId"]
    wait_until(lambda: api.get_activity()["running"] == 0)
    second = api.submit({"text": "第二題"})["sessionId"]
    refused = api.delete_session(second)
    assert refused["ok"] is False and "停止回答" in refused["message"]
    wait_until(lambda: api.get_activity()["running"] == 0)

    folder = paths.sessions_dir() / first
    assert folder.is_dir() and api.get_activity()["unread"] == 2
    api.open_chat(first)
    assert api.delete_session(first) == {"ok": True, "message": ""}
    assert not folder.exists()
    assert [item["id"] for item in api.list_sessions()["sessions"]] == [second]
    assert api.chat_ready() == {"sessionId": None}, "刪掉正在看的對話後，聊天面板回到新對話"
    assert api.get_activity()["unread"] == 1

    for bad in ("../settings", "..", "", "no-such-session", "a/b"):
        assert api.delete_session(bad)["ok"] is False
    assert paths.settings_file().exists(), "編號不合格時不能刪到別的東西"


def test_progress_updates_only_send_the_job_list(shell):
    """入庫進行中的進度更新一份文件會來幾百次：只送工作清單，不重新掃描檔案與檢查每個知識庫。"""
    core, ui, _, _ = shell

    class Job:
        id, state, step = "j1", "working", "寫入中"

        def as_dict(self):
            return {"id": self.id, "state": self.state}

    core._on_ingest_change(Job())
    full = len(ui.events("addkb", "add-state"))
    assert full >= 1, "狀態改變時送完整的畫面狀態"
    for _ in range(5):
        core._on_ingest_change(Job())
    assert len(ui.events("addkb", "add-state")) == full, "狀態沒變就不再送完整的畫面狀態"
    assert core.outbox.flush()
    updates = ui.events("addkb", "add-job")
    assert 1 <= len(updates) <= 5 and updates[-1]["id"] == "j1", "只送有變動的那一筆；來不及送的合併成較新的一筆"


def test_outbox_merges_text_and_keeps_only_the_latest_replaceable_update():
    from deska.outbox import compact

    def delta(kind, text, session="s1"):
        return ("chat", "session-event", {"sessionId": session, "event": {"type": kind, "text": text}}, "")

    done = ("chat", "session-event", {"sessionId": "s1", "event": {"type": "turn.finished", "seq": 9}}, "")
    batch = [delta("reasoning.delta", "先"), delta("reasoning.delta", "想"), delta("text.delta", "答"), delta("text.delta", "案"),
             ("addkb", "add-job", {"id": "j1", "n": 1}, "j1"), delta("text.delta", "。"), delta("text.delta", "x", "s2"),
             ("addkb", "add-job", {"id": "j1", "n": 2}, "j1"), done]
    sent = compact(batch)
    assert [(item[1], item[2].get("event", {}).get("text"), item[2].get("n")) for item in sent] == [
        ("session-event", "先想", None), ("session-event", "答案。", None),
        ("session-event", "x", None), ("add-job", None, 2), ("session-event", None, None)], sent


def test_slow_window_does_not_block_whoever_posts_updates():
    from deska.outbox import Outbox

    got = []
    box = Outbox(lambda window, event, payload: (time.sleep(0.3), got.append(payload)))
    started = time.time()
    for index in range(200):
        box.post("chat", "session-event", {"sessionId": "s", "event": {"type": "text.delta", "text": str(index % 10)}})
    assert time.time() - started < 0.2, "排進佇列不能等畫面"
    assert box.flush(10)
    assert "".join(item["event"]["text"] for item in got) == "".join(str(i % 10) for i in range(200)), "內容不能少也不能亂序"
    assert len(got) < 20, "來不及送的要合併"
    box.stop()


def test_relative_links_are_found_in_mounted_knowledge_bases(shell, tmp_path, monkeypatch):
    """回答裡的來源是知識庫內的相對路徑：由程式到已掛載的知識庫裡找，文字檔在檢視視窗排版顯示。"""
    import shutil

    from deska import kbmanager, links
    from deska.shellcore import WINDOW_VIEWER

    core, ui, api, _ = shell
    sample = tmp_path / "sample-kb"
    shutil.copytree(llm_wiki_dir() / "examples" / "sample-kb", sample)
    assert kbmanager.add(str(sample)).ok
    page = next(item.stem for item in (sample / "wiki" / "uart").glob("*.md"))

    for href in (f"uart/{page}", f"wiki/uart/{page}.md", f"./uart/{page}.md#某一節", f"../uart/{page}"):
        result = api.open_link({"href": href})
        assert result["ok"], (href, result)
        view = ui.events(WINDOW_VIEWER, "view")[-1]
        assert view["kind"] == "page" and view["path"] == f"wiki/uart/{page}.md" and view["content"].startswith("---")
    assert WINDOW_VIEWER in ui.visible

    # 頁面裡的連結：相對於那一頁所在的資料夾
    result = api.open_link({"href": "pin-mux.md", "from": {"kb": view["kb"], "path": "wiki/gpio/other.md"}})
    assert result["ok"] and ui.events(WINDOW_VIEWER, "view")[-1]["path"] == "wiki/gpio/pin-mux.md"

    # 模型把出處寫成一般文字時，畫面問哪些真的是知識庫裡的檔案：有的才變成可以點的連結
    name = kbmanager.list_knowledge_bases()[0][0].name
    asked = [f"{name}/uart/{page}", f"uart/{page}", "[[gpio/pin-mux]]".strip("[]"), "dev/ttyS0", "uart/no-such-page", "https://example.com/a/b"]
    assert api.known_links(asked) == asked[:3]

    # 檢視視窗可以在檔案總管中顯示開著的檔案：位置是開啟時記下來的，不是畫面送來的
    assert ui.events(WINDOW_VIEWER, "view")[-1]["canReveal"] is True
    shown = []
    monkeypatch.setattr("deska.notes.osutil.IS_WINDOWS", True)
    monkeypatch.setattr("deska.notes.osutil.reveal_file", shown.append)
    assert api.reveal_view()["ok"] and shown == [sample / "wiki" / "gpio" / "pin-mux.md"]
    api.open_viewer({"kind": "svg", "title": "流程圖", "content": "<svg/>"})
    assert api.reveal_view()["ok"] is False, "不是知識庫裡的檔案（例如回答裡的流程圖）就沒有位置可以顯示"

    # 頁面引用的圖片：知識庫裡的路徑是從根目錄寫起的（assets/…），頁面卻在 raw/ 或 wiki/ 底下，由程式對到實際的檔案
    picture = sample / "assets" / "manual" / "img-001.png"
    picture.parent.mkdir(parents=True, exist_ok=True)
    picture.write_bytes(b"\x89PNG\r\n\x1a\n")
    for where in ("raw/manual.md", f"wiki/uart/{page}.md"):
        asked = ["assets/manual/img-001.png", "../../assets/manual/img-001.png", "assets/manual/gone.png", "https://example.com/a.png"]
        assert api.page_images({"kb": view["kb"], "path": where, "srcs": asked}) == {asked[0]: picture.as_uri(), asked[1]: picture.as_uri()}, where

    missing = api.open_link({"href": "uart/no-such-page"})
    assert missing["ok"] is False and "找不到" in missing["message"] and "wiki/uart/no-such-page.md" in missing["message"]
    assert api.open_link({"href": "C:/Windows/system32/cmd.exe"})["ok"] is False
    assert links.clean("../../etc/passwd") == "etc/passwd", "不能用 .. 跑到知識庫外面"

    # 兩個知識庫都有同名的檔案：列出來讓使用者選，選了之後只開那一個
    second = tmp_path / "second-kb"
    shutil.copytree(sample, second)
    config = second / "kb.json"
    config.write_text(config.read_text(encoding="utf-8").replace(view["kb"], "second-kb", 1), encoding="utf-8")
    assert kbmanager.add(str(second)).ok
    both = api.open_link({"href": f"uart/{page}"})
    assert both["ok"] is False and sorted(choice["kb"] for choice in both["choices"]) == sorted([view["kb"], "second-kb"])
    picked = api.open_link({"href": both["choices"][0]["path"], "kb": "second-kb"})
    assert picked["ok"] and ui.events(WINDOW_VIEWER, "view")[-1]["kb"] == "second-kb"


def test_subagent_progress_is_slimmed_and_never_blocks_the_reader(shell):
    """分頭查詢的過程只把「在做什麼」送到畫面：逐字輸出不送，內容不送；畫面再慢，送的人也不用等。"""
    core, ui, _, _ = shell
    core._chat_session = "s1"
    slow = {"calls": 0}
    original = ui.emit

    def slow_emit(name, event, payload):
        slow["calls"] += 1
        time.sleep(0.2)
        original(name, event, payload)

    ui.emit = slow_emit
    core.outbox._send = slow_emit
    started = time.time()
    for index in range(300):
        core._on_session_event("s1", {"type": "subagent.event", "subagentId": "sub-1", "event": {"type": "text.delta", "text": "字"}})
    core._on_session_event("s1", {"type": "subagent.event", "subagentId": "sub-1", "event": {
        "type": "assistant.message", "text": "很長的內容" * 500, "reasoning": "想了很多" * 500,
        "toolCalls": [{"id": "c1", "name": "wiki__ReadWiki", "input": {"kb": "a", "pages": ["uart/init"]}}]}})
    core._on_session_event("s1", {"type": "subagent.event", "subagentId": "sub-1", "event": {"type": "tool.started", "callId": "c1"}})
    assert time.time() - started < 0.2, "讀取模型輸出的那一邊不能等畫面"
    assert core.outbox.flush()
    sent = ui.events(WINDOW_CHAT, "session-event")
    assert [item["event"]["event"] for item in sent] == [
        {"type": "assistant.message", "toolCalls": [{"name": "wiki__ReadWiki", "input": {"kb": "a", "pages": ["uart/init"]}}]}]
