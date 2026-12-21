import json
import time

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
        "model": {"base_url": "gw.example/v1/chat/completions", "context_length": 1000, "max_output_tokens": 2000, "max_steps": ""},
        "window": {"hotkey": "Space", "after_send": "explode"},
    })
    problems = validate(bad)
    assert len(problems) == 6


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


def test_images_the_knowledge_base_does_not_accept_are_converted_or_dropped(tmp_path):
    """Office 文件取出來的 EMF、BMP 這類圖片留在 raw/ 會讓 kb ingest commit 整批被擋：先轉成 PNG，轉不了的拿掉並留說明。"""
    from PIL import Image

    from deska import converter

    assets = tmp_path / "sub" / "spec_assets"
    assets.mkdir(parents=True)
    Image.new("RGB", (4, 4), "red").save(assets / "img-001.bmp")
    Image.new("RGB", (4, 4), "blue").save(assets / "img-002.png")
    (assets / "img-003.emf").write_bytes(b"\x01\x00\x00\x00not really an emf\x00\x00")
    document = tmp_path / "sub" / "spec.md"
    document.write_text("# 規格\n\n![圖一](spec_assets/img-001.bmp)\n\n![](spec_assets/img-002.png)\n\n![流程](spec_assets/img-003.emf)\n", encoding="utf-8")

    messages = converter.usable_images(tmp_path)
    assert sorted(path.name for path in assets.iterdir()) == ["img-001.png", "img-002.png"]
    text = document.read_text(encoding="utf-8")
    assert "![圖一](spec_assets/img-001.png)" in text and "![](spec_assets/img-002.png)" in text
    assert "img-003" not in text and "原文件這裡有一張 .emf 的圖" in text
    assert messages[0].startswith("[提醒] 有 1 張圖片") and "img-003.emf 無法轉成 PNG" in messages[1]
    assert converter.usable_images(tmp_path) == [], "處理過就不再動"


def test_commit_errors_that_only_point_at_raw_files_are_not_sent_to_the_model():
    from deska.ingest import _only_raw_errors

    raw = "[錯誤] raw/A_assets/img-001.emf：這個檔案是二進位內容，不是文字檔\n  正確寫法：…\n  下一步：修正後再執行：kb ingest commit\n[錯誤] raw/A_assets/img-002.emf：這個檔案是二進位內容，不是文字檔"
    assert _only_raw_errors(raw)
    assert not _only_raw_errors(raw + "\n[錯誤] wiki/uart/baud.md：缺少 summary")
    assert not _only_raw_errors("commit 完成")


def _docx_with_picture(tmp_path, name="guide.docx"):
    """轉檔工具附的範例 docx，裡面的圖換成夠大的（太小的圖精準方式不會請模型看）。"""
    import io
    import zipfile

    from PIL import Image

    from deska import paths

    sample = paths.tomd_dir() / "tests" / "samples" / "driver_guide_demo.docx"
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), "navy").save(buffer, "PNG")
    target = tmp_path / name
    with zipfile.ZipFile(sample) as source, zipfile.ZipFile(target, "w") as out:
        for item in source.infolist():
            out.writestr(item, buffer.getvalue() if item.filename.startswith("word/media/") else source.read(item.filename))
    return target


def test_precise_conversion_uses_deska_model_settings_reports_progress_and_can_stop(tmp_path):
    """精準方式請模型看圖：用設定頁的模型設定與 Deska 自己的連線方式，看得到進度，可以中途停下；停下後再做不用重問已經看過的圖。"""
    import threading

    from fake_note_model import FakeOpenAI

    from deska import converter
    from deska.settings import ModelSettings

    document = _docx_with_picture(tmp_path)
    fake = FakeOpenAI(lambda body: {"reasoning": "看一下這張圖", "content": "類型：方塊圖\n摘要：驅動程式的架構"})
    model = ModelSettings(base_url=fake.url, model="vision-m", api_key="k", api_key_header="api-key", reasoning_effort="Low", max_output_tokens=4321)
    steps, activity = [], []
    control = converter.Control(progress=steps.append, activity=activity.append)
    try:
        prepared = converter.prepare(converter.scan([str(document)]), tmp_path / "work", "precise", model, control)
        assert prepared.sources == ["guide.md"] and not prepared.failed, prepared.messages
        text = (prepared.folder / "guide.md").read_text(encoding="utf-8")
        assert "[AI 描述，請對照原圖]" in text and "驅動程式的架構" in text
        request = fake.requests[0]
        assert request["headers"]["api-key"] == "k" and request["body"]["model"] == "vision-m"
        assert request["body"]["reasoning_effort"] == "low" and request["body"]["max_tokens"] == 4321 and request["body"]["stream"] is True
        assert steps == ["轉檔 1/1：guide.docx（精準方式，會請模型看圖）"]
        assert activity[0] == "請模型看第 1 張圖" and any("思考 6 字" in line for line in activity), activity
        assets = prepared.folder / "guide_assets"
        assert sorted(path.suffix for path in assets.iterdir()) == [".png"], "模型的紀錄檔不能跟著進知識庫"
        assert not any("無法轉成 PNG" in line for line in prepared.messages), prepared.messages

        # 再做一次（停止後繼續、重試）：看過的圖不用再問模型。
        asked = len(fake.requests)
        again = converter.prepare(converter.scan([str(document)]), tmp_path / "work", "precise", model, converter.Control())
        assert len(fake.requests) == asked and "驅動程式的架構" in (again.folder / "guide.md").read_text(encoding="utf-8")
    finally:
        fake.close()

    # 模型一直不回的時候按停止：馬上停，不是等它逾時。
    slow = FakeOpenAI(lambda body: {"stall": 6})
    control = converter.Control()
    threading.Timer(0.5, control.cancel.stop).start()
    started = time.monotonic()
    try:
        with pytest.raises(converter.ConversionStopped):
            converter.prepare(converter.scan([str(document)]), tmp_path / "work2", "precise", ModelSettings(base_url=slow.url, model="m", api_key="k"), control)
        assert time.monotonic() - started < 4
    finally:
        threading.Thread(target=slow.close, daemon=True).start()

    # 一個檔案轉完才輪到下一個：這時候發現要停就不再往下做。
    control = converter.Control()
    control.progress = lambda step: control.cancel.stop() if step.startswith("轉檔 1/2") else None
    second = _docx_with_picture(tmp_path, "second.docx")
    with pytest.raises(converter.ConversionStopped):
        converter.prepare(converter.scan([str(document), str(second)]), tmp_path / "work3", "fast", ModelSettings(), control)
    assert not (tmp_path / "work3" / "converted" / "2").exists()
