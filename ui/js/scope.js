/*
 * 提問範圍：這場對話要查哪些地方。對話視窗與熱鍵輸入框共用。
 *   const scope = DeskaScope.create({ button, panel, withLast, onChange, onToggle });
 *   scope.get()  → 一串文字；空陣列代表全部都查、外部工具全部可用。
 *                  內容是知識庫代號，加上兩種記號：'!kb' 這場對話不查知識庫、'!tool:代號' 這場對話不用這個外部工具。
 * 知識庫的選項是設定頁開著、沒有問題的知識庫，全部勾選等於「全部」。
 * 有加入外部工具（設定頁的「外部工具」）時多一組：每個工具預設開著，可以個別關掉；也可以關掉知識庫只用外部工具。
 * 鍵盤：方向鍵移動、空白鍵勾選、數字鍵 1–9 直接勾選那一列、Esc 收起。
 */
(function () {
  'use strict';
  const KIND_TEXT = { local: '我的', shared: '團隊共享' };
  const MAX_NUMBER_KEYS = 9;
  const NO_KB = '!kb';
  const TOOL_OFF = '!tool:';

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
    let tools = [];             // 外部工具：{ id, title, purpose }
    let toolsOff = new Set();   // 這場對話關掉的外部工具
    let noKb = false;           // 這場對話不查知識庫
    let loaded = false;
    let pending = null;         // 清單讀回來之前被要求套用的範圍

    button.setAttribute('aria-haspopup', 'dialog');
    button.setAttribute('aria-expanded', 'false');
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', '這場對話要查哪些知識庫');
    panel.hidden = true;

    const titleOf = (name) => (choices.find((choice) => choice.name === name) || { title: name }).title;
    const toolTitle = (id) => (tools.find((tool) => tool.id === id) || { title: id }).title;
    const names = () => (noKb ? [] : choices.filter((choice) => picked.has(choice.name)).map((choice) => choice.name));
    const toolsOn = () => tools.filter((tool) => !toolsOff.has(tool.id));
    // 送出去的範圍：知識庫代號加上記號。
    const entries = () => [...names(), ...(noKb ? [NO_KB] : []), ...tools.filter((tool) => toolsOff.has(tool.id)).map((tool) => TOOL_OFF + tool.id)];

    /** 一串範圍（例如上次用的）寫成一句話。 */
    function describe(list) {
      const kbs = list.filter((item) => !item.startsWith('!'));
      const off = list.filter((item) => item.startsWith(TOOL_OFF)).map((item) => item.slice(TOOL_OFF.length));
      const on = tools.filter((tool) => !off.includes(tool.id)).map((tool) => tool.title);
      const kbText = list.includes(NO_KB) ? '' : kbs.length === 0 ? '全部知識庫' : kbs.map(titleOf).join('、');
      return [kbText, ...on].filter(Boolean).join('＋') || '（沒有任何地方可以查）';
    }

    function apply(list) {
      const known = Array.isArray(list) ? list : [];
      noKb = known.includes(NO_KB) && tools.length > 0;
      picked = new Set(noKb ? [] : known.filter((item) => !item.startsWith('!') && choices.some((choice) => choice.name === item)));
      toolsOff = new Set(known.filter((item) => item.startsWith(TOOL_OFF)).map((item) => item.slice(TOOL_OFF.length)).filter((id) => tools.some((tool) => tool.id === id)));
      // 知識庫關掉了，外部工具也全關：沒有地方可以查，把知識庫開回來。
      if (noKb && toolsOn().length === 0) noKb = false;
    }

    function label() {
      const chosen = names();
      const on = toolsOn();
      button.classList.toggle('is-scoped', entries().length > 0);
      const kbText = noKb ? '' : chosen.length === 0 ? `全部知識庫（${choices.length}）`
        : chosen.length === 1 ? `只問：${titleOf(chosen[0])}` : `只問 ${chosen.length} 個知識庫`;
      const toolText = on.length === 0 ? '' : on.length === 1 ? on[0].title : `${on.length} 個外部工具`;
      const text = noKb ? `只用：${toolText}` : [kbText, toolText].filter(Boolean).join('＋');
      button.querySelector('[data-role="scope-text"]').textContent = loaded ? text : '全部知識庫';
      const kbTip = noKb ? '這場對話不查知識庫。' : chosen.length === 0 ? '這場對話會查全部開著的知識庫。點一下可以只挑幾個。' : `這場對話只查：${chosen.map(titleOf).join('、')}。`;
      button.title = kbTip + (tools.length === 0 ? '' : on.length === 0 ? ' 外部工具都關掉了。' : ` 可以用的外部工具：${on.map((tool) => tool.title).join('、')}。`);
    }

    function changed() {
      // 全部勾了就是全部：不必記成一長串。
      if (picked.size === choices.length) picked = new Set();
      draw();
      label();
      if (options.onChange) options.onChange(entries());
    }

    function toggle(name) {
      if (name === NO_KB) {
        // 不查知識庫：至少要有一個外部工具開著，否則沒有地方可以查。
        if (!noKb && toolsOn().length === 0) return;
        noKb = !noKb;
      } else if (name.startsWith(TOOL_OFF)) {
        const id = name.slice(TOOL_OFF.length);
        if (toolsOff.has(id)) toolsOff.delete(id); else toolsOff.add(id);
        // 最後一個外部工具也關掉時，知識庫要開回來。
        if (noKb && toolsOn().length === 0) noKb = false;
      } else {
        // 目前是「全部」時，點某一個代表「只要這個」。
        noKb = false;
        if (picked.has(name)) picked.delete(name); else picked.add(name);
      }
      changed();
    }

    function checkRow(key, checked, title, sub, index) {
      const row = node('button', 'scope-row');
      row.type = 'button';
      row.dataset.name = key;
      row.setAttribute('role', 'checkbox');
      row.setAttribute('aria-checked', String(checked));
      const box = node('span', 'scope-box');
      box.innerHTML = '<svg class="icon"><use href="#i-check"/></svg>';
      const text = node('span', 'scope-name');
      text.append(node('span', '', title), node('span', 'scope-kind', sub));
      row.append(box, text);
      if (index < MAX_NUMBER_KEYS) row.appendChild(node('kbd', 'scope-key', String(index + 1)));
      row.addEventListener('click', () => toggle(key));
      return row;
    }

    function draw() {
      const focusedName = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.name : null;
      panel.textContent = '';
      const head = node('div', 'scope-head');
      head.appendChild(node('b', '', tools.length > 0 ? '這場對話要查哪些地方' : '這場對話要查哪些知識庫'));
      const all = node('button', 'scope-link', '全部都查');
      all.type = 'button';
      all.disabled = entries().length === 0;
      all.addEventListener('click', () => { apply([]); changed(); });
      head.appendChild(all);
      panel.appendChild(head);

      if (options.withLast && last.length > 0) {
        const again = node('button', 'scope-last');
        again.type = 'button';
        again.append(node('span', 'scope-last-label', '上次用的範圍'), node('span', 'scope-last-names', describe(last)));
        again.addEventListener('click', () => { apply(last); changed(); });
        panel.appendChild(again);
      }

      if (choices.length === 0) {
        panel.appendChild(node('p', 'scope-empty', '還沒有可以查的知識庫。到設定頁加入知識庫，並把它的開關打開。'));
      }
      const list = node('div', 'scope-list');
      list.setAttribute('role', 'group');
      let index = 0;
      choices.forEach((choice) => {
        const row = checkRow(choice.name, picked.has(choice.name), choice.title, KIND_TEXT[choice.kind] || choice.kind, index++);
        if (noKb) row.classList.add('is-muted');
        list.appendChild(row);
      });
      if (tools.length > 0) {
        // 外部工具：勾著代表這場對話可以用。知識庫那一組是「勾了才只查勾的」，這一組是「預設全勾」，所以分開標示。
        list.appendChild(node('div', 'scope-group', '外部工具（勾著的這場對話可以用）'));
        tools.forEach((tool) => list.appendChild(checkRow(TOOL_OFF + tool.id, !toolsOff.has(tool.id), tool.title, tool.purpose || '外部工具', index++)));
        const only = checkRow(NO_KB, noKb, '這場對話不查知識庫', '只用外部工具', index++);
        if (!noKb && toolsOn().length === 0) only.setAttribute('aria-disabled', 'true');
        list.appendChild(only);
      }
      panel.appendChild(list);
      panel.appendChild(node('p', 'scope-hint', entries().length === 0
        ? (tools.length > 0 ? '現在是全部都查，外部工具也都可以用。勾選知識庫之後，這場對話只會查勾選的知識庫。' : '現在是全部都查。勾選之後，這場對話只會查勾選的知識庫。')
        : '只影響這場對話；開新對話會回到全部。要長期關掉某個知識庫或外部工具，到設定頁把它的開關關掉。'));
      if (focusedName) {
        const again = panel.querySelector(`.scope-row[data-name="${CSS.escape(focusedName)}"]`);
        if (again) again.focus();
      }
    }

    async function reload() {
      const result = await Deska.call('scope_choices').catch(() => ({ ok: false, choices: [], last: [] }));
      const current = entries();
      choices = result.choices || [];
      tools = result.tools || [];
      last = result.last || [];
      loaded = true;
      // 範圍裡已經不存在（被關掉或移除）的知識庫與外部工具拿掉。
      apply(pending || current);
      pending = null;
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
      get: entries,
      // 設定頁開著的外部工具（{ id, title, purpose }），畫面要把工具代號換成名稱時用。
      tools: () => tools,
      // 清單還沒讀回來時先記著，讀回來再套用（那時才知道有哪些知識庫與外部工具）。
      set(list) { if (loaded) { apply(list); draw(); } else pending = Array.isArray(list) ? list : []; label(); },
      reset() { pending = null; apply([]); if (loaded) draw(); label(); },
      open, isOpen: () => !panel.hidden, reload,
    };
  }

  window.DeskaScope = { create };
})();
