// 「這場對話要查哪些地方」。範圍記在 session 資料夾的 scope.json，由殼層在送出問題時帶進來（見 src/server.ts）。
// 請求裡的範圍是一串文字：知識庫代號，加上兩種記號——
//   !kb          這場對話不查知識庫（只用 MCP）
//   !tool:<代號>  這場對話不用這個 MCP
// 空的清單代表全部都查、MCP 全部可用。
//
// 知識庫的範圍：每次呼叫 wiki 工具前補進參數的 _scope 欄位，wiki MCP 依它把範圍外的知識庫當作不存在。
// 這個欄位不在工具的參數定義裡，模型看不到也改不了，所以範圍不是靠提示詞要求模型遵守。
// 關掉的 MCP（以及不查知識庫時的 wiki 工具）則是整組不提供給模型，見 tools/exttools.ts。
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';

const SCOPE_FILE = 'scope.json';
export const NO_KB_MARK = '!kb';
export const TOOL_OFF_PREFIX = '!tool:';

export type SessionScope = { knowledgeBases: string[]; noKnowledgeBases: boolean; toolsOff: string[] };
const EVERYTHING: SessionScope = { knowledgeBases: [], noKnowledgeBases: false, toolsOff: [] };

/** 請求裡的 scope：字串陣列。不是陣列回傳 null（代表這次請求沒有要改範圍）。 */
export function parseScope(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  return [...new Set(value.filter((item): item is string => typeof item === 'string').map((item) => item.trim()).filter(Boolean))];
}

export function splitScope(entries: string[]): SessionScope {
  const noKnowledgeBases = entries.includes(NO_KB_MARK);
  return {
    // 不查知識庫時，勾了哪幾個知識庫沒有意義，不留。
    knowledgeBases: noKnowledgeBases ? [] : entries.filter((item) => !item.startsWith('!')),
    noKnowledgeBases,
    toolsOff: entries.filter((item) => item.startsWith(TOOL_OFF_PREFIX)).map((item) => item.slice(TOOL_OFF_PREFIX.length)).filter(Boolean),
  };
}

/** 空的清單代表全部：不留檔案。 */
export function writeScope(sessionDir: string, entries: string[]): void {
  const file = join(sessionDir, SCOPE_FILE);
  const scope = splitScope(entries);
  if (scope.knowledgeBases.length === 0 && !scope.noKnowledgeBases && scope.toolsOff.length === 0) rmSync(file, { force: true });
  else writeFileSync(file, JSON.stringify(scope));
}

function readFile(file: string): SessionScope | null {
  if (!existsSync(file)) return null;
  // 檔案壞掉時不能默默變成「查全部」：那會查到使用者排除的知識庫。讓工具呼叫失敗，問題才看得到。
  const raw = JSON.parse(readFileSync(file, 'utf8')) as { knowledgeBases?: unknown; noKnowledgeBases?: unknown; toolsOff?: unknown };
  if (!Array.isArray(raw.knowledgeBases)) throw new Error(`${file} 的格式不對，無法確定這場對話要查哪些知識庫`);
  return {
    knowledgeBases: raw.knowledgeBases.map(String),
    noKnowledgeBases: raw.noKnowledgeBases === true,
    toolsOff: Array.isArray(raw.toolsOff) ? raw.toolsOff.map(String) : [],
  };
}

/** subagent 的資料夾在主對話的 subagents/<id> 底下。 */
export function isSubagentDir(sessionDir: string): boolean {
  return basename(dirname(sessionDir)) === 'subagents';
}

/** 這場對話的範圍。subagent 的範圍跟著主對話。 */
export function readSessionScope(sessionDir: string): SessionScope {
  return readFile(join(sessionDir, SCOPE_FILE)) ?? readFile(join(dirname(dirname(sessionDir)), SCOPE_FILE)) ?? EVERYTHING;
}

/** 這場對話只查哪幾個知識庫。空的代表全部。 */
export function readScope(sessionDir: string): string[] {
  return readSessionScope(sessionDir).knowledgeBases;
}

export function withScope(_tool: string, input: unknown, context: { sessionDir: string }): unknown {
  const names = readScope(context.sessionDir);
  const args = { ...(input !== null && typeof input === 'object' ? (input as Record<string, unknown>) : {}) };
  delete args._scope;
  return names.length > 0 ? { ...args, _scope: names } : args;
}
