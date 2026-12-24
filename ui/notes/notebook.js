const $ = (id) => document.getElementById(id);
const main = $('main');

let lib = { notes: [], pages: [], log: [], trash: [], reminders: [], now: '', canUndo: false, dataDir: '', kbLinks: {}, kbDefault: { target: '', title: '' }, addAfterSave: false };
let cfg = {};
let view = { type: 'pending' };
let open = null; // 目前開著的筆記：{ rel, meta, ed, dirty, timer, stamp }
let P = null; // 整理預覽：{ results, pageIds, cur, level, custom }
let pv = null; // 預覽畫面的編輯器
let busy = false; // 模型正在整理。這段時間照樣可以看別的筆記，整理中的畫面從側邊欄回得去
let ready = null; // 整理好了、但使用者當時在看別的畫面：結果先放這裡（內容和 P 一樣），等他回來看
let searchResults = null;
let drawn = 0; // 每畫一次畫面加一。編輯器是非同步建立的，建好時要確認畫面沒有被換掉
let closedCats = new Set(); // 側邊欄收起來的分類

const hasContent = (p) => p.md.trim();
const pending = () => lib.pages.filter(hasContent);
const sameTitle = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase();
const fail = (e) => (/^已取消/.test(e.message || '') ? toast(e.message) : toast(e.message || String(e), { kind: 'error' }));
const categories = () => [...new Set(lib.notes.map((n) => n.category))];
// 對話框裡選主題的欄位：現有的用選的，要新的才自己打
const topicField = (value) => ({ name: 'category', label: '主題', value, choices: categories(), newLabel: '新的主題', placeholder: '例如：IT 環境' });

async function reload() {
  [lib, cfg] = await Promise.all([api.listNotes(), api.getConfig()]);
  renderNav();
}

// ---------- 編輯器（工具列與右鍵選單在 editing.js） ----------
const mountEditor = (host, options) => mountNoteEditor(host, { ...options, dataDir: () => lib.dataDir });

// ---------- 自動儲存 ----------
function setSaved(text) {
  const s = $('saveState');
  if (s) s.textContent = text;
}
let asking = false;
async function flush() {
  if (!open || asking) return;
  clearTimeout(open.timer);
  if (!open.dirty) return;
  open.dirty = false;
  const o = open;
  try {
    // 這個頁面在開著的期間被別的軟體改過：先問要留哪一份，不要悄悄蓋掉
    if ((await api.noteStamp(o.rel)) !== o.stamp) {
      asking = true;
      const mine = await showDialog({ title: '這個頁面在別的地方被改過', message: '你開著這個頁面的時候，檔案被其他軟體修改了。要用你現在畫面上的內容存檔嗎？選「改用檔案的內容」會放棄你在這裡的修改。兩種做法，被蓋掉的那一份都會留在筆記資料夾的 .history 裡。', confirmText: '用我畫面上的內容', cancelText: '改用檔案的內容' });
      asking = false;
      if (!mine) {
        if (open === o) {
          open = null;
          await o.ed.destroy();
          render();
        }
        return;
      }
    }
    await api.writeNote({ rel: o.rel, title: o.meta.title, category: o.meta.category, tags: o.meta.tags, summary: o.meta.summary, md: o.ed.getMarkdown() });
    o.stamp = await api.noteStamp(o.rel);
    if (open === o) setSaved('已儲存');
  } catch (e) {
    asking = false;
    o.dirty = true;
    setSaved('沒有存成功');
    fail(e);
  }
}
function touch() {
  if (!open) return;
  open.dirty = true;
  setSaved('儲存中');
  clearTimeout(open.timer);
  open.timer = setTimeout(flush, 800);
}
async function closeOpen() {
  await flush();
  const o = open;
  open = null;
  await o?.ed.destroy();
}

// 離開目前畫面前：筆記先存好；整理結果還沒存檔就先問
async function leaveOk() {
  if (P && !(await showDialog({ title: '離開整理結果？', message: '整理結果還沒存檔。離開後隨手記會保持原樣，可以之後再整理。', confirmText: '離開，不存檔', danger: true }))) return false;
  P = null;
  await closeOpen();
  return true;
}

async function go(next) {
  if (!(await leaveOk())) return;
  view = next;
  render();
}

// ---------- 側欄 ----------
function setCollapsed(on) {
  document.body.classList.toggle('side-collapsed', on);
  try {
    localStorage.setItem('notes.sideCollapsed', on ? '1' : '');
  } catch {}
}
const collapsed = () => document.body.classList.contains('side-collapsed');

// 左側面板與筆記助理的寬度：拖邊緣調整，點兩下恢復預設，方向鍵一次動一點。記在這台電腦上，下次打開還是一樣。
// side 是面板在視窗的哪一邊：左邊的往右拖變寬，右邊的往左拖變寬。
function resizable(handle, { variable, key, min, max, side }) {
  const root = document.body;
  const apply = (width) => {
    const value = Math.round(Math.min(max, Math.max(min, width)));
    root.style.setProperty(variable, value + 'px');
    return value;
  };
  const current = () => handle.parentElement.getBoundingClientRect().width;
  const save = (value) => { try { localStorage.setItem(key, String(value)); } catch {} };
  const reset = () => { root.style.removeProperty(variable); try { localStorage.removeItem(key); } catch {} };
  try {
    const saved = Number(localStorage.getItem(key));
    if (saved) apply(saved);
  } catch {}
  handle.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = current();
    let value = startWidth;
    handle.setPointerCapture(e.pointerId);
    handle.classList.add('is-dragging');
    root.classList.add('is-resizing');
    const move = (ev) => { value = apply(startWidth + (side === 'left' ? ev.clientX - startX : startX - ev.clientX)); };
    const up = () => {
      handle.removeEventListener('pointermove', move);
      handle.classList.remove('is-dragging');
      root.classList.remove('is-resizing');
      if (Math.abs(value - startWidth) >= 1) save(value);
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', up, { once: true });
    handle.addEventListener('pointercancel', up, { once: true });
  });
  handle.addEventListener('dblclick', reset);
  handle.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const wider = (e.key === 'ArrowRight') === (side === 'left');
    save(apply(current() + (wider ? 16 : -16)));
  });
}
resizable($('sideResize'), { variable: '--side-w', key: 'notes.sideWidth', min: 180, max: 520, side: 'left' });
resizable($('assistResize'), { variable: '--assist-w', key: 'notes.assistWidth', min: 280, max: 900, side: 'right' });

function navItem(active, iconName, title, extra, onClick) {
  return el('button', { class: 'nav-item' + (active ? ' is-active' : ''), onclick: onClick }, iconName ? el('span', { html: icon(iconName) }) : null, el('span', { class: 't', textContent: title }), extra || null);
}

async function moveNote(rel, category) {
  try {
    const wasOpen = open?.rel === rel;
    if (wasOpen) await closeOpen();
    const next = await api.relocateNote(rel, { category });
    await reload();
    if (wasOpen || view.rel === rel) {
      view = { type: 'note', rel: next };
      render();
    }
  } catch (e) {
    fail(e);
  }
}

function noteMenu(note) {
  const others = categories().filter((c) => c !== note.category);
  return [
    { label: '開啟', onPick: () => go({ type: 'note', rel: note.rel }) },
    { label: '在檔案總管中顯示', onPick: () => api.revealNote(note.rel) },
    { label: '複製內容', hint: '複製成 Markdown 文字', onPick: () => copyNote(note.rel) },
    { separator: true },
    { label: '改名', onPick: () => renameNote(note) },
    { label: '移到其他主題', children: [
      ...others.map((c) => ({ label: c, onPick: () => moveNote(note.rel, c) })),
      ...(others.length ? [{ separator: true }] : []),
      { label: '新的主題', onPick: async () => {
        const v = await showDialog({ title: `把「${note.title}」移到新的主題`, fields: [{ name: 'category', label: '主題名稱' }], confirmText: '移過去' });
        if (v && v.category) moveNote(note.rel, v.category);
      } },
    ] },
    { separator: true },
    { label: '刪除', hint: '30 天內可以從「最近刪除」還原', danger: true, onPick: () => removeNote(note) },
  ];
}

function categoryMenu(cat) {
  return [
    { label: '在這個主題新增頁面', onPick: () => newPage(cat) },
    { separator: true },
    { label: '改主題名稱', onPick: async () => {
      const v = await showDialog({ title: '改主題名稱', fields: [{ name: 'name', label: '主題名稱', value: cat }], confirmText: '儲存' });
      if (!v || !v.name || v.name === cat) return;
      try {
        const rel = open?.rel;
        const title = open?.meta.title;
        await closeOpen();
        await api.renameCategory(cat, v.name);
        await reload();
        if (rel) view = { type: 'note', rel: lib.notes.find((n) => n.title === title)?.rel };
        render();
      } catch (e) {
        fail(e);
      }
    } },
    { label: '在檔案總管中顯示', onPick: () => api.revealCategory(cat) },
  ];
}

