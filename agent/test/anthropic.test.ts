import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { test } from 'node:test';
import { streamText } from '#deps';
import type { LanguageModel } from '#deps';
import { createDeskaModel } from '../tools/modelclient.ts';

type Seen = { path: string; headers: Record<string, unknown>; body: any };

function sse(events: Array<Record<string, unknown>>): string {
  return events.map((event) => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join('');
}

const REPLY = sse([
  { type: 'message_start', message: { id: 'msg_1', type: 'message', role: 'assistant', model: 'm', content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 5, output_tokens: 0 } } },
  { type: 'content_block_start', index: 0, content_block: { type: 'text', text: '' } },
  { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: '你好' } },
  { type: 'content_block_stop', index: 0 },
  { type: 'message_delta', delta: { stop_reason: 'end_turn', stop_sequence: null }, usage: { output_tokens: 2 } },
  { type: 'message_stop' },
]);

async function startServer(seen: Seen[]) {
  const server = createServer((req, res) => {
    let body = '';
    req.on('data', (part) => { body += part; });
    req.on('end', () => {
      seen.push({ path: req.url ?? '', headers: req.headers, body: JSON.parse(body) });
      res.writeHead(200, { 'content-type': 'text/event-stream' });
      res.end(REPLY);
    });
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  return { origin: `http://127.0.0.1:${port}`, close: () => new Promise<void>((resolve) => { server.closeAllConnections(); server.close(() => resolve()); }) };
}

async function ask(env: Record<string, string>): Promise<string> {
  const result = streamText({ model: createDeskaModel(env) as LanguageModel, system: '規則', prompt: '嗨' });
  let text = '';
  for await (const part of result.textStream) text += part;
  return text;
}

test('Anthropic 格式：打 /v1/messages、金鑰放 x-api-key、思考程度放 output_config.effort', async () => {
  const seen: Seen[] = [];
  const server = await startServer(seen);
  try {
    const text = await ask({ AGENT_API_FORMAT: 'anthropic', AGENT_BASE_URL: server.origin, AGENT_MODEL: 'claude-x', AGENT_API_KEY: 'k1', DESKA_REASONING_EFFORT: 'minimal' });
    assert.equal(text, '你好');
    assert.equal(seen.length, 1);
    assert.equal(seen[0]!.path, '/v1/messages');
    assert.equal(seen[0]!.headers['x-api-key'], 'k1');
    assert.ok(seen[0]!.headers['anthropic-version']);
    assert.equal(seen[0]!.body.model, 'claude-x');
    assert.equal(seen[0]!.body.stream, true);
    assert.deepEqual(seen[0]!.body.output_config, { effort: 'low' });
    assert.equal(seen[0]!.body.temperature, undefined, '新的模型不接受 temperature，不能帶');
    assert.ok(seen[0]!.body.max_tokens > 0);
  } finally {
    await server.close();
  }
});

test('Anthropic 格式：網址已經填到 /v1 時不重複加，自訂的金鑰 header 也會帶', async () => {
  const seen: Seen[] = [];
  const server = await startServer(seen);
  try {
    await ask({ AGENT_API_FORMAT: 'anthropic', AGENT_BASE_URL: `${server.origin}/v1/`, AGENT_MODEL: 'claude-x', AGENT_API_KEY: 'k2', AGENT_API_KEY_HEADER: 'api-key' });
    assert.equal(seen[0]!.path, '/v1/messages');
    assert.equal(seen[0]!.headers['api-key'], 'k2');
    assert.equal(seen[0]!.body.output_config, undefined);
  } finally {
    await server.close();
  }
});
