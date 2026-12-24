"""把信件內文的 HTML 轉成 Markdown。只用 Python 內建功能。

針對 Outlook 與 Word 產生的 HTML 做了幾件事：
- 排版用的表格（只有一欄、只有一列、或表格裡還有表格）不當成表格，內容照順序輸出。
- Word 的清單是一段一段的 <p class=MsoListParagraph>，前面的符號換成 Markdown 的清單。
- 回覆時 Outlook 加在引用內容上方的分隔線換成 ---。
"""

import html.parser
import re

from . import mdutil

_VOID = {"br", "img", "hr", "meta", "link", "input", "col", "wbr", "area", "base", "source", "param"}
_SKIP = {"style", "script", "head", "title", "xml", "noscript", "template", "svg", "object"}
_BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table", "blockquote",
          "pre", "hr", "center", "section", "article", "header", "footer", "body", "html", "main",
          "dl", "dt", "dd", "address", "form", "figure", "figcaption", "tr", "td", "th", "tbody",
          "thead", "tfoot", "img", "nav", "aside", "fieldset"}
# 開新的這個標籤時，還開著的這些標籤要先關掉（HTML 允許省略結尾）
_IMPLIED_END = {"p": ({"p"}, {"td", "th", "li", "div", "blockquote", "table", "body"}),
                "li": ({"li"}, {"ul", "ol"}),
                "tr": ({"tr", "td", "th"}, {"table"}),
                "td": ({"td", "th"}, {"tr", "table"}),
                "th": ({"td", "th"}, {"tr", "table"})}
_SPACE_RE = re.compile(r"[ \t\r\n\f\u00a0]+")
# 清單前面的記號長得像編號（1.、a)、(2)、一、）才當成編號；其他都是項目符號（Word 用符號字型的字母當圓點）
_NUMBERING_RE = re.compile(r"^[(（]?[0-9A-Za-z一二三四五六七八九十]{1,3}[.)）、]$")
_SAME_LINK_RE = re.compile(r"\[([^\]\n]*)\]\(([^)\n]+)\)(\s*)\[([^\]\n]*)\]\(\2\)")
_LEVEL_RE = re.compile(r"level(\d+)")
_MARKER = "x-marker"


class _Node:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag, attrs=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children = []


class _TreeBuilder(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("body")
        self.stack = [self.root]

    def _open(self, tag, attrs):
        node = _Node(tag, {key: (value or "") for key, value in attrs})
        self.stack[-1].children.append(node)
        return node

    def handle_starttag(self, tag, attrs):
        if tag in _IMPLIED_END:
            closes, stops = _IMPLIED_END[tag]
            cut = None
            for index in range(len(self.stack) - 1, 0, -1):
                if self.stack[index].tag in stops:
                    break
                if self.stack[index].tag in closes:
                    cut = index
            if cut is not None:
                del self.stack[cut:]
        node = self._open(tag, attrs)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self._open(tag, attrs)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)

    def unknown_decl(self, data):
        # Word 的清單符號包在 <![if !supportLists]> ... <![endif]> 之間
        text = data.strip().strip("[]").lower()
        if text.startswith("if !supportlists"):
            self.stack.append(self._open(_MARKER, []))
        elif text == "endif":
            self.handle_endtag(_MARKER)

    def handle_comment(self, data):
        # 新版 Python 把 <![if ...]> 當成註解交過來；真正的註解內容比這長，不會誤判
        if len(data) < 30:
            self.unknown_decl(data)


def _hidden(node):
    style = node.attrs.get("style", "").replace(" ", "").lower()
    return "display:none" in style or "mso-hide:all" in style


def _reply_separator(node):
    style = node.attrs.get("style", "").replace(" ", "").lower()
    return node.tag == "div" and "border-top:solid" in style