function toggleCat(name) {
  if (closedCats.has(name)) closedCats.delete(name);
  else closedCats.add(name);
  try {
    localStorage.setItem('notes.closedCats', JSON.stringify([...closedCats]));
  } catch {}
  renderNav();
}

function renderNav() {
  const nav = $('nav');
  nav.textContent = '';
  if (searchResults) {
    nav.append(el('div', { class: 'nav-group', textContent: searchResults.length ? `找到 ${searchResults.length} 個頁面` : '找不到符合的頁面' }));
    for (const r of searchResults) {
      nav.append(navItem(view.rel === r.rel, 'book', r.title, el('small', { textContent: r.count > 1 ? `${r.category}・${r.count} 處` : r.category }), () => openFound(r.rel)));
      if (r.snippet) nav.append(el('div', { class: 'nav-snippet', textContent: r.snippet }));
    }
    return;
  }
  if (busy) nav.append(navItem(view.type === 'working', 'spark', '整理中', el('small', { id: 'navWork', textContent: working ? `${seconds(working.started)} 秒` : '' }), () => go({ type: 'working' })));
  if (ready) nav.append(navItem(false, 'spark', '整理好了，查看結果', el('span', { class: 'count', textContent: ready.results.length, 'aria-label': `${ready.results.length} 份等你確認` }), openReady));
  const n = pending().length;
  nav.append(navItem(view.type === 'pending' || view.type === 'preview', 'inbox', '待整理的隨手記', n ? el('span', { class: 'count', textContent: n, 'aria-label': `${n} 頁待整理` }) : null, () => go({ type: 'pending' })));
  nav.append(navItem(view.type === 'log', 'clock', '整理紀錄', null, () => go({ type: 'log' })));
  const todo = lib.reminders.filter((r) => !r.done);
  const late = todo.filter((r) => r.due <= lib.now).length;
  nav.append(navItem(view.type === 'reminders', 'bell', '提醒', late ? el('span', { class: 'count', textContent: late, 'aria-label': `${late} 筆過期` }) : todo.length ? el('small', { textContent: todo.length }) : null, () => go({ type: 'reminders' })));
  if (lib.trash.length) nav.append(navItem(view.type === 'trash', 'trash', '最近刪除', el('small', { textContent: lib.trash.length }), () => go({ type: 'trash' })));
  let cat = null;
  for (const note of lib.notes) {
    if (note.category !== cat) {
      const name = (cat = note.category);
      const shut = closedCats.has(name);
      const count = lib.notes.filter((x) => x.category === name).length;
      const head = el('div', { class: 'nav-group' + (shut ? ' is-shut' : '') },
        el('button', { class: 'nav-fold', 'aria-expanded': String(!shut), 'data-tip': shut ? '展開這個主題' : '收起這個主題', onclick: () => toggleCat(name) },
          el('span', { html: icon(shut ? 'right' : 'down') }), el('span', { class: 't', textContent: name }), shut ? el('small', { textContent: count }) : null),
        el('button', { class: 'nav-add', 'aria-label': `在「${name}」新增頁面`, 'data-tip': '在這個主題新增頁面', html: icon('plus'), onclick: () => newPage(name) }));
      head.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        showMenu({ x: e.clientX, y: e.clientY }, categoryMenu(name));
      });
      // 把筆記拖到分類名稱上就會移過去
      head.addEventListener('dragover', (e) => {
        e.preventDefault();
        head.classList.add('is-drop');
      });
      head.addEventListener('dragleave', () => head.classList.remove('is-drop'));
      head.addEventListener('drop', (e) => {
        e.preventDefault();
        head.classList.remove('is-drop');
        const rel = e.dataTransfer.getData('text/deska-note');
        if (rel && lib.notes.find((x) => x.rel === rel)?.category !== name) moveNote(rel, name);
      });
      nav.append(head);
    }
    if (closedCats.has(cat)) continue;
    const kbState = lib.kbLinks[note.rel]?.status;
    const item = navItem(view.type === 'note' && view.rel === note.rel, null, note.title, el('small', { textContent: note.updated.slice(5) }), () => go({ type: 'note', rel: note.rel }));
    if (kbState) item.querySelector('small').before(el('span', { class: 'kb-mark is-' + kbState, role: 'img', 'aria-label': KB_TIPS[kbState], 'data-tip': KB_TIPS[kbState], html: icon(kbState === 'added' ? 'check' : 'library') }));
    item.draggable = true;
    item.addEventListener('dragstart', (e) => e.dataTransfer.setData('text/deska-note', note.rel));
    item.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      showMenu({ x: e.clientX, y: e.clientY }, noteMenu(note));
    });
    nav.append(item);
  }
}

// ---------- 加入知識庫 ----------
// 每份筆記的狀態在 lib.kbLinks：queued（整理中或等確認）、added（已加入）、changed（加入後又改過）。沒加入過的不在裡面。
const KB_TIPS = {
  queued: '已經送去整理。整理完會停在「等你確認」，確認後才會寫進知識庫',
  added: '知識庫裡的內容和這個頁面一樣',
  changed: '加入知識庫之後這個頁面又改過，知識庫裡還是舊的內容',
};

// 正在送出的頁面。送出要先檢查知識庫，會花幾秒：這段時間按鈕轉圈並鎖住，免得以為沒反應又按一次。
const kbSending = new Set();

async function addToKb(rels, target) {
  if (rels.some((rel) => kbSending.has(rel))) return;
  rels.forEach((rel) => kbSending.add(rel));
  drawKbActions();
  let done;
  try {
    await flush(); // 還沒存檔的修改先存，送出去的才是畫面上的內容
    done = await api.addToKb(rels, target || null);
    await reload();
  } finally {
    rels.forEach((rel) => kbSending.delete(rel));
    if (!P) drawKbActions();
  }
  toast(`已送去整理，完成後請到整理進度確認，才會寫進「${done.title}」`, { action: { label: '看整理進度', run: () => api.openKbProgress().catch(fail) }, duration: 9000 });
}

// 選知識庫的選單。清單要檢查每個知識庫，會花一點時間，所以按了才查。
async function pickKb(anchor, current, onPick) {
  if (anchor.disabled) return;
  let found;
  const before = anchor.innerHTML;
  anchor.disabled = true;
  anchor.setAttribute('aria-busy', 'true');
  anchor.replaceChildren(el('span', { class: 'spinner' }), ...(anchor.classList.contains('iconbtn') ? [] : ['正在讀取知識庫清單…']));
  try {
    found = await api.kbTargets();
  } catch (e) {
    return fail(e);
  } finally {
    anchor.disabled = false;
    anchor.removeAttribute('aria-busy');
    anchor.innerHTML = before;
  }
  if (!found.targets.length) return toast('還沒有知識庫。請先到設定頁的「知識庫」建立一個。', { action: { label: '開啟設定', run: () => api.openSettings() } });
  showMenu(anchor, found.targets.map((t) => ({ label: t.title, hint: t.writable ? '' : t.reason, value: t.target, disabled: !t.writable, selected: t.target === current })), { align: 'right', onPick });
}

function kbActions(rel) {
  const link = lib.kbLinks[rel];
  const kb = link ? { target: link.kb, title: link.title } : lib.kbDefault;
  const send = (target) => addToKb([rel], target).catch(fail);
  const arrow = el('button', { class: 'iconbtn kb-pick', 'aria-label': '選擇知識庫', 'aria-haspopup': 'menu', 'data-tip': '加入別的知識庫（會記住這次選的）', html: icon('down') });
  arrow.addEventListener('click', () => pickKb(arrow, kb.target, send));
  if (kbSending.has(rel)) {
    return [el('button', { class: 'btn btn-sm', disabled: true, 'aria-busy': 'true', 'data-tip': '正在檢查知識庫並送出，通常幾秒鐘' }, el('span', { class: 'spinner' }), '正在送出…')];
  }
  if (link?.status === 'queued') {
    return [el('button', { class: 'btn btn-sm', 'data-tip': KB_TIPS.queued, html: icon('library'), onclick: () => api.openKbProgress().catch(fail) }, `正在加入「${link.title}」，看進度`)];
  }
  let label = '加入知識庫';
  let run = () => pickKb(main_, '', send);
  let tip = '把這個頁面交給 AI 整理進知識庫。整理完會先讓你確認';
  let main_;
  if (link?.status === 'added') {
    label = `已加入「${kb.title}」`;
    tip = KB_TIPS.added;
    run = null;
  } else if (link?.status === 'changed') {
    label = `更新到「${kb.title}」`;
    tip = KB_TIPS.changed + '。按這裡把新的內容送過去';
    run = () => send(kb.target);
  } else if (kb.target) {
    label = `加入「${kb.title}」`;
    run = () => send(kb.target);
  }
  main_ = el('button', { class: 'btn btn-sm' + (link?.status === 'changed' ? ' is-due' : ''), 'data-tip': tip, html: icon(link?.status === 'added' ? 'check' : 'library'), disabled: !run, onclick: () => run?.() }, label);
  return [el('span', { class: 'kb-group' }, main_, arrow)];
}

