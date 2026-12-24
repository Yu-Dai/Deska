"""pptx 轉 Markdown。直接解析壓縮檔內的 XML，不依賴第三方套件。

投影片截圖在 Windows 用已安裝的 PowerPoint 匯出；其他系統有 LibreOffice 與 PDF 套件時改用它們
（字型與版面可能和 PowerPoint 略有出入）。其餘功能不受限。
"""

import os
import shutil
import subprocess
import tempfile
import zipfile

from . import CONVERTER, mdutil
from .ooxml import all_text, main_part, read_xml, rels

_LINE_SHAPES = ("line", "straightConnector", "bentConnector", "curvedConnector")
_SKIP_PLACEHOLDERS = {"sldNum", "dt", "ftr", "hdr"}
_DIAGRAM_MIN_SHAPES = 4      # 自由文字圖案達到這個數量就視為圖解
_LABEL_MAX = 40
_LAYOUT_LABEL_MAX = 20
_LAYOUT_SHRINK = 0.1         # 判斷分列分欄時，每個物件各邊內縮的比例，容許邊緣稍微重疊
_PS_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "export_slides.ps1")


# ---------- 文字 ----------

def _paragraphs(body, links=None, found=None):
    """回傳 [(層級, 文字)]。

    links 是 {關聯編號: 網址}：有給時，帶超連結的文字輸出成 Markdown 連結。
    found 有給時，把遇到的 (文字, 網址) 記進去。
    """
    out = []
    for para in (body.findall("p") if body is not None else []):
        parts = []
        for node in para:
            if node.tag in ("r", "fld"):
                text = "".join(t.text or "" for t in node.findall("t"))
                props = node.find("rPr")
                click = props.find("hlinkClick") if props is not None else None
                url = (links or {}).get(click.get("r:id")) if click is not None else None
                if url and text.strip():
                    if found is not None:
                        found.append((text.strip(), url))
                    # 同一個連結被切成好幾段文字時接回一個
                    if parts and isinstance(parts[-1], tuple) and parts[-1][1] == url:
                        parts[-1] = (parts[-1][0] + text, url)
                    else:
                        parts.append((text, url))
                else:
                    parts.append(text)
            elif node.tag == "br":
                parts.append("\n")
        text = "".join(mdutil.link(part[0], part[1]) if isinstance(part, tuple) else part
                       for part in parts).strip()
        if text:
            ppr = para.find("pPr")
            out.append((int(ppr.get("lvl", "0")) if ppr is not None else 0, text))
    return out


def _hyperlinks(archive, path):
    """某個組件裡的外部連結：{關聯編號: 網址}。"""
    return {rel_id: target for rel_id, (rel_type, target)
            in rels(archive, path, external=True).items()
            if rel_type.endswith("/hyperlink")}


def _label(shape):
    if shape["paras"]:
        text = " ".join(shape["paras"][0][1].split())
        return text if len(text) <= _LABEL_MAX else text[:_LABEL_MAX] + "…"
    return "〔%s〕" % (shape["name"] or "無文字圖案")


# ---------- 座標 ----------

def _xfrm(node):
    """回傳 (x, y, w, h, flipH, flipV, 節點) 或 None。"""
    if node is None:
        return None
    off, ext = node.find("off"), node.find("ext")
    if off is None or ext is None:
        return None
    return (int(off.get("x", 0)), int(off.get("y", 0)),
            int(ext.get("cx", 0)), int(ext.get("cy", 0)),
            node.get("flipH") == "1", node.get("flipV") == "1", node)


def _group_transform(parent, xfrm_node):
    """群組內的圖案使用群組自己的座標系，這裡換算回投影片座標。"""
    geo = _xfrm(xfrm_node)
    ch_off = xfrm_node.find("chOff") if xfrm_node is not None else None
    ch_ext = xfrm_node.find("chExt") if xfrm_node is not None else None
    if geo is None or ch_off is None or ch_ext is None:
        return parent
    x, y, w, h = geo[:4]
    cx, cy = int(ch_off.get("x", 0)), int(ch_off.get("y", 0))
    cw, ch = int(ch_ext.get("cx", 0)) or 1, int(ch_ext.get("cy", 0)) or 1
    return lambda px, py: parent(x + (px - cx) * w / cw, y + (py - cy) * h / ch)


