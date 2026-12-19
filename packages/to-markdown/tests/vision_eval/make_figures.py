"""產生看圖評測用的圖片與標準答案（開發用，需要 Pillow）。內容全部是虛構資料。

用法：python make_figures.py 輸出資料夾
每張圖都是程式畫的，所以圖上的訊號名、欄位、數值都有標準答案（truth.json），
可以用來比較不同提示或不同模型的轉寫品質。
"""
import json
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFont

_LATIN = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
_CJK = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
BLACK, RED, BLUE, GREY = (0, 0, 0), (220, 0, 0), (0, 70, 200), (120, 120, 120)


def font(size=22, cjk=False):
    for path in ((_CJK, _LATIN) if cjk else (_LATIN, _CJK)):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def canvas(w=1100, h=520):
    image = Image.new("RGB", (w, h), "white")
    return image, ImageDraw.Draw(image)


def text(d, xy, s, size=22, fill=BLACK, anchor="mm", cjk=False):
    d.text(xy, s, font=font(size, cjk), fill=fill, anchor=anchor)


def box(d, x, y, w, h, label, size=22, fill="white", outline=BLACK, cjk=False):
    d.rectangle((x, y, x + w, y + h), fill=fill, outline=outline, width=3)
    for i, line in enumerate(label.split("\n")):
        n = len(label.split("\n"))
        text(d, (x + w / 2, y + h / 2 + (i - (n - 1) / 2) * (size + 6)), line, size, cjk=cjk)
    return (x, y, w, h)


def arrow(d, p1, p2, fill=BLACK, width=3, head=14):
    d.line((p1, p2), fill=fill, width=width)
    angle = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    for da in (2.6, -2.6):
        d.line((p2, (p2[0] + head * math.cos(angle + da), p2[1] + head * math.sin(angle + da))),
               fill=fill, width=width)


def mid(b, side):
    x, y, w, h = b
    return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[side]


# ---------- 各張圖 ----------

def packet():
    image, d = canvas(1100, 300)
    text(d, (550, 35), "Figure 4-1. Command Frame Format", 24)
    fields = [("SOF", "0xA5", "1 byte", 130), ("LEN", "", "1 byte", 130), ("CMD", "", "1 byte", 130),
              ("PAYLOAD", "", "0-255 bytes", 400), ("CRC16", "LSB first", "2 bytes", 210)]
    x = 50
    offsets = ["0", "1", "2", "3", "3+LEN"]
    for (name, note, size, w), off in zip(fields, offsets):
        box(d, x, 110, w, 80, name + ("\n" + note if note else ""))
        text(d, (x + w / 2, 215), size, 20, GREY)
        text(d, (x + 4, 92), off, 18, BLUE, anchor="lm")
        x += w
    text(d, (50, 265), "Byte offset shown above each field. CRC16 covers LEN, CMD and PAYLOAD.", 20, anchor="lm")
    return image, {
        "expect": "封包格式",
        "facts": [r"SOF", r"0xA5", r"LEN", r"CMD", r"PAYLOAD", r"0\s*[-–~至到]\s*255", r"CRC16",
                  r"LSB", r"3\s*\+\s*LEN", r"CRC16[^\n]*2|2\s*(bytes?|位元組)"],
    }


