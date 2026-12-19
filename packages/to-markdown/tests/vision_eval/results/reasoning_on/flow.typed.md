類型：流程圖
摘要：Figure 3-1. Boot Flow，說明系統開機載入韌體後的 CRC 檢查與重試邏輯。

```mermaid
flowchart TD
    A["Power On"] --> B["Load FW"]
    B --> C{"CRC OK?"}
    C -->|"Yes"| D["Normal Mode"]
    C -->|"No"| E{"Retry < 3?"}
    E -->|"Yes"| B
    E -->|"No"| F["Safe Mode"]
```