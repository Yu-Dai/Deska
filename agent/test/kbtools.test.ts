import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { checkKbArgs, checkPlan, createKbTools, joinSplitPath, pageFeedback, splitArgs } from '../tools/kbtools.ts';

const CONTEXT = { signal: new AbortController().signal } as any;

test('splitArgs 支援引號，不把 shell 符號當特殊字元', () => {
  assert.deepEqual(splitArgs('ingest start raw/spec.md'), ['ingest', 'start', 'raw/spec.md']);
  assert.deepEqual(splitArgs('commit "補 關鍵字; rm -rf /"'), ['commit', '補 關鍵字; rm -rf /']);
  assert.deepEqual(splitArgs(`test add --terms 'a,b' --expect x/y`), ['test', 'add', '--terms', 'a,b', '--expect', 'x/y']);
  assert.equal(typeof splitArgs('commit "沒關'), 'string');
});

test('checkKbArgs 只放行白名單內的指令', () => {
  assert.equal(checkKbArgs(['ingest', 'start', 'raw/a.md']), null);
  assert.equal(checkKbArgs(['ingest', 'commit']), null);
  assert.equal(checkKbArgs(['resolve', 'raw/a.md#1']), null);
  for (const bad of [['push'], ['mount', 'add', 'x'], ['undo'], ['share', 'x'], ['ingest', 'explode'], ['lint', '--kb', '/else'], ['info', '--config=/x'], []]) {
    assert.equal(typeof checkKbArgs(bad), 'string', bad.join(' '));
  }
});