class _Renderer:
    def __init__(self, image):
        self.image = image          # (src, alt) -> Markdown 圖片或空字串
        self.texts = []             # 文字覆蓋檢查用：每一個文字節點
        self.tables = 0
        self.links = 0

    # ---------- 行內 ----------

    def inline(self, node, pre=False):
        if isinstance(node, str):
            if pre:
                return node
            text = _SPACE_RE.sub(" ", node)
            if text.strip():
                self.texts.append(text.strip())
            return text
        tag = node.tag
        if tag in _SKIP or _hidden(node):
            return ""
        if tag == "br":
            return "\n"
        if tag == _MARKER:
            return ""
        body = "".join(self.inline(child, pre) for child in node.children)
        if tag in ("b", "strong"):
            return _wrap(body, "**")
        if tag in ("i", "em"):
            return _wrap(body, "*")
        if tag in ("code", "tt") and body.strip() and "`" not in body and "\n" not in body:
            return "`%s`" % body.strip()
        if tag == "a":
            url = node.attrs.get("href", "").strip()
            text = body.strip()
            if not text or not url or url.lower().startswith(("mailto:", "javascript:", "#")) or "\n" in text:
                return body
            self.links += 1
            lead = body[:len(body) - len(body.lstrip())]
            tail = body[len(body.rstrip()):]
            return lead + (text if text == url else mdutil.link(text, url)) + tail
        return body

    # ---------- 區塊 ----------

    def blocks(self, node):
        """回傳 [(種類, 文字)]。種類是 list 的相鄰區塊之間只換一行。"""
        out, run = [], []

        def flush():
            text = _tidy("".join(run))
            run.clear()
            if text:
                out.append(("p", text))

        for child in node.children:
            if isinstance(child, str) or child.tag not in _BLOCK:
                if not isinstance(child, str) and self._has_block(child):
                    flush()
                    out.extend(self.blocks(child))
                else:
                    run.append(self.inline(child))
                continue
            flush()
            out.extend(self.block(child))
        flush()
        return out

    def _has_block(self, node):
        """行內標籤（span、font、a）裡面包著區塊：Outlook 常這樣寫。"""
        for child in node.children:
            if not isinstance(child, str) and child.tag not in _SKIP and (
                    child.tag in _BLOCK or self._has_block(child)):
                return True
        return False

    def block(self, node):
        tag = node.tag
        if tag in _SKIP or _hidden(node):
            return []
        if tag == "img":
            text = self.image(node.attrs.get("src", ""), _SPACE_RE.sub(" ", node.attrs.get("alt", "")).strip())
            return [("p", text)] if text else []
        if tag == "hr":
            return [("p", "---")]
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = " ".join(_tidy("".join(self.inline(child) for child in node.children)).split())
            return [("p", "#" * int(tag[1]) + " " + text)] if text else []
        if tag == "pre":
            text = "".join(self.inline(child, pre=True) for child in node.children).strip("\n")
            self.texts.extend(line.strip() for line in text.split("\n") if line.strip())
            return [("p", "```\n%s\n```" % text)] if text.strip() else []
        if tag in ("ul", "ol"):
            return self._list(node)
        if tag == "table":
            return self._table(node)
        if tag == "blockquote":
            inner = _join(self.blocks(node))
            return [("p", "\n".join(("> " + line).rstrip() for line in inner.split("\n")))] if inner else []
        if tag == "p" and "msolistparagraph" in node.attrs.get("class", "").lower():
            return self._word_list_item(node)
        inner = self.blocks(node)
        if _reply_separator(node) and inner:
            inner.insert(0, ("p", "---"))
        return inner

    def _list(self, node):
        ordered = node.tag == "ol"
        try:
            number = int(node.attrs.get("start", "1"))
        except ValueError:
            number = 1
        lines = []
        for child in node.children:
            if isinstance(child, str) or child.tag != "li":
                continue
            mark = "%d. " % number if ordered else "- "
            number += 1
            inner = _join(self.blocks(child)) or ""
            pad = " " * len(mark)
            parts = inner.split("\n")
            lines.append(mark + parts[0])
            lines.extend((pad + part).rstrip() for part in parts[1:])
        # 清單項目之間不留空行
        text = "\n".join(line for line in lines if line.strip())
        return [("list", text)] if text else []

    def _word_list_item(self, node):
        marker = ""
        for child in _walk(node):
            if not isinstance(child, str) and child.tag == _MARKER:
                marker = "".join(text for text in _walk(child) if isinstance(text, str))
                break
        marker = _SPACE_RE.sub(" ", marker).strip()
        text = _tidy("".join(self.inline(child) for child in node.children))
        if not text:
            return []
        level = _LEVEL_RE.search(node.attrs.get("style", ""))
        indent = "  " * (max(1, int(level.group(1))) - 1 if level else 0)
        mark = marker + " " if _NUMBERING_RE.match(marker) else "- "
        lines = text.split("\n")
        pad = indent + " " * len(mark)
        return [("list", "\n".join([indent + mark + lines[0]] + [pad + line for line in lines[1:]]))]

    def _table(self, node):
        rows = []
        for child in _table_rows(node):
            cells = [cell for cell in child.children
                     if not isinstance(cell, str) and cell.tag in ("td", "th")]
            if cells:
                rows.append(cells)
        if not rows:
            return self.blocks(node)
        width = max(sum(_span(cell, "colspan") for cell in row) for row in rows)
        nested = any(not isinstance(item, str) and item.tag == "table"
                     for row in rows for cell in row for item in _walk(cell))
        if nested or width < 2 or len(rows) < 2:
            out = []
            for row in rows:
                for cell in row:
                    out.extend(self.blocks(cell))
            return out

        # 資料表格：合併的儲存格把內容填滿每一格
        grid = [[None] * width for _ in rows]
        for r, row in enumerate(rows):
            c = 0
            for cell in row:
                while c < width and grid[r][c] is not None:
                    c += 1
                if c >= width:
                    break
                text = mdutil.escape_cell(_join(self.blocks(cell)).replace("\n\n", "\n"))
                for dr in range(_span(cell, "rowspan")):
                    for dc in range(_span(cell, "colspan")):
                        if r + dr < len(rows) and c + dc < width:
                            grid[r + dr][c + dc] = text
                c += _span(cell, "colspan")
        grid = [[cell or "" for cell in row] for row in grid]
        grid = [row for row in grid if any(row)]
        if len(grid) < 2:
            return [("p", " ".join(cell for row in grid for cell in row if cell))] if grid else []
        self.tables += 1
        header = [cell or "欄 %d" % (index + 1) for index, cell in enumerate(grid[0])]
        return [("p", mdutil.table(header, grid[1:]))]


