"""測試用：從零產生 Outlook 的 .msg 檔。只用 Python 內建功能。內容全部是虛構資料。

包含三個部分：
- 複合檔案（.msg 的容器格式）的寫入。
- 信件屬性的寫入（主旨、內文、收件者、附件、信裡夾的信）。
- 內文 RTF 的壓縮，以及把 HTML 包進 RTF。
產生的檔案用另一套公開的讀取套件驗證過讀得出來。
"""

import struct
import zlib

_END, _FREE, _FATSECT = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD
_NONE = 0xFFFFFFFF
_SECTOR, _MINI, _CUTOFF = 512, 64, 4096
_PREBUF = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss "
           b"\\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New RomanCourier"
           b"{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")


# ---------- 複合檔案 ----------

def write_cfb(tree):
    """tree：{名稱: bytes（檔案）或 dict（資料夾）}。回傳整個檔案的內容。"""
    entries = []       # [名稱, 種類, 左, 右, 子, 內容]

    def add(name, kind, content):
        entries.append([name, kind, _NONE, _NONE, _NONE, content])
        return len(entries) - 1

    def build(children):
        """把同一層的項目排成平衡的二元樹，回傳樹根的編號。"""
        order = sorted(children, key=lambda name: (len(name), name.upper()))
        ids = []
        for name in order:
            value = children[name]
            if isinstance(value, dict):
                index = add(name, 1, None)
                entries[index][4] = build(value)
            else:
                index = add(name, 2, bytes(value))
            ids.append(index)

        def link(low, high):
            if low > high:
                return _NONE
            middle = (low + high) // 2
            entries[ids[middle]][2] = link(low, middle - 1)
            entries[ids[middle]][3] = link(middle + 1, high)
            return ids[middle]

        return link(0, len(ids) - 1)

    root = add("Root Entry", 5, None)
    entries[root][4] = build(tree)

    # 小檔案放進 mini stream，大檔案直接佔用區塊
    mini_stream, minifat, big = bytearray(), [], []
    placement = {}
    for index, entry in enumerate(entries):
        content = entry[5]
        if entry[1] != 2:
            continue
        if not content:
            placement[index] = (_END, 0)
        elif len(content) < _CUTOFF:
            start = len(minifat)
            count = -(-len(content) // _MINI)
            minifat.extend(list(range(start + 1, start + count)) + [_END])
            mini_stream.extend(content + b"\x00" * (count * _MINI - len(content)))
            placement[index] = (start, len(content))
        else:
            big.append(index)

    def sectors(size):
        return -(-size // _SECTOR)

    dir_count = sectors(len(entries) * 128)
    minifat_count = sectors(len(minifat) * 4)
    mini_count = sectors(len(mini_stream))
    big_counts = [sectors(len(entries[index][5])) for index in big]
    data_count = dir_count + minifat_count + mini_count + sum(big_counts)
    fat_count = 1
    while fat_count * (_SECTOR // 4) < fat_count + data_count:
        fat_count += 1
    if fat_count > 109:
        raise ValueError("測試用的寫入器不支援這麼大的檔案")

    fat = [_FATSECT] * fat_count
    position = fat_count

    def chain(count):
        nonlocal position
        if count == 0:
            return _END
        start = position
        fat.extend(list(range(start + 1, start + count)) + [_END])
        position += count
        return start

    dir_start = chain(dir_count)
    minifat_start = chain(minifat_count)
    mini_start = chain(mini_count)
    for index, count in zip(big, big_counts):
        placement[index] = (chain(count), len(entries[index][5]))
    fat.extend([_FREE] * (fat_count * (_SECTOR // 4) - len(fat)))

    header = bytearray(512)
    header[:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", header, 40, 0, fat_count, dir_start, 0, _CUTOFF,
                     minifat_start if minifat_count else _END, minifat_count, _END, 0)
    struct.pack_into("<109I", header, 76, *(list(range(fat_count)) + [_FREE] * (109 - fat_count)))

    def pad(data):
        return data + b"\x00" * (-len(data) % _SECTOR)

    directory = bytearray()
    for index, (name, kind, left, right, child, content) in enumerate(entries):
        raw = bytearray(128)
        encoded = name.encode("utf-16-le")
        raw[:len(encoded)] = encoded
        struct.pack_into("<HBB", raw, 64, len(encoded) + 2, kind, 1)
        struct.pack_into("<III", raw, 68, left, right, child)
        if kind == 5:
            start, size = (mini_start if mini_count else _END), len(mini_stream)
        elif kind == 2:
            start, size = placement[index]
        else:
            start, size = 0, 0
        struct.pack_into("<IQ", raw, 116, start, size)
        directory.extend(raw)
    # 沒用到的目錄項目
    while len(directory) % _SECTOR:
        blank = bytearray(128)
        struct.pack_into("<III", blank, 68, _NONE, _NONE, _NONE)
        directory.extend(blank)

    out = bytes(header)
    out += struct.pack("<%dI" % len(fat), *fat)
    out += bytes(directory)
    out += pad(struct.pack("<%dI" % len(minifat), *minifat)) if minifat else b""
    out += pad(bytes(mini_stream))
    for index in big:
        out += pad(entries[index][5])
    return out


# ---------- RTF ----------

def compress_rtf(data):
    """照 Outlook 的方式壓縮 RTF（會用到字典裡的重複內容）。"""
    history = bytearray(_PREBUF)     # 解壓時字典裡依序出現過的位元組
    out = bytearray()
    pos = 0
    while pos <= len(data):
        control, chunk = 0, bytearray()
        for bit in range(8):
            if pos == len(data):     # 結束記號：指向目前寫入位置
                control |= 1 << bit
                chunk += struct.pack(">H", (len(history) % 4096) << 4)
                pos += 1
                break
            best_len, best_at = 0, 0
            window_start = max(0, len(history) - 4095)
            limit = min(17, len(data) - pos)
            if limit >= 2:
                probe = bytes(data[pos:pos + 2])
                at = history.find(probe, window_start)
                while at != -1:
                    length = 2
                    while (length < limit and at + length < len(history)
                           and history[at + length] == data[pos + length]):
                        length += 1
                    if length > best_len:
                        best_len, best_at = length, at
                        if length == limit:
                            break
                    at = history.find(probe, at + 1)
            if best_len >= 2:
                control |= 1 << bit
                chunk += struct.pack(">H", ((best_at % 4096) << 4) | (best_len - 2))
                history += data[pos:pos + best_len]
                pos += best_len
            else:
                chunk.append(data[pos])
                history.append(data[pos])
                pos += 1
        out.append(control)
        out += chunk
        if pos > len(data):
            break
    crc = zlib.crc32(bytes(out), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return struct.pack("<IIII", len(out) + 12, len(data), 0x75465A4C, crc) + bytes(out)


def _rtf_text(text, codepage):
    """一般文字寫成 RTF：能用字碼頁表示的寫成 \\'hh，其餘寫成 \\uN。"""
    out = []
    for char in text:
        if char in "\\{}":
            out.append("\\" + char)
        elif char == "\n":
            out.append("\\par\n")
        elif char == "\t":
            out.append("\\tab ")
        elif ord(char) < 128:
            out.append(char)
        else:
            try:
                raw = char.encode("cp%d" % codepage)
                out.append("".join("\\'%02x" % byte for byte in raw))
            except UnicodeEncodeError:
                units = struct.unpack("<%dH" % (len(char.encode("utf-16-le")) // 2), char.encode("utf-16-le"))
                out.append("".join("\\u%d?" % (unit - 65536 if unit > 32767 else unit) for unit in units))
    return "".join(out)


def encapsulate_html(source, codepage=950):
    """把 HTML 包進 RTF，寫法和 Outlook 存信時一樣（標籤放在 htmltag 群組，文字放在外面）。"""
    parts = ["{\\rtf1\\ansi\\ansicpg%d\\fromhtml1 \\fbidis \\deff0{\\fonttbl\n"
             "{\\f0\\fswiss\\fcharset0 Arial;}\n{\\f1\\fmodern\\fcharset136 PMingLiU;}}\n"
             "{\\colortbl\\red0\\green0\\blue0;}\n\\uc1\\pard\\plain\\deftab360 \\f1\\fs24 " % codepage]
    pos, number = 0, 0
    while pos < len(source):
        if source[pos] == "<":
            end = source.find(">", pos)
            end = len(source) - 1 if end == -1 else end
            tag = source[pos:end + 1]
            number += 1
            parts.append("{\\*\\htmltag%d %s}" % (64 + number % 4, _rtf_text(tag, codepage).replace("\\par\n", "\\par ")))
            if tag.lower().startswith(("<p", "<div", "<br")):
                parts.append("\\htmlrtf {\\htmlrtf0 ")
            elif tag.lower().startswith(("</p", "</div")):
                parts.append("\\htmlrtf\\par}\\htmlrtf0\n")
            pos = end + 1
        elif source[pos] == "&":
            end = source.find(";", pos)
            entity = source[pos:end + 1]
            parts.append("{\\*\\htmltag84 %s}\\htmlrtf  \\htmlrtf0 " % entity)
            pos = end + 1
        else:
            end = pos
            while end < len(source) and source[end] not in "<&":
                end += 1
            parts.append(_rtf_text(source[pos:end], codepage))
            pos = end
    parts.append("}")
    return "".join(parts).encode("ascii")


# ---------- 信件 ----------

def _filetime(moment):
    import datetime
    delta = moment - datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 10000000


class _Storage:
    def __init__(self, header, unicode=True, codepage=950):
        self.header = header
        self.unicode, self.codepage = unicode, codepage
        self.fixed = []
        self.streams = {}

    def text(self, ident, value):
        if value is None:
            return
        if self.unicode:
            raw, kind = value.encode("utf-16-le"), 0x001F
        else:
            raw, kind = value.encode("cp%d" % self.codepage), 0x001E
        self.streams["__substg1.0_%04X%04X" % (ident, kind)] = raw
        self.fixed.append(struct.pack("<HHIII", kind, ident, 6, len(raw) + (2 if self.unicode else 1), 0))

    def binary(self, ident, value):
        if value is None:
            return
        self.streams["__substg1.0_%04X0102" % ident] = value
        self.fixed.append(struct.pack("<HHIII", 0x0102, ident, 6, len(value), 0))

    def integer(self, ident, value):
        if value is not None:
            self.fixed.append(struct.pack("<HHIiI", 0x0003, ident, 6, value, 0))

    def boolean(self, ident, value):
        if value:
            self.fixed.append(struct.pack("<HHIHHI", 0x000B, ident, 6, 1, 0, 0))

    def time(self, ident, moment):
        if moment is not None:
            self.fixed.append(struct.pack("<HHIQ", 0x0040, ident, 6, _filetime(moment)))

    def tree(self):
        out = dict(self.streams)
        out["__properties_version1.0"] = self.header + b"".join(self.fixed)
        return out


def message_tree(subject="", sender=None, sender_address=None, to=(), cc=(), sent=None, headers=None,
                 body=None, html=None, html_codepage=65001, rtf=None, attachments=(), unicode=True,
                 codepage=950, message_class="IPM.Note", top=True):
    """回傳一封信的資料夾結構。

    to、cc：[(姓名, 信箱)]。sent：datetime（UTC）。headers：傳輸標頭的文字。
    body：純文字內文。html：HTML 內文（位元組）。rtf：還沒壓縮的 RTF（位元組）。
    attachments：[dict]，鍵：name、data、mime、cid、hidden、message（另一封信的 message_tree 參數）。
    """
    recipients = [(name, address, 1) for name, address in to] + [(name, address, 2) for name, address in cc]
    count = struct.pack("<II", len(recipients), len(attachments))
    header = b"\x00" * 8 + count + count + (b"\x00" * 8 if top else b"")
    store = _Storage(header, unicode, codepage)
    store.text(0x001A, message_class)
    store.text(0x0037, subject)
    store.text(0x0C1A, sender)
    store.text(0x0042, sender)
    store.text(0x0C1F, sender_address)
    store.text(0x0E04, "; ".join(name for name, _ in to) or None)
    store.text(0x0E03, "; ".join(name for name, _ in cc) or None)
    store.text(0x007D, headers)
    store.text(0x1000, body)
    store.binary(0x1013, html)
    store.binary(0x1009, compress_rtf(rtf) if rtf is not None else None)
    store.integer(0x3FDE, html_codepage if html is not None else None)
    store.integer(0x3FFD, codepage)
    store.time(0x0039, sent)
    store.time(0x0E06, sent)
    tree = store.tree()
    if top:   # 真實的信件都有這個資料夾（自訂屬性的對照表），這裡放空的
        tree["__nameid_version1.0"] = {"__substg1.0_00020102": b"", "__substg1.0_00030102": b"",
                                       "__substg1.0_00040102": b""}

    for index, (name, address, kind) in enumerate(recipients):
        item = _Storage(b"\x00" * 8, unicode, codepage)
        item.text(0x3001, name)
        item.text(0x3003, address)
        item.text(0x39FE, address)
        item.integer(0x0C15, kind)
        tree["__recip_version1.0_#%08X" % index] = item.tree()

    for index, attachment in enumerate(attachments):
        item = _Storage(b"\x00" * 8, unicode, codepage)
        item.text(0x3707, attachment.get("name"))
        item.text(0x3704, attachment.get("name"))
        item.text(0x370E, attachment.get("mime"))
        item.text(0x3712, attachment.get("cid"))
        item.boolean(0x7FFE, attachment.get("hidden"))
        branch = None
        if attachment.get("message") is not None:
            item.integer(0x3705, 5)
            branch = message_tree(top=False, **attachment["message"])
        else:
            item.integer(0x3705, 1)
            item.binary(0x3701, attachment.get("data", b""))
        sub = item.tree()
        if branch is not None:
            sub["__substg1.0_3701000D"] = branch
        tree["__attach_version1.0_#%08X" % index] = sub
    return tree


def build_msg(**fields):
    return write_cfb(message_tree(**fields))


def png(width, height, color=(40, 120, 200)):
    """產生一張指定大小的 PNG。"""
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    row = b"\x00" + bytes(color) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))
