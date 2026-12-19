類型：時序圖
摘要：Figure 5-2. SPI Write Timing

「訊號」
- CS#：片選訊號，低電位有效。在 SCLK 開始前變低，在 SCLK 結束後變高。
- SCLK：時脈訊號，方波。
- MOSI：主出從入資料線，依序傳輸 D7 到 D0。
- MISO：主入從出資料線，處於 Hi-Z（高阻抗）狀態。

「事件順序」
1. CS# 拉低，啟動通訊。
2. 經過 tCSS 時間後，SCLK 開始第一個上升沿。
3. SCLK 產生 8 個時脈週期。
4. MOSI 在每個 SCLK 上升沿被採樣，依序傳輸 D7, D6, D5, D4, D3, D2, D1, D0。
5. MISO 保持 Hi-Z。
6. SCLK 停止後，經過 tCSH 時間，CS# 拉高，結束通訊。

「時間參數」
| 符號 | 數值 | 單位 | 條件 | 從哪個事件量到哪個事件 |
| :--- | :--- | :--- | :--- | :--- |
| tCSS | 50 | ns | min | CS# 下降沿 到 SCLK 第一個上升沿 |
| tCSH | 100 | ns | min | SCLK 最後一個下降沿 到 CS# 上升沿 |

「註記」
- Data is sampled on the rising edge of SCLK.
- MSB first.
- fSCLK max = 10 MHz.