def _walk(node):
    for child in node.children:
        yield child
        if not isinstance(child, str):
            yield from _walk(child)


def _table_rows(node):
    for child in node.children:
        if isinstance(child, str):
            continue
        if child.tag == "tr":
            yield child
        elif child.tag in ("thead", "tbody", "tfoot"):
            yield from _table_rows(child)


def _span(cell, name):
    try:
        return max(1, min(int(cell.attrs.get(name, "1")), 200))
    except ValueError:
        return 1


def _wrap(text, mark):
    """加粗體或斜體的記號。前後的空白要留在記號外面，跨行的不加。"""
    core = text.strip()
    if not core or "\n" in core or core.startswith(mark[0]):
        return text
    lead = text[:len(text) - len(text.lstrip())]
    tail = text[len(text.rstrip()):]
    return lead + mark + core + mark + tail


def _tidy(text):
    # 同一個連結被拆成相鄰的兩段（中英文各一段）時合回一個
    while True:
        merged = _SAME_LINK_RE.sub(lambda m: "[%s%s%s](%s)" % (m.group(1), m.group(3), m.group(4), m.group(2)), text)
        if merged == text:
            break
        text = merged
    lines = [" ".join(line.split()) for line in text.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    out = []
    for line in lines:           # 連續的空行（<br><br>）只留一個
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out)


def _join(blocks):
    text = ""
    previous = None
    for kind, block in blocks:
        text += ("\n" if kind == "list" and previous == "list" else "\n\n") if text else ""
        text += block
        previous = kind
    return text


def convert(source, image=None):
    """回傳 (Markdown, 來源的文字節點清單, 統計)。image 是處理 <img> 的函式。"""
    builder = _TreeBuilder()
    builder.feed(source)
    builder.close()
    renderer = _Renderer(image or (lambda src, alt: ""))
    markdown = _join(renderer.blocks(builder.root))
    return markdown, renderer.texts, {"tables": renderer.tables, "links": renderer.links}
