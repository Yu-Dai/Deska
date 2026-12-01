# Deska

常駐在 Windows 系統匣的知識庫助理。按熱鍵叫出輸入框提問，它在背景查知識庫、寫出答案；工作中螢幕角落有一顆緩慢起伏的圖示，完成後停下並顯示未讀數。

知識庫的建立與檢索沿用 [llm-wiki](https://github.com/Yu-Dai/my_test)（`kb` 指令與 wiki MCP），
Agent 本體沿用 MySkill_Repo 的 AgentCreator 骨幹，介面風格依 sam-brand。

## 目前進度

| 項目 | 狀態 |
| --- | --- |
| Agent 服務（骨幹加上圖片、附件、輸出上限、內建工具開關） | 可用，57 項測試通過 |
| 殼層核心：設定、金鑰加密、服務管理、任務協調、知識庫掛載 | 可用，26 項測試通過（含真實啟動服務與 wiki MCP 的端到端測試） |
| 介面：輸入框、呼吸圖示、聊天面板、放大檢視、設定頁 | 可用，已在瀏覽器實測（示範資料與真實後端各一輪） |
| Windows 視窗、系統匣、全域熱鍵（`winapp.py`、`hotkey.py`） | 已在 Windows 11 實際使用過 |
| 打包腳本（`packaging/`） | **已寫好，尚未在 Windows 上執行過** |
| 右鍵「加入我的知識庫」、轉檔、背景入庫、合併確認 | 尚未開始。已實測在 git worktree 內執行 `kb ingest` 到合併可行 |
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
  kbmanager.py   知識庫掛載（包裝 kb mount 指令）
  settings.py    設定檔；secretstore.py 金鑰加密（DPAPI）
  envcheck.py    環境檢查
  devserver.py   開發用：在瀏覽器裡使用介面
agent/         Agent 服務（Node，AgentCreator 骨幹）。殼層用 HTTP 與事件流和它溝通
packaging/     打包腳本
tools/ui-check 介面的自動化檢查
```

- 殼層啟動 `agent/` 成為背景行程，只監聽 `127.0.0.1`，每次啟動換一組隨機 token。
- 模型金鑰用 Windows DPAPI 加密後存在 `%LOCALAPPDATA%\Deska\settings.json`，啟動服務時才以環境變數交給子行程，不寫進其他檔案。
- 知識庫掛載設定是 Deska 自己的 `%LOCALAPPDATA%\Deska\wiki-config.json`，不動 `~/.llm-wiki/config.json`，所以不影響 Kilo Code。
- 開關知識庫或改模型設定會重啟 Agent 服務；進行中的對話重啟後接著做。

## 第一次在 Windows 上執行

需要：Python 3.11 以上、Node.js 22.18 以上、git、llm-wiki 倉庫（已執行過 `npm install`）。

```
cd shell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
set DESKA_LLM_WIKI=D:\src\my_test
.venv\Scripts\python -m deska.envcheck
.venv\Scripts\python -m deska
```

`envcheck` 會逐項寫出通過或未通過，並在最後列出要用眼睛確認的項目（透明視窗、系統匣、熱鍵、螢幕縮放）。
報告存在 `%LOCALAPPDATA%\Deska\check-report.txt`。

公司網路會替換 HTTPS 憑證時，`pip install` 要加 `--trusted-host pypi.org --trusted-host files.pythonhosted.org`，或改用公司內部的套件來源。

第一次啟動會開啟設定頁：先在「模型」填 URL、名稱、API Key、API Key Header，按「測試連線」再「儲存設定」；
然後在「知識庫」加入知識庫。之後按 `Ctrl+Alt+Space` 提問。

Deska 連模型時不經過系統的代理伺服器（Node 的預設行為）。模型閘道必須能從這台電腦直接連到。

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

在可以連外網的 Windows 電腦執行，產物帶進內網：

```
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -LlmWikiPath D:\src\my_test
```

輸出 `dist\Deska\`（內含 Node 與 llm-wiki）與 zip。目標電腦仍需要自行安裝 git。
解壓後先執行 `Deska.exe --check`。

## 對 AgentCreator 骨幹的修改

骨幹規定不修改 `src/core/`；以下三項擴充點做不到，經確認後修改，細節見 [agent/DESKA-CHANGES.md](agent/DESKA-CHANGES.md)。
第一筆 commit 是未修改的骨幹，之後的差異可以直接送回 AgentCreator。

## 已知限制

- `ui/assets/logo.png` 是 sam-brand 內附的圖檔，目前是空白的佔位圖，所以 Logo 的位置顯示成白色方塊。換成正式圖檔即可。
- 呼吸圖示預設是白色圓底加 Logo。想換成去背的品牌圖，把透明背景的 PNG（建議 192×192）存成 `ui/assets/orb.png`，就會改用那張圖、不畫圓底。
- 呼吸圖示固定出現在主螢幕右下角，還不能拖到別處後記住位置。
- 文字附件只接受 UTF-8。PDF、Office 檔要等「加入我的知識庫」的轉檔功能。
- 使用者關閉「這個模型看得懂圖片」時，知識庫的圖片也不會送給模型。
