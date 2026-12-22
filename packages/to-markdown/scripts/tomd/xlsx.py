"""xlsx 轉 Markdown。直接解析壓縮檔內的 XML，不依賴第三方套件。"""

import collections
import os
import re
import zipfile

from . import CONVERTER, mdutil, numfmt
from .ooxml import main_part, read_xml as _read_xml, rels as _rels

_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_MAX_FORMULA_GROUPS = 300   # 每張工作表最多列出這麼多組公式，超過的只計數並警告
# 公式裡的字串、帶引號的工作表名稱原樣保留；其餘比對儲存格、整欄、整列的參照
_FORMULA_TOKEN_RE = re.compile(
    r'''("(?:[^"]|"")*"|'(?:[^']|'')*')'''
    r"|(?<![A-Za-z0-9_.])(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})(?![A-Za-z0-9_(.])"
    r"|(?<![A-Za-z0-9_.$])(\$?)([A-Za-z]{1,3}):(\$?)([A-Za-z]{1,3})(?![A-Za-z0-9_(.$])"
    r"|(?<![A-Za-z0-9_.$])(\$?)(\d{1,7}):(\$?)(\d{1,7})(?![A-Za-z0-9_(.$])")


# ---------- 座標工具 ----------

def col_index(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n


def col_letters(n):
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _parse_ref(ref):
    match = _REF_RE.match(ref.replace("$", ""))
    return int(match.group(2)), col_index(match.group(1))


def _ref(row, col):
    return col_letters(col) + str(row)


# ---------- 公式 ----------

def _map_refs(formula, cell, column, row):
    """走過公式裡的每個參照，用 cell／column／row 的回傳值取代。字串與工作表名稱不動。"""
    def swap(match):
        if match.group(1):
            return match.group(1)
        if match.group(3):
            return cell(match.group(2), match.group(3).upper(), match.group(4), int(match.group(5)))
        if match.group(7):
            return "%s:%s" % (column(match.group(6), match.group(7).upper()),
                              column(match.group(8), match.group(9).upper()))
        return "%s:%s" % (row(match.group(10), int(match.group(11))),
                          row(match.group(12), int(match.group(13))))
    return _FORMULA_TOKEN_RE.sub(swap, formula)


def shift_formula(formula, d_row, d_col):
    """把公式從原本的格子搬到往下 d_row 列、往右 d_col 欄的格子（共用公式用）。$ 鎖定的部分不動。"""
    def col(lock, letters):
        if lock:
            return lock + letters
        moved = col_index(letters) + d_col
        return col_letters(moved) if moved >= 1 else "#REF!"

    def row(lock, number):
        if lock:
            return lock + str(number)
        return str(number + d_row) if number + d_row >= 1 else "#REF!"

    return _map_refs(formula, lambda cl, c, rl, r: col(cl, c) + row(rl, r), col, row)


def _formula_key(formula, row_no, col_no):
    """同一條規則往下或往右複製出來的公式，會得到相同的 key。"""
    def col(lock, letters):
        return "$" + letters if lock else "C[%d]" % (col_index(letters) - col_no)

    def row(lock, number):
        return "$%d" % number if lock else "R[%d]" % (number - row_no)

    return _map_refs(formula, lambda cl, c, rl, r: row(rl, r) + col(cl, c), col, row)


def _formula_groups(formulas):
    """把相同規則、連續排列的公式合成一組。回傳 [(第一格, 最後一格, 格數, 第一格的公式, 複製方向)]。"""
    keys = {pos: _formula_key(text, pos[0], pos[1]) for pos, text in formulas.items()}
    left = set(formulas)
    groups = []
    for d_row, d_col in ((1, 0), (0, 1)):
        for pos in sorted(left):
            if pos not in left or (pos[0] - d_row, pos[1] - d_col) in left and \
                    keys.get((pos[0] - d_row, pos[1] - d_col)) == keys[pos]:
                continue
            run = [pos]
            while True:
                nxt = (run[-1][0] + d_row, run[-1][1] + d_col)
                if nxt in left and keys[nxt] == keys[pos]:
                    run.append(nxt)
                else:
                    break
            if len(run) > 1 or (d_row, d_col) == (0, 1):
                groups.append((run[0], run[-1], len(run), formulas[run[0]],
                               (d_row, d_col) if len(run) > 1 else None))
                left.difference_update(run)
    groups.sort()
    return groups


# ---------- 公式用到哪些格子 ----------

_STRING_RE = re.compile(r'"(?:[^"]|"")*"')
_USED_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_.$'!])(?:('(?:[^']|'')+'|[A-Za-z0-9_.]+)!)?"
    r"(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})(?::(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7}))?(?![A-Za-z0-9_(.])")
