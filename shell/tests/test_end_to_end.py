"""端到端：真的啟動 Agent 服務（Node）與 wiki MCP，模型用假端點。

需要 Node 22.18 以上，以及用 DESKA_LLM_WIKI 指到已安裝相依套件的 llm-wiki；缺任何一項就略過。
"""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest

from conftest import llm_wiki_dir
from fake_openai import FakeOpenAI

from deska import kbmanager
from deska.client import ApiError
from deska.service import AgentService, ServiceError
from deska.settings import Settings, apply_update
from deska import scope
from deska.tasks import STATUS_DONE, STATUS_RUNNING, STATUS_STOPPED, Coordinator

WIKI = llm_wiki_dir()
pytestmark = pytest.mark.skipif(not shutil.which("node") or WIKI is None, reason="需要 node 與 DESKA_LLM_WIKI")
TINY_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
WAIT_SECONDS = 30


class Rig:
    def __init__(self, responder, **model):
        self.fake = FakeOpenAI(responder)
        self.settings = apply_update(Settings(), {"model": {
            "base_url": self.fake.base_url, "model": "fake-model", "api_key": "key-xyz", "api_key_header": "api-key", **model}})
        self.logs: list[str] = []
        self.service = AgentService(on_log=self.logs.append)
        self.coordinator = Coordinator(self.service, lambda: self.settings)
        self.finished: list[tuple[str, str, str]] = []
        self.activity: list[int] = []
        self.events: list[dict] = []
        self.done = threading.Event()
        self.coordinator.on_event = lambda session_id, event: self.events.append(event)
        self.coordinator.on_activity = self.activity.append
        self.coordinator.on_finished = self._finished

    def _finished(self, task, message):
        self.finished.append((task.session_id, task.status, message))
        self.done.set()

    def wait(self):
        assert self.done.wait(WAIT_SECONDS), "等待任務完成逾時\n" + "\n".join(self.logs[-20:])
        self.done.clear()

    def close(self):
        self.coordinator.stop()
        self.fake.close()


@pytest.fixture
def rig_factory():
    rigs: list[Rig] = []

    def make(responder, **model):
        rig = Rig(responder, **model)
        rigs.append(rig)
        return rig

    yield make
    for rig in rigs:
        rig.close()


def test_question_is_answered_from_mounted_knowledge_base(rig_factory):
    added = kbmanager.add(str(WIKI / "examples" / "sample-kb"))
    assert added.ok, added.message
    listed, error = kbmanager.list_knowledge_bases()
    assert error == "" and [kb.name for kb in listed] == ["sample-uart"] and listed[0].enabled

    def responder(body, index):
        if index == 0:
            return {"tool_calls": [{"name": "wiki__SearchWiki", "arguments": {"terms": "baud rate"}}]}
        return {"text": "鮑率由 **BAUD** 暫存器設定（sample-uart: uart/baud-rate）。"}

    rig = rig_factory(responder, context_length=32000, max_output_tokens=1500)
    session_id = rig.coordinator.submit("UART 的鮑率怎麼設定？", images=[{"mediaType": "image/png", "data": TINY_PNG}])
    assert rig.coordinator.running_count() == 1
    rig.wait()

    assert rig.service.warnings == []
    assert rig.finished == [(session_id, STATUS_DONE, "鮑率由 BAUD 暫存器設定（sample-uart: uart/baud-rate）。")]
    assert rig.activity[0] == 1 and rig.activity[-1] == 0

    first, second = rig.fake.requests[0], rig.fake.requests[1]
    assert first["headers"].get("api-key") == "key-xyz", "金鑰要放在設定的 header"
    assert first["body"]["max_tokens"] == 1500
    tool_names = [tool["function"]["name"] for tool in first["body"]["tools"]]
    assert "wiki__SearchWiki" in tool_names and "wiki__GrepWiki" in tool_names and "read_file" in tool_names
    # 寫檔只能寫在這場對話自己的資料夾（交出成品用）；執行指令不提供
    assert "write_file" in tool_names and "run_command" not in tool_names
    assert any(part.get("type") == "image_url" for part in first["body"]["messages"][-1]["content"])
    tool_message = next(m for m in second["body"]["messages"] if m["role"] == "tool")
    assert "baud" in tool_message["content"].lower(), "wiki MCP 的搜尋結果要回到模型"

    snapshot = rig.coordinator.snapshot(session_id)
    kinds = [event["type"] for event in snapshot["events"]]
    assert kinds[0] == "session.created" and kinds[-1] == "turn.finished" and "tool.result" in kinds
    assert snapshot["draft"] == ""
    assert any(event["type"] == "text.delta" for event in rig.events), "串流文字要即時轉給介面"

    task = rig.coordinator.task(session_id)
    assert task.unread
    rig.coordinator.mark_read(session_id)
    assert [item["id"] for item in rig.coordinator.sessions()] == [session_id]

    # 追問：同一個 session，再跑一輪
    rig.coordinator.submit("謝謝", session_id=session_id)
    rig.wait()
    assert len(rig.fake.requests) == 3
    assert rig.finished[-1][1] == STATUS_DONE


