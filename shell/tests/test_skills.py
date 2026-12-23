"""Skill 與成品：清單與開關、成品只能在自己那場對話的資料夾、打開時併成單一檔並禁止連網，以及從殼層一路到模型的整條路。"""
from __future__ import annotations

import json
import time

import pytest

from deska import artifacts, paths, skills
from test_end_to_end import rig_factory  # noqa: F401 - fixture
from test_shellcore import shell  # noqa: F401 - fixture

BUNDLED = ["cheatsheet", "checklist", "diagram", "report", "slides"]
PAGE = """<!doctype html><meta charset="utf-8"><title>開機 &amp; 流程</title><link rel="stylesheet" href="diagram/kit.css">
<h1>開機流程</h1>
<div class="diagram"><div class="row"><div class="node" id="a"><b>上電</b></div></div><div class="row"><div class="node" id="b"><b>載入</b></div></div></div>
<script type="application/json" class="edges">[{"from":"a","to":"b","label":"跳轉"}]</script>
<img src="https://example.invalid/track.png"><script src="https://example.invalid/x.js"></script><link rel="stylesheet" href="../../../settings.json">
<script src="diagram/kit.js"></script>"""


def make_skill(root, name, description="說明", extra=()):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n", encoding="utf-8")
    for relative in extra:
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    return folder


def test_bundled_diagram_skill_is_listed_and_enabled_by_default():
    listed = {skill.name: skill for skill in skills.load()}
    diagram = listed["diagram"]
    assert diagram.source == skills.SOURCE_BUNDLED and diagram.enabled and not diagram.needs_scripts
    assert "架構圖" in diagram.description
    assert (diagram.folder / "assets" / "kit.js").is_file() and (diagram.folder / "assets" / "kit.css").is_file()


def test_user_skills_are_listed_can_be_turned_off_and_scripts_are_flagged():
    make_skill(skills.user_dir(), "weekly", "整理成報告", extra=["assets/page.js"])
    make_skill(skills.user_dir(), "xlsx", "處理試算表", extra=["scripts/recalc.py"])
    make_skill(skills.user_dir(), "diagram", "我自己調過的圖解")
    (skills.user_dir() / "not-a-skill").mkdir()

    listed = {skill.name: skill for skill in skills.load()}
    assert set(listed) == {*BUNDLED, "weekly", "xlsx"}
    assert listed["diagram"].source == skills.SOURCE_USER and listed["diagram"].description == "我自己調過的圖解", "同名時用使用者自己的"
    assert not listed["weekly"].needs_scripts, "assets 裡的程式是給頁面用的，不算要執行的腳本"
    assert listed["xlsx"].needs_scripts

    skills.set_enabled("xlsx", False)
    assert not {skill.name: skill for skill in skills.load()}["xlsx"].enabled
    env = skills.env_values()
    assert json.loads(env["DESKA_SKILLS_OFF"]) == ["xlsx"]
    assert json.loads(env["DESKA_SKILLS_DIRS"]) == [str(skills.user_dir()), str(skills.bundled_dir())]
    skills.set_enabled("xlsx", True)
    assert json.loads(skills.env_values()["DESKA_SKILLS_OFF"]) == []


def _workspace(session_id="s1"):
    folder = paths.sessions_dir() / session_id / "workspace"
    (folder / "diagram").mkdir(parents=True)
    (folder / "diagram" / "kit.css").write_text("body{color:red}", encoding="utf-8")
    (folder / "diagram" / "kit.js").write_text("window.kit = '</script>';", encoding="utf-8")
    (folder / "boot.html").write_text(PAGE, encoding="utf-8")
    return folder


def test_artifact_is_bundled_into_one_file_that_cannot_reach_the_network():
    _workspace()
    (paths.data_dir() / "settings.json").write_text("{\"secret\": 1}", encoding="utf-8")
    content, page = artifacts.bundle("s1", "boot.html")
    assert page.name == "boot.html" and artifacts.title_of(page) == "開機 & 流程"
    # 限制放在最前面（緊接在 doctype 後），頁面自己蓋不過
    assert content.startswith('<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src \'none\'')
    assert '<base target="_blank">' in content
    # 同一個資料夾裡的樣式與程式併進來
    assert "<style>\nbody{color:red}\n</style>" in content and 'href="diagram/kit.css"' not in content
    assert "window.kit = '<\\/script>';" in content and 'src="diagram/kit.js"' not in content
    # 連線的清單是資料，不動它
    assert '<script type="application/json" class="edges">[{"from":"a"' in content
    # 網址、資料夾外面的檔案都不併（留著原樣，會被上面的限制擋下不載入）
    assert 'src="https://example.invalid/x.js"' in content and "secret" not in content


