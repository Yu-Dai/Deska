// 筆記的編輯器：包一層 Milkdown（MIT 授權的所見即所得 Markdown 編輯器，底層是 ProseMirror 與 remark）。
// 內容進出都是 Markdown。這裡只加筆記需要的東西：中文介面文字、畫重點（==文字==）、
// 圖片存到筆記資料夾、標出這次整理新增的段落。
//
// 改完這個檔案要重新打包：在這個資料夾執行 npm run build（產生 ui/notes/vendor/editor.js 與 editor.css）。
import { CrepeBuilder } from '@milkdown/crepe/builder';
import { blockEdit } from '@milkdown/crepe/feature/block-edit';
import { codeMirror } from '@milkdown/crepe/feature/code-mirror';
import { cursor } from '@milkdown/crepe/feature/cursor';
import { imageBlock } from '@milkdown/crepe/feature/image-block';
import { linkTooltip } from '@milkdown/crepe/feature/link-tooltip';
import { listItem } from '@milkdown/crepe/feature/list-item';
import { placeholder } from '@milkdown/crepe/feature/placeholder';
import { table } from '@milkdown/crepe/feature/table';
import { toolbar } from '@milkdown/crepe/feature/toolbar';
import { topBar } from '@milkdown/crepe/feature/top-bar';
import { commandsCtx, editorViewCtx, parserCtx, remarkStringifyOptionsCtx } from '@milkdown/kit/core';
import { toggleMark } from '@milkdown/kit/prose/commands';
import { redo, redoDepth, undo, undoDepth } from '@milkdown/kit/prose/history';
import { Plugin, PluginKey, Selection } from '@milkdown/kit/prose/state';
import { Decoration, DecorationSet } from '@milkdown/kit/prose/view';
import { remarkPreserveEmptyLinePlugin } from '@milkdown/kit/preset/commonmark';
import { $command, $markSchema, $prose, $remark, $useKeymap } from '@milkdown/kit/utils';

import '@milkdown/crepe/theme/common/prosemirror.css';
import '@milkdown/crepe/theme/common/reset.css';
import '@milkdown/crepe/theme/common/block-edit.css';
import '@milkdown/crepe/theme/common/code-mirror.css';
import '@milkdown/crepe/theme/common/cursor.css';
import '@milkdown/crepe/theme/common/image-block.css';
import '@milkdown/crepe/theme/common/link-tooltip.css';
import '@milkdown/crepe/theme/common/list-item.css';
import '@milkdown/crepe/theme/common/placeholder.css';
import '@milkdown/crepe/theme/common/toolbar.css';
import '@milkdown/crepe/theme/common/top-bar.css';
import '@milkdown/crepe/theme/common/table.css';

const HIGHLIGHT_ICON = '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14.5 4.5l5 5L11 18H6v-5l8.5-8.5z"/><path d="M4 21h16"/></svg>';

// ---------- 畫重點：==文字== ----------
// Markdown 本身沒有這個寫法（Obsidian、Typora 等軟體有），所以自己加：讀檔時把 ==…== 包成 mark，存檔時寫回 ==…==。
const isText = (node) => node && node.type === 'text';

