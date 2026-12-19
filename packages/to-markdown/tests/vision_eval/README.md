# 看圖品質評測

用程式畫出有標準答案的圖，送給看圖模型，比較不同提示的轉寫品質。`TYPED` 與 `SLIDE` 提示、PDF 篩選規則已經搬進正式流程；這裡留著當回歸評測，換模型或改提示時重跑。

| 檔案 | 用途 |
|---|---|
| `make_figures.py` | 畫出 13 類圖片與標準答案 `figures/truth.json` |
| `make_slides.py` | 產生圖片上疊紅框、箭頭的簡報與整頁截圖（需要 python-pptx、LibreOffice） |
| `make_pdf.py` | 產生每頁有商標、浮水印、重複 icon 的 datasheet PDF（需要 reportlab） |
| `prompts.py` | 評測用的提示：`BASELINE` 是改版前的通用描述（對照用），`TYPED`、`SLIDE` 直接引用正式流程的提示 |
| `run_eval.py` | 呼叫模型並評分，輸出每張圖的原文與 `report.md` |
| `filter_proto.py` | PDF 圖片篩選規則當初的原型（正式版在 `scripts/tomd/pdf.py`） |

## 執行

```
python make_figures.py figures
python make_slides.py figures
python make_pdf.py figures
TOMD_API_KEY=金鑰 python run_eval.py figures -o results/某次 --model 模型名稱 [--no-reasoning]
python filter_proto.py figures/datasheet_demo.pdf
```

金鑰只從環境變數讀，不要寫進任何檔案。

## 評分的意思

- **事實**：標準答案裡的名稱、數值有沒有出現在輸出。
- **邊**：流程圖、方塊圖、訊息往來的每條連線有沒有被寫出來。只認得 Mermaid 與少數句型，用一般文字描述連線的輸出會被低估。
- **寫錯**：已知容易寫錯的內容有沒有出現（箭頭方向、交叉線被當成相連）。只涵蓋列在 `truth.json` 的項目，其他錯誤要讀 `results/` 的原文。