function drawKbActions() {
  const host = $('kbActions');
  if (host && view.type === 'note') host.replaceChildren(...kbActions(view.rel));
}

// ---------- 畫面骨架 ----------
function frame({ title, meta, actions = [], band, notice, body, foot }) {
  main.textContent = '';
  finder = null; // 搜尋列跟著畫面一起清掉了
  const expand = el('button', { class: 'iconbtn side-expand', 'aria-label': '展開側邊欄', html: icon('sidebar'), onclick: () => setCollapsed(false) });
  // 助理收起來的時候，每個畫面右上角都有一顆按鈕可以叫它出來
  const assist = el('button', { class: 'iconbtn assist-open', 'aria-label': '筆記助理', 'data-tip': '筆記助理 Ctrl+J', html: icon('spark'), onclick: () => setAssist(true) });
  main.append(el('div', { class: 'topbar' }, expand, el('b', { textContent: title }), el('span', { class: 'meta grow', textContent: meta || '' }), ...actions, assist));
  if (band) main.append(band);
  if (notice) main.append(el('div', { class: 'notice' }, el('span', { html: icon('alert') }), el('span', { textContent: notice })));
  main.append(el('div', { class: 'scroll' }, body));
  if (foot) main.append(foot);
}
const center = (...kids) => el('div', { class: 'center' }, ...kids);

function render() {
  drawn += 1;
  pv?.destroy();
  pv = null;
  for (const box of main.querySelectorAll('.note-view')) box.dispose?.(); // 唯讀內容用的編輯器一併收掉
  renderNav();
  if (view.type === 'working' && !working) view = { type: 'pending' }; // 整理已經結束
  if (view.type === 'working') return frame({ title: '整理中', body: center(el('span', { class: 'spinner' }), el('h2', { id: 'workMsg', textContent: working.message || '正在整理' }),
    el('p', { id: 'workStat', role: 'status', textContent: workStat() }), el('div', { class: 'work-tail', id: 'workTail', 'aria-label': '模型最新的輸出', hidden: true }),
    el('button', { class: 'btn btn-sm', textContent: '取消整理', 'data-tip': '不等了。隨手記的內容不會變', onclick: () => api.cancelOrganize().catch(fail) }),
    el('p', { class: 'hint', textContent: '整理的時候可以先去看別的頁面或提醒，好了會通知你。' })) });
  if (view.type === 'preview' && P) return renderPreview();
  if (view.type === 'log') return renderLog();
  if (view.type === 'trash') return renderTrash();
  if (view.type === 'reminders') return renderReminders();
  if (view.type === 'review') return renderReview(view.key); // 筆記助理的修改：前後對照（assistant.js）
  if (view.type === 'note' && view.rel) return renderNoteView(view.rel);
  renderPending();
}

// ---------- 待整理 ----------
let pendingPageId = null; // 目前看的是哪一頁
let pendingAt = 0;        // 它在清單裡第幾個：那一頁整理掉之後，停在原本的位置
let pendingTurn = null;
const pendingPicked = new Set(); // 勾選要一起整理的頁（頁的代號）
function renderPending() {
  const list = pending();
  if (!list.length && !lib.notes.length) {
    // 第一次打開：還沒有任何筆記，也沒有待整理的隨手記。說明這裡怎麼用。
    const step = (n, title, text) => el('li', {}, el('span', { class: 'n', textContent: String(n) }), el('div', {}, el('b', { textContent: title }), el('span', { textContent: text })));
    return frame({
      title: '筆記本',
      body: el('div', { class: 'center first', id: 'firstRun' },
        el('h2', { textContent: '筆記本還是空的' }),
        el('p', { textContent: '這裡放整理好的筆記。不用先想分類，照下面三步就可以開始。' }),
        el('ol', { class: 'first-steps' },
          step(1, '寫隨手記', `按 ${cfg.hotkey || '系統匣選單的「隨手記」'} 跳出便條，想到什麼就寫，不用管格式。`),
          step(2, '按「整理」', 'AI 會把零散的隨手記整理成有主題、有頁面的筆記；存進去之前你可以先看過。'),
          step(3, '想讓它查得到，就加入知識庫', '筆記預設只有你自己看得到。在頁面上按「加入知識庫」，之後提問時才會查到它。')),
        el('div', { class: 'row-actions' },
          el('button', { class: 'btn btn-primary', id: 'firstNote', textContent: '寫第一則隨手記', onclick: () => api.showSticky().catch(fail) }),
          el('button', { class: 'btn', id: 'firstManual', textContent: '不經過 AI，直接建立主題和頁面', onclick: () => newPage() })),
        el('p', { class: 'hint', textContent: `筆記存放在 ${lib.dataDir || '這台電腦'}，可以到設定頁的「筆記」分頁換位置。` })),
    });
  }
  if (!list.length) {
    return frame({
      title: '待整理的隨手記',
      body: center(el('h2', { textContent: '目前沒有待整理的內容' }), el('p', { textContent: `按 ${cfg.hotkey || '快捷鍵'} 叫出隨手記，想到什麼就寫。寫完回到這裡，或直接在隨手記上按「整理」。` })),
    });
  }
  for (const id of [...pendingPicked]) if (!list.some((x) => x.id === id)) pendingPicked.delete(id);
  // 和隨手記一樣一次看一頁，用左右按鈕（或鍵盤的左右鍵）換頁。記的是頁的代號：清單變了還是停在同一頁。
  let at = list.findIndex((p) => p.id === pendingPageId);
  if (at < 0) at = Math.min(Math.max(pendingAt, 0), list.length - 1);
  const p = list[at];
  pendingPageId = p.id;
  pendingAt = at;
  const turn = (step) => {
    const next = list[at + step];
    if (!next) return;
    pendingPageId = next.id;
    render();
  };
  pendingTurn = turn;
  const pager = el('div', { class: 'pend-pager', role: 'group', 'aria-label': '換頁' },
    el('button', { class: 'iconbtn', id: 'pendPrev', 'aria-label': '上一頁', 'data-tip': '上一頁 ←', html: icon('left'), disabled: at === 0, onclick: () => turn(-1) }),
    el('span', { class: 'pager-at', id: 'pendAt', 'aria-live': 'polite', textContent: `${at + 1} / ${list.length}` }),
    el('button', { class: 'iconbtn', id: 'pendNext', 'aria-label': '下一頁', 'data-tip': '下一頁 →', html: icon('right'), disabled: at === list.length - 1, onclick: () => turn(1) }));
  // 勾選這一頁：隨手亂記的不勾，其他勾起來一起整理
  const tick = el('input', { type: 'checkbox', class: 'switch-input', id: 'pendPick', checked: pendingPicked.has(p.id) });
  tick.addEventListener('change', () => {
    if (tick.checked) pendingPicked.add(p.id);
    else pendingPicked.delete(p.id);
    render();
  });
  const pick = el('label', { class: 'switch', 'data-tip': '勾選想整理的頁，再按右上的「整理勾選的」' }, tick, el('span', { class: 'track' }), el('span', { textContent: '勾選這一頁' }));
  const picked = list.filter((x) => pendingPicked.has(x.id));
  const box = el('div', { class: 'listing' },
    el('div', { class: 'card pend-card' },
      el('div', { class: 'card-head' }, pager, pick, el('span', { class: 'grow' }),
        el('button', { class: 'btn btn-sm', textContent: '不整理，直接歸檔', 'data-tip': '原樣存成筆記本裡的頁面，不經過 AI', onclick: () => fileAsIs(p) }),
        el('button', { class: 'btn btn-sm', textContent: '整理到指定的地方', 'data-tip': '先選好要放進哪個主題或接在哪個頁面，整理完就直接在那裡', onclick: () => startOrganize({ scope: 'page', pageId: p.id, pick: true }) }),
        el('button', { class: 'btn btn-sm', textContent: '只整理這一頁', onclick: () => startOrganize({ scope: 'page', pageId: p.id }) })),
      renderNoteMd(p.md, lib.dataDir)));
  frame({
    title: '待整理的隨手記',
    meta: picked.length ? `${list.length} 頁，已勾選 ${picked.length} 頁` : `${list.length} 頁`,
    actions: picked.length
      ? [el('button', { class: 'btn btn-sm', textContent: '取消勾選', onclick: () => { pendingPicked.clear(); render(); } }),
        el('button', { class: 'btn', textContent: `整理全部（${list.length} 頁）`, 'data-tip': TOGETHER, onclick: () => startOrganize({ scope: 'all' }) }),
        el('button', { class: 'btn btn-primary', textContent: `整理勾選的 ${picked.length} 頁`, 'data-tip': picked.length > 1 ? TOGETHER : '', onclick: () => startOrganize({ scope: 'picked', pageIds: picked.map((x) => x.id) }) })]
      : [el('button', { class: 'btn btn-primary', textContent: `整理全部（${list.length} 頁）`, 'data-tip': list.length > 1 ? TOGETHER : '', onclick: () => startOrganize({ scope: 'all' }) })],
    body: box,
  });
}

