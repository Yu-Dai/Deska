// 維護金鑰：共享知識庫上的一道門檻，有金鑰的人才能入庫與推送。
// 共享位置只是一個資料夾，沒有伺服器可以把關，所以這是「防誤改」而不是「防惡意」：
// 對那個資料夾有寫入權限的人仍然可以繞過 kb 直接用 git 推送。真正的權限要靠共享資料夾本身的寫入權限。
//
// 共享位置（<代號>.git）裡放 kb-maintain.json，只存金鑰的雜湊；
// 工作複本解鎖後，把當時驗證過的雜湊記在自己的 git 設定裡。共享位置換了金鑰，舊的解鎖就失效。

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { git, isRepoRoot } from './git.js';

export const KEY_FILE = 'kb-maintain.json';
const ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'; // 去掉容易看錯的 I、L、O、0、1
const UNLOCKED = 'kb.maintainUnlocked';
const REQUIRED = 'kb.maintainRequired';

const fail = (message, next) => ({ code: 1, text: `[錯誤] ${message}${next ? `\n  下一步：${next}` : ''}` });

function originOf(root) {
  const r = git(root, ['remote', 'get-url', 'origin']);
  return r.ok ? r.stdout.trim() : null;
}

function newKey() {
  const bytes = crypto.randomBytes(16);
  const chars = [...bytes].map((b) => ALPHABET[b % ALPHABET.length]).join('');
  return chars.match(/.{4}/g).join('-');
}

/** 使用者輸入的金鑰：不分大小寫，空白與連字號有沒有都可以。 */
const normalize = (key) => String(key ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '');

function digest(key, salt) {
  return crypto.scryptSync(normalize(key), Buffer.from(salt, 'hex'), 32).toString('hex');
}

/**
 * 讀共享位置上的金鑰紀錄。
 * @returns {{ reachable: boolean, record: { salt: string, hash: string }|null }} 連不上時 reachable 為 false
 */
export function readKeyRecord(remote) {
  if (!remote || !fs.existsSync(remote)) return { reachable: false, record: null };
  const file = path.join(remote, KEY_FILE);
  if (!fs.existsSync(file)) return { reachable: true, record: null };
  try {
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (typeof data.salt === 'string' && typeof data.hash === 'string') return { reachable: true, record: { salt: data.salt, hash: data.hash } };
  } catch { /* 壞掉的紀錄當成讀不到，下面一律回報 */ }
  throw new Error(`${file} 的內容讀不懂。請持有金鑰的維護者重新產生：kb key new`);
}

function writeKeyRecord(remote, key) {
  const salt = crypto.randomBytes(16).toString('hex');
  const record = { version: 1, salt, hash: digest(key, salt) };
  fs.writeFileSync(path.join(remote, KEY_FILE), `${JSON.stringify(record, null, 2)}\n`);
  return record;
}

const localConfig = (root, name) => {
  const r = git(root, ['config', '--local', '--get', name]);
  return r.ok ? r.stdout.trim() : '';
};

/**
 * 這個工作複本的金鑰狀態。
 *   none      共享位置沒有設金鑰（或這個知識庫沒有共享位置）
 *   unlocked  已經用目前的金鑰解鎖
 *   locked    共享位置有金鑰，這個複本還沒解鎖（或金鑰已經換過）
 * 連不上共享位置時用上次知道的狀態，known 為 false。
 * @returns {{ state: 'none'|'unlocked'|'locked', known: boolean }}
 */
export function keyState(root) {
  const origin = originOf(root);
  if (!origin) return { state: 'none', known: true };
  const { reachable, record } = readKeyRecord(origin);
  if (!reachable) {
    if (localConfig(root, REQUIRED) !== 'true') return { state: 'none', known: false };
    return { state: localConfig(root, UNLOCKED) ? 'unlocked' : 'locked', known: false };
  }
  if (!record) {
    git(root, ['config', '--local', '--unset-all', REQUIRED]);
    return { state: 'none', known: true };
  }
  git(root, ['config', '--local', REQUIRED, 'true']);
  if (localConfig(root, UNLOCKED) === record.hash) return { state: 'unlocked', known: true };
  git(root, ['config', '--local', '--unset-all', UNLOCKED]);
  return { state: 'locked', known: true };
}

/** 沒有解鎖時回傳要給使用者看的錯誤，可以繼續時回傳 null。what 是被擋下的動作，例如「推送」。 */
export function lockedError(root, what) {
  if (keyState(root).state !== 'locked') return null;
  return fail(`這個共享知識庫要有維護金鑰才能${what}`, '向分享這個知識庫的人要維護金鑰，然後執行：kb unlock <維護金鑰>');
}

