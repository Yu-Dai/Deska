類型：電路圖
摘要：Figure 6-1. I2C Interface Reference Circuit

元件：
| 編號 | 類型 | 值或型號 |
| :--- | :--- | :--- |
| U1 | MCU | - |
| R1 | 電阻 | 4.7k |
| R2 | 電阻 | 4.7k |
| C1 | 電容 | 100nF |
| J1 | 連接器 | - |

連接（未經驗證，請對照原圖）：
*   R1：3V3 — PA9（SDA 線，上拉）
*   R2：3V3 — PA10（SCL 線，上拉）
*   C1：SCL 線 — GND
*   J1 Pin 1 (3V3)：3V3 電源
*   J1 Pin 2 (SDA)：U1 PA9、R1 下端
*   J1 Pin 3 (SCL)：U1 PA10、R2 下端、C1 一端
*   J1 Pin 4 (GND)：GND 電源

功能：這是一個 I2C 介面參考電路，包含 SDA 與 SCL 的上拉電阻（R1, R2）以及一個連接在 SCL 與 GND 之間的電容（C1）。