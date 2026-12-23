import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { buildMessages, estimateTokens } from '../src/core/context.ts';
import type { EventOf } from '../src/core/events.ts';
import { IMAGE_TOKEN_ESTIMATE, parseImageInputs } from '../src/core/images.ts';
import { startServer } from '../src/server.ts';
import { createHarness } from './helpers/harness.ts';

const ECHO_MCP = join(dirname(fileURLToPath(import.meta.url)), 'fixtures', 'echo-mcp.mjs');
const TINY_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';
const TOKEN = 'images-test-token';

function imageUrlsIn(body: any): string[] {
  const urls: string[] = [];
  for (const message of body.messages) {
    if (!Array.isArray(message.content)) continue;
    for (const part of message.content) if (part.type === 'image_url') urls.push(part.image_url.url);
  }
  return urls;
}

test('使用者附的圖片存成檔案，並以 image_url 送給模型', async () => {
  const h = await createHarness([{ text: '看到了' }]);
  try {
    const runner = h.agent.createSession('這是什麼');
    runner.sendMessage('這是什麼', [{ mediaType: 'image/png', data: TINY_PNG }]);
    await runner.whenSettled();

    const user = runner.store.events.find((e) => e.type === 'user.message') as EventOf<'user.message'>;
    assert.equal(user.images?.length, 1);
    assert.ok(existsSync(join(runner.store.imagesDir, user.images![0].file)));
    assert.ok(!readFileSync(join(runner.store.dir, 'events.jsonl'), 'utf8').includes(TINY_PNG), '圖片內容不應寫進事件紀錄');

    const urls = imageUrlsIn(h.fake.requests[0].body);
    assert.deepEqual(urls, [`data:image/png;base64,${TINY_PNG}`]);
    assert.match(JSON.stringify(h.fake.requests[0].body.messages), /這則訊息附了 1 張圖片，圖片就在這則訊息裡/, '要明講圖片就在訊息裡，模型才不會去 workspace 找');
  } finally {
    await h.cleanup();
  }
});

test('sendImages 為 false 時不送圖片，改用文字說明', async () => {
  const h = await createHarness([{ text: '好' }], { context: { sendImages: false } });
  try {
    const runner = h.agent.createSession('x');
    runner.sendMessage('x', [{ mediaType: 'image/png', data: TINY_PNG }]);
    await runner.whenSettled();
    const body = h.fake.requests[0].body;
    assert.deepEqual(imageUrlsIn(body), []);
    assert.match(JSON.stringify(body.messages), /1 張圖片沒有送給模型/);
  } finally {
    await h.cleanup();
  }
});

test('MCP 工具回傳的圖片接在工具結果之後交給模型', async () => {
  const h = await createHarness(
    [{ toolCalls: [{ id: 'c1', name: 'demo__picture', arguments: {} }] }, { text: '圖裡是一個點' }],
    { mcpServers: { demo: { command: process.execPath, args: [ECHO_MCP] } }, approval: { allow: ['demo__*'] } },
  );
  try {
    const runner = h.agent.createSession('x');
    runner.sendMessage('x');
    await runner.whenSettled();

    const result = runner.store.events.find((e) => e.type === 'tool.result') as EventOf<'tool.result'>;
    assert.equal(result.ok, true);
    assert.equal(result.images?.length, 1);
    assert.match(result.output, /這是圖/);

    const second = h.fake.requests[1].body;
    const roles = second.messages.map((m: any) => m.role);
    const toolAt = roles.lastIndexOf('tool');
    assert.equal(roles[toolAt + 1], 'user', '圖片要放在工具結果後面的 user 訊息');
    assert.deepEqual(imageUrlsIn(second), [`data:image/png;base64,${TINY_PNG}`]);
  } finally {
    await h.cleanup();
  }
});

test('估算 token 時圖片算固定值，不算位元組', () => {
  const big = new Uint8Array(300_000);
  const messages = buildMessages(
    [{ type: 'user.message', text: 'hi', images: [{ file: 'a.png', mediaType: 'image/png' }], seq: 1, ts: '' }],
    { trimOldToolResults: false, keepRecentToolResults: 6, loadImage: () => big },
  );
  const estimate = estimateTokens('', messages);
  assert.ok(estimate >= IMAGE_TOKEN_ESTIMATE && estimate < IMAGE_TOKEN_ESTIMATE + 200, `估計值 ${estimate}`);
});

