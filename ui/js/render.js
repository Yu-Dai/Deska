/*
 * 把模型回覆的 Markdown 轉成安全的 HTML，並處理程式碼上色與 mermaid 圖。
 *   DeskaRender.markdown(元素, 文字, { final })   final 為 true 時才畫 mermaid（串流途中的圖還不完整）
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
      return `<div class="diagram" data-diagram="${encodeURIComponent(token.content)}"></div>`;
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

  async function drawDiagrams(root) {
    const pending = root.querySelectorAll('.diagram[data-diagram]');
    if (pending.length === 0) return;
    let mermaid;
    try {
      mermaid = await loadMermaid();
    } catch (err) {
      pending.forEach((el) => showSource(el, err.message));
      return;
    }
    for (const el of pending) {
      const code = decodeURIComponent(el.dataset.diagram);
      el.removeAttribute('data-diagram');
      try {
        diagramSerial += 1;
        const { svg } = await mermaid.render(`deska-diagram-${diagramSerial}`, code);
        el.innerHTML = svg;
        el.classList.add('is-zoomable');
        el.setAttribute('data-tip', '點擊放大');
      } catch (err) {
        showSource(el, '這張圖的語法有誤，無法繪製。以下是原始內容：', code);
      }
    }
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
    // mermaid 繪製失敗時會在 body 留下錯誤圖，清掉。
    document.querySelectorAll('body > [id^="ddeska-diagram-"], body > svg[id^="deska-diagram-"]').forEach((node) => node.remove());
  }

  function markdown(element, text, options) {
    const html = window.DOMPurify.sanitize(md.render(text || ''), { ADD_ATTR: ['data-diagram', 'target'] });
    element.innerHTML = html;
    element.querySelectorAll('a[href]').forEach((link) => { link.target = '_blank'; link.rel = 'noopener noreferrer'; });
    element.querySelectorAll('table').forEach((table) => {
      const wrap = document.createElement('div');
      wrap.className = 'table-scroll';
      table.replaceWith(wrap);
      wrap.appendChild(table);
    });
    if (options && options.final) return drawDiagrams(element);
    // 串流途中：圖還沒寫完，先顯示佔位文字。
    element.querySelectorAll('.diagram[data-diagram]').forEach((el) => { el.textContent = '圖表產生中'; });
    return Promise.resolve();
  }

  window.DeskaRender = { markdown };
})();
