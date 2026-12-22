"""連結、公式、註腳、註解這類「不在文字層」的資訊有沒有保留下來。

每個測試用最小的 OOXML 壓縮檔，不需要 Office 或第三方套件。
用法：python tests/test_keep_info.py
"""

import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from tomd import docx, mdutil, pptx, xlsx  # noqa: E402

PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_R = 'xmlns:r="%s"' % DOC


def _rels(items):
    """items：[(編號, 類型, 目標, 是否外部)]"""
    body = "".join('<Relationship Id="%s" Type="%s/%s" Target="%s"%s/>' % (
        rel_id, DOC, kind, target, ' TargetMode="External"' if external else "")
        for rel_id, kind, target, external in items)
    return '<Relationships xmlns="%s">%s</Relationships>' % (PKG, body)


def _convert(module, name, files):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, name)
    with zipfile.ZipFile(path, "w") as archive:
        for part, text in files.items():
            archive.writestr(part, text)
    result = module.convert(path, folder, {"slide_images": False})
    return result, mdutil.check_coverage(result)


class XlsxTest(unittest.TestCase):
    def convert(self):
        main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        cell = lambda ref, value: '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, value)
        sheet = (
            '<worksheet %s %s><sheetData>'
            '<row r="1">%s%s%s</row>'
            '<row r="2"><c r="A2"><v>2</v></c><c r="B2"><v>3</v></c>'
            '<c r="C2"><f t="shared" ref="C2:C4" si="0">A2*$B$2</f><v>6</v></c></row>'
            '<row r="3"><c r="A3"><v>4</v></c><c r="B3"><v>5</v></c>'
            '<c r="C3"><f t="shared" si="0"/><v>12</v></c></row>'
            '<row r="4"><c r="A4"><v>6</v></c><c r="B4"><v>7</v></c>'
            '<c r="C4"><f t="shared" si="0"/><v>18</v></c></row>'
            '<row r="5">%s<c r="C5"><f>SUM(C2:C4)</f></c></row>'
            '</sheetData><hyperlinks><hyperlink ref="A5" r:id="rId1"/></hyperlinks></worksheet>'
        ) % (main, NS_R, cell("A1", "Qty"), cell("B1", "Price"), cell("C1", "Total"), cell("A5", "source"))
        return _convert(xlsx, "book.xlsx", {
            "_rels/.rels": _rels([("rId1", "officeDocument", "xl/workbook.xml", False)]),
            "xl/workbook.xml": '<workbook %s %s><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets>'
                               '<definedNames><definedName name="Rate">S!$B$2</definedName></definedNames>'
                               '</workbook>' % (main, NS_R),
            "xl/_rels/workbook.xml.rels": _rels([("rId1", "worksheet", "worksheets/sheet1.xml", False)]),
            "xl/worksheets/sheet1.xml": sheet,
            "xl/worksheets/_rels/sheet1.xml.rels": _rels([("rId1", "hyperlink", "https://example.com/src", True)]),
        })

    def test_formulas_links_and_names(self):
        result, missing = self.convert()
        text = result.markdown
        self.assertIn("C2:C4（Total）：`=A2*$B$2`（共 3 格", text)   # 共用公式展開後仍是同一條規則
        self.assertIn("用到的格子：A 欄＝Qty；B2：目前是 3，標題「Price」", text)  # 不用數欄位就知道是哪一格
        self.assertIn("- C5（source）：`=SUM(C2:C4)`", text)
        self.assertIn("用到的格子：C2:C4＝「Total」欄", text)
        self.assertIn("| [source](https://example.com/src) |", text)
        self.assertIn("=SUM(C2:C4) |", text)                     # 沒有計算結果的格子放公式
        self.assertIn("- Rate：`S!$B$2`（「S」的 B2：目前是 3，標題「Price」）", text)
        self.assertEqual(missing, [])

    def test_shift_formula(self):
        self.assertEqual(xlsx.shift_formula('A2*$B$2+Other!C$1&"A1"+LOG10(D3)+A:A', 2, 1),
                         'B4*$B$2+Other!D$1&"A1"+LOG10(E5)+B:B')


