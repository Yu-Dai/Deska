// kb source rename：把一份處理過的來源改名，內容不變。一筆 commit。
//
// 用途：文件改版後檔名跟著變（spec_v1.md → spec_v2.md）。先用這個指令把來源改成新檔名，
// 再把新版內容放到新檔名、執行 kb ingest start：kb 會認得它是同一份來源的新版，只處理有變動的部分。
//
// 指令做的事：搬來源檔、把頁面裡引用舊檔名的地方改成新檔名、對應表的紀錄跟著搬（歷次 ingest 都保留）、重建索引。
// 頁面的內容與 updated 不變。要改回來就反過來再執行一次。

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { formatReport } from './check.js';
import { changes, git, hasIdentity, headShort, isRepoRoot } from './git.js';
import { writeIndexes } from './indexgen.js';
import { LOG_PATH, STATE_PATH, appendLog } from './init.js';
import { loadKb } from './kb.js';
import { readProvenance, refreshPages, writeProvenance } from './provenance.js';

const fail = (message, next) => ({ code: 1, text: `[錯誤] ${message}${next ? `\n  下一步：${next}` : ''}` });
const abs = (root, rel) => path.join(root, ...rel.split('/'));

function normalizeSource(arg) {
  let s = String(arg ?? '').trim().split('\\').join('/').replace(/^\.\//, '');
  if (s && !s.startsWith('raw/')) s = `raw/${s}`;
  return s;
}

function renameId() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}-${crypto.randomBytes(2).toString('hex')}`;
}

/** 頁面裡引用 from 的地方改成 to。後面接的是位置（#章節、:L行數）或引用的結尾才算，檔名更長的另一份來源不動。 */
export function retargetSource(text, from, to) {
  const escaped = from.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return text.replace(new RegExp(`${escaped}(?=#|:L\\d|["'\\s)\\]|]|$)`, 'gm'), () => to);
}

/**
 * @param {string} root
 * @param {string} fromArg 目前的來源檔，例如 raw/spec_v1.md
 * @param {string} toArg 新的檔名，例如 raw/spec_v2.md
 * @returns {{ code: number, text: string }}
 */
export function sourceRename(root, fromArg, toArg) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo。來源改名需要 git 來記錄變更`);
  const from = normalizeSource(fromArg);
  const to = normalizeSource(toArg);
  const usage = '寫法：kb source rename <目前的來源檔> <新的檔名>，例如 kb source rename raw/spec_v1.md raw/spec_v2.md';
  for (const [arg, s] of [[fromArg, from], [toArg, to]]) {
    if (!s || s === 'raw/' || s.split('/').some((x) => x === '..' || x === '.' || x === '')) return fail(`來源路徑「${arg ?? ''}」不合法`, usage);
  }
  if (from === to) return fail('新舊檔名一樣，不用改名', usage);
  if (path.extname(from).toLowerCase() !== path.extname(to).toLowerCase()) return fail(`副檔名不能變（${path.extname(from)} → ${path.extname(to)}）`, usage);
  if (fs.existsSync(abs(root, STATE_PATH))) return fail('目前有來源正在處理中', '先完成它：kb ingest commit；或放棄它：kb ingest abort。之後再改名');
  const prov = readProvenance(root);
  if (!prov.sources[from]) return fail(`${from} 不是處理過的來源`, `確認路徑。處理過的來源：${Object.keys(prov.sources).sort().join('、') || '（沒有）'}。還沒處理過的來源檔直接改檔名就可以`);
  if (!fs.existsSync(abs(root, from)) || !fs.statSync(abs(root, from)).isFile()) return fail(`找不到來源檔 ${from}`, '請維護者先還原它：git checkout HEAD -- ' + from);
  if (prov.sources[to] || fs.existsSync(abs(root, to))) return fail(`知識庫裡已經有 ${to}`, '換一個檔名；或先用 kb source remove 移除那一份');
  if (!hasIdentity(root)) return fail('git 還沒設定使用者名稱與信箱，無法建立 commit', '請使用者先執行：git config --global user.name "姓名" 與 git config --global user.email "信箱"');
  const dirty = changes(root).filter((c) => c.path.startsWith('wiki/') || c.path.startsWith('raw/') || c.path.startsWith('.kb/') || [LOG_PATH, 'index.md'].includes(c.path));
  if (dirty.length) return fail(`有尚未 commit 的變更：${dirty.map((c) => c.path).join('、')}`, '先處理它們：kb commit "說明"（保留）或 kb ingest abort（放棄）。之後再改名');

  const kb = loadKb(root);
  if (!kb.meta) return fail('kb.json 不合格，無法改名', '執行 kb check 看詳細原因');
  const citing = [...kb.pages.values()].filter((p) => p.sources.some((s) => s.path === from)).map((p) => p.id).sort();
  const undo = () => {
    git(root, ['reset', '-q']);
    git(root, ['checkout', '-q', 'HEAD', '--', 'wiki', 'raw', '.kb', 'index.md', LOG_PATH]);
    fs.rmSync(abs(root, to), { force: true });
  };

  fs.mkdirSync(path.dirname(abs(root, to)), { recursive: true });
  fs.renameSync(abs(root, from), abs(root, to));
  for (const id of citing) {
    const file = abs(root, `wiki/${id}.md`);
    fs.writeFileSync(file, retargetSource(fs.readFileSync(file, 'utf8'), from, to));
  }
  const final = loadKb(root);
  const errors = final.issues.filter((i) => i.level === 'error');
  const left = [...final.pages.values()].filter((p) => p.sources.some((s) => s.path === from)).map((p) => p.id).sort();
  if (errors.length || left.length) {
    undo();
    if (left.length) return fail(`這些頁面引用 ${from} 的寫法無法自動改成新檔名：${left.join('、')}`, '沒有改名，檔案都還原了。請維護者檢查這些頁面的 sources');
    return { code: 1, text: `${formatReport(errors, '')}\n\n沒有改名，檔案都還原了。` };
  }
  writeIndexes(final);
  prov.sources[to] = prov.sources[from];
  delete prov.sources[from];
  writeProvenance(root, refreshPages(prov, final.pages));

  const id = renameId();
  appendLog(root, `rename | ${from} → ${to}`, [citing.length ? `- 改了 ${citing.length} 頁的引用：${citing.join('、')}` : '- 沒有頁面引用它', `- id：${id}`]);
  const message = `rename: ${from} -> ${to} [${id}]`;
  for (const p of ['wiki', from, to, 'index.md', LOG_PATH, '.kb']) git(root, ['add', '-A', '--', p]);
  const r = git(root, ['commit', '-q', '-m', message]);
  if (!r.ok) {
    undo();
    return fail(`git commit 失敗：${r.stderr}`, '沒有改名，檔案都還原了。請維護者排除 git 問題後再執行一次');
  }
  return {
    code: 0,
    text: [`已把來源改名：${from} → ${to}`, citing.length ? `- 改了 ${citing.length} 頁的引用：${citing.join('、')}` : '- 沒有頁面引用它', `- commit：${headShort(root)}（${message}）`, '',
      `接下來要放新版的內容：把新版存成 ${to}，再執行 kb ingest start ${to}，只會處理有變動的部分。`, `要改回來：kb source rename ${to} ${from}`].join('\n'),
  };
}
