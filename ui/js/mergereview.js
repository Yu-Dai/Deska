// 合併共享位置的變更：確認之前的檢視與逐項調整。
// 每個兩邊都動過的項目一列：AI 怎麼處理的、三份內容（合併後、我的、對方的），以及四個動作：
// 照指示重新合併、整個用我的、整個用對方的、手動修改後重新檢查。什麼都不按就是同意。
(function () {
  'use strict';

  const HOW = { merged: ['ok', '已合併成一頁'], mine: ['info', '用我的版本'], theirs: ['info', '用對方的版本'] };
  const WHAT = { modified: '改過', added: '新增', deleted: '刪除' };
  const VERSIONS = [['merged', '合併後'], ['mine', '我的'], ['theirs', '對方的']];
  // 畫面每次更新都會重畫：記住哪些項目展開著、看的是哪一份、打到一半的指示。
  const opened = new Map();   // 工作 + 項目 → 目前看的版本
  const drafts = new Map();   // 工作 + 項目 → 重新合併的指示（null 表示輸入框沒開）
  const edited = new Set();   // 工作 + 項目：已經開過檔案，等使用者按重新檢查

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }
  function button(className, text, onClick) {
    const created = node('button', className, text);
    created.type = 'button';
    created.addEventListener('click', onClick);
    return created;
  }

  function summary(job) {
    const info = job.merge_info || {};
    const parts = [`對方 ${info.theirs} 筆變更、你 ${info.mine} 筆變更`, `${info.adopted} 個檔案只有對方改過，直接採用`];
    parts.push(job.merge_items.length ? `${job.merge_items.length} 個項目兩邊都動過` : '兩邊沒有改到同一個檔案');
    return parts.join('；') + '。';
  }

  function render(job, rerender) {
    const box = node('div', 'merge-review');
    box.appendChild(node('p', '', summary(job)));
    const adopted = (job.merge_info && job.merge_info.adoptedPages) || [];
    if (adopted.length > 0) {
      const fold = node('details', 'name-list');
      fold.appendChild(node('summary', '', `直接採用對方版本的頁面：${adopted.length} 頁`));
      fold.appendChild(node('p', 'item-note mono', adopted.join('、')));
      box.appendChild(fold);
    }
    if (job.merge_items.length === 0) return box;

    const adjustable = job.state === 'ready';
    const list = node('ul', 'merge-items');
    for (const item of job.merge_items) {
      const name = item.id || item.path;
      const key = `${job.id}\n${item.path}`;
      const row = node('li', 'merge-item');
      const head = node('div', 'row');
      head.appendChild(node('span', 'mono', name));
      const [tone, label] = HOW[item.how] || ['info', '處理中'];
      head.appendChild(node('span', 'status ' + tone, label));
      row.appendChild(head);
      const who = item.theirsBy ? `對方：${item.theirsBy}${item.theirsDate ? `，${item.theirsDate}` : ''}` : '';
      row.appendChild(node('span', 'item-note', [`我${WHAT[item.mine]}、對方${WHAT[item.theirs]}`, who].filter(Boolean).join('；')));
      if (item.note) row.appendChild(node('p', 'merge-note', item.note));
      if (item.redoError) {
        const alert = node('div', 'alert warn');
        alert.innerHTML = '<svg class="icon"><use href="#i-alert"/></svg>';
        alert.appendChild(node('div', '', `上一次重新合併沒有成功，維持原本的結果：${item.redoError}`));
        row.appendChild(alert);
      }
      if (!adjustable) { list.appendChild(row); continue; }

      const call = async (action, text) => {
        const result = await Deska.call('merge_adjust', job.id, name, action, text || '');
        if (result.message) SAM.toast(result.message, result.ok ? 5000 : 14000);
        if (result.ok && action === 'open') edited.add(key);
        if (result.ok && action !== 'open') { edited.delete(key); drafts.delete(key); }
        if (result.state) rerender(result.state);
      };

      // 三份內容：預設收起，展開才向殼層要。
      const view = node('div', 'merge-view');
      const tabs = node('div', 'row');
      const content = node('pre', 'log merge-text');
      content.hidden = true;
      const show = async (which) => {
        if (opened.get(key) === which) { opened.delete(key); content.hidden = true; paint(); return; }
        opened.set(key, which);
        paint();
        content.hidden = false;
        content.textContent = '讀取中…';
        const got = await Deska.call('merge_versions', job.id, name);
        if (opened.get(key) !== which) return;
        content.textContent = !got.ok ? got.message : got[which] === null ? '（這個版本沒有這個檔案：那一邊把它刪掉了）' : got[which];
      };
      const tabButtons = VERSIONS.map(([which, label]) => [which, button('btn btn-ghost btn-sm', `看${label}`, () => show(which))]);
      function paint() { for (const [which, tab] of tabButtons) tab.setAttribute('aria-pressed', String(opened.get(key) === which)); }
      for (const [, tab] of tabButtons) tabs.appendChild(tab);
      view.append(tabs, content);
      row.appendChild(view);
      if (opened.has(key)) { const which = opened.get(key); opened.delete(key); show(which); }

      const actions = node('div', 'row');
      // 其中一邊刪掉的頁面沒有兩份內容可以合併，只能選一邊或手動改。
      if (item.kind === 'page' && item.mine !== 'deleted' && item.theirs !== 'deleted') {
        actions.appendChild(button('btn btn-secondary btn-sm', '重新合併', () => { drafts.set(key, drafts.get(key) ?? ''); rerender(); }));
      }
      actions.appendChild(button('btn btn-secondary btn-sm', '用我的', () => call('mine')));
      actions.appendChild(button('btn btn-secondary btn-sm', '用對方的', () => call('theirs')));
      actions.appendChild(button('btn btn-secondary btn-sm', '手動修改', () => call('open')));
      if (edited.has(key)) actions.appendChild(button('btn btn-primary btn-sm', '重新檢查', () => call('recheck')));
      row.appendChild(actions);

      if (drafts.has(key)) {
        // 重新合併：給 AI 一句指示，例如「時序以對方的為準」。
        const field = node('div', 'field');
        const label = node('label', 'label', '要怎麼合併？給 AI 一句指示');
        const input = node('input', 'input');
        input.id = `merge-prompt-${job.id}-${list.childNodes.length}`;
        label.htmlFor = input.id;
        input.placeholder = '例如：時序以對方的為準，腳位表保留我的';
        input.value = drafts.get(key) || '';
        input.addEventListener('input', () => drafts.set(key, input.value));
        const send = () => { if (input.value.trim()) call('again', input.value); else SAM.toast('請先寫下要怎麼合併', 5000); };
        input.addEventListener('keydown', (event) => { if (event.key === 'Enter') send(); });
        const line = node('div', 'row');
        line.append(input, button('btn btn-primary btn-sm', '送出', send), button('btn btn-ghost btn-sm', '取消', () => { drafts.delete(key); rerender(); }));
        field.append(label, line);
        row.appendChild(field);
      }
      list.appendChild(row);
    }
    box.appendChild(list);
    return box;
  }

  window.DeskaMergeReview = { render };
})();