test('write_page 只能寫 wiki/<分類>/<名稱>.md，read_page 讀不到工作區以外', async () => {
  const workspace = mkdtempSync(join(tmpdir(), 'kbtools-'));
  try {
    mkdirSync(join(workspace, 'raw'));
    writeFileSync(join(workspace, 'SCHEMA.md'), '規則');
    const [, writePage, readPage, listPages] = createKbTools({ workspace, node: process.execPath, kbCli: 'unused' });

    assert.match(await writePage.execute({ path: 'wiki/uart/baud-rate.md', content: 'a\r\nb' }, CONTEXT), /^已新增 wiki\/uart\/baud-rate\.md（這一頁的格式檢查沒有執行成功/);
    assert.equal(readFileSync(join(workspace, 'wiki', 'uart', 'baud-rate.md'), 'utf8'), 'a\nb');
    assert.match(await writePage.execute({ path: 'wiki\\uart\\baud-rate.md', content: 'c' }, CONTEXT), /^已覆寫 wiki\/uart\/baud-rate\.md/);
    assert.equal(await listPages.execute({}, CONTEXT), 'wiki/uart/baud-rate.md');

    for (const path of ['raw/x.md', 'wiki/x.md', 'wiki/Uart/a.md', 'wiki/a/../../x.md', 'index.md', '../out.md', 'wiki/a/b/c.md']) {
      await assert.rejects(() => writePage.execute({ path, content: 'x' }, CONTEXT), /不合格|超出/, path);
    }
    assert.equal(await readPage.execute({ path: 'SCHEMA.md' }, CONTEXT), '規則');
    assert.equal(await readPage.execute({ path: 'wiki/uart/baud-rate.md' }, CONTEXT), 'c');
    // 模型常自己拼絕對路徑：在知識庫裡的照常讀；猜錯資料夾但結尾看得出是哪個檔案的，也讀得到
    assert.equal(await readPage.execute({ path: join(workspace, 'SCHEMA.md') }, CONTEXT), '規則');
    assert.equal(await readPage.execute({ path: 'C:\\Users\\x\\AppData\\Local\\Deska\\sessions\\s1\\workspace\\SCHEMA.md' }, CONTEXT), '規則');
    assert.equal(await readPage.execute({ path: '/somewhere/else/wiki/uart/baud-rate.md' }, CONTEXT), 'c');
    await assert.rejects(() => readPage.execute({ path: 'raw/x.md' }, CONTEXT), /kb 工具/);
    await assert.rejects(() => readPage.execute({ path: '/etc/passwd' }, CONTEXT), /不要用絕對路徑/);
    for (const path of ['../secret', 'wiki/../../etc/passwd', 'secrets.txt']) {
      await assert.rejects(() => readPage.execute({ path }, CONTEXT), undefined, path);
    }
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

test('kb 工具拒絕白名單以外的指令，並回傳指令輸出與結束碼', async () => {
  const workspace = mkdtempSync(join(tmpdir(), 'kbtools-'));
  try {
    const fakeCli = join(workspace, 'fake-kb.mjs');
    writeFileSync(fakeCli, 'console.log(JSON.stringify(process.argv.slice(2))); process.exit(process.argv.includes("lint") ? 1 : 0);');
    const [kb] = createKbTools({ workspace, node: process.execPath, kbCli: fakeCli });
    await assert.rejects(() => kb.execute({ args: 'push' }, CONTEXT), /不能執行 kb push/);
    // skill 的第一步是 kb --help：要回「可以用」，不能回錯誤（否則模型會照 skill 停下來請使用者安裝）
    for (const args of ['--help', 'kb --help', '-h', 'help']) {
      const reply = await kb.execute({ args }, CONTEXT) as string;
      assert.match(reply, /kb 指令可以使用/);
      assert.doesNotMatch(reply, /結束碼/);
    }
    const ok = await kb.execute({ args: 'kb ingest start raw/spec.md' }, CONTEXT) as string;
    assert.match(ok, /"--kb"/);
    assert.match(ok, /"ingest","start","raw\/spec.md"\]/);
    assert.match(ok, /\[kb 結束碼 0\]/);
    assert.match(await kb.execute({ args: 'lint' }, CONTEXT) as string, /\[kb 結束碼 1：指令沒有成功/);
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

test('檔名有空白而沒加引號時，把被拆開的路徑接回去', () => {
  const workspace = mkdtempSync(join(tmpdir(), 'kbtools-'));
  try {
    mkdirSync(join(workspace, 'raw'));
    writeFileSync(join(workspace, 'raw', 'Weekly Note 2026.md'), 'x');
    const start = splitArgs('ingest start raw/Weekly Note 2026.md') as string[];
    joinSplitPath(start, workspace);
    assert.deepEqual(start, ['ingest', 'start', 'raw/Weekly Note 2026.md']);
    const resolve = splitArgs('resolve raw/Weekly Note 2026.md#1. 鮑率') as string[];
    joinSplitPath(resolve, workspace);
    assert.deepEqual(resolve, ['resolve', 'raw/Weekly Note 2026.md#1. 鮑率']);
    // 接起來不是存在的檔案、或後面有選項時不動
    const missing = ['ingest', 'start', 'raw/no', 'such.md'];
    joinSplitPath(missing, workspace);
    assert.deepEqual(missing, ['ingest', 'start', 'raw/no', 'such.md']);
    const withFlag = ['test', 'add', '--terms', 'a b'];
    joinSplitPath(withFlag, workspace);
    assert.deepEqual(withFlag, ['test', 'add', '--terms', 'a b']);
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

test('一般的入庫對話沒有 submit_plan 與 delete_page；整合工作區才有', () => {
  const names = (options: object) => createKbTools({ workspace: '.', node: process.execPath, kbCli: 'unused', ...options }).map((tool) => tool.name);
  assert.deepEqual(names({}), ['kb', 'write_page', 'read_page', 'list_pages']);
  assert.deepEqual(names({ allowDelete: true, plan: { file: 'p', sourcesFile: 's' } }), ['kb', 'write_page', 'read_page', 'list_pages', 'delete_page', 'submit_plan']);
});

test('checkPlan：每個檔案都要剛好分到一組', () => {
  const files = ['raw/a.c', 'raw/a.h', 'raw/b.c'];
  assert.equal(checkPlan({ groups: [{ name: 'A', files: ['raw/a.c', 'a.h'] }, { name: 'B', files: ['raw\\b.c'] }], shared: [{ topic: 't', page: 'drv/dev', group: 2 }] }, files), null);
  assert.match(checkPlan({ groups: [{ name: 'A', files: ['raw/a.c', 'raw/a.h'] }] }, files) ?? '', /沒有被分到任何一組：raw\/b\.c/);
  assert.match(checkPlan({ groups: [{ name: 'A', files }, { name: 'B', files: ['raw/a.c'] }] }, files) ?? '', /同時出現在第 1 組與第 2 組/);
  assert.match(checkPlan({ groups: [{ name: 'A', files: [...files, 'raw/zzz.c'] }] }, files) ?? '', /不在這一批檔案裡/);
  assert.match(checkPlan({ groups: [{ name: 'A', files: [] }] }, files) ?? '', /沒有檔案/);
  assert.match(checkPlan({ groups: [{ name: 'A', files }], shared: [{ topic: 't', page: 'wiki/drv/dev.md', group: 1 }] }, files) ?? '', /頁面代號/);
  assert.match(checkPlan({ groups: [{ name: 'A', files }], shared: [{ topic: 't', page: 'drv/dev', group: 3 }] }, files) ?? '', /負責組別/);
  assert.match(checkPlan({ groups: [{ name: 'A', files }], flows: [1, 2, 3, 4].map((n) => ({ title: String(n) })) }, files) ?? '', /最多 3 條/);
});

test('submit_plan 不合格時說明原因且不寫檔；delete_page 只能刪 wiki 頁面', async () => {
  const workspace = mkdtempSync(join(tmpdir(), 'kbtools-'));
  try {
    const file = join(workspace, 'plan.json');
    const sourcesFile = join(workspace, 'sources.json');
    writeFileSync(sourcesFile, JSON.stringify(['raw/a.c', 'raw/b.c']));
    const tools = createKbTools({ workspace, node: process.execPath, kbCli: 'unused', allowDelete: true, plan: { file, sourcesFile } });
    const [, writePage, , listPages, deletePage, submitPlan] = tools;

    await assert.rejects(() => submitPlan.execute({ groups: [{ name: 'A', files: ['raw/a.c'] }] }, CONTEXT), /分工表不合格：這些檔案沒有被分到任何一組：raw\/b\.c。請修正後再呼叫一次 submit_plan/);
    assert.throws(() => readFileSync(file), '不合格的分工表不能留下檔案');
    const reply = await submitPlan.execute({ groups: [{ name: 'A', files: ['raw/a.c', 'raw/b.c'], focus: 'x' }] }, CONTEXT);
    assert.match(String(reply), /已收到分工表：1 組/);
    assert.equal(JSON.parse(readFileSync(file, 'utf8')).groups[0].files.length, 2);

    await writePage.execute({ path: 'wiki/uart/dup.md', content: 'x' }, CONTEXT);
    writeFileSync(join(workspace, 'kb.json'), '{}');
    for (const path of ['kb.json', 'wiki/../kb.json', 'raw/a.c', 'wiki/uart/none.md']) {
      await assert.rejects(() => deletePage.execute({ path }, CONTEXT), /不合格|找不到/, path);
    }
    assert.match(String(await deletePage.execute({ path: 'wiki/uart/dup.md' }, CONTEXT)), /已刪除 wiki\/uart\/dup\.md/);
    assert.equal(await listPages.execute({}, CONTEXT), '（還沒有頁面）');
    assert.equal(readFileSync(join(workspace, 'kb.json'), 'utf8'), '{}');
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

test('pageFeedback：這一頁的錯誤當下交回，連到還沒寫的頁面只提醒', () => {
  const report = [
    '[錯誤] wiki/uart/a.md 第 3 行：type 必須是 concept、summary 其中之一，目前是「note」',
    '  正確寫法：type: concept',
    '  下一步：修正後執行：kb validate wiki/uart/a.md',
    '[錯誤] wiki/uart/a.md 第 20 行：連結 [[uart/later]] 指到不存在的頁面',
    '  正確寫法：確認頁面代號（分類/名稱）是否正確，或先建立該頁',
    '  下一步：修正後執行：kb validate wiki/uart/a.md',
    '',
    '結果：不合格，2 個錯誤、0 個警告。請依每一項的「下一步」處理。',
  ].join('\n');
  const bad = pageFeedback('已新增 wiki/uart/a.md', 1, report);
  assert.match(bad, /^已新增 wiki\/uart\/a\.md，但這一頁有 1 處不合格。現在就修正/);
  assert.ok(bad.includes('type 必須是') && bad.includes('正確寫法：type: concept'));
  assert.ok(!bad.includes('下一步：') && !bad.includes('結果：'), '只留模型需要的部分');
  assert.ok(bad.indexOf('目前還不存在') < bad.indexOf('[[uart/later]]'), '斷連結放在提醒裡，不算這一頁的錯');

  const onlyLink = pageFeedback('已新增 wiki/uart/a.md', 1, report.split('\n').slice(3).join('\n'));
  assert.match(onlyLink, /^已新增 wiki\/uart\/a\.md，格式檢查通過。\n這些連結指到的頁面目前還不存在/);
  assert.equal(pageFeedback('已覆寫 wiki/uart/a.md', 0, '結果：合格。wiki/uart/a.md 沒有問題。'), '已覆寫 wiki/uart/a.md，格式檢查通過。');
  assert.match(pageFeedback('已新增 wiki/uart/a.md', 1, 'Error: boom'), /格式檢查沒有執行成功，commit 時會再檢查：Error: boom/);
});