/** 替共享位置產生一把新的金鑰並讓這個工作複本解鎖。回傳金鑰本身（只有這一次看得到）。 */
export function issueKey(root, remote) {
  const key = newKey();
  const record = writeKeyRecord(remote, key);
  git(root, ['config', '--local', REQUIRED, 'true']);
  git(root, ['config', '--local', UNLOCKED, record.hash]);
  return key;
}

/** 金鑰對不對（對照共享位置上的紀錄）。 */
export function keyMatches(remote, key) {
  const { reachable, record } = readKeyRecord(remote);
  if (!reachable) return { ok: false, reason: 'unreachable' };
  if (!record) return { ok: false, reason: 'nokey' };
  const given = Buffer.from(digest(key, record.salt), 'hex');
  const ok = crypto.timingSafeEqual(given, Buffer.from(record.hash, 'hex'));
  return ok ? { ok: true, hash: record.hash } : { ok: false, reason: 'wrong' };
}

function explain(reason, remote) {
  if (reason === 'unreachable') return fail(`連不到共享位置 ${remote}`, '確認共享資料夾連得上再試一次');
  if (reason === 'nokey') return { code: 0, text: `這個共享知識庫沒有設定維護金鑰，不需要解鎖：${remote}` };
  return fail('維護金鑰不對', '確認金鑰有沒有打錯；金鑰可能已經換過，請向分享這個知識庫的人要新的');
}

/** kb unlock <金鑰>：在工作複本輸入維護金鑰，之後才能入庫與推送。 */
export function unlockKb(root, key) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const origin = originOf(root);
  if (!origin) return fail('這個知識庫還沒有設定共享位置，不需要解鎖');
  if (!normalize(key)) return fail('沒有輸入維護金鑰', 'kb unlock <維護金鑰>');
  const checked = keyMatches(origin, key);
  if (!checked.ok) return explain(checked.reason, origin);
  git(root, ['config', '--local', REQUIRED, 'true']);
  git(root, ['config', '--local', UNLOCKED, checked.hash]);
  return { code: 0, text: '已解鎖。這個工作複本現在可以入庫與推送。' };
}

/** kb key check <共享路徑> <金鑰>：還沒取得工作複本前，先確認金鑰對不對。 */
export function keyCheck(remoteArg, key) {
  if (!remoteArg) return fail('沒有指定共享位置', 'kb key check <共享資料夾>/<代號>.git <維護金鑰>');
  const remote = path.resolve(remoteArg);
  const checked = keyMatches(remote, key);
  if (!checked.ok) return explain(checked.reason, remote);
  return { code: 0, text: '維護金鑰正確。' };
}

/** kb key new：換一把新的維護金鑰（或替還沒有金鑰的共享知識庫設定第一把）。舊金鑰與別人的解鎖隨即失效。 */
export function keyRenew(root) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const origin = originOf(root);
  if (!origin) return fail('這個知識庫還沒有設定共享位置', '第一次共享：kb share <共享資料夾路徑>/<知識庫代號>.git');
  const { reachable } = readKeyRecord(origin);
  if (!reachable) return fail(`連不到共享位置 ${origin}`, '確認共享資料夾連得上再試一次');
  const blocked = lockedError(root, '更換金鑰');
  if (blocked) return blocked;
  let key;
  try {
    key = issueKey(root, origin);
  } catch (err) {
    return fail(`無法寫入共享位置：${err.message}`, '確認你對共享資料夾有寫入權限');
  }
  return { code: 0, text: keyNotice(key, '新的維護金鑰') + '\n舊的金鑰已經失效，其他維護者要用新的金鑰重新解鎖。' };
}

/** kb key：顯示這個工作複本的金鑰狀態。 */
export function keyStatus(root) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const { state, known } = keyState(root);
  const text = { none: '這個知識庫沒有維護金鑰（沒有共享，或共享位置沒有設定金鑰）。', unlocked: '已解鎖：可以入庫與推送。', locked: '未解鎖：要輸入維護金鑰才能入庫與推送（kb unlock <維護金鑰>）。' }[state];
  return { code: 0, text: text + (known ? '' : '\n（連不到共享位置，這是上次知道的狀態）') };
}

/** 顯示金鑰時的固定說明。金鑰那一行的格式固定，方便其他程式讀取。 */
export function keyNotice(key, label = '維護金鑰') {
  return [
    `${label}：${key}`,
    '這把金鑰只顯示這一次，請記下來並交給其他要維護這個知識庫的人。',
    '有金鑰的人才能入庫與推送；沒有金鑰的人只能讀。',
    '它是防止誤改用的：對共享資料夾有寫入權限的人仍然可以繞過，真正的權限請用共享資料夾的寫入權限控管。',
  ].join('\n');
}
