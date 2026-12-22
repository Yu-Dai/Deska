---
source: "register_demo.xlsx"
type: xlsx
converter: "to-markdown 0.1.0"
mode: fast
sheets: ["Register", "Protocol", "Bugs"]
hidden_sheets_skipped: ["tmp"]
---

# register_demo.xlsx

## Sheet: Register

### Table 1 (A1:F9)

**Demo IC Register Map（模擬資料）**

| Addr | Name | Bit | Field / Name | Field / Default | Field / Description |
|---|---|---|---|---|---|
| 0x1F | CTRL | 7:4 | MODE | 0x0 | Operating mode<br>0: idle \| 1: scan |
| 0x1F | CTRL | 3:0 | GAIN | 0x3 | Analog gain |
| 0x20 | STATUS | 7 | BUSY | 0x0 | Busy flag |
| 0x20 | STATUS | 6:1 | RSVD | 0x00 | Reserved |
| 0x20 | STATUS | 0 | ERR | 0x0 | Error flag |
| 0x21 | CHIP_ID | 7:0 | ID | 0xA5 | Chip ID |

### Table 2 (H2:K4)

| Rev | Date | Yield | Lot |
|---|---|---|---|
| 1.5 | 2026-03-09 | 97.31% | 0007 |
| 2.0 | 2026-11-02 | 98.50% | 0042 |

### Text 3 (A11:A11)

Note: all registers reset to default on power-on.

### Table 4 (A13:C15)

| Cmd | Length | Total |
|---|---|---|
| 0xA0 | 4 | =B14*2 |
| 0xA1 | 16 | =B15*2 |

**公式**（表格裡是計算結果，這裡是算法；每條公式下面說明它用到的格子是什麼）

- C14:C15（Total）：`=B14*2`（共 2 格，以 C14 為例，其餘各格依相對位置類推）
  - 用到的格子：B 欄＝Length

**儲存格註解**

- F7：保留位元，寫入時必須為 0

## Sheet: Protocol

### Table 1 (A1:C3)

| Step | Direction | Payload |
|---|---|---|
| 1 | Host → IC | 0xA0 0x00 0x1F |
| 2 | IC → Host | 0x5A |

## Sheet: Bugs

### Table 1 (A1:D3)

| ID | 標題 | 狀態 | 截圖 |
|---|---|---|---|
| BUG-011 | 開機後 LED 不亮 | Closed |  |
| BUG-012 | 韌體更新到 62% 失敗 | Open |  |

**圖片所在列（第 3 列）：** ID：BUG-012｜標題：韌體更新到 62% 失敗｜狀態：Open

![圖片（錨定 D3）](register_demo_assets/img-002.png)
