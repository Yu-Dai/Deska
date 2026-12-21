// 「查看來源」面板：一個知識庫裡入庫過哪些原始檔（已經合併的）。設定頁與「加入我的知識庫」視窗共用。
(function () {
  'use strict';
  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  let backdrop = null;
  let lastFocus = null;

  function close() {
    if (!backdrop) return;
    backdrop.classList.remove('is-open');
    if (lastFocus) lastFocus.focus();
  }

  function build() {
    backdrop = node('div', 'dialog-backdrop sources-dialog');
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');
    backdrop.setAttribute('aria-labelledby', 'sources-title');
    const dialog = node('div', 'dialog');
    dialog.style.setProperty('--dialog-w', '680px');
    const head = node('div', 'dialog-head');
    const title = node('h3', '', '');
    title.id = 'sources-title';
    const shut = node('button', 'btn btn-ghost btn-icon btn-sm');
    shut.type = 'button';
    shut.setAttribute('aria-label', '關閉');
    shut.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
    shut.addEventListener('click', close);
    head.append(title, shut);
    const body = node('div', 'dialog-body stack');
    dialog.append(head, body);
    backdrop.appendChild(dialog);
    backdrop.addEventListener('click', (event) => { if (event.target === backdrop) close(); });
    document.body.appendChild(backdrop);
    return { title, body };
  }

  function folderOf(path) {
    const cut = path.lastIndexOf('/');
    return cut < 0 ? '' : path.slice(0, cut);
  }

  function render(body, data) {
    body.textContent = '';
    if (!data.ok) { body.appendChild(node('p', 'muted', data.error)); return; }
    if (data.count === 0) { body.appendChild(node('p', 'muted', '這個知識庫還沒有入庫任何來源。')); return; }
    body.appendChild(node('p', 'muted', `共 ${data.count} 份來源，整理成 ${data.pages} 頁${data.last ? `，最後更新 ${data.last}` : ''}。這裡只列已經合併進知識庫的。`));
    const filter = node('input', 'input');
    filter.type = 'search';
    filter.placeholder = '輸入檔名或資料夾篩選';
    filter.setAttribute('aria-label', '篩選來源');
    body.appendChild(filter);
    const list = node('div', 'sources-list');
    body.appendChild(list);

    function draw() {
      const words = filter.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      const shown = data.sources.filter((source) => words.every((word) => (source.path + ' ' + source.origin).toLowerCase().includes(word)));
      list.textContent = '';
      if (shown.length === 0) { list.appendChild(node('p', 'muted', '沒有符合的來源。')); return; }
      const groups = new Map();
      for (const source of shown) {
        const folder = folderOf(source.path);
        if (!groups.has(folder)) groups.set(folder, []);
        groups.get(folder).push(source);
      }
      for (const [folder, sources] of groups) {
        const group = node('details', 'sources-group');
        group.open = true;
        const summary = node('summary');
        summary.append(node('span', 'mono', folder || '（沒有資料夾）'), node('span', 'muted num', `${sources.length} 份`));
        group.appendChild(summary);
        for (const source of sources) {
          const row = node('details', 'sources-row');
          const line = node('summary');
          const name = node('span', 'sources-name mono', source.path.slice(folder ? folder.length + 1 : 0));
          const meta = node('span', 'sources-meta');
          if (source.times > 1) meta.appendChild(node('span', 'status info', `更新過 ${source.times - 1} 次`));
          meta.append(node('span', 'muted num', `${source.pages.length} 頁`), node('span', 'muted num mono', source.date));
          if (data.removable) {
            const busy = (data.removing || []).includes(source.path);
            const trash = node('button', 'btn btn-ghost btn-icon btn-sm sources-trash');
            trash.type = 'button';
            trash.disabled = busy;
            trash.title = busy ? '正在移除中，進度在「整理進度」視窗' : '把這份來源和它整理出的內容從知識庫移除';
            trash.setAttribute('aria-label', `移除 ${source.path}`);
            // 圖示直接畫在這裡：設定頁與加入視窗的圖示表裡沒有垃圾桶。
            trash.innerHTML = '<svg class="icon" viewBox="0 0 16 16"><path d="M2.5 4.2h11M6.2 4.2V2.6h3.6v1.6M4 4.2l.6 9.2h6.8l.6-9.2M6.6 6.8v4M9.4 6.8v4"/></svg>';
            // 按鈕在可展開的那一行裡：不要連帶把這一列展開或收合。
            trash.addEventListener('click', (event) => { event.preventDefault(); event.stopPropagation(); confirmRemove(body, data, source); });
            meta.appendChild(trash);
          }
          line.append(name, meta);
          row.appendChild(line);
          const detail = node('div', 'sources-detail');
          if (source.origin) detail.appendChild(node('span', 'item-note mono', `原始檔：${source.origin}`));
          if (source.pages.length === 0) detail.appendChild(node('span', 'item-note', '目前沒有頁面引用這份來源。'));
          const pages = node('div', 'sources-pages');
          for (const page of source.pages) {
            const link = node('button', 'btn btn-ghost btn-sm mono', page);
            link.type = 'button';
            link.addEventListener('click', async () => {
              const result = await Deska.call('open_link', { href: `wiki/${page}.md`, kb: data.kb });
              if (result && !result.ok && result.message) SAM.toast(result.message, 8000);
            });
            pages.appendChild(link);
          }
          detail.appendChild(pages);
          row.appendChild(detail);
          group.appendChild(row);
        }
        list.appendChild(group);
      }
    }
    filter.addEventListener('input', draw);
    draw();
    filter.focus();
  }

  function pageList(label, pages) {
    const box = node('details', 'name-list');
    box.appendChild(node('summary', '', `${label}：${pages.length} 頁`));
    box.appendChild(node('p', 'item-note mono', pages.join('、')));
    return box;
  }

  /** 移除一份來源的確認畫面：先給影響範圍，輸入檔名才能移除。取代清單顯示在同一個面板裡。 */
  async function confirmRemove(body, data, source) {
    body.textContent = '';
    body.appendChild(node('p', 'muted', '讀取中…'));
    const info = await Deska.call('source_remove_info', data.target, source.path);
    const back = () => render(body, data);
    body.textContent = '';
    if (!info.ok) {
      body.appendChild(node('p', 'muted', info.message));
      const only = node('button', 'btn btn-secondary', '回到來源清單');
      only.type = 'button';
      only.addEventListener('click', back);
      body.appendChild(only);
      return;
    }
    body.appendChild(node('h4', '', '把這份來源從知識庫移除？'));
    body.appendChild(node('p', 'mono', source.path));
    const alert = node('div', 'alert bad');
    alert.innerHTML = '<svg class="icon"><use href="#i-alert"/></svg>';
    const text = node('div');
    text.appendChild(node('div', '', `會刪除 ${info.sole.length} 頁（只來自這份來源），修改 ${info.shared.length} 頁（還引用了其他來源，只拿掉出自這份來源的內容）。知識庫裡的這份來源檔也會移除。`));
    text.appendChild(node('div', '', '你電腦上的原始檔不會動；之後想放回來，重新加入這個檔案就可以。'));
    alert.appendChild(text);
    body.appendChild(alert);
    if (info.sole.length) body.appendChild(pageList('會刪除', info.sole));
    if (info.shared.length) body.appendChild(pageList('會修改', info.shared));
    body.appendChild(node('p', 'muted', info.shared.length
      ? '修改頁面由模型進行，進度會顯示在「整理進度」視窗。整理好之後會先問你要不要合併，合併前知識庫不會變動。'
      : '這次不需要模型，整理好之後會直接合併進知識庫。'));
    const field = node('div', 'field');
    const label = node('label', 'label', '為了避免誤操作，請輸入這個檔名：');
    label.appendChild(node('span', 'mono', info.confirm));
    const input = node('input', 'input mono');
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.id = 'remove-confirm';
    label.htmlFor = input.id;
    field.append(label, input);
    body.appendChild(field);
    const problem = node('p', 'sources-problem');
    problem.hidden = true;
    body.appendChild(problem);
    const foot = node('div', 'row sources-actions');
    const cancel = node('button', 'btn btn-secondary', '保留這份來源');
    cancel.type = 'button';
    cancel.addEventListener('click', back);
    const submit = node('button', 'btn btn-danger', '移除');
    submit.type = 'button';
    submit.disabled = true;
    input.addEventListener('input', () => { submit.disabled = input.value.trim() !== info.confirm; });
    input.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !submit.disabled) submit.click(); });
    submit.addEventListener('click', async () => {
      submit.disabled = true;
      const result = await Deska.call('source_remove', data.target, source.path, input.value);
      if (!result.ok) {
        problem.textContent = result.message;
        problem.hidden = false;
        submit.disabled = input.value.trim() !== info.confirm;
        return;
      }
      close();
      SAM.toast(result.message, 6000);
    });
    foot.append(cancel, submit);
    body.appendChild(foot);
    input.focus();
  }

  let parts = null;
  // method：預設看自己掛載的知識庫；團隊目錄裡還沒掛載的用 'team_sources'。
  async function open(target, title, method) {
    if (!parts) parts = build();
    lastFocus = document.activeElement;
    parts.title.textContent = `「${title}」入庫過的來源`;
    parts.body.textContent = '';
    parts.body.appendChild(node('p', 'muted', '讀取中…'));
    backdrop.classList.add('is-open');
    render(parts.body, await Deska.call(method || 'kb_sources', target));
  }

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && backdrop && backdrop.classList.contains('is-open')) { event.stopPropagation(); close(); }
  }, true);

  /** 列表上那一行小字。沒有資料時回傳空字串。 */
  function summaryText(info) {
    if (!info) return '';
    if (info.count === 0) return '還沒有入庫任何來源';
    return `${info.count} 份來源・${info.pages} 頁${info.last ? `・最後更新 ${info.last}` : ''}`;
  }

  window.DeskaSources = { open, summaryText };
})();
