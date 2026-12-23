"""交給模型的任務文字，以及由程式事先取好、直接附在任務裡的資料。

原則：模型每多來回一次，就要把整段對話重讀一遍。內容固定、不需要模型判斷的步驟（開始處理來源、讀完每一段、
讀 SCHEMA.md、把頁面引用的原文取出來）由程式先做好附上，模型拿到任務的第一步就能開始寫或開始比對。
任務只寫當下要做的事。共通的規則寫在入庫服務的系統提示裡（agent/ingest.config.ts），這裡不重複。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

Kb = Callable[..., "tuple[int, str]"]

# 一段對話裝不下的來源，分成幾段對話接力整理（見 relay_task）。超過這麼多行就不處理：接力的段數太多，請使用者先拆成幾份。
MAX_SOURCE_LINES = 30000
# 沒有設定上下文長度時，入庫服務用的上限（和 agent/ingest.config.ts 的 DEFAULT_MAX_CONTEXT_TOKENS、CONTEXT_SAFETY_RATIO 一致）。
DEFAULT_CONTEXT_TOKENS = 60_000
CONTEXT_SAFETY_RATIO = 0.75
# 附在任務裡的資料最多用掉上下文的一半，其餘留給模型寫頁面與來回修正。
ATTACH_SHARE = 0.5
# 一個 token 大約幾個字。中文接近 1、程式碼接近 3 到 4，取保守的值，寧可少附一點。
CHARS_PER_TOKEN = 1.5
MIN_BUDGET_CHARS = 6_000
# 一份來源最多為幾頁各加一題檢索測試。
TESTS_PER_SOURCE = 2

# write_page 寫完當下就會檢查那一頁，所以 commit 時剩下的多半是跨頁面的問題。這些問題不在原本的對話裡修：
# 那段對話裝著整份來源與所有寫過的頁面，每修一次都要整段重讀，越修越慢。程式會另外開一段只有錯誤訊息與問題頁面的短對話。
COMMIT_RULE = ("頁面都寫好後執行一次 kb ingest commit。沒有通過時不要自己修，也不要執行 kb ingest abort：直接結束並回報，"
               "程式會另外安排修正。")
AUTHOR_TASK = (
    "請把來源 `{source}` 整理成知識庫頁面。只處理這一份。\n"
    "這份來源已經開始處理：kb ingest start 已經執行過，不要再執行。它的輸出附在最後，照裡面「你要做的事」做。\n"
    "" + COMMIT_RULE + "\n"
    "完成後只回報這幾項：新增的頁面代號、修改的頁面代號、成功或失敗、沒解決的問題。"
)
RELAY_FIRST = (
    "請把來源 `{source}` 整理成知識庫頁面。只處理這一份。\n"
    "這份來源很長（共 {parts} 段），分成 {total} 段對話接力整理，每段對話只讀其中一部分。你是第 1 段對話，負責來源的第 {first} 到 {last} 段。\n"
    "kb ingest start 已經執行過，不要再執行。它的輸出附在最後，照裡面「你要做的事」做；下面幾點和它寫的不一樣時，以下面為準：\n"
    "- 摘要頁（type: summary）由你寫：依「來源的章節」寫出整份來源在講什麼；細節只寫你讀到的這幾段。\n"
    "- 不要用 kb ingest part 讀其他段，也不要執行 kb ingest commit：後面的對話會接著寫，全部寫完才 commit。\n"
    "完成後只回報：新增與修改的頁面代號、沒解決的問題。"
)
RELAY_NEXT = (
    "請接著整理來源 `{source}`。只處理這一份。\n"
    "這份來源很長（共 {parts} 段），分成 {total} 段對話接力整理。你是第 {index} 段對話，負責來源的第 {first} 到 {last} 段。"
    "前面的對話已經寫好的頁面列在下面。\n"
    "kb ingest start 已經執行過，不要再執行。它的輸出附在最後，照裡面「你要做的事」做；下面幾點和它寫的不一樣時，以下面為準"
    "（它列的「可能相關的既有頁面」不含前面的對話剛寫好的頁面，以最後面「前面已經寫好的頁面」那份清單為準）：\n"
    "- 這幾段的內容屬於已經寫好的頁面時，用 read_page 讀那一頁，把新內容補進去再用 write_page 寫回，不要另開重複的頁面；新的主題才新增頁面。\n"
    "- 摘要頁已經有了，不要再寫一頁；這幾段有摘要頁沒提到的重點時，補進摘要頁。\n"
    "- 不要用 kb ingest part 讀其他段。{finish}\n"
    "完成後只回報：新增與修改的頁面代號、沒解決的問題。\n\n"
    "== 前面已經寫好的頁面（檔案在 wiki/<代號>.md）==\n{written}"
)
RELAY_HOLD = "不要執行 kb ingest commit：後面的對話會接著寫，全部寫完才 commit。"
RELAY_FINISH = "你是最後一段：" + COMMIT_RULE
UPDATE_TASK = (
    "來源 `{source}` 之前整理過，現在內容有更新。這次是更新既有的頁面，不是重新寫一遍。只處理這一份。\n"
    "kb ingest start 已經執行過，不要再執行。它的輸出附在最後：裡面列出來源改了什麼、哪些頁面需要檢查，照「你要做的事」做。\n"
    "只改受變更影響的地方：沒有受影響的頁面與句子不要改寫；看過之後確定不用改的頁面，執行 kb ingest keep <頁面代號>。\n"
    "" + COMMIT_RULE + "\n"
    "完成後只回報這幾項：修改的頁面代號、新增的頁面代號、確認不用改的頁面代號、成功或失敗、沒解決的問題。"
)
REUSED_NOTE = (
    "\n這一包之前整理過，這次只處理有更新與新增的檔案。概觀頁已經存在：只有這份來源帶來概觀頁沒提到的模組，"
    "或改變了模組之間的關係時，才修改概觀頁；其他情況不要動它。\n"
)
SOURCE_FIX_TASK = (
    "來源 `{source}` 的頁面已經寫好，但 kb ingest commit 沒有通過，訊息附在下面。請只修正訊息指出的問題。\n"
    "- 相關頁面的內容附在最後，不用再讀一次。用 write_page 把修好的整頁寫回；寫回時會立刻檢查那一頁。\n"
    "- 只改訊息指出的地方，其餘內容照原樣保留，不要重寫、不要刪減。\n"
    "- 需要對照原文時用 kb resolve <來源引用> 讀那一段。不要重讀整份來源，也不要執行 kb ingest start。\n"
    "- 都修好後執行一次 kb ingest commit。不管有沒有通過都直接結束並回報，不要執行 kb ingest abort。\n"
    "完成後只回報：改了哪些頁面、各改了什麼。"
)
TRUNCATED_TASK = (
    "這份來源還沒有完成：你上一步的輸出太長，被輸出長度上限截斷了，所以沒有寫進任何東西。\n"
    "這次請照下面的方式做，每一步的輸出都要短：\n"
    "- 不要先寫說明，也不要長篇思考，直接呼叫 write_page。\n"
    "- 一次呼叫只寫一頁，一頁寫不完的主題拆成幾頁（各自有標題與 sources），不要把所有內容塞進同一頁。\n"
    "- 來源裡很長的表格或清單不要整份照抄：寫出它的用途與重點項目，其餘用 sources 引用位置讓人回去查。\n"
    + COMMIT_RULE
)
NO_PAGE_TASK = (
    "這份來源還沒有完成：wiki/ 裡沒有任何變更，你還沒有寫任何頁面。\n"
    "頁面要用 write_page 工具寫進檔案才算數，寫在回覆文字裡不會被存下來。\n"
    "現在請直接呼叫 write_page 寫頁面（照任務裡的頁面範本），不要只用文字回覆。\n"
    + COMMIT_RULE
)
REMOVE_TASK = (
    "使用者要把來源 `{source}` 從知識庫移除。頁面 `wiki/{page}.md` 同時引用了這份來源與其他來源：請只拿掉出自 `{source}` 的內容，其他來源的內容原樣保留。\n"
    "頁面內容，以及它引用 `{source}` 的每一段原文，都附在最後，不用再讀一次。做法：\n"
    "- 對照附上的原文，找出頁面裡出自這份來源的句子、表格列、清單項目，拿掉它們。只有其他來源也有依據的內容才留下。\n"
    "- 從開頭的 sources 清單與「來源」段落，拿掉所有 `{source}` 的引用。其他來源的引用不要動。\n"
    "- summary、keywords、aliases 只在它們講的內容已經被拿掉時才改。不要新增內容，不要改寫沒有受影響的句子，不要寫 updated 欄位。\n"
    "- 用 write_page 把整頁寫回。\n"
    "- 拿掉之後這一頁已經沒有實質內容時，改用 delete_page 刪掉這一頁，不要留下空殼。\n"
    "不要執行 kb commit 或其他 kb 指令，程式會接手。完成後只回報：拿掉了哪些內容，或這一頁已刪除。"
)
REMOVE_FIX_TASK = (
    "正在把來源 `{source}` 從知識庫移除。相關的頁面已經刪除或修改，但最後的檢查沒有通過，訊息附在下面。請只修正訊息指出的問題。\n"
    "- 相關頁面的內容附在最後。用 write_page 把修好的整頁寫回；寫回時會立刻檢查那一頁。\n"
    "- 連到已經不存在的頁面的 [[連結]]：拿掉連結，或改成還存在的相關頁面。\n"
    "- 還在引用 `{source}` 的頁面：拿掉出自它的內容與引用。\n"
    "- 檢索測試沒過，而那一題問的內容已經隨這份來源移除：執行 kb test remove <題號>。\n"
    "- 只改訊息指出的地方，不要新增內容。不要執行 kb commit，程式會接手。\n"
    "完成後只回報：改了哪些頁面、各改了什麼。"
)
SHARED_MERGE_TASK = (
    "知識庫的頁面 `wiki/{page}.md` 被兩個人各自修改過，請把兩個版本合併成一頁。三個版本附在最後：分開之前的、本機的、共享位置的。\n"
    "- 兩邊新增的內容都要保留。同一件事兩邊寫法不同時，合成一段，不要重複。\n"
    "- 兩邊互相矛盾（數值、名稱、步驟順序不同）時，以頁面引用的來源為準；判斷不出來就兩個說法都留著，並在回報裡指出來。\n"
    "- 其中一邊刪掉的內容：另一邊沒有動到那一段就刪掉；另一邊改過那一段就保留改過的。\n"
    "- 開頭欄位的 keywords、aliases、sources 取兩邊的聯集；「來源」段落也是。不要補充兩個版本都沒有的內容。\n"
    "- 用 write_page 把合併後的整頁寫回 `{page}`；寫回時會立刻檢查那一頁，沒過就照訊息修正。不要執行 kb commit，程式會接手。\n"
    "{extra}"
    "完成後只回報一兩句話：保留了兩邊各自的什麼、有沒有互相矛盾而你做了取捨的地方。"
)
SHARED_MERGE_FIX_TASK = (
    "正在把共享位置的變更合併進本機的知識庫。頁面都合併好了，但最後的檢查沒有通過，訊息附在下面。請只修正訊息指出的問題。\n"
    "- 相關頁面的內容附在最後。用 write_page 把修好的整頁寫回；寫回時會立刻檢查那一頁。\n"
    "- 連到已經不存在的頁面的 [[連結]]：拿掉連結，或改成還存在的相關頁面。\n"
    "- 檢索測試沒過：在預期頁面的 keywords 或 aliases 補上那些關鍵字。\n"
    "- 只改訊息指出的地方，不要新增內容。不要執行 kb commit 或 kb merge，程式會接手。\n"
    "完成後只回報：改了哪些頁面、各改了什麼。"
)
CHECK_TASK = (
    "請對照原文檢查頁面 `wiki/{page}.md`（它是整理 {source} 時寫的）。頁面內容和它引用的原文都附在最後，不用再讀一次。\n"
    "找這四種問題：\n"
    "- 頁面寫的內容，在引用的原文裡找不到依據。\n"
    "- 頁面寫的數值、名稱、步驟順序與原文不一致。\n"
    "- 來源引用指到的位置與頁面內容無關。\n"
    "- 頁面寫到的東西在原文帶有網址或公式，頁面卻沒有帶上，或網址與原文不完全相同。\n"
    "有問題就用 write_page 把整頁改好寫回：刪掉沒有依據的內容，把不一致的地方改成與原文相同，"
    "把漏掉的網址與公式照原文補上，把引用改到正確的位置。"
    "只能依原文修正，不要補充原文沒有的內容。有修改就執行 kb commit \"檢查 {page}：<一句話說明修正了什麼>\"，有 [錯誤] 就照訊息修正，連續 3 次沒通過就停下來回報。沒有問題就不要寫頁面。\n"
    "附上的原文不夠判斷時，才用 kb resolve <來源引用> 讀其他段落。只檢查這一頁。\n"
    "{test}"
    "完成後只回報：修正了什麼（哪一句、為什麼）{test_report}、沒解決的問題。沒有修正就回報「沒有需要修正的地方」。"
)
TEST_NOTE = (
    "檢查完後為這一頁加一題檢索測試，關鍵字用使用者實際會問的詞：kb test add --terms \"<關鍵字>,<關鍵字>\" --expect {page} --rank 3\n"
    "它說這題現在不會通過時，在這一頁的 keywords 或 aliases 補上關鍵字，執行 kb commit \"補關鍵字\"，再加一次。\n"
)

BUNDLE_NOTE = (
    "\n這份來源屬於一整包互相引用的檔案。整包的概觀頁（{overview}）附在後面。\n"
    "這一組（{group}）要寫清楚的重點：{focus}\n"
    "看不懂的函式或型別定義在別的檔案時，先看後面附的「其他檔案的摘要」；還需要細節才用 kb search --grep \"<名稱>\" --scope raw 找出它在哪個檔案的哪幾行，"
    "再用 kb resolve raw/<檔案>:L起-L迄 讀那一段。\n"
    "{shared}"
)
SHARED_NOTE = (
    "共用主題的分工（整包只寫一次）：\n{lines}\n"
    "由別組寫的主題：不要為它另開頁面，也不要重寫它的內容。那一頁已經存在時（list_pages 看得到）用 [[頁面代號]] 連過去；"
    "還不存在時只用文字提到主題名稱，不要寫連結。\n"
)
SUMMARY_TASK = (
    "請讀下面附的檔案，交回一份摘要。這份摘要是給另一個人排分工用的，他不會讀這些檔案，只看你的摘要。\n"
    "不要寫頁面，不要執行 kb ingest。檔案內容已經附上；標示「沒有附完」的檔案，需要時用 kb resolve raw/<檔案>:L起-L迄 讀後面的部分。\n"
    "只回覆下面這五項，每項一到三行，全部加起來不超過 600 字，只寫檔案裡看得到的內容：\n"
    "用途：這些檔案在做什麼。\n"
    "提供：給別的檔案用的函式、結構、常數（最多 8 個，寫名稱與一句話）。\n"
    "依賴：用到了哪些別的檔案的什麼東西。\n"
    "共用主題：別的檔案可能也會講到的主題（核心結構、共同的流程）。沒有寫「無」。\n"
    "流程：這些檔案參與了哪些跨檔案的流程，從哪個函式進來、交給誰。沒有寫「無」。\n\n"
    "要讀的檔案：{files}"
)
PLAN_TASK = (
    "這次要整理的是一整包互相引用的檔案，共 {count} 個。你現在只做兩件事：寫一頁概觀，然後排出分工。不要整理個別檔案。\n"
    "需要的資料都附在最後：程式自動產生的「套件地圖」（{map}，已經執行過 kb ingest start，不要再執行）、每一組檔案的摘要、這個知識庫的 SCHEMA.md。"
    "不用自己讀檔案；摘要真的不夠時，最多用 kb resolve raw/<檔案>:L起-L迄 看 {peek} 個檔案。\n\n"
    "第一件：寫概觀頁\n"
    "1. 寫一頁 type: summary 的概觀頁：這包東西是什麼、分成哪些模組、模組之間怎麼互相呼叫或傳資料。"
    "附的輸出裡寫「重要的東西各自獨立成頁」，這次不用：只寫這一頁，其他頁面之後由各組去寫。"
    "sources 引用 {map} 的章節（例如 {map}#1. 檔案清單），讀過的檔案也可以引用（raw/<檔案>:L起-L迄）。只寫地圖、摘要與你讀到的內容，不確定的不要寫。\n"
    "2. 執行 kb ingest commit，做到顯示「ingest 完成」。\n\n"
    "第二件：排分工\n"
    "3. 呼叫 submit_plan。\n"
    "- groups：把下面的檔案分組。之後每一組由一段獨立的對話整理，各組同時進行、彼此看不到對方，所以關係密切的檔案要放同一組。"
    "每個檔案都要剛好在一組。下面是程式照固定規則先分好的，沒有更好的分法就照用。\n"
    "- shared：好幾組都會提到的共用主題（核心結構、共用的函式庫、共同的流程）。每個主題指定一個頁面代號與負責的組，其他組只連過去、不重寫。沒有就留空。\n"
    "- flows：跨好幾個檔案、值得從頭到尾走一遍的流程，最多 {flows} 條。沒有就留空。\n"
    "submit_plan 說不合格時，照訊息修正再交一次。\n\n"
    "完成後只回報：概觀頁的代號、分了幾組、有哪些共用主題與流程。\n\n"
    "這一批檔案與先分好的組：\n{groups}"
)
MERGE_TASK = (
    "你要把一份已經寫好、檢查過的草稿併進知識庫。來源是 `{source}`，已經執行過 kb ingest start，不要再執行一次。\n"
    "下面這些頁面，知識庫裡已經有另一個版本（另一份來源同時寫的）。草稿的版本附在最後。\n"
    "一頁一頁處理：用 read_page 讀知識庫裡現在的版本，和草稿的版本合成一頁，用 write_page 寫回同一個路徑。\n"
    "- 兩邊的內容都要保留，重複的句子只留一份。\n"
    "- sources、keywords、aliases 兩邊的都要保留。\n"
    "- 不要加入兩邊都沒有的內容，不要寫 updated 欄位。\n"
    "全部處理完後執行 kb ingest commit，有 [錯誤] 就照訊息修正到通過。連續 3 次沒通過就停下來，回報最後一次的錯誤訊息。\n"
    "完成後只回報：合併了哪些頁面、沒解決的問題。"
)
FIX_TASK = (
    "你要把一份已經寫好、檢查過的草稿併進知識庫。來源是 `{source}`，頁面已經放進 wiki/，也執行過 kb ingest start，不要再執行一次。\n"
    "執行 kb ingest commit 時沒有通過，訊息附在最後。照每一項的「正確寫法」修改頁面，再執行 kb ingest commit，直到通過。\n"
    "只修正訊息指出的問題，不要改其他內容。連續 3 次沒通過就停下來，回報最後一次的錯誤訊息。\n"
    "完成後只回報：修正了什麼、沒解決的問題。"
)
FLOW_TASK = (
    "請把一條跨多個檔案的流程從頭到尾走一遍，寫成一頁。流程：{title}\n起點：{start}\n線索：{hint}\n"
    "整包的概觀頁（{overview}）附在最後，頁面的格式照它寫。\n"
    "1. 從起點開始：用 kb search --grep \"<函式名>\" --scope raw 找出函式定義在哪個檔案的哪幾行，用 kb resolve raw/<檔案>:L起-L迄 讀那一段，"
    "再順著它呼叫的下一個函式往下走。\n"
    "2. 寫一頁 type: howto 的頁面，照順序寫出每一步：在哪個檔案的哪個函式、做了什麼、把什麼交給下一步。"
    "每一步都要在 sources 有對應的引用（raw/<檔案>:L起-L迄）。\n"
    "3. 提到已經有頁面的模組或主題時，用 [[頁面代號]] 連過去（用 list_pages 看有哪些頁面）。\n"
    "4. 只寫你實際讀到的程式碼。找不到定義、走不下去時就寫到那裡為止，並在回報裡說明。\n"
    "5. 執行 kb commit \"流程走查：{title}\"，有 [錯誤] 就照訊息修正到通過。連續 3 次沒通過就停下來，回報最後一次的錯誤訊息。\n"
    "完成後只回報：頁面代號、走過哪些檔案與函式、沒解決的問題。"
)
REVIEW_TASK = (
    "這一批來源已經整理完。它們是同時寫的，寫的時候彼此看不到對方。請做一次總檢查，只看下面列出的頁面。\n"
    "1. 用 read_page 把這些頁面讀過一遍。\n"
    "2. 找重複：兩頁講的是同一件事（同一個東西、同一個觀念、同一組步驟）。把內容併到其中一頁，"
    "兩邊的內容與 sources、keywords、aliases 都保留，重複的句子只留一份；用 delete_page 刪掉另一頁，"
    "並把其他頁面裡指向被刪頁面的 [[連結]] 改成留下的那一頁。只是主題相關、內容不同的頁面不算重複，不要合併。\n"
    "3. 補連結：一頁提到的東西在另一頁有專門的說明，卻沒有 [[連結]] 時補上。{extra}\n"
    "4. 不要新增來源沒有的內容，不要改寫沒有問題的句子，不要寫 updated 欄位。\n"
    "5. 有修改就執行 kb commit \"總檢查：<一句話說明>\"，有 [錯誤] 就照訊息修正到通過"
    "（檢索測試指向被刪除的頁面時，用 kb test remove <題號> 移除那一題）。連續 3 次沒通過就停下來，回報最後一次的錯誤訊息。沒有需要改的就不用 commit。\n"
    "完成後只回報：合併了哪些頁面、補了哪些連結、沒解決的問題。\n\n要看的頁面：\n{pages}"
)


class BriefError(Exception):
    """事先替模型準備資料時出了問題（例如來源無法開始處理）。訊息直接給使用者看。"""


def budget_chars(context_length: int | None, max_output_tokens: int | None) -> int:
    """任務裡最多可以附多少字的資料。依設定頁的上下文長度計算，和入庫服務算上限的方式一致。"""
    tokens = max(1_000, int(context_length * CONTEXT_SAFETY_RATIO) - (max_output_tokens or 0)) if context_length else DEFAULT_CONTEXT_TOKENS
    return max(MIN_BUDGET_CHARS, int(tokens * ATTACH_SHARE * CHARS_PER_TOKEN))


@dataclass
class Started:
    text: str            # 要附在任務裡的 kb ingest start 輸出（已經併入後面各段）
    lines: int = 0
    parts: int = 1
    attached: int = 1    # 附上了前幾段
    update: bool = False  # kb 走的是更新流程（來源之前處理過、能比對出差異）
    # 一段對話裝不下時的接力用：head 是來源內容以外的說明（你要做的事、範本、章節），
    # chunks 是每段對話各自要讀的內容（從第幾段、到第幾段、文字）。裝得下時 chunks 只有一項。
    head: str = ""
    chunks: list = field(default_factory=list)


_START_HEAD = re.compile(r"^開始處理來源：.+?（共 (\d+) 行，分 (\d+) 段）")
_UPDATE_HEAD = "開始更新來源"
# kb 輸出裡每一段來源內容的開頭（llm-wiki 的 src/core/ingest.js renderPart）。
_PART_HEAD = "== 來源內容 "
_NEXT_STEP = re.compile(r"\n*下一步：[^\n]*\s*$")


def start_source(kb: Kb, root: str, source: str, budget: int, full: bool = False) -> Started:
    """替模型執行 kb ingest start，並把來源的其餘各段一起讀好。裝不下的段落留給模型自己用 kb ingest part 讀。

    輸出的開頭不是「開始處理來源」時（例如來源有新版，kb 走的是更新流程），原樣交給模型照 kb 的指示做。
    full：來源有新版也不走更新流程，整份重新處理（使用者勾了「沒有變的也重新整理」）。
    """
    code, output = kb(root, "ingest", "start", source, *(["--full"] if full else []))
    if code != 0:
        raise BriefError(f"kb ingest start {source} 沒有成功：\n{output.strip()[-700:]}")
    head = _START_HEAD.match(output)
    if not head:
        return Started(text=output.strip(), update=output.startswith(_UPDATE_HEAD))
    lines, parts = int(head[1]), int(head[2])
    if lines > MAX_SOURCE_LINES:
        kb(root, "ingest", "abort")
        raise BriefError(f"來源太長：共 {lines} 行，上限是 {MAX_SOURCE_LINES} 行。請把它拆成幾份再加入")
    text = _NEXT_STEP.sub("", output)
    cut = text.find(_PART_HEAD)
    head, bodies = text[:cut].rstrip(), [text[cut:].strip()]
    for number in range(2, parts + 1):
        code, part = kb(root, "ingest", "part", str(number))
        if code != 0:
            kb(root, "ingest", "abort")
            raise BriefError(f"讀不到來源的第 {number}/{parts} 段：\n{part.strip()[-700:]}")
        bodies.append(_NEXT_STEP.sub("", part).strip())
    attached = 1
    while attached < parts and len(text) + len(bodies[attached]) <= budget:
        text += "\n\n" + bodies[attached]
        attached += 1
    # 接力用的分法：每段對話讀幾段，以裝得下為準，至少一段。
    room, chunks = max(budget - len(head), 1), []
    for number, body in enumerate(bodies, start=1):
        if chunks and len(chunks[-1][2]) + len(body) <= room:
            chunks[-1] = (chunks[-1][0], number, chunks[-1][2] + "\n\n" + body)
        else:
            chunks.append((number, number, body))
    if attached == parts:
        reading = f"2. 讀完下面的來源內容。全部 {parts} 段都附在下面，不用再執行 kb ingest part。" if parts > 1 else ""
        text += "\n\n下一步：在 wiki/ 寫好頁面後執行 kb ingest commit。"
    else:
        rest = f"kb ingest part {parts}" if attached + 1 == parts else f"kb ingest part {attached + 1} … kb ingest part {parts}"
        reading = f"2. 讀完來源內容。下面附了第 1 到 {attached} 段，其餘用 {rest} 讀取，全部讀完再動手寫。"
        text += f"\n\n下一步：kb ingest part {attached + 1} 讀取下一段（共 {parts} 段，前 {attached} 段已經附在上面）。"
    rewritten = []
    for line in text.split("\n"):
        if line.startswith("1. 先讀 SCHEMA.md"):
            line = "1. 這個知識庫的分類方式與用語（SCHEMA.md）附在最後，不用再讀。"
        elif line.startswith("2. 讀完下面的來源內容") and reading:
            line = reading
        rewritten.append(line)
    return Started(text="\n".join(rewritten).strip(), lines=lines, parts=parts, attached=attached, head=head, chunks=chunks)


def relay_task(source: str, started: Started, index: int, schema: str, note: str = "", written: str = "") -> str:
    """接力整理一份很長的來源時，第 index 段對話的任務。每段對話都是全新的，只拿到自己那幾段原文與前面已經寫好的頁面清單。"""
    total = len(started.chunks)
    first, last, body = started.chunks[index - 1]
    final = index == total
    if index == 1:
        intro = RELAY_FIRST.format(source=source, parts=started.parts, total=total, first=first, last=last)
    else:
        intro = RELAY_NEXT.format(source=source, parts=started.parts, total=total, index=index, first=first, last=last,
                                  finish=RELAY_FINISH if final else RELAY_HOLD, written=written or "（還沒有）")
    lines = []
    for line in started.head.split("\n"):
        if line.startswith("1. 先讀 SCHEMA.md"):
            line = "1. 這個知識庫的分類方式與用語（SCHEMA.md）附在最後，不用再讀。"
        elif line.startswith("2. 讀完下面的來源內容"):
            line = f"2. 讀下面附的來源內容（第 {first} 到 {last} 段，共 {started.parts} 段）。"
        elif line.startswith("4. 寫完執行") and not final:
            line = "4. 寫完就回報，不要執行 kb ingest commit。"
        elif line.startswith("   它會檢查所有頁面") and not final:
            continue
        lines.append(line)
    sections = [intro + note, f"== kb ingest start {source} 的輸出 ==\n" + "\n".join(lines).strip() + "\n\n" + body]
    if schema:
        sections.append(f"== SCHEMA.md（這個知識庫的分類方式與用語）==\n{schema}")
    return "\n\n".join(sections)


def schema_text(root: str) -> str:
    try:
        return (Path(root) / "SCHEMA.md").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def author_task(source: str, started: Started, schema: str, note: str = "") -> str:
    sections = [(UPDATE_TASK if started.update else AUTHOR_TASK).format(source=source) + note]
    sections.append(f"== kb ingest start {source} 的輸出 ==\n{started.text}")
    if schema:
        sections.append(f"== SCHEMA.md（這個知識庫的分類方式與用語）==\n{schema}")
    return "\n\n".join(sections)


def page_sources(text: str) -> list[str]:
    """頁面開頭 sources 欄位列的來源引用。"""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return []
    found, inside = [], False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if re.match(r"^sources\s*:", line):
            inside = True
            continue
        if inside:
            item = re.match(r"^\s+-\s+(.+?)\s*$", line)
            if not item:
                inside = False
                continue
            found.append(item[1].strip().strip("\"'"))
    return found


def check_task(kb: Kb, root: str, page: str, source: str, budget: int, with_test: bool) -> str | None:
    """檢查一頁的任務：附上頁面內容與它引用的每一段原文。頁面不存在時回傳 None。"""
    try:
        text = (Path(root) / "wiki" / f"{page}.md").read_text(encoding="utf-8")
    except OSError:
        return None
    task = CHECK_TASK.format(page=page, source=source, test=TEST_NOTE.format(page=page) if with_test else "",
                             test_report="、加了哪一題檢索測試" if with_test else "")
    sections = [task, f"== 頁面 wiki/{page}.md ==\n{text.strip()}"]
    used, skipped, seen = len(text), [], set()
    for reference in page_sources(text):
        if reference in seen:
            continue
        seen.add(reference)
        code, excerpt = kb(root, "resolve", reference)
        excerpt = excerpt.rstrip()
        if code != 0:
            sections.append(f"== 引用 {reference}：kb resolve 找不到這個位置 ==\n{excerpt[-400:]}")
        elif used + len(excerpt) > budget:
            skipped.append(reference)
        else:
            used += len(excerpt)
            sections.append(f"== 引用 {reference} 指到的原文 ==\n{excerpt}")
    if skipped:
        sections.append("這些引用的原文太長沒有附上，需要時用 kb resolve 讀：\n" + "\n".join(f"- {item}" for item in skipped))
    return "\n\n".join(sections)


_ISSUE_PAGE = re.compile(r"^\[(?:錯誤|警告)\] (wiki/\S+?\.md)", re.M)
# 修正用的對話要短：附上的原文最多用這麼多字，其餘讓模型用 kb resolve 讀需要的那一段。
FIX_EXCERPT_CHARS = 12_000


def fix_task(kb: Kb, root: str, source: str, output: str, budget: int, written: str = "") -> str:
    """commit 沒通過時，交給一段全新對話的修正任務：只有錯誤訊息、訊息點名的頁面、這些頁面引用的原文。"""
    sections = [SOURCE_FIX_TASK.format(source=source), f"== kb ingest commit 的訊息 ==\n{output.strip()}"]
    used, left_out = 0, []
    excerpt_budget = min(budget, FIX_EXCERPT_CHARS)
    pages = list(dict.fromkeys(_ISSUE_PAGE.findall(output)))
    for path in pages:
        try:
            text = (Path(root) / path).read_text(encoding="utf-8")
        except OSError:
            continue
        if used + len(text) > budget:
            left_out.append(path)
            continue
        used += len(text)
        sections.append(f"== 頁面 {path} ==\n{text.strip()}")
        for reference in dict.fromkeys(page_sources(text)):
            code, excerpt = kb(root, "resolve", reference)
            excerpt = excerpt.rstrip()
            if code == 0 and len(excerpt) <= excerpt_budget:
                excerpt_budget -= len(excerpt)
                sections.append(f"== 引用 {reference} 指到的原文 ==\n{excerpt}")
    if left_out:
        sections.append("這些頁面太長沒有附上，用 read_page 讀：\n" + "\n".join(f"- {path}" for path in left_out))
    if written:
        sections.append(f"== 這份來源寫好的頁面（檔案在 wiki/<代號>.md，需要時用 read_page 讀）==\n{written}")
    return "\n\n".join(sections)


def remove_task(kb: Kb, root: str, page: str, source: str, references: list[str], budget: int) -> str | None:
    """從一頁拿掉某份來源的內容：附上頁面與它引用這份來源的每一段原文。頁面不存在時回傳 None。"""
    try:
        text = (Path(root) / "wiki" / f"{page}.md").read_text(encoding="utf-8")
    except OSError:
        return None
    sections = [REMOVE_TASK.format(source=source, page=page), f"== 頁面 wiki/{page}.md ==\n{text.strip()}"]
    used, skipped = len(text), []
    for reference in references:
        code, excerpt = kb(root, "resolve", reference)
        excerpt = excerpt.rstrip()
        if code != 0:
            sections.append(f"== 引用 {reference}：kb resolve 找不到這個位置 ==\n{excerpt[-400:]}")
        elif used + len(excerpt) > budget:
            skipped.append(reference)
        else:
            used += len(excerpt)
            sections.append(f"== 引用 {reference} 指到的原文（出自要移除的來源）==\n{excerpt}")
    if skipped:
        sections.append("這些引用的原文太長沒有附上，需要時用 kb resolve 讀：\n" + "\n".join(f"- {item}" for item in skipped))
    return "\n\n".join(sections)


def remove_fix_task(root: str, source: str, output: str, budget: int) -> str:
    """移除來源的最後檢查沒通過時，交給一段全新對話的修正任務。"""
    sections = [REMOVE_FIX_TASK.format(source=source), f"== kb source remove 的訊息 ==\n{output.strip()}"]
    used = 0
    for path in dict.fromkeys(_ISSUE_PAGE.findall(output)):
        try:
            text = (Path(root) / path).read_text(encoding="utf-8")
        except OSError:
            continue
        if used + len(text) <= budget:
            used += len(text)
            sections.append(f"== 頁面 {path} ==\n{text.strip()}")
    return "\n\n".join(sections)


def merge_task(page: str, versions: dict[str, str | None], budget: int, instruction: str = "") -> str:
    """把兩邊都改過的一頁合併成一頁。versions：base、mine、theirs 的內容（那個版本沒有這一頁時是 None）。
    instruction：使用者要求重新合併時給的指示。"""
    extra = f"- 使用者對這一頁的要求（優先照做）：{instruction.strip()}\n" if instruction.strip() else ""
    sections = [SHARED_MERGE_TASK.format(page=page, extra=extra)]
    labels = (("mine", "本機的版本"), ("theirs", "共享位置的版本"), ("base", "分開之前的版本"))
    used = sum(len(versions.get(key) or "") for key in ("mine", "theirs"))
    for key, label in labels:
        text = versions.get(key)
        if text is None:
            sections.append(f"== {label} ==\n（這個版本沒有這一頁）")
        elif key == "base" and used + len(text) > budget:
            # 兩邊的版本一定要完整附上；放不下時先省略分開之前的版本。
            sections.append(f"== {label} ==\n（內容太長，沒有附上。請直接比較上面兩個版本）")
        else:
            sections.append(f"== {label} ==\n{text.strip()}")
    return "\n\n".join(sections)


def merge_fix_task(root: str, output: str, budget: int) -> str:
    """合併的最後檢查沒通過時，交給一段全新對話的修正任務。"""
    sections = [SHARED_MERGE_FIX_TASK, f"== 檢查的訊息 ==\n{output.strip()}"]
    used = 0
    for path in dict.fromkeys(_ISSUE_PAGE.findall(output)):
        try:
            text = (Path(root) / path).read_text(encoding="utf-8")
        except OSError:
            continue
        if used + len(text) <= budget:
            used += len(text)
            sections.append(f"== 頁面 {path} ==\n{text.strip()}")
    return "\n\n".join(sections)


def files_text(raw_dir: Path, names: list[str], budget: int) -> str:
    """把一組檔案的內容附上（左邊標行數）。總長超過上限時，每個檔案平均分配，沒有附完的標示出來。"""
    share = max(1_000, budget // max(1, len(names)))
    sections = []
    for name in names:
        try:
            lines = (raw_dir / name).read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError as err:
            sections.append(f"== raw/{name}：讀不到（{err}）==")
            continue
        shown, used = [], 0
        for number, line in enumerate(lines, start=1):
            used += len(line) + 7
            if used > share:
                break
            shown.append(f"{number:5d}  {line}")
        note = "" if len(shown) == len(lines) else f"，沒有附完：這裡只有第 1-{len(shown)} 行"
        sections.append(f"== raw/{name}（共 {len(lines)} 行{note}）==\n" + "\n".join(shown))
    return "\n\n".join(sections)
