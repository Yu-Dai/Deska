import json

import pytest

from deska import kbmanager, paths, secretstore, settings as settings_module
from deska.hotkey import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse_hotkey
from deska.settings import Settings, apply_update, load, save, validate
from deska.tasks import preview_of


def test_parse_hotkey_accepts_common_forms():
    assert parse_hotkey("Ctrl+Alt+Space") == (MOD_CONTROL | MOD_ALT, 0x20)
    assert parse_hotkey("ctrl + shift + k") == (MOD_CONTROL | MOD_SHIFT, ord("K"))
    assert parse_hotkey("Alt+F2") == (MOD_ALT, 0x71)


@pytest.mark.parametrize("text", ["", "Ctrl+Alt", "Space", "Ctrl+A+B", "Ctrl+Nope"])
def test_parse_hotkey_rejects_bad_forms(text):
    with pytest.raises(ValueError):
        parse_hotkey(text)


def test_settings_round_trip_keeps_key_out_of_plain_text():
    target = paths.settings_file()
    original = apply_update(Settings(), {
        "model": {"base_url": "https://gw.example/v1/", "model": "m1", "api_key": "sk-secret-123", "api_key_header": "api-key",
                  "context_length": "32000", "max_output_tokens": 2000, "custom_prompt": "簡短回答", "supports_images": False},
        "window": {"hotkey": "Ctrl+Shift+J", "after_send": "hide"},
        "notify": {"on_done": False},
    })
    assert validate(original) == []
    save(target, original)

    stored = target.read_text(encoding="utf-8")
    assert "sk-secret-123" not in stored
    assert "api_key_protected" in json.loads(stored)["model"]

    loaded = load(target)
    assert loaded == original
    assert loaded.model.base_url == "https://gw.example/v1"
    assert loaded.model.context_length == 32000

    public = loaded.public_dict()
    assert "api_key" not in public["model"] and public["model"]["api_key_set"] is True


def test_empty_key_in_update_keeps_existing_key():
    current = apply_update(Settings(), {"model": {"api_key": "abc"}})
    assert apply_update(current, {"model": {"api_key": "", "model": "m2"}}).model.api_key == "abc"
    assert apply_update(current, {"model": {"clear_api_key": True}}).model.api_key == ""


def test_validate_explains_problems():
    bad = apply_update(Settings(), {
        "model": {"base_url": "gw.example/v1/chat/completions", "context_length": 1000, "max_output_tokens": 2000},
        "window": {"hotkey": "Space", "after_send": "explode"},
    })
    problems = validate(bad)
    assert len(problems) == 5


def test_load_survives_corrupt_file():
    target = paths.settings_file()
    target.write_text("{not json", encoding="utf-8")
    assert load(target) == Settings()


def test_unprotect_returns_empty_for_garbage():
    assert secretstore.unprotect("dpapi:not-base64!!") == ""
    assert secretstore.unprotect("something-else") == ""
    assert secretstore.unprotect(secretstore.protect("k")) == "k"


def test_parse_mount_list():
    text = "\n".join([
        "設定檔：C:\\x\\c.json",
        "可掛載的最高機密等級：internal",
        "",
        "已掛載（2）：",
        "- sample-uart  本機  D:/kb/sample kb  （DB1 UART 範例知識庫，機密等級 public）",
        "- （代號不明）  共享  //fs/share/kb/x.git",
        "    [有問題] 找不到這個路徑（共享資料夾連不上，或路徑錯誤）",
        "",
        "已停用（1）：",
        "- notes  本機  D:/kb/notes  （筆記，機密等級 internal）",
    ])
    first, second, third = kbmanager.parse_mount_list(text)
    assert (first.name, first.kind, first.target, first.title, first.confidentiality, first.enabled) == (
        "sample-uart", "local", "D:/kb/sample kb", "DB1 UART 範例知識庫", "public", True)
    assert (second.name, second.kind, second.target, second.enabled) == ("", "shared", "//fs/share/kb/x.git", True)
    assert second.problem.startswith("找不到這個路徑")
    assert (third.name, third.enabled) == ("notes", False)


def test_preview_strips_markdown():
    assert preview_of("## 標題\n**重點** 在 `reg`\n```c\nint x;\n```") == "標題 重點 在 reg"
    assert preview_of("字" * 300).endswith("…")
