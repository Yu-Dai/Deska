"""團隊知識庫目錄與查重：用真的 git 儲存庫（沒有工作目錄的 .git，和共享資料夾上的一樣）。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from deska import teamdir
from deska.settings import Settings, apply_update, load, save

SPEC = "\n\n".join(f"第 {n} 節：UART 的鮑率設定要先寫入除頻暫存器 DLL{n} 與 DLM{n}，再把 LCR 的 DLAB 位元清掉。" for n in range(1, 21))


def make_kb(root: Path, name: str, title: str, description: str, sources: dict[str, str], category: str = "driver", pages: list[dict] | None = None) -> Path:
    work = root / f"_work_{name}"
    (work / "raw").mkdir(parents=True)
    (work / ".kb").mkdir()
    (work / "kb.json").write_text(json.dumps({"name": name, "title": title, "description": description, "owner": "amy",
                                              "category": category, "schema_version": 1, "confidentiality": "internal"}, ensure_ascii=False), encoding="utf-8")
    provenance = {}
    for path, text in sources.items():
        (work / "raw" / path).write_text(text, encoding="utf-8")
        provenance[f"raw/{path}"] = {"hash": "x", "pages": [f"{name}/{Path(path).stem}"], "ingests": [{"id": "1", "date": "2026-12-01"}]}
    (work / ".kb" / "provenance.json").write_text(json.dumps({"sources": provenance}), encoding="utf-8")
    if pages is not None:
        (work / ".kb" / "search-index.json").write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")
    run = lambda *args, cwd=work: subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    run("init", "-q")
    run("add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init")
    target = root / f"{name}.git"
    run("clone", "-q", "--bare", str(work), str(target), cwd=root)
    return target


@pytest.fixture()
def shared(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKA_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "share"
    root.mkdir()
    origin = "sha256:" + "a" * 64
    make_kb(root, "uart-driver", "UART 驅動程式", "UART 的暫存器與鮑率設定",
            {"uart_spec_V2_20261006.md": teamdir.mark_origin(SPEC, origin), "notes.md": "只有一小段，內容和別的文件都不一樣喔喔喔。"})
    (root / "team-b").mkdir()
    make_kb(root / "team-b", "touch-fw", "Touch 韌體", "觸控韌體的更新流程", {"flash.md": "燒錄前要先解除寫入保護，再下特定的指令才會生效。"}, category="firmware")
    return root, origin


def test_directory_lists_knowledge_bases_without_mounting(shared):
    root, _ = shared
    directory = teamdir.Directory()
    directory.refresh([str(root), str(root / "沒有這個資料夾")], wait=True)
    state = directory.state()
    assert [(entry["name"], entry["title"], entry["owner"], len(entry["sources"])) for entry in state["entries"]] == [
        ("touch-fw", "Touch 韌體", "amy", 1), ("uart-driver", "UART 驅動程式", "amy", 2)]
    assert state["entries"][1]["description"] == "UART 的暫存器與鮑率設定" and state["entries"][1]["last"] == "2026-12-01"
    assert any("連不到" in problem for problem in state["problems"]) and state["scanning"] is False

    # 沒變的儲存庫用存下來的結果：把 git 弄壞也還讀得到（只問了最新的 commit）
    again = teamdir.Directory()
    calls = []
    real = teamdir._git
    teamdir._git = lambda git_dir, *args, **kw: (calls.append(args[0]), real(git_dir, *args, **kw))[1]
    try:
        again.refresh([str(root)], wait=True)
    finally:
        teamdir._git = real
    assert set(calls) == {"rev-parse"} and len(again.entries()) == 2


def test_duplicates_are_found_by_fingerprint_content_and_name(shared):
    root, origin = shared
    directory = teamdir.Directory()
    directory.refresh([str(root)], wait=True)
    paragraphs = SPEC.split("\n\n")
    revised = "\n\n".join(paragraphs[:14] + [f"新增的第 {n} 節：這一版多了流量控制 RTS 與 CTS 的接法說明。" for n in range(6)])
    candidates = [
        {"path": "C:/a/同一個檔.pdf", "name": "同一個檔.md", "origin": origin, "units": []},                     # 抽不出文字，但指紋一樣
        {"path": "C:/a/改了檔名.docx", "name": "改了檔名.md", "origin": "sha256:" + "b" * 64, "units": teamdir.units(SPEC.replace("\n\n", "\n\n\n"))},
        {"path": "C:/a/uart_spec_V3.md", "name": "uart_spec_V3.md", "origin": "", "units": teamdir.units(revised)},
        {"path": "C:/a/uart_spec_V9_20270101.pdf", "name": "uart_spec_V9_20270101.md", "origin": "", "units": []},  # 抽不出文字，只有檔名像
        {"path": "C:/a/無關.md", "name": "無關.md", "origin": "", "units": teamdir.units("這份文件講的是完全不同的事情，和知識庫裡的任何來源都沒有關係。")},
    ]
    found = {item["name"]: item["matches"][0] for item in teamdir.compare(candidates, directory.entries(), directory.sketch)}
    assert set(found) == {"同一個檔.md", "改了檔名.md", "uart_spec_V3.md", "uart_spec_V9_20270101.md"}
    assert (found["同一個檔.md"]["level"], found["同一個檔.md"]["exact"], found["同一個檔.md"]["kb"]) == ("same", True, "uart-driver")
    assert (found["改了檔名.md"]["level"], found["改了檔名.md"]["ratio"], found["改了檔名.md"]["source"]) == ("same", 1.0, "uart_spec_V2_20261006.md")
    assert found["uart_spec_V3.md"]["level"] == "partial" and found["uart_spec_V3.md"]["ratio"] == 0.7
    assert found["uart_spec_V9_20270101.md"]["level"] == "name"


def test_same_paragraph_gives_same_code_however_it_is_wrapped():
    one = "連線前要先開 VPN，再用公司帳號登入閘道。\n\n| 欄位 | 說明 |"
    two = "**連線前要先開 VPN，\n再用公司帳號登入閘道**。"
    assert teamdir.units(one)[0] == teamdir.units(two)[0]
    assert teamdir.units("# 標題\n\n短") == []
    assert teamdir.origin_of(teamdir.mark_origin("內容", "sha256:" + "c" * 64)) == "sha256:" + "c" * 64


def test_similar_knowledge_bases_are_suggested_before_creating(shared):
    root, _ = shared
    directory = teamdir.Directory()
    directory.refresh([str(root)], wait=True)
    names = lambda **form: [item["entry"]["name"] for item in teamdir.similar(directory.entries(), **form)]  # noqa: E731
    assert names(name="uart-notes", title="UART 筆記", description="") == ["uart-driver"]
    assert names(name="fw-update", title="韌體更新", description="觸控 IC 的韌體怎麼更新") == ["touch-fw"]
    assert names(name="hr-rules", title="請假規定", description="人事相關的規定") == []
    assert names(name="touch-fw", title="", description="") == ["touch-fw"]   # 代號相同一定列出來


def test_team_roots_are_saved_and_tidied(tmp_path):
    settings = apply_update(Settings(), {"team_roots": [" \\\\fs\\kb ", "", "//FS/kb/", "D:\\team", 3]})
    assert settings.team_roots == ["\\\\fs\\kb", "D:\\team"]
    path = tmp_path / "settings.json"
    save(path, settings)
    assert load(path).team_roots == ["\\\\fs\\kb", "D:\\team"]
    assert apply_update(settings, {"model": {"model": "m"}}).team_roots == ["\\\\fs\\kb", "D:\\team"]


def test_add_window_warns_when_a_file_is_already_in_a_team_knowledge_base(shared, tmp_path):
    """整條路走一次：設定共享位置 → 加入視窗的檔案在背景比對 → 找到團隊知識庫裡內容相同、檔名不同的來源。"""
    import time

    from test_shellcore import FakeUi

    from deska.bridge import Api
    from deska.shellcore import ShellCore

    root, _ = shared
    core = ShellCore(FakeUi())
    api = Api(core)
    state = api.team_set_roots([str(root), str(root)])
    assert state["roots"] == [str(root)]
    deadline = time.time() + 30
    while api.team_state()["scanning"] and time.time() < deadline:
        time.sleep(0.05)
    listed = {entry["name"]: entry for entry in api.team_state()["entries"]}
    assert set(listed) == {"uart-driver", "touch-fw"} and not listed["uart-driver"]["mounted"] and listed["uart-driver"]["count"] == 2
    assert listed["uart-driver"]["files"] == ["notes.md", "uart_spec_V2_20261006.md"]
    assert [item["path"] for item in api.team_sources(listed["uart-driver"]["path"])["sources"]] == ["notes.md", "uart_spec_V2_20261006.md"]
    assert [item["name"] for item in api.kb_similar({"name": "uart-notes", "title": "", "description": "", "category": ""})["similar"]] == ["uart-driver"]

    mine = tmp_path / "手上的檔案"
    mine.mkdir()
    (mine / "從信件存下來的規格.md").write_text(SPEC, encoding="utf-8")
    (mine / "無關.md").write_text("這份文件講的是完全不同的事情，和知識庫裡的任何來源都沒有關係。", encoding="utf-8")
    core._add_paths = [str(mine)]
    result = api.add_duplicates()
    while result["checking"] and time.time() < deadline:
        time.sleep(0.05)
        result = api.add_duplicates()
    assert [item["name"] for item in result["items"]] == ["手上的檔案/從信件存下來的規格.md"]
    match = result["items"][0]["matches"][0]
    assert (match["kb"], match["source"], match["level"], match["target"], match["sameName"]) == ("uart-driver", "uart_spec_V2_20261006.md", "same", "", False)


def test_question_points_to_a_knowledge_base_that_is_not_added_yet(tmp_path, monkeypatch):
    """人寫的說明只有一句、檔名也看不出內容時，靠頁面索引（標題、關鍵字、別名）找到可能有答案的知識庫。"""
    from test_shellcore import FakeUi

    from deska import kbmanager
    from deska.bridge import Api
    from deska.shellcore import ShellCore

    root = tmp_path / "share"
    root.mkdir()
    make_kb(root, "fw-notes", "韌體筆記", "雜項", {"spec_v2.md": "內容一"}, pages=[
        {"id": "serial/baud", "title": "鮑率計算", "summary": "除數與誤差", "keywords": ["鮑率", "baud rate", "BRR"], "aliases": ["波特率"]},
        {"id": "serial/fifo", "title": "FIFO 與中斷", "summary": "", "keywords": ["FIFO", "overrun"], "aliases": []},
        {"id": "power/pmic", "title": "PMIC 上電順序", "summary": "", "keywords": ["PMIC", "power sequence"], "aliases": []}])
    make_kb(root, "touch-fw", "Touch 韌體", "觸控韌體的更新流程", {"touch_flash_guide.md": "內容二"}, category="firmware", pages=[])
    directory = teamdir.Directory()
    directory.refresh([str(root)], wait=True)
    entries = directory.entries()

    hit = teamdir.suggest(entries, "鮑率誤差最多可以容許多少？")
    assert [(item["entry"]["name"], item["pages"]) for item in hit] == [("fw-notes", ["鮑率計算"])]
    assert teamdir.suggest(entries, "PMIC 的上電順序是什麼")[0]["pages"] == ["PMIC 上電順序"]
    assert teamdir.suggest(entries, "touch 要怎麼 flash？")[0]["files"] == ["touch_flash_guide.md"]   # 沒有頁面索引時靠檔名
    # 建立知識庫前的提醒用同一套比對：名稱和說明看不出關係，但那個知識庫有一頁在講這件事
    alike = teamdir.similar(entries, "baud-notes", "鮑率筆記", "")
    assert [(item["entry"]["name"], item["pages"]) for item in alike] == [("fw-notes", ["鮑率計算"])]
    assert teamdir.suggest(entries, "今天午餐吃什麼") == [] and teamdir.suggest(entries, "這份 pdf 的 spec 是 v2 嗎") == []

    core = ShellCore(FakeUi())
    api = Api(core)
    api.team_set_roots([str(root)])
    core.team.refresh([str(root)], wait=True)
    listed = {entry["name"]: entry for entry in api.team_state()["entries"]}
    assert listed["fw-notes"]["covers"] == [("serial", 2), ("power", 1)] and listed["fw-notes"]["pages"] == 3
    assert [hint["name"] for hint in api.team_hints("baud rate 怎麼算")["hints"]] == ["fw-notes"]
    assert kbmanager.add(listed["fw-notes"]["path"]).ok
    assert api.team_hints("baud rate 怎麼算")["hints"] == []   # 已經加入的不用再提醒


def test_wrong_content_is_sent_for_correction_or_points_to_the_owner(shared, tmp_path):
    """可以寫的知識庫：更正存成一份小來源送去入庫。唯讀的：告訴使用者擁有者是誰。"""
    import shutil

    from conftest import llm_wiki_dir
    from test_shellcore import FakeUi

    from deska import converter, kbmanager
    from deska.bridge import Api
    from deska.shellcore import ShellCore

    wiki = llm_wiki_dir()
    if wiki is None:
        pytest.skip("需要 DESKA_LLM_WIKI")
    root, _ = shared
    local = tmp_path / "sample-kb"
    shutil.copytree(wiki / "examples" / "sample-kb", local)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "init"]):
        subprocess.run(["git", *args], cwd=local, check=True, capture_output=True)
    assert kbmanager.add(str(local)).ok and kbmanager.add(str(root / "uart-driver.git")).ok
    core = ShellCore(FakeUi())
    api = Api(core)
    sent = []
    core.ingest.submit = lambda inputs, target, mode, **more: sent.append((inputs, target, mode))

    assert "請寫下" in api.report_error({"kb": "sample-uart", "pages": ["uart/baud-rate"], "note": "  "})["message"]
    assert not api.report_error({"kb": "no-such-kb", "note": "錯了"})["ok"]
    readonly = api.report_error({"kb": "uart-driver", "pages": ["uart-driver/notes"], "note": "錯了"})
    assert not readonly["ok"] and readonly["readonly"] and "擁有者是 amy，請直接找他更正" in readonly["message"] and sent == []

    done = api.report_error({"kb": "sample-uart", "pages": ["uart/baud-rate"], "question": "誤差容許多少？", "note": "不是 2%，新版規格改成 3%。"})
    assert done["ok"] and "已送去更正「DB1 UART 範例知識庫」" in done["message"], done
    (inputs, target, mode), = sent
    assert target == str(local) and mode == converter.MODE_FAST
    text = Path(inputs[0]).read_text(encoding="utf-8")
    assert Path(inputs[0]).name.startswith("內容更正-") and "- uart/baud-rate" in text and "不是 2%，新版規格改成 3%。" in text and "誤差容許多少？" in text
    assert "不要為這份更正另外開新頁面" in text