@pytest.mark.parametrize("session_id, name", [
    ("s1", "../../settings.json"), ("s1", "../other/workspace/boot.html"), ("s1", "diagram/kit.css"),
    ("s1", "missing.html"), ("../s1", "boot.html"), ("", "boot.html"), ("nope", "boot.html"),
])
def test_only_html_files_inside_that_session_can_be_opened(session_id, name):
    _workspace()
    other = paths.sessions_dir() / "other" / "workspace"
    other.mkdir(parents=True)
    (other / "boot.html").write_text("別場對話", encoding="utf-8")
    with pytest.raises(artifacts.ArtifactError):
        artifacts.bundle(session_id, name)


def test_shell_opens_and_saves_artifacts_and_toggles_skills(shell, monkeypatch, tmp_path):  # noqa: F811
    core, ui, api, _ = shell
    restarts = []
    monkeypatch.setattr(core, "_restart_service", lambda: restarts.append(1))
    _workspace()

    assert api.save_artifact() == {"ok": False, "message": "目前沒有開著的成品"}
    assert api.open_artifact({"sessionId": "s1", "path": "../../settings.json"})["ok"] is False
    assert api.open_artifact({"sessionId": "s1", "path": "boot.html"}) == {"ok": True, "message": ""}
    view = api.get_view()
    assert view["kind"] == "html" and view["title"] == "開機 & 流程" and view["canSave"] and "body{color:red}" in view["content"]

    # 另存：取消就什麼都不做；選了位置就存成單一檔（沒打副檔名會補上）
    assert api.save_artifact() == {"ok": False, "message": ""} and ui.save_asked == "boot.html"
    ui.save_to = str(tmp_path / "給同事")
    saved = api.save_artifact()
    assert saved["ok"] and (tmp_path / "給同事.html").read_text(encoding="utf-8") == view["content"]
    # 開了別的東西之後，就沒有成品可以另存
    api.open_viewer({"kind": "svg", "title": "圖", "content": "<svg></svg>"})
    assert api.save_artifact()["ok"] is False

    listed = api.skill_list()
    assert listed["folder"] == str(skills.user_dir()) and [s["name"] for s in listed["skills"]] == BUNDLED
    assert {s["name"]: s["enabled"] for s in api.skill_toggle("diagram", False)["skills"]}["diagram"] is False
    assert api.skill_toggle("nope", False)["ok"] is False
    assert api.skill_toggle("diagram", True)["skills"][0]["enabled"] is True
    make_skill(skills.user_dir(), "weekly")
    assert [s["name"] for s in api.skill_refresh()["skills"]] == sorted([*BUNDLED, "weekly"])
    time.sleep(0.2)
    assert len(restarts) == 3, "開關與重新整理都要重啟問答服務才會生效"


def test_model_loads_the_skill_writes_the_page_and_the_shell_can_open_it(rig_factory):  # noqa: F811
    """整條路：模型看得到啟用的 skill、讀它、把頁面寫進這場對話的資料夾，殼層打開時版型已經併好。"""
    make_skill(skills.user_dir(), "memo", "寫備忘")
    skills.set_enabled("memo", False)

    def responder(body, index):
        if index == 0:
            return {"tool_calls": [{"name": "load_skill", "arguments": {"name": "diagram"}}]}
        if index == 1:
            return {"tool_calls": [{"name": "write_file", "arguments": {"path": "boot.html", "content": PAGE}}]}
        if index == 2:
            return {"tool_calls": [{"name": "write_file", "arguments": {"path": "../../escape.html", "content": "x"}}]}
        return {"text": "畫好了：boot.html"}

    rig = rig_factory(responder)
    session_id = rig.coordinator.submit("畫出開機流程")
    rig.wait()
    assert rig.service.warnings == []
    system = str(rig.fake.requests[0]["body"]["messages"][0]["content"])
    assert "## 可用的 Skill" in system and "- diagram：" in system and "memo" not in system, "停用的 skill 完全不給模型"

    def tool_outputs(request):
        return [m["content"] for m in request["body"]["messages"] if m["role"] == "tool"]

    loaded = tool_outputs(rig.fake.requests[1])[0]
    assert "## 流程圖的排法" in loaded and "已經放在 workspace 的 diagram/ 資料夾" in loaded
    assert tool_outputs(rig.fake.requests[2])[1].startswith("已寫入 boot.html")
    assert "不在允許的範圍內" in tool_outputs(rig.fake.requests[3])[2], "寫不到這場對話的資料夾外面"
    assert not (paths.sessions_dir() / "escape.html").exists() and not (paths.data_dir() / "escape.html").exists()

    content, _ = artifacts.bundle(session_id, "boot.html")
    assert "function draw(diagram)" in content and ".diagram{" in content, "隨附的畫線程式與樣式併進了成品"

    # 訊息以 /diagram 開頭：說明直接帶上，不用等模型自己去讀
    rig.coordinator.submit("/diagram 再畫一張", session_id=session_id)
    rig.wait()
    last = rig.fake.requests[-1]["body"]["messages"]
    forced = next(m for m in reversed(last) if m["role"] == "user")["content"]
    assert forced.startswith("再畫一張\n\n<skill name=\"diagram\">") and "## 流程圖的排法" in forced
