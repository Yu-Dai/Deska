// kb source remove：把一份來源從知識庫移除。一份來源一筆 commit。
//
// 流程：先把出自這份來源的內容從頁面拿掉（只引用它的頁面刪除；還引用其他來源的頁面，拿掉出自它的內容與 sources 裡的引用），
// 再執行這個指令。指令檢查沒有任何頁面還引用它、知識庫格式合格，然後刪除來源檔、清掉對應表裡的紀錄、
// 拿掉不再適用的檢索測試題與沒人用的圖片、重建索引，連同頁面的變更一起 commit。
// 還有頁面引用時不會動任何東西，只列出要處理的頁面：所以也可以先執行一次，看要改哪些頁面。
//
// 這筆 commit 不能用 kb undo 撤銷（來源的處理紀錄已經移除）。要找回內容，把來源檔放回 raw/ 重新 ingest。

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { formatReport } from './check.js';
import { changes, git, hasIdentity, headShort, isRepoRoot } from './git.js';
import { pathToPageId } from './ids.js';
import { buildSearchIndex, writeIndexes } from './indexgen.js';
import { LOG_PATH, STATE_PATH, appendLog, today } from './init.js';
import { stampUpdated } from './ingest.js';
import { loadKb } from './kb.js';
import { PROVENANCE_PATH, readProvenance, refreshPages, writeProvenance } from './provenance.js';
import { QUERY_TESTS_PATH, describeFailure, readQueryTests, runQueryTests, writeQueryTests } from './querytest.js';

