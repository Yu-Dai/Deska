// Deska 問答服務的設定。所有值都由 Deska 殼層在啟動這個服務時用環境變數帶入，
// 使用者不會直接編輯這個檔案；要改行為請改殼層的設定頁。
import { readFileSync } from 'node:fs';
import { defineConfig } from './src/core/config.ts';
import { createDeskaModel } from './tools/modelclient.ts';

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

const BASE_PROMPT = [
  '你是 Deska，一個在使用者電腦上待命的知識庫助理。',
  catalog
    ? [
      '回答前先查知識庫。最下面的「知識庫目錄」列出目前掛載的知識庫與頁面，每一行是「頁面代號：標題 — 摘要」。',
      '- 目錄裡看得到相關的頁面：直接用 wiki__ReadWiki 讀，kb 填知識庫代號，pages 填頁面代號，不需要先搜尋。',
      '- 目錄裡沒有相關的頁面，或那個知識庫只列出分類：用 wiki__SearchWiki 搜尋；要看某個分類有哪些頁面用 wiki__GetWikiInfo（填 kb 與 category）。',
      '- 頁面內容不足時用 wiki__FetchRaw 看原始來源，需要看圖時用 wiki__FetchImage。',
      '- wiki__SearchWiki 不填 kb 就是一次搜尋全部知識庫，不用一個一個分開查。kb 只能填一個代號（不能填好幾個）：要查不只一個知識庫時就不要填。',
      '不需要呼叫不帶參數的 wiki__GetWikiInfo，有哪些知識庫目錄已經列了。',
    ].join('\n')
    : '回答前先用 wiki 工具查知識庫：先用 wiki__GetWikiInfo 看有哪些知識庫，再用 wiki__SearchWiki 找頁面（不填 kb 就是一次搜尋全部知識庫），用 wiki__ReadWiki 讀內容；內容不足時用 wiki__FetchRaw 看原始來源，需要看圖時用 wiki__FetchImage。',
  '回答要根據查到的內容，並在句尾標出來源頁面（知識庫代號與頁面代號）。知識庫沒有的資訊要明說「知識庫裡沒有」，不要自己編。',
  '用繁體中文回答，使用 Markdown。流程或時序適合用圖表達時，用 mermaid 程式碼區塊。',
].join('\n');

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

const subagentsEnabled = env.DESKA_SUBAGENTS === '1';
const SUBAGENT_PROMPT = [
  '你負責替主對話查知識庫，把查到的內容整理成摘要交回去。只做交辦的這一件事。',
  '用 wiki__ReadWiki 讀頁面（kb 填知識庫代號，pages 填頁面代號），找不到再用 wiki__SearchWiki；頁面內容不足時用 wiki__FetchRaw 看原始來源。',
  '回報裡每一項事實後面都標出來源頁面（知識庫代號與頁面代號）。知識庫裡沒有的要明說沒有，不要自己補。',
].join('\n');
// 什麼時候該交辦寫得很具體：模型自己判斷時容易派太多，或一兩頁的小問題也派出去。
const DELEGATE_RULES = [
  '## 什麼時候交辦給 subagent',
  '- 要讀超過 5 頁，或要看好幾段原始來源（wiki__FetchRaw）才能回答：把「讀哪些頁面、要找什麼」交辦出去，只收回摘要。',
  '- 要比對兩個以上的知識庫：每個知識庫交辦一個，同時進行。',
  '- 一兩頁就能回答的問題自己查，不要交辦。',
  '交辦時 goal 寫清楚要回答的問題，context 寫上知識庫代號與要讀的頁面代號，expectedOutput 要求每一項事實都標出來源頁面。',
].join('\n');

// wiki MCP 由 Deska 內附的 llm-wiki 提供。沒設定路徑時不掛，服務仍可啟動（純聊天）。
const wikiServer = env.DESKA_WIKI_MCP
  ? {
    wiki: {
      command: process.execPath,
      args: [env.DESKA_WIKI_MCP, ...(env.DESKA_WIKI_CONFIG ? ['--config', env.DESKA_WIKI_CONFIG] : [])],
    },
  }
  : {};

export default defineConfig({
  // 連線方式見 tools/modelclient.ts：每個請求用新連線，超過時限沒回應就放棄並重試。
  model: createDeskaModel(env),

  // 目錄放在最後面：前面的守則比較短，不會被長目錄擠到看不見。
  systemPrompt: [
    BASE_PROMPT,
    subagentsEnabled ? DELEGATE_RULES : '',
    customPrompt ? `## 使用者的額外指示\n${customPrompt}` : '',
    catalog ? `# 知識庫目錄\n\n${catalog}` : '',
  ].filter(Boolean).join('\n\n'),

  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions',
  skillsDirs: [],

  // 問答只需要讀取：讀檔工具只在兩種情況用得到：使用者附了很長的文字檔，或某一筆查詢結果超過上面的門檻。
  // 不提供寫檔與執行指令。
  builtinTools: ['read_file', 'list_dir'],
  mcpServers: wikiServer,
  // 預設關閉。設定頁打開後，模型可以把「要讀很多頁」的查詢交給 subagent，只收回摘要，主對話的上下文不會被塞滿。
  subagents: subagentsEnabled
    ? { enabled: true, maxParallel: 3, maxPerTurn: 6, types: { general: { description: '查知識庫並交回摘要。可以使用所有 wiki 工具。', systemPrompt: SUBAGENT_PROMPT } } }
    : { enabled: false },

  // wiki MCP 是唯讀的，不需要每次詢問。
  approval: { mode: 'ask', allow: ['wiki__*'] },

  // 用量上限跟著步數走，避免步數還沒到就先被用量擋下。
  // modelRetries 設 0：模型沒回應時由殼層接續重試（看得到第幾次），兩層都重試會讓等待時間相乘。
  limits: { maxOutputTokens, maxSteps, maxTurnMs: maxTurnMinutes * MS_PER_MINUTE, maxTurnTokens: maxSteps * TOKENS_PER_STEP_BUDGET, modelRetries: 0 },
  context: { maxContextTokens, maxInlineToolOutputChars, sendImages: env.DESKA_SEND_IMAGES !== '0' },

  server: { corsOrigins: env.DESKA_CORS_ORIGINS ? env.DESKA_CORS_ORIGINS.split(',') : [] },
});