// ---------- 整理 ----------
const opts = () => ({ level: P ? P.level : cfg.level, custom: P ? P.custom : cfg.customPrompt });

// 整理時模型在做什麼：殼層每隔一小段時間送來最新的狀態，秒數由這裡自己算，沒有新消息時畫面也在動。
let working = null; // { started, step, activity, message }
const STAGE_TEXT = { waiting: '等模型開始回應', thinking: '模型思考中', replying: '模型正在寫', retrying: '重新送出' };
const seconds = (since) => Math.max(0, Math.round((Date.now() - since) / 1000));
function workStat() {
  if (!working) return '';
  const a = working.activity;
  const parts = [`已經 ${seconds(working.started)} 秒`];
  if (!a) parts.push('準備中');
  else {
    parts.push(a.stage === 'waiting' ? `${STAGE_TEXT.waiting}（${seconds(working.step)} 秒）` : STAGE_TEXT[a.stage] || '');
    if (a.thinking) parts.push(`思考 ${a.thinking.toLocaleString()} 字`);
    if (a.reply) parts.push(`已寫 ${a.reply.toLocaleString()} 字`);
  }
  return parts.filter(Boolean).join(' · ');
}
function drawWork() {
  const side = $('navWork');
  if (side && working) side.textContent = `${seconds(working.started)} 秒`;
  const stat = $('workStat');
  if (!stat || !working) return;
  stat.textContent = workStat();
  const tail = $('workTail');
  const a = working.activity;
  const text = a ? a.note || a.tail || '' : '';
  tail.hidden = !text;
  tail.textContent = text;
}

async function work(message, fn) {
  const back = view;
  busy = true;
  working = { started: Date.now(), step: Date.now(), activity: null, message };
  const timer = setInterval(drawWork, 1000);
  view = { type: 'working' };
  render();
  try {
    return await fn();
  } catch (e) {
    if (view.type === 'working') view = back.type === 'working' ? { type: 'pending' } : back; // 使用者已經去看別的畫面就不動它
    throw e;
  } finally {
    clearInterval(timer);
    working = null;
    busy = false;
    renderNav();
  }
}

// 整理好了：使用者還在等就直接給他看；已經去做別的事就先收著，通知他，不打斷他正在做的事。
function deliver(result, waiting = view.type === 'working') {
  if (waiting) {
    P = result;
    view = { type: 'preview' };
    return render();
  }
  ready = result;
  renderNav();
  toast('整理好了，結果等你確認', { action: { label: '看結果', run: openReady }, duration: 15000 });
}
async function openReady() {
  if (!ready || !(await leaveOk())) return;
  P = ready;
  ready = null;
  view = { type: 'preview' };
  render();
}
// 還在整理，或上一次的結果還沒看：不能再開始一次。
function occupied() {
  if (busy) toast('上一次整理還在進行。', { action: { label: '看進度', run: () => go({ type: 'working' }) } });
  else if (ready) toast('上一次整理的結果還沒看。先看結果，存檔或取消之後再整理。', { action: { label: '看結果', run: openReady } });
  return busy || !!ready;
}

const TOGETHER = '一起整理的幾頁會合成一份，存成同一個頁面。要分開放就一頁一頁整理';

