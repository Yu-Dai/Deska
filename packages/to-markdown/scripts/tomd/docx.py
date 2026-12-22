"""docx 轉 Markdown。直接解析壓縮檔內的 XML，不依賴第三方套件。"""

import os
import re
import zipfile

from . import CONVERTER, mdutil
from .ooxml import all_text, main_part, read_xml, rels

_HEADING_RE = re.compile(r"^(?:heading|標題)\s*(\d)", re.I)
_TOC_RE = re.compile(r"^(?:toc|目錄|table of figures)", re.I)
_SKIP_TAGS = {"pPr", "rPr", "del", "moveFrom", "delText", "annotationRef",
              "footnoteRef", "endnoteRef"}
_FIELD_LINK_RE = re.compile(r'HYPERLINK\s+"([^"]+)"(?:.*?\\l\s+"([^"]+)")?', re.S)
# 欄位做成的連結：先在文字裡放記號，整段轉完再換成 Markdown 連結
_FIELD_OPEN, _FIELD_CLOSE, _FIELD_END = "\x01", "\x02", "\x03"
_FIELD_RE = re.compile("\x01([^\x01\x02]*)\x02(\\d+)\x03")
_NOTE_KINDS = (("footnotes", "footnote", "", "註腳"), ("endnotes", "endnote", "e", "尾註"),
               ("comments", "comment", "c", "註解"))


def _field_url(instr):
    match = _FIELD_LINK_RE.search(instr or "")
    if not match:
        return ""
    return match.group(1) + ("#" + match.group(2) if match.group(2) else "")