def timing():
    image, d = canvas(1100, 560)
    text(d, (550, 30), "Figure 5-2. SPI Write Timing", 24)
    rows = {"CS#": 110, "SCLK": 220, "MOSI": 330, "MISO": 440}
    for name, y in rows.items():
        text(d, (70, y), name, 24)
    hi, lo = -30, 30
    # CS#：高 → 低 → 高
    y = rows["CS#"]
    d.line([(130, y + hi), (220, y + hi), (220, y + lo), (900, y + lo), (900, y + hi), (1050, y + hi)], fill=BLACK, width=3)
    # SCLK：8 個脈波，閒置為低
    y = rows["SCLK"]
    points = [(130, y + lo), (300, y + lo)]
    x = 300
    for _ in range(8):
        points += [(x, y + hi), (x + 30, y + hi), (x + 30, y + lo), (x + 60, y + lo)]
        x += 60
    points.append((1050, y + lo))
    d.line(points, fill=BLACK, width=3)
    # MOSI：D7..D0
    y = rows["MOSI"]
    d.line([(130, y), (270, y)], fill=GREY, width=3)
    x = 270
    for bit in range(7, -1, -1):
        d.polygon([(x, y), (x + 8, y + hi), (x + 52, y + hi), (x + 60, y), (x + 52, y + lo), (x + 8, y + lo)], outline=BLACK, width=3)
        text(d, (x + 30, y), "D%d" % bit, 18)
        x += 60
    d.line([(x, y), (1050, y)], fill=GREY, width=3)
    # MISO：Hi-Z
    y = rows["MISO"]
    d.line([(130, y), (1050, y)], fill=GREY, width=3)
    text(d, (590, y - 22), "Hi-Z", 20, GREY)
    # 時間標註
    for x1, x2, label, yy in ((220, 300, "tCSS = 50 ns (min)", 165), (750, 900, "tCSH = 100 ns (min)", 165)):
        arrow(d, (x1 + 4, yy), (x2 - 2, yy), BLUE, 2, 10)
        arrow(d, (x2 - 4, yy), (x1 + 2, yy), BLUE, 2, 10)
        d.line([(x1, yy - 18), (x1, yy + 18)], fill=BLUE, width=1)
        d.line([(x2, yy - 18), (x2, yy + 18)], fill=BLUE, width=1)
        if x1 < 400:
            text(d, (x2 + 12, yy), label, 18, BLUE, "lm")
        else:
            text(d, (x1 - 12, yy), label, 18, BLUE, "rm")
    text(d, (550, 520), "Data is sampled on the rising edge of SCLK. MSB first. fSCLK max = 10 MHz.", 20)
    return image, {
        "expect": "時序圖",
        "facts": [r"CS#?", r"SCLK", r"MOSI", r"MISO", r"tCSS", r"50\s*\|?\s*ns", r"tCSH", r"100\s*\|?\s*ns",
                  r"D7", r"D0", r"上升|rising", r"MSB", r"10\s*MHz", r"Hi-?Z|高阻"],
    }


def flow():
    image, d = canvas(1100, 620)
    text(d, (550, 30), "Figure 3-1. Boot Flow", 24)
    a = box(d, 60, 90, 190, 70, "Power On")
    b = box(d, 340, 90, 190, 70, "Load FW")
    # 菱形
    def diamond(cx, cy, label):
        d.polygon([(cx, cy - 60), (cx + 130, cy), (cx, cy + 60), (cx - 130, cy)], outline=BLACK, fill="white", width=3)
        text(d, (cx, cy), label, 22)
        return (cx - 130, cy - 60, 260, 120)
    c = diamond(760, 125, "CRC OK?")
    e = box(d, 665, 300, 190, 70, "Normal Mode")
    f = diamond(435, 335, "Retry < 3?")
    g = box(d, 340, 500, 190, 70, "Safe Mode")
    arrow(d, mid(a, "r"), mid(b, "l"))
    arrow(d, mid(b, "r"), mid(c, "l"))
    arrow(d, mid(c, "b"), mid(e, "t")); text(d, (795, 240), "Yes", 20, BLUE)
    d.line([mid(c, "r"), (1000, 125), (1000, 440), (435, 440)], fill=BLACK, width=3)
    arrow(d, (435, 440), mid(f, "b")); text(d, (960, 100), "No", 20, BLUE)
    arrow(d, mid(f, "t"), mid(b, "b")); text(d, (470, 225), "Yes", 20, BLUE)
    d.line([mid(f, "l"), (200, 335), (200, 535)], fill=BLACK, width=3)
    arrow(d, (200, 535), mid(g, "l")); text(d, (250, 310), "No", 20, BLUE)
    return image, {
        "expect": "流程圖",
        "facts": [r"Power On", r"Load FW", r"CRC OK", r"Normal Mode", r"Retry\s*<\s*3", r"Safe Mode"],
        # 邊：(起點, 終點)，評分時在 Mermaid 或文字裡找「起點 … 終點」出現在同一行
        "edges": [("Power On", "Load FW"), ("Load FW", "CRC OK"), ("CRC OK", "Normal Mode"),
                  ("CRC OK", "Retry"), ("Retry", "Load FW"), ("Retry", "Safe Mode")],
    }


