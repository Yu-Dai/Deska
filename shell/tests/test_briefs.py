"""由程式事先替模型準備好的資料：開始處理來源並讀完各段、取出頁面引用的原文。"""
import shutil
import subprocess

import pytest

from deska import briefs, ingest, paths

from test_ingest import PAGE, WIKI


@pytest.fixture
def kb_root(tmp_path):
    root = tmp_path / "kb"
    subprocess.run([shutil.which("node"), str(WIKI / "src" / "cli" / "kb.js"), "init", str(root), "--name", "lab", "--title", "實驗", "--description", "測試",
                    "--owner", "me", "--category", "test", "--confidentiality", "internal"], check=True, capture_output=True)
    for key, value in (("user.name", "Tester"), ("user.email", "tester@example.invalid")):
        subprocess.run(["git", "-C", str(root), "config", key, value], check=True)
    return root


def long_source(root, lines):
    body = "\n".join(f"第 {number} 行的內容" for number in range(lines))
    (root / "raw" / "long.md").write_text(f"# 長文件\n\n## 1. 鮑率\n\n鮑率由 BAUD 暫存器設定，位址 0x0C。\n\n{body}\n", encoding="utf-8")


def test_start_attaches_every_part_so_the_model_can_write_right_away(kb_root):
    long_source(kb_root, 700)
    started = briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=1_000_000)
    assert (started.parts, started.attached) == (3, 3)
    assert "第 1/3 段" in started.text and "第 2/3 段" in started.text and "第 3/3 段" in started.text and "第 699 行的內容" in started.text
    assert "全部 3 段都附在下面，不用再執行 kb ingest part。" in started.text
    assert "先讀 SCHEMA.md" not in started.text and "SCHEMA.md）附在最後，不用再讀。" in started.text
    assert started.text.count("下一步：") == 1 and started.text.endswith("下一步：在 wiki/ 寫好頁面後執行 kb ingest commit。")
    task = briefs.author_task("raw/long.md", started, briefs.schema_text(str(kb_root)))
    assert task.startswith("請把來源 `raw/long.md`") and "== SCHEMA.md" in task and "## 分類方式" in task


def test_start_leaves_parts_that_do_not_fit_to_the_model_and_says_which(kb_root):
    long_source(kb_root, 700)
    first = briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=1_000_000)
    ingest.kb(str(kb_root), "ingest", "abort")
    # 上限只夠放前兩段
    two_parts = first.text.index("== 來源內容 raw/long.md 第 3/3 段")
    started = briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=two_parts + 50)
    assert (started.parts, started.attached) == (3, 2)
    assert "第 3/3 段" not in started.text
    assert "下面附了第 1 到 2 段，其餘用 kb ingest part 3 讀取" in started.text
    assert started.text.endswith("下一步：kb ingest part 3 讀取下一段（共 3 段，前 2 段已經附在上面）。")


def test_long_source_is_split_into_relay_tasks_that_each_read_their_own_parts(kb_root):
    long_source(kb_root, 700)
    whole = briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=1_000_000)
    assert len(whole.chunks) == 1, "裝得下就一段對話做完，不接力"
    ingest.kb(str(kb_root), "ingest", "abort")
    # 上限只夠一段對話放一段原文
    started = briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=len(whole.head) + 6500)
    assert [(first, last) for first, last, _ in started.chunks] == [(1, 1), (2, 2), (3, 3)]
    first, middle, final = (briefs.relay_task("raw/long.md", started, index, "## 分類方式", written="- uart/long｜長文件｜summary｜摘要") for index in (1, 2, 3))
    assert first.startswith("請把來源 `raw/long.md`") and "你是第 1 段對話，負責來源的第 1 到 1 段" in first and "摘要頁（type: summary）由你寫" in first
    assert "第 1/3 段" in first and "第 2/3 段" not in first and "== 來源的章節 ==" in first and "== 頁面範本 ==" in first
    assert "4. 寫完就回報，不要執行 kb ingest commit。" in first and "它會檢查所有頁面" not in first
    assert middle.startswith("請接著整理來源 `raw/long.md`") and "第 2/3 段" in middle and "第 1/3 段（" not in middle
    assert "- uart/long｜長文件｜summary｜摘要" in middle and "不要執行 kb ingest commit：後面的對話會接著寫" in middle
    assert "你是最後一段：頁面都寫好後執行一次 kb ingest commit。沒有通過時不要自己修" in final and "4. 寫完執行：kb ingest commit" in final and "第 3/3 段" in final
    assert all("== SCHEMA.md" in task and "kb ingest part 2" not in task.split("== kb ingest start")[1] for task in (first, middle, final))