class _Doc:
    def __init__(self, archive, path, assets):
        self.archive = archive
        self.assets = assets
        self.rels = rels(archive, path, external=True)
        self.styles = {}      # styleId -> {name, based, outline, num}
        self.bullets = {}     # (numId, ilvl) -> 是否為項目符號
        self.warnings = []
        self.images = 0
        self.links = []       # 輸出的外部網址（文字覆蓋檢查用）
        self.fields = []      # 還沒結束的欄位：每個是 {"instr", "url"}
        self.field_urls = []
        self.notes = {}       # 記號（例如 1、e1、c1）-> 內容
        self.note_order = []  # 內文裡出現過的記號，依出現順序
        self.note_texts = []
        by_type = {rel_type.rsplit("/", 1)[-1]: target
                   for rel_type, target in self.rels.values()}
        self._load_styles(by_type.get("styles"))
        self._load_numbering(by_type.get("numbering"))
        for part, tag, prefix, _ in _NOTE_KINDS:
            self._load_notes(by_type.get(part), tag, prefix)

    def _load_notes(self, path, tag, prefix):
        """註腳、尾註、註解各自在另一個檔案裡，裡面的連結也有自己的對照表。"""
        root = read_xml(self.archive, path) if path else None
        if root is None:
            return
        own, self.rels = self.rels, rels(self.archive, path, external=True)
        try:
            for node in root.iter(tag):
                if node.get("type") in ("separator", "continuationSeparator", "continuationNotice"):
                    continue
                lines = []
                for para in node.iter("p"):
                    extras = []
                    text = self.inline(para, extras).strip()
                    lines.extend(extras)
                    if text:
                        lines.append(text)
                if lines:
                    self.notes[prefix + node.get("id", "")] = " ".join(" ".join(lines).split())
                    self.note_texts.extend(all_text(node))
        finally:
            self.rels = own

    def _link(self, text, url):
        if url and text.strip() and "\n" not in text:
            self.links.append(url)
            return mdutil.link(text, url)
        return text

    def _note_mark(self, key):
        if key not in self.notes:
            return ""
        if key not in self.note_order:
            self.note_order.append(key)
        return "[^%s]" % key

    def _load_styles(self, path):
        root = read_xml(self.archive, path) if path else None
        for style in (root.iter("style") if root is not None else []):
            name = style.find("name")
            based = style.find("basedOn")
            ppr = style.find("pPr")
            outline = ppr.find("outlineLvl") if ppr is not None else None
            numpr = ppr.find("numPr") if ppr is not None else None
            self.styles[style.get("styleId")] = {
                "name": name.get("val", "") if name is not None else "",
                "based": based.get("val") if based is not None else None,
                "outline": int(outline.get("val")) if outline is not None else None,
                "num": numpr,
            }

    def _load_numbering(self, path):
        root = read_xml(self.archive, path) if path else None
        if root is None:
            return
        abstract = {}
        for node in root.iter("abstractNum"):
            levels = {}
            for lvl in node.iter("lvl"):
                fmt = lvl.find("numFmt")
                levels[int(lvl.get("ilvl", "0"))] = (
                    fmt is not None and fmt.get("val") == "bullet")
            abstract[node.get("abstractNumId")] = levels
        for num in root.iter("num"):
            ref = num.find("abstractNumId")
            levels = abstract.get(ref.get("val") if ref is not None else None, {})
            for ilvl, is_bullet in levels.items():
                self.bullets[(num.get("numId"), ilvl)] = is_bullet

    def style_chain(self, style_id):
        seen = 0
        while style_id in self.styles and seen < 10:
            yield self.styles[style_id]
            style_id = self.styles[style_id]["based"]
            seen += 1

    # ---------- 段落內容 ----------

    def _image(self, rel_id, alt):
        target = self.rels.get(rel_id)
        if not target:
            return ""
        try:
            data = self.archive.read(target[1])
        except KeyError:
            return ""
        link = self.assets.save(data, os.path.splitext(target[1])[1] or ".bin")
        self.images += 1
        return "![%s](%s)" % (alt or "圖片", link)

    def _graphic(self, node, extras):
        """處理圖片與文字方塊。圖片回傳成行內文字，文字方塊的段落放進 extras。"""
        alt = ""
        for props in node.iter("docPr"):
            alt = (props.get("descr") or "").strip().replace("\n", " ")
        parts = []
        for box in node.iter("txbxContent"):
            for para in box.iter("p"):
                text = self.inline(para, extras)
                if text.strip():
                    extras.append(text.strip())
        for blip in node.iter("blip"):
            parts.append(self._image(blip.get("r:embed"), alt))
        for image in node.iter("imagedata"):
            parts.append(self._image(image.get("r:id"), alt))
        return " ".join(part for part in parts if part)

    def inline(self, node, extras):
        """把段落或其子節點轉成一行文字。"""
        text = self._inline(node, extras)
        if _FIELD_CLOSE in text:
            text = _FIELD_RE.sub(lambda m: self._link(m.group(1), self.field_urls[int(m.group(2))]), text)
        return text.replace(_FIELD_OPEN, "").replace(_FIELD_CLOSE, "").replace(_FIELD_END, "")

    def _inline(self, node, extras):
        out = []
        for child in node:
            tag = child.tag
            if tag in _SKIP_TAGS:
                continue
            if tag == "t":
                out.append(child.text or "")
            elif tag in ("tab", "ptab"):
                out.append(" ")
            elif tag in ("br", "cr"):
                if child.get("type") not in ("page", "column"):
                    out.append("\n")
            elif tag == "noBreakHyphen":
                out.append("-")
            elif tag in ("drawing", "pict", "object"):
                out.append(self._graphic(child, extras))
            elif tag == "txbxContent":
                continue
            elif tag == "hyperlink":
                text = self._inline(child, extras)
                target = self.rels.get(child.get("r:id"))
                url = target[1] if target else ""
                if url and child.get("anchor"):
                    url += "#" + child.get("anchor")
                out.append(self._link(text, url))
            elif tag == "fldSimple":
                out.append(self._link(self._inline(child, extras), _field_url(child.get("instr"))))
            elif tag == "instrText":
                if self.fields:
                    self.fields[-1]["instr"] += child.text or ""
            elif tag == "fldChar":
                kind = child.get("fldCharType")
                if kind == "begin":
                    self.fields.append({"instr": "", "url": ""})
                elif kind == "separate" and self.fields:
                    self.fields[-1]["url"] = _field_url(self.fields[-1]["instr"])
                    if self.fields[-1]["url"]:
                        out.append(_FIELD_OPEN)
                elif kind == "end" and self.fields:
                    field = self.fields.pop()
                    if field["url"]:
                        self.field_urls.append(field["url"])
                        out.append("%s%d%s" % (_FIELD_CLOSE, len(self.field_urls) - 1, _FIELD_END))
            elif tag == "footnoteReference":
                out.append(self._note_mark(child.get("id", "")))
            elif tag == "endnoteReference":
                out.append(self._note_mark("e" + child.get("id", "")))
            elif tag == "commentReference":
                out.append(self._note_mark("c" + child.get("id", "")))
            else:
                out.append(self._inline(child, extras))
        return "".join(out)

    # ---------- 段落類型 ----------

    def classify(self, para):
        """回傳 (類型, 層級)。類型為 heading、title、toc、bullet、number、text。"""
        ppr = para.find("pPr")
        style_node = ppr.find("pStyle") if ppr is not None else None
        style_id = style_node.get("val") if style_node is not None else None
        chain = list(self.style_chain(style_id))
        names = [style["name"] for style in chain]

        if names and _TOC_RE.match(names[0]):
            return "toc", 0
        for name in names:
            match = _HEADING_RE.match(name)
            if match:
                return "heading", int(match.group(1))
        outline = ppr.find("outlineLvl") if ppr is not None else None
        level = int(outline.get("val")) if outline is not None else None
        if level is None:
            level = next((s["outline"] for s in chain if s["outline"] is not None), None)
        if level is not None and level < 9:
            return "heading", level + 1
        if names and names[0].lower() in ("title", "標題", "大標題"):
            return "title", 0

        numpr = ppr.find("numPr") if ppr is not None else None
        if numpr is None:
            numpr = next((s["num"] for s in chain if s["num"] is not None), None)
        if numpr is not None:
            num = numpr.find("numId")
            ilvl = numpr.find("ilvl")
            num_id = num.get("val") if num is not None else "0"
            depth = int(ilvl.get("val")) if ilvl is not None else 0
            if num_id != "0":
                bullet = self.bullets.get((num_id, depth), True)
                return ("bullet" if bullet else "number"), depth
        return "text", 0

    # ---------- 表格 ----------

    def cell_text(self, cell):
        lines = []
        for para in cell.iter("p"):
            extras = []
            text = self.inline(para, extras).strip()
            lines.extend(extras)
            if text:
                lines.append(text)
        return "\n".join(lines)

    def table(self, tbl):
        grid, merges, open_merge = [], [], {}
        for r, row in enumerate(tbl.findall("tr")):
            line, col = [], 0
            trpr = row.find("trPr")
            before = trpr.find("gridBefore") if trpr is not None else None
            for _ in range(int(before.get("val", "0")) if before is not None else 0):
                line.append("")
                col += 1
            cells = list(row.findall("tc"))
            for sdt in row.findall("sdt"):
                cells.extend(sdt.iter("tc"))
            for cell in cells:
                tcpr = cell.find("tcPr")
                span_node = tcpr.find("gridSpan") if tcpr is not None else None
                span = int(span_node.get("val", "1")) if span_node is not None else 1
                vmerge = tcpr.find("vMerge") if tcpr is not None else None
                continued = vmerge is not None and vmerge.get("val", "continue") == "continue"
                if continued and col in open_merge and r > 0 and col < len(grid[r - 1]):
                    text = grid[r - 1][col]
                    open_merge[col][1] = r
                else:
                    text = self.cell_text(cell)
                    if col in open_merge:
                        start, end, width = open_merge.pop(col)
                        if end > start:
                            merges.append((start, col, end, col + width - 1))
                    if vmerge is not None:
                        open_merge[col] = [r, r, span]
                if span > 1 and vmerge is None:
                    merges.append((r, col, r, col + span - 1))
                line.extend([text] * span)
                col += span
            grid.append(line)
        for col, (start, end, width) in open_merge.items():
            if end > start:
                merges.append((start, col, end, col + width - 1))
        if not grid:
            return None
        width = max(len(line) for line in grid)
        if width == 0:
            return None
        for line in grid:
            line.extend([""] * (width - len(line)))
        return grid, merges


