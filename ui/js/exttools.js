/*
 * 設定頁的「外部工具」分頁：使用者自己加入的 MCP 伺服器（例如公司的 Jira 查詢）。
 * 可以貼上文件上的設定讓 Deska 認，或自己填名稱、網址、金鑰。金鑰只送去儲存，畫面拿不回來。
 */
(function () {
  'use strict';
  const el = (id) => document.getElementById(id);

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }

  // 表格目前在編輯哪一個（null 是新增），以及貼上設定帶進來、表格上沒有欄位的值。
  let editing = null;
  let pasted = { suggestedId: '', type: 'http', headers: {} };

  async function busy(button, text, work) {
    if (button.getAttribute('aria-disabled') === 'true') return;
    const original = button.innerHTML;
    button.setAttribute('aria-disabled', 'true');
    button.innerHTML = `<span class="spinner"></span>${text}`;
    try { await work(); } catch (err) { SAM.toast(`操作失敗：${err.message}`, 8000); } finally { button.removeAttribute('aria-disabled'); button.innerHTML = original; }
  }

  function toolList(target, tools) {
    target.textContent = '';
    for (const tool of tools) {
      const row = node('li');
      row.append(node('span', 'mono', tool.name), node('span', 'muted', (tool.description || '（沒有說明）').split('\n')[0].slice(0, 120)));
      target.appendChild(row);
    }
    target.hidden = tools.length === 0;
  }

  function entry() {
    return {
      id: editing ? editing.id : undefined, title: el('ext-title').value, url: el('ext-url').value, token: el('ext-token').value,
      purpose: el('ext-purpose').value, type: editing ? editing.type : pasted.type,
      suggestedId: pasted.suggestedId, headers: pasted.headers,
    };
  }

  function showNotes(notes) {
    el('ext-notes').hidden = notes.length === 0;
    el('ext-notes-text').textContent = notes.join('；');
  }

  function openForm(tool) {
    editing = tool || null;
    pasted = { suggestedId: '', type: 'http', headers: {} };
    el('ext-form').hidden = false;
    el('ext-form-title').textContent = tool ? `修改：${tool.title}` : '加入外部工具';
    el('ext-paste-field').hidden = Boolean(tool);
    el('ext-paste').value = '';
    el('ext-title').value = tool ? tool.title : '';
    el('ext-url').value = tool ? tool.url : '';
    el('ext-token').value = '';
    el('ext-token').placeholder = tool && tool.tokenSet ? '已經存了一把；要換才填' : '';
    el('ext-purpose').value = tool ? tool.purpose : '';
    el('ext-test-status').textContent = '';
    el('ext-test-tools').hidden = true;
    showNotes(tool && tool.otherHeaders.length > 0 ? [`另外會帶這些標頭：${tool.otherHeaders.join('、')}（加入時從貼上的設定帶進來的）`] : []);
    (tool ? el('ext-title') : el('ext-paste')).focus();
    el('ext-form').scrollIntoView({ block: 'nearest' });
  }

  function closeForm() {
    el('ext-form').hidden = true;
    editing = null;
  }

  function render(tools) {
    const list = el('ext-list');
    list.textContent = '';
    el('ext-empty').hidden = tools.length > 0;
    el('ext-count').textContent = tools.length > 0 ? `已啟用 ${tools.filter((tool) => tool.enabled).length} 個，共 ${tools.length} 個` : '';
    for (const tool of tools) {
      const item = node('li', 'kb-item');
      const toggle = node('label', 'switch');
      const input = node('input');
      input.type = 'checkbox';
      input.checked = tool.enabled;
      input.setAttribute('aria-label', `掛上 ${tool.title}`);
      toggle.append(input, node('span', 'track'));

      const main = node('div', 'kb-main');
      const head = node('div', 'row');
      head.append(node('b', '', tool.title), node('span', 'tag mono', tool.id), node('span', 'status ' + (tool.enabled ? 'ok' : ''), tool.enabled ? '使用中' : '未啟用'));
      if (!tool.tokenSet) head.appendChild(node('span', 'tag', '沒有金鑰'));
      main.append(head, node('span', 'kb-path mono', tool.url));
      if (tool.purpose) main.appendChild(node('span', 'hint', `用途：${tool.purpose}`));
      const status = node('span', 'hint');
      status.setAttribute('role', 'status');
      const found = node('ul', 'ext-tools');
      found.hidden = true;
      main.append(status, found);

      const actions = node('div', 'kb-actions');
      const test = node('button', 'btn btn-secondary btn-sm', '測試連線');
      test.type = 'button';
      test.addEventListener('click', () => busy(test, '連線中…', async () => {
        const result = await Deska.call('ext_test', { id: tool.id, title: tool.title, url: tool.url, type: tool.type, purpose: tool.purpose, token: '' });
        status.textContent = result.message;
        toolList(found, result.tools || []);
      }));
      const edit = node('button', 'btn btn-ghost btn-sm', '修改');
      edit.type = 'button';
      edit.addEventListener('click', () => openForm(tool));
      // 移除要按兩次：第一次只是問，免得誤按。
      const remove = node('button', 'btn btn-ghost btn-sm', '移除');
      remove.type = 'button';
      let armed = null;
      remove.addEventListener('click', async () => {
        if (!armed) {
          remove.textContent = '確定移除？';
          remove.classList.add('btn-danger');
          armed = setTimeout(() => { armed = null; remove.textContent = '移除'; remove.classList.remove('btn-danger'); }, 4000);
          return;
        }
        clearTimeout(armed);
        const outcome = await Deska.call('ext_remove', tool.id);
        SAM.toast(outcome.ok ? `已移除 ${tool.title}，存著的金鑰也一起刪掉了` : outcome.message, outcome.ok ? 4000 : 10000);
        if (editing && editing.id === tool.id) closeForm();
        refresh();
      });
      actions.append(test, edit, remove);

      input.addEventListener('change', async () => {
        input.disabled = true;
        const outcome = await Deska.call('ext_toggle', tool.id, input.checked);
        SAM.toast(outcome.ok ? (input.checked ? `已掛上 ${tool.title}，幾秒後生效` : `已停用 ${tool.title}`) : outcome.message, outcome.ok ? 3600 : 10000);
        refresh();
      });
      item.append(toggle, main, actions);
      list.appendChild(item);
    }
  }

  async function refresh() {
    const result = await Deska.call('ext_list');
    if (!result.ok) { SAM.toast(result.message, 9000); return; }
    render(result.tools);
  }

  el('ext-add-open').addEventListener('click', () => openForm(null));
  el('ext-form-close').addEventListener('click', closeForm);

  el('ext-parse').addEventListener('click', async () => {
    const result = await Deska.call('ext_parse', el('ext-paste').value);
    if (!result.ok) { showNotes([result.message]); return; }
    const draft = result.drafts[0];
    pasted = { suggestedId: draft.suggestedId, type: draft.type, headers: draft.headers || {} };
    el('ext-title').value = draft.title;
    el('ext-url').value = draft.url;
    el('ext-token').value = draft.token || '';
    const notes = [...draft.notes];
    if (result.drafts.length > 1) notes.push(`這段設定裡有 ${result.drafts.length} 個伺服器，先帶入第一個（${draft.title}）。其餘的請一個一個貼`);
    const extra = Object.keys(pasted.headers);
    if (extra.length > 0) notes.push(`另外會帶這些標頭：${extra.join('、')}`);
    showNotes(notes);
    (draft.token ? el('ext-test') : el('ext-token')).focus();
  });

  el('ext-test').addEventListener('click', () => busy(el('ext-test'), '連線中…', async () => {
    el('ext-test-status').textContent = '';
    const result = await Deska.call('ext_test', entry());
    el('ext-test-status').textContent = result.message;
    toolList(el('ext-test-tools'), result.tools || []);
  }));

  el('ext-save').addEventListener('click', () => busy(el('ext-save'), '儲存中…', async () => {
    const result = await Deska.call('ext_save', entry());
    if (!result.ok) { el('ext-test-status').textContent = result.message; return; }
    SAM.toast(`已儲存 ${result.tool.title}。問答服務正在背景重新啟動，幾秒後就可以用`, 6000);
    closeForm();
    render(result.tools);
  }));

  Deska.ready.then(refresh).catch((err) => SAM.toast(`讀取外部工具失敗：${err.message}`, 10000));
})();
