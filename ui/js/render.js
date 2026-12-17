/*
 * 把模型回覆的 Markdown 轉成安全的 HTML，並處理程式碼上色與 mermaid 圖。
 *   DeskaRender.markdown(元素, 文字, { final })   final 為 false 表示回答還在輸出：寫完的圖馬上畫，還在寫的圖能畫多少先畫多少
 * mermaid 有好幾 MB，第一次遇到圖才載入。
 */
(function () {
  'use strict';
  const md = window.markdownit({
    html: false, linkify: true, breaks: true,
    highlight(code, language) {
      if (language === 'mermaid') return '';
      try {
        if (language && window.hljs.getLanguage(language)) return window.hljs.highlight(code, { language }).value;
      } catch (err) { /* 上色失敗就顯示原文 */ }
      return '';
    },
  });
  const defaultFence = md.renderer.rules.fence;
  md.renderer.rules.fence = (tokens, index, options, env, self) => {
    const token = tokens[index];
    if (token.info.trim().toLowerCase() === 'mermaid') {
      // 圖的原始碼先編碼再放進屬性：裡面的箭頭（-->>）會被 DOMPurify 當成可疑內容而整個移除。
      const last = tokens.findLastIndex((item) => item.type === 'fence') === index;
      return `<div class="diagram" data-diagram="${encodeURIComponent(token.content)}"${env && env.open && last ? ' data-open="1"' : ''}></div>`;
    }
    return defaultFence(tokens, index, options, env, self);
  };

  let mermaidLoading = null;
  let diagramSerial = 0;

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function loadMermaid() {
    if (!mermaidLoading) {
      mermaidLoading = new Promise((resolve, reject) => {
        const el = document.createElement('script');
        el.src = 'vendor/mermaid.min.js';
        el.onload = () => {
          // 圖的顏色取自品牌代號，所以會跟著目前的主題。
          window.mermaid.initialize({
            startOnLoad: false, securityLevel: 'strict', theme: 'base',
            themeVariables: {
              fontFamily: token('--font-sans'), fontSize: '13px',
              background: token('--surface'), primaryColor: token('--blue-tint'), primaryTextColor: token('--ink'),
              primaryBorderColor: token('--blue'), lineColor: token('--ink-2'), textColor: token('--ink'),
              secondaryColor: token('--sunken'), tertiaryColor: token('--surface'),
              noteBkgColor: token('--warn-tint'), noteTextColor: token('--ink'), noteBorderColor: token('--warn'),
              actorBkg: token('--blue-tint'), actorBorder: token('--blue'), actorTextColor: token('--ink'),
              signalColor: token('--ink-2'), signalTextColor: token('--ink'), labelBoxBkgColor: token('--sunken'),
              labelBoxBorderColor: token('--line-strong'), labelTextColor: token('--ink'), loopTextColor: token('--ink'),
              activationBkgColor: token('--sunken'), activationBorderColor: token('--line-strong'),
            },
          });
          resolve(window.mermaid);
        };
        el.onerror = () => reject(new Error('載入圖表元件失敗'));
        document.head.appendChild(el);
      });
    }
    return mermaidLoading;
  }

  // 畫好的圖存起來。回答輸出途中每隔一小段時間就整則重排一次，沒有存的話圖會一直重畫、一直閃。
  const drawn = new Map();          // 圖的原始碼 → SVG
  const failed = new Set();         // 語法有誤、畫不出來的原始碼
  const partial = new WeakMap();    // 排版的元素 → Map(第幾張圖 → 還在寫的那張圖上一次畫成功的 SVG)
  const partialTried = new WeakMap();
  const DRAWN_LIMIT = 60;
  const PARTIAL_RETRY_MS = 500;
  let drawQueue = Promise.resolve();

  function remember(code, svg) {
    drawn.set(code, svg);
    if (drawn.size > DRAWN_LIMIT) drawn.delete(drawn.keys().next().value);
  }

  function putSvg(el, svg) {
    el.innerHTML = svg;
    el.classList.add('is-zoomable');
    el.setAttribute('data-tip', '點擊放大');
  }

  function cleanLeftovers() {
    cleanLeftovers();
  }

  // 複製文字。有些環境不給網頁用剪貼簿介面，退回用選取再複製的老方法。
  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (err) {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.appendChild(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (inner) { ok = false; }
      area.remove();
      return ok;
    }
  }

  function copyButton(getText, label) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'copy-btn';
    button.setAttribute('aria-label', label);
    button.setAttribute('data-tip', label);
    const icon = '<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5v-2a1.5 1.5 0 00-1.5-1.5H4a1.5 1.5 0 00-1.5 1.5V9A1.5 1.5 0 004 10.5h1.5"/></svg>';
    const done = '<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 5"/></svg>';
    button.innerHTML = icon;
    let timer = null;
    button.addEventListener('click', async (event) => {
      event.stopPropagation();
      const ok = await copy(getText());
      button.innerHTML = ok ? done : icon;
      button.setAttribute('data-tip', ok ? '已複製' : '複製失敗，請改用滑鼠選取後按 Ctrl+C');
      clearTimeout(timer);
      timer = setTimeout(() => { button.innerHTML = icon; button.setAttribute('data-tip', label); }, 1600);
    });
    return button;
  }

  // 一次只畫一張：mermaid 同時畫好幾張時會互相干擾。回傳 SVG；語法不對時回傳 null。
  function draw(code) {
    const job = drawQueue.then(async () => {
      const mermaid = await loadMermaid();
      try {
        if (!(await mermaid.parse(code, { suppressErrors: true }))) return null;
        diagramSerial += 1;
        const { svg } = await mermaid.render(`deska-diagram-${diagramSerial}`, code);
        return svg;
      } catch (err) {
        cleanLeftovers();
        return null;
      }
    });
    drawQueue = job.catch(() => {});
    return job;
  }

  function codeOf(el) {
    return decodeURIComponent(el.dataset.diagram || '');
  }

  // 把已經畫好的圖放進目前畫面上對應的位置。排版的內容可能在畫圖的期間被換掉，所以每次都重新找。
  function fill(root) {
    root.querySelectorAll('.diagram[data-diagram]').forEach((el, index) => {
      const code = codeOf(el);
      if (drawn.has(code)) {
        el.removeAttribute('data-diagram');
        putSvg(el, drawn.get(code));
      } else if (failed.has(code) && !el.dataset.open) {
        el.removeAttribute('data-diagram');
        showSource(el, '這張圖的語法有誤，無法繪製。以下是原始內容：', code);
      } else if (!el.firstChild || el.dataset.placeholder) {
        const last = (partial.get(root) || new Map()).get(index);
        if (last) { el.innerHTML = last; delete el.dataset.placeholder; } else { el.textContent = '圖表產生中'; el.dataset.placeholder = '1'; }
      }
    });
  }

  async function drawDiagrams(root, final) {
    fill(root);
    const pending = [...root.querySelectorAll('.diagram[data-diagram]')].map((el, index) => ({ index, code: codeOf(el), open: Boolean(el.dataset.open) }));
    if (pending.length === 0) return;
    try {
      await loadMermaid();
    } catch (err) {
      if (final) root.querySelectorAll('.diagram[data-diagram]').forEach((el) => { el.removeAttribute('data-diagram'); showSource(el, err.message); });
      return;
    }
    for (const item of pending) {
      if (!item.open || final) {
        // 這張圖已經寫完：畫出來並存起來。
        if (drawn.has(item.code) || failed.has(item.code)) continue;
        const svg = await draw(item.code);
        if (svg) remember(item.code, svg); else failed.add(item.code);
      } else {
        // 還在寫的圖：去掉最後可能沒寫完的一行，畫得出來就先顯示，畫不出來就維持上一次的樣子。
        const now = Date.now();
        if (now - (partialTried.get(root) || 0) < PARTIAL_RETRY_MS) continue;
        partialTried.set(root, now);
        const lines = item.code.split('\n');
        const body = lines.slice(0, -1).join('\n');
        if (lines.length < 3 || !body.trim()) continue;
        const svg = await draw(body);
        if (svg) {
          if (!partial.has(root)) partial.set(root, new Map());
          partial.get(root).set(item.index, svg);
          root.querySelectorAll('.diagram[data-diagram]').forEach((el, index) => { if (index === item.index && el.dataset.open) { el.innerHTML = svg; delete el.dataset.placeholder; } });
        }
      }
    }
    fill(root);
  }

  function showSource(el, message, code) {
    el.textContent = '';
    const note = document.createElement('div');
    note.className = 'diagram-error';
    note.textContent = message;
    el.appendChild(note);
    if (code) {
      const pre = document.createElement('pre');
      pre.className = 'code';
      pre.textContent = code;
      el.appendChild(pre);
    }
    cleanLeftovers();
  }

  // 複製文字。有些環境不給網頁用剪貼簿介面，退回用選取再複製的老方法。
  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (err) {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.cssText = 'position:fixed;left:-9999px;top:0';
      document.body.appendChild(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (inner) { ok = false; }
      area.remove();
      return ok;
    }
  }

  function copyButton(getText, label) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'copy-btn';
    button.setAttribute('aria-label', label);
    button.setAttribute('data-tip', label);
    const icon = '<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 5.5v-2a1.5 1.5 0 00-1.5-1.5H4a1.5 1.5 0 00-1.5 1.5V9A1.5 1.5 0 004 10.5h1.5"/></svg>';
    const done = '<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 5"/></svg>';
    button.innerHTML = icon;
    let timer = null;
    button.addEventListener('click', async (event) => {
      event.stopPropagation();
      const ok = await copy(getText());
      button.innerHTML = ok ? done : icon;
      button.setAttribute('data-tip', ok ? '已複製' : '複製失敗，請改用滑鼠選取後按 Ctrl+C');
      clearTimeout(timer);
      timer = setTimeout(() => { button.innerHTML = icon; button.setAttribute('data-tip', label); }, 1600);
    });
    return button;
  }

  function markdown(element, text, options) {
    const final = Boolean(options && options.final);
    // 程式碼區塊的開頭與結尾都是 ``` 開頭的一行。數量是奇數表示最後一個區塊還沒寫完。
    const fences = (text || '').split('\n').filter((line) => /^\s*(```|~~~)/.test(line)).length;
    const env = { open: !final && fences % 2 === 1 };
    const html = window.DOMPurify.sanitize(md.render(text || '', env), { ADD_ATTR: ['data-diagram', 'data-open', 'target'] });
    element.innerHTML = html;
    element.querySelectorAll('a[href]').forEach((link) => { link.target = '_blank'; link.rel = 'noopener noreferrer'; });
    element.querySelectorAll('table').forEach((table) => {
      const wrap = document.createElement('div');
      wrap.className = 'table-scroll';
      table.replaceWith(wrap);
      wrap.appendChild(table);
    });
    if (final) {
      element.querySelectorAll('pre').forEach((pre) => {
        const code = pre.querySelector('code');
        if (!code) return;
        const wrap = document.createElement('div');
        wrap.className = 'code-block';
        pre.replaceWith(wrap);
        wrap.append(pre, copyButton(() => code.textContent, '複製程式碼'));
      });
    }
    // 寫完的圖馬上畫，不等整則回答結束；還在寫的圖能畫多少先畫多少。
    return drawDiagrams(element, final);
  }

  window.DeskaRender = { markdown, copy, copyButton };
})();
