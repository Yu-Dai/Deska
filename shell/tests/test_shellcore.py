"""殼層行為：用假的視窗層，確認每個情境下顯示了哪些視窗、送了哪些事件。"""
from __future__ import annotations

import shutil
import threading

import pytest

from conftest import llm_wiki_dir
from fake_openai import FakeOpenAI

from deska import paths
from deska.bridge import Api
from deska.shellcore import WINDOW_CHAT, WINDOW_INPUT, WINDOW_ORB, WINDOW_SETTINGS, WINDOW_TOAST, ShellCore

NEEDS_NODE = pytest.mark.skipif(not shutil.which("node") or llm_wiki_dir() is None, reason="需要 node 與 DESKA_LLM_WIKI")
WAIT_SECONDS = 30


class FakeUi:
    def __init__(self):
        self.visible: set[str] = set()
        self.emitted: list[tuple[str, str, object]] = []
        self.hotkeys: list[str] = []
        self.tray: list[tuple[int, int]] = []
        self.toast_shown = threading.Event()
        self.hotkey_error: str | None = None

    def show(self, name):
        self.visible.add(name)
        if name == WINDOW_TOAST:
            self.toast_shown.set()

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
        result = core.save_settings({"model": {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key"}, **extra})
        assert result["ok"], result
        return fake

    yield core, ui, Api(core), configure
    core.shutdown()
    for fake in fakes:
        fake.close()


def test_first_run_opens_model_settings(shell):
    core, ui, api, _ = shell
    core.start()
    assert WINDOW_SETTINGS in ui.visible
    assert api.get_state()["initialTab"] == "model"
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


@NEEDS_NODE
def test_ask_from_input_bar_then_open_from_toast(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "答案在這裡"})
    core.show_input()
    assert WINDOW_INPUT in ui.visible and ui.events(WINDOW_INPUT, "shown")

    result = api.submit({"text": "問題", "images": [], "files": [{"name": "a.txt", "text": "內容"}]})
    assert result["ok"]
    session_id = result["sessionId"]
    assert WINDOW_INPUT not in ui.visible, "送出後輸入框要收起來"
    assert WINDOW_ORB in ui.visible, "預設是縮成呼吸圖示"
    assert WINDOW_CHAT not in ui.visible, "不打斷使用者，不自動開聊天面板"

    assert ui.toast_shown.wait(WAIT_SECONDS)
    toast = api.get_toast()
    assert toast == {"kind": "done", "title": "問題", "message": "答案在這裡", "sessionId": session_id}
    assert api.get_activity() == {"running": 0, "unread": 1, "failed": False}
    assert ui.tray[-1] == (0, 1)
    assert WINDOW_ORB in ui.visible, "有未讀時呼吸圖示留著"
    assert api.list_sessions()["sessions"][0]["unread"] is True

    api.toast_action("open", session_id)
    assert WINDOW_CHAT in ui.visible and WINDOW_TOAST not in ui.visible and WINDOW_ORB not in ui.visible
    assert ui.events(WINDOW_CHAT, "open-session")[-1] == {"sessionId": session_id}
    assert api.get_activity()["unread"] == 0 and api.get_toast() is None

    snapshot = api.load_session(session_id)
    assert snapshot["ok"] and "<attachment name=\"a.txt\">" in snapshot["events"][1]["text"]

    # 在聊天面板追問：事件要即時轉給聊天面板
    ui.toast_shown.clear()
    before = len(ui.events(WINDOW_CHAT, "session-event"))
    assert api.submit({"text": "追問", "sessionId": session_id, "fromChat": True})["ok"]
    assert ui.toast_shown.wait(WAIT_SECONDS)
    forwarded = [payload["event"]["type"] for payload in ui.events(WINDOW_CHAT, "session-event")[before:]]
    assert "text.delta" in forwarded and forwarded[-1] == "turn.finished"


@NEEDS_NODE
def test_hide_mode_and_notifications_off(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"}, window={"after_send": "hide"}, notify={"on_done": False})
    done = threading.Event()
    original = core.coordinator.on_finished
    core.coordinator.on_finished = lambda task, message: (original(task, message), done.set())
    assert api.submit({"text": "x"})["ok"]
    assert WINDOW_ORB not in ui.visible, "設定為縮起時不顯示呼吸圖示"
    assert done.wait(WAIT_SECONDS)
    assert WINDOW_TOAST not in ui.visible and api.get_toast() is None
    assert api.get_activity()["unread"] == 1, "不通知也要記未讀，系統匣看得到"


@NEEDS_NODE
def test_model_error_is_reported_as_failed_toast(shell):
    core, ui, api, configure = shell
    fake = configure(lambda body, index: {"text": "x"})
    fake.close()  # 模型端點掛掉
    assert api.submit({"text": "x"})["ok"]
    assert ui.toast_shown.wait(WAIT_SECONDS)
    toast = api.get_toast()
    assert toast["kind"] == "failed" and "執行時發生錯誤" in toast["message"]
    assert api.get_activity()["failed"] is True


@NEEDS_NODE
def test_knowledge_base_changes_restart_service(shell):
    core, ui, api, configure = shell
    configure(lambda body, index: {"text": "好"})
    assert api.kb_list() == {"ok": True, "knowledgeBases": []}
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
