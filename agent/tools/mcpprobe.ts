// 設定頁的「測試連線」：連到一個 MCP 伺服器，列出它提供的工具。
// 用法：node tools/mcpprobe.ts，從標準輸入讀 { url, type, headers }，把結果印成一行 JSON。
// 和問答服務用同一個連線程式，所以這裡連得上，實際使用時就連得上。
import { createMCPClient } from '#deps';

const TIMEOUT_MS = 15_000;

async function readInput(): Promise<{ url: string; type?: string; headers?: Record<string, string> }> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(chunk as Buffer);
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

/** 連線失敗時把底層的原因也帶出來（例如憑證不被信任、找不到主機），只寫「fetch failed」沒有人看得懂。 */
function explain(err: unknown): string {
  const parts: string[] = [];
  for (let current = err as { message?: string; code?: string; cause?: unknown } | undefined; current && parts.length < 4; current = current.cause as typeof current) {
    const text = [current.code, current.message].filter(Boolean).join('：');
    if (text && !parts.includes(text)) parts.push(text);
  }
  return parts.join(' ← ') || String(err);
}

async function main(): Promise<void> {
  const input = await readInput();
  const timer = setTimeout(() => {
    console.log(JSON.stringify({ ok: false, message: `等了 ${TIMEOUT_MS / 1000} 秒沒有回應` }));
    process.exit(0);
  }, TIMEOUT_MS);
  try {
    const client = await createMCPClient({ transport: { type: input.type === 'sse' ? 'sse' : 'http', url: input.url, headers: input.headers } as any });
    const tools = (await client.tools()) as Record<string, { description?: string }>;
    clearTimeout(timer);
    console.log(JSON.stringify({ ok: true, tools: Object.entries(tools).map(([name, tool]) => ({ name, description: tool.description ?? '' })) }));
    await client.close().catch(() => {});
  } catch (err) {
    clearTimeout(timer);
    console.log(JSON.stringify({ ok: false, message: explain(err) }));
  }
  process.exit(0);
}

main();