_PLAIN_VALUE_RE = re.compile(r"^[-+]?[\d,.\s]*%?$")
_MAX_REF_NOTES = 8
_NOTE_VALUE_MAX = 40


def _block_of(sheet, row, col):
    if sheet.block_bounds is None:
        sheet.block_bounds = [_bounds(keys) for keys in _split_blocks(set(sheet.cells))]
    for r1, c1, r2, c2 in sheet.block_bounds:
        if r1 <= row <= r2 and c1 <= col <= c2:
            return r1, c1, r2, c2
    return None


def _text_at(sheet, row, col):
    """格子的文字；有超連結的格子取連結上的文字，不帶網址。"""
    return sheet.plain.get((row, col), sheet.cells.get((row, col), ""))


def _is_label(text):
    return bool(text) and not text.startswith("=") and not _PLAIN_VALUE_RE.match(text)


def _short(text):
    text = " ".join(text.split())
    return text if len(text) <= _NOTE_VALUE_MAX else text[:_NOTE_VALUE_MAX] + "…"


def _column_header(sheet, row, col):
    """這一格所在欄位的表頭文字；找不到回傳空字串。"""
    block = _block_of(sheet, row, col)
    if not block:
        return ""
    r1, c1, r2, c2 = block
    for r in range(r1, row):
        values = {sheet.cells.get((r, c), "") for c in range(c1, c2 + 1)} - {""}
        if c2 > c1 and len(values) == 1:
            continue    # 橫跨整張表的標題列
        text = _text_at(sheet, r, col)
        if _is_label(text):
            return _short(text)
        if text:
            break       # 第一列就是數值：這張表沒有表頭
    return ""


def _row_label(sheet, row, col):
    """這一格左邊最近的文字（例如「Tax」「合計」）；找不到回傳空字串。"""
    block = _block_of(sheet, row, col)
    if not block:
        return ""
    for c in range(col - 1, block[1] - 1, -1):
        text = _text_at(sheet, row, c)
        if _is_label(text):
            return _short(text)
    return ""


def _ref_notes(formula, sheet, sheets, direction=None):
    """說明公式裡每個參照指的是什麼：欄位的表頭，或那一格現在的值與旁邊的標題。

    direction 是這組公式複製的方向：(1, 0) 往下、(0, 1) 往右、None 表示只有一格。
    """
    notes = []
    for match in _USED_REF_RE.finditer(_STRING_RE.sub('""', formula)):
        prefix, col_lock, letters, row_lock, digits = match.group(1, 2, 3, 4, 5)
        target = sheet
        shown = ""
        if prefix:
            name = prefix[1:-1].replace("''", "'") if prefix.startswith("'") else prefix
            target = sheets.get(name)
            shown = "「%s」的 " % name
        if target is None:
            continue
        row, col = int(digits), col_index(letters)
        letters = letters.upper()
        if match.group(7):
            end_row, end_col = int(match.group(9)), col_index(match.group(7))
            span = "%s%d:%s%d" % (letters, row, match.group(7).upper(), end_row)
            if end_col == col:
                label = _column_header(target, row, col) or _column_header(target, end_row, col)
                note = "%s%s＝「%s」欄" % (shown, span, label) if label else ""
            elif end_row == row:
                label = _row_label(target, row, col)
                note = "%s%s＝「%s」那一列" % (shown, span, label) if label else ""
            else:
                note = ""
        elif direction == (1, 0) and not row_lock:
            label = _column_header(target, row, col)
            note = "%s%s 欄＝%s" % (shown, letters, label) if label else ""
        elif direction == (0, 1) and not col_lock:
            label = _row_label(target, row, col)
            note = "%s第 %d 列＝%s" % (shown, row, label) if label else ""
        else:
            value = _text_at(target, row, col)
            label = _row_label(target, row, col) or _column_header(target, row, col)
            parts = ["目前是 " + _short(value)] if value else ["目前是空的"]
            if label:
                parts.append("標題「%s」" % label)
            note = "%s%s%d：%s" % (shown, letters, row, "，".join(parts))
        if note and note not in notes:
            notes.append(note)
    if len(notes) > _MAX_REF_NOTES:
        notes = notes[:_MAX_REF_NOTES] + ["其餘 %d 個參照略" % (len(notes) - _MAX_REF_NOTES)]
    return notes


