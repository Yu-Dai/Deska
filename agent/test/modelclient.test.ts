import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { test } from 'node:test';
import { createModelFetch } from '../tools/modelclient.ts';

type Behaviour = 'ok' | 'never' | 'stall';

async function startServer(behaviour: (index: number) => Behaviour) {
  const sockets = new Set<string>();
  let count = 0;
  const server = createServer((req, res) => {
    sockets.add(`${req.socket.remoteAddress}:${req.socket.remotePort}`);
    const mode = behaviour(count);
    count += 1;
    let body = '';
    req.on('data', (part) => { body += part; });
    req.on('end', () => {
      if (mode === 'never') return; // 收到請求但永遠不回應
      res.writeHead(200, { 'content-type': 'text/event-stream', 'x-echo': req.headers['api-key'] ?? '' });
      res.write(`data: ${body}\n\n`);
      if (mode === 'stall') return; // 回到一半就停住
      res.end('data: [DONE]\n\n');
    });
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://127.0.0.1:${port}/v1/chat/completions`, sockets,
    close: () => new Promise<void>((resolve) => { server.closeAllConnections(); server.close(() => resolve()); }),
  };
}

test('正常請求：送出標頭與內容，串流讀得到，而且每次都用新連線', async () => {
  const server = await startServer(() => 'ok');
  const logs: string[] = [];
  const modelFetch = createModelFetch({ idleTimeoutMs: 2_000, log: (line) => logs.push(line) });
  try {
    for (const text of ['一', '二', '三']) {
      const response = await modelFetch(server.url, { method: 'POST', headers: { 'api-key': 'k1', 'content-type': 'application/json' }, body: JSON.stringify({ text }) });
      assert.equal(response.status, 200);
      assert.equal(response.headers.get('x-echo'), 'k1');
      assert.equal(await response.text(), `data: {"text":"${text}"}\n\ndata: [DONE]\n\n`);
    }
    assert.equal(server.sockets.size, 3, '三個請求要用三條不同的連線，不重複使用閒置連線');
    assert.equal(logs.filter((line) => line.includes('開始回應')).length, 3);
    assert.equal(logs.filter((line) => line.includes('完成')).length, 3);
  } finally {
    await server.close();
  }
});

test('端點完全不回應：在時限內放棄，而不是一直等', async () => {
  const server = await startServer(() => 'never');
  const logs: string[] = [];
  const modelFetch = createModelFetch({ idleTimeoutMs: 300, log: (line) => logs.push(line) });
  const startedAt = Date.now();
  try {
    await assert.rejects(() => modelFetch(server.url, { method: 'POST', body: '{}' }), (err: any) => {
      // 形式要和內建 fetch 的連線失敗相同（SDK 才會重試），原因放在 cause
      assert.ok(err instanceof TypeError && err.message === 'fetch failed');
      assert.match(err.cause.message, /沒有回應（送出請求後沒有任何回應）/);
      assert.notEqual(err.name, 'TimeoutError');
      return true;
    });
    assert.ok(Date.now() - startedAt < 2_000, '應該在時限附近就放棄');
    assert.ok(logs.some((line) => line.includes('沒有回應')));
  } finally {
    await server.close();
  }
});

test('回應到一半停住：讀取串流時會收到錯誤', async () => {
  const server = await startServer(() => 'stall');
  const modelFetch = createModelFetch({ idleTimeoutMs: 300, log: () => {} });
  try {
    const response = await modelFetch(server.url, { method: 'POST', body: '{"a":1}' });
    assert.equal(response.status, 200);
    await assert.rejects(() => response.text());
  } finally {
    await server.close();
  }
});

test('中斷訊號會立刻取消請求', async () => {
  const server = await startServer(() => 'never');
  const modelFetch = createModelFetch({ idleTimeoutMs: 10_000, log: () => {} });
  const controller = new AbortController();
  try {
    const pending = modelFetch(server.url, { method: 'POST', body: '{}', signal: controller.signal });
    setTimeout(() => controller.abort(), 100);
    await assert.rejects(() => pending);
  } finally {
    await server.close();
  }
});

test('有設定額外欄位（思考程度）時加進請求內容，其他內容不變', async () => {
  const server = await startServer(() => 'ok');
  const modelFetch = createModelFetch({ idleTimeoutMs: 2_000, log: () => {}, extraBody: { reasoning_effort: 'low' } });
  try {
    const response = await modelFetch(server.url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text: '中文內容' }) });
    assert.equal(await response.text(), 'data: {"text":"中文內容","reasoning_effort":"low"}\n\ndata: [DONE]\n\n');
  } finally {
    await server.close();
  }
});
