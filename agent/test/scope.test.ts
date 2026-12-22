import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import type { EventOf } from '../src/core/events.ts';
import { startServer } from '../src/server.ts';
import { parseScope, readScope, withScope, writeScope } from '../tools/scope.ts';
import { createHarness } from './helpers/harness.ts';

const ECHO_MCP = join(dirname(fileURLToPath(import.meta.url)), 'fixtures', 'echo-mcp.mjs');
const TOKEN = 'scope-test-token';

test('範圍：讀寫、空清單代表全部、subagent 跟著主對話、模型自己填的 _scope 會被拿掉', () => {
  const dir = mkdtempSync(join(tmpdir(), 'scope-'));
  try {
    assert.equal(parseScope(undefined), null);
    assert.equal(parseScope('a'), null);
    assert.deepEqual(parseScope([' a ', 'a', 3, '', 'b']), ['a', 'b']);

    assert.deepEqual(readScope(dir), []);
    assert.deepEqual(withScope('SearchWiki', { terms: ['x'], _scope: ['偷加的'] }, { sessionDir: dir }), { terms: ['x'] });

    writeScope(dir, ['kb-a', 'kb-b']);
    assert.deepEqual(readScope(dir), ['kb-a', 'kb-b']);
    assert.deepEqual(withScope('SearchWiki', { terms: ['x'], _scope: ['偷加的'] }, { sessionDir: dir }), { terms: ['x'], _scope: ['kb-a', 'kb-b'] });

    const child = join(dir, 'subagents', 'sub-1');
    mkdirSync(child, { recursive: true });
    assert.deepEqual(readScope(child), ['kb-a', 'kb-b']);

    writeScope(dir, []);
    assert.deepEqual(readScope(dir), []);

    // 檔案壞掉時要失敗，不能默默變成查全部
    writeFileSync(join(dir, 'scope.json'), '{"knowledgeBases": "kb-a"}');
    assert.throws(() => readScope(dir), /格式不對/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('範圍：請求帶的 scope 會送到 MCP 工具；追問不帶就沿用，帶空陣列回到全部', async () => {
  const call = { toolCalls: [{ name: 'wiki__args', arguments: { kb: 'x' } }] };
  const h = await createHarness([call, { text: '一' }, call, { text: '二' }, call, { text: '三' }], {
    mcpServers: { wiki: { command: process.execPath, args: [ECHO_MCP], transformInput: withScope } },
    approval: { allow: ['wiki__*'] },
  });
  const server = await startServer(h.agent, { port: 0, token: TOKEN });
  const post = (path: string, body: unknown) => fetch(`${server.url}${path}`, {
    method: 'POST', body: JSON.stringify(body),
    headers: { authorization: `Bearer ${TOKEN}`, 'content-type': 'application/json' },
  });
  try {
    const { id } = await (await post('/sessions', { message: '問', scope: ['kb-a'] })).json() as { id: string };
    const runner = h.agent.getSession(id)!;
    const outputs = () => runner.store.events.filter((e) => e.type === 'tool.result').map((e) => JSON.parse((e as EventOf<'tool.result'>).output));
    await runner.whenSettled();
    assert.deepEqual(outputs()[0], { kb: 'x', _scope: ['kb-a'] });

    await post(`/sessions/${id}/messages`, { text: '追問' });
    await runner.whenSettled();
    assert.deepEqual(outputs()[1], { kb: 'x', _scope: ['kb-a'] });

    await post(`/sessions/${id}/messages`, { text: '改回全部', scope: [] });
    await runner.whenSettled();
    assert.deepEqual(outputs()[2], { kb: 'x' });

    // 模型看到的工具定義裡沒有 _scope
    assert.equal(JSON.stringify(h.fake.requests[0].body.tools).includes('_scope'), false);
  } finally {
    await server.close();
    await h.cleanup();
  }
});
