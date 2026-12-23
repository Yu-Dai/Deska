// MCP：使用者在設定頁加入的伺服器（例如公司的 Jira 查詢）。
// 清單由殼層在啟動服務時用環境變數 DESKA_EXTERNAL_TOOLS 帶入（JSON，含金鑰，所以不寫成檔案）。
// 每場對話可以在提問範圍裡關掉其中幾個，或關掉知識庫只用 MCP：關掉的那一組工具這場對話完全不提供給模型。
import type { McpServerConfig, SessionPrompt, ToolFilter } from '../src/core/config.ts';
import { isSubagentDir, readSessionScope } from './scope.ts';

export type ExternalTool = { id: string; title: string; url: string; type: 'http' | 'sse'; headers: Record<string, string>; purpose: string };

// 連線與取得工具清單最多等這麼久。連不上的伺服器不能拖住整個服務的啟動。
const CONNECT_TIMEOUT_MS = 15_000;
const WIKI_SERVER = 'wiki';
const ID_PATTERN = /^[A-Za-z0-9-]{1,24}$/;

/** 讀環境變數裡的清單。格式不對就報錯讓服務起不來：默默略過的話，使用者只會覺得「加了卻沒作用」。 */
export function parseExternalTools(raw: string | undefined): ExternalTool[] {
  if (!raw || !raw.trim()) return [];
  const list = JSON.parse(raw) as unknown;
  if (!Array.isArray(list)) throw new Error('DESKA_EXTERNAL_TOOLS 必須是陣列');
  return list.map((item, index) => {
    const entry = item as Partial<ExternalTool>;
    if (typeof entry.id !== 'string' || !ID_PATTERN.test(entry.id) || entry.id === WIKI_SERVER) throw new Error(`第 ${index + 1} 個 MCP 的代號不合法：${JSON.stringify(entry.id)}`);
    if (typeof entry.url !== 'string' || !/^https?:\/\//i.test(entry.url)) throw new Error(`MCP ${entry.id} 的網址不合法`);
    return {
      id: entry.id, url: entry.url, type: entry.type === 'sse' ? 'sse' : 'http',
      title: typeof entry.title === 'string' && entry.title.trim() ? entry.title.trim() : entry.id,
      headers: entry.headers && typeof entry.headers === 'object' ? Object.fromEntries(Object.entries(entry.headers).map(([key, value]) => [key, String(value)])) : {},
      purpose: typeof entry.purpose === 'string' ? entry.purpose.trim() : '',
    };
  });
}

export function externalServers(tools: ExternalTool[]): Record<string, McpServerConfig> {
  return Object.fromEntries(tools.map((tool) => [tool.id, { url: tool.url, type: tool.type, headers: tool.headers, connectTimeoutMs: CONNECT_TIMEOUT_MS }]));
}

const serverOf = (toolName: string) => (toolName.includes('__') ? toolName.slice(0, toolName.indexOf('__')) : '');

/** 這場對話看得到哪些工具。 */
export function createToolFilter(tools: ExternalTool[]): ToolFilter {
  const ids = new Set(tools.map((tool) => tool.id));
  return (toolName, { sessionDir }) => {
    const server = serverOf(toolName);
    if (server === WIKI_SERVER) return !readSessionScope(sessionDir).noKnowledgeBases;
    if (!ids.has(server)) return true;
    // MCP 只給主對話用：subagent 是用來讀知識庫的。
    if (isSubagentDir(sessionDir)) return false;
    return !readSessionScope(sessionDir).toolsOff.includes(server);
  };
}

/** 附在系統提示最後面：這場對話有哪些 MCP、知識庫有沒有被關掉。 */
export function createSessionPrompt(tools: ExternalTool[]): SessionPrompt {
  return ({ sessionDir, toolNames }) => {
    if (isSubagentDir(sessionDir)) return '';
    const servers = new Set(toolNames.map(serverOf));
    const usable = tools.filter((tool) => servers.has(tool.id));
    const parts: string[] = [];
    if (usable.length > 0) {
      parts.push([
        '## MCP',
        '除了知識庫，這場對話還可以查下面這些外部系統（MCP，工具名稱以「代號__」開頭）。問題和它的用途有關就用，和知識庫一起查，兩邊的結果一起回答；不必先查完知識庫才用。',
        ...usable.map((tool) => `- ${tool.id}（${tool.title}）${tool.purpose ? `：${tool.purpose}` : ''}`),
        '用 MCP 查到的內容，在句尾註明是從哪個 MCP 查到的（寫它的名稱），不要寫成知識庫的頁面。',
        'MCP 回傳的網址（例如議題或文件的連結）要原樣寫成 [文字](網址) 帶進回答，一個字都不能改，也不能省略：使用者要靠它點過去看原文。',
        'MCP 沒有查到時明說沒有查到，不要自己編。',
      ].join('\n'));
    }
    if (!servers.has(WIKI_SERVER) && readSessionScope(sessionDir).noKnowledgeBases) {
      parts.push('## 這場對話不查知識庫\n使用者關掉了這場對話的知識庫：wiki 工具不能用，前面「知識庫」「怎麼查」兩段和最下面的「知識庫清單」都不適用，不要引用清單裡的頁面。只用上面的 MCP 回答。');
    }
    return parts.join('\n\n');
  };
}
