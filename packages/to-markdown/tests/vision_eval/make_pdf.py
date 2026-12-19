"""產生模擬業界 datasheet 的 PDF：每頁有商標、整頁浮水印、重複的警告 icon，另有 8 張內文圖。

用法：python make_pdf.py figures
需要 reportlab。用來量「轉出多少張圖」與「篩選規則留下哪些圖」。
"""
import os
import sys

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

CONTENT = ["block", "packet", "seq", "timing", "flow", "schematic", "chart", "board"]


def main(figures):
    path = os.path.join(figures, "datasheet_demo.pdf")
    width, height = A4
    pdf = canvas.Canvas(path, pagesize=A4)
    # 浮水印做成半透明圖，蓋滿整頁
    mark = Image.open(os.path.join(figures, "watermark.png")).convert("RGBA")
    mark.putalpha(mark.convert("L").point(lambda v: 0 if v > 240 else 120))
    mark_path = os.path.join(figures, "_watermark_alpha.png")
    mark.save(mark_path)
    images = {name: ImageReader(os.path.join(figures, name + ".png")) for name in CONTENT + ["logo", "icon"]}
    watermark = ImageReader(mark_path)

    pages = [CONTENT[i:i + 1] for i in range(len(CONTENT))] + [[], []]     # 8 頁有圖，2 頁純文字
    for number, names in enumerate(pages, 1):
        pdf.drawImage(watermark, 0, 0, width, height, mask="auto")
        pdf.drawImage(images["logo"], 40, height - 62, 140, 35)             # 頁首商標（在內文區上緣）
        pdf.setFont("Helvetica", 9)
        pdf.drawRightString(width - 40, height - 40, "DEMO-1234 Datasheet  Rev 1.2")
        pdf.drawCentredString(width / 2, 30, "Page %d of %d" % (number, len(pages)))
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(40, height - 100, "%d  Section %d" % (number, number))
        pdf.setFont("Helvetica", 10)
        y = height - 125
        for line in range(4):
            pdf.drawString(40, y, "This paragraph describes the behaviour of the DEMO-1234 device in section %d, line %d." % (number, line + 1))
            y -= 14
        for name in names:
            w, h = images[name].getSize()
            draw_w = 420
            draw_h = draw_w * h / w
            y -= draw_h + 10
            pdf.drawImage(images[name], 60, y, draw_w, draw_h)
            y -= 20
        # 警告 icon 加一行注意事項，每頁 1～2 個
        for i in range(1 + number % 2):
            y -= 44
            pdf.drawImage(images["icon"], 40, y, 32, 32, mask="auto")
            pdf.drawString(82, y + 12, "CAUTION: Do not exceed the absolute maximum ratings (note %d-%d)." % (number, i + 1))
        pdf.showPage()
    pdf.save()
    os.remove(mark_path)


if __name__ == "__main__":
    main(sys.argv[1])