// 不整理，直接歸檔：這一頁隨手記原樣存成筆記本裡的頁面，不經過 AI。名稱和現有頁面一樣就附在那一頁的最後。
const firstLine = (md) => (md.split('\n').map((line) => line.replace(/!\[[^\]]*\]\([^)]*\)/g, '').replace(/^[\s#>*\-+\d.[\]x]+/i, '').replace(/[*_`~]/g, '').trim()).find(Boolean) || '').slice(0, 30);
async function fileAsIs(page) {
  if (occupied()) return;
  const v = await showDialog({
    title: '不整理，直接歸檔',
    message: '這一頁隨手記會原樣存成筆記本裡的頁面，不經過 AI。名稱和現有的頁面一樣時，內容會附在那個頁面的最後。',
    fields: [{ name: 'title', label: '頁面名稱', value: firstLine(page.md) }, topicField(lib.notes[0]?.category || '')],
    confirmText: '歸檔',
  });
  if (!v || !v.title) return;
  try {
    const home = lib.notes.find((n) => sameTitle(n.title, v.title));
    const old = home ? await api.readNote(home.rel) : null;
    const item = home
      ? { rel: home.rel, title: home.title, category: home.category, tags: home.tags || [], summary: home.summary || '', digest: '原樣附加，沒有經過 AI 整理', md: `${old.md.trim()}\n\n${page.md.trim()}`, reminders: [] }
      : { rel: null, title: v.title, category: v.category || '未分類', tags: [], summary: '', digest: '原樣歸檔，沒有經過 AI 整理', md: page.md.trim(), reminders: [] };
    if (open?.rel === item.rel) await closeOpen();
    const saved = await api.commit([item], [page.id]);
    await reload();
    render();
    toast(home ? `已附在「${home.title}」的最後` : `已歸檔成「${saved[0].title}」（主題：${item.category}）`, { action: { label: '復原', run: undo }, duration: 9000 });
  } catch (e) {
    fail(e);
  }
}

// 開始前先指定要放到哪裡：整理完直接就在對的地方，不用再選一次
async function pickTarget() {
  const v = await showDialog({
    title: '整理到哪裡',
    message: '選主題：整理成新頁面，放在這個主題。選頁面：整理好的內容接在那一頁的最後。',
    fields: [{ name: 'to', label: '放到', value: '', choices: [
      { value: '', label: '整理完再決定' },
      ...(lib.notes.length ? [{ separator: true }] : []),
      ...categories().map((c) => ({ value: 'c:' + c, label: `主題「${c}」`, hint: '存成新頁面' })),
      ...(lib.notes.length ? [{ separator: true }] : []),
      ...lib.notes.map((n) => ({ value: 'p:' + n.title, label: n.title, hint: `接在這個頁面的最後・${n.category}` })),
    ] }],
    confirmText: '開始整理',
  });
  if (!v) return null;
  return v.to.startsWith('c:') ? { category: v.to.slice(2) } : v.to.startsWith('p:') ? { title: v.to.slice(2) } : {};
}

async function startOrganize({ scope, pageId, pick, pageIds: chosen }) {
  if (occupied()) return;
  if (!(await leaveOk())) return;
  await reload();
  const target = pick ? await pickTarget() : {};
  if (!target) return;
  const pageIds = scope === 'page' && pageId ? [pageId] : scope === 'picked' && chosen?.length ? chosen : pending().map((p) => p.id);
  try {
    const r = await work('正在整理', () => api.organize(pageIds, { ...opts(), target }));
    const result = { results: r.results, pageIds: r.pageIds, cur: 0, level: cfg.level, custom: cfg.customPrompt };
    if (!cfg.skipPreview) return deliver(result);
    // 設定成不預覽、直接存檔：使用者在看別的畫面時照樣存，但不把他帶走。
    const waiting = view.type === 'working';
    try {
      if (!waiting) await flush();
      await commit(result, { stay: !waiting });
    } catch (e) {
      deliver(result, waiting); // 存不進去（例如提醒的時間看不懂）：結果留著讓使用者處理
      throw e;
    }
  } catch (e) {
    if (view.type === 'working' || view.type === 'pending') render();
    fail(e);
  }
}

// 目前這一份在畫面上的內容先收起來，切換分頁或存檔前呼叫
function stash() {
  if (pv && P) P.results[P.cur].edited = pv.getMarkdown();
}
// 重新產生一份整理結果：隨手記整理出來的用原本那一組內容再整理一次，放回同一個地方；「AI 重新整理」的就再整理一次那份筆記
const again = (r, options, group) => (r.refine ? api.refine(r.srcRel || r.rel, options) : api.remerge(group || { ...r.group, reminders: r.reminders || [] }, options));
const anyDirty = () => P.results.some((r) => r.dirty);
const confirmRedo = () => !anyDirty() || showDialog({ title: '重新整理會蓋掉你的修改', message: '你在預覽裡改過的文字會被新的整理結果取代。', confirmText: '重新整理', danger: true });

async function redo(index, group) {
  stash();
  const keep = P;
  try {
    const r = await work(`正在重新整理：${group.title}`, () => again(keep.results[index] || {}, { level: keep.level, custom: keep.custom }, group));
    keep.results[index] = r;
  } catch (e) {
    fail(e);
  }
  P = keep;
  view = { type: 'preview' };
  render();
}

// 只換主題（新頁面才能換；已經存在的頁面要到側邊欄搬）。不用再請 AI 整理。
function setTopic(category) {
  const r = P.results[P.cur];
  if (!category || category === r.category) return;
  stash();
  r.category = category;
  if (r.group) r.group = { ...r.group, category };
  render();
}

async function retarget(title, category) {
  // 換個地方放不用再請 AI 整理：新頁面改名直接改；換到現有頁面就把整理好的內容接在那一頁最後。
  const r = P.results[P.cur];
  if (sameTitle(title, r.title)) return r.isNew ? setTopic(category) : undefined;
  const existing = lib.notes.some((n) => sameTitle(n.title, title));
  stash();
  if (r.isNew && !existing) {
    r.title = title;
    r.category = category || r.category;
    r.group = { ...r.group, title, category: r.category };
    return render();
  }
  // 接在現有頁面時，預覽裡是「那一頁原本的內容＋這次的內容」，改過的字沒辦法帶到另一個地方
  if (!r.isNew && r.dirty && !(await showDialog({ title: '換地方會蓋掉你的修改', message: '你在預覽裡改過的文字不會帶過去。', confirmText: '換地方', danger: true }))) return render();
  try {
    const group = { ...r.group, body: r.isNew ? (r.edited ?? r.md) : r.group.body, into: existing ? title : '', reminders: r.reminders || [],
      ...(existing ? {} : { title, category: category || (r.isNew ? r.category : r.group.category) }) };
    P.results[P.cur] = await api.place(group);
  } catch (e) {
    fail(e);
  }
  render();
}

async function changeLevel(level) {
  if (level === 5) {
    const v = await showDialog({ title: '自訂整理要求', fields: [{ name: 'custom', label: '希望 AI 怎麼整理', value: P.custom, multiline: true, placeholder: '例如：整理成會議紀錄，先列結論，再列待辦與負責人。' }], confirmText: '用這個要求重新整理' });
    if (!v || !v.custom) return render();
    P.custom = v.custom;
  }
  if (!(await confirmRedo())) return render();
  P.level = level;
  stash();
  const keep = P;
  P = null; // 整理期間結果由 keep 拿著，使用者可以先去看別的
  try {
    await work('正在用新的方式重新整理', async () => {
      // 提醒帶著走：使用者在預覽裡改過的時間與勾選不能因為重新整理而不見
      for (let i = 0; i < keep.results.length; i++) keep.results[i] = await again(keep.results[i], { level: keep.level, custom: keep.custom });
    });
    deliver(keep);
  } catch (e) {
    fail(e);
    // 沒成功的那幾份維持原本的結果。使用者還在等（失敗時 work 會把畫面放回預覽）就直接顯示，否則先收著。
    deliver(keep, view.type === 'preview');
  }
}

// 另存：整理結果存成獨立的新頁面，原本的頁面不動
async function saveAsNew() {
  const r = P.results[P.cur];
  const v = await showDialog({
    title: '另存成新頁面',
    message: '整理結果會存成獨立的一個頁面，原本的頁面保持不變。存檔後可以在筆記本裡瀏覽和編輯。',
    fields: [{ name: 'title', label: '新頁面的名稱', value: `${r.title}（${new Date().toISOString().slice(5, 10)} 整理）` }, topicField(r.category)],
    confirmText: '改成另存',
  });
  if (!v || !v.title) return;
  if (lib.notes.some((n) => sameTitle(n.title, v.title)) || P.results.some((x, i) => i !== P.cur && sameTitle(x.title, v.title))) return toast(`已經有一個叫「${v.title}」的頁面，請換個名稱。`, { kind: 'error' });
  stash();
  Object.assign(r, { srcRel: r.srcRel || r.rel, rel: null, title: v.title, category: v.category || r.category, isNew: true, saveAs: true, oldMd: '' });
  render();
}

function renderPreview() {
  const r = P.results[P.cur];
  const many = P.results.length > 1;

  const topic = createSelect({
    label: '放到哪個頁面',
    value: r.title,
    options: () => [
      ...(lib.notes.some((n) => sameTitle(n.title, r.title)) ? [] : [{ value: r.title, label: r.title, hint: r.saveAs ? '另存的新頁面' : '新頁面' }]),
      ...lib.notes.map((n) => ({ value: n.title, label: n.title, hint: `接在最後・${n.category}` })),
      { separator: true },
      { value: '', label: '建立新頁面', action: async () => {
        const v = await showDialog({ title: '建立新頁面', message: r.isNew ? '' : '只放這次整理的內容，原本選的頁面不動。', fields: [{ name: 'title', label: '頁面名稱', value: r.isNew ? r.title : '' }, topicField(r.category)], confirmText: '存成這個新頁面' });
        if (v && v.title) retarget(v.title, v.category);
      } },
    ],
    onChange: (title) => retarget(title, lib.notes.find((n) => sameTitle(n.title, title))?.category),
  });
  // 新頁面放在哪個主題可以直接換；已經存在的頁面只顯示它在哪個主題
  const home = !r.isNew ? el('span', { class: 'lbl', textContent: `主題：${r.category}` }) : createSelect({
    label: '放在哪個主題',
    value: r.category,
    options: () => [
      ...[...new Set([r.category, ...categories()])].map((c) => ({ value: c, label: c })),
      { separator: true },
      { value: '', label: '新的主題', action: async () => {
        const v = await showDialog({ title: '新的主題', fields: [{ name: 'category', label: '主題名稱' }], confirmText: '放在這個主題' });
        if (v && v.category) setTopic(v.category);
      } },
    ],
    onChange: setTopic,
  }).el;
  const level = createSelect({
    label: '整理方式',
    value: P.level,
    align: 'right',
    options: [1, 2, 3, 4, 5].map((v) => ({ value: v, label: LEVEL_NAMES[v], hint: LEVEL_HINTS[v] })),
    onChange: (v, prev) => {
      level.set(prev);
      changeLevel(v);
    },
  });

  const band = el('div', { class: 'band' });
  if (many) {
    const tabs = el('div', { class: 'tabs', role: 'tablist', 'aria-label': '整理出來的頁面' });
    P.results.forEach((x, i) => tabs.append(el('button', { class: 'tab', role: 'tab', 'aria-selected': String(i === P.cur), textContent: x.title, onclick: () => {
      stash();
      P.cur = i;
      render();
    } })));
    band.append(tabs);
  }
  band.append(...[...(r.refine ? [el('span', { class: 'lbl', textContent: r.title })] : [el('span', { class: 'lbl', textContent: '放到頁面' }), topic.el]),
    el('span', { class: 'badge' + (r.isNew ? ' is-new' : ''), textContent: r.saveAs ? '另存成新頁面' : r.refine ? '重新整理整個頁面' : r.isNew ? '新頁面' : '接在這個頁面的最後' }),
    ...(r.isNew ? [el('span', { class: 'lbl', textContent: '主題' }), home] : [home]),
    // 提醒區塊在筆記下方，這裡放一個捷徑，免得沒看到
    r.reminders?.length ? el('button', { class: 'btn btn-sm', html: icon('bell'), onclick: () => document.querySelector('.rem-box')?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }, `找到 ${r.reminders.length} 筆提醒，存檔前請確認`) : null,
    el('span', { class: 'grow' }), el('span', { class: 'lbl', textContent: '整理方式' }), level.el].filter(Boolean)); // append 會把 null 印成字，先濾掉

  const host = el('div');
  const msg = r.saveAs ? '會存成獨立的新頁面，原本的頁面不動。可以直接點進去修改。' : r.isNew ? '這是新頁面：上方可以改名稱、選主題，或改成接在現有的頁面。內容可以直接點進去修改。'
    : r.refine ? '這是 AI 重新整理後的樣子，左邊有綠線的是改過的段落。存檔前可以直接修改；不滿意就取消，原本的頁面不會變。' : '這次的內容接在這個頁面的最後，左邊有綠線的就是。要和原本的內容融合，存檔後可以請筆記助理處理。';
  frame({
    title: '整理結果',
    meta: many ? `${P.results.length} 個頁面` : '',
    band,
    notice: r.fallback ? 'AI 整理後的內容比原本少了很多，可能漏掉東西，所以沒有採用。下面是原本的內容，可以換一種整理方式再試。' : '',
    body: el('div', {}, el('div', { class: 'sheet' }, el('div', { class: 'note' }, el('h1', { textContent: r.title })), host), reminderBox(r)),
    foot: el('div', { class: 'footbar' }, el('span', { class: 'msg', textContent: msg }), addAfterToggle(),
      el('button', { class: 'btn', textContent: '取消，先不整理', onclick: () => {
        view = r.refine ? { type: 'note', rel: r.srcRel || r.rel } : { type: 'pending' };
        P = null;
        render();
      } }),
      !r.refine ? null : el('button', { class: 'btn', textContent: '另存成新頁面', onclick: saveAsNew }),
      el('button', { class: 'btn btn-primary', textContent: many ? `全部存檔（${P.results.length} 個頁面）` : '存檔', onclick: () => commit().catch(fail) })),
  });
  const at = drawn;
  mountEditor(host, { md: r.edited ?? r.md, oldMd: r.oldMd, topBar: true, onUpdate: () => (r.dirty = true) }).then((ed) => {
    if (at === drawn) pv = ed;
    else ed.destroy();
  }).catch(fail);
}

// AI 從隨手記裡找到的日程與待辦。勾選的才會在存檔時加入提醒，時間與內容可以先改。
const reminderOn = (m) => m.on ?? !m.past;
function reminderBox(r) {
  const list = r.reminders || [];
  if (!list.length) return null;
  const box = el('section', { class: 'card rem-box', 'aria-label': '要加入的提醒' },
    el('h2', { textContent: `要加入的提醒（${list.length}）` }),
    el('p', { textContent: '這些是 AI 從隨手記裡找到的日程與待辦。開著的會在存檔時加入提醒，時間到會跳通知。內容與時間可以先改。' }));
  list.forEach((m, i) => {
    const toggle = el('input', { type: 'checkbox', class: 'switch-input', checked: reminderOn(m), 'aria-label': `加入提醒：${m.title}` });
    const title = el('input', { class: 'input', value: m.title, spellcheck: false, 'aria-label': '提醒內容' });
    const when = el('input', { class: 'input', value: m.dueText ?? dueInput(m.due), spellcheck: false, placeholder: '2026-01-31 14:30', 'aria-label': '提醒時間' });
    const note = m.past ? '這個時間已經過了，所以先關著。' : m.timeGuessed ? '原文沒有寫幾點，先設成早上 9 點。' : '';
    const rowEl = el('div', { class: 'rem-edit' + (reminderOn(m) ? '' : ' is-off') },
      el('label', { class: 'switch' }, toggle, el('span', { class: 'track' })), title, when,
      el('span', { class: 'hint' + (note ? ' is-warn' : ''), textContent: [note, m.source ? `原文：${m.source}` : ''].filter(Boolean).join('　') }));
    toggle.addEventListener('change', () => {
      list[i].on = toggle.checked;
      rowEl.classList.toggle('is-off', !toggle.checked);
    });
    title.addEventListener('input', () => (list[i].title = title.value));
    when.addEventListener('input', () => (list[i].dueText = when.value));
    box.append(rowEl);
  });
  return box;
}

// 存檔後順便加入知識庫。用的是上次在筆記上選的知識庫，還沒選過就不顯示。
function addAfterToggle() {
  if (!lib.kbDefault.target) return null;
  const input = el('input', { type: 'checkbox', class: 'switch-input', id: 'addAfter', checked: lib.addAfterSave });
  input.addEventListener('change', () => {
    lib.addAfterSave = input.checked;
    api.setAddAfterSave(input.checked).catch(fail);
  });
  return el('label', { class: 'switch', 'data-tip': '存檔後把這次的頁面交給 AI 整理進知識庫。整理完一樣會先讓你確認' }, input, el('span', { class: 'track' }), el('span', { textContent: `存檔後加入「${lib.kbDefault.title}」` }));
}

// result 沒給就是存目前預覽的那一份。stay：存完不換畫面（使用者正在看別的東西）。
async function commit(result = P, { stay = false } = {}) {
  if (result === P) stash();
  const items = [];
  for (const r of result.results) {
    // 整理是照當時的筆記做的。整理期間可以去改筆記，改過就不能直接蓋上去。
    const now = r.rel ? await api.readNote(r.rel).catch(() => null) : null;
    if (now && now.md !== r.oldMd) throw new Error(`「${r.title}」在整理之後又被改過，直接存檔會蓋掉那些修改。請在上方換一次整理方式重新整理，或取消後再整理一次。`);
    const md = r.edited ?? r.md;
    const reminders = [];
    for (const m of (r.reminders || []).filter(reminderOn)) {
      const due = parseDueInput(m.dueText ?? dueInput(m.due));
      if (!m.title.trim() || !due) {
        result.cur = result.results.indexOf(r);
        if (result === P) render();
        throw new Error(!due ? `提醒「${m.title}」的時間看不懂。請寫成 2026-01-31 14:30 這樣，或把這筆提醒關掉。` : '有一筆提醒沒有內容。請補上，或把它關掉。');
      }
      reminders.push({ title: m.title.trim(), due, source: m.source || '' });
    }
    items.push({ rel: r.rel, title: r.title, category: r.category, tags: r.tags, summary: r.summary, digest: r.digest, md, reminders });
  }
  const count = items.reduce((n, item) => n + item.reminders.length, 0);
  const saved = await api.commit(items, result.pageIds);
  if (result === P) P = null;
  await reload();
  if (!stay) {
    view = { type: 'note', rel: saved[0].rel };
    render();
  }
  const what = saved.length > 1 ? `已存檔 ${saved.length} 個頁面` : `已存檔：${saved[0].title}`;
  toast(count ? `${what}，加入 ${count} 筆提醒` : what, { action: { label: '復原', run: undo }, duration: 9000 });
  if (lib.addAfterSave && lib.kbDefault.target) await addToKb(saved.map((s) => s.rel), lib.kbDefault.target);
}

async function undo() {
  if (!(await showDialog({ title: '復原最近一次整理？', message: '那次整理寫入的頁面會回到整理前的樣子，整理掉的隨手記會放回去，那次加入的提醒也會拿掉。', confirmText: '復原' }))) return;
  try {
    await closeOpen();
    await api.undo();
    await reload();
    view = { type: 'pending' };
    render();
    toast('已復原，隨手記放回去了');
  } catch (e) {
    fail(e);
  }
}

// ---------- 整理紀錄、最近刪除 ----------
function renderLog() {
  const box = el('div', { class: 'listing' });
  let day = '';
  for (const l of lib.log) {
    const d = l.at.slice(0, 10);
    if (d !== day) box.append(el('div', { class: 'logday', textContent: (day = d) }));
    const exists = lib.notes.some((n) => n.rel === l.rel);
    box.append(el('button', { class: 'logrow', disabled: !exists, onclick: () => go({ type: 'note', rel: l.rel }) }, el('b', { textContent: l.title }), el('span', { textContent: l.digest || (l.isNew ? '建立新頁面' : '併入新內容') })));
  }
  frame({
    title: '整理紀錄',
    actions: lib.canUndo ? [el('button', { class: 'btn', textContent: '復原最近一次整理', onclick: undo })] : [],
    body: lib.log.length ? box : center(el('h2', { textContent: '還沒有整理紀錄' }), el('p', { textContent: '每次整理存檔後，這裡會列出動過哪些頁面。' })),
  });
}

function renderTrash() {
  const box = el('div', { class: 'listing' }, el('p', { textContent: '刪除的頁面會在這裡保留 30 天，之後自動清掉。' }));
  for (const t of lib.trash) {
    const left = Math.max(1, 30 - Math.floor((Date.now() - new Date(t.deletedAt).getTime()) / 86400000));
    box.append(el('div', { class: 'card' }, el('div', { class: 'card-head' },
      el('span', { class: 'grow' }, el('b', { class: 'trash-title', textContent: t.title }), el('span', { textContent: `　${t.category}，還會保留 ${left} 天` })),
      el('button', { class: 'btn btn-sm', textContent: '還原', onclick: async () => {
        try {
          const rel = await api.restoreTrash(t.id);
          await reload();
          view = { type: 'note', rel };
          render();
          toast('頁面已還原');
        } catch (e) {
          fail(e);
        }
      } }),
      el('button', { class: 'btn btn-sm', textContent: '永久刪除', onclick: async () => {
        if (!(await showDialog({ title: `永久刪除「${t.title}」？`, message: '刪除後無法還原。', confirmText: '永久刪除', danger: true }))) return;
        await api.purgeTrash(t.id).catch(fail);
        await reload();
        if (!lib.trash.length) view = { type: 'pending' };
        render();
      } }))));
  }
  frame({ title: '最近刪除', meta: `${lib.trash.length} 份`, body: box });
}

// ---------- 提醒 ----------
async function editReminder(item) {
  const v = await showDialog({
    title: item ? '修改提醒' : '新增提醒',
    fields: [
      { name: 'title', label: '要提醒的事', value: item?.title || '' },
      { name: 'due', label: '時間', value: item ? dueInput(item.due) : `${dayKey(new Date())} ${DEFAULT_REMINDER_TIME}`, placeholder: '2026-01-31 14:30', hint: '寫成 2026-01-31 14:30。只寫日期的話，會在當天早上 9 點提醒。' },
    ],
    confirmText: item ? '儲存' : '新增',
  });
  if (!v) return;
  const due = parseDueInput(v.due);
  if (!v.title) return toast('提醒要有內容。', { kind: 'error' });
  if (!due) return toast('時間看不懂。請寫成 2026-01-31 14:30 這樣。', { kind: 'error' });
  try {
    if (item) await api.updateReminder(item.id, { title: v.title, due });
    else await api.addReminder({ title: v.title, due });
    await reload();
    render();
  } catch (e) {
    fail(e);
  }
}

function renderReminders() {
  const act = (fn) => async () => {
    try {
      await fn();
      await reload();
      render();
    } catch (e) {
      fail(e);
    }
  };
  const row = (r, kind) => {
    const note = r.rel && lib.notes.find((n) => n.rel === r.rel);
    return el('div', { class: `card rem-row is-${kind}` },
      el('div', { class: 'rem-main' }, el('div', { class: 'rem-title', textContent: r.title }),
        el('div', { class: 'rem-when', textContent: (kind === 'late' ? '已過期　' : '') + formatDue(r.due) + (note ? `　${note.title}` : '') })),
      note ? el('button', { class: 'btn btn-sm', textContent: '開啟頁面', onclick: () => go({ type: 'note', rel: r.rel }) }) : null,
      kind === 'done' ? el('button', { class: 'btn btn-sm', textContent: '改回未完成', onclick: act(() => api.updateReminder(r.id, { done: false })) })
        : el('button', { class: 'btn btn-sm', textContent: '完成', onclick: act(() => api.updateReminder(r.id, { done: true })) }),
      kind === 'done' ? null : el('button', { class: 'btn btn-sm', textContent: '修改', onclick: () => editReminder(r) }),
      el('button', { class: 'btn btn-sm', textContent: '刪除', onclick: act(() => api.deleteReminder(r.id)) }));
  };
  const todo = lib.reminders.filter((r) => !r.done);
  const late = todo.filter((r) => r.due <= lib.now);
  const coming = todo.filter((r) => r.due > lib.now);
  const done = lib.reminders.filter((r) => r.done).reverse().slice(0, 30);
  const box = el('div', { class: 'listing' });
  const section = (title, list, kind) => {
    if (list.length) box.append(el('div', { class: 'logday', textContent: title }), ...list.map((r) => row(r, kind)));
  };
  section('過期還沒完成', late, 'late');
  section('接下來', coming, 'coming');
  section('已完成', done, 'done');
  frame({
    title: '提醒',
    meta: todo.length ? `${todo.length} 筆未完成` : '',
    actions: [el('button', { class: 'btn btn-primary', textContent: '新增提醒', onclick: () => editReminder(null) })],
    body: lib.reminders.length ? box : center(el('h2', { textContent: '還沒有提醒' }), el('p', { textContent: '隨手記裡寫到有日期的日程或待辦，AI 整理時會列出來讓你確認要不要加入。也可以按「新增提醒」自己加。時間到會跳出通知，Deska 要開著才會提醒。' })),
  });
}

// ---------- 在這一頁裡尋找與取代 ----------
// Ctrl+F 尋找、Ctrl+H 取代。標示與取代都由編輯器做（editor/index.js 的 find、replaceCurrent、replaceAll），這裡只管那一條搜尋列。
let finder = null;       // 開著的搜尋列：{ bar, input, replaceInput, count, matchCase }
let findWanted = '';     // 從「搜尋全部筆記」點進來：頁面打開後直接標出這個字

function openFound(rel) {
  const q = $('search').value.trim();
  if (view.type === 'note' && view.rel === rel && open) return openFind({ query: q });
  findWanted = q;
  go({ type: 'note', rel });
}

function closeFind({ refocus = true } = {}) {
  if (!finder) return;
  finder.bar.remove();
  finder = null;
  open?.ed.clearFind();
  if (refocus) open?.ed.focus();
}

function showFindCount(info = open?.ed.findInfo()) {
  if (!finder || !info) return;
  const has = Boolean(finder.input.value);
  finder.count.textContent = !has ? '' : info.count ? `${info.index + 1} / ${info.count}` : '找不到';
  finder.count.classList.toggle('is-none', has && !info.count);
  for (const b of finder.bar.querySelectorAll('[data-needs-hit]')) b.disabled = !info.count;
}

function openFind({ replace = false, query } = {}) {
  if (!open) return;
  if (!finder) {
    const input = el('input', { type: 'text', class: 'find-input', placeholder: '在這一頁裡找', 'aria-label': '在這一頁裡找', spellcheck: false });
    const replaceInput = el('input', { type: 'text', class: 'find-input', placeholder: '換成', 'aria-label': '換成', spellcheck: false });
    const count = el('span', { class: 'find-count', role: 'status' });
    const search = () => showFindCount(open.ed.find(input.value, { matchCase: finder.matchCase }));
    const step = (delta) => showFindCount(open.ed.findStep(delta));
    const caseBtn = el('button', { class: 'iconbtn find-case', type: 'button', 'aria-label': '區分大小寫', 'aria-pressed': 'false', 'data-tip': '區分大小寫', textContent: 'Aa',
      onclick: () => { finder.matchCase = !finder.matchCase; caseBtn.setAttribute('aria-pressed', String(finder.matchCase)); search(); } });
    const toggle = el('button', { class: 'iconbtn', type: 'button', 'aria-label': '取代', 'aria-expanded': 'false', 'data-tip': '取代 Ctrl+H', html: icon('right'),
      onclick: () => setReplace(replaceRow.hidden) });
    const replaceRow = el('div', { class: 'find-row', hidden: true },
      el('span', { class: 'find-pad' }), replaceInput,
      el('button', { class: 'btn btn-sm', type: 'button', 'data-needs-hit': '', textContent: '取代', onclick: () => replaceOne() }),
      el('button', { class: 'btn btn-sm', type: 'button', 'data-needs-hit': '', textContent: '全部取代', onclick: () => replaceEvery() }));
    const setReplace = (on) => {
      replaceRow.hidden = !on;
      toggle.setAttribute('aria-expanded', String(on));
      toggle.innerHTML = icon(on ? 'down' : 'right');
    };
    const replaceOne = () => showFindCount(open.ed.replaceCurrent(replaceInput.value));
    const replaceEvery = () => {
      const n = open.ed.replaceAll(replaceInput.value);
      showFindCount();
      if (n) toast(`已取代 ${n} 處`, { action: { label: '復原', run: () => { open?.ed.undo(); showFindCount(); } } });
    };
    const bar = el('div', { class: 'find-bar', role: 'search', 'aria-label': '在這一頁裡尋找與取代' },
      el('div', { class: 'find-row' }, toggle, input, count, caseBtn,
        el('button', { class: 'iconbtn', type: 'button', 'aria-label': '上一個', 'data-tip': '上一個 Shift+Enter', 'data-needs-hit': '', html: icon('up'), onclick: () => step(-1) }),
        el('button', { class: 'iconbtn', type: 'button', 'aria-label': '下一個', 'data-tip': '下一個 Enter', 'data-needs-hit': '', html: icon('down'), onclick: () => step(1) }),
        el('button', { class: 'iconbtn', type: 'button', 'aria-label': '關閉', 'data-tip': '關閉 Esc', html: icon('close'), onclick: () => closeFind() })),
      replaceRow);
    input.addEventListener('input', search);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? -1 : 1); } });
    replaceInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); e.ctrlKey ? replaceEvery() : replaceOne(); } });
    bar.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFind(); } });
    main.append(bar);
    finder = { bar, input, replaceInput, count, matchCase: false, setReplace, search };
  }
  if (replace) finder.setReplace(true);
  // 沒指定要找什麼：選著一小段字就拿它來找
  const picked = String(window.getSelection() || '').trim();
  const text = query ?? (picked && picked.length <= 80 && !picked.includes('\n') && main.contains(window.getSelection().anchorNode) ? picked : null);
  if (text != null) finder.input.value = text;
  finder.search();
  finder.input.focus();
  finder.input.select();
}

