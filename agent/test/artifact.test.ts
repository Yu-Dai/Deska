import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import type { EventOf } from '../src/core/events.ts';
import { startServer } from '../src/server.ts';
import { createWriteFileTool } from '../tools/artifact.ts';
import { checkDiagrams, checkPage } from '../tools/diagramcheck.ts';
import { createHarness } from './helpers/harness.ts';

const here = dirname(fileURLToPath(import.meta.url));
const BUNDLED_SKILLS = join(here, '..', 'skills');

function makeSkillsDir(): string {
  const root = mkdtempSync(join(tmpdir(), 'skills-test-'));
  for (const name of ['poster', 'memo']) {
    mkdirSync(join(root, name, 'assets'), { recursive: true });
    writeFileSync(join(root, name, 'SKILL.md'), `---\nname: ${name}\ndescription: ${name} 的說明\n---\n\n# ${name} 全文\n`);
    writeFileSync(join(root, name, 'assets', 'kit.css'), 'body{}');
  }
  return root;
}

const results = (runner: { store: { events: readonly { type: string }[] } }) => runner.store.events.filter((e) => e.type === 'tool.result') as EventOf<'tool.result'>[];

const GOOD = `<h1>t</h1><div class="diagram">
<div class="row"><div class="node" id="a"><b>A</b></div></div>
<div class="row"><div class="node decision" id="b"><b>B</b></div><div class="node warn exit" id="x"><b>X</b></div></div>
<div class="row"><div class="node" id="c"><b>C</b></div></div>
</div>
<script type="application/json" class="edges">[{"from":"a","to":"b","label":"1"},{"from":"b","to":"x","label":"否"},{"from":"b","to":"c","label":"是"},{"from":"c","to":"a","label":"重試"}]</script>`;

test('圖解檢查：寫得對的圖沒有問題；沒有圖的頁面不檢查', () => {
  assert.deepEqual(checkDiagrams(GOOD), []);
  assert.deepEqual(checkDiagrams('<h1>報告</h1><table><tr><td>x</td></tr></table>'), []);
});

test('圖解檢查：抓出會讓圖亂掉的寫法', () => {
  assert.match(checkDiagrams(GOOD.replace('"to":"c","label":"是"', '"to":"nope","label":"是"')).join('\n'), /不存在的 id：nope/);
  assert.match(checkDiagrams(GOOD.replace('[{"from"', '[{from')).join('\n'), /JSON 格式有誤/);
  // 方塊寫在 diagram 外面
  const outside = `<section class="layer"><div class="node" id="a"></div></section><div class="diagram"></div><script type="application/json" class="edges">[]</script>`;
  assert.match(checkDiagrams(outside).join('\n'), /方塊 a 不在任何一列裡/);
  // layer 裡又分好幾個 row
  const nested = `<div class="diagram"><section class="layer"><div class="row"><div class="node" id="a"></div></div><div class="row"><div class="node" id="b"></div></div></section></div><script type="application/json" class="edges">[{"from":"a","to":"b"}]</script>`;
  assert.match(checkDiagrams(nested).join('\n'), /一個 layer 就是一列/);
  // 太多跨列的線
  const rows = ['a', 'b', 'c', 'd', 'e'].map((id) => `<div class="row"><div class="node" id="${id}"></div></div>`).join('');
  const far = `<div class="diagram">${rows}</div><script type="application/json" class="edges">[{"from":"a","to":"c"},{"from":"a","to":"d"},{"from":"a","to":"e"},{"from":"a","to":"b"}]</script>`;
  assert.match(checkDiagrams(far).join('\n'), /有 3 條線不是連到下一列/);
  // 分層架構圖的線太多
  const layers = `<div class="diagram"><section class="layer">${'abcde'.split('').map((id) => `<div class="node" id="${id}"></div>`).join('')}</section><section class="layer">${'vwxyz'.split('').map((id) => `<div class="node" id="${id}"></div>`).join('')}</section></div>`;
  const many = 'abcde'.split('').flatMap((from) => ['v', 'w'].map((to) => ({ from, to })));
  assert.match(checkDiagrams(`${layers}<script type="application/json" class="edges">${JSON.stringify(many)}</script>`).join('\n'), /線太多（10 條/);
});

