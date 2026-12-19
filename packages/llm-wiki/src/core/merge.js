// kb merge：本機與共享位置各自有新的變更時，把兩邊接起來。
//
// 直接用 git merge 一定會衝突：索引、來源對應表、log、檢索測試是產生出來的檔案，兩邊各自入庫後內容必然不同。
// 這裡的做法：
//   1. kb merge start    用 git 合併兩邊的檔案。只有一邊改過的頁面直接採用；兩邊都改過的頁面列為「待處理」，
//                        工作區先放本機的版本。產生出來的檔案不算衝突，commit 時重新產生。
//   2. 處理每一個待處理的項目：
//        kb merge show <頁面> base|mine|theirs   看三個版本（分開前、本機、共享位置）
//        kb merge take <頁面或路徑> mine|theirs  整個採用其中一邊
//        kb merge resolve <頁面>                 把合併後的內容寫進頁面檔之後，標記為已處理
//   3. kb merge commit   檢查格式，合併來源對應表、log、檢索測試，重建索引，建立一筆合併的 commit
//      kb merge abort    放棄，回到合併之前
//
// 合併進行中的狀態放在 git 的資料夾裡（不會進 commit）。合併的 commit 不能用 kb undo 撤銷。

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { formatReport } from './check.js';
import { changes, git, hasIdentity, headShort, isRepoRoot } from './git.js';
import { pageIdToPath, pathToPageId } from './ids.js';
import { buildSearchIndex, writeIndexes } from './indexgen.js';
import { LOG_PATH, STATE_PATH, appendLog, today } from './init.js';
import { stampUpdated } from './ingest.js';
import { loadKb } from './kb.js';
import { lockedError } from './maintainkey.js';
import { PROVENANCE_PATH, emptyProvenance, hashFile, refreshPages, writeProvenance } from './provenance.js';
import { QUERY_TESTS_PATH, describeFailure, runQueryTests, writeQueryTests } from './querytest.js';
import { remoteStatus, sharedBranch } from './remote.js';

const STATE_FILE = 'kb-merge.json';
const GENERATED = ['index.md', '.kb/search-index.json', PROVENANCE_PATH, LOG_PATH, QUERY_TESTS_PATH];
const SIDES = { base: '分開之前', mine: '本機', theirs: '共享位置' };
const MARKERS = /^(<{7}|={7}|>{7})( |$)/m;
const fail = (message, next) => ({ code: 1, text: `[錯誤] ${message}${next ? `\n  下一步：${next}` : ''}` });
const abs = (root, rel) => path.join(root, ...rel.split('/'));
const lastLine = (s) => s.split('\n').filter(Boolean).pop() ?? '';

function statePath(root) {
  const dir = git(root, ['rev-parse', '--absolute-git-dir']).stdout.trim();
  return path.join(dir, STATE_FILE);
}

function readState(root) {
  const file = statePath(root);
  return fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : null;
}

const writeState = (root, state) => fs.writeFileSync(statePath(root), `${JSON.stringify(state, null, 2)}\n`);
const clearState = (root) => fs.rmSync(statePath(root), { force: true });

/** 有沒有合併正在進行。其他會建立 commit 的指令用它來擋。 */
export function mergeInProgress(root) {
  return isRepoRoot(root) && fs.existsSync(statePath(root));
}

