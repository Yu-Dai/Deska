/* 「加入我的知識庫」視窗：選檔案、選知識庫、選轉檔方式，以及入庫的進度與合併確認。 */
(function () {
  'use strict';
  const el = (id) => document.getElementById(id);
  const KIND_TEXT = { text: ['', '文字檔'], convert: ['info', '需要轉檔'], asset: ['', '圖片'], skip: ['warn', '不會加入'] };
  const JOB_STATUS = {
    queued: ['', '排隊中'], converting: ['info', '轉檔中'], working: ['info', '進行中'], stopped: ['warn', '已停止'], ready: ['ok', '等你確認'],
    merged: ['ok', '已合併'], discarded: ['', '已放棄'], failed: ['bad', '沒有完成'], unchanged: ['', '沒有變更'],
  };
  let selectedTarget = null;
  // 轉檔方式預設快速；需要模型描述圖片時再改選精準。
  const DEFAULT_MODE = 'fast';
  // 沒有變、或已經不存在的來源，展開時最多列出幾份。
  const LISTED_NAMES = 30;
  let selectedMode = DEFAULT_MODE;
  let selectedParallel = null;   // 精準方式同時看幾張圖。null：還沒選，用上次記住的
  // 整包一起看：null 表示使用者還沒選，照程式的建議。
  let selectedBundle = null;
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
  // 上面只列使用者自己選的項目（檔案或資料夾）；資料夾展開後可能有上百個檔案，預設收起，只給統計。

  let itemsOpen = false;

  function renderItems(state) {
    const picked = el('picked');
    picked.textContent = '';
    for (const path of state.paths) {
      const inside = state.items.filter((item) => item.path === path || item.path.startsWith(path + '\\') || item.path.startsWith(path + '/'));
      const isFolder = !(inside.length === 1 && inside[0].path === path);
      const row = node('li');
      const main = node('div', 'item-main');
      main.appendChild(node('span', 'item-name mono', path));
const before = inside.filter(addedBefore).length;
      if (isFolder) main.appendChild(node('span', 'item-note', `資料夾，裡面有 ${inside.length} 個檔案` + (before ? `，其中 ${before} 份之前加入過（沒有變的會跳過）` : '')));
      else if (inside[0] && inside[0].reason) main.appendChild(node('span', 'item-note', inside[0].reason));
      row.appendChild(main);
if (!isFolder && before) row.appendChild(node('span', 'status info', '之前加入過'));
      if (!isFolder && inside[0]) { const [tone, label] = KIND_TEXT[inside[0].kind] || KIND_TEXT.skip; row.appendChild(node('span', 'status ' + tone, label)); }
      const remove = button('btn btn-ghost btn-icon btn-sm', '', async () => render(await Deska.call('add_remove_path', path)));
      remove.setAttribute('aria-label', `移除 ${path}`);
      remove.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
      row.appendChild(remove);
      picked.appendChild(row);
    }

    const count = (kind) => state.items.filter((item) => item.kind === kind).length;
    const parts = [['text', '文字檔'], ['convert', '需要轉檔'], ['asset', '圖片'], ['skip', '不會加入']]
      .filter(([kind]) => count(kind) > 0).map(([kind, label]) => `${label} ${count(kind)}`);
    el('items-summary').hidden = state.items.length === 0;
    el('items-count').textContent = `共 ${state.items.length} 個檔案：${parts.join('、')}` + (state.truncated ? '（檔案太多，只處理前 200 個，請分批加入）' : '');

    const list = el('items');
    list.textContent = '';
    for (const item of state.items) {
      const row = node('li');
      const [tone, label] = KIND_TEXT[item.kind] || KIND_TEXT.skip;
      const main = node('div', 'item-main');
      main.appendChild(node('span', 'item-name mono', item.rel || item.name));
      if (item.reason) main.appendChild(node('span', 'item-note', item.reason));
      row.appendChild(main);
      if (addedBefore(item)) row.appendChild(node('span', 'status info', '之前加入過'));
      row.appendChild(node('span', 'status ' + tone, label));
      list.appendChild(row);
    }
    list.hidden = !itemsOpen || state.items.length === 0;
    el('items-toggle').textContent = itemsOpen ? '收起檔案清單' : '顯示檔案清單';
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
      input.addEventListener('change', () => { selectedTarget = target.target; loadKnown(state); loadVersions(state); renderDuplicates(); });
      const text = node('span', 'choice-text');
      text.append(node('b', '', target.title), node('small', 'mono', target.target));
      if (!target.writable) text.appendChild(node('small', '', `不能選：${target.reason}`));
      label.append(input, node('span', 'box'), text);
      box.appendChild(label);
    });
    const info = known && known.target === selectedTarget ? known.data : null;
    if (info && info.ok) {
      const line = node('div', 'kb-sources');
      line.appendChild(node('span', 'num', `這個知識庫已有：${DeskaSources.summaryText(info)}`));
      const chosen = state.targets.find((target) => target.target === selectedTarget);
      if (info.count > 0) line.appendChild(button('btn btn-ghost btn-sm', '查看來源', () => DeskaSources.open(selectedTarget, chosen ? chosen.title : '')));
      box.appendChild(line);
    }
    if (selectedTarget && (!known || known.target !== selectedTarget)) loadKnown(state);
  }

  // 選定的知識庫已經有哪些來源：用來標出清單裡「之前加入過」的檔案。
  let known = null;
  let knownLoading = '';
  async function loadKnown(state) {
    const target = selectedTarget;
    if (!target || knownLoading === target) return;
    knownLoading = target;
    try {
      const data = await Deska.call('kb_sources', target);
      known = { target, data, names: new Set(data.ok ? data.sources.map((source) => source.path) : []) };
    } finally {
      knownLoading = '';
    }
    if (selectedTarget === target && lastState) { renderTargets(lastState); renderItems(lastState); }
  }
  // 清單裡的檔案是不是已經在某個知識庫裡（自己掛載的與團隊共享位置上的）。比對要先把檔案轉成文字，在背景做，好了會通知。
  let duplicates = { key: '', checking: false, items: [], note: '' };
  async function loadDuplicates(state) {
    const key = JSON.stringify([state.paths, state.items.length]);
    if (key === duplicates.key) return;
    duplicates = { key, checking: state.items.length > 0, items: [], note: '' };
    renderDuplicates();
    updateSubmit();
    if (state.items.length === 0) return;
    let result = null;
    try {
      result = await Deska.call('add_duplicates');
    } catch (err) {
      // 比對本身出錯不能把「開始加入」永遠鎖住：把原因顯示出來，放行。
      if (duplicates.key === key) showDuplicates({ items: [], note: `沒辦法和現有的知識庫比對：${err.message}` });
      return;
    }
    if (duplicates.key === key && result && !result.checking) showDuplicates(result);
  }
  function showDuplicates(result) {
    duplicates = { ...duplicates, checking: false, items: result.items || [], note: result.note || '' };
    renderDuplicates();
    updateSubmit();
    // 內容對得上、檔名不同的也可以當成新版取代：重新問一次。
    versions.key = '';
    if (lastState) loadVersions(lastState);
  }
  function matchText(match) {
    const where = `「${match.title || match.kb}」的 ${match.source}`;
    if (match.exact) return `同一個檔案已經在${where}`;
    if (match.level === 'same') return `內容幾乎相同（${Math.round(match.ratio * 100)}%）：${where}`;
    if (match.level === 'partial') {
      const amount = match.total < 8 ? `有 ${match.shared} 段相同` : `有 ${Math.round(match.ratio * 100)}% 內容相同`;
      return `${amount}，可能是改版：${where}`;
    }
    return `檔名相近（抽不出文字，沒辦法比內容）：${where}`;
  }
  function renderDuplicates() {
    const box = el('duplicates');
    box.textContent = '';
    // 要加進去的那個知識庫裡同名的來源不用提醒：那是更新同一份，下面的清單本來就會標示。
    const shown = duplicates.items
      .map((item) => ({ ...item, matches: item.matches.filter((match) => !(match.sameName && match.target && match.target === selectedTarget)) }))
      .filter((item) => item.matches.length > 0);
    el('duplicates-panel').hidden = !duplicates.checking && shown.length === 0 && !duplicates.note;
    el('duplicates-status').textContent = duplicates.checking ? '正在和現有的知識庫比對…' : duplicates.note;
    el('duplicates-note').hidden = shown.length === 0;
    for (const item of shown) {
      const row = node('div', 'dup-row');
      const main = node('div', 'dup-main');
      main.appendChild(node('b', 'mono', item.name));
      for (const match of item.matches.slice(0, 3)) {
        const line = node('div', 'dup-match');
        line.appendChild(node('span', 'status ' + (match.level === 'same' ? 'warn' : 'info'), match.level === 'same' ? '已經有了' : match.level === 'partial' ? '部分相同' : '檔名相近'));
        line.appendChild(node('span', '', matchText(match) + (match.date ? `（${match.date} 加入）` : '')));
        if (!match.target) line.appendChild(node('span', 'tag', '團隊的知識庫，還沒加入'));
        main.appendChild(line);
      }
      if (item.matches.length > 3) main.appendChild(node('small', 'muted', `還有 ${item.matches.length - 3} 個地方也對得上。`));
      row.appendChild(main);
      if (lastState && lastState.paths.includes(item.path)) {
        const skip = node('button', 'btn btn-secondary btn-sm', '不加入這份');
        skip.type = 'button';
        skip.addEventListener('click', async () => render(await Deska.call('add_remove_path', item.path)));
        row.appendChild(skip);
      }
      box.appendChild(row);
    }
  }

  // 清單裡哪些檔案看起來是知識庫現有來源的新版（檔名只差版本或日期）。預設取代舊版，使用者可以取消勾選。
  let versions = { key: '', list: [] };
  const keepBoth = new Set();   // 使用者取消勾選的檔案（完整路徑）：當成另一份
  async function loadVersions(state) {
    const key = JSON.stringify([selectedTarget, state.paths, state.items.length]);
    if (key === versions.key) return;
    versions = { key, list: [], loading: Boolean(selectedTarget) && state.items.length > 0 };
    renderVersions();
    updateSubmit();
    if (!versions.loading) return;
    let result = null;
    try {
      result = await Deska.call('add_versions', selectedTarget);
    } catch (err) {
      result = null;
    }
    if (versions.key !== key) return;   // 等的時候又換了知識庫或檔案
    versions.list = result && result.versions ? result.versions : [];
    versions.loading = false;
    renderVersions();
    updateSubmit();
  }
  function renderVersions() {
    const box = el('versions');
    box.textContent = '';
    el('versions-panel').hidden = versions.list.length === 0;
    for (const item of versions.list) {
      const label = node('label', 'check');
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.checked = !keepBoth.has(item.path);
      input.addEventListener('change', () => { if (input.checked) keepBoth.delete(item.path); else keepBoth.add(item.path); });
      const text = node('span', 'choice-text');
      text.append(node('b', 'mono', item.name), node('small', '', `取代舊版：${item.old}${item.ratio ? `（有 ${Math.round(item.ratio * 100)}% 內容相同）` : ''}`));
      label.append(input, node('span', 'box'), text);
      box.appendChild(label);
    }
  }
  function chosenReplacements() {
    return Object.fromEntries(versions.list.filter((item) => !keepBoth.has(item.path)).map((item) => [item.path, item.old]));
  }

  // 這個檔案放進知識庫之後的名稱：要轉檔的會變成 .md。
  function rawName(item) {
    const name = item.rel || item.name;
    return item.kind === 'convert' ? name.replace(/\.[^./]+$/, '') + '.md' : name;
  }
  function addedBefore(item) {
    return Boolean(known && known.target === selectedTarget && ['text', 'convert'].includes(item.kind) && known.names.has(rawName(item)));
  }

  // ---- 手動處理沒成功的來源 ----
  // 顯示檢查擋下的原因、要改的檔案在哪裡。改完按「再檢查並提交」，跑的是和模型一樣的檢查。
  function rescuePanel(job) {
    const info = job.rescue;
    const box = node('div', 'rescue');
    box.appendChild(node('h4', '', `手動處理中：${info.name}`));
    box.appendChild(node('p', 'muted', '模型寫的頁面已經放在下面的資料夾。用你慣用的編輯器照「檢查擋下的原因」修改、存檔，再按「再檢查並提交」。通過檢查後這份來源就算完成，接著照常確認合併。'));
    const where = node('div', 'row');
    where.append(node('span', 'muted', '資料夾'), node('span', 'mono rescue-path', info.folder));
    box.appendChild(where);
    if (info.pages && info.pages.length > 0) box.appendChild(node('p', 'item-note mono', '這份來源的頁面：' + info.pages.join('、')));
    box.appendChild(node('div', 'rescue-label', '檢查擋下的原因'));
    box.appendChild(node('pre', 'log', info.error || '（沒有訊息）'));
    const run = (action) => async () => {
      const result = await Deska.call('ingest_action', action, job.id, info.name);
      if (result.message) SAM.toast(result.message, result.ok ? 6000 : 12000);
      panelCache.delete(job.id);
      render(result.state);
    };
    const row = node('div', 'row');
    row.append(button('btn btn-primary', '再檢查並提交', run('rescue_commit')), button('btn btn-secondary', '開啟資料夾', run('rescue_open')), button('btn btn-ghost', '先不處理', run('rescue_cancel')));
    box.appendChild(row);
    return box;
  }

  // ---- 轉檔方式 ----

  function renderMode(state) {
    el('mode-panel').hidden = !state.needsConversion;
    const precise = el('mode-precise');
    precise.disabled = !state.precise.available;
    el('mode-precise-label').classList.toggle('is-disabled', !state.precise.available);
    if (!state.precise.available) {
      el('mode-precise-note').textContent = `目前不能用：${state.precise.reason}。`;
      if (selectedMode === 'precise') selectedMode = DEFAULT_MODE;
    }
    el('mode-fast').checked = selectedMode === 'fast';
    precise.checked = selectedMode === 'precise';
    renderParallel(state);
    el('converter-alert').hidden = state.converter.available || !state.needsConversion;
    el('converter-alert-text').textContent = state.converter.reason || '';
  }

  // ---- 各自獨立或整包一起看 ----

  function bundleChoice(state) {
    if (!state.bundle || !state.bundle.available) return false;
    return selectedBundle === null ? state.bundle.suggested : selectedBundle;
  }

  function renderBundle(state) {
    const info = state.bundle || { available: false };
    el('bundle-panel').hidden = !info.available;
    const on = bundleChoice(state);
    el('bundle-on').checked = on;
    el('bundle-off').checked = !on;
    el('bundle-note').textContent = info.reason ? `${info.reason}。` : '';
  }

  // ---- 入庫工作 ----

  // 進度每秒更新一次。沒有變的工作沿用畫好的那一塊，排版過的回報也沿用：
  // 否則做完的份數越多，每秒要重新排版的回報就越多，畫面會越用越慢。
  const panelCache = new Map();   // 工作代號 → { key, panel }
  const reportCache = new Map();  // 工作代號 + 標題 + 內容 → 排版好的節點

  function renderJobs(state) {
    const box = el('jobs');
    box.textContent = '';
    const usedReports = new Set();
    for (const id of panelCache.keys()) if (!state.jobs.some((job) => job.id === id)) panelCache.delete(id);
    for (const job of state.jobs.slice().reverse()) {
      const jobKey = JSON.stringify(job);
      const cached = panelCache.get(job.id);
      if (cached && cached.key === jobKey) {
        for (const key of cached.reports) usedReports.add(key);
        box.appendChild(cached.panel);
        continue;
      }
      const jobReports = [];
      const panel = node('div', 'panel');
      const head = node('div', 'panel-head');
      const [tone, label] = JOB_STATUS[job.state] || JOB_STATUS.queued;
      head.append(node('h3', '', job.merge ? `合併「${job.kb_title}」與共享位置的變更` : job.remove ? `從「${job.kb_title}」移除來源` : `加入「${job.kb_title}」`), node('span', 'status ' + tone, label));
      const body = node('div', 'panel-body job');
      const working = ['converting', 'working'].includes(job.state);
      const step = node('div', 'row');
      // 排隊中也轉圈：剛送出、還沒輪到的這段時間，要看得出來有收到
      if (working || job.state === 'queued') step.appendChild(node('span', 'spinner'));
      // 排隊中說明在等什麼；被停止的說明原因與還剩幾份。
      const done = job.sources.filter((source) => source.ok && source.kind === 'source').length;
      const stoppedText = job.merge ? `${job.stop_reason || '已停止'}。` + (job.merge_info && job.merge_info.done ? '合併的結果還在，可以確認合併或放棄。' : '還沒有合併，知識庫沒有變動。')
        : job.remove ? `${job.stop_reason || '已停止'}。還沒有移除 ${job.remove}，知識庫沒有變動。`
        : `${job.stop_reason || '已停止'}。已完成 ${done} 份，還有 ${job.pending.length} 份沒處理。`;
      const text = job.state === 'queued' ? (job.queue_note || '排隊中，馬上開始')
        : job.state === 'stopped' ? stoppedText : (job.error || job.step);
      step.appendChild(node('span', working ? '' : 'muted', text));
      body.appendChild(step);
      if (job.state === 'converting' && job.workers.length > 0) {
        // 請模型看圖：整體完成幾張放在上面，下面是正在看的每一張
        const overall = node('div', 'activity');
        overall.dataset.started = String(job.step_started_at || 0);
        overall.dataset.activity = job.activity || '';
        body.appendChild(overall);
      }
      if (working && job.workers.length > 0) {
        // 同時在進行的每一項各一列：在做哪一步、做了多久、模型最近的動作。看得出來還在進行。
        const workers = node('ul', 'job-workers');
        for (const worker of job.workers) {
          const row = node('li');
          const line = node('div', 'row');
          const name = worker.source && worker.source !== worker.label ? `${worker.label}：${worker.source}` : worker.label;
          line.append(node('span', 'mono', name), node('span', 'status info', worker.phase));
          // 第一行：模型此刻在做什麼（等待、思考、回覆、執行工具），計的是這一次的時間。
          const now = node('div', 'model-now');
          now.dataset.state = worker.model_state || '';
          now.dataset.since = String(worker.model_since || 0);
          now.dataset.chars = String(worker.model_chars || 0);
          now.dataset.last = String(worker.model_last_at || 0);
          now.dataset.note = worker.model_note || '';
          row.append(line, now);
          if (worker.model_state === 'thinking' && worker.model_tail) row.appendChild(node('div', 'model-tail', '…' + worker.model_tail.replace(/\s+/g, ' ').slice(-TAIL_SHOWN_CHARS)));
          // 第二行：整個階段做了多久、上一步是什麼。
          const activity = node('div', 'activity');
          activity.dataset.started = String(worker.started_at || 0);
          activity.dataset.activity = worker.activity || '';
          activity.dataset.stage = worker.phase === '看圖中' ? '這張圖' : '這個階段';
          row.appendChild(activity);
          workers.appendChild(row);
        }
        body.appendChild(workers);
      } else if (working) {
        const activity = node('div', 'activity');
        activity.dataset.started = String(job.step_started_at || 0);
        activity.dataset.activity = job.activity || '';
        body.appendChild(activity);
      }
      if (working && job.wait_note) {
        // 還沒開始的那些在等什麼（例如整包時，先處理共用主題的組）。
        body.appendChild(node('p', 'muted', job.wait_note));
      } else if (working && job.pending.length > 0) {
        const waiting = job.pending.length - job.workers.filter((worker) => worker.source).length;
        if (waiting > 0) body.appendChild(node('p', 'muted', `還有 ${waiting} 份在等。`));
      }

      if (job.compare_note) body.appendChild(node('p', 'muted', job.compare_note));
      for (const [names, label] of [[job.skipped, '沒有變、這次跳過的'], [job.missing, '知識庫裡有、但資料夾裡已經不存在的（這次不會動它們的頁面，需要移除請另外處理）']]) {
        if (!names || names.length === 0) continue;
        const fold = node('details', 'name-list');
        fold.appendChild(node('summary', '', `${label}：${names.length} 份`));
        fold.appendChild(node('p', 'item-note mono', names.slice(0, LISTED_NAMES).join('、') + (names.length > LISTED_NAMES ? ` …還有 ${names.length - LISTED_NAMES} 份` : '')));
        body.appendChild(fold);
      }

      // 合併共享位置的變更：確認之前可以逐項檢視與調整。
      if (job.merge && job.merge_info && job.merge_info.mineRef) body.appendChild(DeskaMergeReview.render(job, (next) => { panelCache.delete(job.id); render(next || lastState); }));
      if (job.sources.length > 0 && !job.merge) {
        const sources = node('ul', 'job-sources');
        for (const source of job.sources) {
          const row = node('li');
          const line = node('div', 'row');
          const title = source.kind === 'map' ? '整包規劃（概觀頁與分工）' : source.kind === 'remove' ? `移除 ${source.name}` : source.name;
          line.append(node('span', ['source', 'remove'].includes(source.kind) ? 'mono' : '', title));
          if (source.change === 'updated') line.appendChild(node('span', 'status info', '更新'));
          line.append(node('span', 'status ' + (source.ok ? 'ok' : (source.error ? 'bad' : 'info')), source.ok ? '已完成' : (source.error ? '沒有成功' : '處理中')));
          row.appendChild(line);
          const pages = [].concat(source.pages_added.map((page) => `新增 ${page}`), source.pages_modified.map((page) => `修改 ${page}`), (source.pages_deleted || []).map((page) => `刪除 ${page}`));
          // 等確認合併與已合併的工作：頁面名稱可以點，在檢視視窗看整理好的內容（刪除的頁面沒有內容可看）。
          const viewable = ['ready', 'merged'].includes(job.state);
          if (pages.length > 0 && !viewable) row.appendChild(node('span', 'item-note mono', pages.join('、')));
          if (pages.length > 0 && viewable) {
            const list = node('span', 'item-note mono');
            const entries = [].concat(source.pages_added.map((page) => ['新增', page, true]), source.pages_modified.map((page) => ['修改', page, true]), (source.pages_deleted || []).map((page) => ['刪除', page, false]));
            entries.forEach(([verb, page, canOpen], index) => {
              if (index > 0) list.append('、');
              list.append(verb + ' ');
              if (!canOpen) { list.append(page); return; }
              const link = node('button', 'page-link', page);
              link.type = 'button';
              link.setAttribute('aria-label', `查看 ${page} 的內容`);
              link.addEventListener('click', async () => {
                const result = await Deska.call('preview_job_page', job.id, page);
                if (result && result.ok === false && result.message) SAM.toast(result.message, 8000);
              });
              list.append(link);
            });
            row.appendChild(list);
          }
          if (source.merged.length > 0) row.appendChild(node('span', 'item-note', `和其他來源寫到同一頁，已合成一頁：${source.merged.join('、')}`));
          if (source.error) row.appendChild(node('span', 'item-note', source.error));
          const rescuing = job.rescue && job.rescue.name;
          if (!source.ok && source.kind === 'source' && ['working', 'ready', 'failed', 'stopped'].includes(job.state) && !rescuing) {
            // 只重試這一份：工作還在進行時排回佇列，有空位就開始，不用等其他的做完。
            const retry = button('btn btn-secondary btn-sm', '重試這一份', async () => {
              const result = await Deska.call('ingest_action', 'retry_source', job.id, source.name);
              if (result.message) SAM.toast(result.message, result.ok ? 5000 : 12000);
              render(result.state);
            });
            const holder = node('div', 'row');
            if (job.state !== 'stopped') holder.appendChild(retry);
            if (source.rescue && job.state !== 'working') {
              // 模型寫的頁面有留著：自己改完再跑同一個檢查，不用整份重來。
              const rescue = button('btn btn-secondary btn-sm', '手動處理', async () => {
                const result = await Deska.call('ingest_action', 'rescue_start', job.id, source.name);
                if (result.message) SAM.toast(result.message, result.ok ? 8000 : 12000);
                render(result.state);
              });
              rescue.title = '把模型寫到一半的頁面放回工作區，用你的編輯器改，再檢查提交';
              holder.appendChild(rescue);
            }
            if (holder.childNodes.length > 0) row.appendChild(holder);
          }
          sources.appendChild(row);
        }
        body.appendChild(sources);
      }

      const reports = job.sources.flatMap((source) => [
        source.author_report ? [source.kind === 'map' ? '整包規劃的回報' : source.kind === 'remove' ? `移除 ${source.name} 時修改頁面的回報` : `寫入 ${source.name} 的回報`, source.author_report] : null,
        source.checker_report ? [source.kind === 'review' ? '總檢查的回報' : source.kind === 'merge' ? '合併後修正的回報' : `檢查 ${source.name} 的回報`, source.checker_report] : null,
      ]).filter(Boolean);
      if (job.messages.length + reports.length > 0) {
        const log = node('div', 'details');
        // 轉檔訊息是程式印出的紀錄，照原樣顯示；回報是模型寫的 Markdown，要排版。
        if (job.messages.length > 0) log.appendChild(node('pre', 'log', job.messages.join('\n')));
        for (const [title, text] of reports) {
          const box = node('div', 'report');
          box.appendChild(node('div', 'report-title', title));
          const reportKey = `${job.id}\n${title}\n${text}`;
          let content = reportCache.get(reportKey);
          if (!content) {
            content = node('div', 'md');
            DeskaRender.markdown(content, text, { final: true });
            reportCache.set(reportKey, content);
          }
          jobReports.push(reportKey);
          usedReports.add(reportKey);
          box.appendChild(content);
          log.appendChild(box);
        }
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
      if (job.rescue && job.rescue.name) body.appendChild(rescuePanel(job));
      const actions = node('div', 'row');
      const failedSources = job.sources.filter((source) => !source.ok).length;
      const mergeable = job.sources.some((source) => source.ok);
      const discardLabel = job.merge ? '放棄這次合併' : job.remove ? '放棄這次移除' : '放棄這次入庫';
      if (job.rescue && job.rescue.name) {
        // 手動處理期間，合併、重試、繼續都先收起來：工作區裡有改到一半的頁面。要整筆不要了可以放棄。
        actions.appendChild(button('btn btn-danger', discardLabel, act('discard')));
      } else if (['queued', 'converting', 'working'].includes(job.state)) {
        actions.appendChild(button('btn btn-secondary btn-sm', '停止', act('stop')));
      } else if (job.state === 'ready' && job.auto_merge) {
        // 只動到程式能確定的部分（沒有交給模型改頁面）：使用者已經輸入檔名確認過，直接合併，不再問一次。
        body.appendChild(node('p', 'muted', '正在合併進知識庫…'));
      } else if (job.state === 'ready') {
        body.appendChild(node('p', 'muted', job.merge
          ? '確認之前，你的知識庫沒有任何變動。每個項目不調整就是同意；確認後再到設定頁按「推送變更」，其他人才看得到。'
          : job.remove
          ? '合併後這份來源的內容才會從知識庫與問答裡消失。合併前可以放棄，知識庫不會變動。合併不會中斷進行中的問答。'
          : '合併後這些頁面才會出現在問答裡。合併不會中斷進行中的問答。'));
        actions.appendChild(button('btn btn-secondary', job.merge ? '同意，合併進我的知識庫' : failedSources ? '合併已完成的' : '合併到知識庫', act('merge')));
        if (failedSources) actions.appendChild(button('btn btn-secondary', `重試沒完成的 ${failedSources} 項`, act('retry')));
        actions.appendChild(button('btn btn-danger', discardLabel, act('discard')));
      } else if (job.state === 'stopped') {
        actions.appendChild(button('btn btn-secondary', '繼續', act('resume')));
        if (mergeable) actions.appendChild(button('btn btn-secondary', '合併已完成的', act('merge')));
        actions.appendChild(button('btn btn-danger', discardLabel, act('discard')));
      } else if (job.state === 'failed') {
        actions.append(button('btn btn-secondary', '重試', act('retry')), button('btn btn-danger', discardLabel, act('discard')));
      } else if (['merged', 'discarded', 'unchanged'].includes(job.state)) {
        actions.appendChild(button('btn btn-ghost btn-sm', '從清單移除', act('dismiss')));
      }
      if (actions.childNodes.length > 0) body.appendChild(actions);
      panel.append(head, body);
      box.appendChild(panel);
      panelCache.set(job.id, { key: jobKey, panel, reports: jobReports });
    }
    for (const key of reportCache.keys()) if (!usedReports.has(key)) reportCache.delete(key);
  }

  function span(seconds) {
    return seconds >= 60 ? `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
  }
  // 超過這麼久沒有收到新內容，就在畫面上講出來：使用者才分得出「還在輸出」和「停住了」。
  const QUIET_SECONDS = 15;
  const TAIL_SHOWN_CHARS = 60;
  const MODEL_LABELS = { waiting: '等待模型回應', thinking: '模型思考中', writing: '模型回覆中', calling: '模型正在寫內容' };

  function tick() {
    const clock = Date.now() / 1000;
    for (const line of document.querySelectorAll('.model-now')) {
      const state = line.dataset.state;
      const elapsed = span(Math.max(0, Math.floor(clock - Number(line.dataset.since))));
      let text = '';
      if (state === 'retry') text = line.dataset.note;
      else if (state === 'tool') text = `執行中：${line.dataset.note}（${elapsed}）`;
      else if (state === 'waiting') text = `${MODEL_LABELS.waiting} ${elapsed}`;
      else if (MODEL_LABELS[state]) {
        const quiet = Math.floor(clock - Number(line.dataset.last));
        text = `${MODEL_LABELS[state]} ${elapsed}，已收到 ${Number(line.dataset.chars).toLocaleString()} 字`
          + (quiet >= QUIET_SECONDS ? `（已經 ${span(quiet)}沒有新內容）` : '');
      }
      line.textContent = text;
      line.hidden = !text;
    }
    for (const line of document.querySelectorAll('.activity')) {
      const started = Number(line.dataset.started);
      const elapsed = span(started > 0 ? Math.max(0, Math.floor(clock - started)) : 0);
      line.textContent = line.dataset.stage
        ? `${line.dataset.stage}已進行 ${elapsed}` + (line.dataset.activity ? `，上一步：${line.dataset.activity}` : '')
        : `這一步已進行 ${elapsed}` + (line.dataset.activity ? `，最近的動作：${line.dataset.activity}` : '');
    }
  }
  setInterval(tick, 1000);

  let lastState = null;

  function render(state) {
    lastState = state;
    el('loading').hidden = true;
    window.__lastAddState = state;   // 介面檢查用
    renderItems(state);
    renderTargets(state);
    loadVersions(state);
    loadDuplicates(state);
    renderBundle(state);
    renderMode(state);
    renderJobs(state);
    el('form').hidden = state.paths.length === 0;
    el('form').dataset.needsConversion = String(state.needsConversion);
    showReceiving(state.receiving);
    if (state.notice) SAM.toast(state.notice, 8000);
    tick();
  }

  // 右鍵多選時檔案是一個一個進來的：還在進來時頂端跑進度線、鎖住「開始加入」，最後一個到了 5 秒沒有新的才開放，免得只送出半批。
  let receivingTimer = 0;
  let receivingBar = null;
  function showReceiving(info) {
    clearTimeout(receivingTimer);
    const waiting = Boolean(info && info.waitMs > 0);
    el('receiving').hidden = !waiting;
    el('receiving').textContent = waiting ? `正在接收檔案，這次已加入 ${info.count} 個。超過 5 秒沒有新的檔案進來，就可以按「開始加入」。` : '';
    if (waiting && !receivingBar) {
      receivingBar = node('div', 'busy-bar');
      receivingBar.setAttribute('role', 'progressbar');
      receivingBar.setAttribute('aria-label', '正在接收檔案');
      document.body.appendChild(receivingBar);
    }
    if (receivingBar) receivingBar.hidden = !waiting;
    receiving = waiting;
    if (waiting) receivingTimer = setTimeout(() => showReceiving(null), info.waitMs + 100);
    updateSubmit();
  }

  // 「開始加入」要等這幾件事都做完才能按：檔案都進來了、和現有知識庫比對完了、舊版偵測完了、上一次送出回來了。
  // 比對還沒完就送出的話，重複或改版的提醒會來不及看到。
  let receiving = false;
  let submitting = false;
  function updateSubmit() {
    const why = submitting ? '正在送出' : receiving ? '' : duplicates.checking ? '正在和現有的知識庫比對，比對完才能開始加入。' : versions.loading ? '正在確認有沒有舊版，確認完才能開始加入。' : '';
    const locked = submitting || receiving || duplicates.checking || versions.loading;
    if (locked) el('submit').setAttribute('aria-disabled', 'true'); else el('submit').removeAttribute('aria-disabled');
    el('submit').textContent = locked && !submitting && !receiving ? '比對中…' : '開始加入';
    if (!receiving) { el('receiving').hidden = !why || submitting; el('receiving').textContent = submitting ? '' : why; }
  }

  function fail(message) {
    el('submit-alert').hidden = !message;
    el('submit-alert-text').textContent = message || '';
  }

  el('items-toggle').addEventListener('click', () => { itemsOpen = !itemsOpen; if (lastState) renderItems(lastState); });
  el('bundle-on').addEventListener('change', () => { selectedBundle = true; });
  el('bundle-off').addEventListener('change', () => { selectedBundle = false; });
  el('mode-fast').addEventListener('change', () => { selectedMode = 'fast'; if (lastState) renderParallel(lastState); });
  el('mode-precise').addEventListener('change', () => { selectedMode = 'precise'; if (lastState) renderParallel(lastState); });
  el('pick-files').addEventListener('click', async () => render(await Deska.call('add_pick', false)));
  el('pick-folder').addEventListener('click', async () => render(await Deska.call('add_pick', true)));
  el('clear').addEventListener('click', async () => { fail(''); selectedBundle = null; render(await Deska.call('add_clear')); });
  // 選了精準才展開：同時請模型看幾張圖。預設是上次選的。
  function renderParallel(state) {
    const row = el('parallel-row');
    row.hidden = selectedMode !== 'precise' || !state.precise.available;
    if (row.hidden) return;
    const max = state.precise.parallelMax || 5;
    if (selectedParallel === null) selectedParallel = state.precise.parallel || 1;
    const group = el('parallel');
    group.replaceChildren();
    for (let count = 1; count <= max; count += 1) {
      const button = node('button', '', `${count} 張`);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(count === selectedParallel));
      button.addEventListener('click', () => { selectedParallel = count; renderParallel(state); });
      group.appendChild(button);
    }
  }

  el('submit').addEventListener('click', async () => {
    if (!selectedTarget) { fail('請先選擇要加入哪個知識庫。'); return; }
    const button = el('submit');
    if (button.getAttribute('aria-disabled') === 'true') return;
    submitting = true;
    updateSubmit();
    try {
      const result = await Deska.call('add_submit', selectedTarget, selectedMode, lastState ? bundleChoice(lastState) : false, el('redo').checked,
        selectedMode === 'precise' ? selectedParallel : null, chosenReplacements());
      if (!result.ok) { fail(result.error); return; }
      fail('');
      selectedMode = DEFAULT_MODE;
      selectedParallel = null;
      selectedBundle = null;
      el('redo').checked = false;
      keepBoth.clear();
      render(result.state);
      SAM.toast('已開始在背景加入，可以關閉這個視窗。完成後會再開啟請你確認。', 7000);
    } finally {
      submitting = false;
      updateSubmit();
    }
  });

  Deska.on('add-state', render);
  Deska.on('add-duplicates', (result) => { if (!result.checking) showDuplicates(result); });
  // 進行中的進度更新只帶有變動的那一筆工作：只重畫工作的部分，表單與知識庫清單不動。
  Deska.on('add-job', (job) => {
    if (!lastState) return;
    const index = lastState.jobs.findIndex((item) => item.id === job.id);
    if (index < 0) lastState.jobs.push(job); else lastState.jobs[index] = job;
    renderJobs(lastState);
    tick();
  });
  // 完整的狀態要檢查每個知識庫，會花幾秒。整理中的工作先拿到先畫，其餘的等完整狀態。
  Deska.ready.then(async () => {
    const early = Deska.call('add_jobs').then((jobs) => {
      if (lastState) return;
      renderJobs({ jobs });
      tick();
      el('loading-text').textContent = '正在讀取知識庫清單…';
    }).catch(() => {});
    const state = await Deska.call('add_state');
    await early;
    render(state);
  }).catch((err) => { el('loading').hidden = true; fail(`讀取狀態失敗：${err.message}`); });
})();
