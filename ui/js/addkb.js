/* 「加入我的知識庫」視窗：選檔案、選知識庫、選轉檔方式，以及入庫的進度與合併確認。 */
(function () {
  'use strict';
  const el = (id) => document.getElementById(id);
  const KIND_TEXT = { text: ['', '文字檔'], convert: ['info', '需要轉檔'], skip: ['warn', '不會加入'] };
  const JOB_STATUS = {
    queued: ['', '排隊中'], converting: ['info', '轉檔中'], working: ['info', '整理中'], ready: ['ok', '等你確認'],
    merged: ['ok', '已合併'], discarded: ['', '已捨棄'], failed: ['bad', '沒有完成'],
  };
  let selectedTarget = null;
  let selectedMode = null;
  const openLogs = new Set();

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

  // ---- 檔案清單 ----

  function renderItems(state) {
    const list = el('items');
    list.textContent = '';
    for (const item of state.items) {
      const row = node('li');
      const [tone, label] = KIND_TEXT[item.kind] || KIND_TEXT.skip;
      const main = node('div', 'item-main');
      main.appendChild(node('span', 'item-name mono', item.name));
      if (item.reason) main.appendChild(node('span', 'item-note', item.reason));
      row.append(main, node('span', 'status ' + tone, label));
      // 只有使用者直接選的項目可以個別移除；資料夾展開出來的檔案要移除整個資料夾。
      if (state.paths.includes(item.path)) {
        const remove = button('btn btn-ghost btn-icon btn-sm', '', async () => render(await Deska.call('add_remove_path', item.path)));
        remove.setAttribute('aria-label', `移除 ${item.name}`);
        remove.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
        row.appendChild(remove);
      }
      list.appendChild(row);
    }
    if (state.truncated) list.appendChild(node('li', 'item-note', '檔案太多，只列出前 200 個。請分批加入。'));
    el('items-empty').hidden = state.paths.length > 0;
  }

  // ---- 知識庫 ----

  function renderTargets(state) {
    const box = el('targets');
    box.textContent = '';
    if (state.targetsError) { box.appendChild(node('p', 'muted', state.targetsError)); return; }
    if (state.targets.length === 0) { box.appendChild(node('p', 'muted', '還沒有加入任何知識庫。請先到設定頁的「知識庫」加入本機知識庫。')); return; }
    const writable = state.targets.filter((target) => target.writable);
    if (!writable.some((target) => target.target === selectedTarget)) selectedTarget = writable.length === 1 ? writable[0].target : null;
    state.targets.forEach((target, index) => {
      const label = node('label', 'radio choice' + (target.writable ? '' : ' is-disabled'));
      const input = node('input');
      input.type = 'radio';
      input.name = 'target';
      input.id = `target-${index}`;
      input.disabled = !target.writable;
      input.checked = target.target === selectedTarget;
      input.addEventListener('change', () => { selectedTarget = target.target; });
      const text = node('span', 'choice-text');
      text.append(node('b', '', target.title), node('small', 'mono', target.target));
      if (!target.writable) text.appendChild(node('small', '', `不能選：${target.reason}`));
      label.append(input, node('span', 'box'), text);
      box.appendChild(label);
    });
  }

  // ---- 轉檔方式 ----

  function renderMode(state) {
    el('mode-panel').hidden = !state.needsConversion;
    const precise = el('mode-precise');
    precise.disabled = !state.precise.available;
    el('mode-precise-label').classList.toggle('is-disabled', !state.precise.available);
    if (!state.precise.available) {
      el('mode-precise-note').textContent = `目前不能用：${state.precise.reason}。`;
      if (selectedMode === 'precise') selectedMode = null;
    }
    el('mode-fast').checked = selectedMode === 'fast';
    precise.checked = selectedMode === 'precise';
    el('converter-alert').hidden = state.converter.available || !state.needsConversion;
    el('converter-alert-text').textContent = state.converter.reason || '';
  }

  // ---- 入庫工作 ----

  function renderJobs(state) {
    const box = el('jobs');
    box.textContent = '';
    for (const job of state.jobs.slice().reverse()) {
      const panel = node('div', 'panel');
      const head = node('div', 'panel-head');
      const [tone, label] = JOB_STATUS[job.state] || JOB_STATUS.queued;
      head.append(node('h3', '', `加入「${job.kb_title}」`), node('span', 'status ' + tone, label));
      const body = node('div', 'panel-body job');
      const working = ['queued', 'converting', 'working'].includes(job.state);
      const step = node('div', 'row');
      if (working) step.appendChild(node('span', 'spinner'));
      step.appendChild(node('span', working ? '' : 'muted', job.error || job.step));
      body.appendChild(step);

      if (job.sources.length > 0) {
        const sources = node('ul', 'job-sources');
        for (const source of job.sources) {
          const row = node('li');
          const line = node('div', 'row');
          line.append(node('span', 'mono', source.name), node('span', 'status ' + (source.ok ? 'ok' : (source.error ? 'bad' : 'info')), source.ok ? '已整理' : (source.error ? '沒有成功' : '處理中')));
          row.appendChild(line);
          const pages = [].concat(source.pages_added.map((page) => `新增 ${page}`), source.pages_modified.map((page) => `修改 ${page}`));
          if (pages.length > 0) row.appendChild(node('span', 'item-note mono', pages.join('、')));
          if (source.error) row.appendChild(node('span', 'item-note', source.error));
          sources.appendChild(row);
        }
        body.appendChild(sources);
      }

      const details = [].concat(job.messages, job.sources.flatMap((source) => [
        source.author_report ? `[作者回報 ${source.name}]\n${source.author_report}` : '',
        source.checker_report ? `[檢查者回報 ${source.name}]\n${source.checker_report}` : '',
      ])).filter(Boolean);
      if (details.length > 0) {
        const log = node('pre', 'log', details.join('\n'));
        log.hidden = !openLogs.has(job.id);
        const toggle = button('toggle', log.hidden ? '顯示轉檔訊息與回報' : '隱藏轉檔訊息與回報', () => {
          log.hidden = !log.hidden;
          if (log.hidden) openLogs.delete(job.id); else openLogs.add(job.id);
          toggle.textContent = log.hidden ? '顯示轉檔訊息與回報' : '隱藏轉檔訊息與回報';
        });
        body.append(toggle, log);
      }

      const act = (action) => async () => {
        const result = await Deska.call('ingest_action', action, job.id);
        if (result.message) SAM.toast(result.message, result.ok ? 5000 : 12000);
        render(result.state);
      };
      const actions = node('div', 'row');
      if (job.state === 'ready') {
        body.appendChild(node('p', 'muted', '合併後這些頁面才會出現在問答裡。合併不會中斷進行中的問答。'));
        actions.append(button('btn btn-secondary', '合併到知識庫', act('merge')), button('btn btn-danger', '捨棄這次入庫', act('discard')));
      } else if (job.state === 'failed') {
        actions.appendChild(button('btn btn-secondary btn-sm', '知道了，移除這筆', act('dismiss')));
      } else if (['merged', 'discarded'].includes(job.state)) {
        actions.appendChild(button('btn btn-ghost btn-sm', '從清單移除', act('dismiss')));
      }
      if (actions.childNodes.length > 0) body.appendChild(actions);
      panel.append(head, body);
      box.appendChild(panel);
    }
  }

  function render(state) {
    renderItems(state);
    renderTargets(state);
    renderMode(state);
    renderJobs(state);
    el('form').hidden = state.paths.length === 0;
    el('form').dataset.needsConversion = String(state.needsConversion);
  }

  function fail(message) {
    el('submit-alert').hidden = !message;
    el('submit-alert-text').textContent = message || '';
  }

  el('mode-fast').addEventListener('change', () => { selectedMode = 'fast'; });
  el('mode-precise').addEventListener('change', () => { selectedMode = 'precise'; });
  el('pick-files').addEventListener('click', async () => render(await Deska.call('add_pick', false)));
  el('pick-folder').addEventListener('click', async () => render(await Deska.call('add_pick', true)));
  el('clear').addEventListener('click', async () => { fail(''); render(await Deska.call('add_clear')); });
  el('submit').addEventListener('click', async () => {
    const needsConversion = el('form').dataset.needsConversion === 'true';
    if (!selectedTarget) { fail('請先選擇要加入哪個知識庫。'); return; }
    // 轉檔方式一定要由使用者自己選，不替使用者決定。
    if (needsConversion && !selectedMode) { fail('清單裡有需要轉檔的檔案，請先選擇轉檔方式：快速或精準。'); return; }
    const button = el('submit');
    if (button.getAttribute('aria-disabled') === 'true') return;
    button.setAttribute('aria-disabled', 'true');
    try {
      const result = await Deska.call('add_submit', selectedTarget, selectedMode || 'fast');
      if (!result.ok) { fail(result.error); return; }
      fail('');
      selectedMode = null;
      render(result.state);
      SAM.toast('已開始在背景加入，可以關閉這個視窗。完成後會再開啟請你確認。', 7000);
    } finally {
      button.removeAttribute('aria-disabled');
    }
  });

  Deska.on('add-state', render);
  Deska.ready.then(() => Deska.call('add_state')).then(render).catch((err) => fail(`讀取狀態失敗：${err.message}`));
})();
