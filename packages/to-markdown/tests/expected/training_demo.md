---
source: "training_demo.pptx"
type: pptx
converter: "to-markdown 0.1.0"
mode: fast
slides: 6
---

# training_demo.pptx

## Slide 1: Demo Driver 教學

- 驅動程式架構
  - I2C 傳輸層
- 韌體更新流程

**講者備註：** 這頁先講整體架構，細節在後面。

## Slide 2: 開機流程

**圖中文字：** Power On、Load FW、Check CRC、Fail、Normal Mode

**連接關係：** Power On → Load FW；Load FW → Check CRC；Check CRC → Normal Mode；Check CRC → Fail（推測）

## Slide 3: 命令列表

| Cmd | Length | 說明 |
|---|---|---|
| 0xA0 | 4 | 讀取狀態 |
| 0xA1 | 16 | 寫入設定 |

## Slide 4: 修正前後波形

修正前：SCL 有 glitch

修正後：波形正常

**版面配置**（由上到下，同一列由左到右）：
- 第 1 列：圖 1 ｜ 圖 2
- 第 2 列：文字「修正前：SCL 有 glitch」 ｜ 文字「修正後：波形正常」

**圖 1**（位置：左側，寬 40%、高 40%）

![image.png](training_demo_assets/img-002.png)

**圖 2**（位置：右側，寬 40%、高 40%）

![image.png](training_demo_assets/img-001.png)

## Slide 5: 量測環境

示波器接在 TP3

電源由治具供應 3.3V

**版面配置**（由上到下，同一列由左到右）：
- 第 1 列：圖 1 ｜ 〔上→下：文字「示波器接在 TP3」；文字「電源由治具供應 3.3V」〕

**圖 1**（位置：左側，寬 50%、高 67%）

![image.png](training_demo_assets/img-003.png)

## Slide 6: 局部放大

**版面配置**（由上到下，同一列由左到右）：
- 第 1 列：〔重疊：圖 1、圖 2〕

**圖 1**（位置：中央，寬 80%、高 67%）

![image.png](training_demo_assets/img-004.png)

**圖 2**（位置：右側，寬 25%、高 27%）

![image.png](training_demo_assets/img-005.png)
