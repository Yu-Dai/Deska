類型：電路圖
摘要：Figure 6-1. I2C Interface Reference Circuit

元件：
| 編號 | 類型 | 值或型號 |
| :--- | :--- | :--- |
| U1 | MCU | [?] |
| R1 | 電阻 | 4.7k |
| R2 | 電阻 | 4.7k |
| C1 | 電容 | 100nF |
| J1 | 接頭 | [?] |

連接：
- U1 PA9：連接到 R1 下端、R2 左側（無連接）、J1 Pin 2 (SDA)
- U1 PA10：連接到 R1 右側（無連接）、R2 下端、J1 Pin 3 (SCL)
- R1 上端：3V3
- R2 上端：3V3
- C1 上端：J1 Pin 3 (SCL)
- C1 下端：GND
- J1 Pin 1 (3V3)：3V3
- J1 Pin 4 (GND)：GND

功能：這是一個 I2C 介面參考電路，MCU 透過 PA9 和 PA10 分別作為 SDA 和 SCL 線，並透過 R1 和 R2 進行上拉。