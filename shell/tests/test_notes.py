"""筆記：資料層、模型連線、整理流程、和 Deska 殼層接起來的部分。不需要網路與真的模型。"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from deska import settings as settings_module
from deska.notes import modelclient
from deska.notes.htmlmd import html_to_markdown
from deska.notes.modelclient import ModelError
from deska.notes.organizer import Organizer, from_markers, parse_json, strip_fence, to_markers
from deska.notes.store import Store, format_note_file, image_md, md_to_text, parse_note_file, safe_name
from deska.settings import ModelSettings as Settings
from fake_note_model import FakeOpenAI

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="


def write_page(store: Store, page_id: str, text: str, images: int = 0) -> list[str]:
    """照隨手記的做法存一頁：文字在前，圖片接在後面。回傳圖片檔名。"""
    names = [store.add_asset(PNG) for _ in range(images)]
    store.update_page(page_id, "\n\n".join([text, *(image_md(name) for name in names)]))
    return names


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "筆記")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_pages(self) -> None:
        store = self.store
        first = store.list_pages()[0]
        self.assertIs(store.add_page()["id"] == first["id"], True, "已有空白頁時不再新增")
        write_page(store, first["id"], "vpn 連不上")
        second = store.add_page()
        self.assertNotEqual(second["id"], first["id"])
        self.assertIsNone(store.add_asset("data:text/plain;base64,AAAA"), "不是圖片的資料要略過")
        names = write_page(store, second["id"], "看圖", images=1)
        self.assertEqual(store.list_pages()[1]["images"], names, "圖片清單從內容裡算出來")
        self.assertTrue(store.asset_path(names[0]).exists())
        store.delete_page(first["id"])
        store.delete_page(second["id"])
        self.assertFalse(store.asset_path(names[0]).exists(), "刪掉頁面時圖片一起刪")
        self.assertEqual(len(store.list_pages()), 1, "至少留一頁")

    def test_pictures_written_inline_become_files(self) -> None:
        """從網頁、Word、Teams 貼上的內容，圖片可能是寫在文字裡的一長串字：整理前要存成檔案，不能把那串字送給模型。"""
        store = self.store
        page = store.list_pages()[0]
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        store.update_page(page["id"], f"會議截圖\n\n![畫面](data:image/png;base64,{png})\n\n![](data:image/svg+xml;base64,AAAA)\n\n結論")
        self.assertEqual(store.absorb_inline_images(), 2)
        saved = store.list_pages()[0]
        self.assertNotIn("base64", saved["md"])
        self.assertEqual(len(saved["images"]), 1)
        self.assertIn(f"![畫面](../../assets/{saved['images'][0]})", saved["md"])
        self.assertIn("（這裡原本有一張圖片，格式無法加入）", saved["md"])
        self.assertTrue(store.asset_path(saved["images"][0]).exists())
        self.assertEqual(store.absorb_inline_images(), 0)

    def test_sweep_assets_keeps_anything_referenced(self) -> None:
        store = self.store
        used, orphan, fresh = (store.add_asset(PNG) for _ in range(3))
        old = time.time() - 3 * 86400
        for name in (used, orphan):
            os.utime(store.asset_path(name), (old, old))
        store.write_note({"title": "有圖", "category": "A", "md": image_md(used)})
        self.assertEqual(store.sweep_assets(), 1)
        self.assertEqual((store.asset_path(used).exists(), store.asset_path(orphan).exists(), store.asset_path(fresh).exists()), (True, False, True),
                         "有用到的留著；剛貼上的就算還沒用到也留著（可能只是還沒存檔）")

    def test_reminders(self) -> None:
        store = self.store
        with self.assertRaises(ValueError):
            store.add_reminder({"title": "沒時間", "due": "明天"})
        with self.assertRaises(ValueError):
            store.add_reminder({"title": " ", "due": "2026-12-15T15:00"})
        later = store.add_reminder({"title": "交報告", "due": "2026-12-20T09:00"})
        soon = store.add_reminder({"title": "開會", "due": "2026-12-15T15:00", "rel": "notes/A/x.md"})
        self.assertEqual([item["title"] for item in store.list_reminders()], ["開會", "交報告"], "依時間排序")
        self.assertEqual(store.alerts(datetime(2026, 12, 15, 14, 59)), [])
        self.assertEqual([item["id"] for item in store.alerts(datetime(2026, 12, 15, 15, 0))], [soon["id"]])
        store.snooze_reminder(soon["id"], datetime(2026, 12, 15, 16, 0))
        self.assertEqual(store.alerts(datetime(2026, 12, 15, 15, 30)), [], "延後之後先不提醒")
        self.assertEqual(len(store.alerts(datetime(2026, 12, 15, 16, 0))), 1)
        self.assertEqual(store.list_reminders()[0]["due"], "2026-12-15T15:00", "延後不改原本的時間")
        store.update_reminder(soon["id"], {"done": True})
        self.assertEqual(store.alerts(datetime(2026, 12, 31, 0, 0)), [store.list_reminders()[1]], "完成的不再提醒")
        store.update_reminder(later["id"], {"due": "2026-12-25T10:00", "title": "交 Q1 報告"})
        self.assertEqual((store.list_reminders()[1]["alertAt"], store.list_reminders()[1]["title"]), ("2026-12-25T10:00", "交 Q1 報告"))
        store.delete_reminder(later["id"])
        self.assertEqual(len(store.list_reminders()), 1)

    def test_note_file_round_trip(self) -> None:
        store = self.store
        rel = store.write_note({"title": 'A "引號" <b>', "category": "IT/環境", "tags": ["x", "y"], "summary": "第一行\n第二行", "md": "## 小節\n\n內容\n\n---\n\n分隔線後面"})
        self.assertEqual(rel, "notes/IT 環境/A 引號 b.md")
        note = store.read_note(rel)
        self.assertEqual(note["meta"]["title"], 'A "引號" <b>', "檔名放不下的字元，完整標題存在檔案開頭")
        self.assertEqual((note["meta"]["tags"], note["meta"]["category"], note["meta"]["summary"]), (["x", "y"], "IT 環境", "第一行 第二行"))
        self.assertEqual(note["md"], "## 小節\n\n內容\n\n---\n\n分隔線後面", "內文裡的 --- 不會被當成資料欄位")
        raw = store.resolve_note(rel).read_bytes()
        self.assertNotIn(b"\r\n", raw, "檔案一律用 \\n 換行")
        self.assertTrue(raw.startswith("---\ntitle: A \"引號\" <b>\ntags: [x, y]\n".encode()))
        self.assertEqual(store.note_stamp(rel), note["stamp"])
        self.assertEqual(store.note_stamp("notes/沒有/這份.md"), "")
        with self.assertRaises(ValueError):
            store.resolve_note("../outside.md")
        with self.assertRaises(ValueError):
            store.resolve_note("notes/a/b.html")

    def test_files_from_other_editors(self) -> None:
        store = self.store
        folder = store.path("notes", "外面來的")
        folder.mkdir()
        (folder / "手寫的.md").write_bytes("\ufeff# 標題\r\n\r\n內文 **粗體**\r\n".encode())
        note = next(item for item in store.list_notes() if item["title"] == "手寫的")
        self.assertEqual((note["category"], note["tags"], note["summary"]), ("外面來的", [], ""))
        self.assertEqual(store.read_note(note["rel"])["md"], "# 標題\n\n內文 **粗體**", "沒有資料欄位的檔案整份都是內文")
        # 在別的軟體改了檔名：標題跟著檔名走
        rel = store.write_note({"title": "原本的名字", "category": "A", "md": "x"})
        store.resolve_note(rel).rename(store.path("notes", "A", "新的名字.md"))
        self.assertEqual([item["title"] for item in store.list_notes() if item["category"] == "A"], ["新的名字"])
        self.assertEqual(store.search("粗體")[0]["title"], "手寫的")

    def test_relocate_trash_search(self) -> None:
        store = self.store
        rel = store.write_note({"title": "VPN", "category": "IT", "md": "執行 `ipconfig /flushdns`"})
        other = store.write_note({"title": "報表", "category": "專案", "md": "Q1"})
        moved = store.relocate(rel, title="VPN 連線", category="網路")
        self.assertEqual(moved, "notes/網路/VPN 連線.md")
        self.assertFalse(store.path("notes", "IT").exists(), "空的分類資料夾要拿掉")
        store.rename_category("專案", "工作")
        self.assertEqual([note["category"] for note in store.list_notes()], ["工作", "網路"])
        self.assertEqual(store.search("FLUSHDNS")[0]["title"], "VPN 連線")
        self.assertEqual(store.search("報")[0]["title"], "報表")
        store.delete_note(moved)
        trash = store.list_trash()
        self.assertEqual((len(trash), trash[0]["title"]), (1, "VPN 連線"))
        store.write_note({"title": "VPN 連線", "category": "網路", "md": "新的"})
        restored = store.restore_trash(trash[0]["id"])
        note = store.read_note(restored)
        self.assertEqual((note["meta"]["title"], note["md"]), ("VPN 連線 (2)", "執行 `ipconfig /flushdns`"), "同名時還原成另一份")
        self.assertEqual(store.list_trash(), [])
        store.delete_note(restored)
        file = next(store.path(".trash").glob("*.json"))
        entry = json.loads(file.read_text(encoding="utf-8"))
        entry["deletedAt"] = "2020-01-01T00:00:00.000Z"
        file.write_text(json.dumps(entry), encoding="utf-8")
        self.assertEqual(store.list_trash(), [], "超過 30 天的自動清掉")
        self.assertFalse(file.exists())
        self.assertTrue(store.resolve_note(other.replace("專案", "工作")).exists())

    def test_commit_and_undo(self) -> None:
        store = self.store
        page = store.list_pages()[0]
        write_page(store, page["id"], "原文")
        existing = store.write_note({"title": "舊", "category": "A", "md": "舊內容"})
        saved = store.commit([
            {"rel": existing, "title": "舊", "category": "A", "md": "舊內容\n\n新增", "digest": "加了一段"},
            {"rel": None, "title": "新", "category": "B", "md": "全新"},
        ], [page["id"]])
        self.assertEqual(len(saved), 2)
        self.assertEqual(store.list_pages()[0]["md"], "", "整理過的頁面要清掉")
        self.assertEqual([entry["isNew"] for entry in store.list_log()], [True, False])
        self.assertEqual(len(json.loads(next(store.path("archive").glob("*.json")).read_text(encoding="utf-8"))), 1)
        self.assertTrue(store.can_undo())
        self.assertTrue(store.undo())
        self.assertEqual(store.read_note(existing)["md"], "舊內容")
        self.assertEqual(len(store.list_notes()), 1)
        self.assertEqual(store.list_pages()[0]["md"], "原文")
        self.assertEqual(store.list_log(), [])
        self.assertFalse(store.undo())

    def test_helpers(self) -> None:
        self.assertEqual(safe_name('a/b:c*?"<>|  d. '), "a b c d")
        self.assertEqual(safe_name(" .. "), "未命名")
        self.assertEqual(parse_note_file("亂七八糟"), {"meta": {"tags": []}, "md": "亂七八糟"})
        self.assertEqual(parse_note_file(format_note_file({"title": "t", "tags": ["a,b"], "summary": "s"}, ""))["meta"]["tags"], ["a b"])
        self.assertEqual(md_to_text("## 標題\n\n- [x] **做** `完` ==了==\n\n![圖](../../assets/a.png)\n\n| a | b |\n| --- | --- |\n\n[連結](http://x)"), "標題 x 做 完 了 a b 連結")
        self.assertEqual(html_to_markdown("散落的字 <b>粗</b><div><p>段落<br>第二行</p></div><ul><li>一<ul><li>二</li></ul></li></ul>"),
                         "散落的字 **粗**\n\n段落\n第二行\n\n- 一\n    - 二")


class ModelClientTest(unittest.TestCase):
    def serve(self, responder) -> tuple[FakeOpenAI, Settings]:
        fake = FakeOpenAI(responder)
        self.addCleanup(fake.close)
        return fake, Settings(base_url=fake.url, model="qwen-test", api_key="KEY", request_timeout_seconds=5)

    def setUp(self) -> None:
        patcher = mock.patch.object(modelclient, "RETRY_WAIT_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_stream_and_headers(self) -> None:
        fake, settings = self.serve(lambda body: {"content": "<think>想一下</think>你好，世界", "reasoning": "不該出現"})
        settings.max_output_tokens = 512
        self.assertEqual(modelclient.chat(settings, [{"role": "user", "content": "hi"}]), "你好，世界")
        request = fake.requests[0]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["headers"]["authorization"], "Bearer KEY")
        self.assertEqual(request["headers"]["connection"], "close", "每個請求用新連線")
        self.assertEqual((request["body"]["stream"], request["body"]["max_tokens"], request["body"]["model"]), (True, 512, "qwen-test"))

    def test_custom_key_header(self) -> None:
        fake, settings = self.serve(lambda body: "ok")
        settings.api_key_header = "api-key"
        settings.reasoning_effort = "Low"
        self.assertEqual(modelclient.chat(settings, []), "ok")
        headers = fake.requests[0]["headers"]
        self.assertEqual(headers["api-key"], "KEY")
        self.assertNotIn("authorization", headers)
        self.assertEqual(fake.requests[0]["body"]["reasoning_effort"], "low", "設定頁填的思考程度也用在整理筆記")

    def test_no_proxy(self) -> None:
        fake, settings = self.serve(lambda body: "直連")
        with mock.patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"}):
            self.assertEqual(modelclient.chat(settings, []), "直連")

    def test_http_errors(self) -> None:
        fake, settings = self.serve(lambda body: {"status": 401, "body": "bad key"})
        with self.assertRaises(ModelError) as caught:
            modelclient.chat(settings, [])
        self.assertIn("金鑰或 API Key Header 不對", str(caught.exception))
        self.assertIn("bad key", str(caught.exception))
        self.assertEqual(len(fake.requests), 1, "設定錯誤不重試")

    def test_retry_then_succeed(self) -> None:
        answers = iter([{"status": 503, "body": "busy"}, {"content": "完整的回覆", "cut": True}, "完整的回覆"])
        fake, settings = self.serve(lambda body: next(answers))
        with self.assertRaises(ModelError):
            modelclient.chat(settings, [], retries=0)
        self.assertEqual(modelclient.chat(settings, []), "完整的回覆", "回應到一半中斷時重試")
        self.assertEqual(len(fake.requests), 3)

    def test_idle_timeout(self) -> None:
        fake, settings = self.serve(lambda body: {"stall": 3})
        settings.request_timeout_seconds = 1
        with self.assertRaises(ModelError) as caught:
            modelclient.chat(settings, [])
        self.assertIn("超過 1 秒沒有回應", str(caught.exception))
        self.assertEqual(len(fake.requests), 2, "逾時後重試一次")

    def test_truncated_and_unreachable(self) -> None:
        fake, settings = self.serve(lambda body: {"content": "寫到一半", "finish": "length"})
        with self.assertRaises(ModelError) as caught:
            modelclient.chat(settings, [])
        self.assertIn("截斷", str(caught.exception))
        with self.assertRaises(ModelError) as caught:
            modelclient.chat(Settings(base_url="http://127.0.0.1:9/v1", model="m"), [], retries=0)
        self.assertIn("連不上模型端點", str(caught.exception))
        with self.assertRaises(ModelError):
            modelclient.chat(Settings(), [])


def scripted(about: dict, replies: dict[str, str]):
    """假的模型：取名稱與找提醒的請求回 about；整理內文的請求，回 replies 裡第一個「關鍵字出現在題目裡」的內容。
    兩個請求是同時送的，先後不一定，所以測試用 asked() 依種類找，不依順序。"""
    calls: list[dict] = []

    def chat(settings, messages):
        system, user = messages[0]["content"], messages[1]["content"]
        text = user if isinstance(user, str) else user[0]["text"]
        calls.append({"system": system, "text": text, "images": 0 if isinstance(user, str) else len(user) - 1})
        if "頁面的名稱" in system:
            return "好的，結果如下：\n```json\n" + json.dumps(about, ensure_ascii=False) + "\n```"
        for key, reply in replies.items():
            if key in text:
                return reply
        raise AssertionError("沒有準備這段內容的回覆")

    return chat, calls


def asked(calls: list[dict], naming: bool) -> dict:
    """naming=True 找取名稱的那個請求，False 找整理內文的。"""
    return next(call for call in calls if ("頁面的名稱" in call["system"]) == naming)


class OrganizerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name))
        self.settings = Settings(base_url="http://x/v1", model="m")

    def test_organizing_reads_only_this_time_and_makes_one_new_page(self) -> None:
        """整理只看這次的隨手記：筆記本裡有再多頁面，也不會送給模型，所以不會越用越慢。"""
        store = self.store
        store.write_note({"title": "VPN", "category": "IT", "tags": ["vpn"], "summary": "舊摘要", "md": "很長的舊筆記，不該送給模型"})
        store.write_note({"title": "週會", "category": "會議", "tags": [], "summary": "每週的決議", "md": "## 上週\n\n- 舊的決議"})
        first = store.list_pages()[0]
        write_page(store, first["id"], "jira 要連 vpn 才能進")
        second = store.add_page()
        image = write_page(store, second["id"], "報表 12/20 前交", images=1)[0]
        about = {"title": "VPN", "summary": "Jira 與報表的雜記", "tags": ["jira"], "reminders": []}
        chat, calls = scripted(about, {"jira": "# 雜記\n\n## Jira\n\n- 要連 vpn 才能進\n\n## 報表\n\n- 12/20 前交 **報表**\n\n[圖片: 亂編的.png]"})
        progress: list[str] = []
        result = Organizer(store, self.settings, chat).run(store.list_pages(), 4, "", lambda payload: progress.append(payload["message"]))
        self.assertEqual(len(calls), 2, "一次整理內文、一次取名稱與找提醒，沒有別的請求")
        for call in calls:
            for known in ("很長的舊筆記", "舊的決議", "週會", "舊摘要"):
                self.assertNotIn(known, call["text"], "現有的頁面不送給模型")
        self.assertIn("可自行補充", asked(calls, False)["system"])
        self.assertIn("jira 要連 vpn 才能進\n\n報表 12/20 前交", asked(calls, False)["text"], "一起整理的幾頁合成一份")
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(sorted(result["pageIds"]), sorted([first["id"], second["id"]]))
        page = result["results"][0]
        self.assertEqual((page["isNew"], page["rel"], page["category"], page["oldMd"], page["fallback"]), (True, None, "未分類", "", False),
                         "沒有指定就是還沒分類的新頁面，放哪裡由使用者決定")
        self.assertEqual(page["title"], "VPN（2）", "建議的名稱和現有頁面一樣時要錯開，免得存檔蓋到那一頁")
        self.assertEqual((page["summary"], page["tags"]), ("Jira 與報表的雜記", ["jira"]))
        self.assertEqual(page["md"], f"## Jira\n\n- 要連 vpn 才能進\n\n## 報表\n\n- 12/20 前交 **報表**\n\n{image_md(image)}",
                         "一級標題與模型自己編的圖片拿掉；模型漏掉的圖片補在最後")
        self.assertEqual(progress, ["正在整理 2 頁隨手記"])
        self.assertEqual(store.read_note("notes/IT/VPN.md")["md"], "很長的舊筆記，不該送給模型", "預覽階段不寫入")

    def test_putting_it_on_an_existing_page_needs_no_model(self) -> None:
        """整理好的內容換地方放：接在現有頁面的最後、或改成新頁面，都不再問模型。"""
        store = self.store
        old_md = "## 排除步驟\n\n1. 重開 GlobalProtect。\n\n![1.00](../../assets/old.png \"舊圖\")"
        store.write_note({"title": "VPN", "category": "IT", "tags": ["vpn"], "summary": "舊摘要", "md": old_md})
        page = store.list_pages()[0]
        write_page(store, page["id"], "jira 要連 vpn 才能進")
        chat, calls = scripted({"title": "Jira 連線", "summary": "Jira 需要 VPN", "tags": [], "reminders": []}, {"jira": "Jira 要先連上 VPN 才能進。"})
        organizer = Organizer(store, self.settings, chat)
        new = organizer.run(store.list_pages())["results"][0]
        self.assertEqual((new["title"], new["md"]), ("Jira 連線", "Jira 要先連上 VPN 才能進。"))
        calls.clear()

        onto = organizer.place({**new["group"], "into": "VPN"}, new["group"]["body"])
        self.assertEqual(calls, [], "換地方放不問模型")
        self.assertEqual((onto["isNew"], onto["rel"], onto["title"], onto["category"], onto["tags"], onto["summary"], onto["oldMd"]),
                         (False, "notes/IT/VPN.md", "VPN", "IT", ["vpn"], "舊摘要", old_md), "頁面原本的名稱、主題、標籤都不動")
        self.assertEqual(onto["md"], f"{old_md}\n\n## Jira 連線\n\nJira 要先連上 VPN 才能進。", "原本的內容一字不改，這次的接在最後，自成一節")
        self.assertEqual(onto["digest"], "Jira 需要 VPN")
        with_heading = organizer.place({**new["group"], "into": "VPN"}, "## 連線\n\n要先連 VPN")
        self.assertTrue(with_heading["md"].endswith("舊圖\")\n\n## 連線\n\n要先連 VPN"), "本來就有小節標題就不另外加")

        back = organizer.place({**onto["group"], "into": "", "title": "Jira", "category": "IT"}, onto["group"]["body"])
        self.assertEqual((back["isNew"], back["rel"], back["title"], back["category"], back["md"]), (True, None, "Jira", "IT", "Jira 要先連上 VPN 才能進。"))
        self.assertEqual(calls, [])

        # 換一種整理方式：同一組隨手記再整理一次，放回使用者選的地方
        chat, calls = scripted({}, {"jira": "```markdown\n- Jira：先連 VPN\n```"})
        again = Organizer(store, self.settings, chat).merge(onto["group"], 5, "整理成條列")
        self.assertEqual(len(calls), 1, "名稱與提醒沿用，不用再問")
        self.assertIn("【使用者指定的整理方式】\n整理成條列", calls[0]["system"])
        self.assertEqual((again["rel"], again["md"]), ("notes/IT/VPN.md", f"{old_md}\n\n## Jira 連線\n\n- Jira：先連 VPN"))
        chat, _ = scripted({}, {"jira": "<h2>時程</h2><ul><li>12/20 前交 <strong>報表</strong></li></ul>"})
        self.assertEqual(Organizer(store, self.settings, chat).merge(new["group"])["md"], "## 時程\n\n- 12/20 前交 **報表**", "模型回 HTML 時轉成 Markdown")
        chat, _ = scripted({}, {"jira": "  "})
        with self.assertRaises(ModelError):
            Organizer(store, self.settings, chat).merge(new["group"])

    def test_where_it_goes_can_be_chosen_before_organizing(self) -> None:
        store = self.store
        store.write_note({"title": "週會", "category": "會議", "tags": [], "summary": "", "md": "## 上週\n\n- 舊的決議"})
        page = store.list_pages()[0]
        write_page(store, page["id"], "vpn 帳號下週換")
        about = {"title": "VPN 帳號", "summary": "換帳號", "tags": [], "reminders": []}
        chat, _ = scripted(about, {"vpn": "- vpn 帳號下週換"})
        organizer = Organizer(store, self.settings, chat)
        onto = organizer.run(store.list_pages(), target={"title": "週會"})["results"][0]
        self.assertEqual((onto["rel"], onto["isNew"], onto["md"]), ("notes/會議/週會.md", False, "## 上週\n\n- 舊的決議\n\n## VPN 帳號\n\n- vpn 帳號下週換"))
        topic = organizer.run(store.list_pages(), target={"category": "會議"})["results"][0]
        self.assertEqual((topic["isNew"], topic["title"], topic["category"]), (True, "VPN 帳號", "會議"))
        named = organizer.run(store.list_pages(), target={"title": "還沒有的頁面", "category": "IT"})["results"][0]
        self.assertEqual((named["isNew"], named["title"], named["category"]), (True, "還沒有的頁面", "IT"))
        chat, _ = scripted({"title": "", "reminders": "亂給"}, {"vpn": "內容"})
        self.assertEqual(Organizer(store, self.settings, chat).run(store.list_pages())["results"][0]["title"], "vpn 帳號下週換", "模型沒取名稱時用第一行")

    def test_images_stay_where_the_user_put_them(self) -> None:
        store = self.store
        page = store.list_pages()[0]
        first, second = (store.add_asset(PNG) for _ in range(2))
        sized = f'![0.50](../../assets/{first} "登入")'
        store.update_page(page["id"], f"登入畫面\n\n{sized}\n\n==錯誤訊息==\n\n{image_md(second)}")
        text = f"登入畫面\n\n[圖片: {first}]\n\n==錯誤訊息==\n\n[圖片: {second}]"
        chat, calls = scripted({"title": "登入問題"}, {"登入畫面": f"登入畫面\n\n[圖片: {first}]\n\n==錯誤訊息=="})
        result = Organizer(store, self.settings, chat).run(store.list_pages())["results"][0]
        self.assertEqual(result["group"]["images"], [first, second])
        self.assertIn(text, asked(calls, False)["text"], "送給模型的原文裡，圖片在原本的位置")
        self.assertEqual((asked(calls, False)["images"], asked(calls, True)["images"]), (2, 0), "圖片只給整理內文的請求看")
        self.assertNotIn("[圖片", asked(calls, True)["text"])
        self.assertEqual(result["md"], f"登入畫面\n\n{sized}\n\n==錯誤訊息==\n\n{image_md(second)}", "圖片的大小與說明照使用者原本的；模型漏掉的圖片補在最後")
        self.settings.supports_images = False
        chat, calls = scripted({"title": "登入問題"}, {"登入畫面": "登入畫面"})
        Organizer(store, self.settings, chat).run(store.list_pages())
        self.assertEqual(asked(calls, False)["images"], 0)

    def test_refine_an_existing_note(self) -> None:
        store = self.store
        old_md = "## 步驟\n\n1. 重開 GlobalProtect\n\n![1.00](../../assets/a.png)\n\n我自己後來加的 還沒整理的一段話 內容很長很長很長"
        rel = store.write_note({"title": "VPN", "category": "IT", "tags": ["vpn"], "summary": "摘要", "md": old_md})
        chat, calls = scripted({}, {"主題「VPN」": "## 步驟\n\n1. 重開 GlobalProtect\n2. 我自己後來加的，還沒整理的一段話，內容很長很長很長。"})
        organizer = Organizer(store, self.settings, chat)
        result = organizer.refine(store.read_note(rel), 2)
        self.assertEqual((result["rel"], result["isNew"], result["fallback"], result["oldMd"], result["tags"]), (rel, False, False, old_md, ["vpn"]))
        self.assertTrue(result["md"].endswith("\n\n![1.00](../../assets/a.png)"), "模型漏掉的圖片補回去")
        self.assertIn("# 目前的筆記", calls[0]["text"])
        self.assertIn("修正語句", calls[0]["system"])
        chat, _ = scripted({}, {"主題「VPN」": "太短"})
        organizer = Organizer(store, self.settings, chat)
        short = organizer.refine(store.read_note(rel), 1)
        self.assertEqual((short["fallback"], short["md"]), (True, old_md), "不該刪內容的整理程度，結果縮水就不採用")
        self.assertEqual(organizer.refine(store.read_note(rel), 3)["md"], "太短\n\n![1.00](../../assets/a.png)", "濃縮改寫本來就會變短")
        saved = store.commit([{**short, "md": "改過"}], [])
        self.assertEqual(store.read_note(saved[0]["rel"])["md"], "改過")
        store.undo()
        self.assertEqual(store.read_note(rel)["md"], old_md, "重新整理也能復原")
        with self.assertRaises(ModelError):
            organizer.refine({"rel": rel, "meta": store.read_note(rel)["meta"], "md": " "})

    def test_reminders_are_suggested_then_added_on_commit(self) -> None:
        store = self.store
        page = store.list_pages()[0]
        write_page(store, page["id"], "下週三 15:00 跟 Amy 開會\n月底前交報告\n有空再看文件")
        year = datetime.now().year + 1
        past = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
        about = {"title": "Q1", "reminders": [
            {"title": "跟 Amy 開會", "date": f"{year}-03-04", "time": "15:00", "text": "下週三 15:00 跟 Amy 開會"},
            {"title": "交報告", "date": f"{year}-03-31", "time": "", "text": "月底前交報告"},
            {"title": "日期亂寫", "date": "下週", "time": "10:00"},
            {"title": "已經過了", "date": past, "time": "10:00"},
            {"title": "太遠", "date": "2099-01-01", "time": "10:00"},
            "不是物件",
        ]}
        chat, calls = scripted(about, {"Amy": "內容"})
        result = Organizer(store, self.settings, chat).run(store.list_pages())
        found = result["results"][0]["reminders"]
        self.assertEqual([(item["title"], item["due"], item["timeGuessed"], item["past"]) for item in found], [
            ("跟 Amy 開會", f"{year}-03-04T15:00", False, False),
            ("交報告", f"{year}-03-31T09:00", True, False),
            ("已經過了", f"{past}T10:00", False, True),
        ], "日期看不懂或離譜的丟掉；沒寫時間的用早上 9 點；過期的標出來")
        self.assertIn("今天是 ", asked(calls, True)["text"])
        self.assertIn("記錄日期：", asked(calls, True)["text"])
        self.assertEqual(store.list_reminders(), [], "預覽階段不加入提醒")

        item = result["results"][0]
        saved = store.commit([{"rel": None, "title": item["title"], "category": item["category"], "md": item["md"], "reminders": found[:2]}], result["pageIds"])
        reminders = store.list_reminders()
        self.assertEqual([(entry["title"], entry["rel"], entry["source"]) for entry in reminders],
                         [("跟 Amy 開會", saved[0]["rel"], "下週三 15:00 跟 Amy 開會"), ("交報告", saved[0]["rel"], "月底前交報告")])
        moved = store.relocate(saved[0]["rel"], title="Q1 計畫")
        self.assertEqual({entry["rel"] for entry in store.list_reminders()}, {moved}, "筆記改名後提醒跟著指到新位置")
        manual = store.add_reminder({"title": "自己加的", "due": f"{year}-01-01T09:00"})
        store.undo()
        self.assertEqual([entry["id"] for entry in store.list_reminders()], [manual["id"]], "復原整理時，那次加入的提醒一起拿掉")

    def test_helpers(self) -> None:
        self.assertEqual(strip_fence("```markdown\n## a\n\n```py\nx\n```\n```"), "## a\n\n```py\nx\n```")
        self.assertEqual(strip_fence("```\n只有一段\n```"), "只有一段")
        code = "```py\nx\n```\n\n文字\n\n```\ny\n```"
        self.assertEqual(strip_fence(code), code, "頭尾剛好都是程式碼區塊時不能拆")
        self.assertEqual(parse_json('<think>{"a":1}</think>前言 {"groups": []} 結語'), {"groups": []})
        with self.assertRaises(ModelError):
            parse_json("沒有 JSON")
        with self.assertRaises(ModelError):
            Organizer(self.store, self.settings, lambda *_: "").run([{"id": "x", "md": " ", "images": []}])
        marked, originals = to_markers('上 ![a b](<../../assets/a.png> "標題") 下\n\n![](../../assets/b.jpg)\n\n![外部](http://x/y.png)')
        self.assertEqual(marked, "上 [圖片: a.png] 下\n\n[圖片: b.jpg]\n\n![外部](http://x/y.png)")
        self.assertEqual(from_markers("[圖片: b.jpg] \\[圖片：a.png\\] [圖片: c.png]", originals, {"a.png", "b.jpg"}),
                         '![](../../assets/b.jpg) ![a b](<../../assets/a.png> "標題") ')



# ---------- 接進 Deska 殼層 ----------


class NoteSettingsTest(unittest.TestCase):
    def test_notes_section_is_saved_and_checked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "settings.json"
            default_dir = str(settings_module.NoteSettings().notes_path())
            saved = settings_module.apply_update(settings_module.Settings(), {
                "notes": {"hotkey": " Ctrl+Alt+N ", "level": 3, "custom_prompt": "先列結論", "skip_preview": True, "notes_dir": default_dir, "nope": 1},
                "window": {"auto_launch": True}})
            self.assertEqual(settings_module.validate(saved), [])
            self.assertEqual(saved.notes.notes_dir, "", "介面送回預設位置時不記成固定路徑")
            settings_module.save(file, saved)
            loaded = settings_module.load(file)
            self.assertEqual((loaded.notes.hotkey, loaded.notes.level, loaded.notes.custom_prompt, loaded.notes.skip_preview, loaded.window.auto_launch),
                             ("Ctrl+Alt+N", 3, "先列結論", True, True))
            self.assertEqual(loaded.public_dict()["notes"]["notes_dir"], default_dir, "設定頁看到的是實際使用的資料夾")

    def test_hotkeys_must_differ_and_note_hotkey_may_be_empty(self) -> None:
        same = settings_module.apply_update(settings_module.Settings(), {"notes": {"hotkey": "ctrl+alt+space"}})
        self.assertIn("同一組熱鍵", "\n".join(settings_module.validate(same)))
        none = settings_module.apply_update(settings_module.Settings(), {"notes": {"hotkey": "", "level": 9}})
        self.assertEqual(settings_module.validate(none), ["整理程度不在可選的範圍內"])
        self.assertEqual(settings_module.load(Path("/不存在/settings.json")).notes.hotkey, "Alt+`")


def test_notes_run_inside_the_shell(tmp_path):
    """隨手記的熱鍵、整理用的模型設定、提醒視窗，都走 Deska 自己的設定與視窗。"""
    from deska.bridge import Api
    from deska.notes.bridge import NotesApi
    from deska.shellcore import WINDOW_SETTINGS, ShellCore
    from test_shellcore import FakeUi

    def responder(body):
        system = body["messages"][0]["content"]
        if "頁面的名稱" in system:
            return json.dumps({"title": "VPN", "summary": "連線問題", "tags": [], "reminders": []}, ensure_ascii=False)
        return "## 現象\n\nvpn 連不上"

    fake = FakeOpenAI(responder)
    ui = FakeUi()
    core = ShellCore(ui)
    api, notes = Api(core), NotesApi(core.notes)
    try:
        core.start()
        assert ui.note_hotkeys == ["Alt+`"]
        assert "sticky" not in ui.visible, "啟動時不會自己跳出隨手記"
        folder = tmp_path / "我的筆記"
        saved = api.save_settings({"model": {"base_url": fake.url, "model": "m"},
                                   "notes": {"hotkey": "Ctrl+Alt+N", "notes_dir": str(folder), "level": 1}})
        assert saved["ok"], saved
        assert ui.note_hotkeys[-1] == "Ctrl+Alt+N"
        assert notes.get_config()["data"] == {"level": 1, "customPrompt": "", "skipPreview": False, "hotkey": "Ctrl+Alt+N", "dataDir": str(folder.resolve())}

        # 熱鍵：沒在用就叫出來，正在用就收起。
        core.notes.toggle_sticky()
        assert "sticky" in ui.visible
        notes.sticky_focus(True)
        core.notes.toggle_sticky()
        assert "sticky" not in ui.visible

        # 整理：用的是設定頁「模型」那一份設定，寫進設定的筆記資料夾。
        page = notes.list_pages()["data"]["pages"][0]
        notes.update_page(page["id"], "vpn 連不上")
        result = notes.organize(None, None)
        assert result["ok"], result
        item = result["data"]["results"][0]
        assert (item["title"], item["category"], item["isNew"]) == ("VPN", "未分類", True), item
        assert len(fake.requests) == 2, "整理只送兩個請求：內文、名稱與提醒"
        # 使用者在預覽裡改放到別的主題、再改成接在現有頁面：都不用再問模型
        assert notes.commit([{"rel": None, "title": "舊頁面", "category": "IT", "md": "原本的內容", "reminders": []}], [])["ok"]
        moved = notes.place({**item["group"], "into": "舊頁面"})
        assert moved["ok"], moved
        assert moved["data"]["md"] == "原本的內容\n\n## 現象\n\nvpn 連不上" and moved["data"]["rel"] == "notes/IT/舊頁面.md"
        assert notes.place({"title": "少了東西"})["ok"] is False
        assert len(fake.requests) == 2
        assert notes.commit([{"rel": None, "title": item["title"], "category": "IT", "md": item["md"], "reminders": []}], result["data"]["pageIds"])["ok"]
        assert (folder / "notes" / "IT" / "VPN.md").exists()
        assert fake.requests[0]["body"]["model"] == "m"

        # 提醒到期：跳出提醒視窗，但不搶鍵盤焦點。
        due = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
        assert notes.add_reminder({"title": "交報告", "due": due})["ok"]
        assert ("alert", False) in ui.focus_requests

        # 筆記裡的「設定」開的是 Deska 設定頁的筆記分頁。
        ui.visible.discard(WINDOW_SETTINGS)
        notes.open_settings()
        assert WINDOW_SETTINGS in ui.visible and ui.events(WINDOW_SETTINGS, "select-tab")[-1] == {"tab": "notes"}

        # 存不進去的資料夾會被擋下，設定不變。
        blocked = tmp_path / "檔案"
        blocked.write_text("x", encoding="utf-8")
        bad = api.save_settings({"notes": {"notes_dir": str(blocked / "下面")}})
        assert bad["ok"] is False and "筆記資料夾無法使用" in bad["problems"][0]
        assert core.settings.notes.notes_dir == str(folder)
    finally:
        core.shutdown()
        fake.close()


# ---------- 加入知識庫 ----------

class KbLinkTest(unittest.TestCase):
    def setUp(self) -> None:
        from deska.notes import kblink
        self.kblink = kblink
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / "筆記")
        self.out = Path(self.temp.name) / "export"
        self.image = self.store.add_asset(PNG)
        self.rel = self.store.write_note({"rel": None, "title": "VPN 連線", "category": "IT", "md": f"## 現象\n\n連不上\n\n{image_md(self.image)}"})
        self.jobs: dict[str, str] = {}

    def tearDown(self) -> None:
        self.temp.cleanup()

    def send(self, kb: str = "/kb/a", job: str = "j1") -> Path:
        folder, sent = self.kblink.export(self.store, [self.rel], self.out)
        self.kblink.mark_sent(self.store, sent, kb, "A 庫", job)
        self.jobs[job] = "working"
        return folder

    def status(self) -> str:
        self.kblink.settle(self.store, self.jobs.get)
        return self.kblink.statuses(self.store).get(self.rel, {}).get("status", "none")

    def test_export_has_title_and_carries_images(self) -> None:
        folder = self.send()
        self.assertEqual(folder.name, "筆記", "交給入庫流程的是「筆記」這個資料夾，來源才會是 raw/筆記/…")
        text = (folder / "IT" / "VPN 連線.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# VPN 連線\n\n## 現象"), text)
        self.assertIn(f"](images/{self.image})", text)
        self.assertTrue((folder / "IT" / "images" / self.image).is_file(), "圖片要跟著筆記一起帶過去")
        self.assertNotIn("assets/", text)

    def test_status_follows_the_job_and_later_edits(self) -> None:
        self.assertEqual(self.status(), "none")
        self.send()
        self.assertEqual(self.status(), "queued")
        self.jobs["j1"] = "ready"
        self.assertEqual(self.status(), "queued", "等使用者確認的時候還不算加入")
        self.jobs["j1"] = "merged"
        self.assertEqual(self.status(), "added")
        self.store.write_note({"rel": self.rel, "title": "VPN 連線", "category": "IT", "md": "## 現象\n\n改過了"})
        self.assertEqual(self.status(), "changed")
        # 更新送出去之後被放棄：回到「加入後又改過」，不是變成沒加入過。
        self.send(job="j2")
        self.jobs["j2"] = "discarded"
        self.assertEqual(self.status(), "changed")
        # 內容沒變的工作（知識庫說不用處理）也算是已經一致。
        self.send(job="j3")
        self.jobs["j3"] = "unchanged"
        self.assertEqual(self.status(), "added")

    def test_discarded_first_time_and_lost_job_go_back_to_none(self) -> None:
        self.send()
        self.jobs["j1"] = "discarded"
        self.assertEqual(self.status(), "none")
        self.assertEqual(self.store.kb_links(), {})
        self.send(job="j2")
        del self.jobs["j2"]  # 工作不見了（例如清掉了）
        self.assertEqual(self.status(), "none")

    def test_rename_keeps_the_same_source_and_delete_drops_the_record(self) -> None:
        self.send()
        self.jobs["j1"] = "merged"
        self.assertEqual(self.status(), "added")
        moved = self.store.relocate(self.rel, title="VPN 問題", category="網路")
        self.assertNotEqual(moved, self.rel)
        self.rel = moved
        self.assertEqual(self.status(), "changed", "標題是內容的一部分，改名後要能更新過去")
        folder = self.send(job="j2")
        self.assertTrue((folder / "IT" / "VPN 連線.md").is_file(), "知識庫裡的來源名稱不變，更新的才是同一份")
        self.assertTrue((folder / "IT" / "VPN 連線.md").read_text(encoding="utf-8").startswith("# VPN 問題"))
        self.store.delete_note(self.rel)
        self.assertEqual(self.store.kb_links(), {})

    def test_other_knowledge_base_starts_over_and_empty_note_is_refused(self) -> None:
        self.send()
        self.jobs["j1"] = "merged"
        self.send(kb="/kb/b", job="j2")
        self.jobs["j2"] = "discarded"
        self.assertEqual(self.status(), "none", "在新的知識庫裡沒加入過")
        empty = self.store.write_note({"rel": None, "title": "空的", "category": "IT", "md": ""})
        with self.assertRaisesRegex(ValueError, "還沒有內容"):
            self.kblink.export(self.store, [empty], self.out)


def test_note_goes_into_a_knowledge_base_and_can_be_updated(tmp_path):
    """筆記本按「加入知識庫」：走真的入庫流程，停在等確認，合併後筆記顯示已加入；改過再送是更新同一份來源。"""
    import shutil
    import subprocess

    import pytest
    from conftest import llm_wiki_dir
    from deska import kbmanager
    from deska.bridge import Api
    from deska.notes.bridge import NotesApi
    from deska.shellcore import ShellCore
    from fake_openai import FakeOpenAI as FakeAgentModel
    from test_ingest import PAGE, first_user_text, is_checker, tool_results
    from test_shellcore import FakeUi, wait_until

    wiki = llm_wiki_dir()
    if not shutil.which("node") or not shutil.which("git") or wiki is None:
        pytest.skip("需要 node、git 與 llm-wiki")
    kb_root = tmp_path / "kb"
    subprocess.run([shutil.which("node"), str(wiki / "src" / "cli" / "kb.js"), "init", str(kb_root), "--name", "lab", "--title", "實驗知識庫", "--description", "測試用",
                    "--owner", "me", "--category", "test", "--confidentiality", "internal"], check=True, capture_output=True)
    for key, value in (("user.name", "Tester"), ("user.email", "tester@example.invalid")):
        subprocess.run(["git", "-C", str(kb_root), "config", key, value], check=True)
    assert kbmanager.add(str(kb_root)).ok

    def model(body, index):
        task, done = first_user_text(body), tool_results(body)
        if task.startswith("這一批來源已經整理完"):
            return {"text": "總檢查：沒有問題。"}
        if is_checker(task):
            return {"text": "沒有需要修正的地方。"}
        stem = task.split("`raw/")[1].split(".md`")[0]
        page = "wiki/uart/" + ("baud" if "鮑率" in stem else "other") + ".md"
        script = [{"tool_calls": [{"name": "write_page", "arguments": {"path": page, "content": PAGE.format(stem=stem)}}]},
                  {"tool_calls": [{"name": "kb", "arguments": {"args": "kb ingest commit"}}]},
                  {"text": "完成。"}]
        return script[min(done, len(script) - 1)]

    fake = FakeAgentModel(model)
    ui = FakeUi()
    core = ShellCore(ui)
    api, notes = Api(core), NotesApi(core.notes)

    def link(rel):
        return notes.list_notes()["data"]["kbLinks"].get(rel, {}).get("status", "none")

    def finish(expected_jobs=1):
        wait_until(lambda: core.ingest.ready_count() == 1, seconds=60)
        job = next(item for item in api.add_state()["jobs"] if item["state"] == "ready")
        assert job["missing"] == [], "這次沒帶的其他筆記不算不見了"
        assert api.ingest_action("merge", job["id"])["ok"]
        return job

    try:
        assert api.save_settings({"model": {"base_url": fake.base_url, "model": "fake", "api_key": "k", "api_key_header": "api-key"},
                                   "notes": {"notes_dir": str(tmp_path / "筆記")}})["ok"]
        store = core.notes.store
        image = store.add_asset(PNG)
        rel = store.write_note({"rel": None, "title": "鮑率", "category": "UART", "md": f"## 1. 鮑率\n\n鮑率由 BAUD 暫存器設定，位址 0x0C。\n\n{image_md(image)}"})
        assert link(rel) == "none"
        assert notes.add_to_kb([rel], None) == {"ok": False, "error": "請先選擇要加入哪個知識庫。"}

        targets = notes.kb_targets()["data"]
        assert [(item["title"], item["writable"]) for item in targets["targets"]] == [("實驗知識庫", True)] and targets["defaultKb"] == ""
        sent = notes.add_to_kb([rel], str(kb_root))
        assert sent == {"ok": True, "data": {"kb": str(kb_root), "title": "實驗知識庫", "count": 1}}, sent
        assert link(rel) == "queued"
        state = notes.list_notes()["data"]
        assert state["kbDefault"] == {"target": str(kb_root), "title": "實驗知識庫"}, "選過的知識庫會記住"
        assert "還沒完成" in notes.add_to_kb([rel], None)["error"]

        finish()
        assert link(rel) == "added"
        raw = kb_root / "raw" / "筆記" / "UART" / "鮑率.md"
        assert raw.read_text(encoding="utf-8").startswith("# 鮑率\n"), "來源在 raw/筆記/ 底下，有標題"
        assert "assets/" in raw.read_text(encoding="utf-8") and list((kb_root / "assets").rglob("*.png")), "圖片跟著進了知識庫"
        assert (kb_root / "wiki" / "uart" / "baud.md").exists()

        # 改名又改內容：按鈕變成更新，送出去更新的是同一份來源；用的是記住的知識庫。
        moved = store.relocate(rel, title="鮑率設定")
        store.write_note({"rel": moved, "title": "鮑率設定", "category": "UART", "md": "## 1. 鮑率\n\n鮑率由 BAUD 暫存器設定，位址 0x0C，預設 115200。"})
        assert link(moved) == "changed"
        other = store.write_note({"rel": None, "title": "接線", "category": "UART", "md": "## 1. 鮑率\n\nTX 接 RX。"})
        assert notes.add_to_kb([moved, other], None)["data"]["count"] == 2
        finish()
        assert (link(moved), link(other)) == ("added", "added")
        assert "115200" in raw.read_text(encoding="utf-8") and not (raw.parent / "鮑率設定.md").exists()
        assert (raw.parent / "接線.md").exists()

        # 放棄的不算加入。
        store.write_note({"rel": other, "title": "接線", "category": "UART", "md": "## 1. 鮑率\n\nTX 接 RX，GND 共地。"})
        assert notes.add_to_kb([other], None)["ok"]
        wait_until(lambda: core.ingest.ready_count() == 1, seconds=60)
        job = next(item for item in api.add_state()["jobs"] if item["state"] == "ready")
        assert api.ingest_action("discard", job["id"])["ok"]
        assert link(other) == "changed"
    finally:
        core.shutdown()
        fake.close()


def test_model_activity_is_reported_while_organizing():
    """整理時要知道模型在做什麼：等回應、思考了幾個字、寫了幾個字；重試與思考用光輸出也要說清楚。"""
    seen: list[dict] = []
    fake = FakeOpenAI(lambda body: {"reasoning": "先想一下要怎麼分類", "content": "整理好的內容"})
    try:
        text = modelclient.chat(Settings(base_url=fake.url, model="m"), [{"role": "user", "content": "x"}], on_activity=seen.append)
    finally:
        fake.close()
    assert text == "整理好的內容"
    assert [item["stage"] for item in seen] == ["waiting", "thinking", "replying", "replying"]
    assert seen[1]["thinking"] == len("先想一下要怎麼分類") and seen[1]["tail"] == "先想一下要怎麼分類"
    assert seen[-1] == {"stage": "replying", "thinking": 9, "reply": 6, "tail": "整理好的內容"}

    answers = iter([{"status": 503, "body": "busy"}, {"reasoning": "想了很久", "content": ""}])
    fake = FakeOpenAI(lambda body: next(answers))
    seen.clear()
    try:
        with mock.patch.object(modelclient, "RETRY_WAIT_SECONDS", 0), unittest.TestCase().assertRaisesRegex(ModelError, "思考了 4 個字，但沒有寫出回覆"):
            modelclient.chat(Settings(base_url=fake.url, model="m"), [{"role": "user", "content": "x"}], on_activity=seen.append)
    finally:
        fake.close()
    assert "retrying" in [item["stage"] for item in seen] and "重新送出一次" in next(item["note"] for item in seen if item["stage"] == "retrying")


def test_organizing_can_be_cancelled_while_the_model_is_silent():
    """模型很久沒有動靜時可以取消：立刻停下來，不重試，也不當成連線失敗。"""
    import threading

    fake = FakeOpenAI(lambda body: {"stall": 8})
    cancel = modelclient.Cancel()
    threading.Timer(0.5, cancel.stop).start()
    started = time.monotonic()
    try:
        with unittest.TestCase().assertRaisesRegex(modelclient.Cancelled, "已取消整理"):
            modelclient.chat(Settings(base_url=fake.url, model="m"), [{"role": "user", "content": "x"}], cancel=cancel)
        took = time.monotonic() - started
    finally:
        threading.Thread(target=fake.close, daemon=True).start()   # 假端點那邊還在裝睡，不等它
    assert took < 5 and len(fake.requests) == 1


def test_cancel_stops_both_requests_of_one_organizing(tmp_path):
    """整理時內文和名稱兩個請求同時在跑：按取消要兩個都停，不能有一個繼續等到模型回來。"""
    import threading

    fake = FakeOpenAI(lambda body: "很快就寫完的內文" if "頁面的名稱" not in body["messages"][0]["content"] else {"stall": 8})
    store = Store(tmp_path)
    write_page(store, store.list_pages()[0]["id"], "vpn 連不上")
    organizer = Organizer(store, Settings(base_url=fake.url, model="m"))
    organizer.cancel = modelclient.Cancel()
    threading.Timer(1.0, organizer.cancel.stop).start()
    started = time.monotonic()
    try:
        with unittest.TestCase().assertRaisesRegex(modelclient.Cancelled, "已取消整理"):
            organizer.run(store.list_pages())
        took = time.monotonic() - started
    finally:
        threading.Thread(target=fake.close, daemon=True).start()
    assert took < 5, "先完成的那個請求不能把另一個的連線記錄洗掉"
    assert len(fake.requests) == 2


def test_one_failed_request_does_not_wait_for_the_other(tmp_path):
    """兩個請求裡有一個出錯：錯誤直接報出來，不等另一個慢慢跑完。"""
    fake = FakeOpenAI(lambda body: {"stall": 8} if "頁面的名稱" not in body["messages"][0]["content"] else {"status": 401, "body": "bad key"})
    store = Store(tmp_path)
    write_page(store, store.list_pages()[0]["id"], "vpn 連不上")
    organizer = Organizer(store, Settings(base_url=fake.url, model="m"))
    organizer.cancel = modelclient.Cancel()
    started = time.monotonic()
    try:
        with unittest.TestCase().assertRaises(ModelError) as caught:
            organizer.run(store.list_pages())
        took = time.monotonic() - started
    finally:
        threading_close = __import__("threading").Thread(target=fake.close, daemon=True)
        threading_close.start()
    assert took < 5 and not isinstance(caught.exception, modelclient.Cancelled), caught.exception


def test_note_image_opens_in_the_viewer():
    """筆記裡的圖片可以放到檢視視窗放大看，就像對話裡的圖片。"""
    from deska.bridge import Api
    from deska.notes.bridge import NotesApi
    from deska.shellcore import WINDOW_VIEWER, ShellCore
    from test_shellcore import FakeUi

    ui = FakeUi()
    core = ShellCore(ui)
    api, notes = Api(core), NotesApi(core.notes)
    show = lambda *args: notes.view_image(*args)["data"]
    name = core.notes.store.add_asset(PNG)
    file = core.notes.store.asset_path(name)

    # 頁面上那張圖的網址：視窗裡是 file://，瀏覽器分頁是 /data-assets/；中文與空白會被編碼
    for src in (file.as_uri(), f"/data-assets/{name}", f"../../assets/{name}", f"http://127.0.0.1:8765/data-assets/{name}"):
        assert show(src, "接線圖") == {"ok": True, "message": ""}, src
        assert WINDOW_VIEWER in ui.visible
        view = api.get_view()
        assert view == {"kind": "image", "title": "接線圖", "content": file.as_uri(), "canReveal": True}
    assert core._view_file == file, "檢視視窗的「在檔案總管中顯示」要找得到這張圖"
    assert show(file.as_uri())["ok"] and api.get_view()["title"] == name, "沒有說明文字時標題用檔名"

    # 外部網址的圖照網址開，沒有本機檔案可以顯示
    assert show("https://example.com/a.png", "")["ok"]
    assert api.get_view() == {"kind": "image", "title": "圖片", "content": "https://example.com/a.png", "canReveal": False}
    assert core._view_file is None

    # 檔案不在了，或想借這條路開筆記資料夾以外的檔案：都不開
    missing = show("../../assets/gone.png")
    assert missing["ok"] is False and "gone.png" in missing["message"]
    assert show("file:///etc/passwd")["ok"] is False
    assert show("")["ok"] is False


def test_search_finds_words_with_formatting_inside_and_names_with_underscores(tmp_path):
    """搜尋全部筆記：字中間有粗體也找得到；底線不會被當成記號吃掉；回報有幾處。"""
    from deska.notes.store import Store, md_to_search_text

    assert md_to_search_text("**Al**pha 與 `TP_I2C_SDA`、TP\\_RESET、*斜體*、2 * 3") == "Alpha 與 TP_I2C_SDA、TP_RESET、斜體、2 * 3"
    store = Store(tmp_path)
    store.write_note({"title": "腳位", "category": "硬體", "md": "# 腳位\n\n**Al**pha 接 TP\\_I2C\\_SDA\n\n| 名稱 | 值 |\n| --- | --- |\n| alpha | TP_I2C_SDA |\n"})
    store.write_note({"title": "別的", "category": "硬體", "md": "沒有相關內容"})
    assert [(r["title"], r["count"]) for r in store.search("alpha")] == [("腳位", 2)]
    assert [(r["title"], r["count"]) for r in store.search("tp_i2c_sda")] == [("腳位", 2)]
    assert store.search("不存在的字") == []
