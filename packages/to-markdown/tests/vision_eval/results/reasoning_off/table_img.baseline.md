圖的類型：表格（方塊圖）

主要元件與彼此的關係：
此圖為一個四欄五列的表格，標題為「Table 8-1. Register Map」。表格內容描述四個暫存器（Register）的屬性，每一列代表一個暫存器，包含其位址、名稱、重置值與存取方式。各欄位之間無連接線或箭頭，僅以行列結構呈現對應關係。

圖上所有可辨識的文字、數值與單位：

標題：
- Table 8-1. Register Map

表頭欄位（第一列）：
- Addr
- Name
- Reset
- Access

資料列（第二至第五列）：

第二列：
- Addr: 0x00
- Name: CTRL
- Reset: 0x01
- Access: R/W

第三列：
- Addr: 0x04
- Name: STATUS
- Reset: 0x80
- Access: RO

第四列：
- Addr: 0x08
- Name: INT_EN
- Reset: 0x00
- Access: R/W

第五列：
- Addr: 0x0C
- Name: FIFO_CFG
- Reset: 0x1F
- Access: R/W

註：所有數值均為十六進位表示法（前綴 0x），單位未標示。R/W 代表讀寫（Read/Write），RO 代表唯讀（Read Only）。