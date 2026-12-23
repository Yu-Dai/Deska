// Deska 入庫服務的設定：把一份來源整理成 wiki 頁面。由殼層在每次入庫時啟動，設定都用環境變數帶入。
// 和問答服務是不同的行程，所以入庫再久也不會佔用問答。
import { defineConfig } from './src/core/config.ts';
import { createKbTools } from './tools/kbtools.ts';
import { createDeskaModel } from './tools/modelclient.ts';

const env = process.env;
const workspace = env.DESKA_INGEST_WORKSPACE ?? '';
const kbCli = env.DESKA_KB_CLI ?? '';
if (!workspace || !kbCli) throw new Error('入庫服務需要 DESKA_INGEST_WORKSPACE 與 DESKA_KB_CLI');

const DEFAULT_MAX_CONTEXT_TOKENS = 60_000;
const CONTEXT_SAFETY_RATIO = 0.75;
const MS_PER_MINUTE = 60_000;
const TOKENS_PER_STEP_BUDGET = 60_000;
// 入庫的步驟比問答多（讀來源、寫多頁、修到通過驗證），上限給得比問答寬。
const INGEST_MAX_STEPS = 80;
const INGEST_MAX_MINUTES = 45;
const KB_MAX_OUTPUT_CHARS = 60_000;

function positiveInt(value: string | undefined): number | null {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

const contextLength = positiveInt(env.DESKA_CONTEXT_LENGTH);
const maxOutputTokens = positiveInt(env.DESKA_MAX_OUTPUT_TOKENS);
const maxContextTokens = contextLength
  ? Math.max(1_000, Math.floor(contextLength * CONTEXT_SAFETY_RATIO) - (maxOutputTokens ?? 0))
  : DEFAULT_MAX_CONTEXT_TOKENS;

const SYSTEM_PROMPT = [
  '你負責維護一個 LLM Wiki 知識庫。每次的任務會說明要做哪一件事，只做那一件。需要的資料通常已經附在任務裡，不用再讀一次。',
  '工具：',
  '- kb：執行 kb 指令，args 填 kb 後面的部分。知識庫位置已經固定，不要加 --kb，也不需要先執行 kb --help。',
  '- read_page、write_page、list_pages：讀、寫（一次寫整個檔案）、列出頁面。路徑從知識庫根目錄寫起：wiki/<分類>/<名稱>.md。',
  '規則：只動 wiki/ 裡的頁面（index.md、log.md、raw/ 由 kb 指令維護，不用你改）；刪除頁面只在任務要求時才做；只寫來源裡有的內容，不確定的不要寫。',
  'kb 的輸出會告訴你下一步或怎麼修正，照著做。任務裡另外交代的事（例如「沒有通過就直接結束回報」「不要執行某個指令」）和 kb 的輸出不一樣時，以任務為準。',
].join('\n');

export default defineConfig({
  // 連線方式見 tools/modelclient.ts：每個請求用新連線，超過時限沒回應就放棄並重試。
  model: createDeskaModel(env),
  systemPrompt: SYSTEM_PROMPT,
  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions-ingest',
  // 不讓模型自己載入技能：頁面範本、SCHEMA.md、來源內容都已經由 kb ingest start 的輸出與殼層放進任務裡（見 shell/deska/briefs.py）。
  skillsDirs: [],
  // 不提供骨幹內建的檔案工具。它們以「這段對話自己的暫存資料夾」為基準，系統提示也會寫出那個資料夾的路徑，
  // 模型會以為知識庫在那裡而去讀一個空資料夾。知識庫的檔案一律透過上面的自訂工具存取。
  builtinTools: false,
  tools: createKbTools({
    workspace, node: process.execPath, kbCli,
    // 只有整合工作區上的那個服務會拿到這兩項：交回整包的分工表、總檢查時刪除重複的頁面。
    plan: env.DESKA_PLAN_FILE && env.DESKA_PLAN_SOURCES ? { file: env.DESKA_PLAN_FILE, sourcesFile: env.DESKA_PLAN_SOURCES } : undefined,
    allowDelete: env.DESKA_ALLOW_DELETE === '1',
  }),
  subagents: { enabled: false },
  // 沒有人在旁邊核准；工具本身已經把能做的事限制在這一次入庫的工作區內。
  approval: { mode: 'never', allow: [] },
  limits: {
    maxOutputTokens, maxSteps: INGEST_MAX_STEPS, maxTurnMs: INGEST_MAX_MINUTES * MS_PER_MINUTE,
    maxTurnTokens: INGEST_MAX_STEPS * TOKENS_PER_STEP_BUDGET,
    // 模型沒回應時不在這一層重試：由殼層接續重試並顯示在畫面上，兩層都重試會讓等待時間相乘。
    modelRetries: 0,
  },
  // kb 的輸出本身有長度上限（來源一段最多 300 行），所以直接給模型，不截斷成「請另外讀檔」。
  // 寫好的頁面不用每一步都整頁重送：成功寫入後，較早的 write_page 內容在之後的請求裡改成一行說明（最近兩次保留，方便接著修改）。
  context: {
    maxContextTokens, maxInlineToolOutputChars: KB_MAX_OUTPUT_CHARS, sendImages: env.DESKA_SEND_IMAGES !== '0',
    elideToolInputs: { write_page: ['content'] },
  },
});
