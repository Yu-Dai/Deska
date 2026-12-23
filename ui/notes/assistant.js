// 筆記助理：筆記本右側的對話面板。
// 助理的修改不會直接寫進筆記：做完之後列在面板下方，點開在中間看前後對照，按「寫入」才生效（殼層 notes/assistant.py）。
// 這個檔案在 notebook.js 之後載入，用到它的 view、lib、open、go、render、frame、flush、reload、mountEditor。

const A = { session: null, running: false, sending: false, changes: [], canUndo: false, loaded: false, seq: 0, turn: null, draft: null, status: null };
const assistEl = $('assist');
const assistLog = $('assistLog');
const assistInput = $('assistInput');
const OP_LABEL = { modify: '修改', create: '新增', move: '改名', delete: '刪除' };
const CONTEXT_LINE = /^〔[^〕\n]*〕\n?/;
const UNCHANGED_FOLD = 3; // 沒變的段落連續超過這麼多段就收起來

const pageName = (text) => String(text || '').replace(/^notes\//, '').replace(/\.md$/, '');
const short = (text, max = 24) => (String(text || '').length > max ? String(text).slice(0, max) + '…' : String(text || ''));
// 助理每一步在畫面上的說法
const STEP_TEXT = {
  list_notes: () => '看有哪些頁面',
  search_notes: (a) => `搜尋「${short(a.query)}」`,
  read_note: (a) => `讀 ${pageName(a.page)}${a.section ? ` › ${short(a.section, 16)}` : ''}`,
  move_section: (a) => `把 ${pageName(a.page)} 的「${short(a.section, 16)}」搬到 ${pageName(a.to_page)}`,
  append_note: (a) => `在 ${pageName(a.page)} 加內容`,
  replace_section: (a) => `${a.content ? '改寫' : '拿掉'} ${pageName(a.page)} 的「${short(a.section, 16)}」`,
  edit_note: (a) => `修改 ${pageName(a.page)}`,
  write_note: (a) => `寫 ${pageName(a.page)}`,
  move_note: (a) => `把 ${pageName(a.page)} 改成 ${pageName(a.new_page)}`,
  delete_note: (a) => `刪除 ${pageName(a.page)}`,
};
const stepText = (call) => {
  const input = call.input && typeof call.input === 'object' ? call.input : {};
  try { return (STEP_TEXT[call.name] || (() => call.name))(input); } catch { return call.name; }
};

// ---------- 面板開關 ----------
const assistOn = () => document.body.classList.contains('assist-on');
function setAssist(on) {
  document.body.classList.toggle('assist-on', on);
  assistEl.hidden = !on;
  $('btnAssist').setAttribute('aria-pressed', String(on));
  try { localStorage.setItem('notes.assist', on ? '1' : ''); } catch {}
  if (!on) return;
  if (!A.loaded) loadAssist();
  assistInput.focus();
}

async function loadAssist() {
  A.loaded = true;
  let saved = null;
  try { saved = localStorage.getItem('notes.assistSession'); } catch {}
  if (!saved) return drawEmpty();
  try {
    const snap = await api.assistantSnapshot(saved);
    if (!snap.session) return forgetSession();
    A.session = snap.session;
    assistLog.textContent = '';
    for (const event of snap.events) onAssistEvent(event);
    if (snap.draft) showDraft(snap.draft);
    setRunning(snap.running);
    A.changes = snap.changes;
    A.canUndo = snap.canUndo;
    drawChanges();
  } catch (e) {
    forgetSession();
    fail(e);
  }
}

function forgetSession() {
  A.session = null;
  A.seq = 0;
  A.turn = null;
  A.changes = [];
  A.canUndo = false;
  try { localStorage.removeItem('notes.assistSession'); } catch {}
  drawEmpty();
  drawChanges();
}

function drawEmpty() {
  assistLog.textContent = '';
  const tip = (text) => el('button', { type: 'button', class: 'assist-tip', textContent: text, onclick: () => { assistInput.value = text; assistInput.focus(); } });
  assistLog.append(el('div', { class: 'assist-empty' },
    el('p', { textContent: '我可以幫你查筆記、把散在各頁的內容整理到一起、新增或調整頁面。' }),
    el('p', { class: 'hint', textContent: '我改的東西不會直接生效：做完會列在下面，你看過前後對照、按「寫入」才會存進筆記。' }),
    tip('把其他頁面裡跟這一頁同主題的內容整理過來'), tip('哪幾頁有提到 VPN？'), tip('把這一頁的「待辦」搬到新的頁面')));
}

// ---------- 對話紀錄 ----------
function atBottom() { return assistLog.scrollHeight - assistLog.scrollTop - assistLog.clientHeight < 60; }
function addToLog(node) {
  const stick = atBottom();
  assistLog.querySelector('.assist-empty')?.remove();
  assistLog.append(node);
  if (stick) assistLog.scrollTop = assistLog.scrollHeight;
  return node;
}
function setStatus(text) {
  if (!text) { A.status?.remove(); A.status = null; return; }
  if (!A.status) A.status = el('div', { class: 'assist-status', role: 'status' }, el('span', { class: 'spinner' }), el('span'));
  if (A.status.lastChild.textContent !== text) A.status.lastChild.textContent = text;
  // 一律排在最後面。已經在最後面就不要再搬：搬動節點會讓轉圈的動畫從頭開始，事件來得密的時候看起來就是一直抖。
  if (assistLog.lastElementChild !== A.status) addToLog(A.status);
}
function setRunning(on) {
  A.running = on;
  const send = $('assistSend');
  send.textContent = on ? '停止' : '送出';
  send.classList.toggle('btn-primary', !on);
  if (!on) setStatus('');
}
function showDraft(text) {
  if (!A.draft) A.draft = addToLog(el('div', { class: 'assist-msg is-draft' }));
  const stick = atBottom();
  A.draft.textContent += text;
  if (stick) assistLog.scrollTop = assistLog.scrollHeight;
}
function clearDraft() { A.draft?.remove(); A.draft = null; }
// 這一組步驟做完了：收起來，之後的步驟另起一組
function closeSteps() { if (A.turn) A.turn.open = false; A.turn = null; }

function onAssistEvent(event) {
  if (typeof event.seq === 'number') {
    if (event.seq <= A.seq) return; // 重新載入紀錄時，已經畫過的不再畫
    A.seq = event.seq;
  }
  switch (event.type) {
    case 'user.message':
      closeSteps();
      addToLog(el('div', { class: 'assist-msg is-user', textContent: String(event.text || '').replace(new RegExp(`^(?:${CONTEXT_LINE.source.slice(1)})+`), '') }));
      break;
    case 'turn.started': setRunning(true); setStatus('已送出，等模型回應'); break;
    case 'reasoning.delta': setStatus('思考中'); break;
    case 'toolcall.delta': setStatus('正在準備修改的內容'); break;
    case 'text.delta': setStatus(''); showDraft(event.text || ''); break;
    case 'assistant.message': {
      clearDraft();
      // 助理每說一段話就另起一組步驟：畫面上是「一段話、它接著做的幾步、下一段話、接著做的幾步」，不會全部擠在最上面那一組。
      if ((event.text || '').trim()) {
        closeSteps();
        addToLog(el('div', { class: 'assist-msg is-answer' }, renderNoteMd(event.text.trim(), lib.dataDir)));
      }
      for (const call of event.toolCalls || []) {
        if (!A.turn) A.turn = addToLog(el('details', { class: 'assist-steps', open: true }, el('summary'))); // 做的時候攤開，回答出來就收起來
        const row = el('div', { class: 'assist-step', 'data-call': call.id }, el('span', { class: 'spinner' }), el('span', { textContent: stepText(call) }));
        A.turn.append(row);
        A.turn.firstChild.textContent = `操作了 ${A.turn.children.length - 1} 個步驟`;
        setStatus(stepText(call));
      }
      break;
    }
    case 'tool.result': {
      const row = assistLog.querySelector(`.assist-step[data-call="${CSS.escape(String(event.callId || ''))}"]`);
      if (row) {
        row.firstChild.replaceWith(el('span', { class: event.ok === false ? 'step-bad' : 'step-ok', html: icon(event.ok === false ? 'alert' : 'check') }));
        if (event.ok === false) row.append(el('small', { textContent: short(event.output, 80) }));
      }
      if (A.running) setStatus('思考下一步');
      break;
    }
    case 'error':
      clearDraft();
      addToLog(el('div', { class: 'assist-msg is-error', textContent: `發生錯誤：${event.message}` }));
      break;
    case 'turn.finished':
      clearDraft();
      closeSteps();
      setRunning(false);
      if (event.reason === 'interrupted') addToLog(el('div', { class: 'assist-note', textContent: '已停止。' }));
      else if (event.reason && event.reason !== 'done' && event.reason !== 'error') addToLog(el('div', { class: 'assist-note', textContent: '這一輪做到上限就停了，可以再說一次「繼續」。' }));
      break;
    default:
  }
}

api.onAssistantEvent((p) => {
  if (!A.session && A.sending) rememberSession(p.session); // 送出的回覆還沒回來，事件先到了
  if (p.session === A.session) onAssistEvent(p.event);
});
api.onAssistantState((p) => {
  if (p.session !== A.session) return;
  setRunning(p.status === 'running');
  A.changes = p.changes || [];
  drawChanges();
  if (A.changes.length && !assistOn()) toast(`筆記助理做完了，有 ${A.changes.length} 頁等你確認`, { action: { label: '查看', run: () => setAssist(true) } });
});

function rememberSession(id) {
  A.session = id;
  try { localStorage.setItem('notes.assistSession', id); } catch {}
}

async function sendToAssistant() {
  if (A.running) return api.assistantStop(A.session).catch(fail);
  const text = assistInput.value.trim();
  if (!text || A.sending) return;
  A.sending = true;
  assistInput.value = '';
  setStatus('已送出，等模型回應');
  try {
    await flush(); // 開著的頁面先存好，助理讀到的才是最新的
    const sent = await api.assistantSend(text, A.session, view.type === 'note' ? view.rel : null);
    rememberSession(sent.session);
    setRunning(true);
  } catch (e) {
    assistInput.value = text;
    setStatus('');
    fail(e);
  } finally {
    A.sending = false;
  }
}

// ---------- 待確認的修改 ----------
function changeWarn(change) {
  if (change.conflict) return change.conflict;
  if (change.lost.length) return `有 ${change.lost.length} 行原本的內容，寫入後就不在任何頁面了`;
  return '';
}

function changesFolded() { try { return Boolean(localStorage.getItem('notes.assistFolded')); } catch { return false; } }

function drawChanges() {
  const box = $('assistChanges');
  box.textContent = '';
  box.hidden = !A.changes.length && !A.canUndo;
  if (box.hidden) return;
  if (!A.changes.length) {
    box.append(el('div', { class: 'changes-head' }, el('span', { class: 'grow hint', textContent: '修改已經寫入筆記。' }),
      el('button', { class: 'btn btn-sm', type: 'button', textContent: '復原這次寫入', onclick: () => undoApply().catch(fail) })));
    return;
  }
  const folded = changesFolded();
  box.classList.toggle('is-folded', folded);
  const toggle = el('button', { class: 'changes-toggle grow', type: 'button', 'aria-expanded': String(!folded), 'data-tip': folded ? '展開清單' : '收起清單，讓出位置看對話',
    html: icon(folded ? 'right' : 'down'), onclick: () => { try { localStorage.setItem('notes.assistFolded', folded ? '' : '1'); } catch {} drawChanges(); } });
  toggle.append(el('b', { textContent: `${A.changes.length} 頁等你確認` }));
  box.append(el('div', { class: 'changes-head' }, toggle,
    el('button', { class: 'btn btn-sm', type: 'button', textContent: '全部放棄', 'data-tip': '筆記維持原樣', onclick: () => discardChanges(null).catch(fail) }),
    el('button', { class: 'btn btn-sm btn-primary', type: 'button', textContent: '全部寫入', onclick: () => applyChanges(null).catch(fail) })));
  if (folded) return;
  for (const change of A.changes) {
    const warn = changeWarn(change);
    const row = el('div', { class: 'change' + (view.type === 'review' && view.key === change.key ? ' is-active' : ''), role: 'button', tabIndex: 0, 'aria-label': `看 ${change.name} 的前後對照` },
      el('span', { class: `badge op-${change.op}`, textContent: OP_LABEL[change.op] }),
      el('span', { class: 'change-name grow', textContent: change.renamed && change.op !== 'move' ? `${change.oldName} → ${change.name}` : change.name }),
      warn ? el('span', { class: 'change-warn', 'data-tip': warn, 'aria-label': warn, html: icon('alert') }) : null);
    const showIt = () => go({ type: 'review', key: change.key });
    row.addEventListener('click', showIt);
    row.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); showIt(); } });
    box.append(row);
  }
  box.append(el('p', { class: 'hint changes-foot', textContent: '點一頁看前後對照。寫入之前，筆記都沒有被動到。' }));
}