def test_scope_limits_which_knowledge_bases_the_model_can_search(rig_factory):
    """提問範圍從殼層一路傳到 wiki 工具：範圍外的知識庫查不到；追問沒帶範圍時沿用；改了範圍就生效。"""
    assert kbmanager.add(str(WIKI / "examples" / "sample-kb")).ok

    def responder(body, index):
        if index % 2 == 0:
            return {"tool_calls": [{"name": "wiki__SearchWiki", "arguments": {"terms": "baud rate"}}]}
        return {"text": "好"}

    def tool_result(request):
        return next(m for m in reversed(request["body"]["messages"]) if m["role"] == "tool")["content"]

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("鮑率？", scope=["another-kb"])
    rig.wait()
    blocked = tool_result(rig.fake.requests[1])
    assert "another-kb" in blocked and "baud" not in blocked.lower(), blocked
    assert scope.of_session(session_id) == ["another-kb"]
    # 模型呼叫工具時送出的參數裡沒有範圍：範圍是服務補上的，模型看不到也改不了
    call = next(m for m in rig.fake.requests[1]["body"]["messages"] if m["role"] == "assistant" and m.get("tool_calls"))
    assert "_scope" not in call["tool_calls"][0]["function"]["arguments"]

    # 追問沒有帶範圍：沿用這場對話原本的
    rig.coordinator.submit("再查一次", session_id=session_id)
    rig.wait()
    assert "another-kb" in tool_result(rig.fake.requests[3])

    # 中途改範圍：馬上生效
    rig.coordinator.submit("換一個查", session_id=session_id, scope=["sample-uart"])
    rig.wait()
    assert "baud" in tool_result(rig.fake.requests[5]).lower()
    assert scope.of_session(session_id) == ["sample-uart"]

    # 改回全部（空的範圍）
    rig.coordinator.submit("全部都查", session_id=session_id, scope=[])
    rig.wait()
    assert "baud" in tool_result(rig.fake.requests[7]).lower()
    assert scope.of_session(session_id) == []


def test_disabling_knowledge_base_and_restart_removes_it(rig_factory):
    target = str(WIKI / "examples" / "sample-kb")
    assert kbmanager.add(target).ok
    rig = rig_factory(lambda body, index: {"text": "好"})
    rig.coordinator.submit("x")
    rig.wait()
    assert any("已掛載 1 個知識庫" in line for line in rig.logs)

    assert kbmanager.set_enabled(target, False).ok
    rig.logs.clear()
    rig.coordinator.restart_service()
    assert any("已掛載 0 個知識庫" in line for line in rig.logs)
    listed, _ = kbmanager.list_knowledge_bases()
    assert listed[0].enabled is False
    assert kbmanager.remove(target).ok
    assert kbmanager.list_knowledge_bases() == ([], "")


