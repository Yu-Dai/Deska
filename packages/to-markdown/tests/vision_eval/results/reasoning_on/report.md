| 圖 | 提示 | 事實 | 邊 | 類型 | 字數 | 輸出 token | 秒 | 缺漏 | 寫錯 |
|---|---|---|---|---|---|---|---|---|---|
| packet | baseline | 10/10 | - |  | 806 | 1211 | 5.5 |  |  |
| packet | typed | 10/10 | - | 封包格式 | 347 | 949 | 2.3 |  |  |
| timing | baseline | 14/14 | - |  | 1366 | 1539 | 14.8 |  |  |
| timing | typed | 14/14 | - | 時序圖 | 620 | 1186 | 2.6 |  |  |
| flow | baseline | 6/6 | 0/6 |  | 342 | 969 | 2.1 | `Power On→Load FW`、`Load FW→CRC OK`、`CRC OK→Normal Mode`、`CRC OK→Retry`、`Retry→Load FW`、`Retry→Safe Mode` |  |
| flow | typed | 6/6 | 6/6 | 流程圖 | 260 | 1357 | 4.7 |  |  |
| block | baseline | 11/11 | 0/4 |  | 505 | 882 | 2.0 | `Host MCU→Sensor Hub`、`Sensor Hub→IMU`、`Temp Sensor→Sensor Hub`、`PMIC→Sensor Hub` |  |
| block | typed | 11/11 | 4/4 | 方塊圖 | 234 | 931 | 2.6 |  |  |
| schematic | baseline | 13/14 | - |  | 551 | 1388 | 2.7 | `上拉|pull-?up` | `(SDA|SCL)[^\n]*C1` |
| schematic | typed | 14/14 | - | 電路圖 | 633 | 1642 | 3.1 |  | `C1[^\n]*(SDA|SCL)`、`(SDA|SCL)[^\n]*C1` |
| chart | baseline | 11/11 | - |  | 767 | 1307 | 12.4 |  |  |
| chart | typed | 11/11 | - | 數據圖表 | 404 | 941 | 2.0 |  |  |
| table_img | baseline | 12/13 | - |  | 360 | 978 | 9.2 | `\|.*\|.*\|` |  |
| table_img | typed | 13/13 | - | 表格 | 219 | 536 | 1.6 |  |  |
| seq | baseline | 12/12 | 1/2 |  | 496 | 770 | 1.8 | `Device→Host` |  |
| seq | typed | 12/12 | 2/2 | 訊息往來 | 325 | 590 | 1.7 |  |  |
| ui | baseline | 11/11 | - |  | 423 | 891 | 2.0 |  |  |
| ui | typed | 11/11 | - | 畫面截圖 | 242 | 648 | 1.7 |  |  |
| board | baseline | 9/9 | - |  | 582 | 802 | 1.9 |  |  |
| board | typed | 9/9 | - | 標註照片 | 155 | 1522 | 4.1 |  |  |
| logo | baseline | - | - | （沒略過） | 200 | 594 | 6.2 |  |  |
| logo | typed | - | - | 裝飾（已略過） | 5 | 239 | 0.9 |  |  |
| icon | baseline | - | - | （沒略過） | 90 | 437 | 1.8 |  |  |
| icon | typed | - | - | 裝飾（已略過） | 5 | 1396 | 4.7 |  |  |
| watermark | baseline | - | - | （沒略過） | 184 | 583 | 1.7 |  |  |
| watermark | typed | - | - | 裝飾（已略過） | 5 | 236 | 1.1 |  |  |
| ppt_board_image | baseline | 3/5 | - |  | 388 | 1200 | 2.7 | `短接`、`D1[^\n]*(恆亮|燈)|(恆亮|燈)[^\n]*D1` |  |
| ppt_board_slide | slide | 5/5 | - |  | 420 | 1079 | 2.5 |  |  |
| ppt_wave_image | baseline | 4/7 | - |  | 430 | 4626 | 8.3 | `圖 1[^\n]*(glitch|突波|圈)|(紅|圈)[^\n]*圖 1`、`10\s*k`、`2\.2\s*k` |  |
| ppt_wave_slide | slide | 7/7 | - |  | 344 | 1418 | 3.1 |  |  |

模型：qwen/qwen3.6-35b-a3b　呼叫 30 次　費用合計約 0.0347 美元