def test_start_refuses_a_source_that_is_too_long_and_leaves_nothing_in_progress(kb_root):
    long_source(kb_root, briefs.MAX_SOURCE_LINES + 10)
    with pytest.raises(briefs.BriefError, match="來源太長：共 .* 行，上限是 30000 行"):
        briefs.start_source(ingest.kb, str(kb_root), "raw/long.md", budget=1_000_000)
    assert not (kb_root / ".kb" / "ingest-state.json").exists()


def test_start_reports_why_kb_refused(kb_root):
    with pytest.raises(briefs.BriefError, match="kb ingest start raw/nope.md 沒有成功"):
        briefs.start_source(ingest.kb, str(kb_root), "raw/nope.md", budget=1_000_000)


def test_check_task_carries_the_page_and_every_passage_it_cites(kb_root):
    long_source(kb_root, 20)
    page = PAGE.format(stem="long").replace("  - raw/long.md#1. 鮑率\n", "  - raw/long.md#1. 鮑率\n  - raw/long.md:L8-L9\n  - raw/gone.md:L1-L2\n")
    (kb_root / "wiki" / "uart").mkdir(parents=True)
    (kb_root / "wiki" / "uart" / "long.md").write_text(page, encoding="utf-8")
    assert briefs.page_sources(page) == ["raw/long.md#1. 鮑率", "raw/long.md:L8-L9", "raw/gone.md:L1-L2"]

    task = briefs.check_task(ingest.kb, str(kb_root), "uart/long", "raw/long.md", budget=1_000_000, with_test=True)
    assert task.startswith("請對照原文檢查頁面 `wiki/uart/long.md`") and "== 頁面 wiki/uart/long.md ==" in task
    assert "== 引用 raw/long.md#1. 鮑率 指到的原文 ==" in task and "== 引用 raw/long.md:L8-L9 指到的原文 ==" in task and "第 1 行的內容" in task
    assert "== 引用 raw/gone.md:L1-L2：kb resolve 找不到這個位置 ==" in task, "指不到的引用要讓檢查的人看到"
    assert "kb test add --terms" in task and "--expect uart/long" in task

    small = briefs.check_task(ingest.kb, str(kb_root), "uart/long", "raw/long.md", budget=len(page) + 10, with_test=False)
    assert "這些引用的原文太長沒有附上，需要時用 kb resolve 讀：\n- raw/long.md#1. 鮑率" in small and "kb test add" not in small
    assert briefs.check_task(ingest.kb, str(kb_root), "uart/none", "raw/long.md", 1000, False) is None


def test_budget_follows_the_configured_context_length():
    assert briefs.budget_chars(None, None) == int(60_000 * 0.5 * 1.5)
    assert briefs.budget_chars(32_000, 4_000) == int((32_000 * 0.75 - 4_000) * 0.5 * 1.5)
    assert briefs.budget_chars(2_000, None) == briefs.MIN_BUDGET_CHARS


def test_files_are_attached_with_line_numbers_and_cut_files_say_so(tmp_path):
    (tmp_path / "a.c").write_text("int a;\nint b;\n", encoding="utf-8")
    (tmp_path / "big.c").write_text("\n".join(f"int v{number};" for number in range(2000)), encoding="utf-8")
    text = briefs.files_text(tmp_path, ["a.c", "big.c", "missing.c"], budget=6_000)
    assert "== raw/a.c（共 3 行）==\n    1  int a;" in text
    assert "== raw/big.c（共 2000 行，沒有附完：這裡只有第 1-" in text and "== raw/missing.c：讀不到" in text
