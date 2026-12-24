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
    # F 鍵平常打字用不到，可以單獨當熱鍵
    assert parse_hotkey("F8") == (0, 0x77)


@pytest.mark.parametrize("text", ["", "Ctrl+Alt", "Space", "A", "Ctrl+A+B", "Ctrl+Nope"])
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

    from deska import converter, nothink
    from deska.settings import ModelSettings

    document = _docx_with_picture(tmp_path)
    fake = FakeOpenAI(lambda body: {"reasoning": "看一下這張圖", "content": "類型：方塊圖\n摘要：驅動程式的架構"})
    model = ModelSettings(base_url=fake.url, model="vision-m", api_key="k", api_key_header="api-key", reasoning_effort="Low", max_output_tokens=4321)
    steps, activity, rows = [], [], []
    control = converter.Control(progress=steps.append, activity=activity.append, pictures=rows.append)
    nothink._remember(model, "chat_template_kwargs")   # 這個端點怎麼關掉思考已經試過（試的過程另外有測試）
    try:
        prepared = converter.prepare(converter.scan([str(document)]), tmp_path / "work", "precise", model, control)
        assert prepared.sources == ["guide.md"] and not prepared.failed, prepared.messages
        text = (prepared.folder / "guide.md").read_text(encoding="utf-8")
        assert "[AI 描述，請對照原圖]" in text and "驅動程式的架構" in text
        request = fake.requests[0]
        assert request["headers"]["api-key"] == "k" and request["body"]["model"] == "vision-m"
        assert request["body"]["reasoning_effort"] == "low" and request["body"]["stream"] is True
        # 看圖和其他用途不同：關掉思考，每張圖有自己的輸出上限（不沿用設定頁的最大輸出長度）
        assert request["body"]["max_tokens"] == converter.VISION_MAX_TOKENS == 6000 and request["body"]["chat_template_kwargs"] == {"enable_thinking": False}
        assert steps == ["抽取內容 1/1：guide.docx", "請模型看圖：共 1 張，同時看 1 張"]
        assert activity[0] == "已完成 0/1 張" and "已完成 0/1 張，正在看 1 張" in activity and activity[-1] == "已完成 1/1 張", activity
        # 正在看的每一張圖各一列：哪個檔的哪張圖、模型在思考還是在寫、思考了幾個字、最新的一句
        thinking = next(row[0] for row in rows if row and row[0]["model_state"] == "thinking")
        assert thinking["label"].startswith("guide.docx：") and thinking["label"].endswith(".png") and thinking["phase"] == "看圖中", thinking
        assert thinking["model_chars"] == 6 and thinking["model_tail"] == "看一下這張圖" and thinking["started_at"] > 0
        assert any(row and row[0]["model_state"] == "writing" for row in rows) and rows[-1] == []
        assert "[看圖] guide.docx：模型看了 1 張圖" in prepared.messages, prepared.messages
        assert "mode: precise" in text
        assets = prepared.folder / "guide_assets"
        assert sorted(path.suffix for path in assets.iterdir()) == [".png"], "模型的紀錄檔不能跟著進知識庫"
        assert not any("無法轉成 PNG" in line for line in prepared.messages), prepared.messages

        # 再做一次（停止後繼續、重試）：看過的圖不用再問模型。
        asked, steps[:] = len(fake.requests), []
        again = converter.prepare(converter.scan([str(document)]), tmp_path / "work", "precise", model, control)
        assert steps == ["抽取內容 1/1：guide.docx"], "沒有要看的圖就不顯示看圖這一步"
        assert "[看圖] guide.docx：模型看了 0 張圖，1 張之前看過" in again.messages, again.messages
        assert len(fake.requests) == asked and "驅動程式的架構" in (again.folder / "guide.md").read_text(encoding="utf-8")
    finally:
        fake.close()

    # 模型一直不回的時候按停止：馬上停，不是等它逾時。
    slow = FakeOpenAI(lambda body: {"stall": 6})
    nothink._remember(ModelSettings(base_url=slow.url, model="m"), nothink.NOT_NEEDED)
    control = converter.Control()
    threading.Timer(0.5, control.stop).start()
    started = time.monotonic()
    try:
        with pytest.raises(converter.ConversionStopped):
            converter.prepare(converter.scan([str(document)]), tmp_path / "work2", "precise", ModelSettings(base_url=slow.url, model="m", api_key="k"), control)
        assert time.monotonic() - started < 4
    finally:
        threading.Thread(target=slow.close, daemon=True).start()

    # 一個檔案轉完才輪到下一個：這時候發現要停就不再往下做。
    control = converter.Control()
    control.progress = lambda step: control.stop() if step.startswith("轉檔 1/2") else None
    second = _docx_with_picture(tmp_path, "second.docx")
    with pytest.raises(converter.ConversionStopped):
        converter.prepare(converter.scan([str(document), str(second)]), tmp_path / "work3", "fast", ModelSettings(), control)
    assert not (tmp_path / "work3" / "converted" / "2").exists()


