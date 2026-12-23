/*
 * 設定頁的「Skill」分頁：教 AI 做某一類工作的說明（標準的 SKILL.md 資料夾）。
 * Deska 隨附幾個；使用者自己的放進資料夾就會出現在這裡。開關決定要不要交給 AI。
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

  function render(result) {
    const skills = result.skills || [];
    const list = el('skill-list');
    list.textContent = '';
    el('skill-folder').textContent = result.folder || '';
    el('skill-count').textContent = `已啟用 ${skills.filter((skill) => skill.enabled).length} 個，共 ${skills.length} 個`;
    for (const skill of skills) {
      const item = node('li', 'kb-item');
      const toggle = node('label', 'switch');
      const input = node('input');
      input.type = 'checkbox';
      input.checked = skill.enabled;
      input.setAttribute('aria-label', `啟用 ${skill.name}`);
      toggle.append(input, node('span', 'track'));
      input.addEventListener('change', async () => {
        const outcome = await Deska.call('skill_toggle', skill.name, input.checked).catch((err) => ({ ok: false, message: err.message }));
        if (!outcome.ok) { SAM.toast(outcome.message || '切換失敗', 8000); refresh(); return; }
        render(outcome);
      });

      const main = node('div', 'kb-main');
      const head = node('div', 'row');
      head.append(node('b', 'mono', `/${skill.name}`), node('span', 'tag', skill.source === 'bundled' ? 'Deska 隨附' : '自己加的'),
        node('span', 'status ' + (skill.enabled ? 'ok' : ''), skill.enabled ? '使用中' : '未啟用'));
      if (skill.needsScripts) head.appendChild(node('span', 'tag skill-warn', '需要執行腳本，Deska 不支援'));
      main.append(head, node('span', 'hint', skill.description || '（這個 skill 沒有寫描述，AI 不會知道什麼時候該用它）'));
      item.append(toggle, main);
      list.appendChild(item);
    }
  }

  async function refresh() {
    const result = await Deska.call('skill_list').catch((err) => ({ ok: false, message: err.message, skills: [] }));
    if (!result.ok) SAM.toast(result.message || '讀不到 skill 清單', 8000);
    render(result);
  }

  el('skill-refresh').addEventListener('click', async () => {
    const result = await Deska.call('skill_refresh').catch((err) => ({ ok: false, message: err.message, skills: [] }));
    render(result);
    SAM.toast(result.ok ? '已重新整理，幾秒後生效' : (result.message || '重新整理失敗'), result.ok ? 4000 : 8000);
  });
  el('skill-open').addEventListener('click', async () => {
    const result = await Deska.call('skill_open_folder').catch((err) => ({ ok: false, message: err.message }));
    if (!result.ok && result.message) SAM.toast(result.message, 9000);
  });

  Deska.ready.then(refresh);
})();
