---
name: slides
description: 使用者要簡報、投影片，或要把內容做成可以拿去報告的幾頁重點時用。成品是一份一頁一張、可以用方向鍵翻頁的 HTML 投影片。
---

# 投影片：把內容做成可以拿去報告的簡報

## 怎麼交出成品

1. 用 `write_file` 把頁面寫成檔案。`path` 只寫檔名（不要加資料夾），用英文小寫與連字號取名，`.html` 結尾，例如 `uart-intro.html`。
2. 檔案內容的**第一行**固定是：
   `<!doctype html><meta charset="utf-8"><title>頁面標題</title><link rel="stylesheet" href="slides/kit.css">`
3. 檔案內容的**最後一行**固定是：
   `<script src="slides/kit.js"></script>`
4. 中間是頁面的內容，只用下面的積木。
5. 寫完以後，在回答裡用一兩句話說明這份成品的內容，並寫出檔名。不要把 HTML 貼在回答裡。

樣式與程式已經在 `slides/kit.css`、`slides/kit.js` 裡。你**只寫內容**：不要寫 `<style>`、style 屬性、JavaScript，不要自己畫 SVG。

共同的規則：
- 只寫資料裡有的東西。資料裡沒有的數字、日期、名稱不要自己編；不確定的寫「資料中沒有提到」。
- 用繁體中文。不要用表情符號。
- 這是 HTML，不要用 Markdown 的寫法（不要用反引號、`**`、`#`）。程式裡的名稱、數值用 `<code>名稱</code>`。

## 投影片的結構

整份放在 `<div class="deck">` 裡，每一張是一個 `<section class="slide">`。使用者用方向鍵或按鈕換頁，一次只看到一張。

- 第一張：`<section class="slide title"><h1>簡報標題</h1><p>一句副標：對象或目的</p></section>`
- 內容頁：`<section class="slide"><h2>這一張的結論</h2>…內容…</section>`
- 分段頁（內容分成幾大段時才用）：`<section class="slide section"><h2>段落名稱</h2></section>`
- 最後一張：重點整理或下一步，不要只寫「謝謝」。

寫法（投影片最容易犯的錯是字太多）：
- **一張只講一件事。** `<h2>` 寫成一句完整的話，講出這一張的結論。好的：「修改鮑率前要先停用 UART」「中斷模式不會卡住主程式」。不好的：「鮑率設定」「中斷模式」「重點整理」（只有主題，沒有結論）。
- 一張最多 5 點，每點一行、最多 25 個字。講不完就拆成兩張。
- 不要整段文字。細節留給講的人口頭說。
- 整份 5 到 8 張（含標題頁）。使用者有指定張數就照做。寧可少講幾件事，不要每張都塞滿。
- 每兩三張要有一張不是條列：用表格、比較表、圖表、流程圖或一個大數字。
- 大數字：`<p class="big">8 層</p><p>這個數字是什麼</p>`。只放一個數字加單位（最多 6 個字），公式或句子不要用。
- 左右並排：`<div class="cols"><div>左邊</div><div>右邊</div></div>`。
- 表格最多 5 列。
- 需要架構圖或流程圖時，另外 `load_skill` 讀 `diagram`，照它的寫法把圖放在那一張裡（方塊最多 6 個）。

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

投影片裡不要用收合與位元欄位圖；放不下的細節不要硬塞，留給講的人說。

## 範例（write_file 的 content）

```html
<!doctype html><meta charset="utf-8"><title>登入改用驗證碼</title><link rel="stylesheet" href="slides/kit.css">
<div class="deck">
<section class="slide title"><h1>對外服務登入改用驗證碼</h1><p>給產品會議的提案</p></section>
<section class="slide"><h2>去年三次帳號被盜都來自密碼外洩</h2>
<ul><li>三次都是員工在別的網站用了相同密碼</li><li>平均 9 天後才發現</li><li>管理者帳號改用驗證碼後沒有再發生</li></ul></section>
<section class="slide"><h2>驗證碼每次不同，外洩也不能重複使用</h2>
<table class="compare"><thead><tr><th>項目</th><th>密碼</th><th>驗證碼</th></tr></thead><tbody>
<tr><td>被盜風險</td><td class="bad">外洩後可重複使用</td><td class="good">5 分鐘失效</td></tr>
<tr><td>登入時間</td><td class="good">約 5 秒</td><td class="mid">約 15 秒</td></tr></tbody></table></section>
<section class="slide"><h2>代價是每次登入多 10 秒</h2>
<div class="cols"><div><p class="big">+10 秒</p><p>每次登入多花的時間</p></div>
<div><script type="application/json" class="chart">{"type":"bar","title":"登入時間","unit":"秒","labels":["密碼","驗證碼"],"series":[{"name":"時間","values":[5,15]}]}</script></div></div></section>
<section class="slide"><h2>建議：對外服務下一季改用，內部工具維持密碼</h2>
<ul><li>第一個月兩種並行</li><li>客服先準備收不到簡訊的處理方式</li></ul></section>
</div>
<script src="slides/kit.js"></script>
```
