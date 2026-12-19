類型：封包格式
摘要：Figure 4-1. Command Frame Format

| 欄位 | 位置（offset） | 長度 | 值或說明 |
| :--- | :--- | :--- | :--- |
| SOF | 0 | 1 byte | 0xA5 |
| LEN | 1 | 1 byte | - |
| CMD | 2 | 1 byte | - |
| PAYLOAD | 3 | 0-255 bytes | - |
| CRC16 | 3+LEN | 2 bytes | LSB first |

其他註記：
- Byte offset shown above each field.
- CRC16 covers LEN, CMD and PAYLOAD.