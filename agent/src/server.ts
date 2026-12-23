import { randomBytes, timingSafeEqual } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import type { AddressInfo } from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Hono, cors, serve, streamSSE } from '#deps';
import type { Agent } from './core/agent.ts';
import { isPersisted } from './core/events.ts';
import type { ApprovalDecision, StreamEvent } from './core/events.ts';
import { mediaTypeForFile, parseImageInputs } from './core/images.ts';
import type { ImageInput } from './core/images.ts';
import { NothingToResumeError, SessionRunningError } from './core/runner.ts';
import type { SessionRunner } from './core/runner.ts';
import { applySlashSkill } from './core/skills.ts';
import { parseScope, writeScope } from '../tools/scope.ts';

// 這個 server 能讓呼叫者執行指令，所以只接受本機連線。要給其他機器用，請在前面加一層自己的驗證與代理。
const LOOPBACK_HOST = '127.0.0.1';
const SSE_HEARTBEAT_MS = 15_000;
const TOKEN_BYTES = 24;
const BEARER_PREFIX = 'Bearer ';
const TEST_PAGE = join(dirname(fileURLToPath(import.meta.url)), '..', 'public', 'index.html');

const MAX_FILES_PER_MESSAGE = 10;
const MAX_FILE_CHARS = 2_000_000;
const ATTACHMENTS_DIR = 'attachments';
const UNSAFE_FILE_NAME_CHARS = /[^\p{L}\p{N}._-]/gu;
const IMAGE_ONLY_TITLE = '（圖片）';

const HTTP_BAD_REQUEST = 400;
const HTTP_UNAUTHORIZED = 401;
const HTTP_NOT_FOUND = 404;
const HTTP_CONFLICT = 409;
const HTTP_CREATED = 201;
const HTTP_ACCEPTED = 202;

export type RunningServer = { url: string; token: string; close: () => Promise<void> };