def _docx_with_pictures(tmp_path, count, name="many.docx"):
    """一份有 count 張不同圖片的 docx（用轉檔工具的範例改）。"""
    import io
    import re
    import zipfile

    from PIL import Image

    from deska import paths

    sample = paths.tomd_dir() / "tests" / "samples" / "driver_guide_demo.docx"
    target = tmp_path / name
    with zipfile.ZipFile(sample) as source, zipfile.ZipFile(target, "w") as out:
        names = source.namelist()
        media = next(item for item in names if item.startswith("word/media/"))
        extension = media.rsplit(".", 1)[1]
        rels = source.read("word/_rels/document.xml.rels").decode("utf-8")
        document = source.read("word/document.xml").decode("utf-8")
        relation = re.search(r'<Relationship [^>]*Id="([^"]+)"[^>]*Target="media/[^"]+"[^>]*/>', rels)
        drawing = re.search(r"<w:p\b(?:(?!</w:p>).)*<w:drawing>.*?</w:drawing>.*?</w:p>", document, re.S).group(0)
        extra_rels, extra_body = "", ""
        for number in range(1, count):
            extra_rels += relation.group(0).replace(relation.group(1), f"rIdX{number}").replace(media.split("/")[-1], f"extra{number}.{extension}")
            extra_body += drawing.replace(f'"{relation.group(1)}"', f'"rIdX{number}"')
            buffer = io.BytesIO()
            Image.new("RGB", (64, 64), (number * 20, 40, 90)).save(buffer, "PNG")
            out.writestr(f"word/media/extra{number}.{extension}", buffer.getvalue())
        first = io.BytesIO()
        Image.new("RGB", (64, 64), "navy").save(first, "PNG")
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == media:
                data = first.getvalue()
            elif item.filename == "word/_rels/document.xml.rels":
                data = rels.replace("</Relationships>", extra_rels + "</Relationships>").encode("utf-8")
            elif item.filename == "word/document.xml":
                data = document.replace(drawing, drawing + extra_body, 1).encode("utf-8")
            out.writestr(item, data)
    return target


