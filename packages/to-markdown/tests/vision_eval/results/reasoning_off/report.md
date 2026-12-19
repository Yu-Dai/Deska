| 圖 | 提示 | 事實 | 邊 | 類型 | 字數 | 輸出 token | 秒 | 缺漏 | 寫錯 |
|---|---|---|---|---|---|---|---|---|---|
| packet | baseline | 10/10 | - |  | 607 | 347 | 1.3 |  |  |
| packet | typed | 10/10 | - | 封包格式 | 340 | 158 | 0.9 |  |  |
| timing | baseline | 14/14 | - |  | 978 | 597 | 5.5 |  |  |
| timing | typed | 14/14 | - | 時序圖 | 872 | 515 | 1.6 |  |  |
| flow | baseline | 6/6 | 0/6 |  | 520 | 333 | 2.2 | `Power On→Load FW`、`Load FW→CRC OK`、`CRC OK→Normal Mode`、`CRC OK→Retry`、`Retry→Load FW`、`Retry→Safe Mode` |  |
| flow | typed | 6/6 | 6/6 | 流程圖 | 234 | 96 | 0.7 |  |  |
| block | baseline | 11/11 | 0/4 |  | 616 | 333 | 1.1 | `Host MCU→Sensor Hub`、`Sensor Hub→IMU`、`Temp Sensor→Sensor Hub`、`PMIC→Sensor Hub` |  |
| block | typed | 11/11 | 4/4 | 方塊圖 | 237 | 102 | 0.6 |  | `<-->[^\n]*INT`、`<-->[^\n]*ADC_IN` |
| schematic | baseline | 13/14 | - |  | 725 | 525 | 5.7 | `上拉|pull-?up` | `C1[^\n]*(SDA|SCL)` |
| schematic | typed | 14/14 | - | 電路圖 | 465 | 312 | 1.0 |  | `C1[^\n]*(SDA|SCL)` |
| chart | baseline | 9/11 | - |  | 815 | 472 | 1.4 | `\b1[12]\d\b`、`\b1[78]\d\b` |  |
| chart | typed | 11/11 | - | 數據圖表 | 395 | 251 | 2.8 |  |  |
| table_img | baseline | 12/13 | - |  | 573 | 330 | 1.7 | `\|.*\|.*\|` |  |
| table_img | typed | 13/13 | - | 表格 | 219 | 116 | 1.1 |  |  |
| seq | baseline | 12/12 | 0/2 |  | 593 | 311 | 1.1 | `Host→Device`、`Device→Host` |  |
| seq | typed | 12/12 | 2/2 | 訊息往來 | 299 | 107 | 0.7 |  |  |
| ui | baseline | 11/11 | - |  | 375 | 225 | 1.0 |  |  |
| ui | typed | 11/11 | - | 畫面截圖 | 220 | 120 | 1.6 |  |  |
| board | baseline | 8/9 | - |  | 508 | 374 | 1.2 | `REV B` |  |
| board | typed | 9/9 | - | 標註照片 | 355 | 258 | 1.0 |  |  |
| logo | baseline | - | - | （沒略過） | 204 | 144 | 0.7 |  |  |
| logo | typed | - | - | 裝飾（已略過） | 5 | 4 | 0.6 |  |  |
| icon | baseline | - | - | （沒略過） | 181 | 131 | 1.6 |  |  |
| icon | typed | - | - | 裝飾（已略過） | 5 | 4 | 0.4 |  |  |
| watermark | baseline | - | - | （沒略過） | 233 | 162 | 0.9 |  |  |
| watermark | typed | - | - | 裝飾（已略過） | 5 | 4 | 0.6 |  |  |
| ppt_board_image | baseline | 4/5 | - |  | 567 | 393 | 3.6 | `短接` |  |
| ppt_board_slide | slide | 5/5 | - |  | 308 | 219 | 1.1 |  |  |
| ppt_wave_image | baseline | 4/7 | - |  | 395 | 268 | 1.4 | `圖 1[^\n]*(glitch|突波|圈)|(紅|圈)[^\n]*圖 1`、`10\s*k`、`2\.2\s*k` |  |
| ppt_wave_slide | slide | 7/7 | - |  | 530 | 346 | 1.4 |  | `向下|低電位脈衝|負脈衝` |

模型：qwen/qwen3.6-35b-a3b　呼叫 30 次　費用合計約 0.0112 美元
