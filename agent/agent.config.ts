// Deska 問答服務的設定。所有值都由 Deska 殼層在啟動這個服務時用環境變數帶入，
// 使用者不會直接編輯這個檔案；要改行為請改殼層的設定頁。
import { defineConfig } from './src/core/config.ts';

const env = process.env;
const apiKey = env.AGENT_API_KEY ?? '';
const apiKeyHeader = env.AGENT_API_KEY_HEADER ?? '';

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

// 已掛載的知識庫由殼層在啟動時查好帶進來，模型就不用每個問題都先花一次呼叫去查。
const kbSummary = (env.DESKA_KB_SUMMARY ?? '').trim();
const MS_PER_MINUTE = 60_000;
const TOKENS_PER_STEP_BUDGET = 60_000;
const maxTurnMinutes = positiveInt(env.DESKA_MAX_TURN_MINUTES) ?? 30;
const maxSteps = positiveInt(env.DESKA_MAX_STEPS) ?? 60;

const BASE_PROMPT = [
  '你是 Deska，一個在使用者電腦上待命的知識庫助理。',
  kbSummary
    ? `目前掛載的知識庫（代號：名稱）：\n${kbSummary}\n回答前先查知識庫：直接用 wiki__SearchWiki 找頁面（不需要先呼叫 wiki__GetWikiInfo），用 wiki__ReadWiki 讀內容；要看某個知識庫的頁面目錄才用 wiki__GetWikiInfo；內容不足時用 wiki__FetchRaw 看原始來源，需要看圖時用 wiki__FetchImage。`
    : '回答前先用 wiki 工具查知識庫：先用 wiki__GetWikiInfo 看有哪些知識庫，再用 wiki__SearchWiki 找頁面，用 wiki__ReadWiki 讀內容；內容不足時用 wiki__FetchRaw 看原始來源，需要看圖時用 wiki__FetchImage。',
  '回答要根據查到的內容，並在句尾標出來源頁面（知識庫代號與頁面代號）。知識庫沒有的資訊要明說「知識庫裡沒有」，不要自己編。',
  '用繁體中文回答，使用 Markdown。流程或時序適合用圖表達時，用 mermaid 程式碼區塊。',
].join('\n');

const customPrompt = (env.DESKA_CUSTOM_PROMPT ?? '').trim();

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
  model: {
    baseURL: env.AGENT_BASE_URL ?? '',
    modelId: env.AGENT_MODEL ?? '',
    ...(apiKeyHeader ? { headers: { [apiKeyHeader]: apiKey } } : { apiKey }),
  },

  systemPrompt: customPrompt ? `${BASE_PROMPT}\n\n## 使用者的額外指示\n${customPrompt}` : BASE_PROMPT,

  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions',
  skillsDirs: [],

  // 問答只需要讀取：讀檔工具用來分段讀過長的附件與工具輸出。不提供寫檔與執行指令。
  builtinTools: ['read_file', 'list_dir'],
  mcpServers: wikiServer,
  subagents: { enabled: false },

  // wiki MCP 是唯讀的，不需要每次詢問。
  approval: { mode: 'ask', allow: ['wiki__*'] },

  // 用量上限跟著步數走，避免步數還沒到就先被用量擋下。
  limits: { maxOutputTokens, maxSteps, maxTurnMs: maxTurnMinutes * MS_PER_MINUTE, maxTurnTokens: maxSteps * TOKENS_PER_STEP_BUDGET },
  context: { maxContextTokens, sendImages: env.DESKA_SEND_IMAGES !== '0' },

  server: { corsOrigins: env.DESKA_CORS_ORIGINS ? env.DESKA_CORS_ORIGINS.split(',') : [] },
});