def test_precise_conversion_looks_at_several_pictures_at_once_and_reports_the_total(tmp_path):
    """精準方式：先把每個檔的內容抽完，再把所有檔案的圖放在一起，同時請模型看好幾張；看得到總共幾張、完成幾張。"""
    import threading

    from fake_note_model import FakeOpenAI

    from deska import converter, nothink
    from deska.settings import ModelSettings

    first = _docx_with_pictures(tmp_path, 4, "first.docx")
    second = _docx_with_pictures(tmp_path, 3, "second.docx")
    lock, running, most = threading.Lock(), [0], [0]

    def reply(body):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.4)
        with lock:
            running[0] -= 1
        return {"content": "類型：方塊圖\n摘要：一張圖"}

    fake = FakeOpenAI(reply)
    model = ModelSettings(base_url=fake.url, model="vision-m", api_key="k")
    nothink._remember(model, nothink.NOT_NEEDED)
    steps, activity = [], []
    control = converter.Control(progress=steps.append, activity=activity.append)
    try:
        prepared = converter.prepare(converter.scan([str(first), str(second)]), tmp_path / "work", "precise", model, control, parallel=3)
        assert prepared.sources == ["first.md", "second.md"] and not prepared.failed, prepared.messages
        assert steps == ["抽取內容 1/2：first.docx", "抽取內容 2/2：second.docx", "請模型看圖：共 7 張，同時看 3 張"]
        assert len(fake.requests) == 7 and 1 < most[0] <= 3, most
        assert activity[-1] == "已完成 7/7 張" and any("正在看 3 張" in line for line in activity), activity
        assert (prepared.folder / "first.md").read_text(encoding="utf-8").count("[AI 描述，請對照原圖]") == 4
        assert (prepared.folder / "second.md").read_text(encoding="utf-8").count("[AI 描述，請對照原圖]") == 3
        assert "[看圖] first.docx：模型看了 4 張圖" in prepared.messages and "[看圖] second.docx：模型看了 3 張圖" in prepared.messages
        assert converter.clamp_parallel(9) == 5 and converter.clamp_parallel(0) == 1 and converter.clamp_parallel("x") == 3
    finally:
        fake.close()

    # 同時在等好幾張的時候按停止：全部一起中斷。
    slow = FakeOpenAI(lambda body: {"stall": 6})
    nothink._remember(ModelSettings(base_url=slow.url, model="m"), nothink.NOT_NEEDED)
    control = converter.Control()
    threading.Timer(0.6, control.stop).start()
    started = time.monotonic()
    try:
        with pytest.raises(converter.ConversionStopped):
            converter.prepare(converter.scan([str(first)]), tmp_path / "work2", "precise", ModelSettings(base_url=slow.url, model="m", api_key="k"), control, parallel=4)
        assert time.monotonic() - started < 4
        assert len(slow.requests) <= 4
    finally:
        threading.Thread(target=slow.close, daemon=True).start()


def test_pictures_in_formats_the_model_cannot_read_become_png_before_it_looks(tmp_path):
    """BMP 這類格式先轉成 PNG 再請模型看（EMF、WMF 走同一條路）。"""
    import io
    import zipfile

    from fake_note_model import FakeOpenAI
    from PIL import Image

    from deska import converter, nothink, paths
    from deska.settings import ModelSettings

    sample = paths.tomd_dir() / "tests" / "samples" / "driver_guide_demo.docx"
    target = tmp_path / "old.docx"
    buffer = io.BytesIO()
    Image.new("RGB", (80, 80), "teal").save(buffer, "TIFF")
    with zipfile.ZipFile(sample) as source, zipfile.ZipFile(target, "w") as out:
        media = next(item for item in source.namelist() if item.startswith("word/media/"))
        renamed = media.rsplit(".", 1)[0] + ".tiff"
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == media:
                out.writestr(renamed, buffer.getvalue())
                continue
            if item.filename == "word/_rels/document.xml.rels":
                data = data.replace(media.split("/")[-1].encode(), renamed.split("/")[-1].encode())
            elif item.filename == "[Content_Types].xml" and b'Extension="tiff"' not in data:
                data = data.replace(b"</Types>", b'<Default Extension="tiff" ContentType="image/tiff"/></Types>')
            out.writestr(item.filename, data)
    fake = FakeOpenAI(lambda body: {"content": "類型：照片\n摘要：一張圖"})
    nothink._remember(ModelSettings(base_url=fake.url, model="m"), nothink.NOT_NEEDED)
    try:
        prepared = converter.prepare(converter.scan([str(target)]), tmp_path / "work", "precise", ModelSettings(base_url=fake.url, model="m", api_key="k"))
        assert not prepared.failed, prepared.messages
        assert len(fake.requests) == 1, prepared.messages
        url = fake.requests[0]["body"]["messages"][0]["content"][1]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")
        assert "[AI 描述，請對照原圖]" in (prepared.folder / "old.md").read_text(encoding="utf-8")
    finally:
        fake.close()