async function applyChanges(keys) {
  await flush();
  const result = await api.assistantApply(A.session, keys);
  A.changes = result.changes;
  A.canUndo = result.canUndo;
  await afterNotesChanged(result.applied.find((item) => item.rel)?.rel);
  if (result.applied.length) toast(`已寫入 ${result.applied.length} 頁`, { action: { label: '復原', run: () => undoApply().catch(fail) } });
  for (const item of result.skipped) toast(`${item.name} 沒有寫入：${item.message}`, { kind: 'error' });
}

async function discardChanges(keys) {
  if (keys === null && !(await showDialog({ title: '放棄全部的修改？', message: `助理改的 ${A.changes.length} 頁都不寫入，筆記維持原樣。`, confirmText: '全部放棄', danger: true }))) return;
  A.changes = await api.assistantDiscard(A.session, keys);
  await afterNotesChanged(null);
}

async function undoApply() {
  await flush();
  const result = await api.assistantUndo(A.session);
  A.canUndo = false;
  await afterNotesChanged(null);
  if (result.restored.length) toast(`已復原 ${result.restored.length} 頁`);
  for (const item of result.skipped) toast(`${item.name}：${item.message}`, { kind: 'error' });
}

// 筆記被寫入或復原之後：開著的編輯器內容已經舊了，收掉重讀；正在看的對照頁處理完了就換下一頁或回到筆記。
async function afterNotesChanged(showRel) {
  if (open) { const o = open; open = null; clearTimeout(o.timer); await o.ed.destroy(); }
  await reload();
  if (view.type === 'review' && !A.changes.some((change) => change.key === view.key)) {
    if (A.changes.length) view = { type: 'review', key: A.changes[0].key };
    else if (showRel && lib.notes.some((n) => n.rel === showRel)) view = { type: 'note', rel: showRel };
    else view = lib.notes.length ? { type: 'note', rel: lib.notes[0].rel } : { type: 'pending' };
  }
  if (view.type === 'note' && !lib.notes.some((n) => n.rel === view.rel)) view = showRel && lib.notes.some((n) => n.rel === showRel) ? { type: 'note', rel: showRel } : { type: 'pending' };
  drawChanges();
  render();
}

