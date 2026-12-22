"""看圖流程的測試：用假的模型，不連網路。

用法：python tests/test_vision.py
檢查：總張數、平行、進度、中途停止、快取、同一張圖只問一次、連續失敗就停、整頁截圖的投影片。
"""

import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

from tomd import vision  # noqa: E402


def png(width, height, seed):
    """一張合法的 PNG。seed 不同，內容就不同。"""
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    row = b"\x00" + bytes([seed % 256, 0, 0]) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))


class FakeClient:
    model = "fake"

    def __init__(self, delay=0.0, fail=False, answer="類型：照片\n摘要：一張圖"):
        self.delay, self.fail, self.answer = delay, fail, answer
        self.calls = 0
        self.running = 0
        self.most_at_once = 0
        self.lock = threading.Lock()

    def ask(self, prompt, data, mime):
        with self.lock:
            self.calls += 1
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        try:
            time.sleep(self.delay)
            if self.fail:
                raise vision.VisionError("壞了")
            return self.answer
        finally:
            with self.lock:
                self.running -= 1


class VisionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = self.tmp.name
        os.makedirs(os.path.join(self.out, "doc_assets"))

    def tearDown(self):
        self.tmp.cleanup()

    def document(self, count, name="doc"):
        folder = os.path.join(self.out, name + "_assets")
        os.makedirs(folder, exist_ok=True)
        lines = ["# 文件", "", "## 第一節", "", "說明文字"]
        for number in range(count):
            with open(os.path.join(folder, "img-%d.png" % number), "wb") as handle:
                handle.write(png(64, 64, number + 1))
            lines += ["", "![img-%d](%s_assets/img-%d.png)" % (number, name, number)]
        return "\n".join(lines)

    def test_plan_counts_without_asking_and_run_reports_progress(self):
        job = vision.plan(self.document(6), self.out, "fake", [])
        self.assertEqual(len(job.pending), 6)
        self.assertEqual(vision.count_pending([job]), 6)
        client, seen = FakeClient(delay=0.05), []
        asked, total = vision.run([job], client, workers=3, on_progress=lambda done, all_: seen.append((done, all_)))
        self.assertEqual((asked, total), (6, 6))
        self.assertEqual(sorted(seen), [(n, 6) for n in range(1, 7)])
        self.assertGreater(client.most_at_once, 1)
        self.assertLessEqual(client.most_at_once, 3)
        markdown, stats = job.render()
        self.assertEqual(markdown.count(vision.MARK_DESCRIBE), 6)
        self.assertEqual(stats["ai_calls"], 6)
        # 描述緊跟在它自己那張圖後面
        lines = markdown.split("\n")
        for number in range(6):
            at = lines.index("![img-%d](doc_assets/img-%d.png)" % (number, number))
            self.assertTrue(lines[at + 2].startswith("> "), lines[at:at + 3])

    def test_workers_are_capped_at_five(self):
        job = vision.plan(self.document(12), self.out, "fake", [])
        client = FakeClient(delay=0.05)
        vision.run([job], client, workers=50)
        self.assertLessEqual(client.most_at_once, 5)

    def test_one_at_a_time_by_default(self):
        client = FakeClient(delay=0.01)
        markdown, stats = vision.annotate(self.document(4), self.out, {"vision": {}}, [], client=client)
        self.assertEqual(client.most_at_once, 1)
        self.assertEqual(stats["ai_calls"], 4)

    def test_cache_means_nothing_left_to_ask(self):
        text = self.document(3)
        vision.run([vision.plan(text, self.out, "fake", [])], FakeClient())
        again = vision.plan(text, self.out, "fake", [])
        self.assertEqual(again.pending, [])
        client = FakeClient()
        self.assertEqual(vision.run([again], client), (0, 0))
        self.assertEqual(client.calls, 0)
        markdown, stats = again.render()
        self.assertEqual(stats["ai_cached"], 3)
        self.assertEqual(markdown.count(vision.MARK_DESCRIBE), 3)
        # 換一個模型就要重問
        self.assertEqual(len(vision.plan(text, self.out, "other", []).pending), 3)

    def test_cache_path_can_be_chosen(self):
        cache = os.path.join(self.out, "elsewhere", "cache.json")
        vision.run([vision.plan(self.document(2), self.out, "fake", [], cache_path=cache)], FakeClient())
        self.assertTrue(os.path.exists(cache))
        self.assertFalse(os.path.exists(os.path.join(self.out, "doc_assets", "vision_cache.json")))

    def test_same_picture_twice_is_asked_once(self):
        text = self.document(1) + "\n\n![again](doc_assets/img-0.png)"
        job = vision.plan(text, self.out, "fake", [])
        client = FakeClient()
        self.assertEqual(vision.run([job], client, workers=3), (1, 1))
        self.assertEqual(client.calls, 1)
        self.assertEqual(job.render()[0].count(vision.MARK_DESCRIBE), 2)

    def test_several_documents_share_one_queue(self):
        jobs = [vision.plan(self.document(3, "a"), self.out, "fake", []),
                vision.plan(self.document(4, "b"), self.out, "fake", [])]
        seen = []
        self.assertEqual(vision.run(jobs, FakeClient(), workers=4, on_progress=lambda d, t: seen.append(t)), (7, 7))
        self.assertEqual(set(seen), {7})
        self.assertEqual([job.render()[1]["ai_calls"] for job in jobs], [3, 4])

    def test_stop_sends_no_new_requests(self):
        job = vision.plan(self.document(10), self.out, "fake", [])
        client = FakeClient(delay=0.05)
        stop = threading.Event()
        vision.run([job], client, workers=2, should_stop=stop.is_set,
                   on_progress=lambda done, total: stop.set())
        self.assertLess(client.calls, 5)

    def test_exception_from_the_client_stops_and_is_raised(self):
        class Quit(BaseException):
            pass

        class Stopping(FakeClient):
            def ask(self, prompt, data, mime):
                self.calls += 1
                raise Quit()

        job = vision.plan(self.document(8), self.out, "fake", [])
        client = Stopping()
        with self.assertRaises(Quit):
            vision.run([job], client, workers=1)
        self.assertEqual(client.calls, 1)

    def test_three_failures_in_a_row_stop_asking(self):
        warnings = []
        job = vision.plan(self.document(9), self.out, "fake", warnings)
        client = FakeClient(fail=True)
        asked, total = vision.run([job], client, workers=1)
        self.assertEqual((asked, total, client.calls), (0, 9, 3))
        self.assertTrue(any("連續失敗" in line for line in warnings))
        self.assertNotIn(vision.MARK_DESCRIBE, job.render()[0])

    def test_small_and_unreadable_pictures_are_skipped(self):
        folder = os.path.join(self.out, "doc_assets")
        with open(os.path.join(folder, "tiny.png"), "wb") as handle:
            handle.write(png(16, 16, 1))
        with open(os.path.join(folder, "old.emf"), "wb") as handle:
            handle.write(b"\x01\x00\x00\x00")
        text = "## 節\n\n![tiny](doc_assets/tiny.png)\n\n![old](doc_assets/old.emf)\n\n![gone](doc_assets/none.png)"
        job = vision.plan(text, self.out, "fake", [])
        self.assertEqual(job.pending, [])
        self.assertEqual(job.stats["ai_skipped"], 2)

    def test_decorative_pictures_get_no_description(self):
        job = vision.plan(self.document(2), self.out, "fake", [])
        vision.run([job], FakeClient(answer="類型：裝飾"))
        markdown, stats = job.render()
        self.assertNotIn(vision.MARK_DESCRIBE, markdown)
        self.assertEqual(stats["ai_decorative"], 2)


