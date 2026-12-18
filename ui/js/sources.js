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

  let parts = null;
  async function open(target, title) {
    if (!parts) parts = build();
    lastFocus = document.activeElement;
    parts.title.textContent = `「${title}」入庫過的來源`;
    parts.body.textContent = '';
    parts.body.appendChild(node('p', 'muted', '讀取中…'));
    backdrop.classList.add('is-open');
    render(parts.body, await Deska.call('kb_sources', target));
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