function wrapHighlights(parent) {
  const kids = parent.children;
  if (!Array.isArray(kids)) return;
  for (let i = 0; i < kids.length; i++) {
    if (!isText(kids[i])) continue;
    const open = kids[i].value.search(/==(?=[^\s=])/);
    if (open < 0) continue;
    // 結尾的 == 可以在同一段文字裡，也可以在後面的文字裡（中間夾著粗體之類）
    let close = -1;
    let j = i;
    for (; j < kids.length; j++) {
      if (!isText(kids[j])) continue;
      const from = j === i ? open + 2 : 0;
      const found = kids[j].value.slice(from).search(/(?<=[^\s=])==/);
      if (found >= 0 && (j > i || found > 0)) {
        close = from + found;
        break;
      }
    }
    if (close < 0) continue;
    const before = kids[i].value.slice(0, open);
    const after = kids[j].value.slice(close + 2);
    const inside = j === i
      ? [{ type: 'text', value: kids[i].value.slice(open + 2, close) }]
      : [{ type: 'text', value: kids[i].value.slice(open + 2) }, ...kids.slice(i + 1, j), { type: 'text', value: kids[j].value.slice(0, close) }];
    const next = [];
    if (before) next.push({ type: 'text', value: before });
    next.push({ type: 'mark', children: inside.filter((n) => !isText(n) || n.value) });
    if (after) next.push({ type: 'text', value: after });
    kids.splice(i, j - i + 1, ...next);
    i += before ? 1 : 0; // 停在 mark 上，下一輪從它後面繼續找
  }
  for (const kid of kids) if (kid.type !== 'mark') wrapHighlights(kid);
}

const highlightRemark = $remark('qnHighlight', () => () => (tree) => wrapHighlights(tree));

const highlightSchema = $markSchema('highlight', () => ({
  parseDOM: [{ tag: 'mark' }],
  toDOM: () => ['mark', 0],
  parseMarkdown: {
    match: (node) => node.type === 'mark',
    runner: (state, node, markType) => {
      state.openMark(markType);
      state.next(node.children);
      state.closeMark(markType);
    },
  },
  toMarkdown: {
    match: (mark) => mark.type.name === 'highlight',
    runner: (state, mark) => {
      state.withMark(mark, 'mark');
    },
  },
}));

const toggleHighlight = $command('ToggleHighlight', (ctx) => () => toggleMark(highlightSchema.type(ctx)));
const highlightKeymap = $useKeymap('highlightKeymap', {
  ToggleHighlight: { shortcuts: 'Mod-Shift-h', command: (ctx) => () => ctx.get(commandsCtx).call(toggleHighlight.key) },
});

const highlightActive = (ctx) => {
  const { state } = ctx.get(editorViewCtx);
  const type = highlightSchema.type(ctx);
  const { from, to, empty, $from } = state.selection;
  return empty ? !!type.isInSet(state.storedMarks || $from.marks()) : state.doc.rangeHasMark(from, to, type);
};
const highlightItem = { icon: HIGHLIGHT_ICON, label: '畫重點', shortcut: 'Ctrl+Shift+H', active: highlightActive, onRun: (ctx) => ctx.get(commandsCtx).call(toggleHighlight.key) };

// ---------- 標出這次整理新增的段落 ----------
// 跟整理前的筆記比：整理前沒有的段落加上 is-new（樣式是左邊一條綠線）。只是提示，不影響內容。
const newBlocksKey = new PluginKey('qnNewBlocks');
const blockKey = (node) => `${node.type.name}|${node.textContent.trim()}|${node.attrs.src || ''}`;

function newBlocksPlugin(getOldKeys) {
  return $prose(() => new Plugin({
    key: newBlocksKey,
    props: {
      decorations(state) {
        const old = getOldKeys();
        if (!old) return null;
        const marks = [];
        state.doc.forEach((node, pos) => {
          if (!old.has(blockKey(node)) && (node.textContent.trim() || node.attrs.src)) marks.push(Decoration.node(pos, pos + node.nodeSize, { class: 'is-new' }));
        });
        return DecorationSet.create(state.doc, marks);
      },
    },
  }));
}

// ---------- 貼圖後游標的位置 ----------
// 貼上或拖進來的圖片一放進內容，游標就移到圖片後面，接著打的字才會在圖片下方（跟 Outlook 一樣）。
// 圖片是最後一個區塊時，順便在後面補一個空段落讓游標有地方去。
// ---------- 在這一頁裡尋找與取代 ----------
// 找到的地方用裝飾標出來（不改內容）；取代走編輯器自己的修改流程，所以可以復原，也會照常存檔。
const findKey = new PluginKey('qn-find');
const NOT_TEXT = '\ufffc'; // 一段文字中間的圖片之類：佔一個位置，但不會被找到

