類型：時序圖

摘要：Figure 5-2. SPI Write Timing，說明 SPI 寫入操作的時序波形與參數。

「訊號」
- CS#（Chip Select）：低電位有效。在 SCLK 啟動前變為低電位，傳輸結束後恢復高電位。
- SCLK（Serial Clock）：時脈訊號。在 CS# 拉低後開始輸出方波，傳輸結束後停止。
- MOSI（Master Out Slave In）：主從輸出資料線。在時脈期間依序送出 D7 到 D0。
- MISO（Master In Slave Out）：主從輸入資料線。在此寫入操作中呈現 Hi-Z（高阻抗/無效）。

「事件順序」
1. CS# 由高位準切換至低位準（選通）。
2. tCSS 時間經過（CS# Setup Time），圖示標註為 50 ns (min)。
3. SCLK 開始第一個上升沿，MOSI 上的 D7 資料被讀取。
4. SCLK 繼續產生後續的上升沿，依序讀取 MOSI 上的 D6、D5、D4、D3、D2、D1、D0。
5. 最後一個位元傳輸完成後，SCLK 維持低電位。
6. tCSH 時間經過（CS# Hold Time），圖示標註為 100 ns (min)。
7. CS# 由低位準切換回高位準（取消選通）。

「時間參數」
| 符號 | 數值 | 單位 | 條件 | 從哪個事件量到哪個事件 |
| :--- | :--- | :--- | :--- | :--- |
| tCSS | 50 | ns | min | CS# 下降沿 到 SCLK 第一個上升沿 |
| tCSH | 100 | ns | min | SCLK 最後一個下降沿 到 CS# 上升沿 |

「註記」
- Data is sampled on the rising edge of SCLK.（資料在 SCLK 的上升緣被採樣。）
- MSB first.（最高有效位元優先。）
- fSCLK max = 10 MHz.（SCLK 頻率最大值為 10 MHz。）