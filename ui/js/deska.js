/*
 * 介面與殼層之間的橋接。頁面只透過這個檔案和殼層溝通：
 *   Deska.call('方法', 參數…)  呼叫殼層，回傳 Promise
 *   Deska.on('事件', 處理函式)  接收殼層推送的事件
 * 網址帶 ?mock 時不連殼層，改用 js/mock.js 的假資料，方便在一般瀏覽器裡開發與測試畫面。
 * 網址帶 ?dev 時連到開發用的殼層（python -m deska.devserver），功能是真的，只是視窗換成瀏覽器分頁。
 */
(function () {
  'use strict';
  const handlers = new Map();
  const params = new URLSearchParams(location.search);
  const isMock = params.has('mock');
  const READY_TIMEOUT_MS = 10000;

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = src;
      el.onload = resolve;
      el.onerror = () => reject(new Error('載入失敗：' + src));
      document.head.appendChild(el);
    });
  }

  // ?dev：頁面開在一般瀏覽器，殼層是 python -m deska.devserver。方法呼叫走 HTTP，事件走事件流。
  const isDev = params.has('dev');
  function devApi() {
    const windowName = location.pathname.split('/').pop().replace('.html', '');
    const source = new EventSource('/events?window=' + encodeURIComponent(windowName));
    source.onmessage = (message) => {
      const { event, payload } = JSON.parse(message.data);
      window.Deska.emit(event, payload);
    };
    return new Proxy({}, {
      // Promise 會檢查回傳值有沒有 then；這裡要回 undefined，否則這個代理會被當成還沒完成的 Promise。
      get: (target, name) => (name === 'then' ? undefined : async (...args) => {
        const response = await fetch('/api/' + String(name), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(args) });
        if (!response.ok) throw new Error('殼層回覆 HTTP ' + response.status);
        return response.json();
      }),
    });
  }

  const ready = isMock
    ? loadScript('js/mock.js').then(() => window.DeskaMock)
    : isDev ? Promise.resolve(devApi())
    : new Promise((resolve, reject) => {
      if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
      const timer = setTimeout(() => reject(new Error('連不上 Deska 殼層')), READY_TIMEOUT_MS);
      window.addEventListener('pywebviewready', () => { clearTimeout(timer); resolve(window.pywebview.api); }, { once: true });
    });

  window.Deska = {
    isMock,
    isDev,
    ready,
    async call(name, ...args) {
      const api = await ready;
      if (!isDev && typeof api[name] !== 'function') throw new Error('殼層沒有這個方法：' + name);
      return api[name](...args);
    },
    on(event, handler) {
      if (!handlers.has(event)) handlers.set(event, new Set());
      handlers.get(event).add(handler);
    },
    // 由殼層呼叫（evaluate_js）。處理函式出錯不能影響其他處理函式。
    emit(event, payload) {
      for (const handler of handlers.get(event) || []) {
        try { handler(payload); } catch (err) { console.error(err); }
      }
    },
  };

  // ---- 提示文字 ----
  // 元件包的提示固定出現在元件正上方，靠近視窗邊緣時會被切掉。這裡改成一個會自己找位置的提示：
  // 上方放不下就放下方，左右超出就往內推。樣式在 css/deska.css 的 .tip。
  const TIP_GAP_PX = 8;
  const TIP_EDGE_PX = 6;
  let tip = null;

  function showTip(target) {
    const text = target.getAttribute('data-tip');
    if (!text) return;
    if (!tip) {
      tip = document.createElement('div');
      tip.className = 'tip';
      tip.setAttribute('role', 'tooltip');
      document.body.appendChild(tip);
    }
    tip.textContent = text;
    tip.hidden = false;
    const box = target.getBoundingClientRect();
    const size = tip.getBoundingClientRect();
    let top = box.top - size.height - TIP_GAP_PX;
    if (top < TIP_EDGE_PX) top = box.bottom + TIP_GAP_PX;
    if (top + size.height > window.innerHeight - TIP_EDGE_PX) top = Math.max(TIP_EDGE_PX, window.innerHeight - size.height - TIP_EDGE_PX);
    const left = Math.min(Math.max(TIP_EDGE_PX, box.left + box.width / 2 - size.width / 2), window.innerWidth - size.width - TIP_EDGE_PX);
    tip.style.top = `${Math.round(top)}px`;
    tip.style.left = `${Math.round(Math.max(TIP_EDGE_PX, left))}px`;
  }

  function hideTip() {
    if (tip) tip.hidden = true;
  }

  const tipTarget = (event) => (event.target instanceof Element ? event.target.closest('[data-tip]') : null);
  document.addEventListener('mouseover', (event) => { const target = tipTarget(event); if (target) showTip(target); else hideTip(); });
  document.addEventListener('focusin', (event) => { const target = tipTarget(event); if (target && target.matches(':focus-visible')) showTip(target); });
  document.addEventListener('focusout', hideTip);
  document.addEventListener('mousedown', hideTip);
  document.addEventListener('scroll', hideTip, true);
  document.addEventListener('mouseleave', hideTip);

  // 主題跟隨系統；使用者在設定頁選過就照選的。
  try {
    const saved = localStorage.getItem('sam-theme');
    if (saved === 'light' || saved === 'dark') document.documentElement.dataset.theme = saved;
  } catch (err) { /* 無法使用 localStorage 時跟隨系統 */ }
})();
