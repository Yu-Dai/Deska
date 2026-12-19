"""產生簡報評測案例：圖片上疊紅框、箭頭、文字方塊的投影片，以及它的整頁截圖。

用法：python make_slides.py figures
需要 python-pptx；整頁截圖用 LibreOffice 轉 PDF 再轉圖（正式流程是用 PowerPoint 匯出）。
會在 figures/ 產生 slides_demo.pptx、slide-01.png、slide-02.png，並寫出 cases.json。
"""
import json
import os
import subprocess
import sys
import tempfile

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

RED = RGBColor(0xDC, 0, 0)


def outline(shape, width=3):
    shape.fill.background()
    shape.line.color.rgb = RED
    shape.line.width = Pt(width)


def note(slide, text, left, top, width, size=16):
    shape = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(0.5))
    shape.text_frame.text = text
    shape.text_frame.paragraphs[0].runs[0].font.size = Pt(size)
    shape.text_frame.paragraphs[0].runs[0].font.color.rgb = RED
    return shape


def arrow(slide, x1, y1, x2, y2):
    line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    line.line.color.rgb = RED
    line.line.width = Pt(3)
    ln = line.line._get_or_add_ln()
    ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle"}))


def main(figures):
    prs = Presentation()
    blank = prs.slide_layouts[5]

    # 第 1 張：電路板圖（圖片本身沒有標註），紅框與箭頭是簡報上疊的圖案
    slide = prs.slides.add_slide(blank)
    slide.shapes.title.text = "進入 Boot mode 的跳線方式"
    # 圖片 1000x620，放成寬 6 吋，高 3.72 吋，左上角在 (0.4, 1.6)
    scale = 6 / 1000
    slide.shapes.add_picture(os.path.join(figures, "board_plain.png"), Inches(0.4), Inches(1.6), Inches(6))
    def at(px, py):
        return 0.4 + px * scale, 1.6 + py * scale
    x, y = at(160, 130)
    outline(slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(96 * scale), Inches(72 * scale)))
    x, y = at(745, 285)
    outline(slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(70 * scale), Inches(70 * scale)))
    note(slide, "上電前先用跳線帽短接這兩腳", 6.6, 1.7, 3.2)
    arrow(slide, 6.6, 1.95, *at(262, 150))
    note(slide, "進入後這顆燈會恆亮", 6.6, 3.3, 3.2)
    arrow(slide, 6.6, 3.55, *at(818, 320))
    note(slide, "量產板不會上 J5，改用 SW1 長按 3 秒", 0.4, 5.6, 9, 14).text_frame.paragraphs[0].runs[0].font.color.rgb = RGBColor(0, 0, 0)

    # 第 2 張：修正前後的波形左右對照，修正前的突波用紅圈標出
    slide = prs.slides.add_slide(blank)
    slide.shapes.title.text = "SCL glitch 修正前後"
    slide.shapes.add_picture(os.path.join(figures, "wave_before.png"), Inches(0.3), Inches(1.7), Inches(4.5))
    slide.shapes.add_picture(os.path.join(figures, "wave_after.png"), Inches(5.2), Inches(1.7), Inches(4.5))
    # 突波在圖上約 (388, 170~300)，圖寬 700 → 4.5 吋
    s = 4.5 / 700
    outline(slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.3 + 350 * s), Inches(1.7 + 140 * s),
                                   Inches(80 * s), Inches(180 * s)))
    note(slide, "第 3 個 clock 後多一根 glitch，被當成第 4 個 clock", 0.3, 4.5, 4.6, 14)
    black = RGBColor(0, 0, 0)
    for text, left in (("修正前：pull-up 10k", 0.3), ("修正後：pull-up 改 2.2k", 5.2)):
        shape = note(slide, text, left, 1.25, 4.5, 16)
        shape.text_frame.paragraphs[0].runs[0].font.color.rgb = black

    deck = os.path.join(figures, "slides_demo.pptx")
    prs.save(deck)

    # 整頁截圖
    import pypdfium2
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", work, deck],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
        pdf = pypdfium2.PdfDocument(os.path.join(work, "slides_demo.pdf"))
        for index in range(len(pdf)):
            pdf[index].render(scale=1600 / pdf[index].get_width()).to_pil().save(
                os.path.join(figures, "slide-%02d.png" % (index + 1)))

    context1 = ("## Slide 1: 進入 Boot mode 的跳線方式\n上電前先用跳線帽短接這兩腳\n進入後這顆燈會恆亮\n"
                "量產板不會上 J5，改用 SW1 長按 3 秒\n**版面配置**：\n- 第 1 列：圖 1 ｜ 〔上→下：文字「上電前先用跳線帽短接這兩腳」；文字「進入後這顆燈會恆亮」〕\n"
                "- 第 2 列：文字「量產板不會上 J5，改用 SW1 長按 3 秒」\n圖 1（位置：左側，寬 60%、高 50%）")
    context2 = ("## Slide 2: SCL glitch 修正前後\n修正前：pull-up 10k\n修正後：pull-up 改 2.2k\n"
                "第 3 個 clock 後多一根 glitch，被當成第 4 個 clock\n**版面配置**：\n- 第 1 列：文字「修正前：pull-up 10k」 ｜ 文字「修正後：pull-up 改 2.2k」\n"
                "- 第 2 列：圖 1 ｜ 圖 2\n- 第 3 列：文字「第 3 個 clock 後多一根 glitch…」\n圖 1（位置：左側，寬 45%）\n圖 2（位置：右側，寬 45%）")
    board_facts = [r"J5[^\n。；]*2[^\n。；]*3", r"短接", r"D1[^\n]*(恆亮|燈)|(恆亮|燈)[^\n]*D1", r"SW1", r"REV B"]
    wave_facts = [r"glitch|突波", r"圖 1[^\n]*(glitch|突波|圈)|(紅|圈)[^\n]*圖 1", r"10\s*k", r"2\.2\s*k", r"SCL", r"1\s*V/div", r"2\s*[µuμ]s/div"]
    cases = [
        # 目前的做法：只把圖片本身送去描述，看不到簡報上疊的標註
        {"name": "ppt_board_image", "prompt": "baseline", "image": "board_plain.png", "context": context1, "facts": board_facts},
        # 新做法：整頁截圖一次看
        {"name": "ppt_board_slide", "prompt": "slide", "image": "slide-01.png", "context": context1, "facts": board_facts},
        {"name": "ppt_wave_image", "prompt": "baseline", "image": "wave_before.png", "context": context2, "facts": wave_facts},
        {"name": "ppt_wave_slide", "prompt": "slide", "image": "slide-02.png", "context": context2, "facts": wave_facts,
         "wrong": [r"向下|低電位脈衝|負脈衝"]},      # 突波是從低準位往上的
    ]
    with open(os.path.join(figures, "cases.json"), "w", encoding="utf-8") as handle:
        json.dump(cases, handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