def test_how_to_turn_thinking_off_is_found_once_and_a_runaway_picture_is_cut_short(tmp_path):
    """看圖不需要模型思考。各家端點關掉思考的寫法不同：實際試出這個端點認哪一種，記下來只試一次；
    關不掉時照實說。每張圖有輸出上限，模型繞圈思考把額度用光時，那張圖記成沒有描述並說明原因。"""
    from fake_note_model import FakeOpenAI

    from deska import converter, nothink
    from deska.notes import modelclient
    from deska.settings import ModelSettings

    def gateway(body):
        if "chat_template_kwargs" in body:
            return {"status": 400, "body": "unknown field"}       # 這個端點不認這種寫法
        if body.get("enable_thinking") is False:
            return {"content": "391"}                              # 認這一種：不思考了
        return {"reasoning": "先算 17 乘以 20", "content": "391"}

    fake = FakeOpenAI(gateway)
    model = ModelSettings(base_url=fake.url, model="q", api_key="k")
    steps = []
    try:
        assert nothink.known(model) == ""
        assert nothink.detect(model, on_step=steps.append) == "enable_thinking"
        assert steps == ["看模型平常會不會思考", "試 chat_template_kwargs.enable_thinking=false", "試 enable_thinking=false"]
        assert nothink.known(model) == "enable_thinking" and nothink.extra_body("enable_thinking") == {"enable_thinking": False}
        assert "會關掉模型的思考" in nothink.describe("enable_thinking")
        assert nothink.known(ModelSettings(base_url=fake.url, model="other")) == "", "換了模型要重新試"

        # 轉檔時已經知道怎麼關：直接用，不再試
        asked = len(fake.requests)
        document = _docx_with_picture(tmp_path)
        prepared = converter.prepare(converter.scan([str(document)]), tmp_path / "work", "precise", model)
        assert len(fake.requests) == asked + 1 and fake.requests[-1]["body"]["enable_thinking"] is False
        assert not any("關不掉" in line for line in prepared.messages)
    finally:
        fake.close()

    # 本來就不思考的模型；以及怎麼試都關不掉的端點
    plain = FakeOpenAI(lambda body: "391")
    stubborn = FakeOpenAI(lambda body: {"reasoning": "想一下", "content": "391" if body["max_tokens"] < 1000 else "", "finish": "stop" if body["max_tokens"] < 1000 else "length"})
    try:
        assert nothink.detect(ModelSettings(base_url=plain.url, model="p")) == nothink.NOT_NEEDED and len(plain.requests) == 1
        model = ModelSettings(base_url=stubborn.url, model="s", api_key="k")
        steps = []
        # 沒試過的端點：轉檔時先試一次（看得到這一步），關不掉就照實說；看圖時模型把額度用光，那張圖沒有描述並說明原因
        prepared = converter.prepare(converter.scan([str(document)]), tmp_path / "work2", "precise", model, converter.Control(progress=steps.append))
        assert steps[1] == "確認這個端點怎麼關掉模型的思考（同一個模型只做一次）" and steps[2].startswith("請模型看圖：共 1 張")
        assert nothink.known(model) == nothink.UNSUPPORTED and len(stubborn.requests) == 1 + len(nothink.METHODS) + 1
        assert any(line.startswith("[提醒] 這個端點關不掉模型的思考") for line in prepared.messages), prepared.messages
        assert any("模型沒有寫出描述（一張圖的輸出上限是 6000 個 token，其中思考用掉 3 個字）" in line for line in prepared.messages), prepared.messages
        assert prepared.sources == ["guide.md"] and "[AI 描述" not in (prepared.folder / "guide.md").read_text(encoding="utf-8")
    finally:
        plain.close()
        stubborn.close()

    # 連第一個請求都失敗：什麼都不記，下次再試
    broken = FakeOpenAI(lambda body: {"status": 500, "body": "down"})
    try:
        with pytest.raises(modelclient.ModelError):
            nothink.detect(ModelSettings(base_url=broken.url, model="b"))
        assert nothink.known(ModelSettings(base_url=broken.url, model="b")) == ""
    finally:
        broken.close()


