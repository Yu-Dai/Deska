// 把編輯器接上筆記：圖片存進筆記資料夾、右鍵選單、連結交給系統瀏覽器。筆記本與隨手記共用。
// 編輯器本身（Milkdown，內容是 Markdown）在 editor/index.js。

const IMG = '../../assets/'; // 筆記檔（notes/<分類>/<主題>.md）裡圖片的寫法
const ASSET = /^(?:\.\.\/)*assets\/[\w.-]+$/;

const readAsDataUrl = (file) =>
  new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => resolve(null);
    reader.readAsDataURL(file);
  });

// 圖片存進筆記資料夾的 assets/，回傳要寫進筆記的路徑；存不了回傳空字串
async function saveImage(file) {
  const url = await readAsDataUrl(file);
  const name = url && (await api.addAsset(url).catch(() => null));
  if (!name) toast('這張圖片沒辦法加入。支援 PNG、JPG、GIF、WebP。', { kind: 'error' });
  return name ? IMG + name : '';
}

// 從網頁、Word、Teams 複製的內容，圖片常常是直接寫在 HTML 裡的一長串字（data: 開頭）。
// 照樣貼進去的話，這一長串字會變成筆記的文字，整理時還會被送給模型。所以貼上前先把這些圖片存成檔案。
const INLINE_IMG = /<img\b[^>]*\bsrc\s*=\s*["']?data:/i;
async function inlineImagesToFiles(html) {
  if (!INLINE_IMG.test(html || '')) return html;
  const doc = new DOMParser().parseFromString(html, 'text/html');
  let failed = 0;
  for (const img of doc.querySelectorAll('img')) {
    const src = img.getAttribute('src') || '';
    if (!/^data:/i.test(src)) continue;
    const name = await api.addAsset(src).catch(() => null);
    if (name) img.setAttribute('src', IMG + name);
    else { img.remove(); failed += 1; }
  }
  if (failed) toast(`有 ${failed} 張圖片沒辦法加入。支援 PNG、JPG、GIF、WebP。`, { kind: 'error' });
  return doc.body.innerHTML;
}

// 右鍵選單的貼上：瀏覽器不讓頁面自己觸發貼上，所以請殼層讀剪貼簿。圖片請用 Ctrl+V。
async function pasteInto(ed, plain) {
  let clip = null;
  try {
    clip = await api.readClipboard();
    if (!clip) clip = { text: await navigator.clipboard.readText(), html: '' };
  } catch {
    clip = null;
  }
  if (!clip || (!clip.text && !clip.html)) return toast('剪貼簿裡沒有文字。要貼圖片請按 Ctrl+V。');
  if (!plain) clip = { ...clip, html: await inlineImagesToFiles(clip.html) };
  ed.paste(clip, plain);
}

function contextItems(ed) {
  const items = [];
  const clip = (cmd) => () => {
    ed.focus();
    document.execCommand(cmd);
  };
  if (ed.hasSelection()) items.push({ label: '剪下', hint: 'Ctrl+X', onPick: clip('cut') }, { label: '複製', hint: 'Ctrl+C', onPick: clip('copy') });
  items.push({ label: '貼上', hint: 'Ctrl+V', onPick: () => pasteInto(ed, false) }, { label: '貼成純文字', hint: 'Ctrl+Shift+V', onPick: () => pasteInto(ed, true) });
  if (ed.hasSelection()) items.push({ separator: true }, { label: '畫重點', hint: 'Ctrl+Shift+H', onPick: () => ed.toggleHighlight() });
  items.push({ separator: true }, { label: '復原', hint: 'Ctrl+Z', disabled: !ed.canUndo(), onPick: () => ed.undo() }, { label: '重做', hint: 'Ctrl+Y', disabled: !ed.canRedo(), onPick: () => ed.redo() });
  return items;
}

// dataDir：回傳筆記資料夾位置的函式（圖片要靠它找到實際檔案）。回傳 Promise。
async function mountNoteEditor(host, { md, oldMd, placeholder, onUpdate, dataDir, topBar, blocks, readonly }) {
  const ed = await QNEditor.create({
    element: host,
    markdown: md || '',
    oldMarkdown: oldMd || '',
    placeholder,
    topBar,
    blocks,
    readonly,
    resolveImage: (src) => (ASSET.test(src) ? api.assetUrl(dataDir(), src) : src),
    uploadImage: saveImage,
    onUpdate,
    onLink: (href) => /^https?:\/\//i.test(href) && api.openExternal(href),
  });
  // 圖片放大看：在檢視視窗打開（和對話裡的圖片一樣可以縮放）。
  // 唯讀的內容點一下就開；編輯中點一下是選取圖片，所以改成點兩下。
  host.addEventListener(readonly ? 'click' : 'dblclick', (e) => {
    const img = e.target.closest?.('img');
    if (!img || !img.getAttribute('src') || !host.contains(img) || e.target.closest('.cm-editor')) return;
    e.preventDefault();
    api.viewImage(img.getAttribute('src') || '', img.alt || '').then((result) => {
      if (result && !result.ok && result.message) toast(result.message);
    }).catch((err) => toast(String(err.message || err)));
  });
  for (const img of host.querySelectorAll('img[src]')) img.title = readonly ? '點一下放大' : '點兩下放大';
  new MutationObserver((changes) => {
    for (const change of changes) for (const added of change.addedNodes) {
      if (added.nodeType !== 1) continue;
      for (const img of added.matches('img[src]') ? [added] : added.querySelectorAll('img[src]')) img.title = readonly ? '點一下放大' : '點兩下放大';
    }
  }).observe(host, { childList: true, subtree: true });
  if (!readonly) {
    // Ctrl+V：內容裡有直接寫在 HTML 的圖片時，先存成檔案再交給編輯器貼上
    host.addEventListener('paste', (e) => {
      const html = e.clipboardData?.getData('text/html') || '';
      if (!INLINE_IMG.test(html) || e.target.closest?.('.cm-editor')) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      const text = e.clipboardData.getData('text/plain');
      inlineImagesToFiles(html).then((fixed) => ed.paste({ text, html: fixed }, false));
    }, true);
    host.addEventListener('contextmenu', (e) => {
      if (e.target.closest('.cm-editor')) return; // 程式碼區塊裡用它自己的
      e.preventDefault();
      showMenu({ x: e.clientX, y: e.clientY }, contextItems(ed), { focusBack: () => ed.focus() });
    });
  }
  return ed;
}

// 只顯示、不能編輯的內容（例如待整理清單裡的隨手記）
function renderNoteMd(md, dataDir) {
  const box = el('div', { class: 'note-view' });
  const ready = mountNoteEditor(box, { md, dataDir: () => dataDir, readonly: true }).catch(() => {
    box.textContent = md; // 顯示不出來就給原文
    return null;
  });
  box.dispose = () => ready.then((ed) => ed?.destroy());
  return box;
}