function sameToken(given: string, expected: string): boolean {
  const a = Buffer.from(given);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

function errorBody(code: string, message: string) {
  return { error: { code, message } };
}

async function readJson(request: Request): Promise<Record<string, unknown> | null> {
  try {
    const body = await request.json();
    return body !== null && typeof body === 'object' ? (body as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

type TextFile = { name: string; text: string };
type UserInput = { text: string; images: ImageInput[]; files: TextFile[] };

function parseFiles(value: unknown): TextFile[] | string {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) return 'files 必須是陣列';
  if (value.length > MAX_FILES_PER_MESSAGE) return `一則訊息最多 ${MAX_FILES_PER_MESSAGE} 個附件`;
  const files: TextFile[] = [];
  for (const [index, item] of value.entries()) {
    const name = (item as TextFile | null)?.name;
    const text = (item as TextFile | null)?.text;
    if (typeof name !== 'string' || !name.trim() || typeof text !== 'string') return `第 ${index + 1} 個附件要有 name 與 text（文字內容）`;
    if (text.length > MAX_FILE_CHARS) return `附件 ${name} 超過 ${MAX_FILE_CHARS} 字元`;
    // 不管在哪個作業系統執行，兩種路徑分隔符號都要去掉，只留檔名。
    files.push({ name: name.trim().split(/[\\/]/).pop() || `file-${index + 1}`, text });
  }
  return files;
}

// 文字與圖片至少要有一樣。回傳字串代表不合格的原因。
function parseUserInput(body: Record<string, unknown> | null, textField: string): UserInput | string {
  const text = typeof body?.[textField] === 'string' ? (body[textField] as string).trim() : '';
  const images = parseImageInputs(body?.images);
  if (typeof images === 'string') return images;
  const files = parseFiles(body?.files);
  if (typeof files === 'string') return files;
  if (!text && images.length === 0 && files.length === 0) return `請在 ${textField} 欄位提供內容，或附上 images、files`;
  return { text, images, files };
}

// 小的附件直接放進訊息；大的存到 workspace 讓模型用 read_file 分段讀。沒有 read_file 時只能附上開頭。
function withAttachments(agent: Agent, runner: SessionRunner, input: UserInput): string {
  const limit = agent.config.context.maxInlineToolOutputChars;
  const canRead = agent.registry.get('read_file') !== undefined;
  const blocks: string[] = [];
  for (const [index, file] of input.files.entries()) {
    if (file.text.length <= limit) {
      blocks.push(`<attachment name="${file.name}">\n${file.text}\n</attachment>`);
    } else if (canRead) {
      const safeName = `${index + 1}-${file.name.replace(UNSAFE_FILE_NAME_CHARS, '_')}`;
      const dir = join(runner.store.workspaceDir, ATTACHMENTS_DIR);
      mkdirSync(dir, { recursive: true });
      writeFileSync(join(dir, safeName), file.text);
      blocks.push(`[附件 ${file.name} 共 ${file.text.length} 字元，已存到 workspace 的 ${ATTACHMENTS_DIR}/${safeName}，用 read_file 搭配 offset 分段讀取]`);
    } else {
      blocks.push(`<attachment name="${file.name}" truncated="只附上開頭 ${limit} 字元，全文共 ${file.text.length} 字元">\n${file.text.slice(0, limit)}\n</attachment>`);
    }
  }
  // 以「/skill 名稱」開頭的訊息：把那個 skill 的說明附上（見 skills.ts）。
  const text = applySlashSkill(input.text, agent.skills, runner.store.workspaceDir);
  return [text, ...blocks].filter(Boolean).join('\n\n');
}

// 請求有帶 scope（知識庫代號的陣列）時，記下這場對話之後只查哪幾個知識庫；空陣列代表查全部。沒帶就維持原樣。
function applyScope(runner: SessionRunner, body: Record<string, unknown> | null): void {
  const scope = parseScope(body?.scope);
  if (scope !== null) writeScope(runner.store.dir, scope);
}

export function createApp(agent: Agent, token: string): Hono {
  const app = new Hono();

  if (agent.config.server.corsOrigins.length > 0) {
    app.use('*', cors({ origin: agent.config.server.corsOrigins }));
  }

  app.get('/', (c) => c.html(readFileSync(TEST_PAGE, 'utf8')));

  // EventSource 不能自訂 header，所以事件流也接受用 ?token= 帶 token。
  const requireToken = async (c: any, next: () => Promise<void>) => {
    const header = c.req.header('authorization') ?? '';
    const given = header.startsWith(BEARER_PREFIX) ? header.slice(BEARER_PREFIX.length) : c.req.query('token') ?? '';
    if (!sameToken(given, token)) return c.json(errorBody('unauthorized', 'token 不正確或未提供'), HTTP_UNAUTHORIZED);
    await next();
  };
  app.use('/sessions', requireToken);
  app.use('/sessions/*', requireToken);

  const withSession = (id: string): SessionRunner | null => agent.getSession(id);
  const notFound = (id: string) => errorBody('session_not_found', `找不到 session ${id}`);

  app.get('/sessions', (c) => c.json({ sessions: agent.listSessions() }));

  app.post('/sessions', async (c) => {
    const body = await readJson(c.req.raw);
    const input = parseUserInput(body, 'message');
    if (typeof input === 'string') return c.json(errorBody('invalid_request', input), HTTP_BAD_REQUEST);
    const runner = agent.createSession(input.text || input.files[0]?.name || IMAGE_ONLY_TITLE);
    applyScope(runner, body);
    runner.sendMessage(withAttachments(agent, runner, input), input.images);
    return c.json(runner.describe(), HTTP_CREATED);
  });

  app.get('/sessions/:id', (c) => {
    const runner = withSession(c.req.param('id'));
    return runner ? c.json(runner.describe()) : c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
  });

  app.get('/sessions/:id/events', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const after = Number(c.req.query('after') ?? c.req.header('last-event-id') ?? 0);
    if (!Number.isInteger(after) || after < 0) {
      return c.json(errorBody('invalid_request', 'after 必須是非負整數'), HTTP_BAD_REQUEST);
    }

    return streamSSE(c, async (stream) => {
      let chain: Promise<void> = Promise.resolve();
      const enqueue = (message: { event: string; data: string; id?: string }) => {
        chain = chain.then(() => stream.writeSSE(message)).catch(() => {});
      };
      const forward = (event: StreamEvent) => enqueue({
        event: event.type,
        data: JSON.stringify(event),
        ...(isPersisted(event) ? { id: String(event.seq) } : {}),
      });
      const unsubscribe = runner.subscribe(forward, after);
      const heartbeat = setInterval(() => enqueue({ event: 'ping', data: '' }), SSE_HEARTBEAT_MS);
      await new Promise<void>((resolve) => stream.onAbort(resolve));
      clearInterval(heartbeat);
      unsubscribe();
    });
  });

  // 一次取回已記錄的事件，給「打開一段既有對話」用。即時更新仍然走上面的事件流。
  app.get('/sessions/:id/history', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const after = Number(c.req.query('after') ?? 0);
    if (!Number.isInteger(after) || after < 0) {
      return c.json(errorBody('invalid_request', 'after 必須是非負整數'), HTTP_BAD_REQUEST);
    }
    return c.json({ session: runner.describe(), events: runner.store.eventsAfter(after) });
  });

  // 給介面顯示使用者附的圖片與工具回傳的圖片。檔名來自事件裡的 images[].file。
  app.get('/sessions/:id/images/:file', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const file = c.req.param('file');
    const target = runner.store.imagePath(file);
    const mediaType = mediaTypeForFile(file);
    if (!target || !mediaType) return c.json(errorBody('image_not_found', `找不到圖片 ${file}`), HTTP_NOT_FOUND);
    return c.body(readFileSync(target), 200, { 'Content-Type': mediaType, 'Cache-Control': 'private, max-age=86400' });
  });

  app.get('/sessions/:id/subagents/:subagentId/events', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const after = Number(c.req.query('after') ?? 0);
    if (!Number.isInteger(after) || after < 0) {
      return c.json(errorBody('invalid_request', 'after 必須是非負整數'), HTTP_BAD_REQUEST);
    }
    const events = runner.subagentEvents(c.req.param('subagentId'), after);
    if (!events) return c.json(errorBody('subagent_not_found', `找不到 subagent ${c.req.param('subagentId')}`), HTTP_NOT_FOUND);
    return c.json({ events });
  });

  app.post('/sessions/:id/messages', async (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const body = await readJson(c.req.raw);
    const input = parseUserInput(body, 'text');
    if (typeof input === 'string') return c.json(errorBody('invalid_request', input), HTTP_BAD_REQUEST);
    try {
      if (runner.status === 'running' || runner.status === 'waiting_approval') throw new SessionRunningError(runner.id);
      applyScope(runner, body);
      runner.sendMessage(withAttachments(agent, runner, input), input.images);
    } catch (err) {
      if (err instanceof SessionRunningError) return c.json(errorBody('session_running', err.message), HTTP_CONFLICT);
      throw err;
    }
    return c.json(runner.describe(), HTTP_ACCEPTED);
  });

  app.post('/sessions/:id/approvals/:callId', async (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    const body = await readJson(c.req.raw);
    const decision = body?.decision;
    if (decision !== 'allow' && decision !== 'deny') {
      return c.json(errorBody('invalid_request', 'decision 必須是 allow 或 deny'), HTTP_BAD_REQUEST);
    }
    if (!runner.approve(c.req.param('callId'), decision as ApprovalDecision)) {
      return c.json(errorBody('approval_not_pending', '這個工具呼叫目前沒有在等待核准'), HTTP_NOT_FOUND);
    }
    return c.json({ ok: true });
  });

  app.post('/sessions/:id/interrupt', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    return c.json({ interrupted: runner.interrupt() });
  });

  app.post('/sessions/:id/resume', (c) => {
    const runner = withSession(c.req.param('id'));
    if (!runner) return c.json(notFound(c.req.param('id')), HTTP_NOT_FOUND);
    try {
      runner.resume();
    } catch (err) {
      if (err instanceof SessionRunningError) return c.json(errorBody('session_running', err.message), HTTP_CONFLICT);
      if (err instanceof NothingToResumeError) return c.json(errorBody('nothing_to_resume', err.message), HTTP_CONFLICT);
      throw err;
    }
    return c.json(runner.describe(), HTTP_ACCEPTED);
  });

  return app;
}

export async function startServer(agent: Agent, options: { port: number; token?: string }): Promise<RunningServer> {
  const token = options.token || randomBytes(TOKEN_BYTES).toString('hex');
  const app = createApp(agent, token);
  const server = await new Promise<ReturnType<typeof serve>>((resolve, reject) => {
    const created = serve({ fetch: app.fetch, port: options.port, hostname: LOOPBACK_HOST }, () => resolve(created));
    created.once('error', reject);
  });
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://${LOOPBACK_HOST}:${port}`,
    token,
    close: () => new Promise((resolve) => {
      (server as unknown as { closeAllConnections?: () => void }).closeAllConnections?.();
      server.close(() => resolve());
    }),
  };
}
