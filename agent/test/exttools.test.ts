import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { connectMcpServers } from '../src/core/mcp.ts';
import { ToolRegistry } from '../src/core/tools/registry.ts';
import { startServer } from '../src/server.ts';
import { createSessionPrompt, createToolFilter, externalServers, parseExternalTools } from '../tools/exttools.ts';
import { readSessionScope, splitScope, withScope, writeScope } from '../tools/scope.ts';
import { createHarness } from './helpers/harness.ts';

const ECHO_MCP = join(dirname(fileURLToPath(import.meta.url)), 'fixtures', 'echo-mcp.mjs');
const TOKEN = 'ext-test-token';
const JIRA = { id: 'jira', title: 'Jira', url: 'https://example.invalid/mcp', type: 'http' as const, headers: {}, purpose: '查問題單' };

test('外部工具：清單格式不對要報錯，不能默默略過', () => {
  assert.deepEqual(parseExternalTools(undefined), []);
  assert.deepEqual(parseExternalTools('  '), []);
  const [tool] = parseExternalTools(JSON.stringify([{ id: 'jira-ai-hub', url: 'https://example.invalid/mcp', type: 'streamableHttp', headers: { Authorization: 'Bearer x' } }]));
  assert.deepEqual(tool, { id: 'jira-ai-hub', title: 'jira-ai-hub', url: 'https://example.invalid/mcp', type: 'http', headers: { Authorization: 'Bearer x' }, purpose: '' });
  assert.equal(externalServers([tool!])['jira-ai-hub']!.connectTimeoutMs! > 0, true);
  assert.throws(() => parseExternalTools('{}'), /必須是陣列/);
  assert.throws(() => parseExternalTools(JSON.stringify([{ id: 'wiki', url: 'https://x/y' }])), /代號不合法/);
  assert.throws(() => parseExternalTools(JSON.stringify([{ id: '有中文', url: 'https://x/y' }])), /代號不合法/);
  assert.throws(() => parseExternalTools(JSON.stringify([{ id: 'ok', url: 'ftp://x/y' }])), /網址不合法/);
});

