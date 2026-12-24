"""信件（Outlook 的 .msg 與通用的 .eml）轉 Markdown。只用 Python 內建功能。

輸出的樣子：主旨當標題，下面列寄件者、收件者、時間、附件，再來是內文，最後是每個附件轉出來的內容。
- 寄件者與收件者只寫姓名，不寫信箱地址。
- 回覆與轉寄帶著的舊信內容原樣保留。
- 附件是 Office 檔、PDF、CSV、文字檔、另一封信時，轉好接在後面；其他格式只列檔名。
- 內文裡的圖片存進 檔名_assets/；簽名檔的小圖示會篩掉。
"""

import base64
import datetime
import email
import email.policy
import email.utils
import os
import re
import struct
import tempfile
import urllib.parse

from . import CONVERTER, cfb, htmlmd, mdutil, rtf

_MAX_DEPTH = 5                 # 信裡夾信最多往下幾層
_MAX_TEXT_ATTACHMENT = 200000  # 文字附件最多放進來幾個字
_MIN_SIDE_PX = 40              # 比這個小的圖當成圖示
_MIN_AREA_PX = 12000           # 面積比這個小的圖當成簽名檔的商標
_TEXT_EXT = {".txt", ".md", ".log", ".json", ".xml", ".yaml", ".yml", ".ini", ".cfg"}
_MAIL_EXT = {".msg", ".eml"}
_HEADING_RE = re.compile(r"^(#{1,6})(\s)")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_META_CHARSET_RE = re.compile(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([\w-]+)", re.I)
# 回覆時 Outlook 加在引用內容上方的那幾行（寄件者、收件者…），裡面的信箱地址要拿掉
_ADDRESS_LINE_RE = re.compile(
    r"^[\s>*_]*(from|to|cc|bcc|寄件者|寄件人|收件者|收件人|副本|密件副本)[\s*_]*[:：]", re.I)
_BRACKET_ADDRESS_RE = re.compile(r"\s*[<\[（(]\s*(?:mailto:)?[^<>\[\]\s()（）]+@[^<>\[\]\s()（）]+\s*[>\]）)]")
_BARE_ADDRESS_RE = re.compile(r"(?:mailto:)?([\w.+-]+)@[\w-]+(?:\.[\w-]+)+")


class Attachment:
    def __init__(self, name, data=b"", mime="", cid="", hidden=False, mail=None, location=""):
        self.named = bool(name)
        self.name = name or "未命名的附件"
        self.data = data
        self.mime = (mime or "").lower()
        self.cid = (cid or "").strip("<>")
        self.location = location or ""
        self.hidden = hidden
        self.mail = mail          # 附件本身是一封信時，解析好的 Mail
        self.used = False         # 已經放進內文

    @property
    def ext(self):
        return os.path.splitext(self.name)[1].lower()

    @property
    def is_image(self):
        """是不是圖片（從檔案開頭判斷，不看副檔名）。"""
        return _sniff_image(self.data) is not None


class Mail:
    def __init__(self):
        self.subject = ""
        self.sender = ""
        self.to, self.cc = [], []
        self.date = ""
        self.html = None          # 內文的 HTML 原始碼
        self.text = None          # 純文字的內文
        self.markdown = None      # 已經是 Markdown 的內文（從 RTF 轉來）
        self.attachments = []
        self.warnings = []


# ---------- 共用 ----------

def _name_only(text):
    """只留姓名。只有信箱地址時留 @ 前面那一段。"""
    text = " ".join((text or "").replace("\x00", "").split()).strip("'\" ")
    text = _BRACKET_ADDRESS_RE.sub("", text).strip("'\" ")
    return _BARE_ADDRESS_RE.sub(lambda match: match.group(1), text)


def _names(pairs):
    seen, out = set(), []
    for name, address in pairs:
        label = _name_only(name) or _name_only(address)
        if label and label not in seen:
            seen.add(label)
            out.append(label)
    return out


def _format_date(moment):
    if moment.tzinfo is None:
        return moment.strftime("%Y-%m-%d %H:%M")
    offset = moment.utcoffset() or datetime.timedelta(0)
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return "%s (UTC%s%02d:%02d)" % (moment.strftime("%Y-%m-%d %H:%M"), sign, abs(minutes) // 60, abs(minutes) % 60)


def _header_date(text):
    try:
        return _format_date(email.utils.parsedate_to_datetime(text))
    except (TypeError, ValueError, IndexError):
        return ""


def _decode(data, codepage=None):
    """把位元組轉成文字：有 BOM 照 BOM，再試 UTF-8、指定的字碼頁、Big5。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    candidates = []
    if codepage == 65001:
        candidates.append("utf-8")
    elif codepage:
        candidates.append("cp%d" % codepage)
    candidates += ["utf-8", "cp950"]
    for name in candidates:
        try:
            return data.decode(name)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("cp1252", errors="replace")


def _decode_html(data, codepage=None):
    if data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return _decode(data)
    match = _META_CHARSET_RE.search(data[:4000])
    if match:
        try:
            return data.decode(match.group(1).decode("ascii"))
        except (UnicodeDecodeError, LookupError):
            pass
    return _decode(data, codepage)


def _image_size(data):
    """讀出 PNG、GIF、JPEG、BMP 的寬高；讀不出來回傳 None。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"BM" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        return abs(width), abs(height)
    if data[:2] == b"\xff\xd8":
        pos = 2
        while pos + 9 < len(data):
            if data[pos] != 0xFF:
                pos += 1
                continue
            marker = data[pos + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
                return width, height
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                pos += 2
                continue
            pos += 2 + struct.unpack(">H", data[pos + 2:pos + 4])[0]
    return None


def _sniff_image(data):
    """從檔案開頭判斷圖片格式，回傳副檔名；不是看得懂的圖片回傳 None。"""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:2] == b"BM":
        return ".bmp"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    # 下面這幾種多數看圖模型不能直接看，和其他格式的做法一樣先原樣存下來
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif"
    if data[40:44] == b" EMF":
        return ".emf"
    if data[:4] == b"\xd7\xcd\xc6\x9a":
        return ".wmf"
    return None


def _too_small(data):
    size = _image_size(data)
    return bool(size) and (min(size) < _MIN_SIDE_PX or size[0] * size[1] < _MIN_AREA_PX)


def _demote(markdown, levels):
    """把標題往下降幾層（最多到六層）。程式碼區塊裡的不動。"""
    out, fenced = [], False
    for line in markdown.split("\n"):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced:
            match = _HEADING_RE.match(line)
            if match:
                line = "#" * min(6, len(match.group(1)) + levels) + line[len(match.group(1)):]
        out.append(line)
    return "\n".join(out)


def _under_body(markdown):
    """內文裡的標題要排在「內文」這個標題底下：最大的那一層降到第三層。"""
    top, fenced = 7, False
    for line in markdown.split("\n"):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and _HEADING_RE.match(line):
            top = min(top, len(_HEADING_RE.match(line).group(1)))
    return _demote(markdown, 3 - top) if top < 3 else markdown


def _without_addresses(text):
    return _BARE_ADDRESS_RE.sub("", _BRACKET_ADDRESS_RE.sub("", text)).strip(" <>[]()（）;；,")


def _strip_addresses(markdown):
    """引用的舊信開頭那幾行（寄件者、收件者…）只留姓名。"""
    out, fenced = [], False
    for line in markdown.split("\n"):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and "@" in line and _ADDRESS_LINE_RE.match(line):
            line = _BRACKET_ADDRESS_RE.sub("", line)
            line = _BARE_ADDRESS_RE.sub(lambda match: match.group(1), line)
        out.append(line)
    return "\n".join(out)


# ---------- .msg ----------

_PT_STRING8, _PT_UNICODE, _PT_BINARY = "001E", "001F", "0102"


class _Props:
    """一個資料夾（信件本身、收件者、附件）裡的屬性。"""

    def __init__(self, storage, header, codepage=None):
        self.storage = storage
        self.fixed = {}
        raw = storage.read("__properties_version1.0") or b""
        for pos in range(header, len(raw) - 15, 16):
            kind, ident = struct.unpack_from("<HH", raw, pos)
            self.fixed[ident] = (kind, raw[pos + 8:pos + 16])
        self.codepage = codepage or self.integer(0x3FFD) or self.integer(0x3FDE)

    def integer(self, ident):
        item = self.fixed.get(ident)
        if not item or item[0] not in (0x0002, 0x0003, 0x000B):
            return None
        return struct.unpack_from("<i", item[1])[0] if item[0] == 0x0003 else struct.unpack_from("<h", item[1])[0]

    def time(self, ident):
        item = self.fixed.get(ident)
        if not item or item[0] != 0x0040:
            return None
        ticks = struct.unpack_from("<Q", item[1])[0]
        if not ticks:
            return None
        try:
            return datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(
                microseconds=ticks // 10)
        except OverflowError:
            return None

    def binary(self, ident):
        return self.storage.read("__substg1.0_%04X%s" % (ident, _PT_BINARY))

    def string(self, ident):
        data = self.storage.read("__substg1.0_%04X%s" % (ident, _PT_UNICODE))
        if data is not None:
            return data.decode("utf-16-le", errors="replace").rstrip("\x00")
        data = self.storage.read("__substg1.0_%04X%s" % (ident, _PT_STRING8))
        if data is not None:
            return _decode(data, self.codepage).rstrip("\x00")
        return ""


def _parse_msg(storage, top=True, depth=0):
    props = _Props(storage, 32 if top else 24)
    mail = Mail()
    mail.subject = props.string(0x0037).strip()
    headers = email.message_from_string(props.string(0x007D)) if props.string(0x007D) else None
    mail.sender = _name_only(props.string(0x0042) or props.string(0x0C1A))
    if not mail.sender and headers and headers.get("From"):
        mail.sender = ", ".join(_names(email.utils.getaddresses([str(headers.get("From"))])))
    if not mail.sender:
        mail.sender = _name_only(props.string(0x5D01) or props.string(0x0C1F))

    for child in storage.storages("__recip_version1.0_#"):
        recipient = _Props(child, 8, props.codepage)
        label = _names([(recipient.string(0x3001), recipient.string(0x39FE) or recipient.string(0x3003))])
        kind = recipient.integer(0x0C15)
        if label and kind in (None, 1):
            mail.to.extend(item for item in label if item not in mail.to)
        elif label and kind == 2:
            mail.cc.extend(item for item in label if item not in mail.cc)
    if not mail.to:
        mail.to = _names((part, "") for part in props.string(0x0E04).split(";"))
    if not mail.cc:
        mail.cc = _names((part, "") for part in props.string(0x0E03).split(";"))

    if headers and headers.get("Date"):
        mail.date = _header_date(str(headers.get("Date")))
    if not mail.date:
        moment = props.time(0x0039) or props.time(0x0E06)
        if moment:
            mail.date = _format_date(moment.astimezone())

    _msg_body(props, mail)
    for child in storage.storages("__attach_version1.0_#"):
        attachment = _msg_attachment(child, props.codepage, depth, mail.warnings)
        if attachment:
            mail.attachments.append(attachment)

    # 有數位簽章的信：真正的內容整包放在一個附件裡
    if "SMIME" in props.string(0x001A).upper():
        for attachment in mail.attachments:
            if attachment.mime.startswith("multipart/signed") or attachment.ext == ".p7m":
                inner = _signed_content(attachment.data, depth)
                if inner:
                    mail.html, mail.text, mail.markdown = inner.html, inner.text, inner.markdown
                    mail.attachments = inner.attachments
                elif not (mail.html or mail.text or mail.markdown):
                    mail.warnings.append("這封信有加密，讀不出內文")
                break
    return mail


def _msg_body(props, mail):
    html_raw = props.binary(0x1013)
    if html_raw and html_raw.strip(b"\x00"):
        mail.html = _decode_html(html_raw.rstrip(b"\x00"), props.integer(0x3FDE)).replace("\x00", "")
    elif props.string(0x1013):
        mail.html = props.string(0x1013)
    plain = props.string(0x1000)
    if mail.html is None:
        packed = props.binary(0x1009)
        if packed and len(packed) >= 16:
            try:
                raw = rtf.decompress(packed)
                if not rtf.is_from_text(raw) or not plain.strip():
                    kind, value = rtf.extract(raw)
                    if kind == "html" and value.strip():
                        mail.html = value
                    elif kind == "text" and value.strip():
                        mail.markdown = value
            except Exception as error:   # 內文還有純文字的版本可以用
                if not plain.strip():
                    mail.warnings.append("內文解不開：%s" % error)
    if mail.html is None and mail.markdown is None:
        mail.text = plain


def _msg_attachment(storage, codepage, depth, warnings):
    props = _Props(storage, 8, codepage)
    name = props.string(0x3707) or props.string(0x3704) or props.string(0x3001)
    method = props.integer(0x3705)
    hidden = bool(props.integer(0x7FFE))
    embedded = storage.storage("__substg1.0_3701000D")
    if embedded is not None:
        if method == 5:
            if depth + 1 >= _MAX_DEPTH:
                warnings.append("信裡夾信的層數太多，「%s」沒有展開" % name)
                return Attachment(name or "信件")
            try:
                inner = _parse_msg(embedded, top=False, depth=depth + 1)
            except Exception as error:
                warnings.append("附件「%s」是一封信，但讀不出來：%s" % (name, error))
                return Attachment(name or "信件")
            return Attachment(name or inner.subject or "信件", mail=inner, hidden=hidden)
        return None if hidden else Attachment(name or "內嵌的物件")
    data = props.binary(0x3701) or b""
    return Attachment(name, data, props.string(0x370E), props.string(0x3712), hidden,
                      location=props.string(0x3713))


def _signed_content(data, depth):
    try:
        message = email.message_from_bytes(data, policy=email.policy.default)
        if message.get_content_type() != "multipart/signed":
            return None
        return _parse_eml(next(message.iter_parts()), depth)
    except Exception:
        return None


# ---------- .eml ----------

def _parse_eml(message, depth=0):
    mail = Mail()
    mail.subject = " ".join(str(message.get("Subject", "")).split())
    mail.sender = ", ".join(_names(email.utils.getaddresses([str(message.get("From", ""))])))
    mail.to = _names(email.utils.getaddresses([str(value) for value in message.get_all("To", [])]))
    mail.cc = _names(email.utils.getaddresses([str(value) for value in message.get_all("Cc", [])]))
    if message.get("Date"):
        mail.date = _header_date(str(message.get("Date")))

    body = None
    try:
        body = message.get_body(preferencelist=("html", "plain"))
    except Exception:
        body = None
    if body is not None:
        try:
            content = body.get_content()
        except (LookupError, UnicodeDecodeError):
            content = _decode(body.get_payload(decode=True) or b"")
        if isinstance(content, bytes):
            content = _decode(content)
        if body.get_content_type() == "text/html":
            mail.html = content
        else:
            mail.text = content
    _eml_parts(message, body, mail, depth)
    return mail


def _eml_parts(part, body, mail, depth):
    if part is body:
        return
    kind = part.get_content_type()
    if kind == "message/rfc822":
        name = part.get_filename() or ""
        try:
            payload = part.get_payload()
            inner_message = payload[0] if isinstance(payload, list) else payload
            if depth + 1 >= _MAX_DEPTH:
                raise ValueError("層數太多")
            inner = _parse_eml(inner_message, depth + 1)
            mail.attachments.append(Attachment(name or inner.subject or "信件", mail=inner))
        except Exception as error:
            mail.warnings.append("附件「%s」是一封信，但讀不出來：%s" % (name or "信件", error))
            mail.attachments.append(Attachment(name or "信件"))
        return
    if part.is_multipart():
        for child in part.iter_parts():
            _eml_parts(child, body, mail, depth)
        return
    name = part.get_filename() or ""
    cid = str(part.get("Content-ID", "")).strip()
    disposition = part.get_content_disposition()
    if not name and not cid and disposition != "attachment":
        return                    # 內文的另一種版本（純文字版）
    data = part.get_payload(decode=True) or b""
    mail.attachments.append(Attachment(name, data, kind, cid, hidden=disposition == "inline",
                                       location=str(part.get("Content-Location", ""))))


# ---------- 輸出 ----------

def _converters():
    from . import csv_conv, docx, pdf, pptx, xlsx
    return {".xlsx": xlsx.convert, ".xlsm": xlsx.convert, ".csv": csv_conv.convert,
            ".docx": docx.convert, ".docm": docx.convert,
            ".pptx": pptx.convert, ".pptm": pptx.convert, ".ppsx": pptx.convert,
            ".pdf": pdf.convert}


class _Writer:
    def __init__(self, out_dir, stem, options):
        self.assets = mdutil.AssetWriter(out_dir, stem)
        self.options = options
        self.warnings = []
        self.notices = []
        self.texts = []
        self.stats = {"attachments": 0, "attachments_converted": 0, "tables": 0, "images": 0,
                      "images_skipped": 0, "links": 0}

    def _image(self, data, alt):
        ext = _sniff_image(data or b"")
        if ext is None:
            return ""
        if _too_small(data):
            self.stats["images_skipped"] += 1
            return ""
        self.stats["images"] += 1
        return "![%s](%s)" % (alt or "圖片", self.assets.save(data, ext))

    def _resolver(self, mail):
        by_cid = {item.cid.lower(): item for item in mail.attachments if item.cid}
        by_name = {}
        for item in mail.attachments:
            for key in (item.location, item.name):
                if key:
                    by_name.setdefault(key.lower(), item)

        def resolve(src, alt):
            src = src.strip()
            lowered = src.lower()
            if lowered.startswith("data:image/"):
                head, _, payload = src.partition(",")
                try:
                    data = base64.b64decode(payload) if ";base64" in head else urllib.parse.unquote_to_bytes(payload)
                except ValueError:
                    return ""
                return self._image(data, alt)
            if lowered.startswith("cid:"):
                key = urllib.parse.unquote(src[4:]).lower()
                item = by_cid.get(key) or by_cid.get(key.split("@")[0])
            else:
                item = by_name.get(lowered) or by_name.get(os.path.basename(lowered))
            if item is None or not item.data:
                return ""
            item.used = True
            return self._image(item.data, alt or (os.path.splitext(item.name)[0] if item.named else ""))

        return resolve

    def render(self, mail, title, depth=0, embedded=False):
        """回傳這封信的 Markdown（不含檔頭）。embedded：這封信是別封信的附件，主旨寫進清單、不另外下標題。"""
        body, body_is_html = "", False
        if mail.html is not None:
            body, texts, stats = htmlmd.convert(mail.html, self._resolver(mail))
            body_is_html = True
            self.texts.extend(texts)
            self.stats["tables"] += stats["tables"]
            self.stats["links"] += stats["links"]
        elif mail.markdown is not None:
            body = mail.markdown
        elif mail.text:
            lines = [line.rstrip() for line in mail.text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
            body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
            self.texts.extend(line.strip() for line in lines if line.strip())
        body = _strip_addresses(body)
        self.warnings.extend(mail.warnings)

        shown = []
        for item in mail.attachments:
            if item.used:
                continue
            if item.is_image and not item.mail:
                # HTML 信裡沒被內文用到、又帶著內嵌編號的圖，是簽名檔留下來的
                if (body_is_html and item.cid) or item.hidden or _too_small(item.data):
                    self.stats["images_skipped"] += 1
                    continue
            elif item.hidden and not item.mail and not item.data:
                continue
            shown.append(item)

        meta = ["- 主旨：" + title] if embedded else []
        if mail.sender:
            meta.append("- 寄件者：" + mail.sender)
        if mail.to:
            meta.append("- 收件者：" + "、".join(mail.to))
        if mail.cc:
            meta.append("- 副本：" + "、".join(mail.cc))
        if mail.date:
            meta.append("- 時間：" + mail.date)
        if shown:
            meta.append("- 附件：" + "、".join(item.name for item in shown))

        parts = [] if embedded else ["# " + title]
        if meta:
            parts.append("\n".join(meta))
        parts.append("## 內文")
        parts.append(_under_body(body) if body.strip() else "（沒有內文）")
        self.texts.extend(item.name for item in shown)
        for item in shown:
            self.stats["attachments"] += 1
            parts.append(self._attachment(item, depth))
        return "\n\n".join(parts)

    def _attachment(self, item, depth):
        heading = "## 附件：" + " ".join(item.name.split())
        try:
            content = self._attachment_body(item, depth)
        except Exception as error:   # 單一附件失敗不影響整封信
            self.warnings.append("附件「%s」轉換失敗：%s" % (item.name, error))
            content = None
        if content is None:
            return heading + "\n\n（這個附件沒有轉換，只列出檔名）"
        self.stats["attachments_converted"] += 1
        return heading + "\n\n" + content

    def _attachment_body(self, item, depth):
        if item.mail is None and item.ext in _MAIL_EXT and item.data and depth + 1 < _MAX_DEPTH:
            item.mail = _load(item.data, item.ext)
        if item.mail is not None:
            inner = self.render(item.mail, item.mail.subject or item.name, depth + 1, embedded=True)
            return _demote(inner, 1)
        if item.is_image:
            return self._image(item.data, os.path.splitext(item.name)[0]) or None
        if item.ext in _TEXT_EXT:
            text = _decode(item.data).replace("\r\n", "\n").replace("\r", "\n").strip()
            if not text:
                return "（空白檔案）"
            if len(text) > _MAX_TEXT_ATTACHMENT:
                text = text[:_MAX_TEXT_ATTACHMENT]
                self.warnings.append("附件「%s」太長，只放了前 %d 個字" % (item.name, _MAX_TEXT_ATTACHMENT))
            fence = "````" if "```" in text else "```"
            return "%s\n%s\n%s" % (fence, text, fence)
        convert = _converters().get(item.ext)
        if convert is None or not item.data:
            return None
        return self._convert_document(item, convert)

    def _convert_document(self, item, convert):
        """用對應的轉換器轉附件，圖片搬進這封信的素材資料夾。"""
        with tempfile.TemporaryDirectory() as work:
            source = os.path.join(work, "attachment" + item.ext)
            with open(source, "wb") as handle:
                handle.write(item.data)
            out_dir = os.path.join(work, "out")
            os.makedirs(out_dir)
            options = dict(self.options, source_name=item.name, out_stem="a")
            result = convert(source, out_dir, options)
            markdown = result.markdown
            moved = {}
            folder = os.path.join(out_dir, "a_assets")
            if os.path.isdir(folder):
                for name in sorted(os.listdir(folder)):
                    with open(os.path.join(folder, name), "rb") as handle:
                        data = handle.read()
                    stem, ext = os.path.splitext(name)
                    prefix = re.match(r"(.*?)-\d+$", stem)
                    moved["a_assets/" + name] = self.assets.save(data, ext, prefix.group(1) if prefix else "img")
            if moved:
                pattern = re.compile("|".join(re.escape(key) for key in sorted(moved, key=len, reverse=True)))
                markdown = pattern.sub(lambda match: moved[match.group(0)], markdown)
        self.warnings.extend("附件「%s」：%s" % (item.name, text) for text in result.warnings)
        self.notices.extend("附件「%s」：%s" % (item.name, text) for text in result.notices)
        self.texts.extend(result.source_texts)
        for key in ("tables", "images", "images_skipped", "links"):
            self.stats[key] += result.stats.get(key, 0) or 0
        # 拿掉附件自己的檔頭與第一個標題（上面已經有「附件：檔名」）
        if markdown.startswith("---\n"):
            end = markdown.find("\n---\n", 4)
            markdown = markdown[end + 5:] if end != -1 else markdown
        markdown = markdown.strip("\n")
        lines = markdown.split("\n")
        if lines and lines[0].startswith("# "):
            markdown = "\n".join(lines[1:]).strip("\n")
        return _demote(markdown, 1) or "（空白檔案）"


def _load(data, ext):
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _parse_msg(cfb.open_bytes(data))
    if ext == ".msg":
        raise ValueError("不是 Outlook 的 .msg 檔（檔案開頭不符）")
    return _parse_eml(email.message_from_bytes(data, policy=email.policy.default))


def convert(path, out_dir, options):
    name, stem = mdutil.names(path, options)
    ext = os.path.splitext(name)[1].lower()
    with open(path, "rb") as handle:
        mail = _load(handle.read(), ext)
    writer = _Writer(out_dir, stem, options)
    title = mail.subject or os.path.splitext(name)[0]
    body = writer.render(mail, title)
    head = mdutil.front_matter([
        ("source", name), ("type", "eml" if ext == ".eml" else "msg"), ("converter", CONVERTER),
        ("mode", options.get("mode", "fast")),
    ])
    # 文字覆蓋檢查：信箱地址是刻意拿掉的，不列入
    texts = [_without_addresses(text) if "@" in text else text for text in writer.texts]
    result = mdutil.Result(head + "\n\n" + body + "\n", writer.warnings, writer.stats, [title] + texts)
    result.notices = writer.notices
    return result
