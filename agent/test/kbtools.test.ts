import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { checkKbArgs, createKbTools, joinSplitPath, splitArgs } from '../tools/kbtools.ts';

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

    assert.equal(await writePage.execute({ path: 'wiki/uart/baud-rate.md', content: 'a\r\nb' }, CONTEXT), '已新增 wiki/uart/baud-rate.md');
    assert.equal(readFileSync(join(workspace, 'wiki', 'uart', 'baud-rate.md'), 'utf8'), 'a\nb');
    assert.equal(await writePage.execute({ path: 'wiki\\uart\\baud-rate.md', content: 'c' }, CONTEXT), '已覆寫 wiki/uart/baud-rate.md');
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
