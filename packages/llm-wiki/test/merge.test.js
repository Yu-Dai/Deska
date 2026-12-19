import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import {
  checkKb, cloneKb, editCommit, git, ingestCommit, ingestStart, initKb, pullKb, pushKb, queryTestAdd, readProvenance, readQueryTests, shareKb, unlockKb,
  mergeAbort, mergeCommit, mergeInProgress, mergeLog, mergeProvenance, mergeQueryTests, mergeResolve, mergeShow, mergeStart, mergeStatus, mergeTake,
} from '../src/core/index.js';
import { RAW_SPEC, makePage } from './helpers.js';

Object.assign(process.env, { GIT_AUTHOR_NAME: 'tester', GIT_AUTHOR_EMAIL: 'tester@example.com', GIT_COMMITTER_NAME: 'tester', GIT_COMMITTER_EMAIL: 'tester@example.com' });

const FIELDS = { name: 'shared-kb', title: '共享知識庫', description: '測試用', owner: 'tester', category: 'test', confidentiality: 'internal' };
const put = (root, rel, content) => {
  const abs = path.join(root, ...rel.split('/'));
  fs.mkdirSync(path.dirname(abs), { recursive: true });
  fs.writeFileSync(abs, content);
};
const read = (root, rel) => fs.readFileSync(path.join(root, ...rel.split('/')), 'utf8');
const exists = (root, rel) => fs.existsSync(path.join(root, ...rel.split('/')));
const page = (title, body, source = 'raw/spec.md#2.1') => makePage(
  { title, updated: undefined, sources: `\n  - ${source}`, keywords: `[${title}]`, aliases: '[]' },
  `## 內容\n\n${body}\n\n## 相關頁面\n\n- 無\n\n## 來源\n\n- ${source}\n`,
);
const ok = (r) => { assert.equal(r.code, 0, r.text); return r; };

/** 甲（a）建立並共享知識庫，裡面有一頁 alpha；乙（b）取得工作複本並解鎖。 */
function world() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'llm-wiki-merge-'));
  const a = path.join(base, 'a');
  const b = path.join(base, 'b');
  const remote = path.join(base, 'share', 'shared-kb.git');
  ok(initKb(a, FIELDS));
  put(a, 'raw/spec.md', RAW_SPEC);
  ingestStart(a, 'raw/spec.md');
  put(a, 'wiki/topic/alpha.md', page('阿法', '原本的內容。'));
  ok(ingestCommit(a));
  const key = /^維護金鑰：(\S+)$/m.exec(ok(shareKb(a, remote)).text)[1];
  ok(cloneKb(remote, b));
  ok(unlockKb(b, key));
  return { base, a, b, remote };
}

/** 入庫一份新的來源，產生一頁。 */
function ingest(root, name, title) {
  put(root, `raw/${name}.md`, `# ${title}\n\n## 1 內容\n\n${title}的內容\n`);
  ok(ingestStart(root, `raw/${name}.md`));
  put(root, `wiki/topic/${name}.md`, page(title, `${title}的說明。`, `raw/${name}.md#1`));
  ok(ingestCommit(root));
}

function edit(root, body, note) {
  put(root, 'wiki/topic/alpha.md', page('阿法', body));
  ok(editCommit(root, note));
}

