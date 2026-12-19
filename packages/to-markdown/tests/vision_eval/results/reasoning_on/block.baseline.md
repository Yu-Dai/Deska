這是一張系統方塊圖（System Block Diagram），標題為「Figure 2-1. System Block Diagram」。

圖中包含五個主要方塊元件，分別為「Host MCU」、「Sensor Hub」、「PMIC」、「IMU」與「Temp Sensor」。各元件間的連接關係與標示如下：

1.  **Host MCU 與 Sensor Hub**：兩者之間有雙向連接。
    *   上方連接線標示為「I2C 400 kHz」（藍色字體）。
    *   下方連接線標示為「INT」（藍色字體）。
2.  **Sensor Hub 與 IMU**：有一條單向箭頭從 Sensor Hub 指向 IMU，連接線旁標示為「SPI」（藍色字體）。
3.  **Sensor Hub 與 Temp Sensor**：有一條單向箭頭從 Temp Sensor 指向 Sensor Hub，連接線旁標示為「ADC_IN」（藍色字體）。
4.  **PMIC 與 Sensor Hub**：有一條單向箭頭從下方的 PMIC 指向上方的 Sensor Hub，連接線旁標示為「3V3」（藍色字體）。