def test_running_task_survives_service_restart(rig_factory):
    release = threading.Event()

    def responder(body, index):
        if index == 0:
            release.wait(10)
            return {"text": "這個回覆不會被收到"}
        return {"text": "重啟後完成"}

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("慢慢來")
    while not rig.fake.requests:
        threading.Event().wait(0.05)
    rig.coordinator.restart_service()
    release.set()
    rig.wait()
    assert rig.finished[-1] == (session_id, STATUS_DONE, "重啟後完成")


def test_interrupt_stops_task(rig_factory):
    rig = rig_factory(lambda body, index: {"text": "太慢", "delay": 5})
    session_id = rig.coordinator.submit("x")
    while not rig.fake.requests:
        threading.Event().wait(0.05)
    assert rig.coordinator.interrupt(session_id) is True
    rig.wait()
    assert rig.finished[-1][1] == STATUS_STOPPED
    assert rig.coordinator.task(session_id).status != STATUS_RUNNING


def test_interrupt_stops_an_answer_that_stalled_halfway(rig_factory):
    """模型回答到一半就不動了（連線還開著）：按停止要馬上停，不能等到模型端逾時。"""
    import time

    rig = rig_factory(lambda body, index: {"text": "寫到一半的回答，後面就沒有了", "hang": 60})
    session_id = rig.coordinator.submit("x")
    while not rig.fake.requests:
        threading.Event().wait(0.05)
    threading.Event().wait(1.5)   # 等前半段的文字送到
    started = time.monotonic()
    assert rig.coordinator.interrupt(session_id) is True
    rig.wait()
    assert time.monotonic() - started < 5
    assert rig.finished[-1][1] == STATUS_STOPPED
    assert rig.coordinator.task(session_id).status != STATUS_RUNNING


def test_unconfigured_model_gives_actionable_error():
    coordinator = Coordinator(AgentService(), Settings)
    with pytest.raises(ServiceError, match="設定頁"):
        coordinator.submit("x")


def test_bad_request_is_reported(rig_factory):
    rig = rig_factory(lambda body, index: {"text": "好"})
    with pytest.raises(ApiError):
        rig.coordinator.submit("   ")


def test_stuck_model_request_is_abandoned_and_retried(rig_factory):
    """模型端點卡住（收到請求但不回應）時，不能一直等：超過設定的秒數就放棄並重試。"""
    import time

    def responder(body, index):
        if index == 0:
            return {"text": "這個回覆太晚，不會被用到", "delay": 20}
        return {"text": "重試後成功"}

    rig = rig_factory(responder, request_timeout_seconds=2)
    started = time.monotonic()
    session_id = rig.coordinator.submit("問題")
    rig.wait()
    elapsed = time.monotonic() - started
    assert rig.finished[-1] == (session_id, STATUS_DONE, "重試後成功")
    assert elapsed < 15, f"應該在逾時後很快重試成功，實際花了 {elapsed:.1f} 秒"
    assert any("超過 2 秒沒有回應" in line for line in rig.logs), "逾時要記在紀錄裡，方便事後查"
    assert any("[model #" in line and "開始回應" in line for line in rig.logs), "每個模型請求的時間要記在紀錄裡"


def test_long_wiki_output_goes_to_the_model_directly(rig_factory):
    """wiki 的查詢結果比骨幹預設的 8000 字元長時，要直接給模型，不能逼它再用 read_file 去讀暫存檔。"""
    assert kbmanager.add(str(WIKI / "examples" / "sample-kb")).ok
    pages = ["uart/baud-rate", "uart/controller", "uart/driver-source", "uart/fifo-and-interrupt", "uart/frame-format",
             "uart/spec-summary", "uart/status-register", "guide/init-uart", "guide/debug-no-output", "guide/polling-vs-interrupt"]

    def responder(body, index):
        if index == 0:
            return {"tool_calls": [{"name": "wiki__ReadWiki", "arguments": {"kb": "sample-uart", "pages": pages}}]}
        return {"text": "讀完了"}

    rig = rig_factory(responder)
    rig.coordinator.submit("把 UART 相關的頁面都讀一遍")
    rig.wait()
    tool_message = next(m for m in rig.fake.requests[1]["body"]["messages"] if m["role"] == "tool")
    assert len(tool_message["content"]) > 8_000, "這個測試要用超過舊門檻的輸出才有意義"
    assert "tool-results" not in tool_message["content"] and "read_file" not in tool_message["content"]
    assert "status-register" in tool_message["content"], "最後一頁也要在給模型的內容裡"