def block():
    image, d = canvas(1100, 560)
    text(d, (550, 30), "Figure 2-1. System Block Diagram", 24)
    host = box(d, 60, 220, 200, 100, "Host MCU")
    hub = box(d, 440, 220, 220, 100, "Sensor Hub")
    imu = box(d, 840, 110, 200, 80, "IMU")
    temp = box(d, 840, 350, 200, 80, "Temp Sensor")
    pmic = box(d, 450, 440, 200, 80, "PMIC")
    arrow(d, (260, 250), (440, 250)); arrow(d, (440, 250), (260, 250))
    text(d, (350, 228), "I2C 400 kHz", 18, BLUE)
    arrow(d, (440, 295), (260, 295)); text(d, (350, 315), "INT", 18, BLUE)
    arrow(d, (660, 245), (840, 150)); arrow(d, (840, 150), (660, 245))
    text(d, (730, 165), "SPI", 18, BLUE)
    arrow(d, (840, 390), (660, 295)); text(d, (735, 370), "ADC_IN", 18, BLUE)
    arrow(d, mid(pmic, "t"), mid(hub, "b")); text(d, (590, 380), "3V3", 18, BLUE)
    return image, {
        "expect": "方塊圖",
        "facts": [r"Host MCU", r"Sensor Hub", r"IMU", r"Temp Sensor", r"PMIC", r"I2C", r"400\s*kHz",
                  r"INT", r"SPI", r"ADC_IN", r"3V3"],
        "edges": [("Host MCU", "Sensor Hub"), ("Sensor Hub", "IMU"), ("Temp Sensor", "Sensor Hub"),
                  ("PMIC", "Sensor Hub")],
        # INT 與 ADC_IN 是單向箭頭，寫成雙向就是錯
        "wrong": [r"<-->[^\n]*INT", r"<-->[^\n]*ADC_IN"],
    }


def schematic():
    image, d = canvas(1100, 600)
    text(d, (550, 30), "Figure 6-1. I2C Interface Reference Circuit", 24)
    # 電源軌
    d.line([(300, 110), (760, 110)], fill=BLACK, width=3); text(d, (270, 110), "3V3", 22)
    d.line([(300, 530), (760, 530)], fill=BLACK, width=3); text(d, (270, 530), "GND", 22)
    # U1
    box(d, 60, 230, 170, 200, "U1\nMCU")
    text(d, (238, 280), "PA9", 16, anchor="lb"); text(d, (238, 380), "PA10", 16, anchor="lb")
    # 訊號線
    d.line([(230, 285), (860, 285)], fill=BLACK, width=3); text(d, (680, 268), "SDA", 20, BLUE)
    d.line([(230, 385), (860, 385)], fill=BLACK, width=3); text(d, (680, 368), "SCL", 20, BLUE)
    # 上拉電阻
    def resistor(x, y1, y2, name, value):
        d.line([(x, y1), (x, y1 + 30)], fill=BLACK, width=3)
        d.rectangle((x - 14, y1 + 30, x + 14, y1 + 110), outline=BLACK, width=3)
        d.line([(x, y1 + 110), (x, y2)], fill=BLACK, width=3)
        d.ellipse((x - 6, y2 - 6, x + 6, y2 + 6), fill=BLACK)
        text(d, (x + 22, y1 + 55), name, 20, anchor="lm"); text(d, (x + 22, y1 + 82), value, 18, anchor="lm")
    resistor(380, 110, 285, "R1", "4.7k")
    resistor(520, 110, 385, "R2", "4.7k")
    # 去耦電容
    x = 620
    d.line([(x, 110), (x, 440)], fill=BLACK, width=3)
    d.line([(x - 26, 440), (x + 26, 440)], fill=BLACK, width=4)
    d.line([(x - 26, 454), (x + 26, 454)], fill=BLACK, width=4)
    d.line([(x, 454), (x, 530)], fill=BLACK, width=3)
    d.rectangle((x - 3, 284, x + 3, 286), fill="white"); d.rectangle((x - 3, 384, x + 3, 386), fill="white")
    d.arc((x - 10, 275, x + 10, 295), 270, 90, fill=BLACK, width=3)
    d.arc((x - 10, 375, x + 10, 395), 270, 90, fill=BLACK, width=3)
    text(d, (x + 34, 436), "C1", 20, anchor="lm"); text(d, (x + 34, 462), "100nF", 18, anchor="lm")
    # J1
    d.rectangle((860, 160, 1000, 500), outline=BLACK, width=3); text(d, (930, 140), "J1", 22)
    for i, (name, y) in enumerate((("3V3", 210), ("SDA", 285), ("SCL", 385), ("GND", 460)), 1):
        text(d, (875, y), "%d" % i, 18, anchor="lm"); text(d, (945, y), name, 20)
    d.line([(760, 110), (800, 110), (800, 210), (860, 210)], fill=BLACK, width=3)
    d.line([(760, 530), (800, 530), (800, 460), (860, 460)], fill=BLACK, width=3)
    return image, {
        "expect": "電路圖",
        "facts": [r"U1", r"R1", r"R2", r"4\.7\s*k", r"C1", r"100\s*nF", r"J1", r"SDA", r"SCL",
                  r"PA9", r"PA10", r"3V3", r"GND", r"上拉|pull-?up"],
        # C1 接在 3V3 與 GND 之間，只是跨過 SDA、SCL（有跨線弧），沒有接到它們
        "wrong": [r"C1[^\n]*(SDA|SCL)", r"(SDA|SCL)[^\n]*C1"],
    }