test('kb merge：兩邊入庫不同的來源，自動接起來，索引、對應表、紀錄都完整', () => {
  const { a, b } = world();
  // 甲先入庫（還沒推送），這段期間乙入庫並推送：兩邊各自有新的變更
  ingest(a, 'gamma', '伽瑪');
  ingest(b, 'beta', '貝他');
  ok(pushKb(b));
  assert.match(pullKb(a).text, /kb merge start/);

  const started = ok(mergeStart(a));
  assert.match(started.text, /本機 1 筆變更、共享位置 1 筆變更/);
  assert.match(started.text, /兩邊沒有改到同一個檔案[\s\S]*下一步：kb merge commit/);
  assert.equal(mergeInProgress(a), true);
  // 合併進行中不能開始入庫
  put(a, 'raw/extra.md', RAW_SPEC);
  assert.match(ingestStart(a, 'raw/extra.md').text, /目前有合併正在進行/);
  fs.rmSync(path.join(a, 'raw', 'extra.md'));

  const done = ok(mergeCommit(a));
  assert.match(done.text, /已完成合併[\s\S]*直接採用共享位置的檔案：2 個[\s\S]*下一步：kb push/);
  assert.equal(mergeInProgress(a), false);
  assert.ok(exists(a, 'wiki/topic/beta.md') && exists(a, 'wiki/topic/gamma.md'));
  assert.deepEqual(Object.keys(readProvenance(a).sources).sort(), ['raw/beta.md', 'raw/gamma.md', 'raw/spec.md']);
  assert.deepEqual(readProvenance(a).sources['raw/beta.md'].pages, ['topic/beta']);
  const log = read(a, 'log.md');
  assert.match(log, /ingest \| raw\/beta\.md[\s\S]*ingest \| raw\/gamma\.md[\s\S]*merge \| 共享位置的 1 筆變更/);
  assert.match(read(a, 'index.md'), /topic\/beta[\s\S]*topic\/gamma/);
  assert.deepEqual(checkKb(a).issues.filter((i) => i.level === 'error'), []);
  assert.equal(git(a, ['status', '--porcelain']).stdout, '');
  assert.equal(git(a, ['rev-list', '--parents', '-n', '1', 'HEAD']).stdout.trim().split(' ').length, 3, '合併的 commit 有兩個上一筆');

  // 推送後，乙直接取得就一致
  ok(pushKb(a));
  assert.match(ok(pullKb(b)).text, /已取得/);
  assert.ok(exists(b, 'wiki/topic/gamma.md'));
  assert.deepEqual(checkKb(b).issues.filter((i) => i.level === 'error'), []);
});

