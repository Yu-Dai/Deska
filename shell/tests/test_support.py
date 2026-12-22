"""提問範圍、關於與支援（狀態、診斷資料）、團隊預設設定、版本不符的知識庫、系統匣文字。"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime

import pytest

from deska import kbmanager, paths, scope, settings as settings_module, support, teamdefaults
from deska.bridge import Api
from deska.shellcore import ShellCore
from test_shellcore import FakeUi


@pytest.fixture
def core():
    made = ShellCore(FakeUi())
    yield made
    made.shutdown()


# ---- 提問範圍 ----

def test_scope_clean_keeps_unique_names_only():
    assert scope.clean(["a", " a ", "", 3, "b"]) == ["a", "b"]
    assert scope.clean("a") == [] and scope.clean(None) == []


def test_scope_last_and_session(tmp_path):
    assert scope.last() == []
    paths.data_dir().mkdir(parents=True, exist_ok=True)
    scope.remember(["uart", "boot"])
    assert scope.last() == ["uart", "boot"]
    folder = paths.sessions_dir() / "s-1"
    folder.mkdir(parents=True)
    (folder / "scope.json").write_text(json.dumps({"knowledgeBases": ["uart"]}), encoding="utf-8")
    assert scope.of_session("s-1") == ["uart"]
    assert scope.of_session("s-2") == []
    # 對話代號不能拿來組出別的路徑
    assert scope.of_session("../s-1") == []


def test_scope_choices_only_offers_usable_knowledge_bases(core, monkeypatch):
    def kb(name, kind, enabled=True, problem="", title="", needs_update=0):
        return kbmanager.KnowledgeBase(name=name, kind=kind, target=f"D:/kb/{name}", title=title, confidentiality="internal",
                                       enabled=enabled, problem=problem, note="", needs_update=needs_update)

    found = [kb("uart", "local", title="UART"), kb("off", "local", enabled=False, title="關掉的"),
             kb("", "shared", problem="找不到這個路徑"), kb("new", "shared", problem="格式是第 2 版", needs_update=2)]
    monkeypatch.setattr(kbmanager, "list_knowledge_bases", lambda: (found, None))
    paths.data_dir().mkdir(parents=True, exist_ok=True)
    scope.remember(["uart", "off", "gone"])
    result = Api(core).scope_choices()
    assert result["ok"] and result["choices"] == [{"name": "uart", "title": "UART", "kind": "local"}]
    # 上次的範圍裡已經不能選的知識庫不會再出現
    assert result["last"] == ["uart"]


# ---- 版本不符的知識庫 ----

def test_mount_list_marks_knowledge_base_that_needs_newer_program():
    text = "\n".join([
        "已掛載（2）：",
        "- pmic-spec  共享  //fs/share/kb/pmic.git",
        "    [有問題] 這個知識庫的格式是第 2 版，這個程式只讀得懂到第 1 版，需要更新程式才能使用",
        "    名稱：PMIC 規格整理",
        "- （代號不明）  共享  //fs/share/kb/x.git",
        "    [有問題] 找不到這個路徑（共享資料夾連不上，或路徑錯誤）",
    ])
    newer, broken = kbmanager.parse_mount_list(text)
    assert (newer.name, newer.title, newer.needs_update) == ("pmic-spec", "PMIC 規格整理", 2)
    assert broken.needs_update == 0 and broken.problem.startswith("找不到")


def test_supported_format_comes_from_bundled_llm_wiki():
    assert kbmanager.supported_format() >= 1


# ---- 團隊預設設定 ----

def test_team_defaults_prefill_first_run(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "resource_root", lambda: tmp_path)
    assert teamdefaults.read() == {}
    (tmp_path / teamdefaults.FILE_NAME).write_text(json.dumps({
        "model": {"base_url": "http://llm.corp.example/v1", "model": "qwen3.6-35b", "api_key": "不該被帶入"},
        "team_roots": ["\\\\fs\\share\\kb"],
    }), encoding="utf-8")
    loaded = settings_module.load(paths.settings_file())
    assert (loaded.model.base_url, loaded.model.model, loaded.model.api_key) == ("http://llm.corp.example/v1", "qwen3.6-35b", "")
    assert loaded.team_roots == ["\\\\fs\\share\\kb"]
    # 已經有設定檔之後，以設定檔為準
    paths.data_dir().mkdir(parents=True, exist_ok=True)
    settings_module.save(paths.settings_file(), settings_module.apply_update(loaded, {"model": {"model": "mine"}}))
    assert settings_module.load(paths.settings_file()).model.model == "mine"


def test_team_defaults_that_cannot_be_read_are_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "resource_root", lambda: tmp_path)
    (tmp_path / teamdefaults.FILE_NAME).write_text("{壞掉", encoding="utf-8")
    with pytest.raises(ValueError, match="讀不懂"):
        teamdefaults.read()


# ---- 診斷資料 ----

def test_redact_removes_keys_and_tokens():
    text = "GET /test?token=abc123def&x=1\nAuthorization: Bearer sk-live-9999\napi-key: zzz-888\n金鑰 my-real-key-42 出現在訊息裡"
    cleaned = support.redact(text, ["my-real-key-42"])
    for secret in ("abc123def", "sk-live-9999", "zzz-888", "my-real-key-42"):
        assert secret not in cleaned
    assert "x=1" in cleaned and support.REDACTED in cleaned


def test_recent_log_keeps_last_week_with_tracebacks():
    now = datetime(2026, 12, 22, 9, 30)
    text = "\n".join([
        "2026-12-01 10:00:00 INFO 舊的",
        "  舊的堆疊",
        "2026-12-20 10:00:00 ERROR 新的",
        "  Traceback 新的堆疊",
    ])
    assert support.recent_log(text, now) == "2026-12-20 10:00:00 ERROR 新的\n  Traceback 新的堆疊\n"


def test_export_writes_zip_without_secrets(core, tmp_path, monkeypatch):
    monkeypatch.setattr(support, "_model_row", lambda settings: support.row("model", "模型連線", support.OK, "連線成功"))
    core.settings = settings_module.apply_update(core.settings, {
        "model": {"base_url": "http://llm.corp.example/v1", "model": "m", "api_key": "super-secret-key"},
        "notes": {"custom_prompt": "我自己寫的提示詞"},
    })
    log = paths.log_file()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("2026-12-21 08:00:00 INFO 測試頁 http://127.0.0.1:1/?token=tok-777\n2026-11-01 08:00:00 INFO 太舊\n", encoding="utf-8")
    target = support.export(core, tmp_path, datetime(2026, 12, 22, 9, 30))
    assert target.name == "Deska-診斷-20261222-0930.zip"
    with zipfile.ZipFile(target) as archive:
        assert sorted(archive.namelist()) == sorted(["狀態.txt", "設定.json", "知識庫.json", "紀錄檔.log"])
        everything = "".join(archive.read(name).decode("utf-8") for name in archive.namelist())
        saved = json.loads(archive.read("設定.json"))
        log_text = archive.read("紀錄檔.log").decode("utf-8")
    for secret in ("super-secret-key", "tok-777", "我自己寫的提示詞"):
        assert secret not in everything
    assert saved["model"]["api_key"] == support.REDACTED and saved["model"]["base_url"] == "http://llm.corp.example/v1"
    assert "測試頁" in log_text and "太舊" not in log_text
    assert "模型連線：正常" in everything


def test_support_status_lists_every_check(core, monkeypatch):
    monkeypatch.setattr(support, "_model_row", lambda settings: support.row("model", "模型連線", support.BAD, "連不上", "到模型分頁檢查"))
    result = Api(core).support_status()
    assert result["ok"] and [item["key"] for item in result["rows"]][0] == "model"
    assert len(result["rows"]) == 7 and all(item["state"] in (support.OK, support.BAD, support.OFF) for item in result["rows"])
    about = Api(core).support_about()
    assert about["ok"] and about["version"] and "Deska" in about["versionText"]


# ---- 系統匣 ----

def test_tray_labels_show_counts(core):
    labels = core.tray_labels()
    assert labels["progress"] == "整理進度" and labels["notebook"] == "筆記本" and labels["reminders"] == "提醒"
    assert labels["ask"].startswith("提問") and labels["note"].startswith("隨手記")
    page = core.notes.store.add_page()
    core.notes.store.update_page(page["id"], "想到一件事")
    assert core.tray_labels()["notebook"] == "筆記本（1 頁待整理）"