test('隨附的 diagram skill：說明裡的範例通過自己的檢查，附帶檔齊全', () => {
  const text = readFileSync(join(BUNDLED_SKILLS, 'diagram', 'SKILL.md'), 'utf8');
  const example = [...text.matchAll(/```html\n([\s\S]*?)```/g)].at(-1)![1];
  assert.match(example, /href="diagram\/kit\.css"/);
  assert.match(example, /src="diagram\/kit\.js"/);
  assert.deepEqual(checkDiagrams(example), []);
  for (const file of ['kit.css', 'kit.js']) assert.ok(existsSync(join(BUNDLED_SKILLS, 'diagram', 'assets', file)));
});

test('隨附的 skill：每一個的範例都照自己的規定寫、通過檢查，共用的版型是同一份', () => {
  const names = readdirSync(BUNDLED_SKILLS).filter((name) => existsSync(join(BUNDLED_SKILLS, name, 'SKILL.md'))).sort();
  assert.deepEqual(names, ['cheatsheet', 'checklist', 'diagram', 'report', 'slides']);
  for (const name of names) {
    const text = readFileSync(join(BUNDLED_SKILLS, name, 'SKILL.md'), 'utf8');
    assert.match(text, new RegExp(`^---\\nname: ${name}\\ndescription: .{20,}\\n---\\n`), `${name} 的開頭要有名稱與描述`);
    const example = [...text.matchAll(/```html\n([\s\S]*?)```/g)].at(-1)![1].trim().split('\n');
    assert.ok(example[0].endsWith(`<link rel="stylesheet" href="${name}/kit.css">`), `${name} 範例的第一行`);
    assert.equal(example.at(-1), `<script src="${name}/kit.js"></script>`, `${name} 範例的最後一行`);
    assert.deepEqual(checkPage(example.join('\n')), [], `${name} 的範例要通過檢查`);
    // 說明裡示範的每一段 JSON 都要是合法的
    for (const block of text.matchAll(/<script type="application\/json" class="(?:chart|bits|sequence|edges)">([\s\S]*?)<\/script>/g)) {
      if (!block[1].includes('…')) JSON.parse(block[1]);
    }
    for (const file of ['kit.css', 'kit.js']) {
      assert.equal(readFileSync(join(BUNDLED_SKILLS, name, 'assets', file), 'utf8'), readFileSync(join(BUNDLED_SKILLS, 'diagram', 'assets', file), 'utf8'), `${name} 的 ${file} 要和 diagram 的一樣（改版型時五份一起換）`);
    }
  }
});

test('成品檢查：圖表、位元欄位圖、時序圖的資料有誤，或投影片字太多，會指出來', () => {
  const block = (kind: string, data: unknown) => `<script type="application/json" class="${kind}">${typeof data === 'string' ? data : JSON.stringify(data)}</script>`;
  assert.deepEqual(checkPage(block('chart', { type: 'bar', labels: ['a', 'b'], series: [{ name: 'x', values: [1, 2] }] })), []);
  assert.match(checkPage(block('chart', { labels: ['a', 'b'], series: [{ name: 'x', values: [1] }] })).join(), /數據圖表畫不出來：「x」的 values 要和 labels 一樣多（2 個）/);
  assert.match(checkPage(block('chart', { labels: ['a'], series: [{ name: 'x', values: ['12%'] }] })).join(), /values 只能放數字/);
  assert.match(checkPage(block('chart', '{"labels":[1,}')).join(), /數據圖表畫不出來：JSON 格式有誤/);
  assert.deepEqual(checkPage(block('bits', { width: 8, fields: [{ bits: '7:4', name: 'A' }, { bits: 0, name: 'B' }] })), []);
  assert.match(checkPage(block('bits', { width: 8, fields: [{ bits: '7:4', name: 'A' }, { bits: '4', name: 'B' }] })).join(), /位元 4 被兩個欄位用到（B）/);
  assert.match(checkPage(block('bits', { width: 8, fields: [{ bits: '11:8', name: 'A' }] })).join(), /超出寬度 8/);
  assert.deepEqual(checkPage(block('sequence', { actors: ['甲', '乙'], steps: [{ from: '甲', to: '乙', text: 'x' }, { note: 'n', at: '乙' }, { note: '全部' }] })), []);
  assert.match(checkPage(block('sequence', { actors: ['甲', '乙'], steps: [{ from: '甲', to: '丙' }] })).join(), /steps 用到 actors 裡沒有的名稱「丙」/);
  const slide = (inner: string) => `<div class="deck"><section class="slide title"><h1>t</h1></section><section class="slide">${inner}</section></div>`;
  assert.deepEqual(checkPage(slide('<h2>結論</h2><ul><li>一</li><li>二</li></ul>')), []);
  assert.match(checkPage(slide(`<ul>${'<li>點</li>'.repeat(9)}</ul>`)).join(), /第 2 張投影片有 9 點/);
  assert.match(checkPage(slide(`<p>${'字'.repeat(400)}</p>`)).join(), /第 2 張投影片字太多（400 字）/);
  assert.deepEqual(checkPage(slide(`<h2>圖</h2>${block('chart', { labels: ['很長的標籤'.repeat(80)], series: [{ values: [1] }] })}`)), [], '圖表的資料不算投影片的字數');
  assert.match(checkPage('<link rel="stylesheet" href="report/kit.css"><h1>x</h1>').join(), /少了載入 kit\.js/);
});