test('kb merge：兩邊改了同一頁，列為待處理；看三個版本、寫回合併後的內容', () => {
  const { a, b } = world();
  edit(b, '原本的內容。\n\n乙補充的時序說明。', '乙補時序');
  ok(pushKb(b));
  edit(a, '原本的內容。\n\n甲新增的腳位表。', '甲加腳位表');

  const started = ok(mergeStart(a));
  assert.match(started.text, /兩邊都動過的項目：1 個（待處理 1 個）/);
  assert.match(started.text, /\[待處理\] 頁面 topic\/alpha：本機改過，共享位置改過（tester，\d{4}-\d\d-\d\d）/);
  assert.match(started.text, /kb merge show topic\/alpha base[\s\S]*kb merge resolve topic\/alpha[\s\S]*kb merge take topic\/alpha mine/);
  // 工作區先放本機的版本，沒有衝突記號
  assert.match(read(a, 'wiki/topic/alpha.md'), /甲新增的腳位表/);
  assert.doesNotMatch(read(a, 'wiki/topic/alpha.md'), /<<<<<<<|乙補充/);
  assert.match(mergeShow(a, 'topic/alpha', 'base').text, /原本的內容。\n\n## 相關頁面/);
  assert.match(mergeShow(a, 'topic/alpha', 'mine').text, /甲新增的腳位表/);
  assert.match(mergeShow(a, 'topic/alpha', 'theirs').text, /乙補充的時序說明/);
  assert.match(mergeShow(a, 'topic/alpha', 'both').text, /要指定看哪一個版本/);
  const status = JSON.parse(mergeStatus(a, { json: true }).text);
  assert.equal(status.active, true);
  assert.deepEqual(status.conflicts.map((c) => [c.id, c.kind, c.mine, c.theirs, c.status]), [['topic/alpha', 'page', 'modified', 'modified', 'pending']]);

  // 還沒處理完不能 commit；有衝突記號不能標記完成
  const early = mergeCommit(a);
  assert.equal(early.code, 1);
  assert.match(early.text, /還有 1 個項目沒有處理/);
  put(a, 'wiki/topic/alpha.md', '<<<<<<< HEAD\n甲\n=======\n乙\n>>>>>>> theirs\n');
  assert.match(mergeResolve(a, 'topic/alpha').text, /還有衝突記號/);
  assert.match(mergeResolve(a, 'topic/nope').text, /不在兩邊都動過的項目裡[\s\S]*topic\/alpha/);

  put(a, 'wiki/topic/alpha.md', page('阿法', '原本的內容。\n\n甲新增的腳位表。\n\n乙補充的時序說明。'));
  assert.match(ok(mergeResolve(a, 'topic/alpha')).text, /已標記為合併完成。還有 0 個待處理。\n下一步：kb merge commit/);
  const done = ok(mergeCommit(a));
  assert.match(done.text, /合併成一頁：topic\/alpha/);
  const merged = read(a, 'wiki/topic/alpha.md');
  assert.match(merged, /甲新增的腳位表。\n\n乙補充的時序說明。/);
  assert.match(merged, /^updated: \d{4}-\d\d-\d\d$/m);
  assert.deepEqual(checkKb(a).issues.filter((i) => i.level === 'error'), []);
  ok(pushKb(a));
});

test('kb merge：整個採用其中一邊、一邊刪除一邊修改、放棄合併', () => {
  const { a, b } = world();
  ingest(a, 'gamma', '伽瑪');
  ok(pushKb(a));
  ok(pullKb(b));
  // 乙改了 alpha、刪掉 gamma；甲改了 alpha 與 gamma
  edit(b, '乙的版本。', '乙改寫');
  fs.rmSync(path.join(b, 'wiki', 'topic', 'gamma.md'));
  ok(editCommit(b, '乙刪掉 gamma'));
  ok(pushKb(b));
  edit(a, '甲的版本。', '甲改寫');
  put(a, 'wiki/topic/gamma.md', page('伽瑪', '甲補充的內容。', 'raw/gamma.md#1'));
  ok(editCommit(a, '甲補 gamma'));
  const before = git(a, ['rev-parse', 'HEAD']).stdout.trim();

  const started = ok(mergeStart(a));
  assert.match(started.text, /頁面 topic\/gamma：本機改過，共享位置刪除/);
  assert.match(mergeShow(a, 'topic/gamma', 'theirs').text, /這一邊把它刪掉了/);
  // 放棄：回到合併之前，本機的變更都還在
  assert.match(ok(mergeAbort(a)).text, /已放棄合併/);
  assert.equal(git(a, ['rev-parse', 'HEAD']).stdout.trim(), before);
  assert.equal(git(a, ['status', '--porcelain']).stdout, '');
  assert.match(read(a, 'wiki/topic/alpha.md'), /甲的版本/);
  assert.match(mergeAbort(a).text, /目前沒有合併在進行/);

  ok(mergeStart(a));
  assert.match(mergeTake(a, 'topic/alpha', 'ours').text, /要指定採用哪一邊/);
  assert.match(ok(mergeTake(a, 'topic/alpha', 'theirs')).text, /採用共享位置的版本。還有 1 個待處理/);
  assert.match(read(a, 'wiki/topic/alpha.md'), /乙的版本/);
  assert.match(mergeResolve(a, 'topic/gamma').text, /已標記為合併完成/, '本機的版本留著，直接標記也可以');
  assert.match(ok(mergeTake(a, 'wiki/topic/gamma.md', 'theirs')).text, /這一邊把它刪掉了，所以合併後沒有這個檔案/);
  assert.equal(exists(a, 'wiki/topic/gamma.md'), false);
  const done = ok(mergeCommit(a));
  assert.match(done.text, /採用共享位置的版本：topic\/alpha、topic\/gamma/);
  assert.deepEqual(readProvenance(a).sources['raw/gamma.md'].pages, []);
  assert.deepEqual(checkKb(a).issues.filter((i) => i.level === 'error'), []);
});

test('kb merge：不需要合併、沒有共享位置、有未 commit 的變更', () => {
  const { a, b } = world();
  assert.match(mergeStart(a).text, /共享位置沒有新的變更，不需要合併/);
  assert.match(mergeStatus(a).text, /目前沒有合併在進行/);
  assert.match(mergeCommit(a).text, /目前沒有合併在進行/);
  ingest(b, 'beta', '貝他');
  ok(pushKb(b));
  assert.match(mergeStart(a).text, /本機沒有自己的新變更，直接取得就可以：kb pull/);
  put(a, 'wiki/topic/wip.md', page('未完成', '還沒 commit。'));
  assert.match(mergeStart(a).text, /工作區有尚未 commit 的變更/);
});

test('kb merge：檢索測試兩邊的題目都保留；對應表與紀錄的合併規則', () => {
  const { a, b } = world();
  ingest(a, 'gamma', '伽瑪');
  ok(queryTestAdd(a, { terms: '伽瑪', expect: 'topic/gamma', rank: 3 }));
  ok(queryTestAdd(b, { terms: '阿法', expect: 'topic/alpha', rank: 3 }));
  ingest(b, 'beta', '貝他');
  ok(pushKb(b));
  ok(mergeStart(a));
  ok(mergeCommit(a));
  assert.deepEqual(readQueryTests(a).tests.map((t) => t.expect[0]).sort(), ['topic/alpha', 'topic/gamma']);

  const ing = (id) => ({ id, date: '2026-12-01', hash: `sha256:${id}`, created: [], updated: [], deleted: [] });
  const merged = mergeProvenance(
    { sources: { 'raw/x.md': { hash: 'sha256:2', pages: [], ingests: [ing('1'), ing('3')] }, 'raw/mine.md': { hash: 'h', pages: [], ingests: [ing('5')] } } },
    { sources: { 'raw/x.md': { hash: 'sha256:1', pages: [], ingests: [ing('1'), ing('2')] } } },
  );
  assert.deepEqual(merged.sources['raw/x.md'].ingests.map((i) => i.id), ['1', '2', '3']);
  assert.equal(merged.sources['raw/x.md'].hash, 'sha256:3');
  assert.deepEqual(Object.keys(merged.sources).sort(), ['raw/mine.md', 'raw/x.md']);
  assert.equal(mergeLog('# 紀錄\n\n## [d] 共同\n\n## [d] 甲的\n', '# 紀錄\n\n## [d] 共同\n\n## [d] 乙的\n'), '# 紀錄\n\n## [d] 共同\n\n## [d] 乙的\n\n## [d] 甲的\n');
  assert.deepEqual(mergeQueryTests({ tests: [{ terms: ['a'], expect: ['x/y'], max_rank: 3 }] }, { tests: [{ terms: ['a'], expect: ['x/y'], max_rank: 3 }] }).length, 1);
});

test('kb merge：在另外開的工作區裡（分支只存在本機）也和共享位置的分支合併', () => {
  const { base, a, b } = world();
  ingest(a, 'gamma', '伽瑪');
  ingest(b, 'beta', '貝他');
  ok(pushKb(b));
  const tree = path.join(base, 'tree');
  assert.ok(git(a, ['worktree', 'add', '-q', '-b', 'work/merge', tree]).ok);
  assert.match(ok(mergeStart(tree)).text, /本機 1 筆變更、共享位置 1 筆變更/);
  ok(mergeCommit(tree));
  assert.ok(exists(tree, 'wiki/topic/beta.md') && exists(tree, 'wiki/topic/gamma.md'));
  // 主工作區用快轉接上，然後推送
  assert.ok(git(a, ['merge', '-q', '--ff-only', 'work/merge']).ok);
  ok(pushKb(a));
});
