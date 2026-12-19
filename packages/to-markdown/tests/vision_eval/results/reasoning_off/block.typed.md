類型：方塊圖
摘要：Figure 2-1. System Block Diagram

```mermaid
flowchart LR
    A["Host MCU"] <-->|"I2C 400 kHz"| B["Sensor Hub"]
    A <-->|"INT"| B
    C["PMIC"] -->|"3V3"| B
    B <-->|"SPI"| D["IMU"]
    B <-->|"ADC_IN"| E["Temp Sensor"]
```