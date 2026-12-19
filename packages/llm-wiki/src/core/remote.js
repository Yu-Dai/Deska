// 共享知識庫（維護端）：沒有 git server，所以在共享資料夾上放 bare repo 當遠端，以檔案路徑存取。
// 維護者在自己本機的工作複本作業，完成後推上去。共享資料夾的路徑只存在 git 設定裡，不寫進知識庫內容。

import fs from 'node:fs';
import path from 'node:path';
import { LIMITS } from './constants.js';
import { changes, git, isRepoRoot } from './git.js';
import { STATE_PATH } from './init.js';
import { issueKey, keyNotice, keyState, lockedError } from './maintainkey.js';
import { UNTRUSTED_REASON, trustLocation, untrustedBy, untrustedNext } from './trust.js';

const fail = (message, next) => ({ code: 1, text: `[錯誤] ${message}${next ? `\n  下一步：${next}` : ''}` });
const lastLine = (s) => s.split('\n').filter(Boolean).pop() ?? '';
const untrusted = (where, command) => fail(`${UNTRUSTED_REASON}：${where}`, untrustedNext(command));
const branchOf = (root) => git(root, ['branch', '--show-current']).stdout.trim() || 'main';

export function originUrl(root) {
  const r = git(root, ['remote', 'get-url', 'origin']);
  return r.ok ? r.stdout.trim() : null;
}

/**
 * 與遠端的差距。fetch 失敗（離線）時 reachable 為 false，ahead/behind 依上次已知的狀態計算。
 * @returns {{ origin: string|null, reachable: boolean, untrusted: boolean, ahead: number, behind: number, error: string|null }}
 *   untrusted：連不上的原因是 git 無法確認共享位置的擁有者而拒絕
 */
export function remoteStatus(root, { fetch = true, branch: branchArg } = {}) {
  const origin = originUrl(root);
  if (!origin) return { origin: null, reachable: false, untrusted: false, ahead: 0, behind: 0, error: null };
  const branch = branchArg ?? branchOf(root);
  let reachable = true;
  let isUntrusted = false;
  let error = null;
  if (fetch) {
    const f = git(root, ['fetch', '--quiet', 'origin']);
    reachable = f.ok;
    isUntrusted = !f.ok && Boolean(untrustedBy(f.stderr));
    error = f.ok ? null : isUntrusted ? UNTRUSTED_REASON : lastLine(f.stderr);
  }
  const r = git(root, ['rev-list', '--left-right', '--count', `HEAD...origin/${branch}`]);
  if (!r.ok) {
    // 遠端還沒有這個分支（剛建立、尚未推送）
    const n = Number(git(root, ['rev-list', '--count', 'HEAD']).stdout.trim()) || 0;
    return { origin, reachable, untrusted: isUntrusted, ahead: n, behind: 0, error };
  }
  const [ahead, behind] = r.stdout.trim().split(/\s+/).map(Number);
  return { origin, reachable, untrusted: isUntrusted, ahead, behind, error };
}

/**
 * 共享位置上和這個工作區對應的分支。平常就是目前的分支；
 * 在另外開的工作區（git worktree）裡，目前的分支只存在本機，這時用共享位置唯一的那個分支。
 * 要在 fetch 之後呼叫。
 */