test('write_file：只能寫在這場對話的資料夾；圖有問題時退回，最多兩次', async () => {
  const bad = GOOD.replace('"to":"c","label":"是"', '"to":"nope","label":"是"');
  const h = await createHarness([
    { toolCalls: [{ id: 'c1', name: 'write_file', arguments: { path: '../escape.html', content: 'x' } }] },
    { toolCalls: [{ id: 'c2', name: 'write_file', arguments: { path: 'flow.html', content: bad } }] },
    { toolCalls: [{ id: 'c3', name: 'write_file', arguments: { path: 'flow.html', content: bad } }] },
    { toolCalls: [{ id: 'c4', name: 'write_file', arguments: { path: 'flow.html', content: bad } }] },
    { toolCalls: [{ id: 'c5', name: 'write_file', arguments: { path: 'ok.html', content: GOOD } }] },
    { toolCalls: [{ id: 'c6', name: 'write_file', arguments: { path: 'diagram/in.html', content: '<link rel="stylesheet" href="diagram/kit.css"><h1>t</h1>' } }] },
    { text: '完成' },
  ], { builtinTools: ['read_file'], tools: [createWriteFileTool()], approval: { mode: 'ask', allow: ['write_file'] } });
  try {
    const runner = h.agent.createSession('畫圖');
    mkdirSync(join(runner.store.workspaceDir, 'diagram'), { recursive: true }); // 讀過 skill 之後的樣子
    writeFileSync(join(runner.store.workspaceDir, 'diagram', 'kit.css'), 'body{}');
    runner.sendMessage('畫圖');
    await runner.whenSettled();
    const [escape, first, second, third, good, nested] = results(runner);
    assert.match(nested.output, /成品要直接寫在最上層：path 只寫檔名（in\.html）/);
    assert.equal(escape.ok, false);
    assert.match(escape.output, /不在允許的範圍內/);
    assert.ok(!existsSync(join(runner.store.dir, 'escape.html')));
    assert.match(first.output, /已寫入 flow\.html.*但頁面有下面的問題/s);
    assert.match(second.output, /不存在的 id：nope/);
    assert.equal(third.output, `已寫入 flow.html（${bad.length} 字元）。成品已經完成，不用再重寫，直接回答使用者。`);
    assert.equal(good.output, `已寫入 ok.html（${GOOD.length} 字元）。成品已經完成，不用再重寫，直接回答使用者。`);
    assert.equal(readFileSync(join(runner.store.workspaceDir, 'ok.html'), 'utf8'), GOOD);
  } finally {
    await h.cleanup();
  }
});