# ---------- 活頁簿層級 ----------

def _rich_text(node):
    """讀取字串節點的文字，略過注音標示。"""
    parts = []
    for child in node:
        if child.tag == "t":
            parts.append(child.text or "")
        elif child.tag == "r":
            parts.extend(t.text or "" for t in child.iter("t"))
    return "".join(parts)


def _shared_strings(archive, path):
    root = _read_xml(archive, path) if path else None
    if root is None:
        return []
    return [_rich_text(si) for si in root.iter("si")]


def _styles(archive, path):
    """回傳每個儲存格樣式對應的 (格式編號, 格式碼)。"""
    root = _read_xml(archive, path) if path else None
    if root is None:
        return []
    custom = {}
    for fmt in root.iter("numFmt"):
        custom[int(fmt.get("numFmtId"))] = fmt.get("formatCode", "")
    xfs = root.find("cellXfs")
    out = []
    for xf in (xfs if xfs is not None else []):
        fmt_id = int(xf.get("numFmtId", "0"))
        out.append((fmt_id, custom.get(fmt_id)))
    return out


# ---------- 工作表 ----------

class Sheet:
    def __init__(self, name):
        self.name = name
        self.cells = {}       # (列, 欄) -> 顯示文字，只放非空的格子
        self.merges = []      # (列1, 欄1, 列2, 欄2)
        self.comments = []    # (儲存格, 文字)
        self.images = []      # (列, 欄, 相對連結)
        self.uncached = 0     # 沒有計算結果的公式數量
        self.formulas = {}    # (列, 欄) -> 公式（不含開頭的等號）
        self.shapes = []      # (列, 欄, 文字)：文字方塊與圖案裡的文字
        self.charts = 0
        self.links = {}       # (列, 欄) -> 網址
        self.plain = {}       # 有連結的格子原本的文字
        self.block_bounds = None  # 各區塊的範圍，查表頭時才算


def _cell_text(cell, shared, styles, date1904, sheet):
    kind = cell.get("t", "n")
    value_node = cell.find("v")
    raw = value_node.text if value_node is not None and value_node.text else ""
    if kind == "inlineStr":
        node = cell.find("is")
        return _rich_text(node) if node is not None else ""
    if not raw:
        if cell.find("f") is not None:
            sheet.uncached += 1
        return ""
    if kind == "s":
        index = int(raw)
        return shared[index] if index < len(shared) else ""
    if kind == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if kind in ("str", "e", "d"):
        return raw
    style = int(cell.get("s", "0"))
    fmt_id, code = styles[style] if style < len(styles) else (0, None)
    return numfmt.format_number(raw, fmt_id, code, date1904)


def _load_sheet(archive, path, name, shared, styles, date1904, assets):
    root = _read_xml(archive, path)
    sheet = Sheet(name)
    if root is None:
        return sheet

    data = root.find("sheetData")
    next_row = 1
    shared_formulas = {}  # 共用公式的編號 -> (列, 欄, 公式)
    for row in (data if data is not None else []):
        row_no = int(row.get("r", next_row))
        next_row = row_no + 1
        next_col = 1
        for cell in row.iter("c"):
            ref = cell.get("r")
            col_no = _parse_ref(ref)[1] if ref else next_col
            next_col = col_no + 1
            text = _cell_text(cell, shared, styles, date1904, sheet)
            formula = _cell_formula(cell, row_no, col_no, shared_formulas)
            if formula:
                sheet.formulas[(row_no, col_no)] = formula
                if not text.strip():
                    # 沒有存計算結果（檔案由程式產生、沒用 Excel 開過）：格子裡直接放公式
                    text = "=" + formula
            if text.strip():
                sheet.cells[(row_no, col_no)] = text

    _apply_hyperlinks(archive, path, root, sheet)

    for merge in root.iter("mergeCell"):
        ref = merge.get("ref", "")
        if ":" not in ref:
            continue
        first, last = ref.split(":")
        r1, c1 = _parse_ref(first)
        r2, c2 = _parse_ref(last)
        sheet.merges.append((r1, c1, r2, c2))
        value = sheet.cells.get((r1, c1))
        if value is None:
            continue
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                sheet.cells[(r, c)] = value

    for rel_type, target in _rels(archive, path).values():
        if rel_type.endswith("/comments"):
            _load_comments(archive, target, sheet)
        elif rel_type.endswith("/drawing"):
            _load_images(archive, target, sheet, assets)
    return sheet