function mergeId() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}-${crypto.randomBytes(2).toString('hex')}`;
}

const REF = { base: (s) => s.base, mine: () => 'HEAD', theirs: () => 'MERGE_HEAD' };
const hasAt = (root, ref, rel) => git(root, ['cat-file', '-e', `${ref}:${rel}`]).ok;
const textAt = (root, ref, rel) => {
  const r = git(root, ['show', `${ref}:${rel}`]);
  return r.ok ? r.stdout : null;
};

/** 還沒合併完的路徑 → 兩邊各自對它做了什麼。 */
function unmerged(root) {
  const stages = new Map();
  for (const line of git(root, ['ls-files', '-u', '-z']).stdout.split('\0')) {
    const m = /^\d+ [0-9a-f]+ ([123])\t(.+)$/.exec(line);
    if (!m) continue;
    if (!stages.has(m[2])) stages.set(m[2], new Set());
    stages.get(m[2]).add(m[1]);
  }
  const what = (has, base) => (has ? (base ? 'modified' : 'added') : 'deleted');
  return [...stages].map(([rel, s]) => ({ path: rel, mine: what(s.has('2'), s.has('1')), theirs: what(s.has('3'), s.has('1')) }));
}

/** 把工作區的這個檔案換成其中一邊的版本（那一邊刪掉了就刪掉）。 */
function putSide(root, rel, side, state) {
  if (!hasAt(root, REF[side](state), rel)) {
    fs.rmSync(abs(root, rel), { force: true });
    return;
  }
  const r = git(root, ['checkout', side === 'mine' ? '--ours' : '--theirs', '--', rel]);
  if (!r.ok) throw new Error(`無法取出 ${rel} 的${SIDES[side]}版本：${lastLine(r.stderr)}`);
}

function describe(c) {
  const word = { modified: '改過', added: '新增', deleted: '刪除' };
  const label = c.kind === 'page' ? `頁面 ${c.id}` : c.path;
  const by = c.theirsBy ? `（${c.theirsBy}，${c.theirsDate}）` : '';
  return `${label}：本機${word[c.mine]}，共享位置${word[c.theirs]}${by}`;
}

const pending = (state) => state.conflicts.filter((c) => c.status === 'pending');

function nextSteps(state) {
  const todo = pending(state);
  if (todo.length === 0) return ['下一步：kb merge commit'];
  const first = todo[0];
  const name = first.kind === 'page' ? first.id : first.path;
  const lines = ['每個待處理的項目擇一處理：'];
  if (todo.some((c) => c.kind === 'page' && c.mine !== 'deleted' && c.theirs !== 'deleted')) {
    lines.push(
      `- 合併成一頁：用 kb merge show ${name} base、mine、theirs 看三個版本，把合併後的整頁寫回頁面檔，再執行 kb merge resolve ${name}`,
      '  兩邊新增的內容都要保留；互相矛盾時以來源檔為準。工作區的頁面檔目前是本機的版本。',
    );
  }
  lines.push(`- 整個採用其中一邊：kb merge take ${name} mine 或 kb merge take ${name} theirs`, '全部處理完後執行：kb merge commit；放棄合併：kb merge abort');
  return lines;
}

/** kb merge start：開始合併共享位置的變更。 */
export function mergeStart(root) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  if (mergeInProgress(root)) return fail('已經有合併正在進行', '看目前的狀況：kb merge status；放棄：kb merge abort');
  if (fs.existsSync(abs(root, STATE_PATH))) return fail('目前有來源正在處理中', '先完成它：kb ingest commit；或放棄它：kb ingest abort');
  if (changes(root).length) return fail('工作區有尚未 commit 的變更', '先完成（kb ingest commit 或 kb commit "說明"）或還原，再執行 kb merge start');
  if (!hasIdentity(root)) return fail('git 還沒設定使用者名稱與信箱，無法建立 commit', '請使用者先執行：git config --global user.name "姓名" 與 git config --global user.email "信箱"');
  const blocked = lockedError(root, '合併');
  if (blocked) return blocked;
  // 先取得共享位置的最新狀態，再決定要和哪個分支比（在另外開的工作區裡，目前的分支只存在本機）。
  const probe = remoteStatus(root);
  if (!probe.origin) return fail('這個知識庫還沒有設定共享位置，沒有要合併的對象');
  const branch = sharedBranch(root);
  const st = probe.reachable ? remoteStatus(root, { fetch: false, branch }) : probe;
  st.reachable = probe.reachable;
  st.error = probe.error;
  if (!st.reachable) return fail(`連不到共享位置 ${st.origin}（${st.error}）`, '確認共享資料夾連得上再試一次');
  if (st.behind === 0) return { code: 0, text: `共享位置沒有新的變更，不需要合併。${st.ahead ? `本機有 ${st.ahead} 筆變更尚未推送：kb push` : ''}` };
  if (st.ahead === 0) return { code: 0, text: `本機沒有自己的新變更，直接取得就可以：kb pull（共享位置有 ${st.behind} 筆新變更）` };

  const theirs = `origin/${branch}`;
  const base = git(root, ['merge-base', 'HEAD', theirs]).stdout.trim();
  if (!base) return fail('本機與共享位置沒有共同的起點，無法合併', '確認這個工作複本是從這個共享位置取得的');
  const changedByThem = git(root, ['diff', '--name-only', '-z', base, theirs]).stdout.split('\0').filter(Boolean);
  const changedByMe = new Set(git(root, ['diff', '--name-only', '-z', base, 'HEAD']).stdout.split('\0').filter(Boolean));

  const merged = git(root, ['merge', '--no-commit', '--no-ff', theirs]);
  if (!git(root, ['rev-parse', '-q', '--verify', 'MERGE_HEAD']).ok) {
    return fail(`git 無法開始合併：${lastLine(merged.stderr) || lastLine(merged.stdout)}`, '請維護者檢查 git 狀態');
  }
  const state = { id: mergeId(), base, mineCount: st.ahead, theirsCount: st.behind, conflicts: [], adopted: [] };
  try {
    for (const item of unmerged(root)) {
      if (GENERATED.includes(item.path)) continue;
      const id = item.path.startsWith('wiki/') ? pathToPageId(item.path) : null;
      const who = git(root, ['log', '-1', '--format=%an%x09%ad', '--date=short', `${base}..MERGE_HEAD`, '--', item.path]).stdout.trim().split('\t');
      state.conflicts.push({ ...item, id, kind: id ? 'page' : 'file', status: 'pending', how: null, theirsBy: who[0] || '', theirsDate: who[1] || '' });
      // 工作區不留衝突記號：先放本機的版本（本機刪掉了就放共享位置的），等使用者或 AI 決定。
      putSide(root, item.path, item.mine === 'deleted' ? 'theirs' : 'mine', state);
    }
  } catch (err) {
    git(root, ['merge', '--abort']);
    return fail(err.message, '合併已經取消，沒有動到任何東西');
  }
  const conflicted = new Set(state.conflicts.map((c) => c.path));
  state.adopted = changedByThem.filter((p) => !GENERATED.includes(p) && !conflicted.has(p) && !changedByMe.has(p)).sort();
  writeState(root, state);
  return { code: 0, text: statusText(state, '已開始合併。') };
}

function statusText(state, lead) {
  const pages = state.adopted.filter((p) => p.startsWith('wiki/')).length;
  const out = [
    `${lead}本機 ${state.mineCount} 筆變更、共享位置 ${state.theirsCount} 筆變更。`,
    `直接採用共享位置的檔案：${state.adopted.length} 個（其中頁面 ${pages} 頁）。索引、來源對應表、紀錄會在 commit 時重新產生。`,
  ];
  if (state.conflicts.length === 0) out.push('兩邊沒有改到同一個檔案。');
  else {
    out.push('', `兩邊都動過的項目：${state.conflicts.length} 個（待處理 ${pending(state).length} 個）`);
    for (const c of state.conflicts) {
      const done = { mine: '已採用本機的版本', theirs: '已採用共享位置的版本', merged: '已合併' }[c.how];
      out.push(`- [${c.status === 'pending' ? '待處理' : done}] ${describe(c)}`);
    }
  }
  out.push('', ...nextSteps(state));
  return out.join('\n');
}

/** kb merge status：目前的合併狀況。 */
export function mergeStatus(root, { json = false } = {}) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const state = mergeInProgress(root) ? readState(root) : null;
  if (json) return { code: 0, text: JSON.stringify(state ? { active: true, ...state } : { active: false }) };
  if (!state) return { code: 0, text: '目前沒有合併在進行。' };
  return { code: 0, text: statusText(state, '合併進行中。') };
}

function findConflict(state, arg) {
  const name = String(arg ?? '').replaceAll('\\', '/').replace(/^wiki\/(.+)\.md$/, '$1');
  return state.conflicts.find((c) => c.id === name || c.path === name || c.path === String(arg ?? '').replaceAll('\\', '/')) ?? null;
}

function needState(root) {
  if (!isRepoRoot(root)) return { error: fail(`${root} 不是 git repo`) };
  if (!mergeInProgress(root)) return { error: fail('目前沒有合併在進行', '開始合併：kb merge start') };
  return { state: readState(root) };
}

const names = (state) => state.conflicts.map((c) => c.id ?? c.path).join('、') || '（沒有）';

/** kb merge show <頁面> <base|mine|theirs>：看其中一個版本。 */
export function mergeShow(root, arg, side) {
  const { state, error } = needState(root);
  if (error) return error;
  if (!SIDES[side]) return fail('要指定看哪一個版本', 'kb merge show <頁面代號> base（分開之前）、mine（本機）或 theirs（共享位置）');
  // 不限於待處理的項目：合併時常要對照其他頁面在各個版本的樣子。
  const conflict = findConflict(state, arg);
  const rel = conflict?.path ?? (pageIdToPath(String(arg ?? '')) || String(arg ?? ''));
  if (!rel) return fail('沒有指定頁面', 'kb merge show <頁面代號> mine');
  const text = textAt(root, REF[side](state), rel);
  if (text === null) return { code: 0, text: `（${SIDES[side]}的版本沒有 ${rel}：${side === 'base' ? '當時還沒有這個檔案' : '這一邊把它刪掉了，或沒有這個檔案'}）` };
  return { code: 0, text };
}

/** kb merge take <頁面或路徑> <mine|theirs>：整個採用其中一邊。 */
export function mergeTake(root, arg, side) {
  const { state, error } = needState(root);
  if (error) return error;
  const conflict = findConflict(state, arg);
  if (!conflict) return fail(`「${arg ?? ''}」不在兩邊都動過的項目裡`, `可以指定的項目：${names(state)}`);
  if (side !== 'mine' && side !== 'theirs') return fail('要指定採用哪一邊', `kb merge take ${conflict.id ?? conflict.path} mine（本機）或 theirs（共享位置）`);
  try {
    putSide(root, conflict.path, side, state);
  } catch (err) {
    return fail(err.message);
  }
  Object.assign(conflict, { status: 'resolved', how: side });
  writeState(root, state);
  const result = conflict[side] === 'deleted' ? '（這一邊把它刪掉了，所以合併後沒有這個檔案）' : '';
  return { code: 0, text: [`${conflict.id ?? conflict.path}：採用${SIDES[side]}的版本${result}。還有 ${pending(state).length} 個待處理。`, ...nextSteps(state)].join('\n') };
}

/** kb merge resolve <頁面>：頁面檔已經寫成合併後的內容，標記為已處理。 */
export function mergeResolve(root, arg) {
  const { state, error } = needState(root);
  if (error) return error;
  const conflict = findConflict(state, arg);
  if (!conflict) return fail(`「${arg ?? ''}」不在兩邊都動過的項目裡`, `可以指定的項目：${names(state)}`);
  if (conflict.kind !== 'page') return fail(`${conflict.path} 不是頁面，不能合併內容`, `整個採用其中一邊：kb merge take ${conflict.path} mine 或 theirs`);
  const file = abs(root, conflict.path);
  if (!fs.existsSync(file)) return fail(`找不到頁面檔 ${conflict.path}`, `把合併後的整頁寫進這個檔案；要刪除這一頁，改用 kb merge take ${conflict.id} 指定刪掉它的那一邊`);
  if (MARKERS.test(fs.readFileSync(file, 'utf8'))) return fail(`${conflict.path} 裡還有衝突記號（<<<<<<<、=======、>>>>>>>）`, '把它們和不要的內容刪掉，留下合併後的內容，再執行一次');
  Object.assign(conflict, { status: 'resolved', how: 'merged' });
  writeState(root, state);
  return { code: 0, text: [`${conflict.id}：已標記為合併完成。還有 ${pending(state).length} 個待處理。`, ...nextSteps(state)].join('\n') };
}

/** kb merge abort：放棄合併，回到開始之前。 */
export function mergeAbort(root) {
  const { error } = needState(root);
  if (error) return error;
  const r = git(root, ['merge', '--abort']);
  if (!r.ok) {
    // 合併的狀態已經不在（例如被手動處理過）：把工作區還原到最後一筆 commit。
    const reset = git(root, ['reset', '--hard', '-q', 'HEAD']);
    if (!reset.ok) return fail(`無法放棄合併：${lastLine(r.stderr)}`, '請維護者檢查 git 狀態');
  }
  clearState(root);
  return { code: 0, text: '已放棄合併，回到合併之前的狀態。本機的變更都還在。' };
}

// ---- 產生出來的檔案：兩邊的內容合起來 ----

function jsonAt(root, ref, rel) {
  const text = textAt(root, ref, rel);
  if (text === null) return null;
  try {
    return JSON.parse(text.replace(/^\ufeff/, ''));
  } catch {
    throw new Error(`${SIDES[ref === 'HEAD' ? 'mine' : 'theirs']}的 ${rel} 不是合法的 JSON`);
  }
}

/** 來源對應表：兩邊的來源與處理紀錄都保留。同一筆紀錄（id 相同）只留一筆，依時間排序。 */
export function mergeProvenance(mine, theirs) {
  const out = emptyProvenance();
  for (const source of new Set([...Object.keys(mine.sources), ...Object.keys(theirs.sources)])) {
    const seen = new Map();
    for (const side of [theirs, mine]) for (const ing of side.sources[source]?.ingests ?? []) if (!seen.has(ing.id)) seen.set(ing.id, ing);
    const ingests = [...seen.values()].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    out.sources[source] = { hash: ingests.at(-1)?.hash ?? mine.sources[source]?.hash ?? theirs.sources[source]?.hash, pages: [], ingests };
  }
  return out;
}

/** 紀錄檔是一段一段往後加的：以共享位置的為底，接上本機有、共享位置沒有的段落。 */
export function mergeLog(mine, theirs) {
  const split = (text) => (text ?? '').replace(/\r\n/g, '\n').split(/\n(?=## \[)/).map((part) => part.replace(/\n*$/, ''));
  const [head, ...theirSections] = split(theirs ?? mine);
  const known = new Set(theirSections);
  const extra = split(mine).slice(1).filter((section) => !known.has(section));
  return `${[head, ...theirSections, ...extra].join('\n\n')}\n`;
}

/** 檢索測試：兩邊的題目都保留，一樣的只留一題。 */
export function mergeQueryTests(mine, theirs) {
  const seen = new Set();
  const out = [];
  for (const test of [...(theirs?.tests ?? []), ...(mine?.tests ?? [])]) {
    const key = JSON.stringify([test.terms, test.expect, test.max_rank]);
    if (!seen.has(key)) out.push(test);
    seen.add(key);
  }
  return out;
}

/** kb merge commit：全部處理完之後，檢查、重新產生索引與對應表，建立合併的 commit。 */
export function mergeCommit(root) {
  const { state, error } = needState(root);
  if (error) return error;
  const todo = pending(state);
  if (todo.length) {
    return { code: 1, text: [`[錯誤] 還有 ${todo.length} 個項目沒有處理：`, ...todo.map((c) => `- ${describe(c)}`), '', ...nextSteps(state)].join('\n') };
  }
  const again = '修正後再執行：kb merge commit';
  let prov;
  let tests;
  let log;
  try {
    prov = mergeProvenance(jsonAt(root, 'HEAD', PROVENANCE_PATH) ?? emptyProvenance(), jsonAt(root, 'MERGE_HEAD', PROVENANCE_PATH) ?? emptyProvenance());
    tests = mergeQueryTests(jsonAt(root, 'HEAD', QUERY_TESTS_PATH), jsonAt(root, 'MERGE_HEAD', QUERY_TESTS_PATH));
    log = mergeLog(textAt(root, 'HEAD', LOG_PATH), textAt(root, 'MERGE_HEAD', LOG_PATH));
  } catch (err) {
    return fail(err.message, '請維護者檢查這個檔案；放棄合併：kb merge abort');
  }

  const kb = loadKb(root, { draftPaths: new Set(state.conflicts.filter((c) => c.how === 'merged').map((c) => c.path)) });
  if (!kb.meta) return fail('kb.json 不合格，無法完成合併', '執行 kb check 看詳細原因');
  // 索引此時還是合併前的樣子，一定過期：等一下會重新產生，不算問題。
  const issues = kb.issues.filter((i) => i.code !== 'index-stale' && !GENERATED.includes(i.file));
  // 預期頁面在合併後已經不存在的題目不再適用。
  tests = tests.map((t) => ({ ...t, expect: t.expect.filter((id) => kb.pages.has(id)) })).filter((t) => t.expect.length > 0);
  if (!issues.some((i) => i.level === 'error')) {
    for (const r of runQueryTests(buildSearchIndex(kb), tests).filter((x) => !x.ok)) {
      issues.push({
        level: 'error', code: 'query-test', file: QUERY_TESTS_PATH, line: null, message: `檢索測試沒過。${describeFailure(r)}`,
        example: '在預期頁面的 keywords 或 aliases 補上這些關鍵字', next: again,
      });
    }
  }
  if (issues.some((i) => i.level === 'error')) {
    for (const i of issues) if (i.level === 'error') i.next = again;
    return { code: 1, text: `${formatReport(issues, '')}\n\n還沒有完成合併。直接修改有問題的頁面檔，然後再執行：kb merge commit` };
  }

  const date = today();
  for (const c of state.conflicts.filter((x) => x.how === 'merged')) {
    fs.writeFileSync(abs(root, c.path), stampUpdated(fs.readFileSync(abs(root, c.path), 'utf8'), date));
  }
  // 兩邊都動過同一份來源檔時，以合併後實際留下的內容為準。
  for (const [source, entry] of Object.entries(prov.sources)) if (fs.existsSync(abs(root, source))) entry.hash = hashFile(abs(root, source));
  fs.mkdirSync(abs(root, '.kb'), { recursive: true });
  fs.writeFileSync(abs(root, LOG_PATH), log);
  if (tests.length || fs.existsSync(abs(root, QUERY_TESTS_PATH))) writeQueryTests(root, tests);
  const final = loadKb(root);
  writeIndexes(final);
  writeProvenance(root, refreshPages(prov, final.pages));

  const count = (how) => state.conflicts.filter((c) => c.how === how).length;
  const summary = [
    `- 本機 ${state.mineCount} 筆變更、共享位置 ${state.theirsCount} 筆變更`,
    `- 直接採用共享位置的檔案：${state.adopted.length} 個`,
    count('merged') ? `- 合併成一頁：${state.conflicts.filter((c) => c.how === 'merged').map((c) => c.id).join('、')}` : null,
    count('mine') ? `- 採用本機的版本：${state.conflicts.filter((c) => c.how === 'mine').map((c) => c.id ?? c.path).join('、')}` : null,
    count('theirs') ? `- 採用共享位置的版本：${state.conflicts.filter((c) => c.how === 'theirs').map((c) => c.id ?? c.path).join('、')}` : null,
  ].filter(Boolean);
  appendLog(root, `merge | 共享位置的 ${state.theirsCount} 筆變更`, [...summary, `- id：${state.id}`]);

  const message = `merge: 共享位置的 ${state.theirsCount} 筆變更 [${state.id}]`;
  const added = git(root, ['add', '-A']);
  const r = added.ok ? git(root, ['commit', '-q', '-m', message]) : added;
  if (!r.ok) return fail(`git commit 失敗：${lastLine(r.stderr)}`, '頁面檔案都還在。請維護者排除 git 問題後再執行：kb merge commit；放棄合併：kb merge abort');
  clearState(root);
  const out = ['已完成合併。', ...summary, `- commit：${headShort(root)}（${message}）`];
  const warns = final.issues.filter((i) => i.level === 'warn');
  if (warns.length) out.push('', `有 ${warns.length} 個警告（不影響這次 commit）：`, ...warns.map((i) => `- ${i.file}：${i.message}`));
  out.push('', '下一步：kb push，其他人才看得到。這筆合併不能用 kb undo 撤銷。');
  return { code: 0, text: out.join('\n') };
}
