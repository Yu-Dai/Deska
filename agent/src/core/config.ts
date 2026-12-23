import { dirname, isAbsolute, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import type { LanguageModel } from '#deps';
import type { AgentTool } from './tools/registry.ts';

export type ModelConfig = {
  baseURL: string;
  modelId: string;
  apiKey?: string;
  headers?: Record<string, string>;
  includeUsage?: boolean;
};

// transformInput：每次呼叫這個 server 的工具前，可以依 session 改寫參數（例如補上模型看不到的欄位）。
// 回傳的值才是實際送出去的參數。
export type McpInputTransform = (tool: string, input: unknown, context: { sessionDir: string }) => unknown;

export type McpServerConfig = (
  | { command: string; args?: string[]; env?: Record<string, string>; cwd?: string }
  | { url: string; type?: 'http' | 'sse'; headers?: Record<string, string> }
) & {
  transformInput?: McpInputTransform;
  // 連線並取得工具清單最多等多久。沒設定就一直等（本機啟動的 server 用不到）。
  // 網路上的 server 連不上時可能卡很久，設了才不會拖住整個 agent 的啟動。
  connectTimeoutMs?: number;
};

// 每場對話可以用哪些工具：回傳 false 的工具這場對話完全看不到（不交給模型，模型呼叫了也當作不存在）。
// subagent 的 sessionDir 在主對話的 subagents/<id> 底下。
export type ToolFilter = (toolName: string, context: { sessionDir: string }) => boolean;
// 每場對話各自附在系統提示最後面的一段文字。toolNames 是這場對話實際可用的工具。
export type SessionPrompt = (context: { sessionDir: string; toolNames: string[] }) => string;

export type ApprovalPolicy = {
  mode: 'ask' | 'never';
  allow: string[];
};

export type Limits = {
  maxSteps: number;
  maxTurnMs: number;
  maxTurnTokens: number;
  modelRetries: number;
  commandTimeoutMs: number;
  // 模型單次回覆的輸出上限。null 表示不指定，由端點決定。
  maxOutputTokens: number | null;
};

export type ContextLimits = {
  maxContextTokens: number;
  keepRecentToolResults: number;
  keepRecentMessages: number;
  maxInlineToolOutputChars: number;
  // 模型不支援圖片輸入時設為 false：圖片不會送給模型，改用一行文字說明。
  sendImages: boolean;
  // 工具名稱 → 欄位名稱。這些工具呼叫成功之後，呼叫時帶的這幾個欄位（例如寫檔工具的整份內容）在之後的請求裡改成一行說明，
  // 不再每一步都重送。最近的 keepRecentToolInputs 次呼叫保留原樣，方便模型接著修改。
  elideToolInputs?: Record<string, string[]>;
  keepRecentToolInputs: number;
  // 主對話在同一輪裡用 tool 讀的數量（countField 是陣列時算它的長度，否則一次呼叫算 1）累積到 threshold，
  // 而且還沒用過 delegateTool 時，在工具結果後面附上 text（{count} 會換成目前的數量）。只提醒，不擋。
  delegateNudge?: { tool: string; countField: string; threshold: number; delegateTool: string; text: string };
};

export type SubagentType = {
  description: string;
  systemPrompt: string;
  tools?: string[];
  // 用條件挑工具（例如只給某個 MCP 伺服器的工具）：工具名稱要到連上 MCP 才知道，沒辦法先列在 tools 裡。和 tools 同時給時兩個都要符合。
  toolFilter?: (name: string) => boolean;
  model?: ModelConfig | LanguageModel;
  maxSteps?: number;
};

export type SubagentsConfig = {
  enabled: boolean;
  maxParallel: number;
  maxPerTurn: number;
  maxSteps: number;
  // true 時 subagent 的時間與 token 用量自己算，不佔主 session 這一輪的上限：
  // 主 session 的時間只算它自己在做事的時間，等 subagent 的那段不算。
  separateBudget: boolean;
  // subagent 的模型請求失敗時重試幾次。沒設定就和主 session 一樣（limits.modelRetries）。
  // 主 session 的重試交給外層（例如殼層）做的時候要另外設：外層看不到 subagent，不會替它重試。
  modelRetries?: number;
  // false 時不在主對話的系統提示附上通用的「交辦給 subagent」說明：設定檔自己的系統提示已經寫了什麼時候交辦，兩份各講一套會互相打架。
  guide?: boolean;
  types: Record<string, SubagentType>;
};

export type ServerConfig = {
  port: number;
  corsOrigins: string[];
};

export type AgentConfig = {
  model: ModelConfig | LanguageModel;
  systemPrompt?: string;
  sessionsDir?: string;
  skillsDirs?: string[];
  // 列在這裡的 skill（用名稱）完全不提供給模型。
  skillsDisabled?: string[];
  tools?: AgentTool[];
  // 內建工具（read_file、write_file、list_dir、run_command）。true 全部提供，false 全部不提供，陣列只提供列出的。
  builtinTools?: boolean | string[];
  mcpServers?: Record<string, McpServerConfig>;
  toolFilter?: ToolFilter;
  sessionPrompt?: SessionPrompt;
  approval?: Partial<ApprovalPolicy>;
  limits?: Partial<Limits>;
  context?: Partial<ContextLimits>;
  server?: Partial<ServerConfig>;
  subagents?: Partial<SubagentsConfig>;
};

export type ResolvedConfig = {
  model: ModelConfig | LanguageModel;
  systemPrompt: string;
  sessionsDir: string;
  skillsDirs: string[];
  skillsDisabled: string[];
  tools: AgentTool[];
  builtinTools: boolean | string[];
  mcpServers: Record<string, McpServerConfig>;
  toolFilter: ToolFilter | null;
  sessionPrompt: SessionPrompt | null;
  approval: ApprovalPolicy;
  limits: Limits;
  context: ContextLimits;
  server: ServerConfig;
  subagents: SubagentsConfig;
};

const DEFAULT_SYSTEM_PROMPT = '你是一個能使用工具完成任務的助理。先想清楚步驟，需要時才呼叫工具，完成後用簡短文字回報結果。';
const DEFAULT_SESSIONS_DIR = './sessions';
const DEFAULT_SKILLS_DIR = './skills';

export const DEFAULT_LIMITS: Limits = {
  maxSteps: 30,
  maxTurnMs: 15 * 60 * 1000,
  maxTurnTokens: 400_000,
  modelRetries: 2,
  commandTimeoutMs: 120_000,
  maxOutputTokens: null,
};

export const DEFAULT_CONTEXT_LIMITS: ContextLimits = {
  maxContextTokens: 60_000,
  keepRecentToolResults: 6,
  keepRecentMessages: 8,
  maxInlineToolOutputChars: 8_000,
  sendImages: true,
  keepRecentToolInputs: 2,
};

export const DEFAULT_SERVER: ServerConfig = { port: 4317, corsOrigins: [] };

export const GENERAL_SUBAGENT = 'general';

const GENERAL_SUBAGENT_TYPE: SubagentType = {
  description: '通用型。可以使用所有工具，適合需要大量閱讀、搜尋或多步驟嘗試的獨立子任務。',
  systemPrompt: '你負責完成一項被交辦的子任務。專心把這一件事做完，不要擴大範圍。',
};

export const DEFAULT_SUBAGENTS: Omit<SubagentsConfig, 'types'> = {
  enabled: true,
  maxParallel: 3,
  maxPerTurn: 10,
  maxSteps: 20,
  separateBudget: false,
};

export function defineConfig(config: AgentConfig): AgentConfig {
  return config;
}

export function resolveConfig(config: AgentConfig, baseDir: string): ResolvedConfig {
  const fromBase = (p: string) => (isAbsolute(p) ? p : resolve(baseDir, p));
  return {
    model: config.model,
    systemPrompt: config.systemPrompt ?? DEFAULT_SYSTEM_PROMPT,
    sessionsDir: fromBase(config.sessionsDir ?? DEFAULT_SESSIONS_DIR),
    skillsDirs: (config.skillsDirs ?? [DEFAULT_SKILLS_DIR]).map(fromBase),
    skillsDisabled: config.skillsDisabled ?? [],
    tools: config.tools ?? [],
    builtinTools: config.builtinTools ?? true,
    mcpServers: config.mcpServers ?? {},
    toolFilter: config.toolFilter ?? null,
    sessionPrompt: config.sessionPrompt ?? null,
    approval: { mode: config.approval?.mode ?? 'ask', allow: config.approval?.allow ?? [] },
    limits: { ...DEFAULT_LIMITS, ...config.limits },
    context: { ...DEFAULT_CONTEXT_LIMITS, ...config.context },
    server: { ...DEFAULT_SERVER, ...config.server },
    subagents: {
      ...DEFAULT_SUBAGENTS,
      ...config.subagents,
      types: { [GENERAL_SUBAGENT]: GENERAL_SUBAGENT_TYPE, ...config.subagents?.types },
    },
  };
}

export class ConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ConfigError';
  }
}

export async function loadConfig(configPath: string): Promise<ResolvedConfig> {
  const absolute = resolve(configPath);
  let loaded: { default?: AgentConfig };
  try {
    loaded = await import(pathToFileURL(absolute).href);
  } catch (err) {
    throw new ConfigError(`讀取設定檔 ${absolute} 失敗：${(err as Error).message}`);
  }
  if (!loaded.default || typeof loaded.default !== 'object') {
    throw new ConfigError(`${absolute} 必須用 export default 匯出設定物件`);
  }
  if (!loaded.default.model) throw new ConfigError(`${absolute} 缺少 model 設定`);
  return resolveConfig(loaded.default, dirname(absolute));
}
