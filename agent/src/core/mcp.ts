import { createMCPClient, StdioMCPTransport } from '#deps';
import type { McpServerConfig } from './config.ts';
import { extensionFor, withImages } from './images.ts';
import type { ImageInput } from './images.ts';
import type { AgentTool, ToolRegistry } from './tools/registry.ts';

const NAME_SEPARATOR = '__';

export type McpConnection = {
  failures: { server: string; message: string }[];
  close: () => Promise<void>;
};

function transportFor(server: McpServerConfig): unknown {
  if ('command' in server) {
    return new StdioMCPTransport({ command: server.command, args: server.args, env: server.env, cwd: server.cwd });
  }
  return { type: server.type ?? 'http', url: server.url, headers: server.headers };
}

type McpPart = { type?: string; text?: string; data?: string; mimeType?: string };

function partsOfResult(result: unknown): { text: string; images: ImageInput[]; isError: boolean } {
  const content = (result as { content?: unknown })?.content;
  if (!Array.isArray(content)) return { text: JSON.stringify(result, null, 2), images: [], isError: false };
  const images: ImageInput[] = [];
  const text = content
    .map((part: McpPart) => {
      if (part.type === 'text') return part.text ?? '';
      if (part.type === 'image' && typeof part.data === 'string' && extensionFor(part.mimeType ?? '')) {
        images.push({ mediaType: part.mimeType as string, data: part.data });
        return `[圖片 ${images.length}]`;
      }
      return `[${part.type ?? '未知'} 內容，未顯示]`;
    })
    .join('\n');
  return { text, images, isError: (result as { isError?: boolean }).isError === true };
}

/** 連線失敗時把底層的原因也帶出來（例如憑證不被信任、找不到主機）：只寫「fetch failed」沒有人看得懂。 */
function explain(err: unknown): string {
  const parts: string[] = [];
  for (let current = err as { message?: string; code?: string; cause?: unknown } | undefined; current && parts.length < 4; current = current.cause as typeof current) {
    const text = [current.code, current.message].filter(Boolean).join('：');
    if (text && !parts.includes(text)) parts.push(text);
  }
  return parts.join(' ← ') || String(err);
}

type Connected = { client: { close: () => Promise<void> }; tools: Record<string, any> };

async function connect(server: McpServerConfig): Promise<Connected> {
  let client: Connected['client'] | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gaveUp = false;
  const work = (async () => {
    const created = await createMCPClient({ transport: transportFor(server) as any });
    client = created;
    // 已經超過時限才連上：沒有人會用它了，關掉。
    if (gaveUp) void created.close().catch(() => {});
    return { client: created, tools: (await created.tools()) as Record<string, any> };
  })();
  if (!server.connectTimeoutMs) return work;
  const limit = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      gaveUp = true;
      if (client) void client.close().catch(() => {});
      reject(new Error(`等了 ${Math.round(server.connectTimeoutMs! / 1000)} 秒沒有回應`));
    }, server.connectTimeoutMs);
  });
  work.catch(() => {});   // 超過時限之後才失敗的，不要變成沒人接的錯誤
  try {
    return await Promise.race([work, limit]);
  } finally {
    clearTimeout(timer);
  }
}

// 單一 MCP server 連不上不該讓整個 agent 起不來，所以失敗會被收集起來回報，其餘 server 照常註冊。
// 各個 server 同時連線（慢的不拖住快的），但工具照設定裡的順序註冊。
export async function connectMcpServers(
  servers: Record<string, McpServerConfig>,
  registry: ToolRegistry,
): Promise<McpConnection> {
  const clients: { close: () => Promise<void> }[] = [];
  const failures: McpConnection['failures'] = [];
  const entries = Object.entries(servers);
  const settled = await Promise.allSettled(entries.map(([, server]) => connect(server)));

  for (const [index, [serverName, server]] of entries.entries()) {
    const outcome = settled[index]!;
    if (outcome.status === 'rejected') {
      failures.push({ server: serverName, message: explain(outcome.reason) });
      continue;
    }
    try {
      const { client, tools } = outcome.value;
      clients.push(client);
      for (const [toolName, remote] of Object.entries(tools)) {
        const definition: AgentTool = {
          name: `${serverName}${NAME_SEPARATOR}${toolName}`,
          description: remote.description ?? '',
          inputSchema: remote.inputSchema,
          risk: 'write',
          async execute(input, ctx) {
            const sent = server.transformInput ? server.transformInput(toolName, input, { sessionDir: ctx.sessionDir }) : input;
            const result = await remote.execute(sent, { toolCallId: ctx.callId, messages: [], abortSignal: ctx.signal });
            const { text, images, isError } = partsOfResult(result);
            if (isError) throw new Error(text);
            return images.length > 0 ? withImages(text, images) : text;
          },
        };
        registry.register(definition);
      }
    } catch (err) {
      failures.push({ server: serverName, message: (err as Error).message });
    }
  }

  return {
    failures,
    async close() {
      await Promise.allSettled(clients.map((client) => client.close()));
    },
  };
}