def _blocks(doc, container, out, stats):
    """依原順序走過段落與表格。out 是 (類型, 文字) 的清單。"""
    for node in container:
        if node.tag == "p":
            kind, level = doc.classify(node)
            if kind == "toc":
                node.set("_skipped", "1")
                continue
            extras = []
            text = doc.inline(node, extras).strip()
            for extra in extras:
                out.append(("text", extra))
            if not text:
                continue
            if kind == "heading":
                out.append(("text", "#" * min(level + 1, 6) + " " + text.replace("\n", " ")))
            elif kind == "title":
                out.append(("text", "**%s**" % text.replace("\n", " ")))
            elif kind in ("bullet", "number"):
                marker = "- " if kind == "bullet" else "1. "
                out.append(("list", "  " * level + marker + text.replace("\n", "<br>")))
            else:
                out.append(("text", text.replace("\n", "  \n")))
        elif node.tag == "tbl":
            parsed = doc.table(node)
            if not parsed:
                continue
            grid, merges = parsed
            stats["tables"] += 1
            if len(grid[0]) == 1:
                # 單欄表格通常是版面用的外框，直接輸出內容
                for line in grid:
                    if line[0]:
                        out.append(("text", line[0].replace("\n", "  \n")))
                continue
            captions, header, rows = mdutil.render_grid(grid, merges)
            for caption in captions:
                out.append(("text", "**%s**" % caption))
            out.append(("text", mdutil.table(header, rows)))
        elif node.tag in ("sdt", "sdtContent", "AlternateContent", "Choice",
                          "ins", "customXml", "smartTag"):
            _blocks(doc, node, out, stats)