// 一個段落（或標題、表格的一格、程式碼區塊）算一個範圍，中間有粗體之類的格式也找得到；不會跨段落。
function findMatches(doc, query, matchCase) {
  const matches = [];
  if (!query) return matches;
  const needle = matchCase ? query : query.toLowerCase();
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true;
    let text = '';
    node.forEach((child) => { text += child.isText ? child.text : NOT_TEXT.repeat(child.nodeSize); });
    const hay = matchCase ? text : text.toLowerCase();
    // 轉小寫後長度會變的文字（極少數語言）位置會對不上：這種段落改用原文比對
    const source = hay.length === text.length ? hay : text;
    for (let at = source.indexOf(needle); at >= 0; at = source.indexOf(needle, at + needle.length)) {
      matches.push({ from: pos + 1 + at, to: pos + 1 + at + needle.length });
    }
    return false;
  });
  return matches;
}

function findPlugin() {
  const empty = { query: '', matchCase: false, matches: [], current: -1 };
  return $prose(() => new Plugin({
    key: findKey,
    state: {
      init: () => empty,
      apply(tr, value) {
        const next = tr.getMeta(findKey);
        if (next) {
          const matches = findMatches(tr.doc, next.query, next.matchCase);
          const current = matches.length ? Math.min(Math.max(next.current ?? 0, 0), matches.length - 1) : -1;
          return { query: next.query, matchCase: next.matchCase, matches, current };
        }
        if (!tr.docChanged || !value.query) return value;
        // 內容改了：重新找一次。目前那一個盡量留在原本的位置附近
        const matches = findMatches(tr.doc, value.query, value.matchCase);
        const was = value.current >= 0 ? tr.mapping.map(value.matches[value.current].from) : 0;
        let current = matches.findIndex((m) => m.from >= was);
        if (current < 0) current = matches.length ? 0 : -1;
        return { ...value, matches, current };
      },
    },
    props: {
      decorations(state) {
        const { matches, current } = findKey.getState(state);
        if (!matches.length) return null;
        return DecorationSet.create(state.doc, matches.map((m, i) => Decoration.inline(m.from, m.to, { class: i === current ? 'find-hit is-current' : 'find-hit' })));
      },
    },
  }));
}

function cursorAfterImagePlugin(added) {
  return $prose(() => new Plugin({
    key: new PluginKey('qnCursorAfterImage'),
    appendTransaction(_transactions, _old, state) {
      if (!added.size) return null;
      let end = -1;
      state.doc.descendants((node, pos) => {
        if (node.type.name === 'image-block' && added.has(node.attrs.src)) {
          added.delete(node.attrs.src);
          end = pos + node.nodeSize;
        }
      });
      if (end < 0) return null;
      const tr = state.tr;
      if (end >= state.doc.content.size) tr.insert(end, state.schema.nodes.paragraph.create());
      return tr.setSelection(Selection.near(tr.doc.resolve(end), 1)).scrollIntoView();
    },
  }));
}

