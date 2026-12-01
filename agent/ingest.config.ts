// Deska 入庫服務的設定：把一份來源整理成 wiki 頁面。由殼層在每次入庫時啟動，設定都用環境變數帶入。
// 和問答服務是不同的行程，所以入庫再久也不會佔用問答。
import { defineConfig } from './src/core/config.ts';
import { createKbTools } from './tools/kbtools.ts';

const env = process.env;
const apiKey = env.AGENT_API_KEY ?? '';
const apiKeyHeader = env.AGENT_API_KEY_HEADER ?? '';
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
  '你負責維護一個 LLM Wiki 知識庫，照 wiki-maintain skill 的規則工作。開始前先用 load_skill 載入 wiki-maintain。',
  '這裡沒有終端機，和 skill 的說明有三點不同：',
  '1. 所有 kb 指令都用 kb 工具執行，args 填 kb 後面的部分。知識庫位置已經固定，不要加 --kb。',
  '2. 新增或修改頁面用 write_page（一次寫整個檔案），讀頁面用 read_page，列出頁面用 list_pages。',
  '3. 你沒有辦法開 subagent，也不需要：你收到的任務已經指定你是作者或檢查者，只做那個角色的事。',
  '只寫來源裡有的內容。kb 的輸出會告訴你下一步，照輸出的「下一步」做。',
].join('\n');

export default defineConfig({
  model: {
    baseURL: env.AGENT_BASE_URL ?? '',
    modelId: env.AGENT_MODEL ?? '',
    ...(apiKeyHeader ? { headers: { [apiKeyHeader]: apiKey } } : { apiKey }),
  },
  systemPrompt: SYSTEM_PROMPT,
  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions-ingest',
  skillsDirs: env.DESKA_SKILLS_DIR ? [env.DESKA_SKILLS_DIR] : [],
  // read_file 只用來分段讀回過長的工具輸出（例如很長的來源內容）。不提供寫檔與執行指令。
  builtinTools: ['read_file'],
  tools: createKbTools({ workspace, node: process.execPath, kbCli }),
  subagents: { enabled: false },
  // 沒有人在旁邊核准；工具本身已經把能做的事限制在這一次入庫的工作區內。
  approval: { mode: 'never', allow: [] },
  limits: {
    maxOutputTokens, maxSteps: INGEST_MAX_STEPS, maxTurnMs: INGEST_MAX_MINUTES * MS_PER_MINUTE,
    maxTurnTokens: INGEST_MAX_STEPS * TOKENS_PER_STEP_BUDGET,
  },
  context: { maxContextTokens, sendImages: env.DESKA_SEND_IMAGES !== '0' },
});