def _cell_formula(cell, row_no, col_no, shared_formulas):
    node = cell.find("f")
    if node is None or node.get("t") == "dataTable":
        return ""
    text = (node.text or "").strip()
    if node.get("t") == "shared" and node.get("si") is not None:
        if text:
            shared_formulas[node.get("si")] = (row_no, col_no, text)
        elif node.get("si") in shared_formulas:
            base_row, base_col, base = shared_formulas[node.get("si")]
            text = shift_formula(base, row_no - base_row, col_no - base_col)
    return text


def _apply_hyperlinks(archive, path, root, sheet):
    """儲存格上的超連結：把格子的文字改成 Markdown 連結。只連到活頁簿內其他位置的不處理。"""
    urls = {rel_id: target for rel_id, (rel_type, target)
            in _rels(archive, path, external=True).items() if rel_type.endswith("/hyperlink")}
    for node in root.iter("hyperlink"):
        url = urls.get(node.get("r:id"))
        if not url:
            continue
        if node.get("location"):
            url += "#" + node.get("location")
        first, _, last = node.get("ref", "").partition(":")
        try:
            r1, c1 = _parse_ref(first)
            r2, c2 = _parse_ref(last) if last else (r1, c1)
        except AttributeError:
            continue
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                text = sheet.cells.get((r, c), "")
                if text or (r1, c1) == (r2, c2):
                    sheet.links[(r, c)] = url
                    sheet.plain[(r, c)] = text or url
                    sheet.cells[(r, c)] = mdutil.link(text.replace("\n", " "), url)


def _load_comments(archive, path, sheet):
    root = _read_xml(archive, path)
    if root is None:
        return
    for comment in root.iter("comment"):
        node = comment.find("text")
        text = _rich_text(node).strip() if node is not None else ""
        if text:
            sheet.comments.append((comment.get("ref", ""), text))


def _load_images(archive, path, sheet, assets):
    root = _read_xml(archive, path)
    if root is None:
        return
    rels = _rels(archive, path)
    for anchor in root:
        if not anchor.tag.endswith("Anchor"):
            continue
        start = anchor.find("from")
        row = col = None
        if start is not None:
            row = int(start.findtext("row", "0")) + 1
            col = int(start.findtext("col", "0")) + 1
        for blip in anchor.iter("blip"):
            target = rels.get(blip.get("r:embed"))
            if not target:
                continue
            try:
                data = archive.read(target[1])
            except KeyError:
                continue
            link = assets.save(data, os.path.splitext(target[1])[1] or ".bin")
            sheet.images.append((row, col, link))
        for shape in anchor.iter("sp"):
            body = shape.find("txBody")
            lines = ["".join(t.text or "" for t in para.iter("t")).strip()
                     for para in (body.findall("p") if body is not None else [])]
            text = "\n".join(line for line in lines if line)
            if text:
                sheet.shapes.append((row, col, text))
        if next(anchor.iter("chart"), None) is not None:
            sheet.charts += 1


# ---------- 區塊偵測 ----------

def _groups(values):
    """把排序後的整數切成連續區段。"""
    out = []
    for value in sorted(values):
        if out and value == out[-1][1] + 1:
            out[-1][1] = value
        else:
            out.append([value, value])
    return out


def _split_blocks(keys, by_rows=True, depth=0):
    """以整列空白、整欄空白遞迴切開，回傳每個區塊的儲存格座標集合。"""
    if not keys:
        return []
    axis = 0 if by_rows else 1
    spans = _groups({key[axis] for key in keys})
    parts = [{key for key in keys if low <= key[axis] <= high} for low, high in spans]
    if len(parts) == 1 and depth > 0:
        return parts
    if depth >= 6:
        return parts
    out = []
    for part in parts:
        out.extend(_split_blocks(part, not by_rows, depth + 1))
    return out


def _bounds(keys):
    rows = [r for r, _ in keys]
    cols = [c for _, c in keys]
    return min(rows), min(cols), max(rows), max(cols)