// 空白段落不存，所以存出來的文字可能連續好幾個空行：收成一個。程式碼區塊裡面的空行不動。
function tidy(markdown) {
  const out = [];
  let fence = '';
  let blank = false;
  for (const line of markdown.split('\n')) {
    const mark = line.match(/^\s*(`{3,}|~{3,})/);
    if (mark && (!fence || line.trim().startsWith(fence))) fence = fence ? '' : mark[1];
    if (!fence && !mark && !line.trim()) {
      blank = true;
      continue;
    }
    if (blank && out.length) out.push('');
    blank = false;
    out.push(line);
  }
  return out.join('\n').trim();
}

// ---------- 介面文字 ----------
const HEADINGS = [{ label: '內文', level: null }, { label: '標題 1', level: 1 }, { label: '標題 2', level: 2 }, { label: '標題 3', level: 3 }];
const TOP_BAR_LABELS = ['粗體', '斜體', '刪除線', '行內程式碼', '畫重點', '項目清單', '編號清單', '待辦清單', '連結', '圖片', '表格', '程式碼區塊', '引用', '分隔線'];

function blockEditConfig() {
  const keep = (label) => ({ label });
  return {
    textGroup: { label: '文字', text: keep('內文'), h1: keep('標題 1'), h2: keep('標題 2'), h3: keep('標題 3'), h4: null, h5: null, h6: null, quote: keep('引用'), divider: keep('分隔線') },
    listGroup: { label: '清單', bulletList: keep('項目清單'), orderedList: keep('編號清單'), taskList: keep('待辦清單') },
    advancedGroup: { label: '插入', image: keep('圖片'), codeBlock: keep('程式碼區塊'), table: keep('表格'), math: null },
  };
}

// 上方工具列固定一行：放不下的往右捲。兩端出現箭頭表示那一邊還有，滑鼠滾輪也能左右捲。
function scrollableTopBar(element) {
  const bar = element.querySelector('.milkdown-top-bar');
  const inner = bar?.querySelector('.top-bar-inner');
  if (!inner) return () => {};
  const arrow = (side, label, d) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `top-bar-more ${side}`;
    button.title = label;
    button.setAttribute('aria-label', label);
    button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
    // 不搶走編輯器的游標
    button.addEventListener('mousedown', (e) => e.preventDefault());
    button.addEventListener('click', () => inner.scrollBy({ left: (side === 'prev' ? -1 : 1) * Math.max(120, inner.clientWidth * 0.7), behavior: 'smooth' }));
    bar.append(button);
    return button;
  };
  const prev = arrow('prev', '前面的工具', 'M15 5l-7 7 7 7');
  const next = arrow('next', '更多工具', 'M9 5l7 7-7 7');
  const update = () => {
    const rest = inner.scrollWidth - inner.clientWidth - inner.scrollLeft;
    prev.hidden = inner.scrollLeft < 2;
    next.hidden = rest < 2;
  };
  inner.addEventListener('scroll', update, { passive: true });
  inner.addEventListener('wheel', (e) => {
    if (inner.scrollWidth <= inner.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
    e.preventDefault();
    inner.scrollLeft += e.deltaY;
  }, { passive: false });
  const resize = new ResizeObserver(update);
  resize.observe(inner);
  // 標題選單會被橫向捲動的範圍裁掉，打開時改成依視窗定位
  const place = () => {
    const menu = bar.querySelector('.top-bar-heading-dropdown');
    const anchor = bar.querySelector('.top-bar-heading-selector');
    if (!menu || !anchor) return;
    const r = anchor.getBoundingClientRect();
    menu.style.top = `${r.bottom}px`;
    menu.style.left = `${Math.max(4, Math.min(r.left, window.innerWidth - menu.offsetWidth - 4))}px`;
  };
  const watch = new MutationObserver(() => { place(); update(); });
  watch.observe(inner, { childList: true, subtree: true });
  update();
  return () => { resize.disconnect(); watch.disconnect(); };
}

async function create({ element, markdown = '', oldMarkdown = '', placeholder: hint = '', topBar: withTopBar = false, blocks = true, readonly = false,
  resolveImage = (url) => url, uploadImage = null, onUpdate = null, onLink = null }) {
  let oldKeys = null;
  const builder = new CrepeBuilder({ root: element, defaultValue: markdown, preserveSource: true });
  const added = new Set(); // 剛存好、等著被放進內容的圖片
  const upload = async (file) => {
    const src = uploadImage ? await uploadImage(file) : '';
    if (!src) throw new Error('這張圖片沒辦法加入');
    added.add(src);
    return src;
  };
  builder
    .addFeature(codeMirror, { languages: [], searchPlaceholder: '搜尋語言', noResultText: '沒有可選的語言', copyText: '複製' })
    .addFeature(listItem)
    .addFeature(linkTooltip, { inputPlaceholder: '貼上網址後按 Enter' })
    .addFeature(cursor)
    .addFeature(imageBlock, {
      onUpload: upload, inlineOnUpload: upload, blockOnUpload: upload, proxyDomURL: resolveImage,
      blockUploadButton: '選擇圖片', blockUploadPlaceholderText: '或貼上圖片網址', blockCaptionPlaceholderText: '圖片說明', blockConfirmButton: '確定',
      inlineUploadButton: '選擇圖片', inlineUploadPlaceholderText: '或貼上圖片網址', inlineConfirmButton: '確定',
    })
    .addFeature(table);
  if (!readonly) {
    builder.addFeature(toolbar, {
      boldLabel: '粗體', italicLabel: '斜體', strikethroughLabel: '刪除線', codeLabel: '行內程式碼', linkLabel: '連結',
      buildToolbar: (b) => b.getGroup('formatting').addItem('highlight', highlightItem),
    });
    if (hint) builder.addFeature(placeholder, { text: hint, mode: 'doc' });
    if (blocks) builder.addFeature(blockEdit, blockEditConfig());
    if (withTopBar) builder.addFeature(topBar, { headingOptions: HEADINGS, buildTopBar: (b) => b.getGroup('formatting').addItem('highlight', highlightItem) });
  }
  builder.editor
    .config((ctx) => {
      ctx.update(remarkStringifyOptionsCtx, (options) => ({
        ...options,
        handlers: {
          ...options.handlers,
          mark: (node, _parent, state, info) => {
            const exit = state.enter('mark');
            const value = state.containerPhrasing(node, { ...info, before: '=', after: '=' });
            exit();
            return `==${value}==`;
          },
        },
      }));
    })
    .use(highlightRemark)
    .use(highlightSchema)
    .use(toggleHighlight)
    .use(highlightKeymap)
    .use(newBlocksPlugin(() => oldKeys))
    .use(cursorAfterImagePlugin(added))
    .use(findPlugin());
  // 空白段落在 Markdown 裡沒有對應的寫法。預設會寫成 <br />，別的軟體打開會看到一堆標籤，所以關掉：空白段落不存。
  builder.editor.remove(remarkPreserveEmptyLinePlugin);
  if (readonly) builder.setReadonly(true);
  await builder.create();

  const view = () => builder.editor.ctx.get(editorViewCtx);
  if (oldMarkdown.trim()) {
    oldKeys = new Set();
    builder.editor.ctx.get(parserCtx)(oldMarkdown).forEach((node) => oldKeys.add(blockKey(node)));
    view().dispatch(view().state.tr.setMeta(newBlocksKey, true));
  }
  if (onUpdate) builder.on((listener) => listener.markdownUpdated((_ctx, next, prev) => next !== prev && onUpdate()));

  // 連結一律不讓視窗自己跳走：按住 Ctrl 點（或唯讀時直接點）才交給系統的瀏覽器開
  element.addEventListener('click', (e) => {
    const link = e.target.closest?.('.ProseMirror a[href]');
    if (!link) return;
    e.preventDefault();
    if ((e.ctrlKey || e.metaKey || readonly) && onLink) onLink(link.getAttribute('href'));
  }, true);
  // 上方工具列的按鈕只有圖示，補上滑鼠停留時的說明
  element.querySelectorAll('.milkdown-top-bar button, .milkdown-top-bar [role="button"]').forEach((button, i) => {
    if (!button.title && TOP_BAR_LABELS[i - 1]) button.title = TOP_BAR_LABELS[i - 1];
  });

  const stopTopBar = scrollableTopBar(element);

  // 尋找：把目前那一個捲到看得見的地方。不動游標，使用者在搜尋框打字時焦點才不會被搶走
  const findState = () => findKey.getState(view().state);
  const findInfo = () => { const s = findState(); return { count: s.matches.length, index: s.current }; };
  const showCurrent = () => {
    const v = view();
    const s = findState();
    if (s.current < 0) return;
    // 程式碼區塊裡的字是另一個元件畫的，標不出顏色，但一樣捲得到
    const node = v.dom.querySelector('.find-hit.is-current') || v.domAtPos(s.matches[s.current].from).node;
    (node.nodeType === 1 ? node : node.parentElement)?.scrollIntoView({ block: 'center', behavior: 'instant' });
  };
  const setFind = (query, matchCase, current) => {
    const v = view();
    v.dispatch(v.state.tr.setMeta(findKey, { query, matchCase, current }).setMeta('addToHistory', false));
    showCurrent();
    return findInfo();
  };

  const run = (command) => {
    const v = view();
    const done = command(v.state, v.dispatch, v);
    v.focus();
    return done;
  };
  return {
    getMarkdown: () => tidy(builder.getMarkdown()),
    focus: () => view().focus(),
    focusEnd() {
      const v = view();
      v.dispatch(v.state.tr.setSelection(Selection.atEnd(v.state.doc)).scrollIntoView());
      v.focus();
    },
    hasFocus: () => view().hasFocus(),
    hasSelection: () => !view().state.selection.empty,
    undo: () => run(undo),
    redo: () => run(redo),
    canUndo: () => undoDepth(view().state) > 0,
    canRedo: () => redoDepth(view().state) > 0,
    toggleHighlight: () => run(toggleMark(highlightSchema.type(builder.editor.ctx))),
    // 右鍵選單的貼上：走編輯器自己的貼上流程，結果和 Ctrl+V 一樣
    paste({ text = '', html = '' }, plain = false) {
      const v = view();
      v.focus();
      return !plain && html ? v.pasteHTML(html) : v.pasteText(text);
    },
    // 圖片拖到編輯器以外的地方時用：存好後插在游標的位置
    async insertImages(files) {
      let failed = 0;
      for (const file of files) {
        const src = uploadImage ? await uploadImage(file) : '';
        const v = view();
        const node = src && v.state.schema.nodes['image-block'].createAndFill({ src });
        if (node) {
          added.add(src);
          v.dispatch(v.state.tr.replaceSelectionWith(node));
        } else failed += 1;
      }
      return failed;
    },
    // ---- 尋找與取代 ----
    // 回傳 { count: 找到幾個, index: 目前是第幾個（從 0 算，沒有是 -1） }
    find(query, { matchCase = false } = {}) {
      const v = view();
      // 從游標的位置往後找第一個，而不是每次都跳回最上面
      const from = v.state.selection.from;
      const at = findMatches(v.state.doc, query, matchCase).findIndex((m) => m.to >= from);
      return setFind(query, matchCase, Math.max(at, 0));
    },
    findStep(delta) {
      const s = findState();
      if (!s.matches.length) return findInfo();
      return setFind(s.query, s.matchCase, (s.current + delta + s.matches.length) % s.matches.length);
    },
    findInfo,
    clearFind: () => setFind('', false, -1),
    // 把目前那一個換成 text，然後跳到下一個
    replaceCurrent(text) {
      const v = view();
      const s = findState();
      if (s.current < 0) return findInfo();
      const m = s.matches[s.current];
      v.dispatch(text ? v.state.tr.insertText(text, m.from, m.to) : v.state.tr.delete(m.from, m.to));
      showCurrent();
      return findInfo();
    },
    // 全部換掉，回傳換了幾個。算成一次修改，按一次復原就全部回來
    replaceAll(text) {
      const v = view();
      const s = findState();
      if (!s.matches.length) return 0;
      const tr = v.state.tr;
      for (const m of [...s.matches].reverse()) text ? tr.insertText(text, m.from, m.to) : tr.delete(m.from, m.to);
      v.dispatch(tr);
      return s.matches.length;
    },
    destroy: () => { stopTopBar(); return builder.destroy(); },
  };
}

window.QNEditor = { create };
