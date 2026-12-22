/*
 * 提問範圍：這場對話只查哪幾個知識庫。對話視窗與熱鍵輸入框共用。
 *   const scope = DeskaScope.create({ button, panel, withLast, onChange, onToggle });
 *   scope.get()  → 知識庫代號的陣列；空陣列代表全部
 * 選項是設定頁開著、沒有問題的知識庫。全部勾選等於「全部」。
 * 鍵盤：方向鍵移動、空白鍵勾選、數字鍵 1–9 直接勾選那一列、Esc 收起。
 */
(function () {
  'use strict';
  const KIND_TEXT = { local: '我的', shared: '團隊共享' };
  const MAX_NUMBER_KEYS = 9;

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }

  function create(options) {
    const { button, panel } = options;
    let choices = [];
    let last = [];
    let picked = new Set();     // 空的代表全部
    let loaded = false;

    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-expanded', 'false');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '這場對話要查哪些知識庫');
    panel.hidden = true;

    const titleOf = (name) => (choices.find((choice) => choice.name === name) || { title: name }).title;
    const names = () => choices.filter((choice) => picked.has(choice.name)).map((choice) => choice.name);

    function label() {
      const chosen = names();
      button.classList.toggle('is-scoped', chosen.length > 0);
      const text = chosen.length === 0 ? `全部知識庫（${choices.length}）`
        : chosen.length === 1 ? `只問：${titleOf(chosen[0])}` : `只問 ${chosen.length} 個知識庫`;
      button.querySelector('[data-role="scope-text"]').textContent = loaded ? text : '全部知識庫';
      button.title = chosen.length === 0 ? '這場對話會查全部開著的知識庫。點一下可以只挑幾個。' : `這場對話只查：${chosen.map(titleOf).join('、')}`;
    }

    function changed() {
      // 全部勾了就是全部：不必記成一長串。
      if (picked.size === choices.length) picked = new Set();
      draw();
      label();
      if (options.onChange) options.onChange(names());
    }

    function toggle(name) {
      // 目前是「全部」時，點某一個代表「只要這個」。
      if (picked.has(name)) picked.delete(name); else picked.add(name);
      changed();
    }

    function draw() {
      const focusedName = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.name : null;
      panel.textContent = '';
      const head = node('div', 'scope-head');
      head.appendChild(node('b', '', '這場對話要查哪些知識庫'));
      const all = node('button', 'scope-link', '全部都查');
      all.type = 'button';
      all.disabled = picked.size === 0;
      all.addEventListener('click', () => { picked = new Set(); changed(); });
      head.appendChild(all);
      panel.appendChild(head);

      if (options.withLast && last.length > 0) {
        const again = node('button', 'scope-last');
        again.type = 'button';
        again.append(node('span', 'scope-last-label', '上次用的範圍'), node('span', 'scope-last-names', last.map(titleOf).join('、')));
        again.addEventListener('click', () => { picked = new Set(last); changed(); });
        panel.appendChild(again);
      }

      if (choices.length === 0) {
        panel.appendChild(node('p', 'scope-empty', '還沒有可以查的知識庫。到設定頁加入知識庫，並把它的開關打開。'));
      }
      const list = node('div', 'scope-list');
      list.setAttribute('role', 'group');
      choices.forEach((choice, index) => {
        const row = node('button', 'scope-row');
        row.type = 'button';
        row.dataset.name = choice.name;
        row.setAttribute('role', 'checkbox');
        row.setAttribute('aria-checked', String(picked.has(choice.name)));
        const box = node('span', 'scope-box');
        box.innerHTML = '<svg class="icon"><use href="#i-check"/></svg>';
        const text = node('span', 'scope-name');
        text.append(node('span', '', choice.title), node('span', 'scope-kind', KIND_TEXT[choice.kind] || choice.kind));
        row.append(box, text);
        if (index < MAX_NUMBER_KEYS) row.appendChild(node('kbd', 'scope-key', String(index + 1)));
        row.addEventListener('click', () => toggle(choice.name));
        list.appendChild(row);
      });
      panel.appendChild(list);
      panel.appendChild(node('p', 'scope-hint', picked.size === 0
        ? '現在是全部都查。勾選之後，這場對話只會查勾選的知識庫。'
        : '只影響這場對話；開新對話會回到全部。要長期關掉某個知識庫，到設定頁把它的開關關掉。'));
      if (focusedName) {
        const again = panel.querySelector(`.scope-row[data-name="${CSS.escape(focusedName)}"]`);
        if (again) again.focus();
      }
    }

    async function reload() {
      const result = await Deska.call('scope_choices').catch(() => ({ ok: false, choices: [], last: [] }));
      choices = result.choices || [];
      last = result.last || [];
      loaded = true;
      // 範圍裡已經不存在（被關掉或移除）的知識庫拿掉。
      picked = new Set([...picked].filter((name) => choices.some((choice) => choice.name === name)));
      draw();
      label();
    }

    function open(on) {
      if (on === !panel.hidden) return;
      panel.hidden = !on;
      button.setAttribute('aria-expanded', String(on));
      if (on) {
        reload().then(() => { const first = panel.querySelector('.scope-row'); if (first) first.focus(); if (options.onToggle) options.onToggle(true); });
      }
      if (options.onToggle) options.onToggle(on);
    }

    button.addEventListener('click', () => open(panel.hidden));
    panel.addEventListener('keydown', (event) => {
      const rows = Array.from(panel.querySelectorAll('.scope-row'));
      const at = rows.indexOf(document.activeElement);
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (rows.length === 0) return;
        const next = at < 0 ? 0 : (at + (event.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
        rows[next].focus();
      } else if (event.key === ' ' && at >= 0) {
        event.preventDefault();
        toggle(rows[at].dataset.name);
      } else if (/^[1-9]$/.test(event.key) && !event.ctrlKey && !event.altKey && !event.metaKey) {
        const row = rows[Number(event.key) - 1];
        if (row) { event.preventDefault(); toggle(row.dataset.name); }
      } else if (event.key === 'Escape' || event.key === 'Enter') {
        // Enter：選好了，回到輸入框。
        event.preventDefault();
        event.stopPropagation();
        open(false);
        if (options.onDone) options.onDone();
      }
    });

    const wrapper = `<svg class="icon"><use href="#i-book"/></svg><span data-role="scope-text">全部知識庫</span><svg class="icon scope-caret"><use href="#i-chevron"/></svg>`;
    button.innerHTML = wrapper;
    reload();

    return {
      get: names,
      set(list) { picked = new Set(Array.isArray(list) ? list : []); if (loaded) { picked = new Set([...picked].filter((name) => choices.some((choice) => choice.name === name))); draw(); } label(); },
      reset() { picked = new Set(); if (loaded) draw(); label(); },
      open, isOpen: () => !panel.hidden, reload,
    };
  }

  window.DeskaScope = { create };
})();
