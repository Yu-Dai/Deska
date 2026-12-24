---
name: checklist
description: 使用者要檢查清單、操作步驟、除錯步驟、SOP、上線或交接前要確認的事項時用。成品是一頁可以逐項打勾的 HTML 檔。
---

# 檢查清單：可以逐項打勾的步驟

## 怎麼交出成品

1. 用 `write_file` 把頁面寫成檔案。`path` 只寫檔名（不要加資料夾），用英文小寫與連字號取名，`.html` 結尾，例如 `uart-rx-debug.html`。
2. 檔案內容的**第一行**固定是：
   `<!doctype html><meta charset="utf-8"><title>頁面標題</title><link rel="stylesheet" href="checklist/kit.css">`
3. 檔案內容的**最後一行**固定是：
   `<script src="checklist/kit.js"></script>`
4. 中間是頁面的內容，只用下面的積木。
5. 寫完以後，在回答裡用一兩句話說明這份成品的內容，並寫出檔名。不要把 HTML 貼在回答裡。

樣式與程式已經在 `checklist/kit.css`、`checklist/kit.js` 裡。你**只寫內容**：不要寫 `<style>`、style 屬性、JavaScript，不要自己畫 SVG。

共同的規則：
- 只寫資料裡有的東西。資料裡沒有的數字、日期、名稱不要自己編；不確定的寫「資料中沒有提到」。
- 用繁體中文。不要用表情符號。
- 這是 HTML，不要用 Markdown 的寫法（不要用反引號、`**`、`#`）。程式裡的名稱、數值用 `<code>名稱</code>`。

## 清單的結構

`<h1>` 標題、一句 `<p class="lead">`（什麼時候用這份清單），接著是一段一段的清單。每一段用 `<h2>` 當標題，下面一個：

`<ol class="checklist"><li><b>要做的事</b><p>怎麼做、怎樣算通過</p></li>…</ol>`

勾選方塊、編號與上方的進度會自動加上，不要自己寫 `<input>` 或編號。

寫法：
- 每一項是**一個可以確認做完了沒的動作**，用動詞開頭（「確認…」「量測…」「執行…」）。「注意安全」這種無法打勾的不要當成一項，放在 `<p class="note">`。
- `<b>` 裡寫動作，最多 20 個字；`<p>` 寫怎麼做與通過的標準（數值、指令、要看到什麼），最多兩行。很明顯的可以不寫 `<p>`。
- 順序有意義：先做的排前面。除錯清單從最常見、最容易檢查的原因排起。
- 分成 2 到 5 段（例如：準備、執行、確認），每段 3 到 7 項。
- 做錯會造成損壞或無法復原的步驟，在 `<li>` 加 `class="warn"`，並在 `<p>` 說明後果。
- 步驟中有分岔（通過做 A、不通過做 B）時，在 `<p>` 裡寫清楚不通過要跳到哪一項或怎麼處理。
- 清單後面可以加一節補充資料（表格、參考數值）。

## 可以用的積木

**文字與表格**
- 小節 `<h2>`，段落 `<p>`，清單 `<ul>`、`<ol>`。
- 表格：一般的 `<table>`（`<thead>`、`<tbody>`）。
- 提醒：`<p class="note">…</p>`；要特別小心的事用 `<p class="note warn">…</p>`。
- 收合：`<details class="fold"><summary>標題</summary>…</details>`，放細節或很長的表格。
- 並排：`<div class="cols">` 裡放兩三個 `<div>`。

**比較表**（比較幾個方案、版本）：`<table class="compare">`，第一欄是比較的項目，其餘每欄一個方案。格子可以加 `class="good"`（優點）、`class="bad"`（缺點）、`class="mid"`（普通）。

**時間軸**（事情發生的先後、版本演進）：
`<ol class="timeline"><li><time>2024-03</time><b>發生什麼事</b><p>一句說明</p></li>…</ol>`
`<li>` 可以加 `class="warn"`（出問題）或 `class="ok"`（解決）。

**數據圖表**（比較數字、看趨勢）：只寫資料，圖會自動畫。
`<script type="application/json" class="chart">{"type":"bar","title":"圖的標題","unit":"單位","labels":["甲","乙","丙"],"series":[{"name":"數列名稱","values":[12,30,7]}]}</script>`
- `type`：`bar` 長條圖（比較大小），`line` 折線圖（隨時間或順序的變化），`pie` 圓餅圖（一組數字各佔多少，2 到 6 項；series 只放一組，values 不能是負數）。
- 圖表打開時會自動播進場動畫，不用也不要自己寫動畫。
- `values` 只能放數字，個數要和 `labels` 一樣。要比較兩組數字就放兩個 series。
- 只有兩三個數字時不用畫圖，寫在文字或表格裡。

**位元欄位圖**（暫存器每個位元是什麼）：只寫欄位，圖和欄位表會自動產生。
`<script type="application/json" class="bits">{"name":"CR（偏移 0x0C）","width":32,"fields":[{"bits":"0","name":"EN","desc":"啟用","access":"RW","reset":0},{"bits":"7:4","name":"MODE","desc":"模式"}]}</script>`
- `bits` 寫 `"高:低"` 或單一位元。沒寫到的位元會自動標成保留，不用自己寫。`access`、`reset` 資料裡有才寫。
- 這樣就夠了，不要再另外寫一個內容相同的表格。

清單裡不要用數據圖表、時間軸。

## 範例（write_file 的 content）

```html
<!doctype html><meta charset="utf-8"><title>連不上網路時的檢查步驟</title><link rel="stylesheet" href="checklist/kit.css">
<h1>裝置連不上網路時的檢查步驟</h1>
<p class="lead">由最常見的原因開始查，查到原因就可以停。</p>
<h2>線路</h2>
<ol class="checklist">
<li><b>確認網路線兩端都有插緊</b><p>插孔旁的燈要亮；不亮就換一條線再試。</p></li>
<li><b>確認交換器那一埠有啟用</b><p>執行 <code>show port 12</code>，狀態要是 up。</p></li>
</ol>
<h2>設定</h2>
<ol class="checklist">
<li><b>確認有拿到位址</b><p>執行 <code>ip addr</code>，要有 10.x 開頭的位址；沒有就做下一項。</p></li>
<li class="warn"><b>重設網路設定</b><p>執行 <code>net reset</code>。手動設定的固定位址會被清掉，先記下來。</p></li>
</ol>
<p class="note">都通過仍然連不上，把 <code>net log</code> 的輸出交給網管。</p>
<script src="checklist/kit.js"></script>
```