// ---------- 筆記 ----------
async function copyNote(rel) {
  try {
    if (open?.rel === rel) await flush();
    const n = await api.readNote(rel);
    await navigator.clipboard.writeText(`# ${n.meta.title}\n\n${n.md}`);
    toast('已複製成 Markdown 文字');
  } catch (e) {
    fail(e);
  }
}

async function renderNoteView(rel) {
  const at = ++drawn;
  if (open) await closeOpen();
  let note;
  try {
    note = await api.readNote(rel);
  } catch {
    view = { type: 'pending' };
    return render();
  }
  if (at !== drawn || view.rel !== rel) return; // 讀檔期間使用者已經切到別的畫面
  const meta = { ...lib.notes.find((n) => n.rel === rel), ...note.meta };
  const host = el('div');
  const sheet = el('div', { class: 'sheet' }, el('div', { class: 'note' }, el('h1', { textContent: meta.title })), meta.tags?.length ? el('div', { class: 'tags' }, ...meta.tags.map((t) => el('span', { class: 'tag', textContent: t }))) : null, host);

  const undoBtn = el('button', { class: 'iconbtn', 'aria-label': '復原', 'data-tip': '復原 Ctrl+Z', html: icon('undo'), disabled: true, onclick: () => open?.ed.undo() });
  const redoBtn = el('button', { class: 'iconbtn', 'aria-label': '重做', 'data-tip': '重做 Ctrl+Y', html: icon('redo'), disabled: true, onclick: () => open?.ed.redo() });
  const refineBtn = el('button', { class: 'btn btn-sm', 'data-tip': '把這個頁面目前的內容交給 AI 再整理一次，存檔前可以先看結果', html: icon('spark'), onclick: () => startRefine(rel) }, 'AI 重新整理');
  const more = el('button', { class: 'iconbtn', 'aria-label': '更多動作', 'aria-haspopup': 'menu', html: icon('more') });
  more.addEventListener('click', () => showMenu(more, noteMenu(meta).slice(1), { align: 'right' }));
  frame({
    title: meta.category,
    meta: `更新於 ${meta.updated || ''}`,
    actions: [el('span', { class: 'save-state', id: 'saveState', role: 'status' }), el('span', { class: 'kb-actions', id: 'kbActions' }, ...kbActions(rel)), refineBtn, undoBtn, redoBtn, more],
    body: sheet,
  });
  let ed;
  try {
    ed = await mountEditor(host, {
      md: note.md,
      topBar: true,
      placeholder: '直接開始打字。打 / 可以叫出選單，插入標題、清單、表格、圖片。',
      onUpdate: () => {
        touch();
        undoBtn.disabled = !ed.canUndo();
        redoBtn.disabled = !ed.canRedo();
        showFindCount();   // 內容改了，找到的數量可能跟著變
      },
    });
  } catch (e) {
    return fail(e);
  }
  if (at !== drawn || view.rel !== rel) return ed.destroy();
  open = { rel, meta, ed, dirty: false, timer: null, stamp: note.stamp };
  if (findWanted) openFind({ query: findWanted });
  findWanted = '';
}

