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

  // 對話框「點背景關閉」只認真的點在背景上：在輸入框裡按住滑鼠往外拖（反白文字）、在背景上放開，
  // 瀏覽器也會對背景送出點擊事件，對話框就被誤關、打到一半的內容不見。按下去的地方不是背景就把這次點擊攔下來。
  let pressedOn = null;
  document.addEventListener('mousedown', (event) => { pressedOn = event.target; }, true);
  document.addEventListener('click', (event) => {
    const target = event.target;
    const onBackdrop = target instanceof Element && target.classList.contains('dialog-backdrop');
    if (onBackdrop && pressedOn !== target) event.stopPropagation();
  }, true);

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
    : new Promise((resolve) => {
      // 殼層在頁面載入後才把方法放進 window.pywebview.api，放好會送 pywebviewready。
      // 這裡不設期限：啟動時電腦忙，可能十幾秒後才放好。若在這裡逾時就判定失敗，這個視窗之後每一次呼叫都會失敗，
      // 即使殼層早就好了。等多久算太久由每一次呼叫自己決定（見 call）。
      const hasMethods = () => Boolean(window.pywebview && window.pywebview.api && Object.keys(window.pywebview.api).length > 0);
      if (hasMethods()) return resolve(window.pywebview.api);
      // 事件之外再定時看一次，免得事件在這段程式掛上之前就送過了。
      const poll = setInterval(() => { if (hasMethods()) done(); }, 250);
      function done() { clearInterval(poll); resolve(window.pywebview.api); }
      window.addEventListener('pywebviewready', done, { once: true });
    });

  /** 等殼層就緒，最多等 READY_TIMEOUT_MS。逾時只讓這一次呼叫失敗；殼層之後就緒，下一次呼叫照常。 */
  function shell() {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Deska 還沒準備好，請稍等幾秒再試一次')), READY_TIMEOUT_MS);
      ready.then((api) => { clearTimeout(timer); resolve(api); }, (err) => { clearTimeout(timer); reject(err); });
    });
  }

  window.Deska = {
    isMock,
    isDev,
    ready,
    async call(name, ...args) {
      const api = await shell();
      if (!isDev && typeof api[name] !== 'function') throw new Error('殼層沒有這個方法：' + name);
      if (QUIET_CALLS.has(name)) return api[name](...args);
      const button = clickedButton;
      beginBusy(button);
      try {
        return await api[name](...args);
      } finally {
        endBusy(button);
      }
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

  // ---- 處理中的回饋 ----
  // 很多操作要等殼層做完（啟動服務、執行 kb 指令、開檔案對話框）。等待期間：
  //   被按下的按鈕顯示轉圈並暫時不能再按，避免以為卡住而連按好幾次；
  //   視窗頂端出現一條進度線，讓不是按鈕觸發的等待也看得出來。
  // 不需要回饋的呼叫（很快、或一直在發生的）列在這裡。
  const QUIET_CALLS = new Set(['resize_input', 'hide_window', 'orb_drag', 'orb_click', 'get_activity', 'get_view', 'chat_ready', 'open_viewer']);
  const BAR_DELAY_MS = 250;
  let clickedButton = null;
  let pendingCalls = 0;
  let barTimer = null;
  let bar = null;
  const busyCounts = new WeakMap();

  // 記下這一次點擊的是哪個按鈕。只在同一輪事件處理內有效，之後清掉。
  document.addEventListener('click', (event) => {
    const button = event.target instanceof Element ? event.target.closest('button, .btn') : null;
    if (button && button.classList.contains('is-busy')) {
      event.stopImmediatePropagation();
      event.preventDefault();
      return;
    }
    clickedButton = button;
    setTimeout(() => { if (clickedButton === button) clickedButton = null; }, 0);
  }, true);

  function beginBusy(button) {
    pendingCalls += 1;
    if (pendingCalls === 1) {
      barTimer = setTimeout(() => {
        if (!bar) {
          bar = document.createElement('div');
          bar.className = 'busy-bar';
          bar.setAttribute('role', 'progressbar');
          bar.setAttribute('aria-label', '處理中');
          document.body.appendChild(bar);
        }
        bar.hidden = false;
      }, BAR_DELAY_MS);
    }
    if (!button) return;
    const count = (busyCounts.get(button) || 0) + 1;
    busyCounts.set(button, count);
    if (count === 1) {
      button.classList.add('is-busy');
      button.setAttribute('aria-busy', 'true');
      const spinner = document.createElement('span');
      spinner.className = 'spinner busy-spinner';
      button.insertBefore(spinner, button.firstChild);
    }
  }

  function endBusy(button) {
    pendingCalls -= 1;
    if (pendingCalls === 0) {
      clearTimeout(barTimer);
      if (bar) bar.hidden = true;
    }
    if (!button) return;
    const count = (busyCounts.get(button) || 1) - 1;
    busyCounts.set(button, count);
    if (count === 0) {
      button.classList.remove('is-busy');
      button.removeAttribute('aria-busy');
      const spinner = button.querySelector(':scope > .busy-spinner');
      if (spinner) spinner.remove();
    }
  }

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
