"""評測用的提示。BASELINE 是改版前的通用提示（留作對照），TYPED 與 SLIDE 是正式流程現在用的提示。"""

BASELINE = (
    "你在協助建立技術文件的知識庫。請用繁體中文描述這張圖，讓沒看到圖的人也能理解："
    "圖的類型（方塊圖、時序圖、電路圖、流程圖、照片、畫面截圖等）、主要元件與彼此的關係、"
    "圖上所有可辨識的文字、數值與單位。只描述看得到的內容；看不清楚的地方請直接說看不清楚，"
    "不要猜測。不要加開場白或結語。")

# 新的提示已經搬進正式流程，這裡直接引用，避免兩邊不一致
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
from tomd import vision  # noqa: E402

TYPED = vision._PROMPTS["describe"]     # 依圖片類型分流
SLIDE = vision._PROMPTS["slide"]        # 整頁投影片截圖
