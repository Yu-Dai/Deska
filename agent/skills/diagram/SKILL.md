---
name: diagram
description: 使用者要架構圖、流程圖、時序圖、暫存器位元圖、示意圖，或要把內容整理成一頁圖解時用。成品是一個可以打開看的 HTML 檔。
---

# 圖解：架構圖、流程圖、圖文混排的一頁說明

使用者要架構圖、流程圖，或要把資料整理成一頁圖解時用這份說明。成品是一個 HTML 檔，使用者會在檢視視窗打開它。

## 怎麼交出成品

1. 用 `write_file` 把頁面寫成檔案。`path` 只寫檔名（不要加資料夾），用英文小寫與連字號取名，`.html` 結尾，例如 `boot-flow.html`。
2. 檔案內容的**第一行**固定是：
   `<!doctype html><meta charset="utf-8"><title>頁面標題</title><link rel="stylesheet" href="diagram/kit.css">`
3. 檔案內容的**最後一行**固定是：
   `<script src="diagram/kit.js"></script>`
4. 中間是頁面的內容，只用下面的積木。
5. 寫完以後，在回答裡用一兩句話說明這張圖在表達什麼，並寫出檔名。不要把 HTML 貼在回答裡。

樣式與畫線的程式已經在 `diagram/kit.css`、`diagram/kit.js` 裡。你**只寫內容**：不要寫 `<style>`、style 屬性、JavaScript，不要自己畫 SVG。方塊的位置與連線會自動排好。

## 先決定畫哪一種

- **流程圖**（事情一步一步怎麼發生、哪裡會分岔）：只用 `row`，不用 `layer`。
- **架構圖**（有哪些模組、誰用誰）：只用 `layer`。
- **時序圖**（幾個角色之間一來一往的訊息順序：誰先呼叫誰、誰回覆誰）：用下面的「時序圖」，不用 `diagram`。
- **位元欄位圖**（一個暫存器裡每個位元是什麼）：用下面的「位元欄位圖」。
- 一張圖只用其中一種，不要混在一起。兩種都需要就畫兩張圖（兩個 `diagram`）。
- 位址、容量、參數這類資料不要畫成方塊，放在圖下面的表格。

## 畫什麼
- 畫出「機制」而不是清單：誰呼叫誰、資料往哪裡流、哪一步會分岔或回頭。
- 只畫資料裡有的東西，不要自己加元件或關係。
- 每一條連線都要有標籤，寫出關係（呼叫、寫入、失敗時、每 30 秒…），不要留空白的線。
- 方塊裡的字要短：一個名稱，加上最多一行說明。長的說明放在圖下面的文字或表格。
- 圖的上方用一句話說明這張圖在表達什麼。
- 用繁體中文。不要用表情符號。

## 可以用的積木

**圖**：`<div class="diagram">` 裡面由上往下放一列一列的方塊。
- 一列有兩種：`<section class="layer" data-title="層的名稱">`（有外框與標題，分層架構用）或 `<div class="row">`（沒有外框，流程用）。
- 方塊：`<div class="node" id="英文代號"><b>名稱</b><small>一行說明</small></div>`。id 不能重複。
- 方塊的樣式（加在 class）：`accent` 重點、`warn` 異常或失敗、`ok` 成功、`start` 開始、`end` 結束、`decision` 判斷。
- 同一列放幾個方塊，它們就並排。一列最多 4 個。
- 列的順序就是上下的順序：被呼叫的、後發生的放在下面。

**連線**：緊接在 `</div>`（diagram 結束）後面寫一個
`<script type="application/json" class="edges">[ … ]</script>`，裡面是 JSON 陣列，每一條線是
`{"from":"來源 id","to":"目標 id","label":"關係"}`。可以再加 `"style":"dashed"`（虛線）或 `"color":"warn"`、`"ok"`、`"accent"`。
- 標籤最多 10 個字。說不完的放到圖下面的文字。
- 每個方塊至少要有一條線連著。沒有線的方塊不要畫。
- 所有的列（layer、row）都要寫在 `<div class="diagram">` **裡面**。
- 線只能連到**下一列**或**同一列相鄰**的方塊。圖是由上往下讀的。
- 例外：真的需要時，可以有最多 2 條「往回走」或「跳過一列」的線（例如重試、中斷）。超過的關係不要畫線，寫進圖下面的表格。
- 兩個方塊之間只畫一條線。不要畫回傳值、回應的線（A 呼叫 B 就只畫 A 到 B）。
- 寫完以後自己檢查一次：每條線的 from 和 to，是不是在相鄰的列或同一列相鄰？不是的話，調整方塊所在的列，或把那條線改成表格裡的一列。

## 流程圖的排法

