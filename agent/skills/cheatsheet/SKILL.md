---
name: cheatsheet
description: 使用者要速查表、小抄、一頁重點整理，把常查的參數、暫存器、指令、錯誤碼濃縮在一頁時用。成品是一頁高密度的 HTML 檔。
---

# 速查表：把常要查的東西濃縮在一頁

## 怎麼交出成品

1. 用 `write_file` 把頁面寫成檔案。`path` 只寫檔名（不要加資料夾），用英文小寫與連字號取名，`.html` 結尾，例如 `uart-cheatsheet.html`。
2. 檔案內容的**第一行**固定是：
   `<!doctype html><meta charset="utf-8"><title>頁面標題</title><link rel="stylesheet" href="cheatsheet/kit.css">`
3. 檔案內容的**最後一行**固定是：
   `<script src="cheatsheet/kit.js"></script>`
4. 中間是頁面的內容，只用下面的積木。
5. 寫完以後，在回答裡用一兩句話說明這份成品的內容，並寫出檔名。不要把 HTML 貼在回答裡。

樣式與程式已經在 `cheatsheet/kit.css`、`cheatsheet/kit.js` 裡。你**只寫內容**：不要寫 `<style>`、style 屬性、JavaScript，不要自己畫 SVG。

共同的規則：
- 只寫資料裡有的東西。資料裡沒有的數字、日期、名稱不要自己編；不確定的寫「資料中沒有提到」。
- 用繁體中文。不要用表情符號。
- 這是 HTML，不要用 Markdown 的寫法（不要用反引號、`**`、`#`）。程式裡的名稱、數值用 `<code>名稱</code>`。

## 速查表的結構

`<h1>` 標題與一句 `<p class="lead">` 之後，所有內容放在 `<div class="sheet">` 裡，由一張一張的卡片組成，卡片會自動排成多欄：

`<section class="card"><h3>卡片標題</h3>…內容…</section>`

- 一張卡片一個主題（基本資料、暫存器、初始化順序、錯誤碼、常見問題…），4 到 9 張。
- 需要整頁寬度的卡片（位元欄位圖、很寬的表格）加上 `wide`：`<section class="card wide">`。
- 這是給已經懂的人查的：**只放會去查的東西**（數值、名稱、順序、公式、限制），不要解釋原理，不要寫完整的句子。
- 卡片裡優先用：
  - 名稱對數值：`<dl class="kv"><dt>基底位址</dt><dd><code>0x4000_1000</code></dd><dt>中斷</dt><dd>IRQ 5</dd></dl>`
  - 表格（最多 4 欄）
  - 有順序的步驟用 `<ol>`
  - 容易出錯的地方：`<p class="note warn">…</p>`
  - 按鍵：`<kbd>Ctrl</kbd>+<kbd>C</kbd>`
- 數值要寫完整（含單位、進位制），照資料原樣，不要四捨五入。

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

速查表裡不要用數據圖表、時間軸、收合。

## 範例（write_file 的 content）

```html
<!doctype html><meta charset="utf-8"><title>計時器速查表</title><link rel="stylesheet" href="cheatsheet/kit.css">
<h1>TIMER1 速查表</h1>
<p class="lead">16 位元計時器，時脈來自 PCLK。</p>
<div class="sheet">
<section class="card"><h3>基本資料</h3>
<dl class="kv"><dt>基底位址</dt><dd><code>0x4000_2000</code></dd><dt>中斷</dt><dd>IRQ 7</dd><dt>時脈</dt><dd>PCLK 48 MHz</dd></dl></section>
<section class="card"><h3>暫存器</h3>
<table><thead><tr><th>名稱</th><th>偏移</th><th>用途</th></tr></thead><tbody>
<tr><td><code>CNT</code></td><td>0x00</td><td>目前計數</td></tr>
<tr><td><code>ARR</code></td><td>0x04</td><td>重新載入值</td></tr>
<tr><td><code>CTRL</code></td><td>0x08</td><td>控制</td></tr></tbody></table></section>
<section class="card"><h3>啟動順序</h3>
<ol><li>寫 <code>ARR</code></li><li>清 <code>CNT</code></li><li>設 <code>CTRL.EN</code></li></ol>
<p class="note warn"><code>ARR</code> 寫 0 會讓計時器停住。</p></section>
<section class="card wide"><h3>CTRL 位元</h3>
<script type="application/json" class="bits">{"width":8,"fields":[{"bits":"0","name":"EN","desc":"啟動"},{"bits":"1","name":"IE","desc":"溢位中斷"},{"bits":"3:2","name":"DIV","desc":"除頻：0=1、1=8、2=64"}]}</script></section>
</div>
<script src="cheatsheet/kit.js"></script>
```