def test_file_names_that_differ_only_by_version_or_date_are_seen_as_the_same_document(tmp_path):
    from deska import converter, versions

    assert versions.family("NT51929TT_NT51932TT_Touch_ApplicationNote_V3.3_20261006") == versions.family("NT51929TT_NT51932TT_Touch_ApplicationNote_V3.4_20270101") == "nt51929tt_nt51932tt_touch_applicationnote"
    assert versions.family("AUTO_CmdLine_User_Manual_V1_0_20240401") == versions.family("AUTO_CmdLine_User_Manual_V2_1_20250101")
    assert versions.family("NT51932_I2C_FW_Protocol_20260909") == "nt51932_i2c_fw_protocol", "晶片型號裡的數字不是版本號"
    assert versions.family("NT51932_Spec") != versions.family("NT51929_Spec")
    assert versions.family("spec rev 2 (2026-01-05)") == versions.family("spec_rev3") == "spec"

    def item(name, kind="convert", rel=""):
        return converter.Item(source=tmp_path / name, kind=kind, rel=rel)

    known = ["Touch_AppNote_V3.3_20261006.md", "I2C_Protocol_20260909.md", "docs/guide_v1.md", "same.md", "dup_v1.md", "dup_v2.md", "v1.md"]
    found = versions.newer_versions([
        item("Touch_AppNote_V3.4_20270101.pdf"),          # 新版：檔名只差版本與日期
        item("I2C_Protocol_20260909.pdf"),                # 檔名一樣：照原本的更新流程，不用問
        item("guide_v2.md", "text", "docs/guide_v2.md"),  # 資料夾裡的也比，資料夾要一樣
        item("guide_v3.md", "text"),                      # 不同資料夾：不算
        item("same.md", "text"),
        item("dup_v3.md", "text"),                        # 現有兩份都像：不猜
        item("v2.md", "text"),                            # 拿掉版本號就沒東西了：不比
        item("Touch_AppNote_V3.5.png", "asset"),
    ], known)
    assert [(entry["name"], entry["old"]) for entry in found] == [("Touch_AppNote_V3.4_20270101.md", "Touch_AppNote_V3.3_20261006.md"), ("docs/guide_v2.md", "docs/guide_v1.md")]
    assert found[0]["path"] == str(tmp_path / "Touch_AppNote_V3.4_20270101.pdf")