// 把已經存檔的筆記交給 AI 再整理一次：結果先進預覽，存檔才會蓋掉原本的
async function startRefine(rel) {
  if (occupied()) return;
  if (!(await leaveOk())) return;
  try {
    const r = await work('正在重新整理這個頁面', () => api.refine(rel, { level: cfg.level, custom: cfg.customPrompt }));
    deliver({ results: [r], pageIds: [], cur: 0, level: cfg.level, custom: cfg.customPrompt });
  } catch (e) {
    if (view.type === 'working' || (view.type === 'note' && view.rel === rel && !open)) {
      view = { type: 'note', rel };
      render();
    }
    fail(e);
  }
}

// 回到視窗時看一下：開著的筆記如果被別的軟體改過，而且這邊沒有還沒存的修改，就重新載入
async function checkOutside() {
  const o = open;
  if (!o || o.dirty || asking) return;
  const stamp = await api.noteStamp(o.rel).catch(() => o.stamp);
  if (open !== o || o.dirty || stamp === o.stamp) return;
  if (!stamp) {
    open = null;
    await o.ed.destroy();
    await reload();
    view = { type: 'pending' };
    return render();
  }
  open = null;
  await o.ed.destroy();
  await reload();
  render();
  toast('這個頁面在別的地方被改過，已經載入新的內容');
}

