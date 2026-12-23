"""MCP：使用者加入的 MCP 伺服器。貼上設定的辨識、儲存、測試連線，以及從殼層一路到模型的整條路。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from deska import exttools, kbmanager, paths, scope, service, settings as settings_module
from test_end_to_end import WIKI, rig_factory  # noqa: F401 - rig_factory 是 fixture
from test_shellcore import shell  # noqa: F401 - fixture

FIXTURE = Path(__file__).resolve().parents[2] / "agent" / "test" / "fixtures" / "http-mcp.mjs"

# IT 文件上的寫法
IT_STYLE = """{
  "mcpServers": {
    "jira-ai-hub": {
      "type": "streamableHttp",
      "url": "https://jira.example.invalid/jira-ai-hub-mcp/mcp",
      "headers": { "Authorization": "Bearer <YOUR_JIRA_PAT>" }
    }
  }
}"""
# 另一種工具的寫法：外層叫 servers，類型叫 remote，多一個 enabled
OTHER_STYLE = """{
  "servers": {
    "jira-ai-hub": {
      "type": "remote",
      "url": "https://jira.example.invalid/jira-ai-hub-mcp/mcp",
      "headers": { "Authorization": "Bearer abc123" },
      "enabled": true
    }
  }
}"""


@pytest.fixture
def mcp_server():
    """一個真的網址型 MCP 伺服器，要求 Authorization 是 Bearer secret。"""
    process = subprocess.Popen([paths.node_exe(), str(FIXTURE), "Bearer secret"], stdout=subprocess.PIPE, text=True)
    try:
        yield process.stdout.readline().strip()
    finally:
        process.kill()
        process.wait()


def test_pasted_settings_in_either_style_become_the_same_draft():
    it, other = exttools.parse_pasted(IT_STYLE)[0], exttools.parse_pasted(OTHER_STYLE)[0]
    for draft in (it, other):
        assert (draft["suggestedId"], draft["title"], draft["type"]) == ("jira-ai-hub", "jira-ai-hub", "http")
        assert draft["url"] == "https://jira.example.invalid/jira-ai-hub-mcp/mcp"
    assert it["token"] == "" and "佔位文字" in it["notes"][0], "範例裡的佔位文字不能當成金鑰"
    assert other["token"] == "abc123" and other["notes"] == [], "Bearer 由 Deska 補，表格裡只放 Token"

    # 只複製到中間那一段，或只貼一個伺服器的內容
    fragment = '"jira": { "url": "https://x.invalid/mcp", "type": "sse", "headers": {"X-Api-Key": "k"} },'
    draft = exttools.parse_pasted(fragment)[0]
    assert (draft["suggestedId"], draft["type"], draft["headers"]) == ("jira", "sse", {"X-Api-Key": "k"})
    assert exttools.parse_pasted('{"url": "https://x.invalid/mcp"}')[0]["title"] == "x.invalid"

    # 要在電腦上執行程式的那一種不支援：說清楚，不要默默略過
    with pytest.raises(exttools.ExternalToolError, match="執行程式"):
        exttools.parse_pasted('{"mcpServers": {"local": {"command": "npx", "args": ["x"]}}}')
    mixed = exttools.parse_pasted('{"mcpServers": {"local": {"command": "npx"}, "web": {"url": "https://x.invalid/mcp"}}}')
    assert len(mixed) == 1 and "local" in mixed[0]["notes"][-1]
    for bad in ("", "不是 JSON", '{"mcpServers": {}}'):
        with pytest.raises(exttools.ExternalToolError):
            exttools.parse_pasted(bad)


def test_saving_keeps_the_token_secret_and_out_of_the_ui():
    tools, saved = exttools.apply([], {"title": "公司 Jira", "url": " https://jira.example.invalid/mcp ", "token": "abc123", "purpose": " 查問題單 "})
    assert saved.id == "jira", "代號取名稱裡的英數字"
    assert exttools.make_id("問題單查詢", []) == "tool-1" and exttools.make_id("問題單查詢", ["tool-1"]) == "tool-2", "名稱全是中文時代號用 tool-N"
    assert saved.headers == {"Authorization": "Bearer abc123"} and saved.url == "https://jira.example.invalid/mcp" and saved.purpose == "查問題單"
    tools, second = exttools.apply(tools, {"title": "jira", "suggestedId": "Jira AI Hub!", "url": "https://x.invalid/mcp", "token": "Basic dXNlcjpwdw=="})
    assert second.id == "jira-ai-hub" and second.headers["Authorization"] == "Basic dXNlcjpwdw==", "已經寫了類型的金鑰照原樣"
    assert exttools.make_id("jira-ai-hub", ["jira-ai-hub"]) == "jira-ai-hub-2" and exttools.make_id("wiki", []) == "tool-1"

    exttools.save(tools)
    stored = (paths.data_dir() / "external-tools.json").read_text(encoding="utf-8")
    assert "abc123" not in stored and "dXNlcjpwdw" not in stored, "金鑰不能用明文寫進檔案"
    loaded = exttools.load()
    assert [tool.headers for tool in loaded] == [tool.headers for tool in tools]
    public = loaded[0].public()
    assert public["tokenSet"] is True and "abc123" not in json.dumps(public)

    # 修改：金鑰留空沿用原本的；可以清掉；代號不變
    tools, edited = exttools.apply(loaded, {"id": "jira", "title": "Jira", "url": "https://jira.example.invalid/mcp", "token": ""})
    assert edited.id == "jira" and edited.headers == {"Authorization": "Bearer abc123"} and edited.title == "Jira"
    _, cleared = exttools.apply(tools, {"id": "jira", "title": "Jira", "url": "https://jira.example.invalid/mcp", "clearToken": True})
    assert cleared.headers == {}

    for entry, message in (({"title": "", "url": "https://x.invalid"}, "名稱"), ({"title": "a", "url": "x.invalid/mcp"}, "http"),
                           ({"title": "a", "url": "https://x.invalid", "token": "<YOUR_JIRA_PAT>"}, "佔位文字"),
                           ({"id": "gone", "title": "a", "url": "https://x.invalid"}, "找不到")):
        with pytest.raises(exttools.ExternalToolError, match=message):
            exttools.apply(tools, entry)

    # 只有開著的交給問答服務；入庫服務不帶
    tools[1].enabled = False
    exttools.save(tools)
    env = service.build_env(settings_module.Settings(), "t", with_catalog=False)
    assert [item["id"] for item in json.loads(env["DESKA_EXTERNAL_TOOLS"])] == ["jira"]
    assert "DESKA_EXTERNAL_TOOLS" not in service.build_ingest_env(settings_module.Settings(), "t", "w")


def test_scope_marks_round_trip_and_stale_entries_are_dropped():
    entries = ["kb-a", "!tool:jira", "!tool:gone", "old-kb"]
    assert scope.keep_known(entries, {"kb-a"}, {"jira"}) == ["kb-a", "!tool:jira"]
    assert scope.keep_known(["!kb"], {"kb-a"}, set()) == [], "沒有 MCP 時「不查知識庫」沒有意義"
    assert scope.nothing_left(["!kb", "!tool:jira"], {"jira"}) and not scope.nothing_left(["!kb"], {"jira"}) and not scope.nothing_left(["!tool:jira"], {"jira"})
    scope.remember(["!kb", "!tool:jira"])
    assert scope.last() == ["!kb", "!tool:jira"]
    scope.remember(["kb-a", "!tool:jira"])
    assert scope.last() == ["kb-a", "!tool:jira"]


def test_probe_lists_tools_and_explains_failures(mcp_server):
    good = exttools.ExternalTool("jira", "Jira", mcp_server, headers={"Authorization": "Bearer secret"})
    result = exttools.probe(good)
    assert result["ok"] and [tool["name"] for tool in result["tools"]] == ["search", "whoami"] and "2 個工具" in result["message"]

    wrong = exttools.probe(exttools.ExternalTool("jira", "Jira", mcp_server, headers={"Authorization": "Bearer nope"}))
    assert wrong["ok"] is False and "拒絕了這把金鑰" in wrong["message"] and "401" in wrong["message"], "要說人話，也要留原文"
    down = exttools.probe(exttools.ExternalTool("jira", "Jira", "http://127.0.0.1:1/mcp"))
    assert down["ok"] is False and down["message"]


def test_shell_methods_save_test_toggle_and_remove(shell, mcp_server, monkeypatch):
    core, _, api, _ = shell
    restarts = []
    monkeypatch.setattr(core, "_restart_service", lambda: restarts.append(1))

    draft = api.ext_parse(OTHER_STYLE.replace("https://jira.example.invalid/jira-ai-hub-mcp/mcp", mcp_server).replace("abc123", "secret"))["drafts"][0]
    assert api.ext_test(draft) == {"ok": True, "message": "連線成功，提供 2 個工具", "tools": [
        {"name": "search", "description": "搜尋問題單"}, {"name": "whoami", "description": "回報收到的認證"}]}
    assert api.ext_list()["tools"] == [], "測試連線不會儲存"

    saved = api.ext_save(draft)
    assert saved["ok"] and saved["tool"]["id"] == "jira-ai-hub" and saved["tool"]["tokenSet"]
    # 修改時金鑰留空：用已經存的那一把測
    assert api.ext_test({"id": "jira-ai-hub", "title": "Jira", "url": mcp_server, "token": ""})["ok"]
    assert api.scope_choices()["tools"] == [{"id": "jira-ai-hub", "title": "jira-ai-hub", "purpose": ""}]

    blocked = api.submit({"text": "問", "scope": ["!kb", "!tool:jira-ai-hub"]})
    assert blocked["ok"] is False and "至少打開一個" in blocked["error"]

    assert api.ext_toggle("jira-ai-hub", False)["tools"][0]["enabled"] is False
    assert api.scope_choices()["tools"] == [], "設定頁關掉的不出現在提問範圍"
    assert api.ext_remove("jira-ai-hub") == {"ok": True, "tools": []} and api.ext_remove("jira-ai-hub")["ok"] is False
    assert api.ext_parse("亂寫")["ok"] is False and api.ext_save({"title": "", "url": ""})["ok"] is False

    import time
    time.sleep(0.2)
    assert len(restarts) == 3, "儲存、開關、移除都要重啟問答服務才會生效"


def test_model_can_use_the_external_tool_and_the_scope_turns_it_off(rig_factory, mcp_server):  # noqa: F811
    """從設定到模型的整條路：工具交給模型、金鑰帶到伺服器、提問範圍關掉後這場對話就沒有這組工具。"""
    assert kbmanager.add(str(WIKI / "examples" / "sample-kb")).ok
    tools, _ = exttools.apply([], {"title": "Jira", "suggestedId": "jira", "url": mcp_server, "token": "secret", "purpose": "查公司的問題單"})
    exttools.save(tools)

    def responder(body, index):
        names = [tool["function"]["name"] for tool in body["tools"]]
        if index % 2 == 0 and "jira__whoami" in names:
            return {"tool_calls": [{"name": "jira__whoami", "arguments": {}}]}
        return {"text": "好"}

    def names_of(request):
        return [tool["function"]["name"] for tool in request["body"]["tools"]]

    def system_of(request):
        return str(request["body"]["messages"][0]["content"])

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("最近有什麼問題單？")
    rig.wait()
    assert rig.service.warnings == []
    first, second = rig.fake.requests[0], rig.fake.requests[1]
    assert {"jira__search", "jira__whoami", "wiki__SearchWiki"} <= set(names_of(first))
    assert "## MCP" in system_of(first) and "- jira（Jira）：查公司的問題單" in system_of(first)
    assert "換一個說法再搜尋一次" in system_of(first) and "明說「知識庫裡沒有」" in system_of(first), "說沒有之前要再搜尋過"
    assert next(m for m in second["body"]["messages"] if m["role"] == "tool")["content"] == "Bearer secret", "金鑰要帶到伺服器"

    # 這場對話關掉 Jira：整組工具不交給模型，提示裡也不提
    rig.coordinator.submit("只查知識庫", session_id=session_id, scope=["!tool:jira"])
    rig.wait()
    off = rig.fake.requests[2]
    assert not any(name.startswith("jira__") for name in names_of(off)) and "## MCP" not in system_of(off)
    assert scope.of_session(session_id) == ["!tool:jira"]

    # 只用 MCP：wiki 工具整組不提供
    rig.coordinator.submit("只查 Jira", session_id=session_id, scope=["!kb"])
    rig.wait()
    only = rig.fake.requests[3]
    assert "jira__search" in names_of(only) and not any(name.startswith("wiki__") for name in names_of(only))
    assert "## 這場對話不查知識庫" in system_of(only)
    assert scope.of_session(session_id) == ["!kb"]


def test_unreachable_external_tool_does_not_stop_the_service(rig_factory):  # noqa: F811
    """MCP 連不上：問答服務照常啟動，警告說清楚是哪一個。"""
    tools, _ = exttools.apply([], {"title": "公司 Jira", "url": "http://127.0.0.1:1/mcp"})
    exttools.save(tools)
    rig = rig_factory(lambda body, index: {"text": "好"})
    rig.coordinator.submit("哈囉")
    rig.wait()
    assert len(rig.service.warnings) == 1 and "MCP「公司 Jira」連不上" in rig.service.warnings[0]
    assert not any(tool["function"]["name"].startswith("jira__") for tool in rig.fake.requests[0]["body"]["tools"])
