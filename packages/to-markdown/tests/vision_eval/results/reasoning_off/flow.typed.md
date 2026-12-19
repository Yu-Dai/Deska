類型：流程圖
摘要：Figure 3-1. Boot Flow

```mermaid
flowchart TD
    A["Power On"] --> B["Load FW"]
    B --> C{"CRC OK?"}
    C -->|"Yes"| D["Normal Mode"]
    C -->|"No"| E{"Retry < 3?"}
    E -->|"Yes"| B
    E -->|"No"| F["Safe Mode"]
```