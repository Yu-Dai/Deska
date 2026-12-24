"""Outlook 信件內文用到的 RTF 處理：解壓縮、取出包在 RTF 裡的 HTML、把一般的 RTF 轉成文字。

Outlook 存信時，內文常常只有一份「壓縮過的 RTF」。這份 RTF 有三種：
- 原本是 HTML 的信：HTML 被包在 RTF 裡（\\fromhtml1），要把 HTML 原樣取回來。
- 原本是純文字的信（\\fromtext）。
- 真的用 RTF 格式寫的信（Outlook 的「RTF 格式」）：取出段落與表格。
"""

import struct

from . import mdutil

# 壓縮字典一開始就放好的內容（格式規定的固定字串）
_PREBUF = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss "
           b"\\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier"
           b"{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")
_COMPRESSED, _PLAIN = 0x75465A4C, 0x414C454D

# 字型的 charset 編號 -> Windows 字碼頁
_CHARSETS = {0: 1252, 2: 1252, 77: 10000, 128: 932, 129: 949, 130: 1361, 134: 936, 136: 950,
             161: 1253, 162: 1254, 163: 1258, 177: 1255, 178: 1256, 186: 1257, 204: 1251,
             222: 874, 238: 1250}
# 這些群組的內容不是內文
_SKIP_DEST = {"colortbl", "stylesheet", "info", "pict", "object", "header", "footer", "headerl",
              "headerr", "headerf", "footerl", "footerr", "footerf", "footnote", "themedata",
              "colorschememapping", "datastore", "latentstyles", "xmlnstbl", "listtable",
              "listoverridetable", "rsidtbl", "generator", "mmathPr", "nonshppict", "shppict"}
_CHARS = {"par": "\n", "line": "\n", "sect": "\n", "page": "\n", "tab": "\t",
          "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
          "bullet": "•", "endash": "–", "emdash": "—", "emspace": " ", "enspace": " "}
_BULLETS = set("·•◦▪■□●○§Øüvo-–*\uf0b7\uf0a7\uf0d8\uf0fc\uf076\ufffd")


def decompress(data):
    """解開壓縮的 RTF（Outlook 的 PR_RTF_COMPRESSED）。"""
    if len(data) < 16:
        raise ValueError("壓縮的內文不完整")
    comp_size, raw_size, kind, _ = struct.unpack_from("<IIII", data, 0)
    if kind == _PLAIN:
        return data[16:16 + raw_size]
    if kind != _COMPRESSED:
        raise ValueError("內文的壓縮格式不認得")
    window = bytearray(4096)
    window[:len(_PREBUF)] = _PREBUF
    write = len(_PREBUF)
    out = bytearray()
    pos, end = 16, min(len(data), comp_size + 4)
    while pos < end:
        control = data[pos]
        pos += 1
        for bit in range(8):
            if pos >= end:
                break
            if control & (1 << bit):
                if pos + 1 >= end:
                    return bytes(out[:raw_size])
                ref = (data[pos] << 8) | data[pos + 1]
                pos += 2
                offset, length = ref >> 4, (ref & 0xF) + 2
                if offset == write:      # 結束記號
                    return bytes(out[:raw_size])
                for _ in range(length):
                    byte = window[offset]
                    offset = (offset + 1) % 4096
                    out.append(byte)
                    window[write] = byte
                    write = (write + 1) % 4096
            else:
                byte = data[pos]
                pos += 1
                out.append(byte)
                window[write] = byte
                write = (write + 1) % 4096
    return bytes(out[:raw_size])