# ---------- 版面配置 ----------

def _cut(items, axis):
    """沿 axis（0 橫向、1 縱向）找出空隙，把物件切成數群，依座標排序。"""
    def span(item):
        low, high = item["bbox"][axis], item["bbox"][axis + 2]
        margin = (high - low) * _LAYOUT_SHRINK
        return low + margin, high - margin

    groups, edge = [], None
    for item in sorted(items, key=lambda it: span(it)[0]):
        low, high = span(item)
        if edge is None or low >= edge:
            groups.append([item])
            edge = high
        else:
            groups[-1].append(item)
            edge = max(edge, high)
    return groups


def _layout_tree(items, axis):
    """遞迴地交替切列與切欄。回傳 ("leaf", 物件)、("rows"|"cols"|"overlap", [子節點])。"""
    if len(items) == 1:
        return ("leaf", items[0])
    groups = _cut(items, axis)
    if len(groups) == 1:
        axis = 1 - axis
        groups = _cut(items, axis)
        if len(groups) == 1:
            ordered = sorted(items, key=lambda it: (it["bbox"][1], it["bbox"][0]))
            return ("overlap", [("leaf", item) for item in ordered])
    return ("rows" if axis == 1 else "cols", [_layout_tree(group, 1 - axis) for group in groups])


def _leaves(tree):
    if tree[0] == "leaf":
        return [tree[1]]
    return [item for child in tree[1] for item in _leaves(child)]


def _layout_text(tree):
    kind, body = tree
    if kind == "leaf":
        return body["label"]
    if kind == "overlap":
        return "〔重疊：%s〕" % "、".join(_layout_text(child) for child in body)
    return "〔%s：%s〕" % ("上→下" if kind == "rows" else "左→右",
                         "；".join(_layout_text(child) for child in body))


def _layout_lines(tree):
    """最外層每一列輸出一行，列內由左到右用 ｜ 分隔。"""
    rows = tree[1] if tree[0] == "rows" else [tree]
    lines = []
    for number, row in enumerate(rows, 1):
        cells = row[1] if row[0] == "cols" else [row]
        lines.append("- 第 %d 列：%s" % (number, " ｜ ".join(_layout_text(c) for c in cells)))
    return lines


