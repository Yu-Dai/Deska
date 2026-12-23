import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { createNoteTools, loadChanges, lostLines, REWRITE_LIMIT_CHARS } from '../tools/notetools.ts';

const IMG = '![接線圖](../../assets/wire.png "50%")';

function setup() {
  const root = mkdtempSync(join(tmpdir(), 'notetools-'));
  const notesDir = join(root, 'notes-home');
  const workspace = join(root, 'workspace');
  const put = (rel: string, text: string) => { mkdirSync(join(notesDir, rel, '..'), { recursive: true }); writeFileSync(join(notesDir, rel), text); };
  put('notes/IT/VPN.md', `---\ntitle: VPN\ntags: [a]\nsummary: 連線問題\nupdated: 2026-01-02\n---\n\n## 現象\n\nVPN 連不上，錯誤碼 809。\n\n## 解法\n\n重設網路卡。\n\n${IMG}\n`);
  put('notes/雜記/週會.md', '## 週會\n\n討論排程。\n\n## VPN 補充\n\n改用 UDP 4500 埠。\n\n### 細節\n\n防火牆要開。\n\n## 其他\n\n訂便當。\n');
  put('assets/wire.png', 'x');
  const tools = Object.fromEntries(createNoteTools({ notesDir }).map((tool) => [tool.name, tool]));
  const ctx = { workspaceDir: workspace, signal: new AbortController().signal } as any;
  const run = (name: string, input: object) => tools[name].execute(input, ctx) as Promise<string>;
  return { root, notesDir, workspace, run, staged: () => loadChanges(workspace).pages };
}