def _tokens(data):
    """把 RTF 切成 (種類, 值, 參數)。種類：{ } word（控制字）sym（控制符號）hex text bin。"""
    pos, size = 0, len(data)
    while pos < size:
        byte = data[pos]
        if byte == 0x7B:
            pos += 1
            yield "{", None, None
        elif byte == 0x7D:
            pos += 1
            yield "}", None, None
        elif byte == 0x5C:
            pos += 1
            if pos >= size:
                return
            char = data[pos]
            if 0x41 <= char <= 0x5A or 0x61 <= char <= 0x7A:
                start = pos
                while pos < size and (0x41 <= data[pos] <= 0x5A or 0x61 <= data[pos] <= 0x7A):
                    pos += 1
                word = data[start:pos].decode("ascii")
                start = pos
                if pos < size and data[pos] == 0x2D:
                    pos += 1
                while pos < size and 0x30 <= data[pos] <= 0x39:
                    pos += 1
                digits = data[start:pos]
                param = int(digits) if digits not in (b"", b"-") else None
                if pos < size and data[pos] == 0x20:
                    pos += 1
                if word == "bin" and param and param > 0:
                    yield "bin", data[pos:pos + param], None
                    pos += param
                else:
                    yield "word", word, param
            elif char == 0x27:
                try:
                    value = int(data[pos + 1:pos + 3], 16)
                except ValueError:
                    value = None
                pos += 3
                if value is not None:
                    yield "hex", value, None
            else:
                pos += 1
                yield "sym", chr(char), None
        elif byte in (0x0D, 0x0A, 0x00):
            pos += 1
        else:
            start = pos
            while pos < size and data[pos] not in (0x7B, 0x7D, 0x5C, 0x0D, 0x0A, 0x00):
                pos += 1
            yield "text", data[start:pos], None


def _codec(codepage):
    name = "mac_roman" if codepage == 10000 else "cp%d" % codepage
    try:
        b"".decode(name)
    except LookupError:
        name = "cp1252"
    return name


class _State:
    __slots__ = ("font", "uc", "skip", "htmltag", "htmlrtf", "fonttbl", "marker", "intbl")

    def __init__(self, other=None):
        for key in self.__slots__:
            setattr(self, key, getattr(other, key) if other else None)
        if other is None:
            self.uc = 1
        self.marker = False


