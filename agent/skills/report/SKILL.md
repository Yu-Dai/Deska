---
name: report
description: 使用者要一份報告、分析、比較幾個方案、把一件事的來龍去脈整理成文件時用。成品是一頁有摘要、章節、表格與圖表的 HTML 檔。
---

# 報告：把查到的內容整理成一份可以轉給別人看的文件

## 怎麼交出成品

1. 用 `write_file` 把頁面寫成檔案。`path` 只寫檔名（不要加資料夾），用英文小寫與連字號取名，`.html` 結尾，例如 `uart-rx-compare.html`。
2. 檔案內容的**第一行**固定是：
   `<!doctype html><meta charset="utf-8"><title>頁面標題</title><link rel="stylesheet" href="report/kit.css">`
3. 檔案內容的**最後一行**固定是：
   `<script src="report/kit.js"></script>`
4. 中間是頁面的內容，只用下面的積木。
5. 寫完以後，在回答裡用一兩句話說明這份成品的內容，並寫出檔名。不要把 HTML 貼在回答裡。

樣式與程式已經在 `report/kit.css`、`report/kit.js` 裡。你**只寫內容**：不要寫 `<style>`、style 屬性、JavaScript，不要自己畫 SVG。

共同的規則：
- 只寫資料裡有的東西。資料裡沒有的數字、日期、名稱不要自己編；不確定的寫「資料中沒有提到」。
- 用繁體中文。不要用表情符號。
- 這是 HTML，不要用 Markdown 的寫法（不要用反引號、`**`、`#`）。程式裡的名稱、數值用 `<code>名稱</code>`。

## 報告的結構

整份內容放在 `<article class="report">` 裡，依序是：

1. `<h1>` 標題，接著 `<p class="meta">` 寫依據了哪些頁面或來源。
2. `<div class="summary"><b>重點</b><ul><li>…</li></ul></div>`：2 到 4 點，讓只看這一塊的人也知道結論。**結論放最前面**，不要留到最後。
3. `<nav class="toc"></nav>`：留空，目錄會自動產生。
4. 幾個小節，每個用 `<h2>` 開頭。小節標題寫出內容（「中斷模式不會卡住主程式」），不要只寫「說明」「分析」。
5. 最後一節 `<h2>來源</h2>`，用 `<ul class="sources">` 列出依據的頁面。

寫法：
- 一個小節講一件事。能用表格、比較表、圖表、時間軸表達的，就不要寫成長段落。
- 每一段最多四五行。
- 比較方案時一定要有一張比較表，並在重點裡寫出建議選哪一個、為什麼。資料不足以下結論就明說。
- 需要架構圖或流程圖時，另外 `load_skill` 讀 `diagram`，照它的寫法把圖放在小節裡（同一個檔案，第一行與最後一行不用重複）。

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

## 範例（write_file 的 content）

```html
<!doctype html><meta charset="utf-8"><title>登入方式比較</title><link rel="stylesheet" href="report/kit.css">
<article class="report">
<h1>登入方式比較：密碼與一次性驗證碼</h1>
<p class="meta">依據：auth/password、auth/otp、auth/incidents</p>
<div class="summary"><b>重點</b><ul>
<li>建議對外服務改用驗證碼：去年三次帳號被盜都來自密碼外洩。</li>
<li>代價是每次登入多 10 秒左右，內部工具可以維持密碼。</li>
</ul></div>
<nav class="toc"></nav>
<h2>兩種方式差在哪裡</h2>
<table class="compare"><thead><tr><th>項目</th><th>密碼</th><th>驗證碼</th></tr></thead><tbody>
<tr><td>被盜風險</td><td class="bad">外洩後可以重複使用</td><td class="good">每次不同，5 分鐘失效</td></tr>
<tr><td>登入時間</td><td class="good">約 5 秒</td><td class="mid">約 15 秒</td></tr>
</tbody></table>
<h2>去年的事故都和密碼有關</h2>
<ol class="timeline">
<li class="warn"><time>2024-03</time><b>第一次帳號被盜</b><p>員工在別的網站用了相同密碼。</p></li>
<li class="ok"><time>2024-09</time><b>管理者帳號改用驗證碼</b></li>
</ol>
<script type="application/json" class="chart">{"type":"bar","title":"每季登入失敗次數","unit":"次","labels":["Q1","Q2","Q3","Q4"],"series":[{"name":"密碼","values":[420,390,410,380]},{"name":"驗證碼","values":[0,0,35,42]}]}</script>
<h2>來源</h2>
<ul class="sources"><li>auth/password</li><li>auth/otp</li><li>auth/incidents</li></ul>
</article>
<script src="report/kit.js"></script>
```
