類型：電路圖
摘要：Figure 6-1. I2C Interface Reference Circuit

「元件」
| 編號 | 類型 | 值或型號 |
| :--- | :--- | :--- |
| U1 | MCU | [?] |
| R1 | Resistor | 4.7k |
| R2 | Resistor | 4.7k |
| C1 | Capacitor | 100nF |
| J1 | Connector | 4-pin |

「連接」
*   U1 (PA9) — R1 (SDA 端)
*   R1 (3V3 端) — 3V3 電源軌
*   U1 (PA10) — R2 (SCL 端)
*   R2 (3V3 端) — 3V3 電源軌
*   C1 (3V3 端) — 3V3 電源軌
*   C1 (GND 端) — GND 地線
*   J1 Pin 1 (3V3) — 3V3 電源軌
*   J1 Pin 2 (SDA) — SDA 訊號線 (U1 PA9 / R1 連接點)
*   J1 Pin 3 (SCL) — SCL 訊號線 (U1 PA10 / R2 連接點)
*   J1 Pin 4 (GND) — GND 地線

「功能」
這是一個 I2C 介面參考電路，包含 SDA 和 SCL 的上拉電阻 (R1, R2) 以及電源去耦電容 (C1)，並透過 J1 連接器引出 3V3、GND、SDA 和 SCL 訊號。