def test_stream_that_stalls_midway_is_resumed_automatically(rig_factory):
    """模型回應到一半停住（開始回應後就沒有資料）：放棄後自動接續同一段對話，使用者不用重問。"""
    import socket
    import threading as th

    # 第一個請求：送出回應的開頭後就不再送任何資料。之後的請求交給正常的假端點。
    real = None

    def responder(body, index):
        return {"text": "接續後成功"}

    rig = rig_factory(responder, request_timeout_seconds=2)
    real = rig.fake.base_url
    stall = socket.socket()
    stall.bind(("127.0.0.1", 0))
    stall.listen(8)
    count = {"n": 0}

    def handle(connection, number):
        connection.recv(65536)
        if number == 1:
            connection.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n\r\n")
            th.Event().wait(30)  # 開始回應後停住
        else:
            connection.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n")
            payload = '{"id":"f","object":"chat.completion.chunk","created":0,"model":"f","choices":[{"index":0,"delta":{"role":"assistant","content":"接續後成功"},"finish_reason":null}]}'
            done = '{"id":"f","object":"chat.completion.chunk","created":0,"model":"f","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}'
            connection.sendall(f"data: {payload}\n\ndata: {done}\n\ndata: [DONE]\n\n".encode())
        connection.close()

    def serve():
        while True:
            try:
                connection, _ = stall.accept()
            except OSError:
                return
            count["n"] += 1
            # 每條連線各自處理：第一條會停住很久，不能擋到後面重試的連線
            th.Thread(target=handle, args=(connection, count["n"]), daemon=True).start()

    th.Thread(target=serve, daemon=True).start()
    rig.settings.model.base_url = f"http://127.0.0.1:{stall.getsockname()[1]}/v1"
    try:
        session_id = rig.coordinator.submit("問題")
        rig.wait()
        assert rig.finished[-1] == (session_id, STATUS_DONE, "接續後成功"), rig.finished
        assert any("回應到一半停住" in line for line in rig.logs)
        assert count["n"] >= 2
    finally:
        stall.close()


def test_reasoning_is_forwarded_live_and_kept_in_history(rig_factory):
    """模型的思考內容要即時轉給介面，重新打開對話時也還在。"""
    def responder(body, index):
        # 即時片段不會重播；真的模型要幾秒才吐第一個字，這裡也慢一點，等殼層接上事件串流。
        return {"text": "答案", "reasoning": "先想一下這題要查什麼。", "delay": 0.5}

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("問題")
    rig.wait()
    live = "".join(event["text"] for event in rig.events if event["type"] == "reasoning.delta")
    assert live == "先想一下這題要查什麼。"
    message = next(event for event in rig.coordinator.snapshot(session_id)["events"] if event["type"] == "assistant.message")
    assert message["reasoning"] == "先想一下這題要查什麼。" and message["text"] == "答案"


def test_reasoning_effort_is_sent_only_when_configured(rig_factory):
    """設定頁填了思考程度才隨請求送出；沒填就不帶這個欄位，由模型端自己決定。"""
    plain = rig_factory(lambda body, index: {"text": "好"})
    plain.coordinator.submit("問題")
    plain.wait()
    assert "reasoning_effort" not in plain.fake.requests[0]["body"]

    low = rig_factory(lambda body, index: {"text": "好"}, reasoning_effort="low")
    low.coordinator.submit("問題")
    low.wait()
    assert low.fake.requests[0]["body"]["reasoning_effort"] == "low"


