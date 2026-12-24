const $ = (id) => document.getElementById(id);
let pages = [];
let cur = 0;
let dataDir = '';
let ed = null; // 目前這一頁的編輯器
let saveTimer = null;
let dirty = false;

const page = () => pages[cur];
const hasContent = (p) => p.md.trim();
let drawn = 0; // 編輯器是非同步建立的：建好時要確認使用者沒有又翻頁

function status(message, isError = false) {
  $('status').textContent = message;
  $('foot').classList.toggle('is-error', isError);
}

// 把編輯器的內容（Markdown）收進頁面
function capture() {
  const p = pages.find((x) => x.id === ed.pageId);
  if (p) p.md = ed.getMarkdown();
  return p;
}

async function flush() {
  clearTimeout(saveTimer);
  if (!dirty || !page() || !ed) return;
  dirty = false;
  const p = capture();
  if (!p) return;
  try {
    await api.updatePage(p.id, p.md);
    if (ed?.pageId === p.id) ed.loaded = p.md;
    status('已自動儲存');
  } catch (e) {
    dirty = true;
    status('沒有存成功：' + e.message, true);
  }
}

function touch() {
  dirty = true;
  status('');
  clearTimeout(saveTimer);
  saveTimer = setTimeout(flush, 500);
}

function pager() {
  $('pager').textContent = `${cur + 1} / ${pages.length}`;
  $('btnPrev').disabled = cur === 0;
  $('btnNext').disabled = cur === pages.length - 1;
}

// 每一頁用自己的編輯器，復原紀錄才不會跨頁
async function render() {
  const p = page();
  const at = ++drawn;
  const old = ed;
  ed = null;
  await old?.destroy();
  const host = el('div');
  const made = await mountNoteEditor(host, {
    md: p.md,
    blocks: false,
    topBar: true,
    placeholder: '想到什麼就寫，貼圖也可以。寫完按 Esc 收起，內容會自動儲存。',
    dataDir: () => dataDir,
    onUpdate: touch,
  });
  if (at !== drawn) return made.destroy();
  $('body').replaceChildren(host);
  ed = made;
  ed.pageId = p.id;
  ed.loaded = p.md;
  pager();
  api.rememberPage(p.id);
}

async function load(keepId) {
  const r = await api.listPages();
  // 等待期間使用者可能已經翻頁，所以這時候才看目前在哪一頁
  const want = keepId || page()?.id || r.lastPage;
  pages = r.pages;
  dataDir = r.dataDir;
  cur = Math.max(0, pages.findIndex((p) => p.id === want));
  // 內容沒變就不重建編輯器，游標才不會跳掉
  if (ed && ed.pageId === page().id && ed.loaded === page().md) pager();
  else await render();
  status('');
}

async function go(i) {
  if (i < 0 || i >= pages.length) return;
  await flush();
  cur = i;
  await render();
  ed?.focus();
}

async function addPage() {
  await flush();
  const p = await api.addPage();
  await load(p.id);
  ed?.focus();
}

async function organize(scope, pick = false) {
  await flush();
  await api.requestOrganize(scope, page().id, pick);
  api.hideSticky();
}

// 圖片拖到編輯器以外的地方（標題列、頁尾）也收下來
document.addEventListener('dragover', (e) => {
  e.preventDefault();
  document.body.classList.add('dragover');
});
document.addEventListener('dragleave', () => document.body.classList.remove('dragover'));
document.addEventListener('drop', (e) => {
  document.body.classList.remove('dragover');
  if (e.defaultPrevented) return; // 編輯器已經處理了
  e.preventDefault();
  const files = [...(e.dataTransfer?.files || [])].filter((f) => f.type.startsWith('image/'));
  if (files.length) ed?.insertImages(files);
});
document.addEventListener('keydown', async (e) => {
  if (e.key === 'Escape') {
    await flush();
    api.hideSticky();
  } else if (e.ctrlKey && e.key.toLowerCase() === 'n') {
    e.preventDefault();
    addPage();
  } else if (e.altKey && e.key === 'ArrowLeft') go(cur - 1);
  else if (e.altKey && e.key === 'ArrowRight') go(cur + 1);
});
addEventListener('blur', flush);
// 點在內容下方的空白處也能開始打字
$('body').addEventListener('mousedown', (e) => {
  if (e.target === $('body')) {
    e.preventDefault();
    ed?.focusEnd();
  }
});

$('btnPrev').addEventListener('click', () => go(cur - 1));
$('btnNext').addEventListener('click', () => go(cur + 1));
$('btnAdd').addEventListener('click', addPage);
$('btnHide').addEventListener('click', async () => {
  await flush();
  api.hideSticky();
});
$('btnOrganize').addEventListener('click', async () => {
  await flush();
  if (ed) capture();
  const n = pages.filter(hasContent).length;
  showMenu($('btnOrganize'), [
    { label: '整理這一頁', disabled: !hasContent(page()), onPick: () => organize('page') },
    { label: '整理這一頁到指定的地方', hint: '先選主題或頁面', disabled: !hasContent(page()), onPick: () => organize('page', true) },
    { label: `整理全部（${n} 頁）`, hint: n > 1 ? '合成一份，存成同一個頁面' : '', disabled: !n, onPick: () => organize('all') },
  ], { align: 'right' });
});
$('btnMore').addEventListener('click', () => {
  if (ed) capture();
  showMenu($('btnMore'), [
    { label: '開啟筆記本', onPick: () => api.openNotebook() },
    { label: '提醒', onPick: () => api.openNotebook({ type: 'reminders' }) },
    { label: '設定', onPick: () => api.openSettings() },
    { separator: true },
    { label: '刪除這一頁', danger: true, disabled: pages.length === 1 && !hasContent(page()), onPick: async () => {
      const ok = !hasContent(page()) || (await showDialog({ title: '刪除這一頁？', message: '這一頁的文字和圖片會一起刪掉，無法復原。', confirmText: '刪除這一頁', danger: true }));
      if (!ok) return;
      clearTimeout(saveTimer);
      dirty = false;
      await api.deletePage(page().id);
      await load();
    } },
  ], { align: 'right' });
});

// 讓殼層知道隨手記是不是正在使用：快捷鍵要靠這個決定是收起還是叫出來
addEventListener('focus', () => api.stickyFocus(true));
addEventListener('blur', () => api.stickyFocus(false));
if (document.hasFocus()) api.stickyFocus(true);

// 拖右下角的把手調整視窗大小
const grip = $('grip');
let resizing = null;
let resizeQueued = false;
grip.addEventListener('pointerdown', (e) => {
  resizing = { x: e.screenX, y: e.screenY, w: innerWidth, h: innerHeight, nw: innerWidth, nh: innerHeight };
  grip.setPointerCapture(e.pointerId);
  e.preventDefault();
});
grip.addEventListener('pointermove', (e) => {
  if (!resizing) return;
  resizing.nw = resizing.w + e.screenX - resizing.x;
  resizing.nh = resizing.h + e.screenY - resizing.y;
  if (resizeQueued) return;
  resizeQueued = true;
  requestAnimationFrame(() => {
    resizeQueued = false;
    if (resizing) api.resizeSticky(Math.round(resizing.nw), Math.round(resizing.nh));
  });
});
const endResize = () => (resizing = null);
grip.addEventListener('pointerup', endResize);
grip.addEventListener('pointercancel', endResize);

api.onStickyShown(() => ed?.focus());
api.onDataChanged(() => {
  if (!dirty) load();
});
api.onProgress((p) => p.message && status(p.message));
load().then(() => ed?.focus());