const PROTECTED = [LOG_PATH, PROVENANCE_PATH, QUERY_TESTS_PATH];
const IMAGE_RE = /!\[[^\]]*\]\((assets\/[^)\s#]+)/g;
const fail = (message, next) => ({ code: 1, text: `[錯誤] ${message}${next ? `\n  下一步：${next}` : ''}` });
const abs = (root, rel) => path.join(root, ...rel.split('/'));

function normalizeSource(arg) {
  let s = String(arg ?? '').trim().split('\\').join('/').replace(/^\.\//, '');
  if (s && !s.startsWith('raw/')) s = `raw/${s}`;
  return s;
}

function removeId() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}-${crypto.randomBytes(2).toString('hex')}`;
}

/** 這次變更之前，被改動或刪除的頁面用到的圖片。 */
function imagesBefore(root, pageChanges) {
  const found = new Set();
  for (const c of pageChanges.filter((x) => x.kind !== 'added')) {
    const old = git(root, ['show', `HEAD:${c.path}`]);
    if (old.ok) for (const m of old.stdout.matchAll(IMAGE_RE)) found.add(m[1]);
  }
  return found;
}

/**
 * @param {string} root
 * @param {string} sourceArg 來源檔，例如 raw/spec.md
 * @returns {{ code: number, text: string }}
 */
export function sourceRemove(root, sourceArg) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo。移除來源需要 git 來記錄變更`);
  const source = normalizeSource(sourceArg);
  const cmd = `kb source remove ${source}`;
  if (!source || source.split('/').some((s) => s === '..' || s === '.' || s === '')) {
    return fail(`來源路徑「${sourceArg ?? ''}」不合法`, '路徑從知識庫根目錄寫起，例如 kb source remove raw/spec.md');
  }
  if (fs.existsSync(abs(root, STATE_PATH))) return fail('目前有來源正在處理中', '先完成它：kb ingest commit；或放棄它：kb ingest abort。之後再移除來源');
  const prov = readProvenance(root);
  const onDisk = fs.existsSync(abs(root, source)) && fs.statSync(abs(root, source)).isFile();
  if (!onDisk && !prov.sources[source]) {
    return fail(`知識庫裡沒有來源 ${source}`, `確認路徑。處理過的來源：${Object.keys(prov.sources).sort().join('、') || '（沒有）'}`);
  }
  if (!hasIdentity(root)) return fail('git 還沒設定使用者名稱與信箱，無法建立 commit', '請使用者先執行：git config --global user.name "姓名" 與 git config --global user.email "信箱"');

  const ch = changes(root);
  const again = `修正後再執行：${cmd}`;
  const touched = ch.filter((c) => PROTECTED.includes(c.path));
  if (touched.length) {
    return fail(`這些檔案只能由 kb 指令寫入，不可以手動修改：${touched.map((c) => c.path).join('、')}`, `還原它們：git checkout HEAD -- ${touched.map((c) => c.path).join(' ')}\n  ${again}`);
  }
  const rawEdited = ch.filter((c) => c.path.startsWith('raw/') && c.path !== source);
  if (rawEdited.length) {
    return fail(`raw/ 裡有其他來源檔被新增、修改或刪除：${rawEdited.map((c) => c.path).join('、')}`, `移除來源時不能同時動其他來源。先還原或另外處理它們，再執行：${cmd}`);
  }

  const pageChanges = ch.filter((c) => c.path.startsWith('wiki/'));
  const live = pageChanges.filter((c) => c.kind !== 'deleted');
  const kb = loadKb(root, { draftPaths: new Set(live.map((c) => c.path)) });
  if (!kb.meta) return fail('kb.json 不合格，無法移除來源', '執行 kb check 看詳細原因');

  // 還有頁面引用這份來源：列出要處理的頁面，什麼都不動
  const citing = [...kb.pages.values()].filter((p) => p.sources.some((s) => s.path === source));
  if (citing.length) {
    const sole = citing.filter((p) => p.sources.every((s) => s.path === source)).map((p) => p.id).sort();
    const shared = citing.filter((p) => !p.sources.every((s) => s.path === source)).map((p) => p.id).sort();
    const out = [`[錯誤] 還有 ${citing.length} 頁引用 ${source}，還不能移除。先處理這些頁面：`];
    if (sole.length) out.push(`- 只引用這份來源，刪除頁面檔（wiki/<代號>.md）：${sole.join('、')}`);
    if (shared.length) out.push(`- 還引用其他來源，拿掉出自這份來源的內容，並從 sources 與「來源」段落移除它的引用：${shared.join('、')}`);
    out.push('- 其他頁面連到被刪除頁面的 [[連結]] 也要拿掉', `  下一步：處理完後執行：${cmd}`);
    return { code: 1, text: out.join('\n') };
  }

  const issues = [...kb.issues];
  // 預期頁面已經不存在的檢索測試題不再適用：整題拿掉，或從預期清單拿掉那一頁
  const qt = readQueryTests(root);
  if (qt.error) return fail(qt.error, '請維護者還原這個檔案：git checkout HEAD -- .kb/query-tests.json');
  const tests = qt.tests.map((t) => ({ ...t, expect: t.expect.filter((id) => kb.pages.has(id)) })).filter((t) => t.expect.length > 0);
  const droppedTests = qt.tests.length - tests.length;
  if (!issues.some((i) => i.level === 'error')) {
    for (const r of runQueryTests(buildSearchIndex(kb), tests).filter((x) => !x.ok)) {
      issues.push({
        level: 'error', code: 'query-test', file: QUERY_TESTS_PATH, line: null, message: `檢索測試沒過。${describeFailure(r)}`,
        example: '在預期頁面的 keywords 或 aliases 補上這些關鍵字；這一題問的內容已經隨來源移除時，用 kb test 找到題號後執行 kb test remove <題號>', next: again,
      });
    }
  }
  if (issues.some((i) => i.level === 'error')) {
    for (const i of issues) if (i.level === 'error') i.next = again;
    return { code: 1, text: `${formatReport(issues, '')}\n\n沒有移除。頁面檔案都還在，直接修改有問題的檔案，然後再執行：${cmd}` };
  }

  // 通過：蓋 updated、刪來源檔與沒人用的圖片、更新測試題與對應表、重建索引、commit
  const date = today();
  for (const c of live) fs.writeFileSync(abs(root, c.path), stampUpdated(fs.readFileSync(abs(root, c.path), 'utf8'), date));
  const used = new Set([...kb.pages.values()].flatMap((p) => p.images.map((i) => i.path)));
  const images = [...imagesBefore(root, pageChanges)].filter((rel) => !used.has(rel) && fs.existsSync(abs(root, rel))).sort();
  for (const rel of images) fs.rmSync(abs(root, rel), { force: true });
  if (onDisk) fs.rmSync(abs(root, source), { force: true });
  if (tests.length !== qt.tests.length || tests.some((t, i) => t.expect.length !== qt.tests[i]?.expect.length)) writeQueryTests(root, tests);
  const final = loadKb(root);
  writeIndexes(final);
  delete prov.sources[source];
  writeProvenance(root, refreshPages(prov, final.pages));

  const ids = (kind) => pageChanges.filter((c) => c.kind === kind).map((c) => pathToPageId(c.path) ?? c.path).sort();
  const id = removeId();
  const summary = [
    ids('deleted').length ? `- 刪除 ${ids('deleted').length} 頁：${ids('deleted').join('、')}` : null,
    ids('modified').length ? `- 修改 ${ids('modified').length} 頁：${ids('modified').join('、')}` : null,
    ids('added').length ? `- 新增 ${ids('added').length} 頁：${ids('added').join('、')}` : null,
    images.length ? `- 刪除 ${images.length} 張不再使用的圖片：${images.join('、')}` : null,
    droppedTests ? `- 移除 ${droppedTests} 題不再適用的檢索測試` : null,
  ].filter(Boolean);
  appendLog(root, `remove | ${source}`, [...summary, `- id：${id}`]);

  const message = `remove: ${source} [${id}]`;
  // 一項一項加：其中某一項在這個知識庫裡不存在（例如沒有 assets/）時，git add 會整個失敗。
  for (const p of ['wiki', 'assets', source, 'index.md', LOG_PATH, '.kb']) git(root, ['add', '-A', '--', p]);
  const r = git(root, ['commit', '-q', '-m', message]);
  if (!r.ok) {
    git(root, ['reset', '-q']);
    git(root, ['checkout', '-q', 'HEAD', '--', LOG_PATH, PROVENANCE_PATH, QUERY_TESTS_PATH, source, ...images]);
    return fail(`git commit 失敗：${r.stderr}`, `頁面檔案都還在。請維護者排除 git 問題後再執行：${cmd}`);
  }
  const out = [`已移除來源：${source}`, ...summary, `- commit：${headShort(root)}（${message}）`];
  const warns = final.issues.filter((i) => i.level === 'warn');
  if (warns.length) out.push('', `有 ${warns.length} 個警告（不影響這次 commit）：`, ...warns.map((i) => `- ${i.file}：${i.message}`));
  out.push('', '這筆變更不能用 kb undo 撤銷。之後要找回內容，把來源檔放回 raw/ 再執行 kb ingest start。');
  return { code: 0, text: out.join('\n') };
}