class _Extractor:
    """走過整份 RTF，依模式收集輸出。mode：html（取回包在裡面的 HTML）或 text（一般 RTF）。"""

    def __init__(self, data):
        self.data = data
        self.codepage = 1252
        self.fonts = {}          # 字型編號 -> 字碼頁
        self.mode = "text"
        self.out = []            # html 模式：字串片段
        self.blocks = []         # text 模式：("p", 文字) 或 ("table", 列的清單)
        self.para, self.row, self.rows = [], [], []
        self.pending = bytearray()
        self.pending_codec = "cp1252"
        self.marker_text = []

    # ---------- 輸出 ----------

    def _flush(self):
        if self.pending:
            text = bytes(self.pending).decode(self.pending_codec, errors="replace")
            self.pending = bytearray()
            self._emit(text)

    def _emit(self, text):
        (self.out if self.mode == "html" else self.para).append(text)

    def _bytes(self, raw, state):
        codec = _codec(self.fonts.get(state.font, self.codepage))
        if self.pending and codec != self.pending_codec:
            self._flush()
        self.pending_codec = codec
        self.pending.extend(raw)

    def _end_para(self):
        text = "".join(self.para).strip("\n ")
        self.para = []
        if text:
            self.blocks.append(("p", text))

    def _end_table(self):
        if self.rows:
            self.blocks.append(("table", self.rows))
            self.rows = []

    # ---------- 主流程 ----------

    def run(self):
        head = self.data[:4000]
        if b"\\fromhtml" in head:
            self.mode = "html"
        state = _State()
        stack = []
        after_unicode = 0        # \u 後面要跳過的替代字元數
        star = False             # 剛讀到 \*：下一個控制字是「可以忽略」的群組
        first = False            # 群組開頭的第一個控制字決定這個群組是什麼
        for kind, value, param in _tokens(self.data):
            if kind == "{":
                self._flush()
                stack.append(state)
                state = _State(state)
                star, first, after_unicode = False, True, 0
                continue
            if kind == "}":
                self._flush()
                if state.marker:
                    self._close_marker()
                if stack:
                    state = stack.pop()
                star = first = False
                after_unicode = 0
                continue
            if kind == "bin":
                continue

            if kind == "word":
                was_first, first = first, False
                if star or was_first:
                    known = self._destination(value, param, state, star)
                    star = False
                    if known:
                        continue
                if state.fonttbl:
                    if value == "f":
                        state.font = param
                    elif value == "fcharset" and param in _CHARSETS:
                        self.fonts[state.font] = _CHARSETS[param]
                    elif value == "cpg" and param:
                        self.fonts[state.font] = param
                    continue
                if value == "ansicpg" and param:
                    self.codepage = param
                elif value == "uc":
                    state.uc = param if param is not None else 1
                elif value == "f":
                    self._flush()
                    state.font = param
                elif value == "htmlrtf":
                    self._flush()
                    state.htmlrtf = param != 0
                elif state.skip or (self.mode == "html" and state.htmlrtf and not state.htmltag):
                    pass
                elif value == "u" and param is not None:
                    self._flush()
                    self._emit(chr(param + 65536 if param < 0 else param))
                    after_unicode = state.uc
                elif value in _CHARS:
                    self._flush()
                    self._char(value, state)
                elif self.mode == "text" and value in ("intbl", "pard", "cell", "row"):
                    self._flush()
                    self._layout(value, state)
                continue

            first = False
            if kind == "sym":
                if value == "*":
                    star = True
                    continue
                star = False
                if state.skip or state.fonttbl or (self.mode == "html" and state.htmlrtf and not state.htmltag):
                    continue
                if after_unicode:
                    after_unicode -= 1
                    continue
                self._flush()
                if value in "{}\\":
                    self._emit(value)
                elif value == "~":
                    self._emit("\u00a0")
                elif value == "_":
                    self._emit("-")
                elif value in "\r\n":
                    self._char("par", state)
                continue

            star = False
            if state.skip or state.fonttbl or (self.mode == "html" and state.htmlrtf and not state.htmltag):
                continue
            if kind == "hex":
                if after_unicode:
                    after_unicode -= 1
                    continue
                self._bytes(bytes([value]), state)
            elif kind == "text":
                if after_unicode:
                    drop = min(after_unicode, len(value))
                    after_unicode -= drop
                    value = value[drop:]
                if value:
                    self._bytes(value, state)
        self._flush()
        if self.mode == "html":
            return "html", _fix_surrogates("".join(self.out))
        self._end_para()
        self._end_table()
        return "text", self.blocks

    def _destination(self, word, param, state, star):
        """群組開頭的控制字。回傳 True 表示已經處理完。"""
        if word == "fonttbl":
            state.fonttbl = True
            return True
        if word == "htmltag" and self.mode == "html":
            state.htmltag = True
            state.htmlrtf = False
            return True
        if word in ("pntext", "listtext") and self.mode == "text":
            state.marker = True
            self.marker_text = []
            self.para, self._saved = self.marker_text, self.para
            return True
        if word in _SKIP_DEST or (star and word not in ("htmltag",)):
            # 標了 \* 的群組：不認得就整個略過（這是 RTF 的規定）
            state.skip = True
            return True
        return False

    def _close_marker(self):
        """清單符號（給舊版軟體看的文字）：符號換成「- 」，編號保留。"""
        text = _fix_surrogates("".join(self.marker_text)).strip()
        self.para = self._saved
        if not text:
            return
        self.para.append("- " if all(ch in _BULLETS for ch in text) else text + " ")

    def _char(self, word, state):
        if self.mode == "html":
            if word in ("par", "line"):
                self._emit("\r\n" if state.htmltag or word == "par" else "<br>")
            else:
                self._emit(_CHARS[word])
            return
        if word in ("par", "sect", "page"):
            if state.intbl:
                self.para.append("\n")
            else:
                self._end_table()
                self._end_para()
        else:
            self.para.append(_CHARS[word])

    def _layout(self, word, state):
        if word == "intbl":
            state.intbl = True
        elif word == "pard":
            state.intbl = False
        elif word == "cell":
            self.row.append(_fix_surrogates("".join(self.para)).strip())
            self.para = []
        elif word == "row":
            if self.row:
                self.rows.append(self.row)
            self.row = []
            state.intbl = False


def _fix_surrogates(text):
    """\\u 一次只給一個 16 位元的值，超出範圍的字會拆成兩個，這裡合回去。"""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def extract(data):
    """回傳 ("html", HTML 原始碼) 或 ("text", Markdown 文字)。"""
    kind, value = _Extractor(data).run()
    if kind == "html":
        return kind, value
    parts = []
    for block, content in value:
        if block == "p":
            parts.append(_fix_surrogates(content))
            continue
        width = max(len(row) for row in content)
        grid = [[mdutil.escape_cell(cell) for cell in row] + [""] * (width - len(row)) for row in content]
        if width == 1:           # 只有一欄的表格只是排版用
            parts.extend(cell for row in grid for cell in row if cell)
        else:
            header = [cell or "欄 %d" % (index + 1) for index, cell in enumerate(grid[0])]
            parts.append(mdutil.table(header, grid[1:]))
    return "text", "\n\n".join(parts)


def is_from_text(data):
    return b"\\fromtext" in data[:4000]