// ---------- 前後對照 ----------
// 把 Markdown 切成一段一段（空行分隔；程式碼區塊整塊算一段），比出哪些段落是新加的、哪些被拿掉。
function mdBlocks(md) {
  const blocks = [];
  let current = [];
  let fenced = false;
  const push = () => { if (current.length) blocks.push(current.join('\n')); current = []; };
  for (const line of String(md || '').split('\n')) {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
    if (!fenced && line.trim() === '') push();
    else current.push(line);
  }
  push();
  return blocks;
}

function diffBlocks(before, after) {
  const a = mdBlocks(before);
  const b = mdBlocks(after);
  const key = (text) => text.replace(/\s+/g, ' ').trim();
  const ka = a.map(key);
  const kb = b.map(key);
  // 最長共同子序列
  const lcs = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i -= 1) for (let j = b.length - 1; j >= 0; j -= 1) lcs[i][j] = ka[i] === kb[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const parts = [];
  const add = (kind, text) => { const last = parts[parts.length - 1]; if (last && last.kind === kind) last.blocks.push(text); else parts.push({ kind, blocks: [text] }); };
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && ka[i] === kb[j]) { add('same', b[j]); i += 1; j += 1; }
    else if (i < a.length && (j >= b.length || lcs[i + 1][j] >= lcs[i][j + 1])) { add('gone', a[i]); i += 1; }
    else { add('new', b[j]); j += 1; }
  }
  return parts;
}

