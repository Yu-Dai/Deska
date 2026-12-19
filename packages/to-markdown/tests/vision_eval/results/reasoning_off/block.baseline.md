圖的類型：方塊圖（Block Diagram）

主要元件與彼此的關係：
- 中央為「Sensor Hub」方塊，是系統的核心樞紐。
- 左側為「Host MCU」，透過雙向箭頭連接至 Sensor Hub，表示兩者之間有資料交換。
- 下方為「PMIC」，以單向箭頭指向 Sensor Hub，提供電源供應。
- 右上方為「IMU」，由 Sensor Hub 以單向箭頭輸出控制或資料給它。
- 右下方為「Temp Sensor」，以單向箭頭輸入訊號至 Sensor Hub。

圖上所有可辨識的文字、數值與單位：
- 標題：Figure 2-1. System Block Diagram
- 方塊內文字：
  - Host MCU
  - Sensor Hub
  - PMIC
  - IMU
  - Temp Sensor
- 連線旁標註（藍色字體）：
  - I2C 400 kHz（位於 Host MCU 與 Sensor Hub 之間的雙向箭頭上方）
  - INT（位於 Host MCU 與 Sensor Hub 之間的雙向箭頭下方）
  - SPI（位於 Sensor Hub 指向 IMU 的箭頭旁）
  - ADC_IN（位於 Temp Sensor 指向 Sensor Hub 的箭頭旁）
  - 3V3（位於 PMIC 指向 Sensor Hub 的箭頭旁）

所有內容均為圖中可見資訊，無推測或補充。