// 「這場對話只查哪幾個知識庫」。範圍記在 session 資料夾的 scope.json，由殼層在送出問題時帶進來（見 src/server.ts）。
// 每次呼叫 wiki 工具前，把範圍補進參數的 _scope 欄位；wiki MCP 依它把範圍外的知識庫當作不存在。
// 這個欄位不在工具的參數定義裡，模型看不到也改不了，所以範圍不是靠提示詞要求模型遵守。
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

const SCOPE_FILE = 'scope.json';

/** 請求裡的 scope：字串陣列。不是陣列回傳 null（代表這次請求沒有要改範圍）。 */
export function parseScope(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  return [...new Set(value.filter((item): item is string => typeof item === 'string').map((item) => item.trim()).filter(Boolean))];
}

/** 空的清單代表查全部：不留檔案。 */
export function writeScope(sessionDir: string, names: string[]): void {
  const file = join(sessionDir, SCOPE_FILE);
  if (names.length === 0) rmSync(file, { force: true });
  else writeFileSync(file, JSON.stringify({ knowledgeBases: names }));
}

function readFile(file: string): string[] {
  if (!existsSync(file)) return [];
  // 檔案壞掉時不能默默變成「查全部」：那會查到使用者排除的知識庫。讓工具呼叫失敗，問題才看得到。
  const names = (JSON.parse(readFileSync(file, 'utf8')) as { knowledgeBases?: unknown }).knowledgeBases;
  if (!Array.isArray(names)) throw new Error(`${file} 的格式不對，無法確定這場對話要查哪些知識庫`);
  return names.map(String);
}

/** subagent 的資料夾在主對話的 subagents/<id> 底下，範圍跟著主對話。 */
export function readScope(sessionDir: string): string[] {
  const own = readFile(join(sessionDir, SCOPE_FILE));
  return own.length > 0 ? own : readFile(join(dirname(dirname(sessionDir)), SCOPE_FILE));
}

export function withScope(_tool: string, input: unknown, context: { sessionDir: string }): unknown {
  const names = readScope(context.sessionDir);
  const args = { ...(input !== null && typeof input === 'object' ? (input as Record<string, unknown>) : {}) };
  delete args._scope;
  return names.length > 0 ? { ...args, _scope: names } : args;
}