def chart():
    image, d = canvas(1000, 600)
    text(d, (500, 30), "Figure 7-3. Supply Current vs. Temperature", 24)
    x0, y0, x1, y1 = 130, 500, 920, 90
    d.line([(x0, y0), (x1, y0)], fill=BLACK, width=3); d.line([(x0, y0), (x0, y1)], fill=BLACK, width=3)
    temps = [-40, 0, 25, 60, 85]
    def px(t): return x0 + (t + 40) / 125 * (x1 - x0)
    def py(v): return y0 - v / 200 * (y0 - y1)
    for t in temps:
        d.line([(px(t), y0), (px(t), y0 + 8)], fill=BLACK, width=2); text(d, (px(t), y0 + 26), str(t), 18)
    for v in range(0, 201, 50):
        d.line([(x0 - 8, py(v)), (x0, py(v))], fill=BLACK, width=2); text(d, (x0 - 36, py(v)), str(v), 18)
        d.line([(x0, py(v)), (x1, py(v))], fill=(225, 225, 225), width=1)
    text(d, (525, 560), "Temperature (°C)", 20)
    label = Image.new("RGBA", (260, 40), (255, 255, 255, 0))
    ImageDraw.Draw(label).text((130, 20), "Current (µA)", font=font(20), fill=BLACK, anchor="mm")
    image.paste(label.rotate(90, expand=True), (20, 170), label.rotate(90, expand=True))
    series = {"Active": ([90, 100, 120, 150, 180], BLUE), "Sleep": ([5, 8, 10, 22, 40], RED)}
    for name, (values, color) in series.items():
        points = [(px(t), py(v)) for t, v in zip(temps, values)]
        d.line(points, fill=color, width=4)
        for p in points:
            d.ellipse((p[0] - 6, p[1] - 6, p[0] + 6, p[1] + 6), fill=color)
    d.line([(160, 115), (210, 115)], fill=BLUE, width=4); text(d, (220, 115), "Active", 20, anchor="lm")
    d.line([(160, 150), (210, 150)], fill=RED, width=4); text(d, (220, 150), "Sleep", 20, anchor="lm")
    text(d, (760, 115), "VDD = 3.3 V", 20)
    return image, {
        "expect": "數據圖表",
        "facts": [r"Temperature", r"°C|℃", r"Current", r"µA|uA|μA", r"Active", r"Sleep", r"3\.3\s*V",
                  r"\b1[12]\d\b", r"\b1[78]\d\b", r"-40", r"85"],
    }


