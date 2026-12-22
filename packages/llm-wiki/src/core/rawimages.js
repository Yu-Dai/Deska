// 轉檔工具的輸出通常是「一個 .md + 一個圖片資料夾」。維護者把整包丟進 raw/ 即可：
// ingest start 時把 .md 引用到的圖片搬到 assets/<來源檔名>/，並把 .md 內的圖片路徑改寫成 assets/…。
// 已經是 assets/ 開頭或外部網址的路徑不動，所以重複執行沒有副作用。
// 用一般連結指到的圖片（轉檔工具的「請看整頁截圖」）也一起搬：頁面一樣會引用它。
// 同一張圖已經在那個資料夾裡（來源重新轉檔後再處理，圖片編號常常位移）就沿用原本的檔名，不另存一份。

import fs from 'node:fs';
import path from 'node:path';
import { IMAGE_EXTENSIONS } from './constants.js';
import { fenceMask } from './markdown.js';

const abs = (root, rel) => path.join(root, ...rel.split('/'));
const MD_IMAGE = /!\[[^\[\]\n]*\]\(\s*(<[^<>\n]*>|[^()\s]*)(?:\s+"[^"]*")?\s*\)/dg;
const MD_LINK = /(?<!!)\[[^\[\]\n]*\]\(\s*(<[^<>\n]*>|[^()\s]*)(?:\s+"[^"]*")?\s*\)/dg;
const HTML_IMAGE = /<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')/dgi;

/** 把檔名裡會弄壞 markdown 路徑的字元換成連字號。 */
const safeName = (name) => name.replace(/[\s()<>[\]"'#?%\\]+/g, '-').replace(/^-+|-+$/g, '') || 'image';

/** 圖片引用的寫法 → raw/ 內的檔案路徑；不是 raw/ 內的本機圖片時回傳 null。 */
function resolveTarget(root, source, written) {
  let t = written.trim();
  if (t.startsWith('<') && t.endsWith('>')) t = t.slice(1, -1);
  if (!t || /^[a-z][a-z0-9+.-]*:/i.test(t) || t.startsWith('//') || t.startsWith('#')) return null;
  t = t.split(/[?#]/)[0].replace(/\\/g, '/');
  try {
    t = decodeURIComponent(t);
  } catch { /* 保留原樣 */ }
  if (t.startsWith('assets/') || t.startsWith('/')) return null;
  if (!IMAGE_EXTENSIONS.includes(path.posix.extname(t).toLowerCase())) return null;
  // 先當成相對於 .md 所在資料夾；找不到再當成從知識庫根目錄寫起
  const candidates = [path.posix.normalize(path.posix.join(path.posix.dirname(source), t))];
  if (t.startsWith('raw/')) candidates.push(path.posix.normalize(t));
  const inRaw = candidates.filter((c) => c.startsWith('raw/'));
  if (inRaw.length === 0) return null;
  const found = inRaw.find((c) => fs.existsSync(abs(root, c)) && fs.statSync(abs(root, c)).isFile());
  return { rel: found ?? inRaw[0], exists: Boolean(found) };
}

function sameContent(a, b) {
  const sa = fs.statSync(a);
  const sb = fs.statSync(b);
  return sa.size === sb.size && fs.readFileSync(a).equals(fs.readFileSync(b));
}

/** 資料夾裡內容和 file 完全相同、副檔名也相同的檔案名稱；沒有就回傳 null。 */
function sameFileIn(dir, file, ext) {
  if (!fs.existsSync(dir)) return null;
  const names = fs.readdirSync(dir).filter((n) => path.extname(n).toLowerCase() === ext).sort();
  return names.find((n) => fs.statSync(path.join(dir, n)).isFile() && sameContent(file, path.join(dir, n))) ?? null;
}

function moveFile(from, to) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  try {
    fs.renameSync(from, to);
  } catch {
    fs.copyFileSync(from, to);
    fs.unlinkSync(from);
  }
}

/** 搬完後把 raw/ 底下變空的資料夾移除（raw/ 本身保留）。 */
function pruneEmptyDirs(root, rel) {
  let dir = path.posix.dirname(rel);
  while (dir.startsWith('raw/')) {
    const p = abs(root, dir);
    if (!fs.existsSync(p) || fs.readdirSync(p).length > 0) break;
    fs.rmdirSync(p);
    dir = path.posix.dirname(dir);
  }
}

/**
 * 把 markdown 來源引用的 raw/ 內圖片搬到 assets/<來源檔名>/，並改寫來源內的路徑。
 * @param {string} root 知識庫根目錄
 * @param {string} source 來源檔，例如 raw/manual.md
 * @returns {{ moved: { from: string, to: string }[], missing: string[] }}
 */
export function adoptImages(root, source) {
  const file = abs(root, source);
  const original = fs.readFileSync(file, 'utf8');
  const lines = original.split('\n');
  const mask = fenceMask(lines.map((l) => l.replace(/\r$/, '')));
  const folder = `assets/${safeName(path.posix.basename(source, path.posix.extname(source)))}`;
  const dest = new Map(); // raw 內的路徑 → assets 內的路徑
  const taken = new Set();
  const moved = [];
  const missing = new Set();

  const destFor = (rel) => {
    if (dest.has(rel)) return dest.get(rel);
    const ext = path.posix.extname(rel);
    const stem = safeName(path.posix.basename(rel, ext));
    let to = `${folder}/${stem}${ext.toLowerCase()}`;
    const sameName = fs.existsSync(abs(root, to)) && sameContent(abs(root, rel), abs(root, to));
    const existing = sameName ? null : sameFileIn(abs(root, folder), abs(root, rel), ext.toLowerCase());
    if (existing) {
      // 同一張圖已經在裡面，只是檔名不同：沿用那個檔名，舊頁面的引用也還是對的
      to = `${folder}/${existing}`;
    } else {
      for (let n = 2; taken.has(to) || (fs.existsSync(abs(root, to)) && !sameContent(abs(root, rel), abs(root, to))); n++) {
        to = `${folder}/${stem}-${n}${ext.toLowerCase()}`;
      }
    }
    taken.add(to);
    dest.set(rel, to);
    return to;
  };

  for (let i = 0; i < lines.length; i++) {
    if (mask[i]) continue;
    const blanked = lines[i].replace(/`[^`\n]*`/g, (s) => ' '.repeat(s.length));
    const edits = [];
    for (const re of [MD_IMAGE, HTML_IMAGE, MD_LINK]) {
      for (const m of blanked.matchAll(re)) {
        const g = m[1] !== undefined ? 1 : m[2] !== undefined ? 2 : 0;
        if (!g) continue;
        const t = resolveTarget(root, source, m[g]);
        if (!t) continue;
        if (!t.exists && !dest.has(t.rel)) {
          // 一般連結指到不存在的圖片檔不算缺圖：它不會被當成圖顯示
          if (re !== MD_LINK) missing.add(m[g]);
          continue;
        }
        edits.push({ start: m.indices[g][0], end: m.indices[g][1], to: destFor(t.rel) });
      }
    }
    for (const e of edits.sort((a, b) => b.start - a.start)) {
      lines[i] = lines[i].slice(0, e.start) + e.to + lines[i].slice(e.end);
    }
  }

  for (const [rel, to] of dest) {
    const from = abs(root, rel);
    if (!fs.existsSync(from)) continue;
    if (fs.existsSync(abs(root, to))) fs.unlinkSync(from); // 內容相同的圖已經在 assets/
    else moveFile(from, abs(root, to));
    moved.push({ from: rel, to });
    pruneEmptyDirs(root, rel);
  }
  const text = lines.join('\n');
  if (text !== original) fs.writeFileSync(file, text);
  return { moved, missing: [...missing] };
}