test('parseImageInputs 擋下不支援的格式', () => {
  assert.deepEqual(parseImageInputs(undefined), []);
  assert.equal(typeof parseImageInputs([{ mediaType: 'image/bmp', data: TINY_PNG }]), 'string');
  assert.equal(typeof parseImageInputs([{ mediaType: 'image/png', data: 'data:image/png;base64,xx' }]), 'string');
  assert.equal(typeof parseImageInputs('x'), 'string');
});

test('HTTP：可以帶圖片與附件開 session，並取回圖片', async () => {
  const h = await createHarness([{ text: '收到' }], { context: { maxInlineToolOutputChars: 50 } });
  const server = await startServer(h.agent, { port: 0, token: TOKEN });
  const headers = { authorization: `Bearer ${TOKEN}`, 'content-type': 'application/json' };
  try {
    const created = await fetch(`${server.url}/sessions`, {
      method: 'POST', headers,
      body: JSON.stringify({
        message: '',
        images: [{ mediaType: 'image/png', data: TINY_PNG }],
        files: [{ name: 'small.txt', text: '短內容' }, { name: 'C:\\x\\大 檔.log', text: 'y'.repeat(200) }],
      }),
    });
    assert.equal(created.status, 201);
    const session = await created.json() as { id: string };
    const runner = h.agent.getSession(session.id)!;
    await runner.whenSettled();

    const user = runner.store.events.find((e) => e.type === 'user.message') as EventOf<'user.message'>;
    assert.match(user.text, /<attachment name="small.txt">\n短內容/);
    assert.match(user.text, /已存到 workspace 的 attachments\/2-大_檔.log/);
    assert.equal(readFileSync(join(runner.store.workspaceDir, 'attachments', '2-大_檔.log'), 'utf8').length, 200);

    const image = await fetch(`${server.url}/sessions/${session.id}/images/${user.images![0].file}?token=${TOKEN}`);
    assert.equal(image.status, 200);
    assert.equal(image.headers.get('content-type'), 'image/png');
    assert.equal(Buffer.from(await image.arrayBuffer()).toString('base64'), TINY_PNG);

    const history = await (await fetch(`${server.url}/sessions/${session.id}/history?after=1`, { headers })).json() as any;
    assert.equal(history.session.id, session.id);
    assert.equal(history.events[0].seq, 2);
    assert.equal(history.events.at(-1).type, 'turn.finished');

    const missing = await fetch(`${server.url}/sessions/${session.id}/images/..%2Fevents.jsonl?token=${TOKEN}`);
    assert.equal(missing.status, 404);

    const empty = await fetch(`${server.url}/sessions`, { method: 'POST', headers, body: JSON.stringify({ message: ' ' }) });
    assert.equal(empty.status, 400);
  } finally {
    await server.close();
    await h.cleanup();
  }
});

test('builtinTools：false 不提供內建工具，陣列只提供列出的', async () => {
  const none = await createHarness([{ text: 'ok' }], { builtinTools: false, subagents: { enabled: false } });
  try {
    assert.deepEqual(none.agent.registry.list().map((t) => t.name), []);
    const runner = none.agent.createSession('x');
    assert.ok(!none.agent.systemPromptFor(runner.store).includes('workspace'));
  } finally {
    await none.cleanup();
  }
  const some = await createHarness([{ text: 'ok' }], { builtinTools: ['read_file', 'list_dir'], subagents: { enabled: false } });
  try {
    assert.deepEqual(some.agent.registry.list().map((t) => t.name).sort(), ['list_dir', 'read_file']);
  } finally {
    await some.cleanup();
  }
  await assert.rejects(() => createHarness([], { builtinTools: ['nope'] }), /不存在的內建工具/);
});

test('limits.maxOutputTokens 會帶進模型請求', async () => {
  const h = await createHarness([{ text: 'ok' }], { limits: { modelRetries: 0, maxOutputTokens: 321 } });
  try {
    const runner = h.agent.createSession('x');
    runner.sendMessage('x');
    await runner.whenSettled();
    assert.equal(h.fake.requests[0].body.max_tokens, 321);
  } finally {
    await h.cleanup();
  }
});