def test_subagents_are_offered_only_when_turned_on(rig_factory):
    """設定頁打開「分頭查詢」才提供 delegate 工具與交辦的規則；預設關閉。"""
    def tools_and_prompt(rig):
        rig.coordinator.submit("問題")
        rig.wait()
        body = rig.fake.requests[0]["body"]
        return [tool["function"]["name"] for tool in body.get("tools", [])], body["messages"][0]["content"]

    names, prompt = tools_and_prompt(rig_factory(lambda body, index: {"text": "好"}))
    assert "delegate" not in names and "探索型問題交給 subagent" not in prompt
    names, prompt = tools_and_prompt(rig_factory(lambda body, index: {"text": "好"}, use_subagents=True))
    assert "delegate" in names and "探索型問題交給 subagent" in prompt and "type 填 explore" in prompt and "## 交辦給 subagent" not in prompt


def test_follow_up_on_a_conversation_opened_from_history_is_followed_to_the_end(rig_factory):
    """Deska 重啟後從歷史紀錄打開舊對話再追問：只跟新的這一輪，不能被上一輪的「結束」騙到而停止追蹤。"""
    rig = rig_factory(lambda body, index: {"text": f"第 {index + 1} 次回答"})
    session_id = rig.coordinator.submit("第一個問題")
    rig.wait()
    # 模擬重啟：殼層不再記得這段對話，問答服務裡的紀錄還在。
    rig.coordinator._tasks.clear()
    rig.events.clear()
    rig.finished.clear()

    assert rig.coordinator.submit("再追問", session_id=session_id) == session_id
    rig.wait()
    assert rig.finished == [(session_id, STATUS_DONE, "第 2 次回答")]
    assert [event["text"] for event in rig.events if event["type"] == "user.message"] == ["再追問"], "不重播上一輪的事件"
    assert [event["text"] for event in rig.events if event["type"] == "assistant.message"] == ["第 2 次回答"]


def test_a_stop_that_is_ignored_ends_the_service_instead(rig_factory, monkeypatch):
    """問答服務不理會停止的要求時（原因不明，只在使用者的電腦上出現過）：結束它的行程再重新啟動，
    這段對話要真的停下來、紀錄裡有結尾，之後還能繼續問。"""
    def responder(body, index):
        return {"text": "寫到一半", "hang": 60} if index == 0 else {"text": "第二次的回答"}

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("x")
    while not rig.fake.requests:
        threading.Event().wait(0.05)
    threading.Event().wait(1.0)
    real_interrupt = rig.coordinator.interrupt
    ignored = []
    monkeypatch.setattr(rig.coordinator, "interrupt", lambda sid: ignored.append(sid) or True)   # 服務說「好」但什麼都沒做
    old_pid = rig.service._process.pid

    def restarted():
        monkeypatch.setattr(rig.coordinator, "interrupt", real_interrupt)
    original_restart = rig.coordinator.restart_service
    monkeypatch.setattr(rig.coordinator, "restart_service", lambda: (original_restart(), restarted()))

    result = rig.coordinator.stop_answer(session_id, grace=1.0)
    assert result["stopped"] and result["forced"] and "強制" in result["message"]
    assert ignored == [session_id]
    assert rig.service._process.pid != old_pid
    assert rig.finished[-1][:2] == (session_id, STATUS_STOPPED)
    history = rig.coordinator.client().history(session_id)
    assert history["events"][-1]["type"] == "turn.finished" and history["events"][-1]["reason"] == "interrupted"
    assert history["session"]["status"] == "idle"
    rig.done.clear()
    rig.coordinator.submit("再問一次", session_id=session_id)
    rig.wait()
    assert rig.finished[-1] == (session_id, STATUS_DONE, "第二次的回答")


def test_a_stop_that_works_does_not_restart_the_service(rig_factory):
    rig = rig_factory(lambda body, index: {"text": "寫到一半", "hang": 60})
    session_id = rig.coordinator.submit("x")
    while not rig.fake.requests:
        threading.Event().wait(0.05)
    old_pid = rig.service._process.pid
    assert rig.coordinator.stop_answer(session_id) == {"stopped": True, "forced": False, "message": ""}
    assert rig.service._process.pid == old_pid
