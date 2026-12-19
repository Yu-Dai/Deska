類型：封包格式
摘要：Figure 4-1. Command Frame Format，說明指令封包的欄位結構與長度定義。

| 欄位 | 位置 (Offset) | 長度 | 值或說明 |
| :--- | :--- | :--- | :--- |
| SOF | 0 | 1 byte | 0xA5 |
| LEN | 1 | 1 byte | |
| CMD | 2 | 1 byte | |
| PAYLOAD | 3 | 0-255 bytes | |
| CRC16 | 3+LEN | 2 bytes | LSB first |

- Byte offset shown above each field.
- CRC16 covers LEN, CMD and PAYLOAD.