def test_anthropic_format_talks_to_the_messages_endpoint(tmp_path, monkeypatch):
    """Anthropic 格式：打 /v1/messages、金鑰放 x-api-key、system 與圖片換成它的寫法、不帶 temperature，思考不算進回覆。"""
    from fake_anthropic import FakeAnthropic

    from deska import modeltest, nothink
    from deska.notes import modelclient
    from deska.settings import ModelSettings

    monkeypatch.setenv("DESKA_DATA_DIR", str(tmp_path))
    server = FakeAnthropic(lambda body, index: {"thinking": "先想一下要怎麼回答", "text": "整理好了"})
    try:
        model = ModelSettings(api_format="anthropic", base_url=server.origin, model="claude-x", api_key="k1", reasoning_effort="minimal")
        seen: list[dict] = []
        picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}}
        text = modelclient.chat(model, [{"role": "system", "content": "規則"},
                                        {"role": "user", "content": [{"type": "text", "text": "看這張圖"}, picture]}], on_activity=seen.append)
        assert text == "整理好了"
        request = server.requests[0]
        assert request["path"] == "/v1/messages"
        assert request["headers"]["x-api-key"] == "k1" and request["headers"]["anthropic-version"]
        assert "authorization" not in request["headers"]
        body = request["body"]
        assert body["system"] == "規則" and body["stream"] is True and body["max_tokens"] == modelclient.ANTHROPIC_DEFAULT_MAX_TOKENS
        assert "temperature" not in body and "reasoning_effort" not in body
        assert body["output_config"] == {"effort": "low"}
        assert body["messages"] == [{"role": "user", "content": [
            {"type": "text", "text": "看這張圖"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}]}]
        assert {item["stage"] for item in seen} >= {"waiting", "thinking", "replying"}

        # 網址填到 /v1、另外指定金鑰 header、自己給輸出上限
        other = ModelSettings(api_format="anthropic", base_url=server.origin + "/v1", model="claude-x", api_key="k2", api_key_header="api-key", max_output_tokens=900)
        assert modelclient.chat(other, [{"role": "user", "content": "嗨"}]) == "整理好了"
        assert server.requests[1]["path"] == "/v1/messages" and server.requests[1]["headers"]["api-key"] == "k2"
        assert server.requests[1]["body"]["max_tokens"] == 900 and "output_config" not in server.requests[1]["body"]

        # 測試連線走同一個端點；Anthropic 格式不用試怎麼關思考
        assert modeltest.test_model(model) == (True, "連線成功，模型有回覆。")
        assert server.requests[-1]["path"] == "/v1/messages" and server.requests[-1]["body"].get("stream") is None
        count = len(server.requests)
        assert nothink.detect(model) == nothink.BUILT_IN and nothink.extra_body(nothink.known(model)) == {}
        assert len(server.requests) == count
    finally:
        server.close()


def test_anthropic_format_reports_truncation_and_refusal():
    from fake_anthropic import FakeAnthropic

    from deska.notes import modelclient
    from deska.settings import ModelSettings

    replies = [{"text": "寫到一半", "stop": "max_tokens"}, {"text": "", "stop": "refusal"}]
    server = FakeAnthropic(lambda body, index: replies[index])
    try:
        model = ModelSettings(api_format="anthropic", base_url=server.origin, model="claude-x", api_key="k")
        with pytest.raises(modelclient.Truncated):
            modelclient.chat(model, [{"role": "user", "content": "嗨"}])
        with pytest.raises(modelclient.ModelError, match="拒絕"):
            modelclient.chat(model, [{"role": "user", "content": "嗨"}])
    finally:
        server.close()


def test_organizing_can_use_its_own_model(tmp_path):
    """整理用的模型預設和對話相同；打開後只換連線那幾項，其餘沿用。金鑰一樣加密存、不交給介面。"""
    from deska import service

    base = apply_update(Settings(), {"model": {"base_url": "http://gw/v1", "model": "qwen", "api_key": "chat-key", "parallel_per_kb": 2}})
    assert base.organize_model() is base.model and base.for_organizing() is base

    split = apply_update(base, {"organize": {"enabled": True, "api_format": "anthropic", "base_url": "https://api.anthropic.com/", "model": " claude-sonnet-5-5 ",
                                             "api_key": "sonnet-key", "max_output_tokens": "8000"}})
    assert validate(split) == []
    organize = split.organize_model()
    assert (organize.api_format, organize.base_url, organize.model, organize.api_key) == ("anthropic", "https://api.anthropic.com", "claude-sonnet-5-5", "sonnet-key")
    assert organize.max_output_tokens == 8000 and organize.parallel_per_kb == 2
    assert split.model.model == "qwen" and split.model.api_format == "openai"

    path = tmp_path / "settings.json"
    save(path, split)
    assert "sonnet-key" not in path.read_text(encoding="utf-8") and "chat-key" not in path.read_text(encoding="utf-8")
    loaded = load(path)
    assert loaded.organize.api_key == "sonnet-key" and loaded.organize.enabled is True
    public = split.public_dict()
    assert "api_key" not in public["organize"] and public["organize"]["api_key_set"] is True
    assert apply_update(split, {"organize": {"api_key": ""}}).organize.api_key == "sonnet-key"

    # 問答服務用對話的模型，入庫服務用整理的模型
    chat_env = service.build_env(split, "t", with_catalog=False)
    ingest_env = service.build_ingest_env(split, "t", str(tmp_path))
    assert (chat_env["AGENT_API_FORMAT"], chat_env["AGENT_MODEL"], chat_env["AGENT_API_KEY"]) == ("openai", "qwen", "chat-key")
    assert (ingest_env["AGENT_API_FORMAT"], ingest_env["AGENT_MODEL"], ingest_env["AGENT_API_KEY"]) == ("anthropic", "claude-sonnet-5-5", "sonnet-key")

    # 打開了卻沒填，要說清楚
    empty = apply_update(base, {"organize": {"enabled": True}})
    assert any("整理用的模型" in problem for problem in validate(empty))


