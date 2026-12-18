"""建立知識庫、取回共享知識庫的可編輯複本、尚未推送的提醒。用真的 kb 與 git。"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import llm_wiki_dir

from deska import ingest, kbmanager, paths

WIKI = llm_wiki_dir()
pytestmark = pytest.mark.skipif(not shutil.which("node") or not shutil.which("git") or WIKI is None, reason="需要 node、git 與 DESKA_LLM_WIKI")


@pytest.fixture(autouse=True)
def isolated_git_config(tmp_path, monkeypatch):
    """測試會寫 git 的全域設定，所以換成暫存的設定檔，不碰到真正的使用者設定。"""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("DESKA_KB_HOME", str(tmp_path / "home" / "知識庫"))
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)


def form(**changes):
    base = dict(folder="", name="uart-notes", title="UART 筆記", description="測試用的知識庫", owner="me", category="driver", confidentiality="internal")
    base.update(changes)
    return base


def test_create_requires_git_identity_then_creates_and_mounts(tmp_path):
    assert kbmanager.git_identity() == {"name": "", "email": ""}
    blocked = kbmanager.create(**form())
    assert not blocked.ok and "git 還沒設定" in blocked.message
    assert "@" in kbmanager.set_git_identity("Sam", "not-an-email")
    assert kbmanager.set_git_identity("Sam", "sam@example.invalid") == ""

    made = kbmanager.create(**form())
    assert made.ok, made.message
    root = Path(made.message)
    assert root == paths.knowledge_home() / "uart-notes", "沒指定資料夾時放在使用者的知識庫資料夾"
    assert (root / "kb.json").exists() and (root / ".git").exists()
    listed, _ = kbmanager.list_knowledge_bases()
    assert [(kb.name, kb.title, kb.enabled) for kb in listed] == [("uart-notes", "UART 筆記", True)]
    assert ingest.targets()[0]["writable"] is True, "建立後可以直接入庫"
    assert kbmanager.unpushed(str(root)) is None, "沒有共享位置的知識庫不提醒推送"


@pytest.mark.parametrize("changes, expected", [
    (dict(name="Bad_Name"), "小寫英數"),
    (dict(category="驅動"), "小寫英數"),
    (dict(title="  "), "還沒填：名稱"),
    (dict(confidentiality="secret"), "機密等級"),
])
def test_create_explains_bad_input(changes, expected):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    result = kbmanager.create(**form(**changes))
    assert not result.ok and expected in result.message


def test_create_refuses_non_empty_folder(tmp_path):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "file.txt").write_text("x", encoding="utf-8")
    result = kbmanager.create(**form(folder=str(busy)))
    assert not result.ok and "不是空的" in result.message


def test_clone_shared_swaps_mount_and_reports_unpushed(tmp_path):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    maintainer = Path(kbmanager.create(**form(folder=str(tmp_path / "maintainer"))).message)
    node, kb_cli = shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js")
    remote = tmp_path / "share" / "uart-notes.git"
    remote.parent.mkdir()
    shared = subprocess.run([node, kb_cli, "--kb", str(maintainer), "share", str(remote)], capture_output=True, text=True)
    assert shared.returncode == 0, shared.stdout + shared.stderr
    assert kbmanager.remove(str(maintainer)).ok

    # 使用者原本只掛載共享位置（唯讀）
    assert kbmanager.add(str(remote)).ok
    before, _ = kbmanager.list_knowledge_bases()
    assert [(kb.kind, kb.name) for kb in before] == [("shared", "uart-notes")]
    assert ingest.targets()[0]["writable"] is False

    copy = tmp_path / "home" / "知識庫" / "uart-notes"
    result = kbmanager.clone_shared(before[0].target, str(copy))
    assert result.ok, result.message
    after, _ = kbmanager.list_knowledge_bases()
    assert [(kb.kind, kb.target) for kb in after] == [("local", str(copy))], "掛載換成本機複本，共享的那筆拿掉"
    # 共享位置有維護金鑰：剛取回的複本還沒解鎖，不能加內容
    locked = ingest.targets()[0]
    assert locked["writable"] is False and "維護金鑰" in locked["reason"]
    key = re.search(r"^維護金鑰：(\S+)$", shared.stdout, re.MULTILINE).group(1)
    assert kbmanager.unlock(str(copy), key).ok
    assert ingest.targets()[0]["writable"] is True
    assert kbmanager.unpushed(str(copy)) is None, "剛取回時沒有未推送的變更"

    (copy / "SCHEMA.md").write_text("補上分類方式\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(copy), "commit", "-qam", "補 SCHEMA"], check=True)
    pending = kbmanager.unpushed(str(copy))
    assert pending["count"] == 1 and pending["path"] == str(copy)
    assert pending["commands"][0].startswith("cd ") and str(copy) in pending["commands"][0]
    assert pending["commands"][1].endswith('kb.js" push') and "node" in pending["commands"][1]

    # 使用者照提示自己推送後，提醒消失
    pushed = subprocess.run([node, kb_cli, "--kb", str(copy), "push"], capture_output=True, text=True)
    assert pushed.returncode == 0, pushed.stdout + pushed.stderr
    assert kbmanager.unpushed(str(copy)) is None


def test_clone_failure_keeps_the_shared_mount(tmp_path):
    result = kbmanager.clone_shared(str(tmp_path / "nope.git"), str(tmp_path / "copy"))
    assert not result.ok and "無法從" in result.message
    assert not (tmp_path / "copy").exists() or not any((tmp_path / "copy").iterdir())


def test_delete_requires_typed_name_and_moves_folder_to_trash(tmp_path):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    root = Path(kbmanager.create(**form()).message)
    (root / "wiki" / "uart").mkdir(parents=True)
    (root / "wiki" / "uart" / "a.md").write_text("x", encoding="utf-8")
    (root / "raw" / "spec.md").write_text("x", encoding="utf-8")

    info = kbmanager.delete_info(str(root))
    assert (info["ok"], info["name"], info["path"], info["pages"], info["sources"], info["unpushed"]) == (True, "uart-notes", str(root), 1, 1, None)

    for wrong in ("", "uart", "UART-NOTES", "uart-notes2"):
        refused = kbmanager.delete(str(root), wrong)
        assert not refused.ok and "uart-notes" in refused.message
        assert root.exists() and kbmanager.find_local(str(root)) is not None, "代號不對時什麼都不能動"

    done = kbmanager.delete(str(root), " uart-notes ")
    assert done.ok, done.message
    assert not root.exists()
    assert kbmanager.list_knowledge_bases() == ([], "")
    trashed = list((paths.data_dir() / "trash").iterdir())
    assert len(trashed) == 1 and (trashed[0] / "kb.json").exists(), "資料夾是移走而不是直接消失，誤刪還救得回來"


def test_delete_only_accepts_mounted_local_knowledge_bases(tmp_path):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    stray = tmp_path / "stray"
    (stray / "sub").mkdir(parents=True)
    (stray / "kb.json").write_text("{}", encoding="utf-8")
    assert not kbmanager.delete(str(stray), "anything").ok, "不在清單裡的資料夾不能刪"
    assert not kbmanager.delete(str(Path.home()), "x").ok
    assert not kbmanager.delete_info(str(stray))["ok"]
    assert stray.exists()


def test_shell_blocks_delete_while_ingest_is_pending_and_restarts_service(tmp_path, monkeypatch):
    from test_shellcore import FakeUi

    from deska.bridge import Api
    from deska.ingest import Job, STATE_READY
    from deska.shellcore import ShellCore

    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    root = Path(kbmanager.create(**form()).message)
    core = ShellCore(FakeUi())
    api = Api(core)
    try:
        core.ingest._jobs["j1"] = Job(id="j1", kb_name="uart-notes", kb_title="UART 筆記", kb_root=str(root), inputs=[], mode="fast", state=STATE_READY)
        info = api.kb_delete_info(str(root))
        assert info["ok"] and "整理中或等待確認" in info["blocked"]
        blocked = api.kb_delete(str(root), "uart-notes")
        assert not blocked["ok"] and root.exists()

        core.ingest._jobs.clear()
        assert api.kb_delete_info(str(root))["blocked"] == ""
        assert not api.kb_delete(str(root), "wrong")["ok"] and root.exists()
        done = api.kb_delete(str(root), "uart-notes")
        assert done["ok"] and "已刪除" in done["message"], done
        assert not root.exists() and api.kb_list() == {"ok": True, "knowledgeBases": []}
    finally:
        core.shutdown()


# ---- 共享：分享、解鎖、推送、更新 ----

def commit(root: Path, name: str) -> None:
    (root / "SCHEMA.md").write_text(f"{name}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "commit", "-qam", name], check=True)


def test_share_gives_a_key_and_others_need_it_to_edit(tmp_path):
    from test_shellcore import FakeUi

    from deska.bridge import Api
    from deska.ingest import Job, STATE_READY
    from deska.shellcore import ShellCore

    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    mine = Path(kbmanager.create(**form(folder=str(tmp_path / "mine"))).message)
    share = tmp_path / "share"
    share.mkdir()
    core = ShellCore(FakeUi())
    api = Api(core)
    try:
        listed = api.kb_list()["knowledgeBases"][0]
        assert listed["link"] is None, "還沒分享：沒有連結"
        assert not api.kb_share(str(mine), "")["ok"]

        shared = api.kb_share(str(mine), str(share))
        remote = share / "uart-notes.git"
        assert shared["ok"] and shared["path"] == str(remote) and re.fullmatch(r"[A-Z2-9]{4}(-[A-Z2-9]{4}){3}", shared["key"]), shared
        key = shared["key"]
        link = api.kb_list()["knowledgeBases"][0]["link"]
        assert (link["origin"], link["ahead"], link["behind"], link["key"]) == (str(remote), 0, 0, "unlocked")
        again = api.kb_share(str(mine), str(share))
        assert not again["ok"] and "已經設定共享位置" in again["message"]

        # 另一個人：先只掛載共享位置（唯讀），鎖著
        assert kbmanager.remove(str(mine)).ok
        assert kbmanager.add(str(remote)).ok
        entry = api.kb_list()["knowledgeBases"][0]
        assert entry["kind"] == "shared" and entry["keyed"] is True and entry["link"] is None
        copy = tmp_path / "home" / "知識庫" / "uart-notes"
        wrong = api.kb_unlock(str(remote), "AAAA-AAAA-AAAA-AAAA", str(copy))
        assert not wrong["ok"] and "維護金鑰不對" in wrong["message"] and not copy.exists(), "金鑰不對：不取回複本"
        opened = api.kb_unlock(str(remote), key.lower(), str(copy))
        assert opened["ok"] and "已取回可編輯的複本" in opened["message"], opened
        entry = api.kb_list()["knowledgeBases"][0]
        assert entry["kind"] == "local" and entry["link"]["key"] == "unlocked"
        assert ingest.targets()[0]["writable"] is True

        # 他加了內容：顯示尚未推送，推送後歸零
        commit(copy, "乙的修改")
        assert api.kb_list()["knowledgeBases"][0]["link"]["ahead"] == 1
        pushed = api.kb_push(str(copy))
        assert pushed["ok"] and "已推送 1 筆變更" in pushed["message"], pushed
        assert api.kb_list()["knowledgeBases"][0]["link"]["ahead"] == 0

        # 原本分享的人（代號相同不能同時掛載，以下直接用資料夾操作）：檢查會發現共享位置有新變更；有等確認的工作時不能更新
        seen = kbmanager.check_remote(str(mine))
        assert (seen["behind"], seen["ahead"], seen["reachable"], seen["key"]) == (1, 0, True, "unlocked")
        assert kbmanager.link_state(str(mine))["behind"] == 1, "連過一次之後，離線也知道有新變更"
        core.ingest._jobs["j1"] = Job(id="j1", kb_name="uart-notes", kb_title="UART 筆記", kb_root=str(mine), inputs=[], mode="fast", state=STATE_READY)
        blocked = api.kb_pull(str(mine))
        assert not blocked["ok"] and "整理中或等待確認" in blocked["message"]
        core.ingest._jobs.clear()
        pulled = api.kb_pull(str(mine))
        assert pulled["ok"] and "已取得 1 筆新變更" in pulled["message"], pulled
        assert (mine / "SCHEMA.md").read_text(encoding="utf-8") == "乙的修改\n"

        # 換金鑰：乙的解鎖失效，不能推送也不能加內容，輸入新的才行
        renewed = api.kb_key_new(str(mine))
        assert renewed["ok"] and renewed["key"] != key
        commit(copy, "乙又改了")
        refused = api.kb_push(str(copy))
        assert not refused["ok"] and "要有維護金鑰才能推送" in refused["message"]
        entry = api.kb_list()["knowledgeBases"][0]
        assert entry["link"]["key"] == "locked"
        target = ingest.targets()[0]
        assert target["writable"] is False and "鎖的圖示" in target["reason"]
        assert not api.kb_unlock(str(copy), key)["ok"]
        assert api.kb_unlock(str(copy), renewed["key"])["ok"]
        assert api.kb_push(str(copy))["ok"]
    finally:
        core.shutdown()


def test_ingest_pulls_shared_changes_before_starting(tmp_path):
    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    mine = Path(kbmanager.create(**form(folder=str(tmp_path / "mine"))).message)
    result, key = kbmanager.share(str(mine), str(tmp_path / "share"))
    assert result.ok and key
    other = tmp_path / "other"
    node, kb_cli = shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js")
    subprocess.run([node, kb_cli, "clone", result.message, str(other)], check=True, capture_output=True)
    assert kbmanager.unlock(str(other), key).ok
    commit(other, "乙的修改")
    assert kbmanager.push(str(other)).ok

    manager = ingest.IngestManager(lambda: None, lambda job: None)
    job = ingest.Job(id="j1", kb_name="uart-notes", kb_title="UART 筆記", kb_root=str(mine), inputs=[], mode="fast")
    manager._sync_before_work(job)
    assert (mine / "SCHEMA.md").read_text(encoding="utf-8") == "乙的修改\n", "開始前先取得共享位置的新變更"
    assert "先取得了共享位置的 1 筆新變更" in job.messages[-1]

    # 兩邊各自有新的變更：不開始，說明要先合併
    commit(other, "乙再改")
    assert kbmanager.push(str(other)).ok
    commit(mine, "甲也改了")
    with pytest.raises(ingest.IngestError, match="各自有新的變更"):
        manager._sync_before_work(job)


def test_update_with_changes_on_both_sides_opens_a_merge_job(tmp_path):
    import time

    from test_shellcore import FakeUi

    from deska.bridge import Api
    from deska.shellcore import WINDOW_ADD, ShellCore

    kbmanager.set_git_identity("Sam", "sam@example.invalid")
    mine = Path(kbmanager.create(**form(folder=str(tmp_path / "mine"))).message)
    result, key = kbmanager.share(str(mine), str(tmp_path / "share"))
    assert result.ok
    other = tmp_path / "other"
    subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "clone", result.message, str(other)], check=True, capture_output=True)
    assert kbmanager.unlock(str(other), key).ok
    commit(other, "乙的修改")
    assert kbmanager.push(str(other)).ok
    (mine / "notes.txt").write_text("甲的筆記\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(mine), "add", "notes.txt"], check=True)
    subprocess.run(["git", "-C", str(mine), "commit", "-qm", "甲的筆記"], check=True)

    ui = FakeUi()
    core = ShellCore(ui)
    api = Api(core)
    try:
        started = api.kb_pull(str(mine))
        assert started["ok"] and started["merging"] and "已開始合併" in started["message"], started
        assert WINDOW_ADD in ui.visible, "合併在整理進度視窗裡進行"
        again = api.kb_pull(str(mine))
        assert not again["ok"] and "整理中或等待確認" in again["message"]
        for _ in range(300):
            job = core.ingest.jobs()[-1]
            if job["state"] in ("ready", "failed"):
                break
            time.sleep(0.1)
        assert job["state"] == "ready" and job["merge"] and job["merge_items"] == [], job
        assert (mine / "SCHEMA.md").read_text(encoding="utf-8") != "乙的修改\n", "確認之前不動"
        done = api.ingest_action("merge", job["id"])
        assert done["ok"] and "已把共享位置的變更合併進" in done["message"] and "推送變更" in done["message"], done
        assert (mine / "SCHEMA.md").read_text(encoding="utf-8") == "乙的修改\n" and (mine / "notes.txt").exists()
        assert api.kb_push(str(mine))["ok"]
    finally:
        core.shutdown()