def table_img():
    image, d = canvas(900, 330)
    text(d, (450, 30), "Table 8-1. Register Map", 24)
    rows = [("Addr", "Name", "Reset", "Access"), ("0x00", "CTRL", "0x01", "R/W"),
            ("0x04", "STATUS", "0x80", "RO"), ("0x08", "INT_EN", "0x00", "R/W"), ("0x0C", "FIFO_CFG", "0x1F", "R/W")]
    widths = [170, 250, 190, 190]
    y = 60
    for r, row in enumerate(rows):
        x = 50
        for w, cell in zip(widths, row):
            d.rectangle((x, y, x + w, y + 50), outline=BLACK, width=2, fill=(230, 230, 230) if r == 0 else "white")
            text(d, (x + w / 2, y + 25), cell, 22)
            x += w
        y += 50
    return image, {
        "expect": "表格",
        "facts": [r"0x00", r"CTRL", r"0x01", r"0x04", r"STATUS", r"0x80", r"RO", r"0x08", r"INT_EN",
                  r"0x0C", r"FIFO_CFG", r"0x1F", r"\|.*\|.*\|"],
    }


def seq():
    image, d = canvas(900, 560)
    text(d, (450, 30), "Figure 4-3. Configuration Sequence", 24)
    hx, dx = 220, 680
    box(d, hx - 80, 60, 160, 50, "Host"); box(d, dx - 80, 60, 160, 50, "Device")
    d.line([(hx, 110), (hx, 530)], fill=GREY, width=2); d.line([(dx, 110), (dx, 530)], fill=GREY, width=2)
    messages = [(1, "GET_STATUS (0xA0)"), (0, "ACK"), (0, "STATUS = 0x01 (READY)"),
                (1, "SET_CFG (0xA1), LEN = 16"), (0, "NAK (0x15)")]
    y = 170
    for to_device, label in messages:
        arrow(d, (hx, y), (dx, y)) if to_device else arrow(d, (dx, y), (hx, y))
        text(d, (450, y - 20), label, 20, BLUE)
        y += 80
    return image, {
        "expect": "訊息往來",
        "facts": [r"Host", r"Device", r"GET_STATUS", r"0xA0", r"ACK", r"0x01", r"READY", r"SET_CFG",
                  r"0xA1", r"16", r"NAK", r"0x15"],
        "edges": [("Host", "Device"), ("Device", "Host")],
    }


def ui():
    image, d = canvas(900, 520)
    d.rectangle((0, 0, 900, 50), fill=(40, 60, 120)); text(d, (20, 25), "FW Update Tool v1.2.0", 22, "white", "lm")
    for i, (key, value) in enumerate((("Port", "COM3"), ("Baud rate", "115200"), ("Firmware", "demo_v2.3.bin"))):
        y = 100 + i * 60
        text(d, (40, y), key, 22, anchor="lm")
        d.rectangle((220, y - 22, 620, y + 22), outline=GREY, width=2); text(d, (232, y), value, 22, anchor="lm")
    d.rectangle((680, 78, 840, 122), fill=(210, 210, 210), outline=BLACK); text(d, (760, 100), "Start", 22)
    d.rectangle((40, 290, 840, 330), outline=GREY, width=2); d.rectangle((42, 292, 42 + 0.62 * 796, 328), fill=(90, 170, 90))
    text(d, (860, 310), "62%", 20, anchor="lm")
    text(d, (40, 390), "Error 0x17: CRC mismatch at block 124", 24, RED, "lm")
    d.rectangle((28, 362, 560, 418), outline=RED, width=4)
    text(d, (40, 460), "Retry count: 3 / 3", 20, anchor="lm")
    return image, {
        "expect": "畫面截圖",
        "facts": [r"FW Update Tool", r"1\.2\.0", r"COM3", r"115200", r"demo_v2\.3\.bin", r"62\s*%",
                  r"0x17", r"CRC mismatch", r"124", r"3\s*/\s*3", r"紅"],
    }


