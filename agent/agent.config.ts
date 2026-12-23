// Deska 問答服務的設定。所有值都由 Deska 殼層在啟動這個服務時用環境變數帶入，
// 使用者不會直接編輯這個檔案；要改行為請改殼層的設定頁。
import { readFileSync } from 'node:fs';
import { defineConfig } from './src/core/config.ts';
import { createDeskaModel } from './tools/modelclient.ts';
import { createSessionPrompt, createToolFilter, externalServers, parseExternalTools } from './tools/exttools.ts';
import { withScope } from './tools/scope.ts';
import { createWriteFileTool } from './tools/artifact.ts';

const env = process.env;

const DEFAULT_MAX_CONTEXT_TOKENS = 60_000;
// 送給模型的內容要比模型的上下文長度小，留空間給回覆與估算誤差。
const CONTEXT_SAFETY_RATIO = 0.75;

function positiveInt(value: string | undefined): number | null {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

const contextLength = positiveInt(env.DESKA_CONTEXT_LENGTH);
const maxOutputTokens = positiveInt(env.DESKA_MAX_OUTPUT_TOKENS);
const maxContextTokens = contextLength
  ? Math.max(1_000, Math.floor(contextLength * CONTEXT_SAFETY_RATIO) - (maxOutputTokens ?? 0))
  : DEFAULT_MAX_CONTEXT_TOKENS;

// 知識庫目錄由殼層在啟動時整理好寫成檔案：有哪些知識庫、各有哪些頁面（大的知識庫只列分類）。
// 模型一開始就看得到，常常可以跳過搜尋直接讀對的頁面。
function readCatalog(): string {
  if (!env.DESKA_KB_CATALOG_FILE) return '';
  try {
    return readFileSync(env.DESKA_KB_CATALOG_FILE, 'utf8').trim();
  } catch {
    return '';
  }
}
const catalog = readCatalog();
const MS_PER_MINUTE = 60_000;
const TOKENS_PER_STEP_BUDGET = 60_000;
const maxTurnMinutes = positiveInt(env.DESKA_MAX_TURN_MINUTES) ?? 30;
const maxSteps = positiveInt(env.DESKA_MAX_STEPS) ?? 60;

const subagentsEnabled = env.DESKA_SUBAGENTS === '1';

// 系統提示照現在的架構分成四段：知識庫是什麼、怎麼查、怎麼答、其他工具。每一件事只在一個地方講，
// 工具自己的說明只講那個工具做什麼，不重複這裡的流程（兩邊各講一套時，模型會收到互相矛盾的「第一步」）。
// 工具回傳的文字裡寫的是不帶前綴的名稱（SearchWiki、ReadWiki），這裡也用同樣的寫法，只在開頭交代一次對應關係。
const KB_PROMPT = [
  '## 知識庫',
  '使用者掛載了一個或多個知識庫。每個知識庫有一個代號，是某個人把一批文件整理成的頁面；不同知識庫由不同人整理，內容可能互相補充，也可能有出入。使用者自己記的筆記也收在其中的知識庫裡。',
  '- 頁面：整理過的重點，代號是「分類/名稱」。',
  '- 原始來源：頁面根據的原文（raw/ 開頭），比頁面細。每一頁都會列出它的來源。',
  catalog
    ? '- 最下面的「知識庫清單」列出每個知識庫有哪些頁面，每一行只有標題和一句摘要，沒有內文。它讓你知道大概有什麼；答案在不在、在哪一頁，要搜尋內文才知道。標題看起來最像的那一頁，常常只講概念，具體的做法、路徑、數值寫在別頁或別的知識庫。'
    : '- 有哪些知識庫用 GetWikiInfo 看。',
  '',
  '## 怎麼查',
  '知識庫的工具名稱以 wiki__ 開頭。下面和工具回傳的文字裡寫的 SearchWiki、ReadWiki 等，指的就是 wiki__SearchWiki、wiki__ReadWiki。',
  subagentsEnabled
    ? '問題和工作內容有關時，先分辨是哪一種。探索型的問題（整體架構、有哪些模組、某個流程從頭到尾、這包東西在做什麼、比較幾個模組或幾個知識庫）答案散在很多頁：不要自己一頁一頁讀，改照下面「探索型問題交給 subagent」做。其他問題（某個做法、檔案、數值、設定）照這個順序自己查，查完才回答：'
    : '問題和工作內容有關時，照這個順序查，查完才回答：',
  '1. 搜尋：用 SearchWiki，不填 kb（一次搜尋全部知識庫），terms 填問題裡的 2 到 4 個關鍵詞：名稱、縮寫、參數、數值；同一件事的中文和英文說法各放一個詞。它比對的是頁面內文。知道確切寫法（函式名、位址、錯誤碼）時改用 GrepWiki。',
  '2. 讀頁面：用 ReadWiki，一次把該讀的都讀了：搜尋結果裡「命中」那一句和問題有關的頁面（不論標題像不像、在哪個知識庫），加上清單裡標題明顯相關的頁面。不同知識庫的頁面寫成「知識庫代號:分類/名稱」可以放在同一次呼叫。',
  '3. 需要更細：頁面寫得不夠細時用 FetchRaw 讀它列出的來源；需要看圖時用 FetchImage。',
  '4. 還缺東西：讀完之後，問題問的具體內容（哪個檔案、哪個數值、哪個步驟）還是沒有看到，就換一個說法再搜尋一次，並讀其他知識庫命中的頁面。只給得出概念性的回答時，代表還沒找到，不是找完了。',
  '想知道某個知識庫或分類裡有哪些頁面時用 GetWikiInfo（填 kb，可以再填 category）。',
  '不用查的情況：閒聊、問你剛才回答的內容、請你改寫或翻譯對話裡已經有的文字。',
  '',
  '## 怎麼答',
  '- 只根據查到的內容回答，每一項事實的句尾標出來源（知識庫代號與頁面代號）。',
  '- 照上面查過還是沒有的部分，明說「知識庫裡沒有」，並說你查了什麼；不要用常識補上看起來合理的內容。',
  '- 查到的頁面對同一件事說法不一致時（例如兩個知識庫寫的數值不同），不要自己挑一個：把每一種說法都列出來，各自標明出自哪個知識庫的哪一頁，並告訴使用者這裡有出入、需要向知識庫的擁有者確認。',
  '- 用繁體中文回答，使用 Markdown。',
].join('\n');

// 知識庫以外的工具各自是做什麼的。沒有寫清楚用途時，模型會拿它們去做不相干的事（例如到 workspace 找使用者貼的圖片）。
const OTHER_TOOLS_PROMPT = [
  '## 圖與成品',
  '- 回答裡順帶用一張小圖說明流程或時序：直接寫 mermaid 程式碼區塊。',
  '- 使用者明確要一張圖（架構圖、流程圖、時序圖、位元圖），或要一份可以打開看、轉給別人的成品（報告、簡報、速查表、檢查清單）：用最下面「可用的 Skill」裡適合的那一個（有列出的話）。順序是先把資料查好，再用 load_skill 讀那個 skill 的說明，照說明用 write_file 寫出成品。沒有讀 skill 就不要寫 .html 檔。',
  '',
  '## 檔案工具',
  'workspace 是這場對話自己的資料夾。read_file、list_dir 只用在三種情況：工具回傳說內容太長、全文已經存成檔案；使用者附了很長的文字檔（訊息裡會寫存在哪裡）；讀 skill 附帶的說明檔。',
  '使用者貼的圖片直接附在訊息裡，你看得到，不在 workspace，不要用檔案工具去找。',
].join('\n');

const BASE_PROMPT = ['你是 Deska，在使用者電腦上待命的助理，替使用者從他掛載的知識庫裡找答案。', KB_PROMPT, OTHER_TOOLS_PROMPT].join('\n\n');

// 工具輸出超過這個長度時，骨幹會把全文存成檔案、只給模型開頭，模型要再用 read_file 分段讀回來。
// 骨幹的預設是 8000 字元，但 wiki MCP 一次最多會回 30000 字元（它自己有上限），常常超過，
// 模型就得多花一兩輪去讀檔。這裡把門檻調到放得下 wiki 的輸出；上下文比較小的模型則依比例縮小，
// 單一筆輸出最多佔上下文的三成。
const WIKI_MAX_OUTPUT_CHARS = 32_000;
const MIN_INLINE_CHARS = 8_000;
const CHARS_PER_TOKEN = 3;
const INLINE_SHARE_OF_CONTEXT = 0.3;
const maxInlineToolOutputChars = Math.max(
  MIN_INLINE_CHARS,
  Math.min(WIKI_MAX_OUTPUT_CHARS, Math.floor(maxContextTokens * CHARS_PER_TOKEN * INLINE_SHARE_OF_CONTEXT)),
);

const customPrompt = (env.DESKA_CUSTOM_PROMPT ?? '').trim();

// subagent 只負責查知識庫：給它知識庫的工具，加上讀檔（查詢結果太長被存成檔案時要讀回來）。
// 不給寫檔和 skill：拿得到的話，它會自己去做一份成品，而那是主對話的事。
const subagentTool = (name: string) => name.startsWith('wiki__') || name === 'read_file';
const SUBAGENT_PROMPT = [
  '你負責替主對話查知識庫，把查到的內容整理成摘要交回去。只做交辦的這一件事。',
  '知識庫的工具名稱以 wiki__ 開頭（SearchWiki 就是 wiki__SearchWiki）。先用 SearchWiki 搜尋關鍵詞（不填 kb，比對的是頁面內文），再用 ReadWiki 讀「命中」那一句相關的頁面（不同知識庫的頁面寫成「知識庫代號:分類/名稱」）；頁面不夠細時用 FetchRaw 看它列出的來源。不要只看標題挑頁面。',
  '回報裡每一項事實後面都標出來源頁面（知識庫代號與頁面代號）。知識庫裡沒有的要明說沒有，不要自己補。頁面之間說法不一致時，每一種說法都要列出來並標明出處，不要只挑一個。',
].join('\n');
// 探索用的 subagent：把一塊讀完，交回固定格式的摘要。格式固定，主對話才好把幾份摘要組成答案，也不會收到整段原文。
const EXPLORE_PROMPT = [
  '你負責替主對話把知識庫裡的一塊內容讀完，交回摘要。只讀交辦的這一塊。',
  '知識庫的工具名稱以 wiki__ 開頭（ReadWiki 就是 wiki__ReadWiki）。用 ReadWiki 從交辦的頁面開始讀（一次可以填好幾頁），順著頁面裡的連結把這一塊讀完；交辦的頁面不夠時用 SearchWiki 搜尋內文找相關的頁面；頁面不夠細時用 FetchRaw 看它列出的來源。',
  '回報的「結論」照這幾項寫，每一項都標出來源頁面（知識庫代號與頁面代號），不要貼整段原文。只交回文字摘要，不要做圖或檔案：',
  '1. 用途：這一塊在做什麼。',
  '2. 對外提供：重要的函式、介面、暫存器或設定。',
  '3. 依賴：它用到哪些其他模組或頁面。',
  '4. 流程：主要的執行順序（有的話）。',
  '5. 沒找到的：交辦要找、但知識庫裡沒有的內容。不要自己補。',
].join('\n');
// 判斷依據是「知不知道答案在哪裡」，不是要讀幾頁：開始查之前本來就不知道會讀幾頁。
// 探索型的問題先交辦再回答，主對話只留結論，不留原文。
const DELEGATE_RULES = [
  '## 探索型問題交給 subagent',
  '你讀進來的每一頁都會留在這段對話裡，之後每一步都要重送：讀得越多，後面越慢，也越容易忘記前面的內容。subagent 替你把一塊內容讀完，只交回摘要。探索型的問題照這三步做：',
  '1. 弄清楚有哪幾塊：看最下面的知識庫清單（或用 GetWikiInfo），最多再讀一頁概觀。這一步不要讀其他頁面。',
  '2. 每一塊用 delegate 交辦一個 subagent（type 填 explore），在同一步裡一起送出，它們會同時進行。goal 寫這一塊要弄清楚什麼；context 寫知識庫代號、從哪幾頁開始讀、使用者原本的問題。',
  '3. 用收回來的摘要回答。不要再回頭自己讀那些頁面；摘要不夠的地方，再交辦一次或只讀那一頁。',
  '一個問題只要讀一兩頁就能回答時，不算探索型，自己查。',
].join('\n');
// 模型沒有照上面做、自己一直讀的時候，程式在讀到這麼多頁之後提醒一次。
const NUDGE_AFTER_PAGES = 6;

// wiki MCP 由 Deska 內附的 llm-wiki 提供。沒設定路徑時不掛，服務仍可啟動（純聊天）。
const wikiServer = env.DESKA_WIKI_MCP
  ? {
    wiki: {
      command: process.execPath,
      args: [env.DESKA_WIKI_MCP, ...(env.DESKA_WIKI_CONFIG ? ['--config', env.DESKA_WIKI_CONFIG] : [])],
      // 使用者指定「這場對話只查這幾個知識庫」時，把範圍補進每一次呼叫（見 tools/scope.ts）。
      transformInput: withScope,
    },
  }
  : {};

// skill：針對特定工作的操作說明（標準的 SKILL.md 資料夾）。殼層帶入要掃描的資料夾（Deska 隨附的、使用者自己放的）與停用的名稱。
// 模型只看得到啟用中 skill 的一行描述，要用時再讀全文；使用者也可以在訊息開頭打「/名稱」指定。
function stringList(raw: string | undefined, name: string): string[] {
  if (!raw || !raw.trim()) return [];
  const list = JSON.parse(raw) as unknown;
  if (!Array.isArray(list) || list.some((item) => typeof item !== 'string')) throw new Error(`${name} 必須是字串陣列`);
  return list as string[];
}
const skillsDirs = stringList(env.DESKA_SKILLS_DIRS, 'DESKA_SKILLS_DIRS');
const skillsDisabled = stringList(env.DESKA_SKILLS_OFF, 'DESKA_SKILLS_OFF');

// 使用者在設定頁加入的 MCP 伺服器。見 tools/exttools.ts。
const externalTools = parseExternalTools(env.DESKA_EXTERNAL_TOOLS);

export default defineConfig({
  // 連線方式見 tools/modelclient.ts：每個請求用新連線，超過時限沒回應就放棄並重試。
  model: createDeskaModel(env),

  // 清單放在這份提示的最後面：前面的守則比較短，不會被長清單擠到看不見。（骨幹之後還會接上執行環境與 skill 清單。）
  systemPrompt: [
    BASE_PROMPT,
    subagentsEnabled ? DELEGATE_RULES : '',
    customPrompt ? `## 使用者的額外指示\n${customPrompt}` : '',
    catalog ? `# 知識庫清單\n\n每個知識庫底下，一行是一頁：「頁面代號：標題 — 摘要」。這裡沒有內文。\n\n${catalog}` : '',
  ].filter(Boolean).join('\n\n'),

  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions',
  skillsDirs,
  skillsDisabled,

  // 讀檔工具用在：使用者附了很長的文字檔、某一筆查詢結果超過上面的門檻、讀 skill 附帶的說明檔。
  // 寫檔用 Deska 自己的版本（tools/artifact.ts）：只能寫在這場對話自己的資料夾，用來交出成品（一頁 HTML）。
  // 不提供執行指令：指令不受資料夾限制，所以需要跑腳本的 skill 在 Deska 不能用。
  builtinTools: ['read_file', 'list_dir'],
  tools: [createWriteFileTool()],
  mcpServers: { ...wikiServer, ...externalServers(externalTools) },
  // 提問範圍：關掉的 MCP（或關掉知識庫時的 wiki 工具）這場對話整組不提供。
  toolFilter: createToolFilter(externalTools),
  sessionPrompt: createSessionPrompt(externalTools),
  // 預設關閉。設定頁打開後，模型可以把「要讀很多頁」的查詢交給 subagent，只收回摘要，主對話的上下文不會被塞滿。
  subagents: subagentsEnabled
    ? { enabled: true, maxParallel: 3, maxPerTurn: 6,
      // 什麼時候交辦已經寫在上面的「探索型問題交給 subagent」，不再附骨幹那份通用說明。
      guide: false,
      // subagent 的時間與用量自己算，不佔主對話的上限。主對話的模型重試由殼層做，但殼層看不到 subagent，所以它自己重試。
      separateBudget: true, modelRetries: 2, types: {
      explore: { description: '探索用：把知識庫裡的一塊內容讀完，交回固定格式的摘要（用途、對外提供、依賴、流程）。問整體架構、模組、流程時用這個。', systemPrompt: EXPLORE_PROMPT, toolFilter: subagentTool },
      general: { description: '其他查詢：查知識庫並交回摘要。', systemPrompt: SUBAGENT_PROMPT, toolFilter: subagentTool },
    } }
    : { enabled: false },

  // wiki MCP 是唯讀的，不需要每次詢問。MCP 是使用者自己加入的，一樣不逐次詢問。
  // write_file 只能寫在這場對話自己的資料夾，也不逐次詢問。
  approval: { mode: 'ask', allow: ['wiki__*', 'write_file', ...externalTools.map((tool) => `${tool.id}__*`)] },

  // 用量上限跟著步數走，避免步數還沒到就先被用量擋下。
  // modelRetries 設 0：模型沒回應時由殼層接續重試（看得到第幾次），兩層都重試會讓等待時間相乘。
  limits: { maxOutputTokens, maxSteps, maxTurnMs: maxTurnMinutes * MS_PER_MINUTE, maxTurnTokens: maxSteps * TOKENS_PER_STEP_BUDGET, modelRetries: 0 },
  context: {
    maxContextTokens, maxInlineToolOutputChars, sendImages: env.DESKA_SEND_IMAGES !== '0',
    ...(subagentsEnabled ? { delegateNudge: {
      tool: 'wiki__ReadWiki', countField: 'pages', threshold: NUDGE_AFTER_PAGES, delegateTool: 'delegate',
      text: '[提醒] 這一輪你已經自己讀了 {count} 頁，這些內容會一直留在對話裡。還有要讀的，請用 delegate（type 填 explore）交辦出去，只收回摘要。',
    } } : {}),
  },

  server: { corsOrigins: env.DESKA_CORS_ORIGINS ? env.DESKA_CORS_ORIGINS.split(',') : [] },
});