function diffView(before, after) {
  const box = el('div', { class: 'diff' });
  const parts = diffBlocks(before, after);
  if (!parts.some((part) => part.kind !== 'same')) box.append(el('p', { class: 'hint', textContent: '內容沒有變。' }));
  for (const part of parts) {
    const body = () => renderNoteMd(part.blocks.join('\n\n'), lib.dataDir);
    if (part.kind === 'same' && part.blocks.length > UNCHANGED_FOLD) {
      const fold = el('details', { class: 'diff-same' }, el('summary', { textContent: `沒有變動的 ${part.blocks.length} 段` }));
      fold.addEventListener('toggle', () => { if (fold.open && fold.children.length === 1) fold.append(body()); });
      box.append(fold);
    } else {
      box.append(el('div', { class: `diff-${part.kind}`, 'aria-label': { same: '沒有變動', new: '新加的內容', gone: '拿掉的內容' }[part.kind] }, body()));
    }
  }
  return box;
}

function renderReview(key) {
  const change = A.changes.find((item) => item.key === key);
  if (!change) {
    view = lib.notes.length ? { type: 'note', rel: lib.notes[0].rel } : { type: 'pending' };
    return render();
  }
  drawChanges();
  const lines = {
    modify: '助理修改了這一頁。綠色是新加的，紅色是拿掉的。',
    create: '助理新增了這一頁。',
    move: `只改名稱，內容沒有變：${change.oldName} → ${change.name}`,
    delete: '助理要刪除這一頁。寫入後會放進「最近刪除」，30 天內可以還原。',
  };
  const sheet = el('div', { class: 'sheet review' },
    el('div', { class: 'note' }, el('h1', { textContent: change.title })),
    el('p', { class: 'review-what' }, el('span', { class: `badge op-${change.op}`, textContent: OP_LABEL[change.op] }), el('span', { textContent: lines[change.op] }),
      change.renamed && change.op === 'modify' ? el('span', { textContent: `名稱也改了：${change.oldName} → ${change.name}` }) : null));
  if (change.lost.length) {
    sheet.append(el('div', { class: 'review-lost' }, el('b', { textContent: `這 ${change.lost.length} 行原本的內容，寫入後就不在任何頁面了（不是搬到別頁）。確認是不是真的要拿掉：` }),
      el('ul', {}, ...change.lost.slice(0, 20).map((line) => el('li', { textContent: line }))),
      change.lost.length > 20 ? el('p', { class: 'hint', textContent: `還有 ${change.lost.length - 20} 行，見下方紅色的部分。` }) : null));
  }
  if (change.op === 'delete') sheet.append(el('div', { class: 'diff' }, el('div', { class: 'diff-gone' }, renderNoteMd(change.oldMd, lib.dataDir))));
  else if (change.op === 'create') sheet.append(el('div', { class: 'diff' }, el('div', { class: 'diff-new' }, renderNoteMd(change.newMd, lib.dataDir))));
  else if (change.op === 'move') sheet.append(renderNoteMd(change.newMd, lib.dataDir));
  else sheet.append(diffView(change.oldMd, change.newMd));
  frame({
    title: change.name,
    meta: '筆記助理的修改，還沒寫入',
    notice: change.conflict ? `${change.conflict}這一頁不會被寫入。可以放棄這一頁的修改，再請助理重做一次。` : '',
    actions: [
      el('button', { class: 'btn btn-sm', textContent: '放棄這一頁', 'data-tip': '這一頁維持原樣', onclick: () => discardChanges([key]).catch(fail) }),
      el('button', { class: 'btn btn-sm btn-primary', textContent: '寫入這一頁', disabled: Boolean(change.conflict), onclick: () => applyChanges([key]).catch(fail) }),
    ],
    body: sheet,
  });
}

// ---------- 事件 ----------
$('btnAssist').addEventListener('click', () => setAssist(!assistOn()));
$('assistClose').addEventListener('click', () => setAssist(false));
$('assistNew').addEventListener('click', async () => {
  if (A.running) return toast('助理還在做事，先按「停止」。');
  if (A.changes.length && !(await showDialog({ title: '開新對話？', message: `還有 ${A.changes.length} 頁的修改沒有確認。開新對話會放棄它們，筆記維持原樣。`, confirmText: '放棄並開新對話', danger: true }))) return;
  if (A.session) await api.assistantForget(A.session).catch(fail); // 不留對話歷史：紀錄與還沒確認的修改一起刪掉
  const wasReview = view.type === 'review';
  forgetSession();
  if (wasReview) { view = lib.notes.length ? { type: 'note', rel: lib.notes[0].rel } : { type: 'pending' }; render(); }
  assistInput.focus();
});
$('assistForm').addEventListener('submit', (e) => { e.preventDefault(); sendToAssistant(); });
assistInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendToAssistant(); }
});
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'j') { e.preventDefault(); setAssist(!assistOn()); }
});
try { if (localStorage.getItem('notes.assist')) setAssist(true); } catch {}