test('write_file：沒讀 skill 就手寫整頁，或引用了不存在的版型，會請它先讀 skill', async () => {
  const linked = '<!doctype html><link rel="stylesheet" href="report/kit.css"><h1>t</h1>\n<script src="report/kit.js"></script>';
  const h = await createHarness([
    { toolCalls: [{ id: 'c1', name: 'write_file', arguments: { path: 'a.html', content: '<style>body{}</style><h1>手寫</h1>' } }] },
    { toolCalls: [{ id: 'c2', name: 'write_file', arguments: { path: 'b.html', content: linked } }] },
    { toolCalls: [{ id: 'c3', name: 'write_file', arguments: { path: 'notes.txt', content: '不是成品' } }] },
    { text: '完成' },
  ], { builtinTools: ['read_file'], tools: [createWriteFileTool()], approval: { mode: 'ask', allow: ['write_file'] } });
  try {
    const runner = h.agent.createSession('做報告');
    runner.sendMessage('做報告');
    await runner.whenSettled();
    const [handwritten, missing, text] = results(runner);
    assert.match(handwritten.output, /沒有照任何 skill 的說明寫。先用 load_skill/);
    assert.match(missing.output, /引用了 report\/kit\.css、report\/kit\.js，但這些檔案不存在。先用 load_skill/);
    assert.equal(text.output, '已寫入 notes.txt（4 字元）');
  } finally {
    await h.cleanup();
  }
});

test('Skill：停用的不給模型；load_skill 把 assets 複製進這場對話的資料夾', async () => {
  const skillsDir = makeSkillsDir();
  const h = await createHarness([
    { toolCalls: [{ id: 'c1', name: 'load_skill', arguments: { name: 'memo' } }] },
    { toolCalls: [{ id: 'c2', name: 'load_skill', arguments: { name: 'poster' } }] },
    { text: '好' },
  ], { skillsDirs: [skillsDir], skillsDisabled: ['memo'] });
  try {
    const runner = h.agent.createSession('x');
    runner.sendMessage('x');
    await runner.whenSettled();
    const system = h.fake.requests[0].body.messages[0].content;
    assert.match(system, /poster：poster 的說明/);
    assert.doesNotMatch(system, /memo/);
    const [memo, poster] = results(runner);
    assert.equal(memo.ok, false);
    assert.match(poster.output, /# poster 全文/);
    assert.match(poster.output, /kit\.css）已經放在 workspace 的 poster\/ 資料夾/);
    assert.equal(readFileSync(join(runner.store.workspaceDir, 'poster', 'kit.css'), 'utf8'), 'body{}');
  } finally {
    await h.cleanup();
    rmSync(skillsDir, { recursive: true, force: true });
  }
});

test('訊息以 /skill 名稱 開頭：說明直接附在訊息裡，附帶檔一併放好；不認得的名稱原樣送出', async () => {
  const skillsDir = makeSkillsDir();
  const h = await createHarness([{ text: '一' }, { text: '二' }], { skillsDirs: [skillsDir], skillsDisabled: ['memo'] });
  const server = await startServer(h.agent, { port: 0, token: 't' });
  const post = (path: string, body: unknown) => fetch(server.url + path, { method: 'POST', headers: { 'content-type': 'application/json', authorization: 'Bearer t' }, body: JSON.stringify(body) }).then((r) => r.json() as Promise<{ id: string }>);
  try {
    const { id } = await post('/sessions', { message: '/poster 畫出開機流程' });
    const runner = h.agent.getSession(id)!;
    await runner.whenSettled();
    const first = h.fake.requests[0].body.messages.at(-1).content as string;
    assert.match(first, /^畫出開機流程\n\n<skill name="poster">\n使用者指定這次要用這個 skill/);
    assert.match(first, /# poster 全文\n<\/skill>$/);
    assert.ok(existsSync(join(runner.store.workspaceDir, 'poster', 'kit.css')));

    // 停用的 skill、不存在的名稱：不展開
    await post(`/sessions/${id}/messages`, { text: '/memo 寫一份' });
    await runner.whenSettled();
    assert.equal(h.fake.requests[1].body.messages.at(-1).content, '/memo 寫一份');
  } finally {
    await server.close();
    await h.cleanup();
    rmSync(skillsDir, { recursive: true, force: true });
  }
});
