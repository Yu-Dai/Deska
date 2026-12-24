"""信件（.msg 與 .eml）轉 Markdown 的測試。信件用 tests/msgbuilder.py 從零產生，內容全部是虛構資料。

用法：python tests/test_mail.py
"""

import datetime
import email.message
import email.policy
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)

import msgbuilder  # noqa: E402
from tomd import cfb, htmlmd, mail, mdutil, rtf  # noqa: E402

SENT = datetime.datetime(2026, 12, 20, 6, 32, tzinfo=datetime.timezone.utc)
HEADERS = ("From: =?utf-8?b?546L5bCP5piO?= <ming@example.com>\r\n"
           "Date: Sun, 20 Dec 2026 14:32:00 +0800\r\nSubject: test\r\n\r\n")
PEOPLE = dict(sender="王小明", sender_address="ming@example.com",
              to=[("陳大華", "hua@example.com"), ("林小美", "mei@example.com")],
              cc=[("張主任", "chang@example.com")])


def convert(data, name="mail.msg", options=None):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, name)
    with open(path, "wb") as handle:
        handle.write(data)
    result = mail.convert(path, folder, dict({"slide_images": False}, **(options or {})))
    return result, folder


def msg(**fields):
    return convert(msgbuilder.build_msg(**dict(PEOPLE, **fields)))


class ContainerTest(unittest.TestCase):
    def test_small_and_large_streams_and_nested_folders(self):
        big = bytes(range(256)) * 40
        tree = {"small": b"abc", "empty": b"", "big": big,
                "folder": {"inner": b"x" * 100, "deep": {"leaf": b"y" * 5000}}}
        root = cfb.open_bytes(msgbuilder.write_cfb(tree))
        self.assertEqual(root.read("small"), b"abc")
        self.assertEqual(root.read("empty"), b"")
        self.assertEqual(root.read("big"), big)
        self.assertEqual(root.storage("folder").read("inner"), b"x" * 100)
        self.assertEqual(root.storage("folder").storage("deep").read("leaf"), b"y" * 5000)
        self.assertIsNone(root.read("missing"))

    def test_many_entries(self):
        tree = {"item%03d" % index: ("內容 %d" % index).encode() for index in range(300)}
        root = cfb.open_bytes(msgbuilder.write_cfb(tree))
        self.assertEqual(len(root.names()), 300)
        self.assertEqual(root.read("item217").decode(), "內容 217")

    def test_not_a_msg_file(self):
        with self.assertRaises(ValueError) as caught:
            convert(b"this is not a mail" * 100)
        self.assertIn("不是 Outlook 的 .msg 檔", str(caught.exception))

    def test_truncated_file_reports_damage(self):
        data = msgbuilder.build_msg(subject="x", body="內文" * 3000, **PEOPLE)
        with self.assertRaises(ValueError) as caught:
            convert(data[:700])
        self.assertIn("損毀", str(caught.exception))


