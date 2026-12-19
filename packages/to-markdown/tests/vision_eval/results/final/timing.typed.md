類型：時序圖
摘要：Figure 5-2. SPI Write Timing，說明 SPI 寫入操作的時序關係。

「訊號」
- CS#：片選訊號，低電位有效。在資料傳輸前拉低，傳輸結束後拉高。
- SCLK：時脈訊號。在 CS# 拉低後開始產生方波，資料在上升沿被採樣。
- MOSI：主出從入資料線。依序輸出 D7 至 D0 共 8 個位元。
- MISO：主入從出資料線。在寫入期間呈現 Hi-Z（高阻抗）狀態。

「事件順序」
1. CS# 拉低（Active Low），啟動通訊。
2. 經過 tCSS 延遲時間。
3. SCLK 開始產生時脈。
4. MOSI 輸出 D7 位元（對應第一個 SCLK 上升沿）。
5. MOSI 輸出 D6 位元。
6. MOSI 輸出 D5 位元。
7. MOSI 輸出 D4 位元。
8. MOSI 輸出 D3 位元。
9. MOSI 輸出 D2 位元。
10. MOSI 輸出 D1 位元。
11. MOSI 輸出 D0 位元（對應最後一個 SCLK 上升沿）。
12. SCLK 停止運作。
13. 經過 tCSH 延遲時間。
14. CS# 拉高，結束通訊。

「時間參數」
| 符號 | 數值 | 單位 | 條件 | 從哪個事件量到哪個事件 |
| :--- | :--- | :--- | :--- | :--- |
| tCSS | 50 | ns | min | 從 CS# 拉低到 SCLK 第一個上升沿 |
| tCSH | 100 | ns | min | 從 SCLK 最後一個下降沿到 CS# 拉高 |

「註記」
- Data is sampled on the rising edge of SCLK.（資料在 SCLK 上升沿被採樣）
- MSB first.（最高有效位元優先，即先傳 D7）
- fSCLK max = 10 MHz.