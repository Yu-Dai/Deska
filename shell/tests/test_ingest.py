"""入庫流程的端到端測試：真的 kb 指令、真的 git worktree、真的入庫服務，模型用假端點照劇本呼叫工具。"""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from conftest import llm_wiki_dir
from fake_openai import FakeOpenAI

from deska import ingest, kbmanager, nothink, paths
from deska.ingest import STATE_DISCARDED, STATE_FAILED, STATE_MERGED, STATE_QUEUED, STATE_READY, STATE_STOPPED, STATE_WORKING, IngestError, IngestManager
from deska.settings import Settings, apply_update

WIKI = llm_wiki_dir()
pytestmark = pytest.mark.skipif(not shutil.which("node") or not shutil.which("git") or WIKI is None, reason="需要 node、git 與 DESKA_LLM_WIKI")
WAIT_SECONDS = 60
PAGE = """---
title: 鮑率設定
type: concept
summary: 鮑率由 BAUD 暫存器設定
keywords: [鮑率, baud, BAUD]
aliases: [baud rate]
sources:
  - raw/{stem}.md#1. 鮑率
---

## 內容

鮑率由 BAUD 暫存器設定，位址 0x0C。

## 相關頁面

## 來源

- raw/{stem}.md#1. 鮑率
"""


def tool_results(body) -> int:
    return sum(1 for message in body["messages"] if message["role"] == "tool")


def first_user_text(body) -> str:
    message = next(m for m in body["messages"] if m["role"] == "user")
    return message["content"] if isinstance(message["content"], str) else message["content"][0]["text"]


def is_author(task: str) -> bool:
    return task.startswith("請把來源 `raw/")


def is_checker(task: str) -> bool:
    return task.startswith("請對照原文檢查頁面 `wiki/")


def checked_page(task: str) -> str:
    """檢查任務要檢查的頁面代號。"""
    return task.split("`wiki/")[1].split(".md`")[0]


def good_model(body, index):
    """寫入：來源已經由程式開始處理並附在任務裡，直接寫頁面 → commit → 回報。檢查：頁面與原文都附上了，直接回報。"""
    task, done = first_user_text(body), tool_results(body)
    if task.startswith("這一批來源已經整理完"):
        return {"text": "總檢查：沒有重複的頁面，也沒有需要補的連結。"}
    if is_checker(task):
        return {"text": f"檢查了 {checked_page(task)}，沒有需要修正的地方。"}
    stem = task.split("`raw/")[1].split(".md`")[0]
    script = [
        {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem}.md", "content": PAGE.format(stem=stem)}}]},
        {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]},
        {"text": f"新增 uart/{stem}，成功。"},
    ]
    return script[min(done, len(script) - 1)]


def lazy_model(body, index):
    return {"text": "我做完了。"}