def _position(bbox, slide_w, slide_h):
    """用九宮格與佔比描述物件在投影片上的位置。"""
    x1, y1, x2, y2 = bbox
    column = min(2, max(0, int((x1 + x2) / 2 * 3 // slide_w)))
    row = min(2, max(0, int((y1 + y2) / 2 * 3 // slide_h)))
    where = (("左上", "上方", "右上"), ("左側", "中央", "右側"), ("左下", "下方", "右下"))[row][column]
    return "%s，寬 %d%%、高 %d%%" % (
        where, round(min(x2 - x1, slide_w) * 100 / slide_w),
        round(min(y2 - y1, slide_h) * 100 / slide_h))


# ---------- 投影片解析 ----------

def _table_grid(tbl, links=None, found=None):
    grid, merges = [], []
    for r, row in enumerate(tbl.findall("tr")):
        line = []
        for c, cell in enumerate(row.findall("tc")):
            if cell.get("hMerge") == "1" and line:
                text = line[-1]
            elif cell.get("vMerge") == "1" and r > 0 and c < len(grid[r - 1]):
                text = grid[r - 1][c]
            else:
                text = "\n".join(t for _, t in _paragraphs(cell.find("txBody"), links, found))
                cols, rows = int(cell.get("gridSpan", "1")), int(cell.get("rowSpan", "1"))
                if cols > 1 or rows > 1:
                    merges.append((r, c, r + rows - 1, c + cols - 1))
            line.append(text)
        grid.append(line)
    if not grid or not grid[0]:
        return None
    width = max(len(line) for line in grid)
    for line in grid:
        line.extend([""] * (width - len(line)))
    return grid, merges


class _Slide:
    def __init__(self, archive, path, assets):
        self.archive = archive
        self.assets = assets
        self.rels = rels(archive, path)
        self.links = _hyperlinks(archive, path)
        self.found_links = []  # 這張投影片上所有的 (文字, 網址)
        self.comments = _comments(archive, self.rels)
        self.root = read_xml(archive, path)
        self.shapes = []      # 有文字或被連接的圖案
        self.lines = []       # 連接線與直線
        self.tables = []
        self.pictures = []    # {"alt", "link", "bbox"}
        self.smartart = []
        self.charts = 0
        self.frames = []      # 表格、圖表、SmartArt 的 {"label", "bbox"}，供版面配置使用
        self.hidden = self.root is not None and self.root.get("show") == "0"
        tree = self.root.find("cSld/spTree") if self.root is not None else None
        if tree is not None:
            self._walk(tree, lambda px, py: (px, py))

    def _bbox(self, xfrm_node, transform):
        geo = _xfrm(xfrm_node)
        if geo is None:
            return None, None
        x, y, w, h = geo[:4]
        x1, y1 = transform(x, y)
        x2, y2 = transform(x + w, y + h)
        return (x1, y1, x2, y2), geo

    def _walk(self, tree, transform):
        for node in tree:
            tag = node.tag
            if tag in ("AlternateContent", "Choice"):
                self._walk(node, transform)
            elif tag == "grpSp":
                group = node.find("grpSpPr")
                xfrm = group.find("xfrm") if group is not None else None
                self._walk(node, _group_transform(transform, xfrm))
            elif tag in ("sp", "cxnSp"):
                self._shape(node, transform)
            elif tag == "pic":
                self._picture(node, transform)
            elif tag == "graphicFrame":
                self._frame(node, transform)

    def _shape(self, node, transform):
        props = node.find("spPr")
        bbox, geo = self._bbox(props.find("xfrm") if props is not None else None, transform)
        c_nv = next(node.iter("cNvPr"), None)
        placeholder = next(node.iter("ph"), None)
        geom = props.find("prstGeom") if props is not None else None
        preset = geom.get("prst", "") if geom is not None else ""
        paras = _paragraphs(node.find("txBody"))
        rich = _paragraphs(node.find("txBody"), self.links, self.found_links)
        self._shape_link(c_nv, paras[0][1] if paras else "圖案")
        is_line = node.tag == "cxnSp" or (preset.startswith(_LINE_SHAPES) and not paras)

        if is_line:
            line = props.find("ln") if props is not None else None
            head = line.find("headEnd") if line is not None else None
            tail = line.find("tailEnd") if line is not None else None
            start = end = None
            if bbox and geo:
                x1, y1, x2, y2 = bbox
                flip_h, flip_v = geo[4], geo[5]
                start = (x2 if flip_h else x1, y2 if flip_v else y1)
                end = (x1 if flip_h else x2, y1 if flip_v else y2)
            st = next(node.iter("stCxn"), None)
            en = next(node.iter("endCxn"), None)
            self.lines.append({
                "start_id": st.get("id") if st is not None else None,
                "end_id": en.get("id") if en is not None else None,
                "start": start, "end": end,
                "head": head is not None and head.get("type", "none") != "none",
                "tail": tail is not None and tail.get("type", "none") != "none",
            })
            return

        self.shapes.append({
            "id": c_nv.get("id") if c_nv is not None else None,
            "name": c_nv.get("name", "") if c_nv is not None else "",
            "ph": placeholder.get("type", "body") if placeholder is not None else None,
            "bbox": bbox, "paras": paras, "rich": rich,
        })

    def _shape_link(self, c_nv, label):
        """整個圖案或圖片上的超連結（點圖案就開網頁的那種）。"""
        click = c_nv.find("hlinkClick") if c_nv is not None else None
        url = self.links.get(click.get("r:id")) if click is not None else None
        if url:
            self.found_links.append((label, url))

    def _picture(self, node, transform):
        props = node.find("spPr")
        bbox, _ = self._bbox(props.find("xfrm") if props is not None else None, transform)
        c_nv = next(node.iter("cNvPr"), None)
        alt = (c_nv.get("descr") or "").strip().replace("\n", " ") if c_nv is not None else ""
        self._shape_link(c_nv, alt or "圖片")
        for blip in node.iter("blip"):
            target = self.rels.get(blip.get("r:embed"))
            if not target:
                continue
            try:
                data = self.archive.read(target[1])
            except KeyError:
                continue
            link = self.assets.save(data, os.path.splitext(target[1])[1] or ".bin")
            self.pictures.append({"alt": alt or "圖片", "link": link, "bbox": bbox})
            break

    def _frame(self, node, transform):
        bbox, _ = self._bbox(node.find("xfrm"), transform)

        def place(label):
            if bbox:
                self.frames.append({"label": label, "bbox": bbox})

        tbl = next(node.iter("tbl"), None)
        if tbl is not None:
            parsed = _table_grid(tbl, self.links, self.found_links)
            if parsed:
                self.tables.append(parsed)
                place("表格 %d" % len(self.tables))
            return
        diagram = next(node.iter("relIds"), None)
        if diagram is not None:
            target = self.rels.get(diagram.get("r:dm"))
            data = read_xml(self.archive, target[1]) if target else None
            if data is not None:
                self.smartart.extend(" ".join(text.split()) for text in all_text(data))
                place("SmartArt")
            return
        if next(node.iter("chart"), None) is not None:
            self.charts += 1
            place("圖表 %d" % self.charts)

    # ---------- 連接關係 ----------

    def edges(self, tolerance):
        by_id = {shape["id"]: shape for shape in self.shapes if shape["id"]}
        candidates = [shape for shape in self.shapes
                      if shape["bbox"] and shape["paras"] and shape["ph"] is None]

        def nearest(point):
            best, best_dist = None, None
            for shape in candidates:
                x1, y1, x2, y2 = shape["bbox"]
                dx = max(x1 - point[0], 0, point[0] - x2)
                dy = max(y1 - point[1], 0, point[1] - y2)
                dist = (dx * dx + dy * dy) ** 0.5
                if dist <= tolerance and (best_dist is None or dist < best_dist):
                    best, best_dist = shape, dist
            return best

        out, unresolved = [], 0
        for line in self.diagram_lines():
            ends, guessed = [], False
            for key in ("start", "end"):
                shape = by_id.get(line[key + "_id"])
                if shape is None and line[key]:
                    shape = nearest(line[key])
                    guessed = guessed or shape is not None
                ends.append(shape)
            if ends[0] is None or ends[1] is None or ends[0] is ends[1]:
                unresolved += 1
                continue
            first, second = _label(ends[0]), _label(ends[1])
            if line["head"] and line["tail"]:
                arrow = "↔"
            elif line["head"]:
                first, second, arrow = second, first, "→"
            elif line["tail"]:
                arrow = "→"
            else:
                arrow = "—"
            text = "%s %s %s" % (first, arrow, second)
            if guessed:
                text += "（推測）"
            if text not in out:
                out.append(text)
        return out, unresolved

    def free_shapes(self, row_height):
        shapes = [s for s in self.shapes if s["ph"] is None and s["paras"]]
        def key(shape):
            if not shape["bbox"]:
                return (10 ** 9, 0)
            return (round(shape["bbox"][1] / row_height), shape["bbox"][0])
        return sorted(shapes, key=key)

    def layout(self, title):
        """依座標整理圖片與其他內容的相對位置。

        回傳 (依閱讀順序排好的圖片, 版面配置樹或 None, 位置不明或互相重疊的圖片數)。
        圖片會被編號並寫入 "label"。
        """
        placed = [p for p in self.pictures if p["bbox"]]
        lost = len(self.pictures) - len(placed)
        if not placed:
            for number, picture in enumerate(self.pictures, 1):
                picture["label"] = "圖 %d" % number
            return self.pictures, None, lost

        def short(shape):
            text = " ".join(shape["paras"][0][1].split())
            return text if len(text) <= _LAYOUT_LABEL_MAX else text[:_LAYOUT_LABEL_MAX] + "…"

        others = list(self.frames)
        free = [s for s in self.shapes if s["ph"] is None and s["paras"] and s["bbox"]]
        if self.is_diagram():
            # 圖解的圖案很多，合併成一塊，細節已經在「圖中文字」與「連接關係」
            boxes = [s["bbox"] for s in free] + [
                (min(l["start"][0], l["end"][0]), min(l["start"][1], l["end"][1]),
                 max(l["start"][0], l["end"][0]), max(l["start"][1], l["end"][1]))
                for l in self.diagram_lines() if l["start"] and l["end"]]
            if boxes:
                others.append({"label": "圖解", "bbox": (
                    min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))})
        else:
            others.extend({"label": "文字「%s」" % short(s), "bbox": s["bbox"]} for s in free)
        others.extend({"label": "內文「%s」" % short(s), "bbox": s["bbox"]}
                      for s in self.shapes
                      if s["ph"] and s["ph"] not in _SKIP_PLACEHOLDERS and s["paras"]
                      and s["bbox"] and s is not title)

        tree = _layout_tree(placed + others, 1)
        ordered = [item for item in _leaves(tree) if "link" in item]
        ordered += [p for p in self.pictures if not p["bbox"]]
        for number, picture in enumerate(ordered, 1):
            picture["label"] = "圖 %d" % number

        def overlapped(node):
            if node[0] == "leaf":
                return 0
            if node[0] == "overlap":
                return sum(1 for item in _leaves(node) if "link" in item)
            return sum(overlapped(child) for child in node[1])

        return ordered, (tree if len(placed) + len(others) >= 2 else None), lost + overlapped(tree)

    def overlays(self, picture):
        """疊在圖片上的標註：沒有文字的圖案（紅框、圈選）與線條（箭頭）。回傳 (圖案數, 線條數)。"""
        if not picture["bbox"]:
            return 0, 0
        x1, y1, x2, y2 = picture["bbox"]
        inside = lambda x, y: x1 <= x <= x2 and y1 <= y <= y2
        area = (x2 - x1) * (y2 - y1)
        shapes = 0
        for shape in self.shapes:
            box = shape["bbox"]
            if shape["ph"] is None and not shape["paras"] and box \
                    and inside((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) \
                    and (box[2] - box[0]) * (box[3] - box[1]) < area:
                shapes += 1
        lines = sum(1 for line in self.lines if line["start"] and line["end"]
                    and (inside(*line["start"]) or inside(*line["end"])))
        return shapes, lines

    def is_visual(self):
        """需要整頁截圖才看得懂的投影片：圖解，或有圖片、圖表、SmartArt。純文字與純表格頁不算。"""
        return self.is_diagram() or bool(self.pictures) or bool(self.charts) or bool(self.smartart)

    def diagram_lines(self):
        """組成圖解的線條。有一端落在圖片上的線是疊在圖片上的標註（箭頭），不算。"""
        def on_picture(point):
            return any(p["bbox"] and p["bbox"][0] <= point[0] <= p["bbox"][2]
                       and p["bbox"][1] <= point[1] <= p["bbox"][3] for p in self.pictures)
        return [line for line in self.lines
                if not (line["start"] and line["end"]
                        and (on_picture(line["start"]) or on_picture(line["end"])))]

    def is_diagram(self):
        free = [s for s in self.shapes if s["ph"] is None and s["paras"]]
        return bool(self.diagram_lines()) or len(free) >= _DIAGRAM_MIN_SHAPES


# ---------- 投影片截圖 ----------

def _render_libreoffice(path, assets, numbers, width, warnings):
    """沒有 PowerPoint 時的替代做法：LibreOffice 轉成 PDF，再把指定頁轉成圖。"""
    office = shutil.which("soffice") or shutil.which("libreoffice")
    try:
        import pypdfium2
    except ImportError:
        pypdfium2 = None
    if not office or pypdfium2 is None:
        warnings.append("這台電腦沒有 PowerPoint，也沒有 LibreOffice 加 PDF 套件，這次沒有產生投影片截圖"
                        "（%d 頁含圖解或圖片）" % len(numbers))
        return
    os.makedirs(assets.dir_path, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory() as work:
            # 複製成固定檔名，避免來源檔名含特殊字元時找不到輸出
            source = os.path.join(work, "deck" + os.path.splitext(path)[1])
            shutil.copyfile(path, source)
            subprocess.run([office, "--headless", "--convert-to", "pdf", "--outdir", work, source],
                           check=True, capture_output=True, timeout=600)
            document = pypdfium2.PdfDocument(os.path.join(work, "deck.pdf"))
            try:
                for number in numbers:
                    if number <= len(document):
                        page = document[number - 1]
                        page.render(scale=width / page.get_width()).to_pil().save(
                            os.path.join(assets.dir_path, "slide-%02d.png" % number), "PNG")
            finally:
                document.close()
    except Exception as error:
        warnings.append("用 LibreOffice 匯出投影片截圖失敗：%s" % error)


def _render(path, assets, numbers, width, warnings):
    """匯出指定投影片的整頁截圖。回傳 {編號: 相對連結}。"""
    if not numbers:
        return {}
    if os.name != "nt":
        _render_libreoffice(path, assets, numbers, width, warnings)
        return _rendered(assets, numbers)
    os.makedirs(assets.dir_path, exist_ok=True)
    env = dict(os.environ, TOMD_PPTX=os.path.abspath(path),
               TOMD_OUT=os.path.abspath(assets.dir_path),
               TOMD_SLIDES=",".join(str(n) for n in numbers), TOMD_WIDTH=str(width),
               TOMD_SCRIPT=_PS_SCRIPT)
    failed = False
    try:
        # 讓 PowerShell 自己把腳本檔讀進來執行。不從標準輸入餵：那樣是一行一行當成互動輸入處理，
        # 跨好幾行的 try/finally 區塊可能根本沒被執行，而且不會回報錯誤。也不用 -File：公司電腦常禁止執行腳本檔。
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "& ([scriptblock]::Create([IO.File]::ReadAllText($env:TOMD_SCRIPT, [Text.Encoding]::UTF8)))"],
            stdin=subprocess.DEVNULL, env=env, capture_output=True, text=True, errors="replace", timeout=600)
        if done.returncode != 0:
            failed = True
            detail = [line.strip() for line in (done.stderr or done.stdout or "").splitlines() if line.strip()]
            # PowerShell 的錯誤訊息第一行是原因，後面幾行是發生的位置
            warnings.append("PowerPoint 匯出截圖失敗：%s" % (detail[0] if detail else "未知原因（結束代碼 %d）" % done.returncode))
    except (OSError, subprocess.SubprocessError) as error:
        failed = True
        warnings.append("無法呼叫 PowerPoint 匯出截圖：%s" % error)
    rendered = _rendered(assets, numbers)
    missing = [n for n in numbers if n not in rendered]
    if missing and not failed:
        warnings.append("PowerPoint 沒有回報錯誤，但有 %d 張投影片的截圖沒有產生（第 %s 張）"
                        % (len(missing), _numbers_text(missing)))
    return rendered


def _numbers_text(numbers, limit=20):
    return "、".join(map(str, numbers[:limit])) + ("…" if len(numbers) > limit else "")


def _rendered(assets, numbers):
    out = {}
    for number in numbers:
        file_name = "slide-%02d.png" % number
        if os.path.exists(os.path.join(assets.dir_path, file_name)):
            out[number] = assets.dir_name + "/" + file_name
    return out


# ---------- 輸出 ----------

def _bullets(paras):
    if len(paras) == 1 and paras[0][0] == 0:
        return paras[0][1].replace("\n", "  \n")
    return "\n".join("  " * level + "- " + text.replace("\n", "<br>") for level, text in paras)


def _notes(archive, slide):
    for rel_type, target in slide.rels.values():
        if rel_type.endswith("/notesSlide"):
            root = read_xml(archive, target)
            if root is None:
                return "", []
            links = _hyperlinks(archive, target)
            lines, plain = [], []
            for shape in root.iter("sp"):
                placeholder = next(shape.iter("ph"), None)
                if placeholder is not None and placeholder.get("type") == "body":
                    body = shape.find("txBody")
                    lines.extend(text for _, text in _paragraphs(body, links, slide.found_links))
                    plain.extend(text for _, text in _paragraphs(body))
            return "  \n".join(lines), plain
    return "", []


def _comments(archive, slide_rels):
    """審閱註解的文字（舊式與新式兩種檔案格式都讀）。"""
    out = []
    for rel_type, target in slide_rels.values():
        if not rel_type.endswith("/comments"):
            continue
        root = read_xml(archive, target)
        for node in (root.iter("cm") if root is not None else []):
            old = node.find("text")
            body = node.find("txBody")
            text = (old.text or "") if old is not None else " ".join(t for _, t in _paragraphs(body))
            text = " ".join(text.split())
            if text:
                out.append(text)
    return out


def convert(path, out_dir, options):
    name, stem = mdutil.names(path, options)
    assets = mdutil.AssetWriter(out_dir, stem)
    warnings, source_texts = [], []

    with zipfile.ZipFile(path) as archive:
        pres_path = main_part(archive, "ppt/presentation.xml")
        pres = read_xml(archive, pres_path)
        if pres is None:
            raise ValueError("找不到簡報內容，檔案可能損毀或不是 pptx")
        pres_rels = rels(archive, pres_path)
        size = pres.find("sldSz")
        slide_w = int(size.get("cx", "9144000")) if size is not None else 9144000
        slide_h = int(size.get("cy", "6858000")) if size is not None else 6858000

        slides = []
        for item in pres.iter("sldId"):
            target = pres_rels.get(item.get("r:id"))
            if target:
                slide = _Slide(archive, target[1], assets)
                if slide.root is not None:
                    slide.notes, note_lines = _notes(archive, slide)
                    source_texts.extend(all_text(slide.root))
                    source_texts.extend(note_lines)
                    slides.append(slide)

    wanted = [n for n, slide in enumerate(slides, 1) if slide.is_visual()]
    rendered = {}
    if options.get("slide_images", True):
        rendered = _render(path, assets, wanted,
                           int(options.get("slide_image_width_px", 1600)), warnings)

    out = [mdutil.front_matter([
        ("source", name), ("type", "pptx"), ("converter", CONVERTER),
        ("mode", options.get("mode", "fast")), ("slides", len(slides)),
    ]), "# " + name]

    charts = 0
    unclear_slides = []
    overlay_slides = []       # 圖片上疊有標註，但沒有整頁截圖可以看
    missing_slides = []       # 應該有整頁截圖卻沒有產生
    for number, slide in enumerate(slides, 1):
        titles = [s for s in slide.shapes if s["ph"] in ("title", "ctrTitle") and s["paras"]]
        heading = "## Slide %d" % number
        if titles:
            heading += ": " + " ".join(" ".join(t.split()) for _, t in titles[0]["paras"])
        if slide.hidden:
            heading += "（隱藏）"
        out.append(heading)
        if number in rendered:
            out.append("![slide-%02d](%s)" % (number, rendered[number]))
        elif number in wanted and options.get("slide_images", True):
            # 應該有截圖卻沒有：寫在這一頁上，讀輸出檔的人才知道這頁少了東西，不會以為本來就只有這些
            out.append("> [這張投影片有圖片或圖解，應該附整頁截圖，但截圖沒有產生；圖片之間的位置關係與疊在圖上的標註在這裡看不到]")
            missing_slides.append(number)

        slide_start = len(out)
        for shape in slide.shapes:
            if shape["ph"] and shape["ph"] not in _SKIP_PLACEHOLDERS and shape["paras"] \
                    and shape not in titles[:1]:
                out.append(_bullets(shape["rich"]))

        free = slide.free_shapes(slide_h / 20)
        if slide.is_diagram():
            if free:
                texts = [" / ".join(text.replace("\n", " ") for _, text in s["paras"]) for s in free]
                out.append("**圖中文字：** " + "、".join(texts))
            edges, unresolved = slide.edges(slide_w * 0.025)
            if edges:
                out.append("**連接關係：** " + "；".join(edges))
            if unresolved:
                out.append("（另有 %d 條線無法判定連接對象）" % unresolved)
        else:
            for shape in free:
                out.append(_bullets(shape["rich"]))

        for grid, merges in slide.tables:
            if len(grid[0]) == 1:
                out.extend(line[0].replace("\n", "  \n") for line in grid if line[0])
                continue
            captions, header, rows = mdutil.render_grid(grid, merges)
            out.extend("**%s**" % caption for caption in captions)
            out.append(mdutil.table(header, rows))
        if slide.smartart:
            out.append("**SmartArt 文字：** " + "、".join(slide.smartart))
            source_texts.extend(slide.smartart)
        pictures, tree, unclear = slide.layout(titles[0] if titles else None)
        if unclear and number not in rendered:
            # 有整頁截圖的投影片，圖片怎麼疊、各在哪裡直接看截圖就知道，不需要提醒
            unclear_slides.append(number)
        if tree:
            out.append("**版面配置**（由上到下，同一列由左到右）：\n" + "\n".join(_layout_lines(tree)))
        for picture in pictures:
            shapes, lines = slide.overlays(picture)
            marks = ""
            if shapes or lines:
                marks = "；圖上疊有 " + "、".join(
                    text for text in (shapes and "%d 個圖案" % shapes, lines and "%d 條線" % lines) if text)
                marks += "，標註內容請看投影片截圖" if number in rendered else "，這裡沒有呈現"
                if number not in rendered and number not in overlay_slides:
                    overlay_slides.append(number)
            if (tree and picture["bbox"]) or marks:
                where = _position(picture["bbox"], slide_w, slide_h) if picture["bbox"] else "不明"
                out.append("**%s**（位置：%s%s）" % (picture["label"], where, marks))
            out.append("![%s](%s)" % (picture["alt"], picture["link"]))
        if slide.charts:
            charts += slide.charts
            out.append("（此頁含 %d 個圖表，資料尚未輸出）" % slide.charts)
        if slide.notes:
            out.append("**講者備註：** " + slide.notes)
        if slide.comments:
            out.append("**審閱註解**\n" + "\n".join("- " + text for text in slide.comments))
            source_texts.extend(slide.comments)
        # 標題、圖解裡的文字、圖片上的連結不會寫在原本的位置，統一補在這張投影片的最後
        written = "\n".join(out[slide_start:])
        loose = []
        for text, url in slide.found_links:
            if "(%s)" % url not in written and "(<%s>)" % url not in written \
                    and (text, url) not in loose:
                loose.append((text, url))
            source_texts.append(url)
        if loose:
            out.append("**連結：** " + "、".join(mdutil.link(text, url) for text, url in loose))

    if charts:
        warnings.append("共有 %d 個圖表的資料沒有輸出" % charts)

    result = mdutil.Result(
        "\n\n".join(out) + "\n", warnings,
        {"slides": len(slides), "visual_slides": len(wanted), "screenshots": len(rendered),
         "links": len({link for slide in slides for link in slide.found_links})},
        source_texts)
    if missing_slides:
        reason = next((w for w in warnings if "截圖" in w), "")
        result.notices.append(
            "這份簡報有 %d 張投影片應該附整頁截圖，但沒有產生（第 %s 張）。%s"
            "請把這件事和原因告訴使用者。要補上截圖，可以排除原因後重新轉檔，"
            "或請使用者在 PowerPoint 用「另存新檔」存成 PDF，再把那個 PDF 拿來轉。"
            % (len(missing_slides), _numbers_text(missing_slides), ("原因：%s。" % reason.rstrip("。")) if reason else "原因不明。"))
    if unclear_slides:
        pages = "、".join(map(str, unclear_slides[:20])) + ("…" if len(unclear_slides) > 20 else "")
        result.notices.append(
            "這份簡報有 %d 張投影片的圖片互相重疊或沒有位置資料（第 %s 張），而且這幾張沒有投影片截圖，"
            "轉出的「版面配置」無法完整表達這些圖片的相對位置。請提醒使用者打開輸出檔確認這幾張投影片；"
            "如果位置關係很重要，請使用者在 PowerPoint 用「另存新檔」存成 PDF，再把那個 PDF 拿來轉。"
            % (len(unclear_slides), pages))
    if overlay_slides:
        pages = "、".join(map(str, overlay_slides[:20])) + ("…" if len(overlay_slides) > 20 else "")
        result.notices.append(
            "這份簡報有 %d 張投影片在圖片上疊了紅框、箭頭之類的標註（第 %s 張），但這次沒有產生投影片截圖，"
            "標註的內容沒有出現在輸出。請提醒使用者打開輸出檔確認這幾張投影片；"
            "如果標註很重要，請使用者在 PowerPoint 用「另存新檔」存成 PDF，再把那個 PDF 拿來轉。"
            % (len(overlay_slides), pages))
    return result