test('查：列出、搜尋、讀頁面；圖片顯示成記號', async () => {
  const t = setup();
  try {
    const list = await t.run('list_notes', {});
    assert.match(list, /- IT\/VPN（.*更新 2026-01-02）：連線問題\n  章節：現象、解法/);
    assert.match(list, /- 雜記\/週會/);
    const hits = await t.run('search_notes', { query: 'vpn udp' });
    assert.match(hits, /雜記\/週會 › VPN 補充：改用 UDP 4500 埠/);
    assert.ok(hits.indexOf('改用 UDP') < hits.indexOf('錯誤碼 809') || !hits.includes('錯誤碼 809'), '提到越多個詞的排越前面');
    assert.match(await t.run('search_notes', { query: '不存在的詞' }), /沒有任何頁面提到/);
    const page = await t.run('read_note', { page: 'IT/VPN' });
    assert.match(page, /\[圖片: wire\.png\]/);
    assert.doesNotMatch(page, /assets\//);
    assert.match(await t.run('read_note', { page: 'vpn' }), /錯誤碼 809/, '只寫頁面名稱、大小寫不同也找得到');
    const part = await t.run('read_note', { page: '雜記/週會', section: 'VPN 補充' });
    assert.match(part, /UDP 4500/);
    assert.match(part, /防火牆要開/, '章節包含它底下的子章節');
    assert.doesNotMatch(part, /訂便當/);
    assert.match(await t.run('read_note', { page: 'IT/沒有' }), /找不到/);
    assert.match(await t.run('read_note', { page: '雜記/週會', section: '沒有' }), /有的章節：週會、VPN 補充、細節、其他/);
    assert.deepEqual(t.staged(), {}, '只查不改，不會留下任何修改');
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('改：只寫暫存檔，筆記檔不動；之後讀到的是改過的樣子', async () => {
  const t = setup();
  try {
    const before = readFileSync(join(t.notesDir, 'notes/IT/VPN.md'), 'utf8');
    assert.match(await t.run('append_note', { page: 'IT/VPN', section: '解法', content: '改用 UDP 4500 埠。\n\n防火牆要開。' }), /已在 IT\/VPN「解法」加入.*還沒生效/s);
    assert.match(await t.run('replace_section', { page: '雜記/週會', section: 'VPN 補充', content: '' }), /拿掉/);
    assert.equal(readFileSync(join(t.notesDir, 'notes/IT/VPN.md'), 'utf8'), before, '筆記檔不能被動到');

    const staged = t.staged();
    assert.deepEqual(Object.keys(staged).sort(), ['notes/IT/VPN.md', 'notes/雜記/週會.md']);
    const vpn = staged['notes/IT/VPN.md'];
    assert.match(vpn.baseMd, /重設網路卡/);
    assert.match(vpn.md, new RegExp('重設網路卡。\\n\\n' + IMG.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\n\\n改用 UDP 4500 埠。'), '加在章節最後面，圖片維持原本的寫法');
    assert.equal(staged['notes/雜記/週會.md'].md, '## 週會\n\n討論排程。\n\n## 其他\n\n訂便當。', '子章節跟著一起拿掉，其他章節不動');
    assert.match(await t.run('read_note', { page: 'IT/VPN' }), /包含還沒確定的修改[\s\S]*改用 UDP 4500/);
    assert.match(await t.run('list_notes', {}), /IT\/VPN（.*有還沒確定的修改）/);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('edit_note 要對到剛好一處；圖片記號可以照抄搬移，不能自己編', async () => {
  const t = setup();
  try {
    assert.match(await t.run('edit_note', { page: 'IT/VPN', old_text: '沒有這句', new_text: 'x' }), /找不到這段文字/);
    assert.match(await t.run('edit_note', { page: '雜記/週會', old_text: '。', new_text: '！' }), /出現 \d+ 次/);
    assert.match(await t.run('edit_note', { page: 'IT/VPN', old_text: '重設網路卡。\n\n[圖片: wire.png]', new_text: '[圖片: wire.png]\n\n重設網路卡，再重開機。' }), /已修改 IT\/VPN/);
    assert.ok(t.staged()['notes/IT/VPN.md'].md.endsWith(`${IMG}\n\n重設網路卡，再重開機。`));
    await assert.rejects(() => t.run('append_note', { page: 'IT/VPN', content: '[圖片: made-up.png]' }), /沒有 made-up\.png 這張圖片/);
    // 圖片被拿掉時要提醒
    assert.match(await t.run('edit_note', { page: 'IT/VPN', old_text: '[圖片: wire.png]', new_text: '' }), /注意：這些圖片原本在筆記裡，現在不在任何頁面：\[圖片: wire\.png\]/);
    // 搬到別頁就不算掉了
    assert.doesNotMatch(await t.run('append_note', { page: '雜記/週會', content: '[圖片: wire.png]' }), /這些圖片原本在筆記裡/);
    // 改回原樣等於沒有修改
    await t.run('edit_note', { page: '雜記/週會', old_text: '[圖片: wire.png]', new_text: '' });
    assert.deepEqual(Object.keys(t.staged()), ['notes/IT/VPN.md']);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('新增、改寫、改名、刪除', async () => {
  const t = setup();
  try {
    assert.match(await t.run('write_note', { page: '只有名稱', content: 'x' }), /新增頁面要寫出主題與頁面名稱/);
    assert.match(await t.run('write_note', { page: 'IT/印表機', content: '## 安裝\n\n裝驅動。' }), /已新增 IT\/印表機/);
    assert.match(await t.run('read_note', { page: 'IT/印表機' }), /裝驅動/);
    assert.match(await t.run('write_note', { page: 'IT/印表機', content: '## 安裝\n\n裝驅動再重開機。' }), /已改寫 IT\/印表機/);
    assert.deepEqual(t.staged()['new:IT/印表機'], { base: null, baseMd: '', category: 'IT', title: '印表機', md: '## 安裝\n\n裝驅動再重開機。', deleted: false });
    assert.match(await t.run('delete_note', { page: 'IT/印表機' }), /標成刪除/);
    assert.deepEqual(t.staged(), {}, '新增又刪除，等於沒有修改');

    assert.match(await t.run('move_note', { page: '雜記/週會', new_page: 'IT/VPN' }), /IT\/VPN 已經有一頁了/);
    assert.match(await t.run('move_note', { page: '雜記/週會', new_page: '會議/每週例會' }), /已把 雜記\/週會 改成 會議\/每週例會/);
    assert.match(await t.run('read_note', { page: '會議/每週例會' }), /訂便當/);
    assert.match(await t.run('read_note', { page: '雜記/週會' }), /找不到/);
    assert.match(await t.run('delete_note', { page: 'IT/VPN' }), /標成刪除.*\n注意：這些圖片/s);
    assert.match(await t.run('read_note', { page: 'IT/VPN' }), /找不到/);
    const staged = t.staged();
    assert.equal(staged['notes/IT/VPN.md'].deleted, true);
    assert.deepEqual([staged['notes/雜記/週會.md'].category, staged['notes/雜記/週會.md'].title, staged['notes/雜記/週會.md'].md === staged['notes/雜記/週會.md'].baseMd], ['會議', '每週例會', true]);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('長的頁面不能整頁改寫', async () => {
  const t = setup();
  try {
    await t.run('write_note', { page: 'IT/長文', content: '## 一\n\n' + '字'.repeat(REWRITE_LIMIT_CHARS) });
    assert.match(await t.run('write_note', { page: 'IT/長文', content: '短' }), /太長了不能整頁改寫/);
    assert.match(await t.run('append_note', { page: 'IT/長文', content: '補一句。' }), /已在 IT\/長文加入/);
    assert.match(await t.run('write_note', { page: 'IT/VPN', content: '   ' }), /內容是空的/);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('搬內容不算消失；刪掉或改了字的會列出來，並附上實際的修改清單', async () => {
  const t = setup();
  try {
    const added = await t.run('append_note', { page: 'IT/VPN', content: '## 補充\n\n改用 UDP 4500 埠。\n\n防火牆要開。' });
    assert.doesNotMatch(added, /注意/);
    assert.match(added, /到目前為止實際的修改只有：IT\/VPN（多了 \d+ 字）。沒列在這裡的頁面都還沒動。/);
    const moved = await t.run('replace_section', { page: '雜記/週會', section: 'VPN 補充', content: '' });
    assert.doesNotMatch(moved, /注意/, '內容已經在別頁，拿掉不算消失');
    assert.match(moved, /IT\/VPN（多了 \d+ 字）、雜記\/週會（少了 \d+ 字）/);
    const cut = await t.run('edit_note', { page: '雜記/週會', old_text: '訂便當。', new_text: '' });
    assert.match(cut, /注意：下面這些原本的內容現在不在任何頁面[\s\S]*- （原本在 雜記\/週會）訂便當。[\s\S]*照原文放回原處/);
    assert.deepEqual(lostLines(t.notesDir, { pages: t.staged() }), [{ page: '雜記/週會', line: '訂便當。' }]);
    const reworded = await t.run('edit_note', { page: 'IT/VPN', old_text: 'VPN 連不上，錯誤碼 809。', new_text: 'VPN 有時候連不上。' });
    assert.match(reworded, /（原本在 IT\/VPN）VPN 連不上，錯誤碼 809。/, '搬的時候改了字也算');
    assert.match(await t.run('delete_note', { page: 'IT/VPN' }), /IT\/VPN（刪除整頁）/);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});

test('move_section 照原文搬章節，標題層級跟著目標位置調整', async () => {
  const t = setup();
  try {
    const out = await t.run('move_section', { page: '雜記/週會', section: 'VPN 補充', to_page: 'IT/VPN', to_section: '解法', new_heading: '改用 UDP' });
    assert.match(out, /已把 雜記\/週會 的「VPN 補充」（\d+ 字）搬到 IT\/VPN 的「解法」底下/);
    assert.doesNotMatch(out, /注意/, '照原文搬，沒有內容消失');
    const staged = t.staged();
    assert.ok(staged['notes/IT/VPN.md'].md.endsWith(`${IMG}\n\n### 改用 UDP\n\n改用 UDP 4500 埠。\n\n#### 細節\n\n防火牆要開。`), staged['notes/IT/VPN.md'].md);
    assert.equal(staged['notes/雜記/週會.md'].md, '## 週會\n\n討論排程。\n\n## 其他\n\n訂便當。');
    // 不指定章節：加在最後，和目標頁最上層的章節同一層
    assert.match(await t.run('move_section', { page: '雜記/週會', section: '其他', to_page: 'IT/VPN' }), /搬到 IT\/VPN 的最後面/);
    assert.ok(t.staged()['notes/IT/VPN.md'].md.endsWith('防火牆要開。\n\n## 其他\n\n訂便當。'));
    assert.match(await t.run('move_section', { page: '雜記/週會', section: '週會', to_page: 'IT/VPN' }), /雜記\/週會 搬完之後是空的/);
    assert.match(await t.run('move_section', { page: 'IT/VPN', section: '現象', to_page: 'IT/VPN' }), /同一頁/);
    assert.match(await t.run('move_section', { page: 'IT/VPN', section: '現象', to_page: '沒有' }), /找不到/);
    // 目標頁還沒有：自動新增
    assert.match(await t.run('move_section', { page: 'IT/VPN', section: '現象', to_page: 'IT/症狀' }), /搬到 IT\/症狀 的最後面[\s\S]*IT\/症狀（新增，\d+ 字）/);
    assert.equal(t.staged()['new:IT/症狀'].md, '## 現象\n\nVPN 連不上，錯誤碼 809。');
    // 目標頁已經有一樣的內容（模型先自己重打過）：不重複加，只拿掉原本的
    assert.match(await t.run('append_note', { page: 'IT/VPN', content: '改用 UDP 4500 埠。\n\n防火牆要開。' }), /已經有了，不用再加一次/);
    await t.run('write_note', { page: 'IT/備忘', content: '改用 UDP 4500 埠。\n\n防火牆要開。' });
    const dup = await t.run('move_section', { page: 'IT/VPN', section: '改用 UDP', to_page: 'IT/備忘' });
    assert.match(dup, /IT\/備忘 已經有這些內容了，沒有重複加；已把 IT\/VPN 的「改用 UDP」拿掉/);
    assert.equal(t.staged()['new:IT/備忘'].md, '改用 UDP 4500 埠。\n\n防火牆要開。');
    assert.doesNotMatch(t.staged()['notes/IT/VPN.md'].md, /UDP/);
  } finally { rmSync(t.root, { recursive: true, force: true }); }
});
