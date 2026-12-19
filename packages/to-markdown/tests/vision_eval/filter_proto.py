"""PDF 圖片篩選規則的原型：不用模型，先把不是內文的圖篩掉。

用法：python filter_proto.py 檔案.pdf
印出每一類被篩掉幾張、留下幾張。規則確認有效後再搬進 scripts/tomd/pdf.py。
"""
import collections
import sys

import pdfplumber

MIN_SIDE_PT = 28        # 邊長小於這個值：太小，看不出內容
MARGIN = 0.07           # 頁面上下各 7% 是頁首頁尾區
REPEAT = 3              # 同一張圖出現這麼多次以上：商標、icon
BACKGROUND = 0.5        # 佔頁面面積超過這個比例且該頁有文字：底圖、浮水印
ASPECT = 12             # 長寬比超過這個值：分隔線、色帶


def classify(path):
    kept, skipped = [], collections.Counter()
    with pdfplumber.open(path) as pdf:
        placements = []
        for number, page in enumerate(pdf.pages, 1):
            chars = len(page.chars)
            for image in page.images:
                placements.append((number, page, chars, image))
        # 同一個圖片物件被放了幾次（PDF 重複使用同一張圖時是同一個物件）
        uses = collections.Counter(image["stream"].objid for _, _, _, image in placements)
        for number, page, chars, image in placements:
            w, h = image["x1"] - image["x0"], image["bottom"] - image["top"]
            middle = (image["top"] + image["bottom"]) / 2
            if w < MIN_SIDE_PT or h < MIN_SIDE_PT:
                skipped["太小"] += 1
            elif uses[image["stream"].objid] >= REPEAT:
                skipped["重複出現（商標、icon、浮水印）"] += 1
            elif middle < page.height * MARGIN or middle > page.height * (1 - MARGIN):
                skipped["在頁首頁尾區"] += 1
            elif w * h > page.width * page.height * BACKGROUND and chars >= 20:
                skipped["底圖或浮水印"] += 1
            elif max(w, h) / min(w, h) > ASPECT:
                skipped["分隔線或色帶"] += 1
            else:
                kept.append((number, round(w), round(h)))
    return kept, skipped, len(placements)


if __name__ == "__main__":
    kept, skipped, total = classify(sys.argv[1])
    print("PDF 內的圖片共 %d 張，留下 %d 張" % (total, len(kept)))
    for reason, count in skipped.items():
        print("  略過 %d 張：%s" % (count, reason))
    for number, w, h in kept:
        print("  留下：第 %d 頁 %dx%d pt" % (number, w, h))
