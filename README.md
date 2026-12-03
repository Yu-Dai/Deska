# Deska

常駐在 Windows 系統匣的知識庫助理。按熱鍵叫出輸入框提問，它在背景查知識庫、寫出答案；工作中螢幕角落有一顆緩慢起伏的圖示，完成後停下並顯示未讀數。

知識庫的建立與檢索沿用 [llm-wiki](https://github.com/Yu-Dai/my_test)（`kb` 指令與 wiki MCP），
Agent 本體沿用 MySkill_Repo 的 AgentCreator 骨幹，介面風格依 sam-brand。

## 目前進度

| 項目 | 狀態 |
| --- | --- |
| Agent 服務（骨幹加上圖片、附件、輸出上限、內建工具開關；問答與入庫兩份設定） | 可用，68 項測試通過 |
| 殼層核心：設定、金鑰加密、服務管理、任務協調、知識庫掛載 | 可用，80 項測試通過（含真實啟動服務與 wiki MCP 的端到端測試） |
| 介面：輸入框、呼吸圖示、聊天面板、放大檢視、設定頁 | 可用，已在瀏覽器實測（示範資料與真實後端各一輪） |
| Windows 視窗、系統匣、全域熱鍵（`winapp.py`、`hotkey.py`） | 已在 Windows 11 實際使用過 |
| 打包（`packaging/build.bat`） | PyInstaller 設定已在 Linux 試打包成功；**Windows 的打包腳本尚未執行過** |
| 加入我的知識庫：轉檔、獨立 worktree 入庫、確認後合併 | 可用，端到端測試通過（真的 kb 與 git，模型用假端點照劇本呼叫工具）。**尚未用真實模型跑過** |
| 檔案總管右鍵選單（`contextmenu.py`） | **已寫好，尚未在 Windows 上執行過** |
| 安裝程式、開機自動啟動 | 尚未開始 |

## 架構

```
ui/            介面頁面（HTML）。只做兩件事：呼叫殼層、顯示殼層推送的事件
shell/deska/   殼層（Python）
  winapp.py      pywebview 視窗、系統匣、熱鍵。唯一直接碰 Windows 介面的檔案
  shellcore.py   行為：什麼時候顯示哪個視窗、通知、設定與知識庫變更後要做什麼
  bridge.py      介面可以呼叫的方法
  tasks.py       送出問題、追蹤每段對話的進度
  service.py     啟動與停止背景的 Agent 服務
  client.py      Agent 服務的 HTTP 用戶端
  kbmanager.py   知識庫的掛載、建立、取回共享複本、未推送提醒（包裝 kb 指令）
  catalog.py     放進系統提示的知識庫目錄（有預算上限）
  converter.py   把要加入的檔案準備成文字檔（PDF、Office 用 to-markdown 轉）
  ingest.py      入庫流程：worktree、派工給作者與檢查者、合併或放棄
  skillparts.py  從 wiki-maintain 技能取出要給模型的章節
  contextmenu.py 檔案總管右鍵選單
  settings.py    設定檔；secretstore.py 金鑰加密（DPAPI）
  envcheck.py    環境檢查
  devserver.py   開發用：在瀏覽器裡使用介面
agent/         Agent 服務（Node，AgentCreator 骨幹）。殼層用 HTTP 與事件流和它溝通
               agent.config.ts 是問答服務；ingest.config.ts 是入庫服務（另一個行程，工具在 tools/kbtools.ts）
packaging/     打包腳本
tools/ui-check 介面的自動化檢查
```

- 殼層啟動 `agent/` 成為背景行程，只監聽 `127.0.0.1`，每次啟動換一組隨機 token。
- 模型金鑰用 Windows DPAPI 加密後存在 `%LOCALAPPDATA%\Deska\settings.json`，啟動服務時才以環境變數交給子行程，不寫進其他檔案。
- 知識庫掛載設定是 Deska 自己的 `%LOCALAPPDATA%\Deska\wiki-config.json`，不動 `~/.llm-wiki/config.json`，所以不影響 Kilo Code。
- 開關知識庫或改模型設定會重啟 Agent 服務；進行中的對話重啟後接著做。
- 問答服務啟動時，殼層會把已啟用知識庫的目錄放進系統提示（`catalog.py`）：100 頁以內的知識庫列出每一頁的代號、標題、摘要，
  更大的只列分類。目錄最多佔 context length 的 15%（沒填時約 8000 token），超過就從最大的知識庫開始降成只列分類。
  入庫合併、開關知識庫後會重啟服務來更新目錄。在 Deska 以外修改知識庫（例如用 Kilo Code 入庫、共享知識庫同步到新版）時，
  Deska 每分鐘檢查一次各知識庫的 `index.md` 有沒有變，有變就在沒有回答進行中的時候重啟服務更新目錄。

## 第一次在 Windows 上執行

需要：Python 3.11 以上、Node.js 22.18 以上、git、llm-wiki 倉庫（已執行過 `npm install`）、MySkill_Repo 的 to-markdown 資料夾（要轉 PDF 與 Office 檔才需要）。

```
cd shell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set DESKA_LLM_WIKI=D:\src\my_test
set DESKA_TOMD=D:\src\MySkill_Repo\to-markdown
.venv\Scripts\python -m deska.envcheck
.venv\Scripts\python -m deska
```

`envcheck` 會逐項寫出通過或未通過，並在最後列出要用眼睛確認的項目（透明視窗、系統匣、熱鍵、螢幕縮放）。
報告存在 `%LOCALAPPDATA%\Deska\check-report.txt`。

公司網路會替換 HTTPS 憑證時，`pip install` 要加 `--trusted-host pypi.org --trusted-host files.pythonhosted.org`，或改用公司內部的套件來源。

第一次啟動會開啟設定頁：先在「模型」填 URL、名稱、API Key、API Key Header，按「測試連線」再「儲存設定」；
然後在「知識庫」加入知識庫。之後按 `Ctrl+Alt+Space` 提問。

Deska 連模型時不經過系統的代理伺服器（Node 的預設行為）。模型閘道必須能從這台電腦直接連到。

### 等待與思考的顯示

聊天面板在等待時，最下面有一行狀態：目前在做什麼（等待模型回應、模型正在思考、正在查詢知識庫、模型正在閱讀查到的內容）與已經等了多久。

模型的思考過程會顯示成可展開的區塊，預設收起。來源有兩種，都支援：模型端點在串流裡另外提供的思考內容（`reasoning_content`），
以及模型寫在回覆裡的 `<think>…</think>`。思考內容只給人看，不會再送回給模型。端點或模型沒有提供思考內容時，就不會出現這個區塊。

### 模型回應慢或卡住時

Deska 對每個模型請求都開一條新連線（不重複使用閒置的連線），而且超過設定的秒數沒收到任何資料就放棄並重試
（設定頁「模型」分頁的「模型沒有回應時，等多久放棄」，預設 300 秒）。回應到一半中斷時，Deska 會自動接續同一段對話重試（問答 1 次、入庫 2 次）。做法在 `agent/tools/modelclient.ts`。

每個請求花了多久都記在 `%LOCALAPPDATA%\Deska\deska.log`，回應慢的時候可以對照：

```
agent: [model #12] 1.8 秒後開始回應（HTTP 200）
agent: [model #12] 完成，共 9.4 秒
agent: [model #13] 模型端點超過 120 秒沒有回應（送出請求後沒有任何回應）
```

`agent:` 開頭的是問答，`ingest:` 開頭的是入庫。

## 建立知識庫與共享知識庫

都在設定頁的「知識庫」分頁。

- **建立新的知識庫**：填代號、名稱、一句話描述、擁有者、分類、機密等級後建立，會自動掛載，並可以接著加入第一批檔案。
  預設放在 `C:\Users\<名字>\Deska\知識庫\<代號>`，可以改。git 還沒設定名稱與電子郵件時，表單會多出這兩欄。
- **取得可編輯的複本**：共享知識庫在 Deska 裡是唯讀的。在那一列按這個按鈕，會把它取回到本機（`kb clone`），
  並把掛載從共享位置換成這份複本，之後就能加內容。
- **刪除**：本機知識庫那一列有「刪除」。會先顯示位置、頁數、有沒有還沒推送的變更，並要求親手輸入知識庫的代號，按鈕才能按。
  刪除時資料夾移到資源回收筒，可以還原。有整理中或等待確認的入庫時不能刪。共享知識庫只有「移除」（從清單拿掉，不動檔案）。
- **尚未推送的提醒**：本機複本有變更還沒推送時，那一列會顯示筆數、資料夾路徑與要執行的指令。
  Deska 不會代為推送，請自己在終端機執行。入庫合併完成的訊息裡也會提醒。

資料放在兩個地方，性質不同：

| 位置 | 內容 |
| --- | --- |
| `%LOCALAPPDATA%\Deska\` | 程式自己管的：設定、對話紀錄、入庫暫存區、紀錄檔。清掉可以重建 |
| `C:\Users\<名字>\Deska\知識庫\` | 你的知識庫。放在看得到的位置，方便自己開終端機操作，也比較不會被清理工具誤刪 |

## 加入我的知識庫

入口有三個：系統匣圖示右鍵的「加入我的知識庫」、設定頁「知識庫」分頁的按鈕、檔案總管的右鍵選單
（在設定頁打開開關後才有；Windows 11 上在「顯示其他選項」裡）。

1. 選檔案或資料夾。文字檔原樣加入；PDF、docx、xlsx、pptx、csv 先轉成 Markdown；其他格式會標示不加入與原因。
   選資料夾時保留裡面的資料夾結構，圖片會跟著帶入：被文件引用到的圖片由 `kb ingest start` 歸檔到知識庫的 `assets/`，沒被引用的在入庫結束時清掉。
   單獨選一張圖片不能加入，要選引用它的文件所在的資料夾。
   知識庫規定單張圖片不能超過 1 MB。超過的會在放進知識庫前自動壓縮（檔名與格式不變，你的原檔不會被修改），並在訊息裡說明壓了幾張。
2. 選一個知識庫。只能選本機知識庫；純掛載的共享知識庫是唯讀的（先在設定頁按「取得可編輯的複本」）。
3. 有需要轉檔的檔案時，預設用快速；文件以圖為主時可以改選精準。
4. 按「開始加入」後可以關掉視窗。整理在背景進行，期間照常可以提問。
   之後要看進度：系統匣選單的「加入我的知識庫／整理進度」，或設定頁「知識庫」分頁的「查看整理進度」。
   整理一份文件要來回呼叫模型很多次，通常要幾分鐘；畫面會顯示這一步經過的時間與模型最近的動作。
5. 完成後視窗會再出現，列出新增與修改的頁面。按「合併到知識庫」才會生效；按「放棄這次入庫」則知識庫完全不變。

每筆工作依狀態有這些按鈕：

| 狀態 | 可以做的事 |
| --- | --- |
| 排隊中、整理中 | 停止：正在處理的那一份放棄，已完成的保留 |
| 已停止（你按了停止，或 Deska 關閉時還在進行） | 繼續（從還沒處理的來源接著做）、合併已完成的、放棄 |
| 等你確認，但有幾份沒成功 | 合併已完成的、重試失敗的、放棄 |
| 沒有完成（全部失敗） | 重試、放棄 |

某份來源沒成功時，清單上會列出原因與「最後一次沒成功的動作」（例如哪一個 kb 指令、它回了什麼錯誤）。
重試之前先看這裡：原因沒變的話，重試的結果通常也不會變。

一份來源一筆 commit，所以停止或 Deska 被關掉之後，已完成的都還在。重新啟動後，中斷的工作會以「已停止」出現，不會自動繼續。

### 給模型的工作規則

整理文件的模型照 llm-wiki 的 wiki-maintain 技能工作，但只會看到它需要的部分：「規則」，加上它那個角色的步驟
（作者是「處理一份來源的步驟（ingest）」，檢查者是「檢查者的步驟」）。這些章節由 `shell/deska/skillparts.py` 依標題從 `SKILL.md` 取出，
直接放進交辦的任務裡。技能裡關於派工、建立知識庫、共享的部分不會給模型。

**修改 wiki-maintain 時請保留這三個標題的文字。** 標題被改掉時，加入知識庫會直接顯示錯誤，說明是哪個檔案、缺哪個標題、
目前有哪些標題；`Deska.exe --check` 也會檢查。這是刻意的：不會悄悄改用別的做法把問題蓋掉。改回標題，或同步修改 `skillparts.py` 即可。

整理是在知識庫的一個獨立 git worktree 裡做的（位置在 `%LOCALAPPDATA%\Deska\ingest`），所以合併之前，問答讀到的內容不會變。
合併只做快轉。如果這段期間知識庫的主資料夾被別的方式改過（例如用 Kilo Code 入庫），合併會被拒絕並說明原因。
Deska 不會幫你 `kb push`；共享知識庫的工作複本要推送時請自己到那個資料夾執行。

## 不開視窗也能用：瀏覽器模式

任何作業系統都可以，用來開發介面，或在 pywebview 不能用的環境先試功能：

```
cd shell
python -m deska.devserver
```

然後開 `http://127.0.0.1:8765/settings.html?dev` 與 `chat.html?dev`。後端是真的，只是沒有系統匣、熱鍵與浮動視窗。
這個模式沒有身分驗證，只用於開發。

只看畫面、不要後端時，直接用任何靜態伺服器開 `ui/` 並在網址加 `?mock`（示範資料）。

## 測試

```
cd agent && npm test                                   Agent 服務，不需要模型與網路

cd shell
set DESKA_LLM_WIKI=D:\src\my_test                      沒設定時，需要真實服務的測試會略過
python -m pytest tests

node ..\sam-brand\scripts\check.js ui                  介面的品牌檢查（sam-brand skill 的腳本）
node tools\ui-check\mock-check.js ui 輸出資料夾        介面檢查，需要 Playwright
```

## 打包

在可以連網路的 Windows 電腦上，對 `packaging\build.bat` 按兩下即可。視窗會停在最後，成功或失敗都看得到訊息。需要先裝好 Python 3.11 以上、Node.js 22.18 以上、git。

- 第一次會問兩個資料夾的位置：llm-wiki（my_test 倉庫）與 to-markdown（MySkill_Repo 裡的資料夾）。
  如果它們和 Deska 放在同一層資料夾，或已經設了 `DESKA_LLM_WIKI`、`DESKA_TOMD`，會自動找到。答案會記在 `packaging\build.local.json`。
- 腳本會把這台電腦的 `node.exe`、llm-wiki（含相依套件）、轉檔腳本帶進來，建立獨立的 Python 環境（`build\venv`）並用 PyInstaller 打包。
- `pip` 因為公司網路替換憑證而失敗時，腳本會自動改用 `--trusted-host` 重試，並在畫面上說明。
- 產物是 `dist\Deska\`（約 250 MB）與 `dist\Deska-<版本>.zip`。

使用的人只要解壓、執行 `Deska.exe`，不需要安裝 Python、Node 或設定環境變數；只有 git 要自行安裝。第一次建議先執行 `Deska.exe --check`。

這份打包設定在 Linux 上試過（打包出來的程式可以啟動，內附的 Node、llm-wiki、轉檔腳本都載得到），**`build.ps1` 本身尚未在 Windows 上執行過**。

## 對 AgentCreator 骨幹的修改

骨幹規定不修改 `src/core/`；以下三項擴充點做不到，經確認後修改，細節見 [agent/DESKA-CHANGES.md](agent/DESKA-CHANGES.md)。
第一筆 commit 是未修改的骨幹，之後的差異可以直接送回 AgentCreator。

## 已知限制

- `ui/assets/logo.png` 是 sam-brand 內附的圖檔，目前是空白的佔位圖，所以 Logo 的位置顯示成白色方塊。換成正式圖檔即可。
- 視窗標題列、工作列與 `Deska.exe` 的圖示都從 `ui/assets/logo.png` 自動轉成 .ico，不用自己轉檔。換了 `logo.png` 後重新啟動（exe 的圖示要重新打包）。
- 呼吸圖示預設是白色圓底加 Logo。想換成去背的品牌圖，把透明背景的 PNG（建議 192×192）存成 `ui/assets/orb.png`，就會改用那張圖、不畫圓底。
- 呼吸圖示預設在主螢幕右下角，可以按住拖曳到任何位置，位置會記住。
- 提問時的文字附件只接受 UTF-8；PDF、Office 檔不能直接附在問題裡，要先加入知識庫。
- 不同的知識庫可以同時整理，數量在設定頁「模型」分頁調整（1 到 5，預設 5）。同一個知識庫一次只處理一份來源，這是 llm-wiki 的規則。
- 同一個知識庫有等待確認的入庫時，再加入的檔案會接在它後面，一次合併。有被停止或沒完成的工作時，新的會排隊，等你先決定前一筆要繼續、合併還是放棄。
- pptx 含圖解的投影片截圖需要本機安裝 PowerPoint（轉檔技能的限制）。
- 使用者關閉「這個模型看得懂圖片」時，知識庫的圖片也不會送給模型。
