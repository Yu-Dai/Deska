# 相對於 AgentCreator 骨幹的修改

來源：AgentCreator 骨幹（commit 9ec731a），用 `scripts/new.js` 建立。
倉庫的第一筆 commit 是未修改的副本，`git diff d0127d3 -- agent/src agent/test` 可以看到全部差異。

用骨幹的檢查腳本時要加 `--allow-core-changes`。

## 修改了 `src/core/` 的三項

| 項目 | 改了什麼 | 為什麼擴充點做不到 |
| --- | --- | --- |
| 圖片 | 新增 `images.ts`。`user.message` 與 `tool.result` 事件多了 `images`（只記檔名，圖片存在 session 的 `images/`）。`runner.sendMessage(text, images)`。MCP 工具回傳的圖片不再被丟掉。工具可以用 `withImages(text, images)` 回傳圖片 | 訊息只收文字；MCP 的圖片內容在 `mcp.ts` 被換成「未顯示」 |
| 輸出上限 | `limits.maxOutputTokens`，呼叫模型時帶入 | 沒有對應的設定欄位 |
| 思考內容 | 端點在串流裡提供思考內容（`reasoning_content`）時，即時送出 `reasoning.delta` 事件，並記在 `assistant.message` 的 `reasoning` 欄位。不會送回給模型 | 迴圈原本直接忽略這種片段 |
| 工具內容的進度 | 模型產生工具呼叫的內容時（例如要寫入的整頁文字），送出 `toolcall.delta` 事件，只帶字數 | 迴圈原本忽略這種片段，介面在模型寫長內容時看起來像停住 |
| 省略已寫入的內容 | `context.elideToolInputs`（工具名稱 → 欄位）：這些工具呼叫成功後，較早幾次的那幾個欄位在之後的請求裡改成一行說明，`context.keepRecentToolInputs` 次保留原樣 | 組訊息時一律照原樣重送每一次工具呼叫的輸入 |
| 內建工具開關 | `builtinTools`：`true`（預設）、`false`、或只列出要保留的工具名稱 | 內建工具一律註冊 |

圖片給模型的方式：使用者附的圖放在該則 user 訊息；工具回傳的圖放在「緊接在那一批工具結果之後」的一則 user 訊息，
因為 OpenAI 相容格式的工具結果只能是文字。`context.sendImages` 設為 `false` 時不送圖，改用一行文字說明。
估算上下文大小時每張圖算固定 1000 token。

## 修改了 `src/server.ts`

| 端點 | 說明 |
| --- | --- |
| `POST /sessions`、`POST /sessions/:id/messages` | 多接受 `images: [{ mediaType, data }]`（base64）與 `files: [{ name, text }]`。小的文字附件直接放進訊息，大的存到 workspace 讓模型用 `read_file` 讀 |
| `GET /sessions/:id/images/:file` | 取回圖片，給介面顯示 |
| `GET /sessions/:id/history?after=` | 一次取回已記錄的事件（JSON），給「打開既有對話」用 |

## 其他

- `agent.config.ts` 改成 Deska 問答服務的設定，全部由環境變數帶入。
- 新增 `ingest.config.ts`（入庫服務的設定）與 `tools/kbtools.ts`（入庫用的自訂工具，走骨幹的 `defineTool` 擴充點，沒有改 `src/core/`）。
- 刪除了範例 skill。
- 新增 `test/images.test.ts`；`test/fixtures/echo-mcp.mjs` 多一個回傳圖片的工具。
- 新增 `tools/modelclient.ts`：自訂連模型的方式（每個請求用新連線、無回應逾時、記錄每個請求的時間）。透過設定的 `model` 欄位帶入，沒有改 `src/core/`。

- 兩份設定的 `limits.modelRetries` 都設為 0：模型沒回應或回應中斷時只由殼層接續重試（最多 2 次，畫面上看得到第幾次與原因）。兩層都重試時，等待時間會相乘。
- 入庫服務不再載入技能章節：任務文字與事先附上的資料由殼層的 `shell/deska/briefs.py` 產生，系統提示只留工具說明與共通規則。
- 問答服務可用 `DESKA_SUBAGENTS=1` 打開 subagent（設定頁的「分頭查詢再彙整」），並附上什麼情況才交辦的規則。預設關閉。