class RtfTest(unittest.TestCase):
    def test_compression_round_trip_uses_references(self):
        raw = (b"{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Arial;}}" + b"\\par repeat repeat repeat repeat" * 50 + b"}")
        packed = msgbuilder.compress_rtf(raw)
        self.assertLess(len(packed), len(raw) // 3, "有用到重複內容的參照")
        self.assertEqual(rtf.decompress(packed), raw)

    def test_uncompressed_container(self):
        raw = b"{\\rtf1 hello}"
        import struct
        self.assertEqual(rtf.decompress(struct.pack("<IIII", len(raw) + 12, len(raw), 0x414C454D, 0) + raw), raw)

    def test_html_comes_back_intact(self):
        source = ("<html><body><p>風扇轉速異常 &amp; 溫度上升</p>"
                  "<p>罕用字堃、表情😀、括號 {a} 與反斜線 C:\\temp</p></body></html>")
        kind, value = rtf.extract(msgbuilder.encapsulate_html(source))
        self.assertEqual(kind, "html")
        self.assertEqual(value.replace("\r\n", ""), source)

    def test_plain_rtf_with_table_and_bullets(self):
        raw = ("{\\rtf1\\ansi\\ansicpg950\\deff0{\\fonttbl{\\f0\\fcharset136 PMingLiU;}}"
               "{\\colortbl;\\red255\\green0\\blue0;}{\\*\\generator Riched20;}"
               "\\pard\\f0 " + msgbuilder._rtf_text("測試結果如下", 950) + "\\par\n"
               "{\\pntext\\f1\\'B7\\tab}" + msgbuilder._rtf_text("第一點", 950) + "\\par\n"
               "{\\pntext\\f1\\'B7\\tab}" + msgbuilder._rtf_text("第二點", 950) + "\\par\n"
               "\\trowd\\cellx2000\\cellx4000\\intbl " + msgbuilder._rtf_text("項目", 950) + "\\cell "
               + msgbuilder._rtf_text("結果", 950) + "\\cell\\row\n"
               "\\trowd\\cellx2000\\cellx4000\\intbl " + msgbuilder._rtf_text("電壓", 950) + "\\cell 3.3 V\\cell\\row\n"
               "\\pard " + msgbuilder._rtf_text("以上", 950) + "\\par}").encode("ascii")
        kind, value = rtf.extract(raw)
        self.assertEqual(kind, "text")
        self.assertIn("測試結果如下", value)
        self.assertIn("- 第一點", value)
        self.assertIn("| 項目 | 結果 |", value)
        self.assertIn("| 電壓 | 3.3 V |", value)
        self.assertNotIn("PMingLiU", value)
        self.assertNotIn("Riched20", value)
        self.assertTrue(value.rstrip().endswith("以上"))


class HtmlTest(unittest.TestCase):
    def md(self, source):
        return htmlmd.convert(source)[0]

    def test_basic_blocks(self):
        text = self.md("<h2>結論</h2><p>請<b>立刻</b>更新 <a href='https://example.com/fw'>韌體</a>。<br>謝謝</p>"
                       "<ul><li>甲</li><li>乙<ol><li>乙一</li></ol></li></ul><hr><pre>a = 1\n  b = 2</pre>")
        self.assertIn("## 結論", text)
        self.assertIn("請**立刻**更新 [韌體](https://example.com/fw)。\n謝謝", text)
        self.assertEqual(self.md("<a href='https://example.com/a'>PWM </a><a href='https://example.com/a'>說明</a>"),
                         "[PWM 說明](https://example.com/a)")
        self.assertIn("- 甲\n- 乙\n  1. 乙一", text)
        self.assertIn("---", text)
        self.assertIn("```\na = 1\n  b = 2\n```", text)

    def test_data_table_with_merged_cells(self):
        text = self.md("<table><tr><th>腳位</th><th colspan=2>功能</th></tr>"
                       "<tr><td rowspan=2>P1</td><td>A|B</td><td>輸入</td></tr><tr><td>C</td><td>輸出</td></tr></table>")
        self.assertIn("| 腳位 | 功能 | 功能 |", text)
        self.assertIn("| P1 | A\\|B | 輸入 |", text)
        self.assertIn("| P1 | C | 輸出 |", text)

    def test_layout_tables_are_not_tables(self):
        text = self.md("<table><tr><td><table><tr><td>外層排版</td></tr></table><p>第二段</p></td></tr></table>"
                       "<table><tr><td>只有一列</td><td>兩格</td></tr></table>")
        self.assertNotIn("|", text)
        self.assertIn("外層排版", text)
        self.assertIn("只有一列", text)

    def test_word_list_paragraphs(self):
        text = self.md(
            "<p class=MsoListParagraph style='mso-list:l0 level1 lfo1'><![if !supportLists]>"
            "<span style='font-family:Symbol'>·<span>&nbsp;&nbsp;</span></span><![endif]>第一項</p>"
            "<p class=MsoListParagraph style='mso-list:l0 level2 lfo1'><![if !supportLists]>"
            "<span style='font-family:Wingdings'>l<span>&nbsp;</span></span><![endif]>子項目</p>"
            "<p class=MsoListParagraph style='mso-list:l1 level1 lfo2'><![if !supportLists]>"
            "<span>1.<span>&nbsp;</span></span><![endif]>編號項目</p>")
        self.assertEqual(text, "- 第一項\n  - 子項目\n1. 編號項目")

    def test_hidden_and_office_markup_dropped(self):
        text = self.md("<html><head><title>標題</title><style>p{color:red}</style></head><body>"
                       "<!--[if gte mso 9]><xml><o:x>雜訊</o:x></xml><![endif]-->"
                       "<div style='display:none'>預覽文字</div><p>看得到<o:p></o:p></p></body></html>")
        self.assertEqual(text, "看得到")

    def test_reply_separator_and_mailto(self):
        text = self.md("<p>回覆內容</p><div style='border:none;border-top:solid #E1E1E1 1.0pt;padding:3pt 0 0 0'>"
                       "<p><b>From:</b> 王小明 &lt;<a href='mailto:ming@example.com'>ming@example.com</a>&gt;</p></div>")
        self.assertIn("回覆內容\n\n---\n\n**From:** 王小明 <ming@example.com>", text)

    def test_unclosed_tags(self):
        text = self.md("<p>第一段<p>第二段<table><tr><td>a<td>b<tr><td>c<td>d</table>")
        self.assertIn("第一段\n\n第二段", text)
        self.assertIn("| a | b |\n|---|---|\n| c | d |", text)


class MsgTest(unittest.TestCase):
    def test_plain_text_big5(self):
        result, _ = msg(subject="風扇規格確認", body="各位好：\r\n\r\n規格如附件。\r\n\r\n\r\n\r\n謝謝",
                        unicode=False, sent=SENT)
        text = result.markdown
        self.assertIn("# 風扇規格確認", text)
        self.assertIn("- 寄件者：王小明", text)
        self.assertIn("- 收件者：陳大華、林小美", text)
        self.assertIn("- 副本：張主任", text)
        self.assertIn("各位好：\n\n規格如附件。\n\n謝謝", text)
        self.assertNotIn("@", text, "不寫信箱地址")
        self.assertEqual(mdutil.check_coverage(result), [])
        self.assertIn('type: msg', text)

    def test_date_from_headers_keeps_sender_offset(self):
        result, _ = msg(subject="s", body="b", sent=SENT, headers=HEADERS)
        self.assertIn("- 時間：2026-12-20 14:32 (UTC+08:00)", result.markdown)

    def test_date_without_headers_uses_local_time(self):
        result, _ = msg(subject="s", body="b", sent=SENT)
        self.assertIn("- 時間：" + mail._format_date(SENT.astimezone()), result.markdown)

    def test_sender_with_only_an_address(self):
        result, _ = convert(msgbuilder.build_msg(subject="s", body="b", sender="alert@example.com",
                                                 to=[("ops@example.com", "ops@example.com")]))
        self.assertIn("- 寄件者：alert\n", result.markdown)
        self.assertIn("- 收件者：ops\n", result.markdown)

    def test_html_body_wins_over_plain(self):
        html = "<html><body><p>表格如下</p><table><tr><td>項目</td><td>值</td></tr><tr><td>轉速</td><td>1200</td></tr></table></body></html>"
        result, _ = msg(subject="s", body="表格如下\r\n項目\t值", html=html.encode("utf-8"))
        self.assertIn("| 項目 | 值 |", result.markdown)
        self.assertEqual(result.stats["tables"], 1)
        self.assertEqual(mdutil.check_coverage(result), [])

    def test_html_in_big5(self):
        html = "<html><head><meta http-equiv=Content-Type content='text/html; charset=big5'></head><body><p>溫度過高</p></body></html>"
        result, _ = msg(subject="s", html=html.encode("cp950"), html_codepage=950)
        self.assertIn("溫度過高", result.markdown)

    def test_html_wrapped_in_compressed_rtf(self):
        html = ("<html><body><p>請確認<b>下表</b>的數值：</p><table><tr><td>腳位</td><td>電壓</td></tr>"
                "<tr><td>VDD</td><td>3.3 V</td></tr></table><ul><li>堃 與 😀</li></ul></body></html>")
        result, _ = msg(subject="s", body="請確認下表的數值：", rtf=msgbuilder.encapsulate_html(html))
        self.assertIn("請確認**下表**的數值：", result.markdown)
        self.assertIn("| VDD | 3.3 V |", result.markdown)
        self.assertIn("- 堃 與 😀", result.markdown)

    def test_rtf_made_from_plain_text_uses_plain_body(self):
        raw = b"{\\rtf1\\ansi\\fromtext \\deff0{\\fonttbl{\\f0 Arial;}}\\pard broken\\par}"
        result, _ = msg(subject="s", body="純文字的版本", rtf=raw)
        self.assertIn("純文字的版本", result.markdown)
        self.assertNotIn("broken", result.markdown)

    def test_damaged_rtf_falls_back_to_plain_body(self):
        tree = msgbuilder.message_tree(subject="s", body="還有純文字", **PEOPLE)
        tree["__substg1.0_10090102"] = b"\x00" * 40
        result, _ = convert(msgbuilder.write_cfb(tree))
        self.assertIn("還有純文字", result.markdown)

    def test_reply_chain_kept_and_addresses_removed(self):
        html = ("<html><body><p>好的，照這個做。</p>"
                "<div style='border:none;border-top:solid #E1E1E1 1.0pt'><p><b>From:</b> 陳大華 &lt;hua@example.com&gt;<br>"
                "<b>Sent:</b> Friday, December 18, 2026 3:00 PM<br><b>To:</b> 王小明 &lt;ming@example.com&gt;; "
                "<a href='mailto:mei@example.com'>mei@example.com</a><br><b>Subject:</b> 風扇規格</p></div>"
                "<p>原始問題：轉速上限是多少？有問題寫信到 help@example.com</p></body></html>")
        result, _ = msg(subject="RE: 風扇規格", html=html.encode("utf-8"))
        text = result.markdown
        self.assertIn("好的，照這個做。\n\n---", text)
        self.assertIn("**From:** 陳大華\n", text)
        self.assertIn("**To:** 王小明; mei\n", text)
        self.assertIn("原始問題：轉速上限是多少？有問題寫信到 help@example.com", text, "內文裡提到的信箱不動")
        self.assertEqual(mdutil.check_coverage(result), [], "拿掉的信箱地址不算漏掉")

    def test_body_headings_sit_under_body_section(self):
        result, _ = msg(subject="s", html="<h1>大標</h1><h5>小標</h5><p>x</p>".encode("utf-8"))
        self.assertIn("\n### 大標\n", result.markdown)
        self.assertIn("\n###### 小標\n", result.markdown)
        result, _ = msg(subject="s", html="<h2>中標</h2><h3>下一層</h3>".encode("utf-8"))
        self.assertIn("## 內文\n\n### 中標\n\n#### 下一層", result.markdown)

    def test_inline_images_and_signature_logo(self):
        html = ("<html><body><p>量測畫面：</p><img src='cid:shot001@example' alt=''>"
                "<p>王小明</p><img src='cid:logo002@example'>"
                "<img src='data:image/png;base64,%s'></body></html>"
                % __import__("base64").b64encode(msgbuilder.png(300, 200, (9, 9, 9))).decode())
        result, folder = msg(subject="s", html=html.encode("utf-8"), attachments=[
            {"name": "image001.png", "data": msgbuilder.png(640, 360), "mime": "image/png", "cid": "shot001@example", "hidden": True},
            {"name": "image002.png", "data": msgbuilder.png(120, 40), "mime": "image/png", "cid": "logo002@example", "hidden": True},
            {"name": "image003.png", "data": msgbuilder.png(500, 300, (1, 2, 3)), "mime": "image/png", "cid": "unused@example", "hidden": True},
        ])
        text = result.markdown
        self.assertIn("量測畫面：\n\n![image001](mail_assets/img-001.png)\n\n王小明\n\n![圖片](mail_assets/img-002.png)", text)
        self.assertEqual(result.stats["images"], 2)
        self.assertEqual(result.stats["images_skipped"], 2, "簽名檔的商標與沒用到的內嵌圖")
        self.assertNotIn("附件", text)
        self.assertEqual(sorted(os.listdir(os.path.join(folder, "mail_assets"))), ["img-001.png", "img-002.png"])

    def test_attachments_of_each_kind(self):
        with open(os.path.join(HERE, "samples", "driver_guide_demo.docx"), "rb") as handle:
            docx_data = handle.read()
        with open(os.path.join(HERE, "samples", "register_demo.xlsx"), "rb") as handle:
            xlsx_data = handle.read()
        result, folder = msg(subject="資料如附件", body="請看附件。", attachments=[
            {"name": "driver guide.docx", "data": docx_data},
            {"name": "register.xlsx", "data": xlsx_data},
            {"name": "log.csv", "data": "時間,溫度\n10:00,45\n".encode("utf-8-sig")},
            {"name": "notes.txt", "data": "記得先備份\r\n```\r\ncode\r\n```".encode("cp950")},
            {"name": "板子照片.png", "data": msgbuilder.png(800, 600)},
            {"name": "tools.zip", "data": b"PK\x03\x04" + b"\x00" * 50},
            {"name": "scan.tif", "data": b"II*\x00" + b"\x00" * 50, "mime": "image/tiff"},
            {"name": "fake.png", "data": b"not really an image"},
            {"name": "broken.docx", "data": b"not a zip"},
        ])
        text = result.markdown
        self.assertIn("- 附件：driver guide.docx、register.xlsx、log.csv、notes.txt、板子照片.png、tools.zip、scan.tif、fake.png、broken.docx", text)
        self.assertIn("## 附件：driver guide.docx\n\n**Demo Touch Driver 使用說明**\n\n### 1 概述", text)
        self.assertIn("讀取 CHIP_ID（0x21）", text)
        self.assertIn("## 附件：register.xlsx", text)
        self.assertIn("| 時間 | 溫度 |\n|---|---|\n| 10:00 | 45 |", text)
        self.assertIn("## 附件：notes.txt\n\n````\n記得先備份\n```\ncode\n```\n````", text)
        self.assertIn("## 附件：板子照片.png\n\n![板子照片](mail_assets/", text)
        self.assertRegex(text, r"## 附件：scan\.tif\n\n!\[scan\]\(mail_assets/img-\d+\.tif\)")
        for name in ("tools.zip", "fake.png", "broken.docx"):
            self.assertIn("## 附件：%s\n\n（這個附件沒有轉換，只列出檔名）" % name, text)
        self.assertEqual(result.stats["attachments"], 9)
        self.assertEqual(result.stats["attachments_converted"], 6)
        self.assertTrue(any("broken.docx" in warning for warning in result.warnings))
        self.assertEqual(text.count("\n---\n"), 1, "附件自己的檔頭要拿掉")
        self.assertNotIn("a_assets/", text)
        for line in text.split("\n"):
            if line.startswith("![") and "mail_assets/" in line:
                self.assertTrue(os.path.exists(os.path.join(folder, line[line.index("(") + 1:-1])), line)
        self.assertEqual(mdutil.check_coverage(result), [])

    def test_forwarded_mail_as_attachment(self):
        inner = dict(subject="原始的問題", sender="客戶甲", sender_address="a@example.com",
                     to=[("王小明", "ming@example.com")], body="轉速上限是多少？", sent=SENT, headers=HEADERS,
                     attachments=[{"name": "spec.txt", "data": "上限 5000 rpm".encode("utf-8")}])
        result, _ = msg(subject="FW: 原始的問題", body="請協助回覆。", attachments=[{"name": "原始的問題", "message": inner}])
        text = result.markdown
        self.assertIn("## 附件：原始的問題\n\n- 主旨：原始的問題\n- 寄件者：客戶甲\n- 收件者：王小明\n- 時間：2026-12-20 14:32 (UTC+08:00)\n- 附件：spec.txt", text)
        self.assertIn("### 內文\n\n轉速上限是多少？", text)
        self.assertIn("### 附件：spec.txt\n\n```\n上限 5000 rpm\n```", text)

    def test_msg_file_attached_as_a_file(self):
        inner = msgbuilder.build_msg(subject="被附加的信", sender="客戶乙", body="內層的內文")
        result, _ = msg(subject="s", body="b", attachments=[{"name": "被附加的信.msg", "data": inner}])
        self.assertIn("## 附件：被附加的信.msg\n\n- 主旨：被附加的信\n- 寄件者：客戶乙", result.markdown)
        self.assertIn("### 內文\n\n內層的內文", result.markdown)

    def test_deep_nesting_stops(self):
        fields = dict(subject="最內層", body="底")
        for level in range(8):
            fields = dict(subject="第 %d 層" % level, body="x", attachments=[{"name": "內層", "message": fields}])
        result, _ = convert(msgbuilder.build_msg(**fields))
        self.assertTrue(any("層數太多" in warning for warning in result.warnings))

    def test_file_name_with_spaces_gives_usable_picture_paths(self):
        from tomd import vision
        data = msgbuilder.build_msg(subject="s", html=b"<p>x</p><img src='cid:a'>", attachments=[
            {"name": "a.png", "data": msgbuilder.png(300, 200), "cid": "a", "hidden": True}])
        result, folder = convert(data, name="RE 風扇 (v2) #3.msg")
        self.assertIn("![a](RE_風扇_v2_3_assets/img-001.png)", result.markdown)
        self.assertTrue(os.path.exists(os.path.join(folder, "RE_風扇_v2_3_assets", "img-001.png")))
        self.assertEqual(vision.count_targets(result.markdown), (1, 0), "看圖流程認得這張圖")

    def test_empty_mail(self):
        result, _ = convert(msgbuilder.build_msg(), name="無主旨.msg")
        self.assertIn("# 無主旨\n\n## 內文\n\n（沒有內文）", result.markdown)


class EmlTest(unittest.TestCase):
    def build(self):
        message = email.message.EmailMessage(policy=email.policy.SMTP)
        message["Subject"] = "溫控測試報告"
        message["From"] = "王小明 <ming@example.com>"
        message["To"] = "陳大華 <hua@example.com>, mei@example.com"
        message["Cc"] = "張主任 <chang@example.com>"
        message["Date"] = "Sun, 20 Dec 2026 14:32:00 +0800"
        message.set_content("純文字版本")
        message.add_alternative("<html><body><p>報告如下：</p><img src='cid:chart1'>"
                                "<table><tr><td>項目</td><td>值</td></tr><tr><td>溫度</td><td>85</td></tr></table>"
                                "</body></html>", subtype="html")
        message.get_payload()[1].add_related(msgbuilder.png(400, 300), "image", "png", cid="<chart1>")
        message.add_attachment("時間,轉速\n1,1200\n".encode("utf-8"), maintype="text", subtype="csv", filename="資料.csv")
        inner = email.message.EmailMessage(policy=email.policy.SMTP)
        inner["Subject"] = "原始需求"
        inner["From"] = "客戶甲 <a@example.com>"
        inner.set_content("請提供報告", charset="big5")
        message.add_attachment(inner)
        return message.as_bytes()

    def test_full_message(self):
        result, _ = convert(self.build(), name="report.eml")
        text = result.markdown
        self.assertIn("type: eml", text)
        self.assertIn("# 溫控測試報告\n\n- 寄件者：王小明\n- 收件者：陳大華、mei\n- 副本：張主任\n- 時間：2026-12-20 14:32 (UTC+08:00)\n- 附件：資料.csv、原始需求", text)
        self.assertIn("報告如下：\n\n![圖片](report_assets/img-001.png)", text)
        self.assertIn("| 溫度 | 85 |", text)
        self.assertNotIn("純文字版本", text)
        self.assertIn("## 附件：資料.csv", text)
        self.assertIn("| 1 | 1200 |", text)
        self.assertIn("## 附件：原始需求\n\n- 主旨：原始需求\n- 寄件者：客戶甲\n\n### 內文\n\n請提供報告", text)
        self.assertEqual(mdutil.check_coverage(result), [])

    def test_plain_text_only(self):
        raw = ("From: a@example.com\r\nSubject: =?big5?b?%s?=\r\nContent-Type: text/plain; charset=big5\r\n"
               "Content-Transfer-Encoding: 8bit\r\n\r\n" % __import__("base64").b64encode("轉速".encode("big5")).decode()
               ).encode("ascii") + "第一行\r\n第二行\r\n".encode("big5")
        result, _ = convert(raw, name="plain.eml")
        self.assertIn("# 轉速", result.markdown)
        self.assertIn("第一行\n第二行", result.markdown)

    def test_eml_inside_msg(self):
        result, _ = convert(msgbuilder.build_msg(subject="s", body="b", attachments=[
            {"name": "report.eml", "data": self.build()}]))
        self.assertIn("## 附件：report.eml\n\n- 主旨：溫控測試報告", result.markdown)
        self.assertIn("### 附件：資料.csv", result.markdown)


if __name__ == "__main__":
    unittest.main()