def convert(path, out_dir, options):
    name, stem = mdutil.names(path, options)
    assets = mdutil.AssetWriter(out_dir, stem)

    with zipfile.ZipFile(path) as archive:
        doc_path = main_part(archive, "word/document.xml")
        root = read_xml(archive, doc_path)
        if root is None or root.find("body") is None:
            raise ValueError("找不到文件內容，檔案可能損毀或不是 docx")
        doc = _Doc(archive, doc_path, assets)
        blocks, stats = [], {"tables": 0}
        _blocks(doc, root.find("body"), blocks, stats)

        # 文字覆蓋檢查用：獨立再掃一次所有文字節點（略過目錄與刪除的修訂）
        for para in root.iter("p"):
            if para.get("_skipped"):
                for node in list(para.iter("t")):
                    node.text = ""
        for deleted in list(root.iter("del")) + list(root.iter("moveFrom")):
            for node in deleted.iter("t"):
                node.text = ""
        source_texts = all_text(root)
        # 沒被引用到的註解不會輸出，也就不列入檢查
        if doc.note_order:
            source_texts += doc.note_texts
        source_texts += doc.links

    parts = [mdutil.front_matter([
        ("source", name), ("type", "docx"), ("converter", CONVERTER),
        ("mode", options.get("mode", "fast")),
    ]), "# " + name]
    body = ""
    previous = None
    for kind, text in blocks:
        joiner = "\n" if (kind == "list" and previous == "list") else "\n\n"
        body += (joiner if body else "") + text
        previous = kind
    if body:
        parts.append(body)
    for _, _, prefix, label in _NOTE_KINDS:
        keys = [key for key in doc.note_order if key[:1] == prefix or (not prefix and key[:1].isdigit())]
        if keys:
            parts.append("\n".join("[^%s]: %s%s" % (key, "" if label == "註腳" else label + "：", doc.notes[key])
                                   for key in keys))

    stats["paragraphs"] = len(blocks)
    stats["images"] = doc.images
    stats["links"] = len(doc.links)
    stats["notes"] = len(doc.note_order)
    return mdutil.Result("\n\n".join(parts) + "\n", doc.warnings, stats, source_texts)