## 交辦提醒與上下文上限

- `context.delegateNudge`：主對話同一輪用指定工具讀的數量累積到門檻、而且還沒交辦過時，在工具結果後面附一句提醒。只提醒不擋；subagent 自己不會收到。
- `assistant.message` 事件多帶 `contextLimit`（`context.maxContextTokens`），介面用它和 `usage` 畫出這段對話佔了多少上下文。

## subagent 的時間、用量與重試分開算

- `subagents.separateBudget`（預設 false，維持原本行為）：true 時主 session 的時間上限不計入等 subagent 的時間（同時進行的只算一次），subagent 的 token 也不計入主 session 這一輪的額度。
- `subagents.modelRetries`：subagent 的模型請求失敗時重試幾次。沒設定就沿用 `limits.modelRetries`。主 session 的重試交給外層做時要另外設，因為外層看不到 subagent。

## 工具呼叫被輸出上限截斷

`src/core/loop.ts`、`src/core/events.ts`：模型的輸出達到長度上限（finishReason 是 `length`）而工具呼叫的參數沒寫完時，
工具紀錄多一個 `truncated`，回給模型的訊息改成「輸出被截斷，請縮短後再呼叫」。原本只說「工具參數格式錯誤」，模型會原樣重寫、再被截斷，直到用完步數。

## Anthropic 格式

`tools/modelclient.ts`：環境變數 `AGENT_API_FORMAT=anthropic` 時改用 Anthropic 的 Messages API（`/v1/messages`），其餘（每個請求新連線、無回應逾時、記錄時間）相同。
連線套件是 `tools/vendor/anthropic.mjs`（`@ai-sdk/anthropic` 4.0.110，Apache-2.0，授權見同資料夾的 `LICENSE-ai-sdk-anthropic.txt`），
版本和 `vendor/VERSIONS.json` 的 `@ai-sdk/provider`、`@ai-sdk/provider-utils` 相同；打包方式在倉庫的 `tools/agent-anthropic/`。沒有改 `src/core/` 與 `vendor/`。
思考程度（`DESKA_REASONING_EFFORT`）在這個格式送成 `output_config.effort`。

## 這場對話只查哪幾個知識庫

- `src/core/config.ts`、`src/core/mcp.ts`：MCP server 的設定多一個 `transformInput(tool, input, { sessionDir })`，每次呼叫工具前可以改寫參數。原本沒有任何地方能依 session 調整送給 MCP 的參數。
- `tools/scope.ts`：範圍記在 session 資料夾的 `scope.json`；`withScope` 把它補進 wiki 工具參數的 `_scope`（模型看不到這個欄位，也改不了）。subagent 沿用主對話的範圍。
- `src/server.ts`：`POST /sessions` 與 `POST /sessions/:id/messages` 多接受 `scope`（知識庫代號的陣列）。沒帶就維持原本的範圍，空陣列代表查全部。
- 新增 `test/scope.test.ts`；`test/fixtures/echo-mcp.mjs` 多一個回傳收到參數的工具。

## 使用者加入的 MCP 伺服器

- `src/core/config.ts`、`src/core/agent.ts`、`src/core/runner.ts`、`src/core/subagents.ts`：設定多兩個欄位。
  `toolFilter(toolName, { sessionDir })` 決定這場對話要不要把某個工具交給模型（每一輪問一次，回 false 的工具連定義都不送）；
  `sessionPrompt({ sessionDir, toolNames })` 回一段附在系統指示最後的文字。原本工具清單在啟動時就固定，沒有辦法依對話增減。
  subagent 也套同一個 `toolFilter`。篩掉 `delegate` 時系統指示不再附交辦說明。
- `src/core/config.ts`、`src/core/mcp.ts`：MCP server 的設定多一個 `connectTimeoutMs`，超過就當作連線失敗；
  多個 server 改成同時連線（註冊順序仍照設定）。原本一個一個連、沒有時限，一個連不上的網址會拖住整個服務的啟動。
  連線失敗的訊息帶上底層原因（例如憑證不被信任、找不到主機），原本只有「fetch failed」。