export function sharedBranch(root) {
  const current = branchOf(root);
  if (git(root, ['rev-parse', '-q', '--verify', `refs/remotes/origin/${current}`]).ok) return current;
  const remote = git(root, ['for-each-ref', '--format=%(refname:short)', 'refs/remotes/origin']).stdout
    .split('\n').map((name) => name.trim().replace(/^origin\//, '')).filter((name) => name && name !== 'HEAD' && name !== 'origin');
  return remote.length === 1 ? remote[0] : current;
}

export function isBareRepo(dir) {
  return fs.existsSync(path.join(dir, 'HEAD')) && fs.existsSync(path.join(dir, 'objects'));
}

/** kb share：第一次把知識庫放上共享資料夾。 */
export function shareKb(root, targetArg) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`, '知識庫要用 kb init 建立');
  const existing = originUrl(root);
  if (!targetArg) {
    return existing
      ? { code: 0, text: `這個知識庫已經設定共享位置：${existing}\n推送變更：kb push` }
      : fail('沒有指定共享位置', '向使用者問清楚共享資料夾上要放的路徑，然後執行：kb share <共享資料夾路徑>/<知識庫代號>.git');
  }
  const target = path.resolve(targetArg);
  if (existing) return fail(`這個知識庫已經設定共享位置：${existing}`, '推送變更請用 kb push。要換位置請維護者手動處理（git remote set-url origin <新路徑>）');
  if (changes(root).some((c) => c.path.startsWith('wiki/')) || fs.existsSync(path.join(root, ...STATE_PATH.split('/')))) {
    return fail('有尚未 commit 的頁面變更', '先完成：kb ingest commit 或 kb commit "說明"，再執行 kb share');
  }

  let created = false;
  if (!fs.existsSync(target) || fs.readdirSync(target).length === 0) {
    const r = git(root, ['init', '--quiet', '--bare', '-b', branchOf(root), target]);
    if (!r.ok && untrustedBy(r.stderr)) return untrusted(target, `kb trust "${path.dirname(target)}"`);
    if (!r.ok) return fail(`無法在 ${target} 建立共享儲存庫：${lastLine(r.stderr)}`, '確認共享資料夾連得上，而且你有寫入權限');
    created = true;
  } else if (!isBareRepo(target)) {
    return fail(`${target} 已經存在，而且不是共享儲存庫`, '換一個新的路徑，慣例是 <共享資料夾>/<知識庫代號>.git');
  }
  git(root, ['remote', 'add', 'origin', target]);
  const push = git(root, ['push', '--quiet', '-u', 'origin', branchOf(root)]);
  if (!push.ok) {
    git(root, ['remote', 'remove', 'origin']);
    if (untrustedBy(push.stderr)) return untrusted(target, `kb trust "${target}"，然後再執行一次 kb share "${target}"`);
    const hint = created ? '確認共享資料夾的寫入權限' : '這個位置已經有別的知識庫的內容。換一個路徑；如果是要加入既有的共享知識庫，請用 kb clone';
    return fail(`推送到 ${target} 失敗：${lastLine(push.stderr)}`, hint);
  }
  // 新建立的共享位置配一把維護金鑰；加入既有的共享位置時不動它原本的金鑰。
  let keyLines = [];
  if (created) {
    try {
      keyLines = [keyNotice(issueKey(root, target)), ''];
    } catch (err) {
      keyLines = [`注意：維護金鑰沒有建立成功（${err.message}）。之後可以執行 kb key new 補上。`, ''];
    }
  }
  return {
    code: 0,
    text: [
      `已共享到：${target}`,
      '',
      ...keyLines,
      '告訴使用者：',
      `- 要用這個知識庫的人，執行：kb mount add ${JSON.stringify(target.split('\\').join('/'))} --trust`,
      '  （--trust：共享位置在網路磁碟機上時，git 預設會拒絕讀取，加上它表示信任這個位置）',
      `- 其他維護者取得工作複本：kb clone ${target} <本機資料夾>`,
      '  取得之後要輸入維護金鑰才能入庫與推送：kb unlock <維護金鑰>',
      '之後每次改完內容，執行 kb push 才會讓其他人看到。',
      '共享位置上只會有 git 的儲存檔案（HEAD、objects、refs），看不到 kb.json 與頁面是正常的。',
    ].join('\n'),
  };
}

/** kb push：把本機的 commit 推到共享資料夾。 */
export function pushKb(root) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const origin = originUrl(root);
  if (!origin) return fail('這個知識庫還沒有設定共享位置', '第一次共享：kb share <共享資料夾路徑>/<知識庫代號>.git');
  const blocked = lockedError(root, '推送');
  if (blocked) return blocked;
  const st = remoteStatus(root);
  if (st.untrusted) return untrusted(origin, `kb trust "${origin}"，然後再執行一次 kb push`);
  if (!st.reachable) return fail(`連不到共享位置 ${origin}（${st.error}）`, '確認共享資料夾連得上再試一次。本機的變更都還在，不會遺失');
  if (st.behind > 0) {
    return fail(`共享位置有 ${st.behind} 筆別人推送的新變更，要先取得才能推送`, st.ahead > 0 ? '執行 kb pull（它會說明怎麼處理兩邊都有變更的情況）' : '執行 kb pull');
  }
  if (st.ahead === 0) return { code: 0, text: `沒有需要推送的變更，共享位置已經是最新的：${origin}` };
  const r = git(root, ['push', '--quiet', 'origin', branchOf(root)]);
  if (!r.ok && untrustedBy(r.stderr)) return untrusted(origin, `kb trust "${origin}"，然後再執行一次 kb push`);
  if (!r.ok) return fail(`推送失敗：${lastLine(r.stderr)}`, '可能有人剛好同時推送。執行 kb pull 後再試一次 kb push');
  const pending = changes(root).some((c) => c.path.startsWith('wiki/')) ? '\n注意：wiki/ 還有尚未 commit 的變更，沒有被推送。' : '';
  return { code: 0, text: `已推送 ${st.ahead} 筆變更到：${origin}\n使用者的 wiki MCP 會在下次啟動時，或使用中每 ${LIMITS.sharedSyncIntervalMinutes} 分鐘檢查一次時取得新內容。${pending}` };
}

/** kb pull：取得共享位置上別人推送的變更。只做快轉，不自動合併。 */
export function pullKb(root) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const origin = originUrl(root);
  if (!origin) return fail('這個知識庫還沒有設定共享位置', '第一次共享：kb share <共享資料夾路徑>/<知識庫代號>.git');
  if (fs.existsSync(path.join(root, ...STATE_PATH.split('/'))) || changes(root).some((c) => c.path.startsWith('wiki/'))) {
    return fail('有尚未 commit 的頁面變更', '先完成（kb ingest commit 或 kb commit "說明"）或放棄（kb ingest abort），再執行 kb pull');
  }
  const st = remoteStatus(root);
  if (st.untrusted) return untrusted(origin, `kb trust "${origin}"，然後再執行一次 kb pull`);
  if (!st.reachable) return fail(`連不到共享位置 ${origin}（${st.error}）`, '確認共享資料夾連得上再試一次');
  if (st.behind === 0) return { code: 0, text: `已經是最新的，沒有新的變更。${st.ahead ? `本機有 ${st.ahead} 筆變更尚未推送：kb push` : ''}` };
  if (st.ahead > 0) {
    return fail(
      `本機與共享位置各自有新的變更（本機 ${st.ahead} 筆、共享位置 ${st.behind} 筆），不能只用取得的方式接上`,
      [
        '執行 kb merge start：只有一邊改過的頁面會直接採用，兩邊都改過的頁面會列出來等你處理，完成前不會動到已經 commit 的內容。',
        '    為了少遇到這種情況：開始作業前先 kb pull，作業完成後馬上 kb push。',
      ].join('\n'),
    );
  }
  const r = git(root, ['merge', '--quiet', '--ff-only', `origin/${branchOf(root)}`]);
  if (!r.ok) return fail(`取得變更失敗：${lastLine(r.stderr)}`, '請維護者檢查 git 狀態');
  return { code: 0, text: `已取得 ${st.behind} 筆新變更，現在與共享位置一致。` };
}

/**
 * kb clone：其他維護者從共享位置取得工作複本。
 * @param {{ trust?: boolean }} [opts] trust：git 以無法確認擁有者為由拒絕時，把共享位置加進 git 的信任清單再繼續
 */
export function cloneKb(remoteArg, dirArg, { trust = false } = {}) {
  if (!remoteArg || !dirArg) return fail('需要共享位置與本機資料夾', 'kb clone <共享資料夾路徑>/<知識庫代號>.git <本機資料夾>');
  const remote = path.resolve(remoteArg);
  const dir = path.resolve(dirArg);
  if (fs.existsSync(dir) && fs.readdirSync(dir).length > 0) return fail(`${dir} 已經存在而且不是空的`, '換一個新的資料夾路徑');
  let r = git(process.cwd(), ['clone', '--quiet', remote, dir]);
  if (!r.ok && untrustedBy(r.stderr)) {
    if (!trust) return untrusted(remote, `kb clone "${remote}" "${dir}" --trust`);
    const trusted = trustLocation(remote);
    if (trusted.code !== 0) return trusted;
    r = git(process.cwd(), ['clone', '--quiet', remote, dir]);
  }
  if (!r.ok) return fail(`無法從 ${remote} 取得知識庫：${lastLine(r.stderr)}`, '確認共享資料夾連得上、路徑正確');
  if (!fs.existsSync(path.join(dir, 'kb.json'))) {
    fs.rmSync(dir, { recursive: true, force: true });
    return fail(`${remote} 不是知識庫（裡面沒有 kb.json）`, '確認路徑是否正確');
  }
  // 記下這個共享位置有沒有維護金鑰，之後離線也知道這個複本要不要解鎖。
  let needsKey = false;
  try {
    needsKey = keyState(dir).state === 'locked';
  } catch { /* 金鑰紀錄讀不懂：之後用到時會回報 */ }
  const keyHint = needsKey ? '\n這個共享知識庫有維護金鑰：入庫與推送前先執行 kb unlock <維護金鑰>。' : '';
  return { code: 0, text: `已取得工作複本：${dir}\n下一步：切換到該資料夾作業。開始前先 kb pull，完成後 kb push。${keyHint}` };
}

/**
 * kb remote：這個工作複本和共享位置的關係，給人看或給其他程式讀（--json）。
 * @param {{ json?: boolean, offline?: boolean }} [opts] offline：不連共享位置，只回報上次知道的狀態
 */
export function remoteInfo(root, { json = false, offline = false } = {}) {
  if (!isRepoRoot(root)) return fail(`${root} 不是 git repo`);
  const st = remoteStatus(root, { fetch: !offline });
  let key = { state: 'none', known: true };
  let keyError = null;
  try {
    key = keyState(root);
  } catch (err) {
    keyError = err.message;
  }
  const info = { origin: st.origin, reachable: offline ? null : st.reachable, untrusted: st.untrusted, ahead: st.ahead, behind: st.behind, error: st.error ?? keyError, key: key.state, keyKnown: key.known };
  if (json) return { code: 0, text: JSON.stringify(info) };
  if (!st.origin) return { code: 0, text: '這個知識庫沒有共享位置。第一次共享：kb share <共享資料夾路徑>/<知識庫代號>.git' };
  const keyText = { none: '沒有設定維護金鑰', unlocked: '已解鎖', locked: '未解鎖（kb unlock <維護金鑰>）' }[key.state];
  return {
    code: 0,
    text: [
      `共享位置：${st.origin}`,
      offline ? '（沒有連線檢查，以下是上次知道的狀態）' : st.reachable ? '連線：正常' : `連線：連不上（${st.error}）`,
      `本機尚未推送：${st.ahead} 筆`,
      `共享位置尚未取得：${st.behind} 筆`,
      `維護金鑰：${keyText}`,
    ].join('\n'),
  };
}