async function renameNote(note) {
  const v = await showDialog({ title: '改名', fields: [{ name: 'title', label: '頁面名稱', value: note.title }], confirmText: '儲存' });
  if (!v || !v.title || v.title === note.title) return;
  const clash = lib.notes.find((n) => n.rel !== note.rel && sameTitle(n.title, v.title));
  if (clash) return toast(`已經有一個叫「${clash.title}」的頁面（在主題「${clash.category}」），請換個名稱。`, { kind: 'error' });
  try {
    const wasOpen = open?.rel === note.rel;
    if (wasOpen) await closeOpen();
    const next = await api.relocateNote(note.rel, { title: v.title });
    await reload();
    if (wasOpen || view.rel === note.rel) {
      view = { type: 'note', rel: next };
      render();
    }
  } catch (e) {
    fail(e);
  }
}

async function removeNote(note) {
  if (!(await showDialog({ title: `刪除「${note.title}」？`, message: '頁面會移到「最近刪除」，30 天內可以還原。', confirmText: '刪除這個頁面', danger: true }))) return;
  try {
    const wasOpen = open?.rel === note.rel;
    if (wasOpen) await closeOpen();
    await api.deleteNote(note.rel);
    await reload();
    if (wasOpen || view.rel === note.rel) view = { type: 'pending' };
    render();
    toast('頁面已移到「最近刪除」');
  } catch (e) {
    fail(e);
  }
}

// 自己新增頁面。給了 category 就是按主題旁邊的 +，只問頁面名稱；沒給就是新增主題，連同它的第一個頁面一起建立
async function newPage(category) {
  if (!(await leaveOk())) return;
  const v = category
    ? await showDialog({ title: `在「${category}」新增頁面`, fields: [{ name: 'title', label: '頁面名稱', placeholder: '例如：VPN 連線問題' }], confirmText: '建立並開始寫' })
    : await showDialog({ title: '新增主題', message: '主題底下可以有很多個頁面。先幫這個主題建立第一個頁面。', fields: [{ name: 'category', label: '主題名稱', placeholder: '例如：IT 環境' }, { name: 'title', label: '第一個頁面的名稱', placeholder: '例如：VPN 連線問題' }], confirmText: '建立並開始寫' });
  if (!v || !v.title || !(category || v.category)) return render();
  v.category = category || v.category;
  const clash = lib.notes.find((n) => sameTitle(n.title, v.title));
  if (clash) {
    toast(`已經有「${clash.title}」這個頁面（在主題「${clash.category}」），直接幫你打開。`);
    view = { type: 'note', rel: clash.rel };
    return render();
  }
  try {
    const rel = await api.writeNote({ title: v.title, category: v.category, tags: [], summary: '', md: '' });
    await reload();
    view = { type: 'note', rel };
    renderNav();
    await renderNoteView(rel);
    open?.ed.focus();
  } catch (e) {
    fail(e);
  }
}

// ---------- 事件 ----------
let searchTimer;
$('search').addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = $('search').value.trim();
    searchResults = q ? await api.search(q) : null;
    renderNav();
  }, 200);
});
$('btnNew').addEventListener('click', () => newPage());
$('btnSettings').addEventListener('click', () => api.openSettings());
$('btnCollapse').addEventListener('click', () => setCollapsed(true));
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey && e.key === '\\') {
    e.preventDefault();
    setCollapsed(!collapsed());
  }
  if (e.key === 'Escape' && finder && !e.target.closest?.('dialog, [role="menu"]')) {
    e.preventDefault();
    closeFind();
  }
  // 尋找：Ctrl+F 找這一頁（沒有開著頁面就找全部）、Ctrl+H 取代、Ctrl+Shift+F 找全部筆記
  const key = e.ctrlKey && !e.altKey && !e.metaKey ? e.key.toLowerCase() : '';
  if (key === 'f' || key === 'h') {
    if (e.target.closest?.('dialog')) return;
    e.preventDefault();
    if (view.type === 'note' && open && !(key === 'f' && e.shiftKey)) openFind({ replace: key === 'h' });
    else if (key === 'f') { setCollapsed(false); $('search').focus(); $('search').select(); }
  }
  // 待整理：左右鍵換頁（正在打字、開著選單或對話框時不搶）
  if (view.type === 'pending' && pendingTurn && (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.ctrlKey && !e.altKey && !e.metaKey
    && !e.target.closest?.('input, textarea, select, [contenteditable="true"], [role="menu"], dialog')) {
    e.preventDefault();
    pendingTurn(e.key === 'ArrowLeft' ? -1 : 1);
  }
});
addEventListener('blur', flush);
addEventListener('focus', checkOutside);
addEventListener('beforeunload', () => {
  flush();
});

api.onProgress((p) => {
  const m = $('workMsg');
  if (m && p.message) m.textContent = p.message;
  if (!working) return;
  if (p.message) working.activity = null; // 換下一步了
  if (p.activity) {
    if (p.activity.stage === 'waiting') working.step = Date.now();
    working.activity = p.activity;
  }
  drawWork();
});
api.onDataChanged(async () => {
  await reload();
  drawKbActions(); // 知識庫那邊確認或放棄了：開著的筆記上的按鈕跟著變
  if (P || open || view.type === 'working') return;
  if (view.type === 'note' && !lib.notes.some((n) => n.rel === view.rel)) view = { type: 'pending' };
  if (view.type !== 'note' && view.type !== 'review') render();
});
api.onCommand((cmd) => {
  if (cmd.type === 'organize') startOrganize(cmd);
  else if (cmd.type === 'open') go({ type: 'note', rel: cmd.rel });
  else if (cmd.type === 'reminders') go({ type: 'reminders' });
});

try {
  if (localStorage.getItem('notes.sideCollapsed')) setCollapsed(true);
  closedCats = new Set(JSON.parse(localStorage.getItem('notes.closedCats') || '[]'));
} catch {}
reload().then(() => {
  if (busy || P) return;
  if (!pending().length && lib.notes.length) view = { type: 'note', rel: lib.notes[0].rel };
  render();
});