test('範圍的記號：!kb 不查知識庫、!tool: 關掉外部工具；subagent 跟著主對話但不能用外部工具', () => {
  const dir = mkdtempSync(join(tmpdir(), 'ext-'));
  try {
    assert.deepEqual(splitScope(['kb-a', '!tool:jira', '!kb']), { knowledgeBases: [], noKnowledgeBases: true, toolsOff: ['jira'] });
    const filter = createToolFilter([JIRA]);
    const prompt = createSessionPrompt([JIRA]);
    const all = ['wiki__ReadWiki', 'jira__search', 'read_file', 'delegate'];
    const visible = (where: string) => all.filter((name) => filter(name, { sessionDir: where }));

    assert.deepEqual(visible(dir), all, '沒有設定範圍時全部可用');
    assert.match(prompt({ sessionDir: dir, toolNames: visible(dir) }), /## 外部工具[\s\S]*- jira（Jira）：查問題單[\s\S]*網址[\s\S]*一個字都不能改/);

    writeScope(dir, ['kb-a', '!tool:jira']);
    assert.deepEqual(visible(dir), ['wiki__ReadWiki', 'read_file', 'delegate']);
    assert.equal(prompt({ sessionDir: dir, toolNames: visible(dir) }), '', '關掉的外部工具不出現在提示裡');
    assert.deepEqual(withScope('SearchWiki', {}, { sessionDir: dir }), { _scope: ['kb-a'] }, '記號不會被當成知識庫代號送出去');

    writeScope(dir, ['!kb']);
    assert.deepEqual(visible(dir), ['jira__search', 'read_file', 'delegate']);
    assert.match(prompt({ sessionDir: dir, toolNames: visible(dir) }), /## 這場對話不查知識庫/);

    const child = join(dir, 'subagents', 'sub-1');
    mkdirSync(child, { recursive: true });
    assert.deepEqual(visible(child), ['read_file', 'delegate'], 'subagent：知識庫跟著主對話被關掉，外部工具一律不給');
    assert.equal(prompt({ sessionDir: child, toolNames: visible(child) }), '');

    writeScope(dir, []);
    assert.deepEqual(readSessionScope(dir), { knowledgeBases: [], noKnowledgeBases: false, toolsOff: [] });
    assert.deepEqual(visible(child), ['wiki__ReadWiki', 'read_file', 'delegate']);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('外部工具：關掉的那一組不交給模型，模型硬要呼叫也當作不存在；打開後才看得到', async () => {
  const tools = [{ ...JIRA }];
  const h = await createHarness([
    { toolCalls: [{ name: 'jira__echo', arguments: { text: 'hi' } }] }, { text: '一' },
    { toolCalls: [{ name: 'jira__echo', arguments: { text: 'hi' } }] }, { text: '二' },
  ], {
    mcpServers: { wiki: { command: process.execPath, args: [ECHO_MCP], transformInput: withScope }, jira: { command: process.execPath, args: [ECHO_MCP] } },
    approval: { allow: ['wiki__*', 'jira__*'] },
    toolFilter: createToolFilter(tools), sessionPrompt: createSessionPrompt(tools),
  });
  const server = await startServer(h.agent, { port: 0, token: TOKEN });
  const post = (path: string, body: unknown) => fetch(`${server.url}${path}`, {
    method: 'POST', body: JSON.stringify(body), headers: { authorization: `Bearer ${TOKEN}`, 'content-type': 'application/json' },
  });
  const offered = (index: number) => Object.keys(Object.fromEntries((h.fake.requests[index]!.body.tools as { function: { name: string } }[]).map((t) => [t.function.name, 1])));
  const system = (index: number) => JSON.stringify(h.fake.requests[index]!.body.messages[0]);
  try {
    const { id } = await (await post('/sessions', { message: '問', scope: ['!tool:jira'] })).json() as { id: string };
    const runner = h.agent.getSession(id)!;
    await runner.whenSettled();
    assert.equal(offered(0).some((name) => name.startsWith('jira__')), false, '關掉的外部工具不交給模型');
    assert.equal(offered(0).includes('wiki__echo'), true);
    assert.equal(system(0).includes('## 外部工具'), false);
    const refused = runner.store.events.find((e) => e.type === 'tool.result') as { ok?: boolean; output?: string; error?: string };
    assert.match(JSON.stringify(refused), /jira__echo/);
    assert.doesNotMatch(JSON.stringify(refused), /"output":"hi"/, '被關掉的工具不能真的執行');

    await post(`/sessions/${id}/messages`, { text: '改成只用外部工具', scope: ['!kb'] });
    await runner.whenSettled();
    assert.equal(offered(2).includes('jira__echo'), true);
    assert.equal(offered(2).some((name) => name.startsWith('wiki__')), false, '不查知識庫時 wiki 工具整組不提供');
    assert.match(system(2), /## 外部工具/);
    assert.match(system(2), /## 這場對話不查知識庫/);
    const results = runner.store.events.filter((e) => e.type === 'tool.result');
    assert.match(JSON.stringify(results.at(-1)), /hi/);
  } finally {
    await server.close();
    await h.cleanup();
  }
});

test('MCP 連線：連不上的伺服器在時限內放棄並回報，不拖住其他伺服器', async () => {
  // 一個收到請求永遠不回應的伺服器
  const silent = createServer(() => {});
  await new Promise<void>((resolve) => silent.listen(0, '127.0.0.1', resolve));
  const port = (silent.address() as { port: number }).port;
  const registry = new ToolRegistry();
  const started = Date.now();
  const connection = await connectMcpServers({
    slow: { url: `http://127.0.0.1:${port}/mcp`, connectTimeoutMs: 300 },
    wiki: { command: process.execPath, args: [ECHO_MCP] },
  }, registry);
  try {
    assert.equal(Date.now() - started < 5_000, true);
    assert.equal(connection.failures.length, 1);
    assert.equal(connection.failures[0]!.server, 'slow');
    assert.match(connection.failures[0]!.message, /沒有回應/);
    assert.equal(registry.get('wiki__echo') !== undefined, true);
  } finally {
    await connection.close();
    silent.closeAllConnections();
    silent.close();
  }
});