def board(annotated=True):
    """模擬的電路板俯視圖。annotated=False 時不畫紅框與箭頭（給簡報疊圖案用）。"""
    image, d = canvas(1000, 620)
    d.rectangle((40, 40, 960, 580), fill=(20, 110, 60), outline=(10, 60, 30), width=6)
    white, pad = (235, 235, 235), (200, 170, 60)
    def chip(x, y, w, h, name):
        d.rectangle((x, y, x + w, y + h), fill=(30, 30, 30)); text(d, (x + w / 2, y + h / 2), name, 20, white)
    chip(380, 230, 200, 160, "U3"); chip(700, 120, 120, 80, "U5")
    def header(x, y, n, name):
        text(d, (x + (n * 44) / 2 - 22, y - 34), name, 22, white)
        for i in range(n):
            d.rectangle((x + i * 44 - 14, y - 14, x + i * 44 + 14, y + 14), fill=pad, outline=BLACK)
            text(d, (x + i * 44, y + 32), str(i + 1), 18, white)
    header(140, 150, 3, "J5"); header(140, 300, 3, "J6"); header(660, 470, 4, "J2")
    d.ellipse((150, 440, 230, 520), fill=(60, 60, 60), outline=white, width=3); text(d, (190, 545), "SW1", 20, white)
    d.rectangle((760, 300, 800, 340), fill=(230, 60, 60)); text(d, (780, 362), "D1", 20, white)
    text(d, (500, 70), "DEMO-EVB REV B", 22, white)
    if annotated:
        d.rectangle((160, 130, 256, 202), outline=RED, width=6)          # 框住 J5 的 2、3 腳
        arrow(d, (340, 100), (264, 140), RED, 6, 22)
        d.ellipse((745, 285, 815, 355), outline=RED, width=6)             # 圈住 D1
    return image, {
        "expect": "標註照片",
        "facts": [r"J5", r"J6", r"U3", r"SW1", r"D1", r"REV B", r"紅", r"J5[^\n。]*(2[^\n。]*3)", r"D1[^\n]*(圈|框|標)|(圈|框|標)[^\n]*D1"],
    }


def wave(glitch):
    """示波器畫面風格的 SCL 波形。glitch=True 時第三個脈波後有一根突波。"""
    image, d = canvas(700, 400)
    d.rectangle((0, 0, 700, 400), fill=(10, 20, 30))
    for x in range(50, 700, 100):
        d.line([(x, 0), (x, 400)], fill=(40, 60, 70))
    for y in range(50, 400, 100):
        d.line([(0, y), (700, y)], fill=(40, 60, 70))
    points, x = [(0, 300)], 60
    for i in range(5):
        points += [(x, 300), (x, 120), (x + 60, 120), (x + 60, 300)]
        if glitch and i == 2:
            points += [(x + 84, 300), (x + 88, 170), (x + 92, 300)]
        x += 120
    points.append((700, 300))
    d.line(points, fill=(240, 220, 60), width=3)
    text(d, (20, 24), "CH1 SCL  1 V/div  2 µs/div", 18, (240, 220, 60), "lm")
    return image, {}


def logo():
    image, d = canvas(360, 90)
    d.polygon([(20, 70), (55, 15), (90, 70)], fill=BLUE)
    text(d, (105, 45), "ACME SEMI", 34, BLUE, "lm")
    return image, {"expect": "裝飾", "facts": []}


def icon():
    image, d = canvas(64, 64)
    d.polygon([(32, 6), (60, 58), (4, 58)], fill=(250, 200, 0), outline=BLACK)
    text(d, (32, 40), "!", 30)
    return image, {"expect": "裝飾", "facts": []}


def watermark():
    image = Image.new("RGB", (900, 1200), "white")
    layer = Image.new("RGBA", (1400, 300), (255, 255, 255, 0))
    ImageDraw.Draw(layer).text((700, 150), "CONFIDENTIAL", font=font(150), fill=(225, 225, 225, 255), anchor="mm")
    layer = layer.rotate(50, expand=True)
    image.paste(layer, ((900 - layer.width) // 2, (1200 - layer.height) // 2), layer)
    return image, {"expect": "裝飾", "facts": []}


FIGURES = {"packet": packet, "timing": timing, "flow": flow, "block": block, "schematic": schematic,
           "chart": chart, "table_img": table_img, "seq": seq, "ui": ui, "board": board,
           "logo": logo, "icon": icon, "watermark": watermark}


def main(out):
    os.makedirs(out, exist_ok=True)
    truth = {}
    for name, draw in FIGURES.items():
        image, info = draw()
        image.save(os.path.join(out, name + ".png"))
        truth[name] = info
    board(False)[0].save(os.path.join(out, "board_plain.png"))
    wave(True)[0].save(os.path.join(out, "wave_before.png"))
    wave(False)[0].save(os.path.join(out, "wave_after.png"))
    with open(os.path.join(out, "truth.json"), "w", encoding="utf-8") as handle:
        json.dump(truth, handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
