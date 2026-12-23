from deska import catalog
from deska.catalog import LEVEL_FULL, LEVEL_NAME, LEVEL_OUTLINE, Entry

INDEX = """# 範例 目錄

> 此檔由 `kb rebuild` 產生，請勿手動修改。

## gpio

- [[gpio/pin-mux]] 腳位多工（PINMUX） — DB1 的腳位功能選擇

## uart

- [[uart/baud-rate]] 鮑率計算 — UART0 鮑率的計算式
- [[uart/controller]] UART0 控制器 — 位址、時脈、四個暫存器
"""


def entry(name: str, pages: int, per_category: int = 20) -> Entry:
    categories: dict[str, list[str]] = {}
    for index in range(pages):
        categories.setdefault(f"cat{index // per_category}", []).append(f"- cat{index // per_category}/page-{index}：第 {index} 頁 — 這一頁的一句話摘要，長度和真實的摘要差不多")
    return Entry(name=name, title=f"{name} 知識庫", categories=categories)


def test_parse_index_keeps_id_title_and_summary():
    parsed = catalog.parse_index(INDEX)
    assert list(parsed) == ["gpio", "uart"]
    assert parsed["uart"] == ["- uart/baud-rate：鮑率計算 — UART0 鮑率的計算式", "- uart/controller：UART0 控制器 — 位址、時脈、四個暫存器"]


def test_small_knowledge_base_gets_full_catalog():
    small = Entry(name="demo", title="範例", categories=catalog.parse_index(INDEX))
    catalog.plan([small], catalog.budget_chars(32_000))
    assert small.level == LEVEL_FULL
    text = small.render()
    assert text.startswith("## 知識庫 demo：範例（共 3 頁）")
    assert "- uart/baud-rate：鮑率計算 — UART0 鮑率的計算式" in text


def test_large_knowledge_base_gets_outline_only():
    large = entry("big", 300)
    catalog.plan([large], catalog.budget_chars(128_000))
    assert large.level == LEVEL_OUTLINE, "超過 100 頁時，即使預算夠也只列分類"
    assert large.render() == "## 知識庫 big：big 知識庫（共 300 頁，頁面太多，這裡只列分類；用搜尋找頁面）\n分類：" + "、".join(f"cat{i}（20 頁）" for i in range(15))


def test_budget_downgrades_the_largest_first_and_never_overflows():
    entries = [entry("a", 20), entry("b", 90), entry("c", 60)]
    budget = 6_000
    catalog.plan(entries, budget)
    assert [item.level for item in entries] == [LEVEL_FULL, LEVEL_OUTLINE, LEVEL_FULL], "只降最大的那一個就夠了，其他保留完整目錄"
    assert sum(len(item.render()) for item in entries) <= budget

    for tiny_budget in (500, 120, 10):
        planned = catalog.plan([entry("a", 20), entry("b", 90), entry("c", 300, per_category=3)], tiny_budget)
        assert all(item.level != LEVEL_FULL for item in planned)
    assert all(item.level == LEVEL_NAME for item in catalog.plan([entry("a", 20), entry("b", 90)], 10))


def test_budget_follows_context_length():
    assert catalog.budget_chars(None) == 16_000
    assert catalog.budget_chars(32_000) == 9_600
    assert catalog.budget_chars(200_000) == 60_000


def test_knowledge_base_without_index_is_listed_by_name():
    missing = Entry(name="shared-kb", title="共享庫")
    catalog.plan([missing], 10_000)
    assert missing.level == LEVEL_NAME and missing.render() == "## 知識庫 shared-kb：共享庫（頁面沒有列在這裡；用搜尋找頁面）"


def test_shared_cache_path_matches_wiki_mcp(monkeypatch, tmp_path):
    from deska import kbmanager
    monkeypatch.setenv("LLM_WIKI_CACHE", str(tmp_path))
    kb = kbmanager.KnowledgeBase(name="x", kind="shared", target="//fileserver/share/kb/uart-driver.git", title="", confidentiality="", enabled=True, problem="", note="")
    # wiki MCP 的算法：<去掉 .git 的資料夾名>-<遠端路徑 sha1 的前 8 碼>。預期值是用 Node 的 crypto 算出來的。
    assert catalog._root_of(kb) == tmp_path / "uart-driver-f66a0354"
