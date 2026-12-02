"""建立知識庫、取回共享知識庫的可編輯複本、尚未推送的提醒。用真的 kb 與 git。"""
from __future__ import annotations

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