def _render_block(sheet, keys, number, out, source_texts):
    r1, c1, r2, c2 = _bounds(keys)
    esc = mdutil.escape_cell
    cell = lambda r, c: sheet.cells.get((r, c), "")
    span = "%s:%s" % (_ref(r1, c1), _ref(r2, c2))

    if c1 == c2:
        # 只有一欄：視為說明文字
        out.append("### Text %d (%s)" % (number, span))
        for r in range(r1, r2 + 1):
            if cell(r, c1):
                out.append(esc(cell(r, c1)))
        return {"kind": "text", "range": span}

    out.append("### Table %d (%s)" % (number, span))
    grid = [[cell(r, c) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]
    merges = [(m_r1 - r1, m_c1 - c1, m_r2 - r1, m_c2 - c1)
              for m_r1, m_c1, m_r2, m_c2 in sheet.merges
              if m_r1 >= r1 and m_r2 <= r2 and m_c1 >= c1 and m_c2 <= c2]
    captions, header, rows = mdutil.render_grid(
        grid, merges, lambda c: "欄 " + col_letters(c1 + c))
    out.extend("**%s**" % text for text in captions)
    out.append(mdutil.table(header, rows))
    return {"kind": "table", "range": span, "rows": len(rows), "cols": len(header)}


def _render_sheet(sheet, out, source_texts, stats, sheets):
    out.append("## Sheet: %s" % sheet.name)
    if not (sheet.cells or sheet.images or sheet.shapes or sheet.charts):
        out.append("（空白工作表）")
        return

    blocks = _split_blocks(set(sheet.cells))
    blocks.sort(key=lambda keys: _bounds(keys)[:2])
    pending = list(sheet.images)
    for number, keys in enumerate(blocks, 1):
        stats.append(_render_block(sheet, keys, number, out, source_texts))
        r1, c1, r2, c2 = _bounds(keys)
        inside = [img for img in pending
                  if img[0] is not None and r1 <= img[0] <= r2 and c1 <= img[1] <= c2]
        for img in inside:
            pending.remove(img)
            # 貼在資料列上的圖（例如 bug 清單的截圖）：寫出它屬於哪一列，讀的人與看圖模型才知道圖在講什麼
            if c1 != c2 and img[0] > r1:
                pairs = ["%s：%s" % (mdutil.escape_cell(str(sheet.cells.get((r1, c), "")) or "欄 " + col_letters(c)),
                                    mdutil.escape_cell(str(sheet.cells[(img[0], c)])))
                         for c in range(c1, c2 + 1) if sheet.cells.get((img[0], c), "") != ""]
                if pairs:
                    out.append("**圖片所在列（第 %d 列）：** %s" % (img[0], "｜".join(pairs)))
            out.append("![圖片（錨定 %s）](%s)" % (_ref(img[0], img[1]), img[2]))

    for row, col, link in pending:
        where = "錨定 " + _ref(row, col) if row else "未錨定"
        out.append("![圖片（%s）](%s)" % (where, link))

    for row, col, text in sheet.shapes:
        where = "錨定 " + _ref(row, col) if row else "未錨定"
        out.append("**文字方塊（%s）：** %s" % (where, mdutil.escape_cell(text)))
        source_texts.extend(text.split("\n"))

    if sheet.charts:
        out.append("（此工作表含 %d 個圖表，資料尚未輸出）" % sheet.charts)

    if sheet.formulas:
        groups = _formula_groups(sheet.formulas)
        lines = []
        for first, last, count, formula, direction in groups[:_MAX_FORMULA_GROUPS]:
            code = "`=%s`" % formula.replace("\n", " ").replace("`", "'")
            own = _column_header(sheet, *first) if direction != (0, 1) else _row_label(sheet, *first)
            if direction is None:
                own = _row_label(sheet, *first) or own
            name = "（%s）" % own if own else ""
            notes = _ref_notes(formula, sheet, sheets, direction)
            if count == 1:
                line = "- %s%s：%s" % (_ref(*first), name, code)
            else:
                line = "- %s:%s%s：%s（共 %d 格，以 %s 為例，其餘各格依相對位置類推）" % (
                    _ref(*first), _ref(*last), name, code, count, _ref(*first))
            if notes:
                line += "\n  - 用到的格子：" + "；".join(mdutil.escape_cell(note) for note in notes)
            lines.append(line)
        if len(groups) > _MAX_FORMULA_GROUPS:
            lines.append("- （另有 %d 組公式沒有列出）" % (len(groups) - _MAX_FORMULA_GROUPS))
        out.append("**公式**（表格裡是計算結果，這裡是算法；每條公式下面說明它用到的格子是什麼）")
        out.append("\n".join(lines))

    if sheet.comments:
        out.append("**儲存格註解**")
        out.append("\n".join("- %s：%s" % (ref, mdutil.escape_cell(text))
                             for ref, text in sheet.comments))

    source_texts.extend(mdutil.escape_cell(text) for text in set(sheet.cells.values()))
    source_texts.extend(set(sheet.links.values()))


# ---------- 進入點 ----------

def convert(path, out_dir, options):
    name, stem = mdutil.names(path, options)
    assets = mdutil.AssetWriter(out_dir, stem)
    warnings = []

    with zipfile.ZipFile(path) as archive:
        book_path = main_part(archive, "xl/workbook.xml")
        book = _read_xml(archive, book_path)
        if book is None:
            raise ValueError("找不到活頁簿內容，檔案可能損毀或不是 xlsx")
        rels = _rels(archive, book_path)
        by_type = {rel_type.rsplit("/", 1)[-1]: target for rel_type, target in rels.values()}
        shared = _shared_strings(archive, by_type.get("sharedStrings"))
        styles = _styles(archive, by_type.get("styles"))
        props = book.find("workbookPr")
        date1904 = props is not None and props.get("date1904") in ("1", "true")

        names = [(node.get("name", ""), (node.text or "").strip()) for node in book.iter("definedName")
                 if not node.get("name", "").startswith("_xlnm.") and (node.text or "").strip()]

        sheets, skipped = [], []
        for node in book.iter("sheet"):
            sheet_name = node.get("name", "")
            hidden = node.get("state", "visible") != "visible"
            if hidden and not options.get("include_hidden_sheets"):
                skipped.append(sheet_name)
                continue
            target = rels.get(node.get("r:id"))
            if not target:
                continue
            sheets.append(_load_sheet(archive, target[1], sheet_name, shared,
                                      styles, date1904, assets))

    out = [mdutil.front_matter([
        ("source", name), ("type", "xlsx"), ("converter", CONVERTER),
        ("mode", options.get("mode", "fast")),
        ("sheets", [sheet.name for sheet in sheets]),
        ("hidden_sheets_skipped", skipped or None),
    ]), "# " + name]

    # 同一張圖在整本活頁簿出現 3 次以上：每張工作表都有的商標，不輸出
    uses = collections.Counter(link for sheet in sheets for _, _, link in sheet.images)
    images_skipped = 0
    for sheet in sheets:
        kept = [image for image in sheet.images if uses[image[2]] < 3]
        images_skipped += len(sheet.images) - len(kept)
        sheet.images = kept

    source_texts, stats = [], []
    by_name = {sheet.name: sheet for sheet in sheets}
    for sheet in sheets:
        _render_sheet(sheet, out, source_texts, stats, by_name)
        if sheet.uncached:
            warnings.append("工作表「%s」有 %d 個公式沒有儲存計算結果，該格改放公式本身"
                            % (sheet.name, sheet.uncached))
        if len(_formula_groups(sheet.formulas)) > _MAX_FORMULA_GROUPS:
            warnings.append("工作表「%s」的公式太多，只列出前 %d 組" % (sheet.name, _MAX_FORMULA_GROUPS))
        if sheet.charts:
            warnings.append("工作表「%s」有 %d 個圖表的資料沒有輸出" % (sheet.name, sheet.charts))
    if names:
        out.append("## 名稱定義")
        out.append("公式裡用到的名稱對應到這些範圍或算式：")
        lines = []
        for key, value in names:
            notes = _ref_notes(value, Sheet(""), by_name)
            lines.append("- %s：`%s`" % (key, value.replace("`", "'"))
                         + ("（%s）" % "；".join(mdutil.escape_cell(note) for note in notes) if notes else ""))
        out.append("\n".join(lines))

    tables = [item for item in stats if item["kind"] == "table"]
    return mdutil.Result(
        "\n\n".join(out) + "\n", warnings,
        {"sheets": len(sheets), "tables": len(tables),
         "rows": sum(item["rows"] for item in tables),
         "images": sum(len(sheet.images) for sheet in sheets), "images_skipped": images_skipped,
         "formulas": sum(len(sheet.formulas) for sheet in sheets),
         "links": sum(len(sheet.links) for sheet in sheets)},
        source_texts)