class DocxTest(unittest.TestCase):
    def test_field_link_footnote_and_comment(self):
        w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' + NS_R
        run = lambda inner: "<w:r>%s</w:r>" % inner
        body = "".join([
            run("<w:t>Get it from </w:t>"),
            run('<w:fldChar w:fldCharType="begin"/>'),
            run('<w:instrText> HYPERLINK "https://example.com/tool list" </w:instrText>'),
            run('<w:fldChar w:fldCharType="separate"/>'),
            run("<w:t>the tool </w:t>"), run("<w:t>page</w:t>"),
            run('<w:fldChar w:fldCharType="end"/>'),
            run('<w:footnoteReference w:id="2"/>'), run('<w:commentReference w:id="0"/>'),
        ])
        result, missing = _convert(docx, "doc.docx", {
            "_rels/.rels": _rels([("rId1", "officeDocument", "word/document.xml", False)]),
            "word/document.xml": "<w:document %s><w:body><w:p>%s</w:p></w:body></w:document>" % (w, body),
            "word/_rels/document.xml.rels": _rels([("rId1", "footnotes", "footnotes.xml", False),
                                                   ("rId2", "comments", "comments.xml", False)]),
            "word/footnotes.xml": '<w:footnotes %s><w:footnote w:type="separator" w:id="0"><w:p/></w:footnote>'
                                  '<w:footnote w:id="2"><w:p><w:r><w:t>See </w:t></w:r>'
                                  '<w:hyperlink r:id="rId1"><w:r><w:t>policy</w:t></w:r></w:hyperlink>'
                                  '</w:p></w:footnote></w:footnotes>' % w,
            "word/_rels/footnotes.xml.rels": _rels([("rId1", "hyperlink", "https://example.com/policy", True)]),
            "word/comments.xml": '<w:comments %s><w:comment w:id="0"><w:p><w:r><w:t>Check the URL</w:t></w:r>'
                                 '</w:p></w:comment></w:comments>' % w,
        })
        text = result.markdown
        self.assertIn("Get it from [the tool page](<https://example.com/tool list>)[^2][^c0]", text)
        self.assertIn("[^2]: See [policy](https://example.com/policy)", text)
        self.assertIn("[^c0]: 註解：Check the URL", text)
        self.assertEqual(missing, [])


class PptxTest(unittest.TestCase):
    def test_text_and_shape_links(self):
        a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        p = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        shape = ('<p:sp><p:nvSpPr><p:cNvPr id="%d" name="s">%s</p:cNvPr><p:cNvSpPr/><p:nvPr>%s</p:nvPr></p:nvSpPr>'
                 '<p:spPr/><p:txBody><a:bodyPr/><a:p><a:r>%s<a:t>%s</a:t></a:r></a:p></p:txBody></p:sp>')
        slide = ('<p:sld %s %s %s><p:cSld><p:spTree>%s%s%s</p:spTree></p:cSld></p:sld>' % (
            a, p, NS_R,
            shape % (2, "", '<p:ph type="title"/>', "", "Release"),
            shape % (3, "", '<p:ph type="body" idx="1"/>',
                     '<a:rPr><a:hlinkClick r:id="rId1"/></a:rPr>', "FW3 - [AUTO]Tool"),
            shape % (4, '<a:hlinkClick r:id="rId2"/>', "", "", "Open portal")))
        result, missing = _convert(pptx, "deck.pptx", {
            "_rels/.rels": _rels([("rId1", "officeDocument", "ppt/presentation.xml", False)]),
            "ppt/presentation.xml": '<p:presentation %s %s %s><p:sldIdLst><p:sldId id="256" r:id="rId1"/>'
                                    '</p:sldIdLst></p:presentation>' % (a, p, NS_R),
            "ppt/_rels/presentation.xml.rels": _rels([("rId1", "slide", "slides/slide1.xml", False)]),
            "ppt/slides/slide1.xml": slide,
            "ppt/slides/_rels/slide1.xml.rels": _rels([("rId1", "hyperlink", "https://example.com/list", True),
                                                       ("rId2", "hyperlink", "https://example.com/portal", True)]),
        })
        text = result.markdown
        self.assertIn("[FW3 - [AUTO]Tool](https://example.com/list)", text)
        self.assertIn("**連結：** [Open portal](https://example.com/portal)", text)
        self.assertEqual(missing, [])


class PdfTest(unittest.TestCase):
    def test_links_and_slide_page_headings(self):
        try:
            import pdfplumber  # noqa: F401
            from reportlab.pdfgen import canvas
        except ImportError:
            self.skipTest("需要 pdfplumber 與 reportlab")
        from tomd import pdf
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "slides.pdf")
        page = canvas.Canvas(path, pagesize=(842, 595))
        for number in range(3):                      # 一般內文頁，字級 10
            page.setFont("Helvetica", 10)
            for row in range(40):
                page.drawString(60, 535 - row * 12, "Ordinary body text line %d on page %d." % (row, number))
            page.showPage()
        page.setFont("Helvetica-Bold", 40)           # 投影片頁：整頁字都很大
        page.drawString(60, 485, "Command Line Release")
        page.setFont("Helvetica", 22)
        page.drawString(60, 415, "Please use the latest version of")
        page.drawString(60, 385, "FW3 Command Line Tool")
        page.linkURL("https://example.com/tool list", (60, 381, 60 + page.stringWidth("FW3 Command Line Tool", "Helvetica", 22), 407))
        page.drawString(60, 335, "It becomes official when the review")
        page.drawString(60, 305, "process is finished.")
        page.rect(500, 60, 120, 60, fill=1)
        page.linkURL("https://example.com/on-a-box", (500, 60, 620, 120))
        page.save()
        result = pdf.convert(path, folder, {})
        text = result.markdown
        self.assertIn("### Command Line Release", text)
        self.assertNotIn("#### ", text)               # 大字的內文不再被當成標題
        self.assertIn("[FW3 Command Line Tool](<https://example.com/tool list>)", text)
        self.assertIn("- <https://example.com/on-a-box>", text)
        self.assertEqual(mdutil.check_coverage(result), [])


if __name__ == "__main__":
    unittest.main()
