類型：流程圖
摘要：Figure 3-1. Boot Flow，說明系統開機時載入韌體並進行 CRC 檢查的流程，若檢查失敗會嘗試重試三次，否則進入安全模式。

```mermaid
flowchart TD
    A["Power On"] --> B["Load FW"]
    B --> C{"CRC OK?"}
    C -->|"Yes"| D["Normal Mode"]
    C -->|"No"| E{"Retry < 3?"}
    E -->|"Yes"| B
    E -->|"No"| F["Safe Mode"]
```