@pytest.fixture
def lab(tmp_path):
    kb_root = tmp_path / "kb"
    node = shutil.which("node")
    subprocess.run([node, str(WIKI / "src" / "cli" / "kb.js"), "init", str(kb_root), "--name", "lab", "--title", "實驗知識庫", "--description", "測試用",
                    "--owner", "me", "--category", "test", "--confidentiality", "internal"], check=True, capture_output=True)
    for key, value in (("user.name", "Tester"), ("user.email", "tester@example.invalid")):
        subprocess.run(["git", "-C", str(kb_root), "config", key, value], check=True)
    assert kbmanager.add(str(kb_root)).ok
    source = tmp_path / "in" / "baud.md"
    source.parent.mkdir()
    source.write_text("# UART 規格\n\n## 1. 鮑率\n\n鮑率由 BAUD 暫存器設定，位址 0x0C。\n", encoding="utf-8")

    fakes, managers = [], []

    def make(responder, **model):
        fake = FakeOpenAI(responder)
        settings = apply_update(Settings(), {"model": {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key", **model}})
        changed = threading.Event()
        states: list[str] = []
        manager = IngestManager(lambda: settings, lambda job: (states.append(f"{job.state}:{job.step}:{'/'.join(w['phase'] for w in job.workers)}"), changed.set()))
        fakes.append(fake); managers.append(manager)
        return manager, fake, states

    yield kb_root, source, make
    for manager in managers:
        manager.stop_all()
    for fake in fakes:
        fake.close()


def sources_of(job):
    """這筆工作裡真正的來源（不含總檢查、整包規劃這些額外的項目）。"""
    return [item for item in job["sources"] if item["kind"] == "source"]


def wait_for(manager, job_id, states=(STATE_READY, STATE_FAILED, STATE_STOPPED)):
    pause = threading.Event()
    for _ in range(WAIT_SECONDS * 10):
        job = next(item for item in manager.jobs() if item["id"] == job_id)
        if job["state"] in states:
            return job
        pause.wait(0.1)
    raise AssertionError(f"等待入庫逾時，目前狀態：{job}")


def head(root) -> str:
    return subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def test_targets_mark_shared_and_broken_knowledge_bases(lab, tmp_path):
    kb_root, _, _ = lab
    listed = ingest.targets()
    assert [(item["name"], item["writable"]) for item in listed] == [("lab", True)]
    subprocess.run(["git", "-C", str(kb_root), "config", "user.email", ""], check=True)
    env_backup = {key: os.environ.pop(key) for key in list(os.environ) if key.startswith("GIT_AUTHOR") or key.startswith("GIT_COMMITTER")}
    try:
        global_email = subprocess.run(["git", "config", "--global", "user.email"], capture_output=True, text=True).stdout.strip()
        if not global_email:
            assert "user.name" in ingest.targets()[0]["reason"]
    finally:
        os.environ.update(env_backup)


def test_ingest_in_worktree_then_merge(lab):
    kb_root, source, make = lab
    manager, fake, states = make(good_model)
    start = head(kb_root)

    job_id = manager.submit([str(source)], str(kb_root), "fast").id
    job = wait_for(manager, job_id)
    assert job["state"] == STATE_READY, job
    assert [(item["name"], item["ok"], item["pages_added"]) for item in job["sources"]] == [("baud.md", True, ["uart/baud"])]
    assert "沒有需要修正" in job["sources"][0]["checker_report"]
    assert any(state.startswith("converting") for state in states) and any("檢查中" in state for state in states) and any("併入中" in state for state in states)

    # 入庫完成、還沒合併：主工作區完全沒變
    assert head(kb_root) == start
    assert not (kb_root / "wiki" / "uart").exists() and not (kb_root / "raw" / "baud.md").exists()
    assert Path(job["worktree"]).exists()
    assert manager.ready_count() == 1

    # 工具只會被問答以外的入庫服務使用：確認模型拿到的是受限的工具
    names = [tool["function"]["name"] for tool in fake.requests[0]["body"]["tools"]]
    assert set(names) == {"kb", "write_page", "read_page", "list_pages"}, "不提供 load_skill：需要的章節已經在任務裡"
    author_task = first_user_text(fake.requests[0]["body"])
    # 寫入：來源內容、頁面範本、SCHEMA.md 都已經附在任務裡，模型第一步就能寫頁面，不用自己去讀
    assert is_author(author_task) and "kb ingest start 已經執行過" in author_task
    assert "鮑率由 BAUD 暫存器設定，位址 0x0C。" in author_task and "== 頁面範本 ==" in author_task and "## 分類方式" in author_task
    assert "先讀 SCHEMA.md" not in author_task and "來源有新版時" not in author_task and "kb --help" not in author_task
    first_calls = fake.requests[0]["body"]["messages"]
    assert not any(m["role"] == "tool" for m in first_calls)
    # 檢查：一頁一段對話，頁面內容與它引用的原文都附上
    checker_task = next(first_user_text(r["body"]) for r in fake.requests if is_checker(first_user_text(r["body"])))
    assert "== 頁面 wiki/uart/baud.md ==" in checker_task and "== 引用 raw/baud.md#1. 鮑率 指到的原文 ==" in checker_task
    assert "鮑率由 BAUD 暫存器設定，位址 0x0C。" in checker_task.split("指到的原文 ==")[1] and "kb test add" in checker_task
    assert "SCHEMA" not in checker_task
    system = fake.requests[0]["body"]["messages"][0]["content"]
    assert "workspace" not in system, "系統提示不能提到對話的暫存資料夾，模型會誤以為知識庫在那裡"

    ok, message = manager.merge(job_id)
    assert ok, message
    assert (kb_root / "wiki" / "uart" / "baud.md").exists() and (kb_root / "raw" / "baud.md").exists()
    assert head(kb_root) != start
    assert not Path(job["worktree"]).exists()
    branches = subprocess.run(["git", "-C", str(kb_root), "branch", "--list", "deska/*"], capture_output=True, text=True).stdout
    assert branches.strip() == ""
    assert next(item for item in manager.jobs() if item["id"] == job_id)["state"] == STATE_MERGED
    assert kbmanager.list_knowledge_bases()[0][0].name == "lab"


def test_ready_job_survives_restart_and_can_be_discarded(lab):
    kb_root, source, make = lab
    manager, _, _ = make(good_model)
    start = head(kb_root)
    job_id = manager.submit([str(source)], str(kb_root), "fast").id
    assert wait_for(manager, job_id)["state"] == STATE_READY
    manager.stop_all()

    reopened, _, _ = make(good_model)
    restored = reopened.jobs()
    assert [item["id"] for item in restored] == [job_id] and restored[0]["sources"][0]["ok"]
    ok, _ = reopened.discard(job_id)
    assert ok and head(kb_root) == start
    assert not Path(restored[0]["worktree"]).exists()
    assert reopened.jobs()[0]["state"] == STATE_DISCARDED


def test_second_ingest_stacks_on_the_pending_one(lab, tmp_path):
    kb_root, source, make = lab
    second = tmp_path / "in" / "parity.md"
    second.write_text("# 規格二\n\n## 1. 鮑率\n\n同位元檢查的鮑率沿用 BAUD。\n", encoding="utf-8")
    manager, _, _ = make(good_model)
    first_id = manager.submit([str(source)], str(kb_root), "fast").id
    assert wait_for(manager, first_id)["state"] == STATE_READY
    second_id = manager.submit([str(second)], str(kb_root), "fast").id
    job = wait_for(manager, second_id)
    assert job["state"] == STATE_READY, job
    assert [item["name"] for item in sources_of(job)] == ["baud.md", "parity.md"], "兩次入庫合成一個，一次合併"
    assert job["sources"][-1]["kind"] == "review" and job["sources"][-1]["ok"], "有兩份來源之後要做總檢查"
    assert [item["id"] for item in manager.jobs()] == [second_id]
    assert manager.merge(second_id)[0]
    assert (kb_root / "wiki" / "uart" / "baud.md").exists() and (kb_root / "wiki" / "uart" / "parity.md").exists()


def test_model_that_does_not_finish_leaves_knowledge_base_untouched(lab):
    kb_root, source, make = lab
    manager, _, _ = make(lazy_model)
    start = head(kb_root)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_FAILED
    assert "沒有任何一份來源整理成功" in job["error"]
    assert "沒有完成 commit" in job["sources"][0]["error"], "原因列在那一份來源底下"
    assert head(kb_root) == start and job["worktree"] == ""
    assert not list((paths.ingest_dir() / "wt").glob("*")), "失敗時暫存的工作區要清掉"
    worktrees = subprocess.run(["git", "-C", str(kb_root), "worktree", "list"], capture_output=True, text=True).stdout
    assert len(worktrees.strip().splitlines()) == 1


def test_merge_refuses_when_main_moved(lab):
    kb_root, source, make = lab
    manager, _, _ = make(good_model)
    job_id = manager.submit([str(source)], str(kb_root), "fast").id
    assert wait_for(manager, job_id)["state"] == STATE_READY
    (kb_root / "SCHEMA.md").write_text("改過了\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(kb_root), "commit", "-qam", "其他變更"], check=True)
    ok, message = manager.merge(job_id)
    assert ok is False and "無法自動合併" in message
    assert manager.jobs()[0]["state"] == STATE_READY, "合併不了時保留工作，讓使用者決定"


def test_submit_rejects_bad_requests(lab, tmp_path):
    kb_root, source, make = lab
    manager, _, _ = make(good_model)
    with pytest.raises(IngestError, match="找不到這個知識庫"):
        manager.submit([str(source)], str(tmp_path / "nope"), "fast")
    job = wait_for(manager, manager.submit([str(tmp_path / "missing.bin")], str(kb_root), "fast").id)
    assert job["state"] == STATE_FAILED and "沒有可以加入的檔案" in job["error"]
    assert any("找不到這個檔案" in line for line in job["messages"])


def test_whole_flow_through_the_shell(lab):
    """從殼層走一遍：右鍵送進路徑 → 選知識庫送出 → 完成時視窗跳出 → 合併。"""
    from test_shellcore import FakeUi, wait_until
    from deska.bridge import Api
    from deska.shellcore import WINDOW_ADD, WINDOW_ORB, ShellCore

    kb_root, source, _ = lab
    fake = FakeOpenAI(good_model)
    ui = FakeUi()
    core = ShellCore(ui)
    api = Api(core)
    try:
        assert api.save_settings({"model": {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key"}})["ok"]
        core.open_add([str(source)])
        state = api.add_state()
        assert [target["writable"] for target in state["targets"]] == [True] and state["needsConversion"] is False

        # 右鍵帶進來的檔案可能還在陸續到：剛到的那 5 秒不能送出，清單不再增加後才可以
        assert state["receiving"]["waitMs"] > 0 and state["receiving"]["count"] == 1
        assert api.add_submit(str(kb_root), "fast") == {"ok": False, "error": "檔案還在陸續進來，請等清單不再增加後再按一次。"}
        core._add_arrived_at = 0.0
        assert api.add_state()["receiving"] == {"waitMs": 0, "count": 0}
        result = api.add_submit(str(kb_root), "fast")
        assert result["ok"] and result["state"]["paths"] == []
        # 這個檔案已經在處理中：晚到的同一個檔案（多選時晚啟動的那一次，或又按了一次右鍵）不再加進清單
        core.open_add([str(source)])
        late = ui.events(WINDOW_ADD, "add-state")[-1]
        assert late["paths"] == [] and "baud.md 已經在處理中" in late["notice"]
        core._add_arrived_at = 0.0
        api.hide_window(WINDOW_ADD)  # 使用者關掉視窗去做別的事
        assert api.get_activity()["running"] == 1 and WINDOW_ORB in ui.visible, "入庫中，呼吸圖示要出現"

        # 完成時要把視窗叫出來問要不要合併
        wait_until(lambda: core.ingest.ready_count() == 1 and WINDOW_ADD in ui.visible, seconds=60)
        assert ui.focus_requests[-1] == (WINDOW_ADD, False), "自動跳出的視窗不能搶走鍵盤焦點"
        assert api.get_activity() == {"running": 0, "unread": 1, "failed": False}
        job = api.add_state()["jobs"][0]
        assert api.add_jobs() == api.add_state()["jobs"]  # 視窗剛開時先用這個畫進度，內容要和完整狀態一樣
        assert job["state"] == "ready" and not (kb_root / "wiki" / "uart").exists()

        merged = api.ingest_action("merge", job["id"])
        assert merged["ok"] and "已合併" in merged["message"]
        assert (kb_root / "wiki" / "uart" / "baud.md").exists()
        assert api.get_activity()["unread"] == 0 and WINDOW_ORB not in ui.visible
        assert api.ingest_action("dismiss", job["id"])["state"]["jobs"] == []
    finally:
        core.shutdown()
        fake.close()


def test_folder_keeps_structure_and_images_are_filed_with_the_document(lab, tmp_path):
    """選資料夾時保留原本的結構，文件用相對路徑引用的圖片才找得到；kb ingest start 會把它歸檔到 assets。"""
    from deska import converter
    from deska.settings import ModelSettings

    kb_root, _, _ = lab
    folder = tmp_path / "notes"
    (folder / "img").mkdir(parents=True)
    (folder / "guide.md").write_text("# 接線\n\n## 1. 圖\n\n![接線圖](img/wiring.png)\n", encoding="utf-8")
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
    (folder / "img" / "wiring.png").write_bytes(png)
    (folder / "img" / "unused.png").write_bytes(png)
    lonely = tmp_path / "alone.png"
    lonely.write_bytes(png)

    items = converter.scan([str(folder), str(lonely)])
    assert {(item.rel, item.kind) for item in items} == {
        ("notes/guide.md", "text"), ("notes/img/wiring.png", "asset"), ("notes/img/unused.png", "asset"), ("alone.png", "skip")}
    assert "引用它的文件所在的資料夾" in next(item.reason for item in items if item.kind == "skip")

    prepared = converter.prepare(items, tmp_path / "work", "fast", ModelSettings())
    assert prepared.sources == ["notes/guide.md"], "圖片不是來源，只是跟著文件"
    assert (prepared.folder / "notes" / "img" / "wiring.png").exists()

    import shutil as files
    files.copytree(prepared.folder, kb_root / "raw", dirs_exist_ok=True)
    code, output = ingest.kb(str(kb_root), "ingest", "start", "raw/notes/guide.md")
    assert code == 0, output
    filed = [path.relative_to(kb_root).as_posix() for path in (kb_root / "assets").rglob("*.png")]
    assert len(filed) == 1 and filed[0].startswith("assets/"), f"被引用的圖片要搬到 assets：{filed}"
    assert "assets/" in (kb_root / "raw" / "notes" / "guide.md").read_text(encoding="utf-8")
    assert (kb_root / "raw" / "notes" / "img" / "unused.png").exists(), "沒被引用的圖片留在原地，入庫結束時由 Deska 清掉"


def test_file_names_with_spaces_keep_their_pictures(lab, tmp_path):
    """檔名有空白或括號時，圖片路徑不能帶著這些字元：帶著的話看圖與歸檔都認不出這是一張圖。"""
    from deska import converter, paths
    from deska.settings import ModelSettings

    kb_root, _, _ = lab
    sys_path_entry = str(paths.tomd_dir() / "scripts")
    import sys
    sys.path.insert(0, sys_path_entry)
    try:
        from tomd import mdutil
    finally:
        sys.path.remove(sys_path_entry)
    for stem in ("driver guide (v2)", "a#b%c", "純中文", "x  y"):
        assert converter.asset_folder_name(stem) == mdutil.assets_dir_name(stem), "要和轉檔工具的規則一樣"

    folder = tmp_path / "docs"
    folder.mkdir()
    import shutil as files
    sample = paths.tomd_dir() / "tests" / "samples" / "driver_guide_demo.docx"
    files.copy(sample, folder / "driver guide (v2).docx")
    files.copy(sample, folder / "driver_guide_v2_.docx")
    prepared = converter.prepare(converter.scan([str(folder)]), tmp_path / "work", "fast", ModelSettings())
    assert sorted(prepared.sources) == ["docs/driver guide (v2).md", "docs/driver_guide_v2_-2.md"], "圖片資料夾會同名的兩份文件要錯開"
    first = (prepared.folder / "docs" / "driver guide (v2).md").read_text(encoding="utf-8")
    second = (prepared.folder / "docs" / "driver_guide_v2_-2.md").read_text(encoding="utf-8")
    assert "](driver_guide_v2__assets/img-001.png)" in first
    assert "](driver_guide_v2_-2_assets/img-001.png)" in second
    files.copytree(prepared.folder, kb_root / "raw", dirs_exist_ok=True)
    code, output = ingest.kb(str(kb_root), "ingest", "start", "raw/docs/driver guide (v2).md")
    assert code == 0, output
    assert len(list((kb_root / "assets").rglob("*.png"))) == 1, f"圖片要搬到 assets：{output[-300:]}"


def test_mail_files_are_converted_with_their_pictures_and_attachments(lab, tmp_path):
    """信件（Outlook 的 .msg 與 .eml）先轉成 Markdown：內文的圖跟著歸檔，附件接在信後面，不寫信箱地址。"""
    from deska import converter, paths
    from deska.settings import ModelSettings

    kb_root, _, _ = lab
    samples = paths.tomd_dir() / "tests" / "samples"
    folder = tmp_path / "mails"
    folder.mkdir()
    import shutil as files
    files.copy(samples / "mail_reply_demo.msg", folder / "RE 風扇轉速.msg")
    files.copy(samples / "mail_report_demo.eml", folder / "週報.eml")

    items = converter.scan([str(folder)])
    assert {(item.rel, item.kind) for item in items} == {("mails/RE 風扇轉速.msg", "convert"), ("mails/週報.eml", "convert")}
    prepared = converter.prepare(items, tmp_path / "work", "fast", ModelSettings())
    assert sorted(prepared.sources) == ["mails/RE 風扇轉速.md", "mails/週報.md"], prepared.messages
    assert not prepared.failed
    reply = (prepared.folder / "mails" / "RE 風扇轉速.md").read_text(encoding="utf-8")
    assert "# RE: 風扇全速時轉速不足" in reply and "- 寄件者：王小明" in reply
    assert "| 100% | 4300 | 5000 ± 10% |" in reply, "內文的表格"
    assert "## 附件：量測紀錄.csv" in reply and "| 100% | 4300 | 0.33 |" in reply, "附件轉好接在後面"
    assert "### 附件：spec-summary.txt" in reply, "轉寄的信裡的附件"
    assert "@" not in reply, "不寫信箱地址"
    assert len(list((prepared.folder / "mails" / "RE_風扇轉速_assets").iterdir())) == 1, "簽名檔的商標不帶進來"
    assert "](RE_風扇轉速_assets/img-001.png)" in reply, "檔名有空白時，圖片路徑不能有空白"

    files.copytree(prepared.folder, kb_root / "raw", dirs_exist_ok=True)
    code, output = ingest.kb(str(kb_root), "ingest", "start", "raw/mails/RE 風扇轉速.md")
    assert code == 0, output
    assert len(list((kb_root / "assets").rglob("*.png"))) == 1, "信裡的圖要搬到 assets"


def test_pages_can_be_previewed_before_and_after_merge(lab):
    """整理完成、還沒合併時就能看每一頁的內容（在工作區）；合併後看的是知識庫裡的那一份。看不到時回傳 None，不拿別的版本頂替。"""
    kb_root, source, make = lab
    manager, _, _ = make(good_model)
    job_id = manager.submit([str(source)], str(kb_root), "fast").id
    job = wait_for(manager, job_id)
    assert job["state"] == STATE_READY, job

    found = manager.page_preview(job_id, "uart/baud")
    assert found is not None and found["merged"] is False
    assert found["file"] == Path(job["worktree"]) / "wiki" / "uart" / "baud.md" and found["file"].is_file()
    assert not (kb_root / "wiki" / "uart").exists(), "還沒合併：知識庫裡沒有這一頁，看的是工作區的"
    assert manager.page_preview(job_id, "uart/missing") is None
    assert manager.page_preview(job_id, "../SCHEMA") is None and manager.page_preview(job_id, "") is None
    assert manager.page_preview("no-such-job", "uart/baud") is None

    ok, message = manager.merge(job_id)
    assert ok, message
    merged = manager.page_preview(job_id, "uart/baud")
    assert merged is not None and merged["merged"] is True and merged["file"] == kb_root / "wiki" / "uart" / "baud.md"


def test_images_in_a_folder_reach_assets_after_merge(lab, tmp_path):
    """選一個含圖片的資料夾，走完整理與合併：被文件引用的圖片要出現在知識庫的 assets，沒被引用的不能留下。"""
    import re

    kb_root, _, make = lab
    folder = tmp_path / "notes"
    (folder / "img").mkdir(parents=True)
    (folder / "guide.md").write_text("# 接線\n\n## 1. 鮑率\n\n![接線圖](img/wiring.png)\n\n鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
    (folder / "img" / "wiring.png").write_bytes(png)
    (folder / "img" / "unused.png").write_bytes(png)

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if is_author(task):
            if done == 0:
                return {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest start raw/notes/guide.md"}}]}
            if done == 1:
                # 照 kb 輸出裡改寫後的圖片路徑（assets/…）原樣寫進頁面，和 skill 的規定一樣
                output = next(m["content"] for m in body["messages"] if m["role"] == "tool")
                # kb 的輸出裡也有範例寫法（assets/檔名.png），要挑來源內容裡真正的那一行
                image = next(m.group(0) for m in re.finditer(r"!\[[^\]]*\]\((assets/[^)\s]+\.png)\)", output) if "wiring" in m.group(0))
                page = PAGE.format(stem="notes/guide").replace("鮑率由 BAUD 暫存器設定，位址 0x0C。", f"鮑率由 BAUD 暫存器設定。\n\n{image}")
                return {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/wiring.md", "content": page}}]}
            if done == 2:
                return {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]}
            return {"text": "新增 uart/wiring，成功。"}
        return {"text": "檢查完成，沒有需要修正的地方。"}

    manager, _, _ = make(model)
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, (job["error"], job["sources"], job["messages"])
    assert not (kb_root / "assets").exists() or not list((kb_root / "assets").rglob("*.png")), "合併前主工作區不變"
    ok, message = manager.merge(job["id"])
    assert ok, message

    images = sorted(path.relative_to(kb_root).as_posix() for path in kb_root.rglob("*.png"))
    assert len(images) == 1 and images[0].startswith("assets/"), f"只有被引用的那張圖進到 assets：{images}"
    page = (kb_root / "wiki" / "uart" / "wiring.md").read_text(encoding="utf-8")
    assert images[0] in page, "頁面裡的圖片路徑要指到 assets 裡的檔案"
    assert (kb_root / "raw" / "notes" / "guide.md").exists()
    tracked = subprocess.run(["git", "-C", str(kb_root), "ls-files"], capture_output=True, text=True).stdout
    assert images[0] in tracked and "unused.png" not in tracked, "圖片要在版本控制裡，沒用到的不能被帶進去"
    lint = ingest.kb(str(kb_root), "lint")[1]
    assert "[錯誤]" not in lint, lint


# ---- 並行、停止、繼續、重試 ----

def second_kb(tmp_path, name="other"):
    """再建立一個知識庫，回傳它的資料夾。"""
    root = tmp_path / name
    node = shutil.which("node")
    subprocess.run([node, str(WIKI / "src" / "cli" / "kb.js"), "init", str(root), "--name", name, "--title", f"{name} 知識庫", "--description", "測試用",
                    "--owner", "me", "--category", "test", "--confidentiality", "internal"], check=True, capture_output=True)
    for key, value in (("user.name", "Tester"), ("user.email", "tester@example.invalid")):
        subprocess.run(["git", "-C", str(root), "config", key, value], check=True)
    assert kbmanager.add(str(root)).ok
    return root


def note(tmp_path, name):
    path = tmp_path / "in" / f"{name}.md"
    path.write_text(f"# {name}\n\n## 1. 鮑率\n\n{name} 的鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    return path


def slow(seconds):
    """和 good_model 一樣照流程走，但每一步都慢一點，測試才有時間觀察「進行中」的狀態。"""
    def model(body, index):
        return {**good_model(body, index), "delay": seconds}
    return model


def state_of(manager, job_id):
    return next(item for item in manager.jobs() if item["id"] == job_id)


def wait_state(manager, job_id, state, seconds=WAIT_SECONDS):
    pause = threading.Event()
    for _ in range(seconds * 20):
        if state_of(manager, job_id)["state"] == state:
            return state_of(manager, job_id)
        pause.wait(0.05)
    raise AssertionError(f"等不到狀態 {state}：{state_of(manager, job_id)}")


def test_different_knowledge_bases_run_at_the_same_time_but_one_kb_runs_one_job(lab, tmp_path):
    kb_a, source, make = lab
    kb_b = second_kb(tmp_path)
    manager, _, _ = make(slow(0.4))
    first = manager.submit([str(source)], str(kb_a), "fast").id
    second = manager.submit([str(note(tmp_path, "beta"))], str(kb_b), "fast").id
    third = manager.submit([str(note(tmp_path, "gamma"))], str(kb_a), "fast").id

    wait_state(manager, first, STATE_WORKING)
    wait_state(manager, second, STATE_WORKING)
    assert state_of(manager, first)["state"] == STATE_WORKING, "兩個不同的知識庫要同時在整理"
    waiting = state_of(manager, third)
    assert waiting["state"] == STATE_QUEUED and "前一筆工作整理完" in waiting["queue_note"], "同一個知識庫的第二筆要排隊"

    assert wait_for(manager, second)["state"] == STATE_READY
    job = wait_for(manager, third)
    assert job["state"] == STATE_READY, job
    assert [item["name"] for item in sources_of(job)] == ["baud.md", "gamma.md"], "同一個知識庫的兩筆接在一起，一次合併"
    assert manager.merge(third)[0] and manager.merge(second)[0]
    assert (kb_a / "wiki" / "uart" / "gamma.md").exists() and (kb_b / "wiki" / "uart" / "beta.md").exists()


def test_parallel_limit_makes_extra_jobs_wait(lab, tmp_path):
    kb_a, source, make = lab
    kb_b = second_kb(tmp_path)
    manager, _, _ = make(slow(0.3), max_parallel_ingest=1)
    first = manager.submit([str(source)], str(kb_a), "fast").id
    second = manager.submit([str(note(tmp_path, "beta"))], str(kb_b), "fast").id
    wait_state(manager, first, STATE_WORKING)
    waiting = state_of(manager, second)
    assert waiting["state"] == STATE_QUEUED and "已達上限（1）" in waiting["queue_note"]
    assert wait_for(manager, first)["state"] == STATE_READY
    assert wait_for(manager, second)["state"] == STATE_READY, "前一個做完後自動輪到下一個"


def test_stop_keeps_finished_sources_and_resume_continues(lab, tmp_path):
    kb_root, source, make = lab
    start = head(kb_root)
    manager, fake, _ = make(slow(0.25), parallel_per_kb=1)
    job_id = manager.submit([str(source), str(note(tmp_path, "beta")), str(note(tmp_path, "gamma"))], str(kb_root), "fast").id

    # 等第一份做完、第二份開始之後才停
    pause = threading.Event()
    for _ in range(WAIT_SECONDS * 20):
        if len(state_of(manager, job_id)["sources"]) >= 1:
            break
        pause.wait(0.05)
    ok, message = manager.stop(job_id)
    assert ok, message
    stopped = wait_state(manager, job_id, STATE_STOPPED)
    assert stopped["stop_reason"] == "你按了停止"
    assert [item["name"] for item in stopped["sources"]] == ["baud.md"] and stopped["sources"][0]["ok"]
    assert stopped["pending"] == ["beta.md", "gamma.md"], "做到一半的那一份放棄，留在待處理"
    assert head(kb_root) == start
    worktree = Path(stopped["worktree"])
    assert not (worktree / ".kb" / "ingest-state.json").exists(), "停止後工作區要回到乾淨的狀態"
    assert subprocess.run(["git", "-C", str(worktree), "status", "--porcelain"], capture_output=True, text=True).stdout.strip() == ""

    ok, _ = manager.resume(job_id)
    assert ok
    done = wait_for(manager, job_id, states=(STATE_READY, STATE_FAILED))
    assert done["state"] == STATE_READY, done
    assert [(item["name"], item["ok"]) for item in sources_of(done)] == [("baud.md", True), ("beta.md", True), ("gamma.md", True)]
    assert done["pending"] == []
    assert manager.merge(job_id)[0]
    for stem in ("baud", "beta", "gamma"):
        assert (kb_root / "wiki" / "uart" / f"{stem}.md").exists()


def test_stopped_job_can_merge_what_is_done_or_be_discarded(lab, tmp_path):
    kb_root, source, make = lab
    manager, _, _ = make(slow(0.25), parallel_per_kb=1)
    job_id = manager.submit([str(source), str(note(tmp_path, "beta"))], str(kb_root), "fast").id
    pause = threading.Event()
    for _ in range(WAIT_SECONDS * 20):
        if len(state_of(manager, job_id)["sources"]) >= 1:
            break
        pause.wait(0.05)
    manager.stop(job_id)
    wait_state(manager, job_id, STATE_STOPPED)
    ok, message = manager.merge(job_id)
    assert ok and "還有 1 份沒有整理完成" in message
    assert (kb_root / "wiki" / "uart" / "baud.md").exists() and not (kb_root / "wiki" / "uart" / "beta.md").exists()

    # 另一筆：還在排隊就停止，然後放棄
    queued = manager.submit([str(note(tmp_path, "gamma"))], str(kb_root), "fast").id
    manager.stop(queued)
    assert manager.discard(wait_state(manager, queued, STATE_STOPPED)["id"])[0]
    assert state_of(manager, queued)["state"] == STATE_DISCARDED


def test_job_interrupted_by_shutdown_comes_back_stopped_and_can_resume(lab, tmp_path):
    kb_root, source, make = lab
    manager, _, _ = make(slow(0.3))
    job_id = manager.submit([str(source), str(note(tmp_path, "beta"))], str(kb_root), "fast").id
    wait_state(manager, job_id, STATE_WORKING)
    manager.stop_all()  # 模擬 Deska 被關掉
    for thread in list(manager._threads.values()):
        thread.join(timeout=20)  # 真實情況下舊行程已經不在了；測試裡要等舊的執行緒收尾，才不會和新的搶同一個工作區

    reopened, _, _ = make(good_model)
    restored = state_of(reopened, job_id)
    assert restored["state"] == STATE_STOPPED and restored["stop_reason"] == "Deska 上次關閉時這筆工作還在進行"
    assert reopened.active_count() == 0, "重開後不自動繼續，等使用者決定"
    assert reopened.resume(job_id)[0]
    done = wait_for(reopened, job_id, states=(STATE_READY, STATE_FAILED))
    assert done["state"] == STATE_READY, (done["error"], done["sources"])
    assert sorted(item["name"] for item in sources_of(done)) == ["baud.md", "beta.md"]


def test_retry_only_redoes_failed_sources(lab, tmp_path):
    kb_root, source, make = lab
    broken = {"on": True}

    def flaky(body, index):
        task = first_user_text(body)
        if "raw/beta.md" in task and broken["on"]:
            return {"text": "我做完了。"}  # 重試之前都沒有真的做（交回去修一次也一樣）
        return good_model(body, index)

    manager, fake, _ = make(flaky, parallel_per_kb=1)
    job_id = manager.submit([str(source), str(note(tmp_path, "beta"))], str(kb_root), "fast").id
    partial = wait_for(manager, job_id)
    assert partial["state"] == STATE_READY and "1 份沒有成功" in partial["step"]
    assert [(item["name"], item["ok"]) for item in sources_of(partial)] == [("baud.md", True), ("beta.md", False)]
    requests_before = len(fake.requests)

    broken["on"] = False
    assert manager.resume(job_id)[0]
    done = wait_for(manager, job_id, states=(STATE_READY, STATE_FAILED))
    assert done["state"] == STATE_READY and all(item["ok"] for item in done["sources"]), done
    retried = [first_user_text(request["body"]) for request in fake.requests[requests_before:]]
    assert all("raw/beta.md" in task for task in retried if not task.startswith("這一批來源已經整理完")), "重試只處理失敗的那一份，成功的不重做"
    assert done["sources"][-1]["kind"] == "review", "兩份都完成之後要做總檢查"
    assert manager.resume(job_id) == (False, "這筆工作沒有需要重試的項目")


def test_failed_job_can_be_retried(lab):
    kb_root, source, make = lab
    broken = {"on": True}

    def model(body, index):
        return {"text": "我做完了。"} if broken["on"] else good_model(body, index)

    manager, _, _ = make(model)
    job_id = manager.submit([str(source)], str(kb_root), "fast").id
    assert wait_for(manager, job_id)["state"] == STATE_FAILED
    broken["on"] = False
    assert manager.resume(job_id)[0]
    assert wait_for(manager, job_id, states=(STATE_READY, STATE_FAILED))["state"] == STATE_READY


def test_orphaned_worktrees_are_cleaned_on_start(lab):
    kb_root, source, make = lab
    orphan = paths.ingest_dir() / "wt" / "20200101-000000-dead"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(kb_root), "worktree", "add", "-q", "-b", "deska/ingest-20200101-000000-dead", str(orphan)], check=True)
    (paths.ingest_dir() / "work" / "20200101-000000-dead").mkdir(parents=True)

    make(good_model)
    assert not orphan.exists() and not (paths.ingest_dir() / "work" / "20200101-000000-dead").exists()
    branches = subprocess.run(["git", "-C", str(kb_root), "branch", "--list", "deska/*"], capture_output=True, text=True).stdout
    assert branches.strip() == "", "殘留的分支也要清掉"


def test_retry_succeeds_when_an_earlier_source_had_images_and_shows_real_reason(lab, tmp_path):
    """重試曾經一直失敗的情況：同一批裡有一份帶圖片的文件已經整理完（kb 改寫過它的圖片路徑），
    重試時不能用原始版本把它蓋回去，否則 kb 會拒絕之後的 commit。另外失敗時要帶出真正的原因。"""
    import re

    kb_root, _, make = lab
    folder = tmp_path / "notes"
    (folder / "img").mkdir(parents=True)
    (folder / "a-guide.md").write_text("# 接線\n\n## 1. 鮑率\n\n![接線圖](img/wiring.png)\n\n鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    (folder / "b note.md").write_text("# 第二份\n\n## 1. 鮑率\n\n第二份的鮑率說明。\n", encoding="utf-8")
    (folder / "img" / "wiring.png").write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"))
    attempts = {"b": 0}

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if is_checker(task):
            return {"text": "檢查完成。"}
        second = "b note.md" in task
        if second and done == 0:
            attempts["b"] += 1
        name, page_id = ("b note.md", "b-note") if second else ("a-guide.md", "a-guide")
        if done == 0:
            # 故意不加引號：檔名有空白時模型常這樣寫
            return {"tool_calls": [{"name": "kb", "arguments": {"args": f"ingest start raw/notes/{name}"}}]}
        if done == 1:
            page = PAGE.format(stem=f"notes/{name[:-3]}")
            if second and not attempts.get("retried"):
                # 重試之前每次都寫出通不過驗證的頁面（原本的對話，加上另開的幾次修正對話）
                page = page.replace("## 相關頁面", "## 相關")
            if not second:
                output = next(m["content"] for m in body["messages"] if m["role"] == "tool")
                image = next(m.group(0) for m in re.finditer(r"!\[[^\]]*\]\((assets/[^)\s]+\.png)\)", output) if "wiring" in m.group(0))
                page = page.replace("鮑率由 BAUD 暫存器設定，位址 0x0C。", f"鮑率由 BAUD 暫存器設定。\n\n{image}")
            return {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{page_id}.md", "content": page}}]}
        if done == 2:
            return {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]}
        return {"text": "做完了。"}

    manager, _, _ = make(model)
    job_id = manager.submit([str(folder)], str(kb_root), "fast").id
    partial = wait_for(manager, job_id)
    assert partial["state"] == STATE_READY, (partial["error"], partial["sources"])
    failed = next(item for item in partial["sources"] if not item["ok"])
    assert failed["name"] == "notes/b note.md"
    assert "最後一次沒成功的動作" in failed["error"] and "執行 kb ingest commit" in failed["error"] and "[錯誤]" in failed["error"], failed["error"]

    attempts["retried"] = True
    assert manager.resume(job_id)[0]
    done = wait_for(manager, job_id, states=(STATE_READY, STATE_FAILED))
    assert done["state"] == STATE_READY and all(item["ok"] for item in done["sources"]), [(i["name"], i["error"]) for i in done["sources"]]
    assert manager.merge(job_id)[0]
    assert (kb_root / "wiki" / "uart" / "b-note.md").exists() and list((kb_root / "assets").rglob("wiring.png"))


def test_oversized_images_are_compressed_before_ingest(tmp_path):
    """知識庫規定單張圖片不能超過 1 MB。超過的要在放進知識庫前自動壓縮，檔名不變、原檔不動。"""
    import os

    from PIL import Image

    from deska import converter
    from deska.settings import ModelSettings

    folder = tmp_path / "guide"
    (folder / "img").mkdir(parents=True)
    noise = Image.frombytes("RGB", (1600, 1200), os.urandom(1600 * 1200 * 3))  # 雜訊圖：最難壓縮的情況
    noise.save(folder / "img" / "photo.jpeg", quality=95)
    noise.save(folder / "img" / "shot.png")
    Image.new("RGB", (200, 100), (30, 60, 90)).save(folder / "img" / "small.png")
    (folder / "img" / "huge.svg").write_text("<svg>" + "x" * (1100 * 1024) + "</svg>", encoding="utf-8")
    (folder / "doc.md").write_text("# 文件\n\n![照片](img/photo.jpeg)\n![截圖](img/shot.png)\n![小圖](img/small.png)\n", encoding="utf-8")
    originals = {name: (folder / "img" / name).stat().st_size for name in ("photo.jpeg", "shot.png", "small.png")}
    assert originals["photo.jpeg"] > converter.KB_IMAGE_LIMIT_BYTES and originals["shot.png"] > converter.KB_IMAGE_LIMIT_BYTES

    prepared = converter.prepare(converter.scan([str(folder)]), tmp_path / "work", "fast", ModelSettings())
    out = prepared.folder / "guide" / "img"
    for name in ("photo.jpeg", "shot.png"):
        assert (out / name).stat().st_size <= converter.KB_IMAGE_LIMIT_BYTES, f"{name} 壓縮後仍然太大"
        with Image.open(out / name) as image:
            image.load()
            assert image.format == ("JPEG" if name.endswith("jpeg") else "PNG"), "格式與檔名不能變，文件是用檔名引用的"
            assert min(image.size) >= 300, "不能壓到看不清楚"
    assert (out / "small.png").stat().st_size == originals["small.png"], "沒超過上限的圖不動"
    assert all((folder / "img" / name).stat().st_size == size for name, size in originals.items()), "使用者的原檔不能被修改"
    text = "\n".join(prepared.messages)
    assert "有 2 張圖片超過知識庫的 1024 KB 上限，已自動壓縮" in text
    assert "huge.svg" in text and "無法自動壓縮的格式" in text


# ---- 同時整理多份來源：草稿各自進行，做完一份就併入 ----

def is_review(task: str) -> bool:
    return task.startswith("這一批來源已經整理完")


def git_out(root, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def test_sources_are_drafted_at_the_same_time_and_merged_in_without_the_model(lab, tmp_path):
    kb_root, source, make = lab

    def model(body, index):
        """和 good_model 相同，另外在檢查時加一題檢索測試。"""
        task, done = first_user_text(body), tool_results(body)
        if is_checker(task):
            stem = checked_page(task).split("/")[-1]
            script = [
                {"tool_calls": [{"name": "kb", "arguments": {"args": f'test add --terms "{stem}" --expect uart/{stem} --rank 3'}}]},
                {"text": f"檢查了 uart/{stem}，加了一題檢索測試。"},
            ]
            return {**script[min(done, 1)], "delay": 0.2}
        return {**good_model(body, index), "delay": 0.2}

    manager, fake, states = make(model, parallel_per_kb=3)
    start = head(kb_root)
    job = wait_for(manager, manager.submit([str(source), str(note(tmp_path, "beta")), str(note(tmp_path, "gamma"))], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    assert sorted(item["name"] for item in sources_of(job)) == ["baud.md", "beta.md", "gamma.md"] and all(item["ok"] for item in job["sources"])
    assert max(state.split(":")[-1].count("/") + 1 for state in states if state.startswith("working")) >= 2, "至少有兩份同時在進行"
    tasks = [first_user_text(request["body"]) for request in fake.requests]
    assert not any(task.startswith("你要把一份已經寫好") for task in tasks), "頁面沒有重疊時，併入不需要模型"
    assert sum(1 for task in tasks if is_review(task) and tool_results_of(fake, task) == 0) == 1, "全部併入後做一次總檢查"

    # 索引、來源紀錄、檢索測試都是在整合工作區產生的，三份都在
    worktree = Path(job["worktree"])
    index = (worktree / "index.md").read_text(encoding="utf-8")
    provenance = (worktree / ".kb" / "provenance.json").read_text(encoding="utf-8")
    tests = (worktree / ".kb" / "query-tests.json").read_text(encoding="utf-8")
    for stem in ("baud", "beta", "gamma"):
        assert f"uart/{stem}" in index and f"raw/{stem}.md" in provenance and f"uart/{stem}" in tests
    assert git_out(worktree, "status", "--porcelain").strip() == ""
    check = subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "--kb", str(worktree), "check"], capture_output=True, text=True)
    assert check.returncode == 0, check.stdout + check.stderr
    assert len(git_out(worktree, "log", "--oneline", f"{start}..HEAD", "--grep", "^ingest:").splitlines()) == 3, "一份來源一筆 commit"

    # 草稿工作區與分支都收掉了，只剩這筆工作的整合工作區
    assert [folder.name for folder in (paths.ingest_dir() / "wt").iterdir()] == [job["id"]]
    assert git_out(kb_root, "branch", "--list", "deska/*", "--format=%(refname:short)").split() == [f"deska/ingest-{job['id']}"]
    assert head(kb_root) == start
    assert manager.merge(job["id"])[0]
    assert all((kb_root / "wiki" / "uart" / f"{stem}.md").exists() for stem in ("baud", "beta", "gamma"))


def tool_results_of(fake, task: str) -> int:
    """這個任務的對話裡，第一個請求帶了幾個工具結果（0 表示是那段對話的開頭）。用來數「開了幾段這種對話」。"""
    return min(tool_results(request["body"]) for request in fake.requests if first_user_text(request["body"]) == task)


COMMON = """---
title: 共用的鮑率說明
type: concept
summary: 幾份文件都提到的鮑率設定
keywords: [共用鮑率]
aliases: []
sources:
{sources}
---

## 內容

{body}

## 相關頁面

## 來源

{sources}
"""


def test_two_sources_writing_the_same_page_are_combined_into_one(lab, tmp_path):
    kb_root, _, make = lab
    first, second = note(tmp_path, "alpha"), note(tmp_path, "beta")

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if task.startswith("你要把一份已經寫好"):
            assert "要合併的頁面：wiki/uart/common.md" in task and "=== 草稿的 wiki/uart/common.md ===" in task
            both = "  - raw/alpha.md#1. 鮑率\n  - raw/beta.md#1. 鮑率"
            script = [
                {"tool_calls": [{"name": "read_page", "arguments": {"path": "wiki/uart/common.md"}}]},
                {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/common.md", "content": COMMON.format(sources=both, body="alpha 與 beta 的鮑率都由 BAUD 暫存器設定。")}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
                {"text": "合併了 uart/common。"},
            ]
            return script[min(done, 3)]
        if is_author(task):
            stem = task.split("`raw/")[1].split(".md`")[0]
            own = f"  - raw/{stem}.md#1. 鮑率"
            script = [
                {"tool_calls": [{"name": "kb", "arguments": {"args": f"ingest start raw/{stem}.md"}}]},
                {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem}.md", "content": PAGE.format(stem=stem)}}]},
                {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/common.md", "content": COMMON.format(sources=own, body=f"{stem} 的鮑率由 BAUD 暫存器設定。")}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
                {"text": "成功。"},
            ]
            return {**script[min(done, 4)], "delay": 0.3}
        return good_model(body, index)

    manager, fake, _ = make(model, parallel_per_kb=2)
    job = wait_for(manager, manager.submit([str(first), str(second)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and all(item["ok"] for item in job["sources"]), job
    assert sorted(item["merged"] for item in sources_of(job)) == [[], ["uart/common"]], "後併入的那一份和先併入的寫到同一頁"
    common = (Path(job["worktree"]) / "wiki" / "uart" / "common.md").read_text(encoding="utf-8")
    assert "raw/alpha.md#1. 鮑率" in common and "raw/beta.md#1. 鮑率" in common, "兩邊的來源都保留"
    provenance = (Path(job["worktree"]) / ".kb" / "provenance.json").read_text(encoding="utf-8")
    assert "raw/alpha.md" in provenance and "raw/beta.md" in provenance


def test_draft_that_cannot_be_merged_in_is_reported_and_others_continue(lab, tmp_path):
    kb_root, _, make = lab
    first, second = note(tmp_path, "alpha"), note(tmp_path, "beta")

    def model(body, index):
        task = first_user_text(body)
        if task.startswith("你要把一份已經寫好"):
            return {"text": "我不會合併。"}
        if is_author(task):
            stem = task.split("`raw/")[1].split(".md`")[0]
            own = f"  - raw/{stem}.md#1. 鮑率"
            script = [
                {"tool_calls": [{"name": "kb", "arguments": {"args": f"ingest start raw/{stem}.md"}}]},
                {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/common.md", "content": COMMON.format(sources=own, body=f"{stem} 的鮑率由 BAUD 暫存器設定。")}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
                {"text": "成功。"},
            ]
            return {**script[min(tool_results(body), 3)], "delay": 0.3}
        return {"text": "沒有需要修正的地方。"}

    manager, _, _ = make(model, parallel_per_kb=2)
    job = wait_for(manager, manager.submit([str(first), str(second)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and "1 份沒有成功" in job["step"], job
    failed = next(item for item in sources_of(job) if not item["ok"])
    assert "併入時沒有通過" in failed["error"], "寫入與檢查完成但併不進去時，要說清楚卡在哪一步"
    worktree = Path(job["worktree"])
    assert not (worktree / ".kb" / "ingest-state.json").exists() and git_out(worktree, "status", "--porcelain", "--", "wiki").strip() == ""


# ---- 整包一起看：先規劃，再照分工同時進行 ----

CODE_PAGE = """---
title: {title}
type: {kind}
summary: {title} 的說明
keywords: [{keyword}]
aliases: []
sources:
  - {source}
---

## 內容

{body}

## 相關頁面

## 來源

- {source}
"""
GOOD_PLAN = {
    "groups": [
        {"name": "I2C 傳輸", "files": ["raw/pack/drv/i2c.c", "raw/pack/drv/i2c.h"], "focus": "讀寫暫存器的流程"},
        {"name": "中斷", "files": ["raw/pack/drv/irq.c"], "focus": "中斷怎麼回報"},
    ],
    "shared": [{"topic": "裝置結構", "page": "driver/i2c-h", "group": 1}],
    "flows": [{"title": "中斷到回報", "start": "irq.c 的 irq_handler", "hint": "會呼叫 i2c_read"}],
}

GOOD_PLAN_WITH_UTIL = {
    "groups": [
        {"name": "I2C 傳輸", "files": ["raw/pack/drv/i2c.c", "raw/pack/drv/i2c.h", "raw/pack/drv/irq.c"], "focus": "讀寫暫存器的流程"},
        {"name": "工具函式", "files": ["raw/pack/other/util.c"], "focus": ""},
    ],
    "shared": [],
    "flows": [],
}


def code_bundle(tmp_path) -> Path:
    folder = tmp_path / "pack" / "drv"
    folder.mkdir(parents=True)
    (folder / "i2c.h").write_text("struct dev { int addr; };\nint i2c_read(struct dev *d);\n", encoding="utf-8")
    (folder / "i2c.c").write_text('#include "i2c.h"\nint i2c_read(struct dev *d)\n{\n    return d->addr;\n}\n', encoding="utf-8")
    (folder / "irq.c").write_text('#include "i2c.h"\nint irq_handler(struct dev *d)\n{\n    return i2c_read(d);\n}\n', encoding="utf-8")
    return tmp_path / "pack"


def is_summary(task: str) -> bool:
    return task.startswith("請讀下面附的檔案，交回一份摘要")


def bundle_model(plans):
    """照整包的流程走。plans 是每次呼叫 submit_plan 要交的內容（依序），用來測試不合格的分工表。"""
    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if task.startswith("這次要整理的是一整包"):
            map_file = re.search(r"raw/package-map-[\w-]+\.md", task).group(0)
            page = CODE_PAGE.format(title="驅動概觀", kind="summary", keyword="驅動概觀", source=f"{map_file}#1. 檔案清單", body="這包驅動分成 I2C 傳輸與中斷兩部分。")
            script = [
                {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/driver/overview.md", "content": page}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
                *[{"tool_calls": [{"name": "submit_plan", "arguments": plan}]} for plan in plans],
                {"text": "概觀頁 driver/overview，分了兩組。"},
            ]
            return script[min(done, len(script) - 1)]
        if task.startswith("請把一條跨多個檔案的流程"):
            page = CODE_PAGE.format(title="中斷到回報的流程", kind="howto", keyword="中斷流程", source="raw/pack/drv/irq.c:L2-L5", body="irq_handler 呼叫 i2c_read，見 [[driver/overview]]。")
            script = [
                {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/driver/irq-flow.md", "content": page}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": 'commit "流程走查：中斷到回報"'}}]},
                {"text": "頁面 driver/irq-flow。"},
            ]
            return script[min(done, 2)]
        if is_author(task):
            source = task.split("`")[1]
            name = source.split("/")[-1].replace(".", "-")
            page = CODE_PAGE.format(title=f"{name} 說明", kind="concept", keyword=name, source=f"{source}:L1-L2", body=f"{name} 的內容。")
            script = [
                {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/driver/{name}.md", "content": page}}]},
                {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
                {"text": "成功。"},
            ]
            return {**script[min(done, 2)], "delay": 0.1}
        if is_summary(task):
            files = task.split("要讀的檔案：")[1].split("\n")[0]
            return {"text": f"用途：{files} 的摘要。\n提供：無\n依賴：無\n共用主題：無\n流程：無"}
        return {"text": "沒有需要修正的地方。"}
    return model


def test_bundle_is_planned_first_then_groups_run_by_the_plan(lab, tmp_path):
    kb_root, _, make = lab
    missing_one = {"groups": [{"name": "全部", "files": ["raw/pack/drv/i2c.c", "raw/pack/drv/i2c.h"]}]}
    manager, fake, states = make(bundle_model([missing_one, GOOD_PLAN]), parallel_per_kb=3)
    start = head(kb_root)
    job = wait_for(manager, manager.submit([str(code_bundle(tmp_path))], str(kb_root), "fast", bundle=True).id)
    assert job["state"] == STATE_READY and all(item["ok"] for item in job["sources"]), (job["error"], job["messages"], job["sources"])
    assert any("規劃中：先分頭讀檔，每一組交回摘要（已讀完 1/1 組）" in state for state in states)
    assert any("規劃中：寫概觀頁，再排出分工" in state for state in states)
    assert any("先處理共用主題（I2C 傳輸）：已處理" in state for state in states), "分兩段時，進度要說明現在先做哪幾組"
    assert any("共用主題已完成，其餘 1 組同時進行：已處理" in state for state in states)
    assert job["stage_note"] == "" and job["wait_note"] == ""

    # 規劃：套件地圖是一份來源，概觀頁引用它；不合格的分工表被退回，模型修正後才收下
    planning = job["sources"][0]
    map_name = f"package-map-{job['id']}.md"
    assert (planning["kind"], planning["name"], planning["pages_added"]) == ("map", map_name, ["driver/overview"])
    assert job["plan"]["overview"] == "driver/overview" and [group["files"] for group in job["plan"]["groups"]] == [["pack/drv/i2c.c", "pack/drv/i2c.h"], ["pack/drv/irq.c"]]
    all_tasks = [first_user_text(request["body"]) for request in fake.requests]
    plan_task = next(task for task in all_tasks if task.startswith("這次要整理的是一整包"))
    assert "第 1 組：raw/pack/drv/i2c.c、raw/pack/drv/i2c.h" in plan_task, "程式先照固定規則分好組，同名的 .c 與 .h 在一起"
    # 規劃前先分頭讀檔：每一組一段對話，檔案內容直接附上；規劃的那段對話拿到的是地圖與各組的摘要，不用自己讀檔
    summary_tasks = [task for task in all_tasks if is_summary(task)]
    # 這三個檔案很小又在同一個資料夾，程式先分成一組，所以讀檔的對話只有一段
    assert len(summary_tasks) == 1 and all(all_tasks.index(task) < all_tasks.index(plan_task) for task in summary_tasks)
    assert any("== raw/pack/drv/irq.c（共" in task and "int irq_handler(struct dev *d)" in task for task in summary_tasks)
    assert "== 各組檔案的摘要 ==" in plan_task and "用途：raw/pack/drv/i2c.c、raw/pack/drv/i2c.h、raw/pack/drv/irq.c 的摘要。" in plan_task
    assert "# 套件地圖" in plan_task or "1. 檔案清單" in plan_task, "套件地圖已經附在任務裡"
    assert [item["files"] for item in job["plan"]["summaries"]] == [["pack/drv/i2c.c", "pack/drv/i2c.h", "pack/drv/irq.c"]]
    replies = [message["content"] for request in fake.requests for message in request["body"]["messages"] if message["role"] == "tool"]
    assert any("分工表不合格" in str(reply) and "raw/pack/drv/irq.c" in str(reply) for reply in replies)
    worktree = Path(job["worktree"])
    map_text = (worktree / "raw" / map_name).read_text(encoding="utf-8")
    assert "raw/pack/drv/irq.c 引用：raw/pack/drv/i2c.h" in map_text and "irq_handler" in map_text

    # 照分工進行：每一組都拿到概觀頁與共用主題的分工；負責共用主題的組先做
    tasks = [first_user_text(request["body"]) for request in fake.requests]
    irq_task = next(task for task in tasks if is_author(task) and "`raw/pack/drv/irq.c`" in task)
    header_task = next(task for task in tasks if is_author(task) and "`raw/pack/drv/i2c.h`" in task)
    assert "概觀頁（driver/overview）附在後面" in irq_task and "== 概觀頁 wiki/driver/overview.md ==" in irq_task and "這包驅動分成 I2C 傳輸與中斷兩部分。" in irq_task
    assert "== 其他檔案的摘要 ==" in irq_task and "用途：raw/pack/drv/i2c.c、raw/pack/drv/i2c.h、raw/pack/drv/irq.c 的摘要。" in irq_task, "讀檔摘要也附給每一組，看不懂別的檔案時先看摘要"
    assert "裝置結構｜頁面 driver/i2c-h｜由別組寫" in irq_task and "中斷怎麼回報" in irq_task
    assert "裝置結構｜頁面 driver/i2c-h｜由你這一組寫" in header_task
    assert tasks.index(irq_task) > tasks.index(header_task), "不負責共用主題的組，等負責的組併入後才開始"
    assert sorted(item["name"] for item in sources_of(job)) == ["pack/drv/i2c.c", "pack/drv/i2c.h", "pack/drv/irq.c"]

    # 流程走查與總檢查
    flow = next(item for item in job["sources"] if item["kind"] == "flow")
    assert flow["name"] == "流程：中斷到回報" and flow["pages_added"] == ["driver/irq-flow"]
    review_task = next(task for task in tasks if is_review(task))
    assert "概觀頁 driver/overview 要連到每一個模組的主要頁面" in review_task and "- driver/irq-c｜irq-c 說明" in review_task
    assert job["sources"][-1]["kind"] == "review"

    assert head(kb_root) == start
    assert manager.merge(job["id"])[0]
    for page in ("overview", "i2c-c", "i2c-h", "irq-c", "irq-flow"):
        assert (kb_root / "wiki" / "driver" / f"{page}.md").exists()
    assert (kb_root / "raw" / map_name).exists() and (kb_root / "raw" / "pack" / "drv" / "irq.c").exists()


def test_bundle_whose_plan_never_passes_fails_loudly_and_leaves_nothing_behind(lab, tmp_path):
    kb_root, _, make = lab
    bad = {"groups": [{"name": "全部", "files": ["raw/pack/drv/i2c.c"]}]}
    manager, fake, _ = make(bundle_model([bad, bad]))
    start = head(kb_root)
    job = wait_for(manager, manager.submit([str(code_bundle(tmp_path))], str(kb_root), "fast", bundle=True).id)
    assert job["state"] == STATE_FAILED and "規劃沒有完成" in job["error"] and "沒有交出分工表" in job["error"], job
    assert not any(is_author(first_user_text(request["body"])) for request in fake.requests), "分工表不合格時不會改用別的分法繼續做"
    assert head(kb_root) == start and job["worktree"] == "" and not list((paths.ingest_dir() / "wt").glob("*"))

    # 重試時從頭規劃
    fixed, _, _ = make(bundle_model([GOOD_PLAN]))
    manager.stop_all()
    assert fixed.resume(job["id"])[0]
    assert wait_for(fixed, job["id"])["state"] == STATE_READY


def test_single_file_is_not_treated_as_a_bundle(lab):
    kb_root, source, make = lab
    manager, fake, _ = make(good_model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast", bundle=True).id)
    assert job["state"] == STATE_READY and job["bundle"] is False and any("只有一份來源" in message for message in job["messages"])
    assert [item["kind"] for item in job["sources"]] == ["source"], "只有一份時沒有規劃，也沒有總檢查"


def test_model_activity_is_shown_while_a_step_is_being_generated(lab):
    """模型思考或寫內容的當下，介面就要看得到狀態與已收到的字數，不是等整步結束才更新。"""
    kb_root, source, make = lab
    thought = "先確認這份來源在講什麼，再決定要寫哪些頁面。" * 4

    def thinking_model(body, index):
        return {**good_model(body, index), "reasoning": thought}

    manager, _, _ = make(thinking_model)
    seen: list[tuple[str, int, str, str]] = []
    manager._on_change = lambda job: seen.extend(
        (w.get("model_state", ""), w.get("model_chars", 0), w.get("model_tail", ""), w.get("model_note", "")) for w in job.workers)

    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    states = {item[0] for item in seen}
    assert {"waiting", "thinking", "tool"} <= states, states
    thinking = [item for item in seen if item[0] == "thinking"]
    assert max(item[1] for item in thinking) > 0, "思考中要帶已收到的字數"
    assert all(item[2] in thought for item in thinking) and any(item[2] for item in thinking), "思考中要帶最近的思考內容"
    assert any(item[0] == "tool" and "寫入頁面 wiki/uart/baud.md" in item[3] for item in seen), "執行工具時要說明在執行什麼"


def test_slow_screen_updates_do_not_slow_down_reading_the_model(lab):
    """通知介面再慢，也不能拖慢讀取模型輸出：模型每吐幾個字就通知一次的話，慢的介面會讓入庫慢上幾百倍。"""
    kb_root, source, make = lab
    thought = "先確認這份來源在講什麼，再決定要寫哪些頁面。" * 40  # 假模型每 6 個字送一段，一步就有一百多段

    def thinking_model(body, index):
        return {**good_model(body, index), "reasoning": thought}

    manager, _, _ = make(thinking_model)
    calls: list[tuple[str, tuple]] = []

    def slow_screen(job):
        calls.append((threading.current_thread().name,
                      tuple((w.get("model_state", ""), w.get("model_since", 0)) for w in job.workers)))
        time.sleep(0.2)

    manager._on_change = slow_screen
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    reading = [stamp for name, stamp in calls if name != "deska-ingest-progress" and any(state == "thinking" for state, _ in stamp)]
    assert len(reading) == len(set(reading)), "讀取模型輸出的迴圈只在狀態切換時通知一次，字數增加不在這裡通知"


def test_failed_model_request_is_retried_once_visibly_then_continues(lab):
    """模型端點沒有回應：只由殼層重試，畫面上看得到第幾次與原因；重試成功就繼續。"""
    kb_root, source, make = lab
    broken = {"left": 1}

    def flaky(body, index):
        if broken["left"] > 0:
            broken["left"] -= 1
            raise RuntimeError("端點壞掉")
        return good_model(body, index)

    manager, fake, _ = make(flaky)
    notes: list[str] = []
    manager._on_change = lambda job: notes.extend(w.get("model_note", "") for w in job.workers if w.get("model_state") == "retry")

    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    assert any(note.startswith("模型回應中斷，重試第 1 次（最多 2 次）：") for note in notes), notes
    # 底層不再自己重試：壞掉的那一次只送出一個請求，接著就是殼層的那一次重試。
    assert first_user_text(fake.requests[0]["body"]) == first_user_text(fake.requests[1]["body"])


def test_each_page_is_checked_in_its_own_short_conversation(lab):
    """一份來源寫了兩頁：檢查分成兩段對話，各自只帶那一頁與它引用的原文；最多兩頁各加一題檢索測試。"""
    kb_root, source, make = lab

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if is_checker(task):
            return {"text": f"檢查了 {checked_page(task)}，沒有需要修正的地方。"}
        script = [
            {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/baud.md", "content": PAGE.format(stem="baud")}}]},
            {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/second.md", "content": PAGE.format(stem="baud").replace("鮑率設定", "第二頁")}}]},
            {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
            {"text": "新增 uart/baud、uart/second，成功。"},
        ]
        return script[min(done, 3)]

    manager, fake, states = make(model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    checks = [task for task in (first_user_text(r["body"]) for r in fake.requests) if is_checker(task)]
    assert sorted(checked_page(task) for task in checks) == ["uart/baud", "uart/second"]
    for task in checks:
        other = "second" if checked_page(task) == "uart/baud" else "baud"
        assert f"== 頁面 wiki/uart/{other}.md ==" not in task, "每段對話只帶自己那一頁"
    assert any("檢查中（第 1/2 頁）" in state for state in states) and any("檢查中（第 2/2 頁）" in state for state in states)
    report = job["sources"][0]["checker_report"]
    assert "**uart/baud**" in report and "**uart/second**" in report


def test_bundle_stops_when_a_group_summary_fails_and_keeps_finished_ones(lab, tmp_path):
    """規劃前的讀檔摘要有一組沒交出來：停下來報錯，不會少一組摘要照樣規劃；重試時已經讀完的不重讀。"""
    kb_root, _, make = lab
    folder = code_bundle(tmp_path)
    (folder / "other").mkdir()
    (folder / "other" / "util.c").write_text("int util(void)\n{\n    return 1;\n}\n", encoding="utf-8")
    broken = {"on": True}
    good = bundle_model([GOOD_PLAN_WITH_UTIL])

    def model(body, index):
        task = first_user_text(body)
        if is_summary(task) and "util.c" in task and broken["on"]:
            return {"text": ""}
        return good(body, index)

    manager, fake, _ = make(model)
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast", bundle=True).id)
    assert job["state"] == STATE_FAILED and "規劃沒有完成" in job["error"] and "pack/other/util.c）的摘要沒有完成" in job["error"] and "模型回了空白的內容" in job["error"], job["error"]
    tasks = [first_user_text(request["body"]) for request in fake.requests]
    assert not any(task.startswith("這次要整理的是一整包") for task in tasks), "少一組摘要時不開始規劃"
    asked = sum(1 for task in tasks if is_summary(task))

    broken["on"] = False
    assert manager.resume(job["id"])[0]
    job = wait_for(manager, job["id"])
    assert job["state"] == STATE_READY, (job["error"], job["sources"])
    tasks = [first_user_text(request["body"]) for request in fake.requests]
    assert sum(1 for task in tasks if is_summary(task)) == asked + 1, "重試只重讀沒交出摘要的那一組"


def test_old_ingest_session_records_are_removed_at_startup(lab):
    """入庫服務的對話紀錄只增不減：啟動時刪掉放了很久的，最近的留著查問題。"""
    from deska import paths

    _, _, make = lab
    sessions = paths.ingest_dir() / "sessions"
    old, recent = sessions / "old-one", sessions / "recent-one"
    for folder in (old, recent):
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text("{}\n", encoding="utf-8")
    long_ago = time.time() - 30 * 86400
    os.utime(old, (long_ago, long_ago))
    make(good_model)
    assert not old.exists() and recent.exists()


def _user_texts(body) -> list[str]:
    return [m["content"] if isinstance(m["content"], str) else m["content"][0]["text"] for m in body["messages"] if m["role"] == "user"]


def test_forgotten_commit_is_done_by_the_program_when_the_page_is_valid(lab):
    """模型寫好頁面就說做完、忘了 commit：頁面通過驗證的話，程式收尾就好，不算失敗也不用再問模型。"""
    kb_root, source, make = lab

    def forgetful(body, index):
        task = first_user_text(body)
        if not is_author(task):
            return good_model(body, index)
        stem = task.split("`raw/")[1].split(".md`")[0]
        if tool_results(body) == 0:
            return {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem}.md", "content": PAGE.format(stem=stem)}}]}
        return {"text": "寫好了。"}

    manager, fake, _ = make(forgetful)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and job["sources"][0]["ok"], job
    assert not any("還沒有完成" in text for request in fake.requests for text in _user_texts(request["body"])), "通過驗證就不用再問模型"


def test_failed_commit_is_fixed_in_a_fresh_short_conversation(lab):
    """模型說做完了但 commit 沒通過：另開一段全新的短對話修，只附錯誤訊息與問題頁面，不是丟回原本很長的對話。"""
    kb_root, source, make = lab
    fixes: list[dict] = []

    def careless(body, index):
        task = first_user_text(body)
        if not is_author(task) and "kb ingest commit 沒有通過" not in task:
            return good_model(body, index)
        stem = task.split("`raw/")[1].split(".md`")[0]
        path = f"wiki/uart/{stem}.md"
        done = tool_results(body)
        if is_author(task):
            # 原本的對話：少寫一個段落（write_page 當下就會指出來），不理會，也沒 commit 就說做完。
            bad = PAGE.format(stem=stem).replace("## 相關頁面", "## 相關")
            return {"tool_calls": [{"name": "write_page", "arguments": {"path": path, "content": bad}}]} if done == 0 else {"text": "做完了。"}
        if done == 0:
            fixes.append(body)
        fix = [{"tool_calls": [{"name": "write_page", "arguments": {"path": path, "content": PAGE.format(stem=stem)}}]},
               {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]},
               {"text": "補上了相關頁面段落，成功。"}]
        return fix[min(done, len(fix) - 1)]

    manager, fake, _ = make(careless)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and job["sources"][0]["ok"], job
    assert "補上了相關頁面段落" in job["sources"][0]["author_report"]
    assert len(fixes) == 1, "一次就修好，不用再開第二段"
    task = first_user_text(fixes[0])
    assert len(_user_texts(fixes[0])) == 1, "是全新的對話，不帶原本那段"
    assert "== kb ingest commit 的訊息 ==" in task and f"== 頁面 wiki/uart/{source.stem}.md ==" in task and "## 相關" in task
    assert "kb ingest start" in task and "你要做的事" not in task, "不附整份來源"
    # write_page 當下就把這一頁的問題交回給模型
    written = next(m["content"] for r in fake.requests for m in r["body"]["messages"] if m["role"] == "tool" and "已新增" in str(m["content"]))
    assert "但這一頁有 1 處不合格" in written and "相關頁面" in written, written


def test_model_that_fails_its_own_commit_is_stopped_instead_of_looping(lab):
    """模型自己執行 kb ingest commit 沒通過：當場停下那段對話，改由短對話修。修了幾次都沒過就失敗，知識庫不受影響。"""
    kb_root, source, make = lab
    after_failure: list[int] = []

    def stubborn(body, index):
        task = first_user_text(body)
        if not is_author(task) and "kb ingest commit 沒有通過" not in task:
            return good_model(body, index)
        stem = task.split("`raw/")[1].split(".md`")[0]
        done = tool_results(body)
        bad = PAGE.format(stem=stem).replace("## 相關頁面", "## 相關")
        steps = [{"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem}.md", "content": bad}}]},
                 {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]}]
        if done >= len(steps):
            after_failure.append(done)
            return {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}], "delay": 0.3}
        return steps[done]

    manager, fake, _ = make(stubborn)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    error = job["sources"][0]["error"]
    assert job["state"] == STATE_FAILED and "kb ingest commit" in error and "[錯誤]" in error, job
    starts = [first_user_text(r["body"]) for r in fake.requests if tool_results(r["body"]) == 0]
    assert sum("kb ingest commit 沒有通過" in text for text in starts) == 2, "另開兩次短對話修正"
    assert max(after_failure, default=0) <= 2, "commit 沒過之後，模型沒有機會在同一段對話裡一直重試"


# ---- 再加入同一個資料夾：只處理有變的 ----

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


def docs_folder(tmp_path) -> Path:
    folder = tmp_path / "docs"
    (folder / "img").mkdir(parents=True)
    for name in ("a", "b", "d"):
        (folder / f"{name}.md").write_text(f"# {name}\n\n## 1. 鮑率\n\n{name} 的鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    # 有圖片的來源：kb 處理時會改寫裡面的圖片路徑，所以它「有沒有變」不能直接比檔案內容。
    (folder / "e.md").write_text("# e\n\n## 1. 鮑率\n\ne 的鮑率由 BAUD 暫存器設定。\n\n![接線圖](img/wiring.png)\n", encoding="utf-8")
    (folder / "img" / "wiring.png").write_bytes(PNG)
    return folder


def is_update(task: str) -> bool:
    return task.startswith("來源 `raw/")


def folder_model(body, index):
    """第一次：每份來源寫一頁。更新：b 看過後聲明不用改（kb ingest keep），其他的改寫頁面。"""
    task, done = first_user_text(body), tool_results(body)
    if task.startswith("這一批來源已經整理完"):
        return {"text": "總檢查：沒有重複的頁面，也沒有需要補的連結。"}
    if is_checker(task):
        return {"text": f"檢查了 {checked_page(task)}，沒有需要修正的地方。"}
    rel = task.split("`raw/")[1].split(".md`")[0]
    stem = rel.split("/")[-1]
    page = PAGE.format(stem=rel)
    if is_update(task) or "內容沒有變" in task:
        page = page.replace("位址 0x0C。", "位址 0x0C。這一句是更新時加的。")
    write = {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem}.md", "content": page}}]}
    if is_update(task) and stem == "b":
        write = {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest keep uart/b"}}]}
    script = [write, {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]}, {"text": f"uart/{stem} 處理完成。"}]
    return script[min(done, len(script) - 1)]


def first_ingest(manager, kb_root, folder):
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and all(item["ok"] for item in job["sources"]), job
    ok, message = manager.merge(job["id"])
    assert ok, message
    return job


def tasks_of(fake, since=0) -> list[str]:
    return [first_user_text(request["body"]) for request in fake.requests[since:]]


def test_reingest_skips_unchanged_updates_changed_and_adds_new(lab, tmp_path):
    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, fake, _ = make(folder_model, parallel_per_kb=3)
    first = first_ingest(manager, kb_root, folder)
    assert first["compare_note"] == "" and first["skipped"] == [] and first["updated"] == [], "第一次加入沒有東西可以比對"
    asked = len(fake.requests)

    for name in ("b", "d"):
        (folder / f"{name}.md").write_text(f"# {name}\n\n## 1. 鮑率\n\n{name} 的鮑率改由 BRR 暫存器設定。\n", encoding="utf-8")
    (folder / "c.md").write_text("# c\n\n## 1. 鮑率\n\nc 的鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    (folder / "a.md").unlink()

    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    assert job["skipped"] == ["docs/e.md"], "有圖片的來源內容沒變：kb 改寫過圖片路徑，仍然要認得出來"
    assert sorted(job["updated"]) == ["docs/b.md", "docs/d.md"]
    assert job["missing"] == ["docs/a.md"], "資料夾裡已經不存在的來源只提醒"
    assert job["compare_note"] == "和知識庫裡現有的內容比對：1 份沒有變，跳過；2 份有更新，只改受影響的頁面；1 份是新的。"
    results = {item["name"]: item for item in sources_of(job)}
    assert sorted(results) == ["docs/b.md", "docs/c.md", "docs/d.md"] and all(item["ok"] for item in results.values()), job
    assert results["docs/b.md"]["change"] == "updated" and results["docs/d.md"]["change"] == "updated" and results["docs/c.md"]["change"] == ""
    assert results["docs/d.md"]["pages_modified"] == ["uart/d"] and results["docs/c.md"]["pages_added"] == ["uart/c"]
    assert results["docs/b.md"]["pages_added"] == [] and results["docs/b.md"]["pages_modified"] == [], "看過後聲明不用改的頁面：只記下來源已經處理到新版"

    tasks = tasks_of(fake, asked)
    assert not any("raw/docs/e.md`" in task or "raw/docs/a.md`" in task for task in tasks if not is_checker(task)), "沒有變的來源不叫模型"
    update = next(task for task in tasks if is_update(task) and "raw/docs/d.md" in task)
    assert "不是重新寫一遍" in update and "開始更新來源：raw/docs/d.md" in update and "需要檢查的頁面" in update and "BRR" in update
    assert next(task for task in tasks if "raw/docs/c.md`" in task and not is_checker(task)).startswith("請把來源 `raw/docs/c.md`")

    ok, message = manager.merge(job["id"])
    assert ok, message
    assert "BRR" in (kb_root / "raw" / "docs" / "b.md").read_text(encoding="utf-8") and "BRR" in (kb_root / "raw" / "docs" / "d.md").read_text(encoding="utf-8")
    assert "更新時加的" in (kb_root / "wiki" / "uart" / "d.md").read_text(encoding="utf-8")
    assert (kb_root / "wiki" / "uart" / "a.md").exists(), "不見的來源不會自動刪頁面"
    assert git_out(kb_root, "status", "--porcelain") == ""

    # 再加入一次：這次全部都沒變，直接結束，不叫模型、不留下工作區，也不進入等待合併。
    asked, before = len(fake.requests), head(kb_root)
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id, states=(ingest.STATE_UNCHANGED, STATE_READY, STATE_FAILED))
    assert job["state"] == ingest.STATE_UNCHANGED, job
    assert "內容沒有變" in job["step"] and len(job["skipped"]) == 4 and job["worktree"] == ""
    assert len(fake.requests) == asked and head(kb_root) == before and manager.ready_count() == 0
    assert git_out(kb_root, "branch", "--list", "deska/*") == ""


def version_model(body, index):
    """和 folder_model 一樣，但頁面檔名固定用 d：d 與它的新版 d_v2 寫的是同一頁。壞掉的那一份永遠寫出不合格的頁面。"""
    task = first_user_text(body)
    if "`raw/" in task and not is_checker(task) and "broken" in task.split("`raw/")[1].split(".md`")[0]:
        script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/d.md", "content": "沒有開頭欄位的壞頁面"}}]},
                  {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]}, {"text": "寫不出合格的頁面。"}]
        return script[min(tool_results(body), len(script) - 1)]
    reply = folder_model(body, index)
    for call in reply.get("tool_calls", []):
        if call["name"] == "write_page" and call["arguments"]["path"].startswith("wiki/uart/d"):
            call["arguments"]["path"] = "wiki/uart/d.md"
    return reply


def test_new_version_with_new_file_name_replaces_the_old_source(lab, tmp_path):
    """文件改版後檔名變了：使用者選「取代舊版」時，舊來源改成新檔名、走更新流程，不是當成全新的一份。"""
    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, fake, _ = make(version_model, parallel_per_kb=3)
    first_ingest(manager, kb_root, folder)
    asked = len(fake.requests)

    new = tmp_path / "docs" / "d_v2.md"
    new.write_text("# d\n\n## 1. 鮑率\n\nd 的鮑率改由 BRR 暫存器設定。\n", encoding="utf-8")
    (folder / "d.md").unlink()
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast", replaces={str(new): "docs/d.md"}).id)
    assert job["state"] == STATE_READY, job
    assert job["updated"] == ["docs/d_v2.md"] and job["missing"] == [], job
    assert any("「docs/d_v2.md」當成「docs/d.md」的新版" in message for message in job["messages"]), job["messages"]
    update = next(task for task in tasks_of(fake, asked) if is_update(task))
    assert "開始更新來源：raw/docs/d_v2.md" in update and "BRR" in update, "走的是更新流程：只看變動的部分"

    ok, message = manager.merge(job["id"])
    assert ok, message
    assert not (kb_root / "raw" / "docs" / "d.md").exists() and "BRR" in (kb_root / "raw" / "docs" / "d_v2.md").read_text(encoding="utf-8")
    page = (kb_root / "wiki" / "uart" / "d.md").read_text(encoding="utf-8")
    assert "raw/docs/d_v2.md" in page and "raw/docs/d.md" not in page and "更新時加的" in page
    known = json.loads((kb_root / ".kb" / "provenance.json").read_text(encoding="utf-8"))["sources"]
    assert "raw/docs/d.md" not in known and len(known["raw/docs/d_v2.md"]["ingests"]) == 2, "同一份來源，處理紀錄接著記"
    assert git_out(kb_root, "status", "--porcelain") == ""


def test_new_version_that_fails_leaves_the_old_source_as_it_was(lab, tmp_path):
    """要取代舊版的那一份沒整理成功：合併其他成果時，舊來源的檔名與內容都維持原樣。"""
    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, _, _ = make(version_model, parallel_per_kb=3)
    first_ingest(manager, kb_root, folder)

    new = folder / "d_broken_v2.md"
    new.write_text("# d\n\n## 1. 鮑率\n\nd 的鮑率改由 BRR 暫存器設定。\n", encoding="utf-8")
    (folder / "d.md").unlink()
    (folder / "c.md").write_text("# c\n\n## 1. 鮑率\n\nc 的鮑率由 BAUD 暫存器設定。\n", encoding="utf-8")
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast", replaces={str(new): "docs/d.md"}).id)
    results = {item["name"]: item["ok"] for item in sources_of(job)}
    assert job["state"] == STATE_READY and results == {"docs/c.md": True, "docs/d_broken_v2.md": False}, job

    ok, message = manager.merge(job["id"])
    assert ok, message
    assert "BAUD" in (kb_root / "raw" / "docs" / "d.md").read_text(encoding="utf-8") and not (kb_root / "raw" / "docs" / "d_broken_v2.md").exists()
    assert "raw/docs/d.md" in (kb_root / "wiki" / "uart" / "d.md").read_text(encoding="utf-8")
    known = json.loads((kb_root / ".kb" / "provenance.json").read_text(encoding="utf-8"))["sources"]
    assert "raw/docs/d.md" in known and "raw/docs/d_broken_v2.md" not in known
    assert git_out(kb_root, "status", "--porcelain") == ""


def test_reingest_with_redo_processes_unchanged_sources_again(lab, tmp_path):
    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, fake, _ = make(folder_model, parallel_per_kb=3)
    first_ingest(manager, kb_root, folder)
    asked = len(fake.requests)

    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast", redo=True).id)
    assert job["state"] == STATE_READY, job
    assert job["skipped"] == [] and job["compare_note"] == "和知識庫裡現有的內容比對：4 份沒有變，照你的選擇重新整理。"
    assert sorted(item["name"] for item in sources_of(job)) == ["docs/a.md", "docs/b.md", "docs/d.md", "docs/e.md"] and all(item["ok"] for item in job["sources"]), job
    authored = {task.split("`")[1] for task in tasks_of(fake, asked) if is_author(task)}
    assert authored == {"raw/docs/a.md", "raw/docs/b.md", "raw/docs/d.md", "raw/docs/e.md"}, "勾了全部重做：沒有變的也交給模型重新整理"


def test_reingest_with_redo_rewrites_changed_sources_in_full(lab, tmp_path):
    """勾了重新整理，而來源和上次不一樣（例如這次改用精準轉檔，內容多了圖片描述）：整份重新整理，不是只改有變動的部分。"""
    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, fake, _ = make(folder_model, parallel_per_kb=3)
    first_ingest(manager, kb_root, folder)
    asked = len(fake.requests)
    (folder / "b.md").write_text("# b\n\n## 1. 鮑率\n\nb 的鮑率改由 BRR 暫存器設定。\n", encoding="utf-8")

    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast", redo=True).id)
    assert job["state"] == STATE_READY, job
    assert job["updated"] == ["docs/b.md"] and job["compare_note"] == "和知識庫裡現有的內容比對：3 份沒有變，照你的選擇重新整理；1 份有更新，照你的選擇整份重新整理。"
    results = {item["name"]: item for item in sources_of(job)}
    assert all(item["ok"] for item in results.values()) and results["docs/b.md"]["change"] == "", job
    task = next(task for task in tasks_of(fake, asked) if is_author(task) and "raw/docs/b.md" in task.split("\n")[0])
    assert "開始處理來源：raw/docs/b.md" in task and "照要求不比對差異，這次整份重新處理" in task and "開始更新來源" not in task
    assert "BRR 暫存器" in task, "整份來源的新內容都交給模型"
    ok, message = manager.merge(job["id"])
    assert ok, message


def test_bundle_reingest_reuses_the_overview_and_does_not_plan_again(lab, tmp_path):
    kb_root, _, make = lab
    base = bundle_model([GOOD_PLAN])

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if not is_update(task):
            return base(body, index)
        page = CODE_PAGE.format(title="irq-c 說明", kind="concept", keyword="irq-c", source="raw/pack/drv/irq.c:L1-L2", body="irq-c 的內容，回傳值多加 1。")
        script = [
            {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/driver/irq-c.md", "content": page}}]},
            # 流程頁引用了有變動的那幾行：看過後聲明不用改。
            {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest keep driver/irq-flow"}}]},
            {"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]},
            {"text": "修改 driver/irq-c，成功。"},
        ]
        return script[min(done, len(script) - 1)]

    manager, fake, _ = make(model, parallel_per_kb=3)
    pack = code_bundle(tmp_path)
    first = wait_for(manager, manager.submit([str(pack)], str(kb_root), "fast", bundle=True).id)
    assert first["state"] == STATE_READY and all(item["ok"] for item in first["sources"]), first
    assert manager.merge(first["id"])[0]
    asked = len(fake.requests)

    (pack / "drv" / "irq.c").write_text('#include "i2c.h"\nint irq_handler(struct dev *d)\n{\n    return i2c_read(d) + 1;\n}\n', encoding="utf-8")
    job = wait_for(manager, manager.submit([str(pack)], str(kb_root), "fast", bundle=True).id)
    assert job["state"] == STATE_READY and all(item["ok"] for item in job["sources"]), job
    assert job["updated"] == ["pack/drv/irq.c"] and sorted(job["skipped"]) == ["pack/drv/i2c.c", "pack/drv/i2c.h"]
    assert job["plan"]["overview"] == "driver/overview" and job["plan"]["reused"] and "map" not in job["plan"]
    assert [item["kind"] for item in job["sources"]] == ["source"], "不重新規劃、不重走流程；只有一份有變，也不需要總檢查"
    assert any("沿用概觀頁 driver/overview" in message for message in job["messages"])
    tasks = tasks_of(fake, asked)
    assert not any(task.startswith("這次要整理的是一整包") or is_summary(task) for task in tasks)
    update = next(task for task in tasks if is_update(task))
    assert "這一包之前整理過" in update and "== 概觀頁 wiki/driver/overview.md ==" in update and "這包驅動分成 I2C 傳輸與中斷兩部分。" in update
    assert manager.merge(job["id"])[0]
    assert "回傳值多加 1" in (kb_root / "wiki" / "driver" / "irq-c.md").read_text(encoding="utf-8")
    assert len(list((kb_root / "raw").glob("package-map-*.md"))) == 1, "沿用上次的套件地圖，不會多一份"


# ---- 只重試一份 ----

def flaky_model(broken, slow_stems=(), delay=0.0):
    """broken 裡的來源只回一句話、不寫頁面（會失敗）；其他照 good_model。slow_stems 的每一步都慢一點。"""
    def model(body, index):
        task = first_user_text(body)
        if is_author(task):
            stem = task.split("`raw/")[1].split(".md`")[0]
            if stem in broken:
                return {"text": "我做完了。"}
            if stem in slow_stems:
                return {**good_model(body, index), "delay": delay}
        return good_model(body, index)
    return model


def test_one_failed_source_can_be_retried_while_the_others_are_still_running(lab, tmp_path):
    kb_root, source, make = lab
    broken = {"beta"}
    manager, fake, states = make(flaky_model(broken, slow_stems=("gamma",), delay=1.0), parallel_per_kb=2)
    job_id = manager.submit([str(source), str(note(tmp_path, "beta")), str(note(tmp_path, "gamma"))], str(kb_root), "fast").id

    pause = threading.Event()
    for _ in range(WAIT_SECONDS * 10):
        job = state_of(manager, job_id)
        if any(item["name"] == "beta.md" and not item["ok"] for item in job["sources"]):
            break
        pause.wait(0.1)
    assert job["state"] == STATE_WORKING, "beta 失敗時 gamma 還在進行"
    broken.clear()
    ok, message = manager.retry_source(job_id, "beta.md")
    assert ok and "有空位時" in message, message
    assert state_of(manager, job_id)["state"] == STATE_WORKING and "beta.md" in state_of(manager, job_id)["pending"]

    job = wait_for(manager, job_id)
    assert job["state"] == STATE_READY, job
    assert sorted((item["name"], item["ok"]) for item in sources_of(job)) == [("baud.md", True), ("beta.md", True), ("gamma.md", True)]
    kinds = [state.split(":")[0] for state in states]
    assert "queued" not in kinds[kinds.index("working"):] and "stopped" not in kinds and "failed" not in kinds, "中途沒有先結束再重來"
    assert manager.retry_source(job_id, "beta.md") == (False, "這一份目前不需要重試")


def test_one_failed_source_can_be_retried_after_the_job_has_finished(lab, tmp_path):
    kb_root, source, make = lab
    broken = {"beta", "gamma"}
    manager, fake, _ = make(flaky_model(broken), parallel_per_kb=3)
    job = wait_for(manager, manager.submit([str(source), str(note(tmp_path, "beta")), str(note(tmp_path, "gamma"))], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and sorted(item["name"] for item in sources_of(job) if not item["ok"]) == ["beta.md", "gamma.md"]

    broken.clear()
    asked = len(fake.requests)
    ok, message = manager.retry_source(job["id"], "beta.md")
    assert ok, message
    wait_state(manager, job["id"], STATE_READY)
    job = state_of(manager, job["id"])
    assert sorted((item["name"], item["ok"]) for item in sources_of(job)) == [("baud.md", True), ("beta.md", True), ("gamma.md", False)], "只重試指定的那一份"
    assert not any("`raw/gamma.md`" in task for task in tasks_of(fake, asked) if is_author(task))


# ---- 很長的來源：分段接力 ----

def test_long_source_is_written_by_a_relay_of_short_conversations_and_committed_once(lab, tmp_path):
    kb_root, _, make = lab
    long = tmp_path / "in" / "long.md"
    long.write_text("# 長文件\n\n## 1. 鮑率\n\n鮑率由 BAUD 暫存器設定。\n\n" + "\n".join(f"第 {n} 行的內容，湊字數用的文字" for n in range(700)) + "\n", encoding="utf-8")

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if is_checker(task):
            return {"text": f"檢查了 {checked_page(task)}，沒有需要修正的地方。"}
        if task.startswith("請把來源 `raw/long.md`"):
            script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/long.md", "content": PAGE.format(stem="long")}}]}, {"text": "新增 uart/long。"}]
            return script[min(done, 1)]
        part = int(re.search(r"你是第 (\d) 段對話", task).group(1))
        page = PAGE.format(stem="long").replace("title: 鮑率設定", f"title: 第 {part} 段的重點").replace("keywords: [鮑率, baud, BAUD]", f"keywords: [第{part}段]").replace("aliases: [baud rate]", "aliases: []")
        script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/long-{part}.md", "content": page}}]}]
        if "你是最後一段" in task:
            script.append({"tool_calls": [{"name": "kb", "arguments": {"args": "ingest commit"}}]})
        script.append({"text": f"新增 uart/long-{part}。"})
        return script[min(done, len(script) - 1)]

    # 上下文很小：一段對話只放得下一段原文（300 行）
    manager, fake, states = make(model, context_length=9000, max_output_tokens=500)
    job = wait_for(manager, manager.submit([str(long)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    result = job["sources"][0]
    assert result["ok"] and sorted(result["pages_added"]) == ["uart/long", "uart/long-2", "uart/long-3"], result
    assert any("寫入中（接力第 2/3 段）" in state for state in states)
    assert "**接力第 1/3 段**" in result["author_report"] and "**接力第 3/3 段**" in result["author_report"]
    relay = [task for task in dict.fromkeys(tasks_of(fake)) if "段對話接力整理" in task]
    assert len(relay) == 3 and "- uart/long｜鮑率設定｜concept｜鮑率由 BAUD 暫存器設定" in relay[1] and "uart/long-2｜第 2 段的重點" in relay[2]
    ingests = [line for line in git_out(Path(job["worktree"]), "log", "--format=%s").splitlines() if line.startswith("ingest: raw/long.md")]
    assert len(ingests) == 1, "一份來源只 commit 一次"


# ---- 查看知識庫裡入庫過哪些來源 ----

def test_source_list_shows_merged_sources_with_their_pages_and_original_files(lab, tmp_path):
    from deska import sourcelist

    kb_root, _, make = lab
    folder = docs_folder(tmp_path)
    manager, _, _ = make(folder_model, parallel_per_kb=3)
    assert sourcelist.of_target(str(kb_root))["count"] == 0

    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert sourcelist.of_target(str(kb_root))["count"] == 0, "還沒合併的不算"
    assert manager.merge(job["id"])[0]

    listed = sourcelist.of_target(str(kb_root))
    assert listed["ok"] and (listed["kb"], listed["count"], listed["pages"]) == ("lab", 4, 4) and listed["last"] == time.strftime("%Y-%m-%d")
    by_path = {item["path"]: item for item in listed["sources"]}
    assert sorted(by_path) == ["docs/a.md", "docs/b.md", "docs/d.md", "docs/e.md"]
    assert by_path["docs/a.md"]["pages"] == ["uart/a"] and by_path["docs/a.md"]["times"] == 1
    assert by_path["docs/a.md"]["origin"] == str(folder / "a.md"), "原始檔的位置在合併時記下來"

    # 更新一份再入庫：次數加一
    (folder / "d.md").write_text("# d\n\n## 1. 鮑率\n\nd 的鮑率改由 BRR 暫存器設定。\n", encoding="utf-8")
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert manager.merge(job["id"])[0]
    assert {item["path"]: item["times"] for item in sourcelist.of_target(str(kb_root))["sources"]}["docs/d.md"] == 2
    assert sourcelist.of_target(str(tmp_path / "nowhere")) == {"ok": False, "error": "找不到這個知識庫"}


# ---- 模型沒寫完就停：分辨原因 ----

def test_output_cut_off_while_thinking_is_recognised_and_the_model_is_told_to_write_shorter(lab):
    """思考太久、還沒呼叫工具就被輸出上限截斷：不是「模型說做完了」。交回去時要它縮短輸出；仍然失敗時把原因講清楚。"""
    kb_root, source, make = lab
    told: list[str] = []

    def model(body, index):
        task, users = first_user_text(body), _user_texts(body)
        if not is_author(task):
            return good_model(body, index)
        if len(users) > 1 and users[-1] not in told:
            told.append(users[-1])
        # 思考的字數是邊收邊數的即時片段，不會重播；真的模型要幾秒才吐第一個字，這裡也慢一點，等殼層接上事件串流。
        return {"reasoning": "這份文件很長，我先想想要怎麼寫……", "finish": "length", "delay": 0.5}

    manager, fake, _ = make(model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert len(told) == 1 and told[0].startswith("這份來源還沒有完成：你上一步的輸出太長，被輸出長度上限截斷了") and "一次呼叫只寫一頁" in told[0]
    error = job["sources"][0]["error"]
    assert job["state"] == STATE_FAILED and "輸出被輸出長度上限截斷了" in error and "最大輸出長度" in error and "思考 1" in error, error


def test_tool_call_cut_off_by_the_length_limit_tells_the_model_the_real_reason(lab):
    """寫頁面寫到一半被截斷：回給模型的是「被截斷，請縮短」，不是「參數格式錯誤」。模型縮短後就能完成。"""
    kb_root, source, make = lab

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if not is_author(task):
            return good_model(body, index)
        if done == 0:
            return {"cut_call": {"name": "write_page", "arguments_text": '{"path": "wiki/uart/baud.md", "content": "---\\ntitle: 鮑率'}, "finish": "length"}
        script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/baud.md", "content": PAGE.format(stem="baud")}}]},
                  {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]}, {"text": "新增 uart/baud，成功。"}]
        return script[min(done - 1, len(script) - 1)]

    manager, fake, _ = make(model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and job["sources"][0]["ok"], job
    replies = [str(m["content"]) for r in fake.requests for m in r["body"]["messages"] if m["role"] == "tool"]
    assert any("達到長度上限被截斷了" in reply and "縮短後再呼叫一次" in reply for reply in replies) and not any("工具參數格式錯誤" in reply for reply in replies)


def test_model_that_stops_without_writing_is_told_to_use_the_tool(lab):
    kb_root, source, make = lab

    def model(body, index):
        task, users, done = first_user_text(body), _user_texts(body), tool_results(body)
        if not is_author(task):
            return good_model(body, index)
        if len(users) == 1:
            return {"text": "整理好了。"}
        assert users[-1].startswith("這份來源還沒有完成：wiki/ 裡沒有任何變更") and "寫在回覆文字裡不會被存下來" in users[-1]
        return good_model(body, index)

    manager, fake, _ = make(model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and job["sources"][0]["ok"], job


# ---- 把一份來源從知識庫移除 ----

BOTH_PAGE = """---
title: 兩份來源的鮑率
type: concept
summary: 兩份來源對鮑率的說明
keywords: [鮑率, 比較]
aliases: []
sources:
  - raw/alpha.md#1. 鮑率
  - raw/beta.md#1. 鮑率
---

## 內容

alpha 說鮑率由 BAUD 暫存器設定。beta 說位址是 0x0C。

## 相關頁面

- [[uart/alpha]]
- 另見 [[uart/alpha|alpha 的說明]] 與 [[uart/beta]]

## 來源

- raw/alpha.md#1. 鮑率
- raw/beta.md#1. 鮑率
"""


def pair_model(body, index):
    """和 good_model 一樣，但來源在子資料夾裡：頁面代號只用檔名。"""
    task, done = first_user_text(body), tool_results(body)
    if not is_author(task):
        return good_model(body, index)
    stem = task.split("`raw/")[1].split(".md`")[0]
    script = [
        {"tool_calls": [{"name": "write_page", "arguments": {"path": f"wiki/uart/{stem.split('/')[-1]}.md", "content": PAGE.format(stem=stem)}}]},
        {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]},
        {"text": "成功。"},
    ]
    return script[min(done, len(script) - 1)]


def seeded_two_sources(lab, tmp_path, responder=pair_model):
    """知識庫裡有 alpha、beta 兩份來源各一頁，另有一頁 both 兩份都引用並連到它們。"""
    kb_root, _, make = lab
    folder = tmp_path / "pair"
    folder.mkdir()
    for name in ("alpha", "beta"):
        (folder / f"{name}.md").write_text(f"# {name}\n\n## 1. 鮑率\n\n{name}：鮑率由 BAUD 暫存器設定，位址 0x0C。\n", encoding="utf-8")
    manager, fake, _ = make(responder)
    job = wait_for(manager, manager.submit([str(folder)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY and all(item["ok"] for item in job["sources"]), job
    assert manager.merge(job["id"])[0]
    (kb_root / "wiki" / "uart" / "both.md").write_text(BOTH_PAGE.replace("raw/alpha.md", "raw/pair/alpha.md").replace("raw/beta.md", "raw/pair/beta.md"), encoding="utf-8")
    done = subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "--kb", str(kb_root), "commit", "加一頁比較"], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    return kb_root, manager, fake


def test_removal_helpers_sort_pages_and_drop_links(lab, tmp_path):
    from deska import removal

    kb_root, _, _ = seeded_two_sources(lab, tmp_path)
    assert removal.ref_path("raw/pair/alpha.md#1. 鮑率") == "raw/pair/alpha.md" and removal.ref_path("raw/drv.c:L2-L9") == "raw/drv.c"
    assert removal.known(str(kb_root), "raw/pair/alpha.md") and not removal.known(str(kb_root), "raw/pair/nope.md")
    assert removal.citing(str(kb_root), "raw/pair/alpha.md") == (["uart/alpha"], ["uart/both"])
    gone = removal.delete_pages(str(kb_root), ["uart/alpha"])
    assert list(gone) == ["uart/alpha"] and gone["uart/alpha"]
    assert removal.unlink(str(kb_root), gone) == ["uart/both"]
    text = (kb_root / "wiki" / "uart" / "both.md").read_text(encoding="utf-8")
    assert "[[uart/alpha" not in text and "- 另見 alpha 的說明 與 [[uart/beta]]" in text and "\n- \n" not in text


def test_removing_a_source_deletes_its_pages_and_has_the_model_trim_shared_ones(lab, tmp_path):
    """移除一份來源：只引用它的頁面由程式刪；還引用其他來源的頁面交給模型拿掉它的內容；等使用者確認後合併。"""
    asked: list[str] = []

    def model(body, index):
        task = first_user_text(body)
        if not task.startswith("使用者要把來源 `raw/pair/alpha.md` 從知識庫移除"):
            return pair_model(body, index)
        if tool_results(body) == 0:
            asked.append(task)
            page = next(m for m in task.split("== 頁面 wiki/uart/both.md ==\n")[1:])
            fixed = BOTH_PAGE.replace("  - raw/alpha.md#1. 鮑率\n", "").replace("- raw/alpha.md#1. 鮑率\n", "").replace("raw/beta.md", "raw/pair/beta.md") \
                .replace("alpha 說鮑率由 BAUD 暫存器設定。", "")
            assert "raw/pair/alpha.md" in page
            return {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/both.md", "content": fixed}}]}
        return {"text": "拿掉了 alpha 的那一句與引用。"}

    kb_root, manager, fake = seeded_two_sources(lab, tmp_path, model)
    both = kb_root / "wiki" / "uart" / "both.md"

    job = wait_for(manager, manager.submit_removal(str(kb_root), "pair/alpha.md").id)
    assert job["state"] == STATE_READY and not job["auto_merge"], (job["error"], job["sources"])
    result = job["sources"][-1]
    assert result["ok"] and result["kind"] == "remove" and result["pages_deleted"] == ["uart/alpha"] and result["pages_modified"] == ["uart/both"], result
    assert len(asked) == 1 and "指到的原文（出自要移除的來源）" in asked[0]
    assert (kb_root / "raw" / "pair" / "alpha.md").exists(), "合併前知識庫不動"

    assert manager.merge(job["id"])[0]
    assert not (kb_root / "raw" / "pair" / "alpha.md").exists() and (kb_root / "raw" / "pair" / "beta.md").exists()
    assert not (kb_root / "wiki" / "uart" / "alpha.md").exists()
    text = both.read_text(encoding="utf-8")
    assert "raw/pair/alpha.md" not in text and "[[uart/alpha" not in text and "[[uart/beta]]" in text
    provenance = json.loads((kb_root / ".kb" / "provenance.json").read_text(encoding="utf-8"))["sources"]
    assert "raw/pair/alpha.md" not in provenance and "raw/pair/beta.md" in provenance
    with pytest.raises(IngestError):
        manager.submit_removal(str(kb_root), "pair/alpha.md")


def test_removing_a_source_nobody_else_cites_needs_no_model_and_merges_itself(lab, tmp_path):
    """只有程式刪頁、沒有交給模型改的移除：做完直接可以合併（auto_merge），過程中不找模型。"""
    kb_root, manager, fake = seeded_two_sources(lab, tmp_path)
    (kb_root / "wiki" / "uart" / "both.md").unlink()
    assert subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "--kb", str(kb_root), "commit", "拿掉比較頁"], capture_output=True).returncode == 0
    before = len(fake.requests)
    job = wait_for(manager, manager.submit_removal(str(kb_root), "raw/pair/beta.md").id)
    assert job["state"] == STATE_READY and job["auto_merge"], (job["error"], job["sources"])
    assert len(fake.requests) == before, "不需要模型"
    assert job["sources"][-1]["pages_deleted"] == ["uart/beta"]
    assert manager.merge(job["id"])[0]
    assert not (kb_root / "raw" / "pair" / "beta.md").exists() and (kb_root / "wiki" / "uart" / "alpha.md").exists()


def test_removing_a_source_through_the_shell_asks_for_the_file_name_and_merges_by_itself(lab):
    """從殼層走一遍：加入一份 → 看影響範圍 → 檔名輸入不對被擋下 → 輸入正確 → 不需要模型，做完自己合併。"""
    from test_shellcore import FakeUi, wait_until
    from deska.bridge import Api
    from deska.shellcore import ShellCore

    kb_root, source, _ = lab
    fake = FakeOpenAI(good_model)
    core = ShellCore(FakeUi())
    api = Api(core)
    try:
        assert api.save_settings({"model": {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key"}})["ok"]
        core.open_add([str(source)])
        core._add_arrived_at = 0.0
        assert api.add_submit(str(kb_root), "fast")["ok"]
        wait_until(lambda: core.ingest.ready_count() == 1, seconds=60)
        first = api.add_state()["jobs"][0]
        assert api.ingest_action("merge", first["id"])["ok"] and api.ingest_action("dismiss", first["id"])["ok"]

        listed = api.kb_sources(str(kb_root))
        assert listed["removable"] and listed["removing"] == [] and [item["path"] for item in listed["sources"]] == ["baud.md"]
        info = api.source_remove_info(str(kb_root), "baud.md")
        assert info == {"ok": True, "name": "baud.md", "confirm": "baud.md", "title": "實驗知識庫", "sole": ["uart/baud"], "shared": []}
        refused = api.source_remove(str(kb_root), "baud.md", "baud")
        assert not refused["ok"] and "輸入的檔名不對" in refused["message"] and api.add_state()["jobs"] == []
        asked = len(fake.requests)
        assert api.source_remove(str(kb_root), "baud.md", " baud.md ")["ok"]
        wait_until(lambda: [job["state"] for job in api.add_state()["jobs"]] == ["merged"], seconds=60)
        assert len(fake.requests) == asked, "只有程式刪頁，不找模型"
        assert not (kb_root / "raw" / "baud.md").exists() and not (kb_root / "wiki" / "uart" / "baud.md").exists()
        assert api.kb_sources(str(kb_root))["sources"] == []
        assert not api.source_remove_info(str(kb_root), "baud.md")["ok"]
    finally:
        core.shutdown()
        fake.close()


# ---- 合併共享位置的變更 ----

def kb_run(root, *args):
    done = subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "--kb", str(root), *args], capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def baud_page(body: str) -> str:
    return PAGE.format(stem="baud").replace("鮑率由 BAUD 暫存器設定，位址 0x0C。\n\n## 相關頁面", body + "\n\n## 相關頁面")


def merge_model(body, index):
    """合併同一頁：第一次把兩邊的內容都留下；使用者給了指示（重新合併）就照指示只留共享位置的說法。"""
    task, done = first_user_text(body), tool_results(body)
    if "被兩個人各自修改過" not in task:
        return good_model(body, index)
    content = baud_page("乙的時序說明。" if "使用者對這一頁的要求" in task else "甲的腳位表。\n\n乙的時序說明。")
    script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/baud.md", "content": content}}]},
              {"text": "保留了本機的腳位表與共享位置的時序說明，沒有互相矛盾的地方。"}]
    return script[min(done, len(script) - 1)]


def diverged(lab, tmp_path, responder=merge_model):
    """甲（kb_root）和乙（other）共用一個知識庫，兩邊都改了 uart/baud，乙另外加了一頁並推送了。"""
    kb_root, source, make = lab
    manager, fake, _ = make(responder)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    assert manager.merge(job["id"])[0]
    remote, other = tmp_path / "share" / "lab.git", tmp_path / "other"
    key = re.search(r"^維護金鑰：(\S+)$", kb_run(kb_root, "share", str(remote)), re.MULTILINE).group(1)
    subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "clone", str(remote), str(other)], check=True, capture_output=True)
    for name, value in (("user.name", "Other"), ("user.email", "other@example.invalid")):
        subprocess.run(["git", "-C", str(other), "config", name, value], check=True)
    kb_run(other, "unlock", key)
    (other / "wiki" / "uart" / "baud.md").write_text(baud_page("乙的時序說明。"), encoding="utf-8")
    (other / "wiki" / "uart" / "parity.md").write_text(PAGE.format(stem="baud").replace("鮑率設定", "同位檢查"), encoding="utf-8")
    kb_run(other, "commit", "乙補時序、加同位檢查")
    kb_run(other, "push")
    (kb_root / "wiki" / "uart" / "baud.md").write_text(baud_page("甲的腳位表。"), encoding="utf-8")
    kb_run(kb_root, "commit", "甲加腳位表")
    return kb_root, other, manager, fake


def test_merge_shared_changes_lets_the_model_combine_pages_and_the_user_adjust(lab, tmp_path):
    kb_root, other, manager, fake = diverged(lab, tmp_path)
    before = head(kb_root)
    # 這時候加檔案：開始前發現兩邊各自有新的變更，停下來說明
    blocked = wait_for(manager, manager.submit([str(tmp_path / "in" / "baud.md")], str(kb_root), "fast").id)
    assert blocked["state"] == STATE_FAILED and "各自有新的變更" in blocked["error"], blocked
    assert manager.discard(blocked["id"])[0]

    job = wait_for(manager, manager.submit_merge(str(kb_root)).id)
    assert job["state"] == STATE_READY and job["merge"], job
    assert (job["merge_info"]["mine"], job["merge_info"]["theirs"], job["merge_info"]["adoptedPages"]) == (1, 1, ["uart/parity"])
    [item] = job["merge_items"]
    assert (item["id"], item["how"], item["theirsBy"]) == ("uart/baud", "merged", "Other") and "保留了本機的腳位表" in item["note"]
    assert head(kb_root) == before, "確認之前，知識庫不動"
    # 有合併在等確認時不收新的工作
    with pytest.raises(IngestError, match="還沒完成"):
        manager.submit([str(tmp_path / "in" / "baud.md")], str(kb_root), "fast")

    versions = manager.merge_versions(job["id"], "uart/baud")
    assert "甲的腳位表。\n\n乙的時序說明。" in versions["merged"] and "乙的時序說明" not in versions["mine"] and "甲的腳位表" not in versions["theirs"]

    # 整個改用共享位置的版本；再選一次同一邊沒有變化
    manager.merge_pick(job["id"], "uart/baud", "theirs")
    assert "甲的腳位表" not in manager.merge_versions(job["id"], "uart/baud")["merged"]
    with pytest.raises(IngestError, match="內容和目前的一樣"):
        manager.merge_pick(job["id"], "uart/baud", "theirs")
    # 手動修改：改壞了會還原並說明，改好了記下來
    page = Path(manager.merge_versions(job["id"], "uart/baud")["file"])
    good = page.read_text(encoding="utf-8")
    page.write_text("不是頁面的格式\n", encoding="utf-8")
    with pytest.raises(IngestError, match="檢查沒有通過，已經還原"):
        manager.merge_recheck(job["id"], "uart/baud")
    assert page.read_text(encoding="utf-8") == good
    page.write_text(good.replace("乙的時序說明。", "乙的時序說明。\n\n我手動補的一句。"), encoding="utf-8")
    manager.merge_recheck(job["id"], "uart/baud")
    assert manager.jobs()[-1]["merge_items"][0]["note"] == "你手動修改過。"

    # 照指示重新合併
    manager.merge_again(job["id"], "uart/baud", "時序以對方的為準，腳位表不要")
    job = wait_for(manager, job["id"])
    assert job["state"] == STATE_READY and "已重新合併" in job["step"], job
    assert any("時序以對方的為準" in json.dumps(body, ensure_ascii=False, default=str) for body in fake.requests)
    assert "我手動補的一句" not in manager.merge_versions(job["id"], "uart/baud")["merged"]

    ok, message = manager.merge(job["id"])
    assert ok and "已把共享位置的變更合併進" in message, message
    assert (kb_root / "wiki" / "uart" / "parity.md").exists()
    assert "乙的時序說明" in (kb_root / "wiki" / "uart" / "baud.md").read_text(encoding="utf-8")
    assert "已推送" in kb_run(kb_root, "push")
    assert "已取得" in kb_run(other, "pull")


def test_merge_without_overlap_needs_no_model_and_failed_merge_leaves_nothing(lab, tmp_path):
    kb_root, other, manager, fake = diverged(lab, tmp_path, responder=lambda body, index: lazy_model(body, index) if "被兩個人各自修改過" in first_user_text(body) else good_model(body, index))
    before = head(kb_root)
    # 模型說做完了卻沒有寫出合併後的頁面：整筆不成立，知識庫與工作區都不留東西
    job = wait_for(manager, manager.submit_merge(str(kb_root)).id)
    assert job["state"] == STATE_FAILED and "沒有寫出合併後的頁面" in job["error"], job
    assert head(kb_root) == before and git_out(kb_root, "status", "--porcelain") == ""
    assert manager.discard(job["id"])[0]

    # 甲把自己那一頁改回和分開前一樣之後，兩邊就沒有改到同一頁：不需要模型
    (kb_root / "wiki" / "uart" / "baud.md").write_text(PAGE.format(stem="baud"), encoding="utf-8")
    kb_run(kb_root, "commit", "甲改回來")
    asked = len(fake.requests)
    job = wait_for(manager, manager.submit_merge(str(kb_root)).id)
    assert job["state"] == STATE_READY and job["merge_items"] == [] and len(fake.requests) == asked, job
    assert manager.merge(job["id"])[0]
    assert "乙的時序說明" in (kb_root / "wiki" / "uart" / "baud.md").read_text(encoding="utf-8")


def test_commit_blocked_by_a_file_in_raw_is_reported_without_asking_the_model_to_fix_it(lab, monkeypatch):
    """raw/ 裡有知識庫不收的檔案時，改頁面解決不了：直接說明原因，不讓模型空轉幾輪。"""
    from deska import converter

    kb_root, source, make = lab

    def leave_binary(folder):
        (folder / "other_assets").mkdir(exist_ok=True)
        (folder / "other_assets" / "img-001.emf").write_bytes(b"\x01\x00\x00\x00emf\x00\x00")
        return []

    monkeypatch.setattr(converter, "usable_images", lambda folder: [])   # 模擬沒有先處理掉的情況
    monkeypatch.setattr(converter, "shrink_images", leave_binary)
    manager, fake, _ = make(good_model)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    item = sources_of(job)[0]
    assert job["state"] == STATE_FAILED and not item["ok"], job
    assert "沒有交給模型修正" in item["error"] and "img-001.emf" in item["error"], item["error"]
    tasks = [first_user_text(request["body"]) for request in fake.requests]
    assert all(is_author(task) for task in tasks), f"不應該另開修正的對話：{[task[:30] for task in tasks]}"


def test_precise_conversion_shows_progress_and_stops_at_once(lab, tmp_path):
    """精準轉檔在等模型看圖時：看得到進度，按停止馬上停，不用等模型。"""
    from fake_note_model import FakeOpenAI as PlainModel
    from test_units import _docx_with_picture

    kb_root, _, _ = lab
    document = _docx_with_picture(tmp_path)
    slow = PlainModel(lambda body: {"stall": 8})
    settings = apply_update(Settings(), {"model": {"base_url": slow.url, "model": "fake", "api_key": "k"}})
    nothink._remember(settings.model, nothink.NOT_NEEDED)
    manager = IngestManager(lambda: settings, lambda job: None)
    try:
        job = manager.submit([str(document)], str(kb_root), "precise")

        def shown():
            return next(item for item in manager.jobs() if item["id"] == job.id)

        pause = threading.Event()
        for _ in range(100):
            if "正在看 1 張" in shown()["activity"]:
                break
            pause.wait(0.1)
        current = shown()
        assert current["state"] == "converting" and current["step"] == "請模型看圖：共 1 張，同時看 1 張", current
        assert current["activity"].startswith("已完成 0/1 張，正在看 1 張"), current
        # 正在看的那張圖有自己的一列：看得出是哪一張、等了多久
        assert [(row["label"].split("：")[0], row["phase"], row["model_state"]) for row in current["workers"]] == [("guide.docx", "看圖中", "waiting")], current
        started = time.monotonic()
        assert manager.stop(job.id)[0]
        stopped = wait_for(manager, job.id)
        assert stopped["state"] == STATE_STOPPED and stopped["workers"] == []
        assert time.monotonic() - started < 4, "停止要立刻生效，不是等模型逾時"
    finally:
        manager.stop_all()
        threading.Thread(target=slow.close, daemon=True).start()


def test_how_many_pictures_at_once_is_chosen_when_adding_and_remembered(lab, tmp_path):
    """選精準時可以選同時請模型看幾張圖（最多 5 張），選過的會記住，下次預設就是它。"""
    from fake_note_model import FakeOpenAI as PlainModel
    from test_shellcore import FakeUi
    from test_units import _docx_with_picture

    from deska import paths
    from deska import settings as settings_module
    from deska.bridge import Api
    from deska.shellcore import ShellCore

    kb_root, _, _ = lab
    document = _docx_with_picture(tmp_path)
    slow = PlainModel(lambda body: {"stall": 8})
    core = ShellCore(FakeUi())
    api = Api(core)
    try:
        assert api.save_settings({"model": {"base_url": slow.url, "model": "fake", "api_key": "k"}})["ok"]
        core.open_add([str(document)])
        core._add_arrived_at = 0.0
        assert api.add_state()["precise"] == {"available": True, "reason": "", "parallel": 3, "parallelMax": 5}
        assert api.add_submit(str(kb_root), "precise", False, False, 9)["ok"]
        job = api.add_state()["jobs"][0]
        assert job["vision_parallel"] == 5
        assert api.add_state()["precise"]["parallel"] == 5
        assert settings_module.load(paths.settings_file()).model.vision_parallel == 5
        # 設定頁儲存別的東西不會把它蓋掉
        assert api.save_settings({"window": {}})["ok"] and api.add_state()["precise"]["parallel"] == 5
    finally:
        core.ingest.stop_all()
        core.shutdown()
        threading.Thread(target=slow.close, daemon=True).start()


def test_source_the_model_could_not_get_past_the_check_can_be_finished_by_hand(lab, tmp_path):
    """模型修了幾次都沒通過檢查：它寫的頁面有留著，可以手動處理——頁面放回工作區，自己改，再跑同一個檢查；通過才算完成，然後照常合併。"""
    kb_root, source, make = lab
    other = note(tmp_path, "beta")

    def stubborn(body, index):
        task = first_user_text(body)
        if (not is_author(task) and "kb ingest commit 沒有通過" not in task) or task.split("`raw/")[1].split(".md`")[0] != "baud":
            return good_model(body, index)
        # baud 這一份：永遠少一個段落，也不 commit
        bad = PAGE.format(stem="baud").replace("## 相關頁面", "## 相關")
        return {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/baud.md", "content": bad}}]} if tool_results(body) == 0 else {"text": "做完了。"}

    manager, _, _ = make(stubborn)
    job = wait_for(manager, manager.submit([str(source), str(other)], str(kb_root), "fast").id)
    assert job["state"] == STATE_READY, job
    failed = next(item for item in sources_of(job) if item["name"] == "baud.md")
    assert not failed["ok"] and failed["rescue"] and "相關頁面" in failed["error"], failed
    assert not next(item for item in sources_of(job) if item["name"] == "beta.md")["rescue"]

    # 開始手動處理：模型寫的那一頁回到工作區，畫面拿得到資料夾與擋下的原因
    ok, message = manager.rescue_start(job["id"], "baud.md")
    assert ok, message
    rescue = wait_for(manager, job["id"])["rescue"]
    page = Path(rescue["folder"]) / "uart" / "baud.md"
    assert rescue["name"] == "baud.md" and rescue["pages"] == ["wiki/uart/baud.md"] and "相關頁面" in rescue["error"]
    assert "## 相關\n" in page.read_text(encoding="utf-8")
    # 處理期間不能合併、重試，這個知識庫也不收新的工作
    assert manager.merge(job["id"]) == (False, ingest._RESCUE_FIRST) and manager.resume(job["id"])[0] is False
    assert manager.retry_source(job["id"], "baud.md")[0] is False
    with pytest.raises(IngestError, match="正在手動處理"):
        manager.submit([str(other)], str(kb_root), "fast")

    # 還沒改就提交：一樣被擋，原因更新在畫面上，沒有偷偷放行
    ok, message = manager.rescue_commit(job["id"])
    assert not ok and "還沒有通過" in message
    assert "相關頁面" in wait_for(manager, job["id"])["rescue"]["error"]

    # 先不處理：改到一半的內容留著，下次接著改
    page.write_text(page.read_text(encoding="utf-8").replace("位址 0x0C", "位址 0x0C（改到一半）"), encoding="utf-8")
    assert manager.rescue_cancel(job["id"])[0]
    assert wait_for(manager, job["id"])["rescue"] == {} and not page.exists()
    assert manager.rescue_start(job["id"], "baud.md")[0]
    assert "改到一半" in page.read_text(encoding="utf-8")

    # 改好再提交：通過，這份來源算完成，可以合併
    page.write_text(page.read_text(encoding="utf-8").replace("## 相關\n", "## 相關頁面\n"), encoding="utf-8")
    ok, message = manager.rescue_commit(job["id"])
    assert ok and "檢查通過" in message, message
    done = wait_for(manager, job["id"])
    fixed = next(item for item in sources_of(done) if item["name"] == "baud.md")
    assert done["rescue"] == {} and done["state"] == STATE_READY and "完成 2 份，等你確認是否合併" in done["step"]
    assert fixed["ok"] and not fixed["rescue"] and fixed["pages_added"] == ["uart/baud"] and "手動處理" in fixed["author_report"], fixed
    assert manager.merge(job["id"])[0]
    assert "改到一半" in (kb_root / "wiki" / "uart" / "baud.md").read_text(encoding="utf-8")
    assert subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "--kb", str(kb_root), "lint"], capture_output=True).returncode == 0


def test_only_failed_source_can_be_finished_by_hand_too(lab):
    """整筆只有一份而且沒成功（狀態是「沒有完成」、工作區已經清掉）：手動處理時重新準備工作區，提交後變成等待合併。"""
    kb_root, source, make = lab

    def stubborn(body, index):
        bad = PAGE.format(stem="baud").replace("## 相關頁面", "## 相關")
        return {"tool_calls": [{"name": "write_page", "arguments": {"path": "wiki/uart/baud.md", "content": bad}}]} if tool_results(body) == 0 else {"text": "做完了。"}

    manager, _, _ = make(stubborn)
    job = wait_for(manager, manager.submit([str(source)], str(kb_root), "fast").id)
    assert job["state"] == STATE_FAILED and job["sources"][0]["rescue"], job
    ok, message = manager.rescue_start(job["id"], "baud.md")
    assert ok, message
    page = Path(wait_for(manager, job["id"])["rescue"]["folder"]) / "uart" / "baud.md"
    page.write_text(page.read_text(encoding="utf-8").replace("## 相關\n", "## 相關頁面\n"), encoding="utf-8")
    ok, message = manager.rescue_commit(job["id"])
    assert ok, message
    assert wait_for(manager, job["id"])["state"] == STATE_READY
    assert manager.merge(job["id"])[0] and (kb_root / "wiki" / "uart" / "baud.md").exists()
