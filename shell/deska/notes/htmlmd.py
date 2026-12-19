"""HTML → Markdown。

兩個用途：把舊版（0.5 以前）存成 HTML 的筆記轉成 Markdown；以及模型沒照規定、回了 HTML 時的保底轉換。
只認筆記用過的那一組標籤，其他標籤只留文字。
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

_VOID = {"br", "img", "hr", "meta", "link", "input"}
_SKIP = {"script", "style", "head", "title"}
_BLOCKS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "table", "pre", "figure", "details", "aside", "blockquote", "hr", "div", "section", "article"}
CALLOUT_LABELS = {"ai": "AI 補充", "warn": "注意", "key": "結論"}
CALLOUT_DEFAULT = "提示"
_INDENT = "    "  # 巢狀清單縮四格，項目清單與編號清單底下都認得


class _Node:
    def __init__(self, tag: str, attrs: dict[str, str] | None = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Any] = []  # _Node 或 str

    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    def text(self) -> str:
        return "".join(child if isinstance(child, str) else child.text() for child in self.children)

    def find(self, tag: str) -> "_Node | None":
        for child in self.children:
            if isinstance(child, _Node):
                if child.tag == tag:
                    return child
                found = child.find(tag)
                if found:
                    return found
        return None

    def find_all(self, tag: str) -> list["_Node"]:
        found = []
        for child in self.children:
            if isinstance(child, _Node):
                if child.tag == tag:
                    found.append(child)
                found.extend(child.find_all(tag))
        return found

    def elements(self) -> list["_Node"]:
        return [child for child in self.children if isinstance(child, _Node)]


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("body")
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, {name: value or "" for name, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def _image(node: _Node) -> str:
    src = node.attrs.get("src", "")
    alt = re.sub(r"[\[\]\r\n]", " ", node.attrs.get("alt", "")).strip()
    return f"![{alt}]({src})" if src else ""


def _inline(node: _Node) -> str:
    out = []
    for child in node.children:
        if isinstance(child, str):
            out.append(re.sub(r"\s+", " ", child))
            continue
        if child.tag in _SKIP:
            continue
        text = _inline(child)
        inner = text.strip()
        if child.tag in ("strong", "b"):
            out.append(f"**{inner}**" if inner else "")
        elif child.tag in ("em", "i"):
            out.append(f"*{inner}*" if inner else "")
        elif child.tag == "mark":
            out.append(f"=={inner}==" if inner else "")
        elif child.tag == "code":
            out.append(f"`{child.text()}`")
        elif child.tag == "a":
            href = child.attrs.get("href", "")
            out.append(f"[{text}]({href})" if href else text)
        elif child.tag == "br":
            out.append("\n")
        elif child.tag == "img":
            out.append(_image(child))
        elif child.tag in ("ul", "ol"):
            out.append("\n" + _list(child, 1))
        else:
            out.append(text)
    return "".join(out)


def _list(node: _Node, depth: int) -> str:
    lines = []
    todo = "todo" in node.classes()
    for index, item in enumerate(child for child in node.elements() if child.tag == "li"):
        if node.tag == "ol":
            mark = f"{index + 1}."
        elif todo or item.find("input") is not None:
            checked = "done" in item.classes() or any("checked" in box.attrs for box in item.find_all("input"))
            mark = "- [x]" if checked else "- [ ]"
        else:
            mark = "-"
        pad = _INDENT * (depth + 1)
        body = re.sub(r"\n(?! )", "\n" + pad, _inline(item).strip())
        lines.append(f"{_INDENT * depth}{mark} {body}")
    return "\n".join(lines)


def _cell(node: _Node) -> str:
    return _inline(node).strip().replace("|", "\\|").replace("\n", " ")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.split("\n"))


def _block(node: _Node) -> str:
    tag = node.tag
    if tag in _SKIP or tag == "h1":
        return ""
    if tag in ("h2", "h3", "h4", "h5", "h6"):
        return f"{'#' * int(tag[1])} {_inline(node).strip()}"
    if tag in ("ul", "ol"):
        return _list(node, 0)
    if tag == "pre":
        return "```\n" + node.text().rstrip("\n") + "\n```"
    if tag == "hr":
        return "---"
    if tag == "table":
        rows = [[_cell(cell) for cell in row.elements() if cell.tag in ("th", "td")] for row in node.find_all("tr")]
        rows = [row for row in rows if row]
        if not rows:
            return ""
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        lines = [f"| {' | '.join(rows[0])} |", f"| {' | '.join(['---'] * width)} |"]
        return "\n".join(lines + [f"| {' | '.join(row)} |" for row in rows[1:]])
    if tag == "figure":
        image = node.find("img")
        caption = node.find("figcaption")
        parts = [_image(image) if image else "", f"*{_inline(caption).strip()}*" if caption and _inline(caption).strip() else ""]
        return "\n\n".join(part for part in parts if part)
    if tag == "aside":
        label = next((CALLOUT_LABELS[name] for name in node.classes() if name in CALLOUT_LABELS), CALLOUT_DEFAULT)
        return _quote(f"**{label}**\n\n{_blocks(node)}")
    if tag == "blockquote":
        return _quote(_blocks(node))
    if tag == "details":
        summary = next((child for child in node.elements() if child.tag == "summary"), None)
        rest = _Node("div")
        rest.children = [child for child in node.children if child is not summary]
        return f"**{_inline(summary).strip() if summary else '詳細內容'}**\n\n{_blocks(rest)}".strip()
    if tag in ("div", "section", "article", "body"):
        return _blocks(node)
    return _inline(node).strip()


def _blocks(node: _Node) -> str:
    """區塊一個一段；散落在區塊之間的文字與行內標籤合成一段。"""
    parts: list[str] = []
    loose = _Node("p")

    def flush() -> None:
        text = _inline(loose).strip()
        if text:
            parts.append(text)
        loose.children = []

    for child in node.children:
        if isinstance(child, _Node) and child.tag in _BLOCKS:
            flush()
            block = _block(child)
            if block:
                parts.append(block)
        else:
            loose.children.append(child)
    flush()
    return "\n\n".join(parts)


def looks_like_html(text: str) -> bool:
    return bool(re.search(r"<(p|h2|h3|ul|ol|table|pre|aside|figure)\b[^>]*>", text, re.IGNORECASE))


def html_to_markdown(html: Any) -> str:
    tree = _Tree()
    tree.feed(str(html or ""))
    tree.close()
    return _blocks(tree.root).strip()