class FenceDiagrams(unittest.TestCase):
    """模型漏掉 ```mermaid 或第一行的圖種類時補上，寫對的不動。"""

    def test_bare_arrows_get_a_fence_and_a_kind(self):
        answer = '類型：方塊圖\n摘要：定義圖\n\nA["S L1"] --> B["S L2"]\nB --> C["M"]'
        self.assertEqual(vision._fence_diagrams(answer),
                         '類型：方塊圖\n摘要：定義圖\n\n```mermaid\nflowchart LR\nA["S L1"] --> B["S L2"]\nB --> C["M"]\n```')

    def test_fence_without_a_kind_gets_one(self):
        self.assertEqual(vision._fence_diagrams('類型：流程圖\n\n```mermaid\nA["a"] --> B["b"]\n```'),
                         '類型：流程圖\n\n```mermaid\nflowchart TD\nA["a"] --> B["b"]\n```')

    def test_sequence_and_state_diagrams(self):
        self.assertIn("```mermaid\nsequenceDiagram\nparticipant Host\nHost->>Device: READ\nDevice-->>Host: ACK\n```",
                      vision._fence_diagrams("類型：訊息往來\n\nsequenceDiagram\nparticipant Host\nHost->>Device: READ\nDevice-->>Host: ACK"))
        self.assertIn("```mermaid\nstateDiagram-v2\n[*] --> Idle\nIdle --> Run: start\n```",
                      vision._fence_diagrams("類型：狀態機\n\n[*] --> Idle\nIdle --> Run: start"))

    def test_correct_answers_and_ordinary_text_are_untouched(self):
        for answer in ('類型：流程圖\n\n```mermaid\nflowchart TD\nA["a"] --> B{"b?"}\nB -->|"Yes"| C["c"]\n```\n\n註記：A --> B 是主流程',
                       "類型：表格\n\n| a | b |\n|---|---|\n| 1 --> 2 | x |\n\n- 步驟一 --> 步驟二\n說明：A --> B"):
            self.assertEqual(vision._fence_diagrams(answer), answer)

    def test_document_gets_the_repaired_answer(self):
        with tempfile.TemporaryDirectory() as out:
            os.makedirs(os.path.join(out, "d_assets"))
            with open(os.path.join(out, "d_assets", "img-001.png"), "wb") as handle:
                handle.write(png(64, 64, 1))
            job = vision.plan("## Page 1\n\n![圖 1-1](d_assets/img-001.png)", out, "fake", [])
            vision.run([job], FakeClient(answer='類型：方塊圖\n\nA["x"] --> B["y"]\nB --> C["z"]'))
            self.assertIn('> ```mermaid\n> flowchart LR\n> A["x"] --> B["y"]\n> B --> C["z"]\n> ```', job.render()[0])


if __name__ == "__main__":
    unittest.main()