- 主線排成一直行：每一列放一個步驟，由上往下。
- **判斷的結果寫在線的標籤上**（「是」「否」「簽章正確」），不要為結果另外畫方塊。
- 判斷失敗就離開主線的出口：把出口方塊放在**判斷的同一列**，加上 `exit`（例如 `class="node warn exit"`），它會排在判斷的右邊，從判斷橫向連過去。一列只能有一個 `exit`。
- 好幾個地方都通到同一個結果（例如都「正常開機」）時，**不要全部連到同一個方塊**：每個出口方塊自己寫清楚結果（「記錄 E_SIG，用舊韌體開機」），線就到出口為止。
- 重試、回到前面步驟的線才用往回走的線。

## 架構圖的排法

- 每一層一個 `layer`，上層呼叫下層。層的上下順序本身就表示「上層用下層」，所以**不用把每一個呼叫都畫成線**。
- 線只畫最重要的：每一對相鄰的層之間 1 到 3 條，整張圖最多 8 條。
- 同一層裡有關係的兩個方塊要相鄰。
- 一個方塊代表一個模組或元件。函式不要各畫一個方塊，寫在說明或表格裡。
- 圖下面放一個表格「誰用誰」（來源、目標、做什麼），把沒畫成線的關係列完整。

## 時序圖

只寫有哪些角色、訊息的順序，圖會自動畫，編號也會自動加：

`<script type="application/json" class="sequence">{"actors":["應用程式","驅動程式","硬體"],"steps":[{"from":"應用程式","to":"驅動程式","text":"send(buf)"},{"from":"驅動程式","to":"硬體","text":"寫入資料暫存器"},{"from":"硬體","to":"驅動程式","text":"完成中斷","style":"dashed"},{"note":"重複到送完","at":"驅動程式"}]}</script>`

- `actors` 由左到右，2 到 5 個。`steps` 裡的 `from`、`to` 要和 `actors` 的名稱一字不差。
- 回覆、回傳用 `"style":"dashed"`。自己處理的事 `from` 和 `to` 寫同一個角色。
- 說明用 `{"note":"文字","at":"角色"}`。
- `text` 最多 16 個字，步驟最多 12 個。

## 位元欄位圖

只寫欄位，圖和欄位表會自動產生：

`<script type="application/json" class="bits">{"name":"CR（偏移 0x0C）","width":32,"fields":[{"bits":"0","name":"EN","desc":"啟用","access":"RW","reset":0},{"bits":"7:4","name":"MODE","desc":"模式"}]}</script>`

- `bits` 寫 `"高:低"` 或單一位元。沒寫到的位元會自動標成保留。`access`、`reset` 資料裡有才寫。
- 不要再另外寫一個內容相同的表格。

## 其他積木

- 標題 `<h1>`，標題下的一句話 `<p class="lead">`，小節 `<h2>`。
- 收合：`<details class="fold"><summary>標題</summary>…內容…</details>`，預設要展開就加 `open`。
- 表格：一般的 `<table>`（`<thead>`、`<tbody>`）。
- 程式裡的名稱、數值用 `<code>名稱</code>`。這是 HTML，不要用 Markdown 的寫法（不要用反引號、`**`）。
- 提醒：`<p class="note">…</p>`。並排比較：`<div class="cols">` 裡放幾個區塊。

## 範例（write_file 的 content）

```html
<!doctype html><meta charset="utf-8"><title>登入流程</title><link rel="stylesheet" href="diagram/kit.css">
<h1>登入流程</h1>
<p class="lead">密碼錯誤三次會鎖定帳號。</p>
<div class="diagram">
  <div class="row"><div class="node start" id="begin"><b>輸入帳密</b></div></div>
  <div class="row">
    <div class="node decision" id="check"><b>密碼正確？</b></div>
    <div class="node warn exit" id="count"><b>錯誤次數 +1</b></div>
  </div>
  <div class="row">
    <div class="node decision" id="locked"><b>帳號有二階段驗證？</b></div>
    <div class="node ok exit" id="home1"><b>進入首頁</b></div>
  </div>
  <div class="row"><div class="node" id="otp"><b>輸入驗證碼</b><small>簡訊 6 碼，5 分鐘有效</small></div></div>
  <div class="row"><div class="node end ok" id="home2"><b>進入首頁</b></div></div>
</div>
<script type="application/json" class="edges">[
  {"from":"begin","to":"check","label":"送出"},
  {"from":"check","to":"count","label":"否","color":"warn"},
  {"from":"count","to":"begin","label":"未滿 3 次，重試","style":"dashed"},
  {"from":"check","to":"locked","label":"是"},
  {"from":"locked","to":"home1","label":"沒有","color":"ok"},
  {"from":"locked","to":"otp","label":"有"},
  {"from":"otp","to":"home2","label":"驗證通過","color":"ok"}
]</script>
<details class="fold"><summary>鎖定規則</summary>
<table><thead><tr><th>情況</th><th>處理</th></tr></thead>
<tbody><tr><td>連續錯 3 次</td><td>鎖定 15 分鐘，<code>lock_until</code> 寫入帳號資料</td></tr></tbody></table>
</details>
<script src="diagram/kit.js"></script>
```