def test_read_pages_are_listed_with_ingest_date_and_old_ones_are_marked(tmp_path):
    import datetime
    import json
    import shutil

    from conftest import llm_wiki_dir

    from deska import citations, kbmanager

    wiki = llm_wiki_dir()
    if wiki is None:
        import pytest
        pytest.skip("需要 DESKA_LLM_WIKI")
    root = tmp_path / "sample-kb"
    shutil.copytree(wiki / "examples" / "sample-kb", root)
    (root / ".kb" / "provenance.json").write_text(json.dumps({"sources": {
        "raw/uart-spec.md": {"ingests": [{"date": "2025-01-02"}, {"date": "2025-03-04"}], "pages": ["uart/baud-rate", "uart/frame-format"]},
        "raw/uart_drv.c": {"ingests": [{"date": "2026-11-20"}], "pages": ["uart/frame-format"]},
    }}), encoding="utf-8")
    assert kbmanager.add(str(root)).ok
    citations._dates.clear()

    assert citations.normalize("", "[[sample-uart:uart/baud-rate|鮑率]]") == ("sample-uart", "uart/baud-rate")
    assert citations.normalize("sample-uart", "wiki/guide/init-uart.md") == ("sample-uart", "guide/init-uart")
    reads = [{"kb": "sample-uart", "pages": ["uart/baud-rate", "[[uart/frame-format]]"]}, {"pages": "sample-uart:uart/baud-rate"},
             {"kb": "sample-uart", "pages": ["uart/no-such-page", "gpio/pin-mux"]}]
    found = citations.facts(reads, today=datetime.date(2026, 12, 22))
    assert [(item["page"], item["date"], item["old"]) for item in found["pages"]] == [
        ("uart/baud-rate", "2025-03-04", True),     # 最近一次入庫也超過一年
        ("uart/frame-format", "2026-11-20", False),  # 有比較新的來源
        ("gpio/pin-mux", "", False),                 # 沒有入庫紀錄的頁面照列，不標日期
    ]
    assert found["pages"][0]["title"] == "DB1 UART 範例知識庫" and found["notes"] == []


def test_outbox_reports_when_the_window_stops_taking_updates(monkeypatch):
    """視窗不處理更新時（送出去就不回來），要查得到卡了多久：對話視窗靠這個知道該自己重新讀取。"""
    import threading

    from deska import outbox as outbox_module

    monkeypatch.setattr(outbox_module, "STUCK_SEND_SECONDS", 0.3)
    release = threading.Event()
    box = outbox_module.Outbox(lambda window, event, payload: release.wait(5))
    try:
        assert box.stuck_seconds() == 0
        box.post("chat", "session-event", {"n": 1})
        box.post("chat", "session-event", {"n": 2})
        threading.Event().wait(0.8)
        assert box.stuck_seconds() >= 0.3
        release.set()
        assert box.flush(3)
        assert box.stuck_seconds() == 0
    finally:
        release.set()
        box.stop()