- `tools/exttools.ts`：讀環境變數 `DESKA_EXTERNAL_TOOLS`（殼層給的 JSON：代號、名稱、網址、標頭、用途），轉成 `mcpServers`、`toolFilter`、`sessionPrompt`。
  金鑰只在環境變數裡，不寫進任何檔案。MCP 只交給主對話，不交給 subagent。
- `tools/scope.ts`：`scope.json` 多記 `noKnowledgeBases`（這場對話不查知識庫，wiki 工具整組不提供）與 `toolsOff`（這場對話關掉的 MCP）。
  送進來的範圍用記號表示：`!kb`、`!tool:代號`。
- `tools/mcpprobe.ts`：設定頁「測試連線」用。從標準輸入讀一筆伺服器設定，連一次、列出工具，印一行 JSON。
- 新增 `test/exttools.test.ts` 與 `test/fixtures/http-mcp.mjs`（網址型的測試伺服器）。


## Skill：可以停用、附帶檔案、用「/名稱」指定

- `src/core/config.ts`、`src/core/agent.ts`：新增 `skillsDisabled`，列在裡面的 skill 不放進系統提示，`load_skill` 也讀不到。
- `src/core/skills.ts`：
  - `loadSkillIndex(skillsDirs, disabled)`：跳過停用的。
  - `skillText()`：skill 資料夾裡有 `assets/` 時，讀取 skill 的當下把它複製到那場對話 workspace 的 `<skill 名稱>/`，並在說明後面告訴模型可以用相對路徑引用。
  - `applySlashSkill()`：訊息以「/名稱」開頭、而且那個 skill 啟用中，就把它的說明直接附在訊息後面（`<skill name="…">` 區塊），等於使用者指定這次要用它。
- `src/server.ts`：收到訊息時先套用 `applySlashSkill()`。

Deska 自己的部分不在骨幹裡：`tools/artifact.ts`（只能寫進那場對話 workspace 的 `write_file`，HTML 會先檢查有沒有會壞掉的問題、有沒有先讀 skill）、`tools/diagramcheck.ts`、`skills/`（隨附的 skill，共用的版型改了要五份一起換）。

## 模型回空白時報錯

- `src/core/loop.ts`：模型回了一則沒有文字、也沒有工具呼叫的訊息時丟出錯誤，不把它記成一則回覆。原本這種情況會讓這一輪「正常結束」但什麼都沒做，使用者看不出原因（實測 qwen 偶爾會這樣）。丟出錯誤後殼層會接續重問，再不行就把錯誤顯示出來。被輸出長度上限截斷而空白的不算（那是「輸出太長」，維持原本的處理）。
- `src/core/skills.ts`：系統提示裡 skill 清單開頭那一句改寫（每個 skill 是做某一種成品或工作的說明，這裡只列名稱與用途），和 Deska 的系統提示用同一套說法。
- `src/core/config.ts`、`agent.ts`、`subagents.ts`：subagent 類型多一個 `toolFilter`（用條件挑工具，MCP 的工具名稱要連上才知道，沒辦法先列出來）；`subagents.guide: false` 可以不附通用的「交辦給 subagent」說明（Deska 的系統提示自己寫了什麼時候交辦，兩份會互相打架）；subagent 的回報格式裡和寫檔有關的兩項，只在它真的有 `write_file` 時才出現。原本 Deska 的 subagent 拿得到寫檔與 skill 工具，實測它會自己去做一份 HTML 成品。
- `context.ts`：使用者訊息附了圖片時，在文字後面加一句「圖片就在這則訊息裡，直接看，不用工具去找」。模型有時收到了圖卻去 workspace 找附件。沒送出去的圖片的說明也補上「不在 workspace、直接告訴使用者沒收到」。

Deska 的筆記助理也不在骨幹裡：`notes.config.ts`（另一個服務的設定）、`tools/notetools.ts`（查筆記、提出修改；修改只寫進那場對話 workspace 的 `changes.json`，由殼層在使用者確認後套用）。
