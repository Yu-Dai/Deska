類型：訊息往來
摘要：Figure 4-3. Configuration Sequence

```mermaid
sequenceDiagram
    participant Host
    participant Device
    Host->>Device: GET_STATUS (0xA0)
    Device-->>Host: ACK
    Device-->>Host: STATUS = 0x01 (READY)
    Host->>Device: SET_CFG (0xA1), LEN = 16
    Device-->>Host: NAK (0x15)
```