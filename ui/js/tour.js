/* 初次導覽：開始之前先確認 git（沒裝好才顯示）、連上模型、團隊共享位置、挑知識庫、設定熱鍵、被防毒攔下時怎麼處理。每一步都可以略過。筆記的介紹放在完成頁。 */
(function () {
  'use strict';
  const el = (id) => document.getElementById(id);
  const LAST_STEP = 6;
  const NEXT_TEXT = ['開始', '儲存並繼續', '繼續', '', '儲存並繼續', '知道了，繼續', '開始使用'];
  let step = 0;
  let team = { roots: [], entries: [], problems: [], scanning: false };
  let hotkeysReady = false;
  // 「開始之前」那一頁（git）不算在五步裡，只有 git 沒裝好或身分沒設定時才出現。
  let atGit = false;
  let git = { ready: true, installed: true, name: '', email: '', installerDir: '' };

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }

  async function busy(button, work) {
    if (button.getAttribute('aria-disabled') === 'true') return;
    button.setAttribute('aria-disabled', 'true');
    try { await work(); } catch (err) { SAM.toast(`操作失敗：${err.message}`, 8000); } finally { button.removeAttribute('aria-disabled'); }
  }

  const candidates = () => team.entries.filter((entry) => entry.ok && !entry.mounted);
  const picked = () => Array.from(el('t-picks').querySelectorAll('input:checked')).map((input) => input.value);

  function nextLabel() {
    if (step !== 3) return NEXT_TEXT[step];
    const count = picked().length;
    return count > 0 ? `加入這 ${count} 個` : '繼續';
  }

  function show(target) {
    step = target;
    atGit = false;
    el('step-git').hidden = true;
    for (let index = 0; index <= LAST_STEP; index += 1) el(`step-${index}`).hidden = index !== step;
    const inSteps = step >= 1 && step <= 5;
    el('dots').hidden = !inSteps;
    el('dots').querySelectorAll('i').forEach((dot, index) => {
      dot.className = index + 1 < step ? 'is-done' : index + 1 === step ? 'is-now' : '';
    });
    el('dots-text').textContent = inSteps ? `第 ${step} 步，共 5 步` : '';
    el('t-back').hidden = step === 0 || step === LAST_STEP;
    el('t-skip').hidden = !(step >= 1 && step <= 4);
    // 「全部略過」只在還沒開始時提供；開始之後每一步有自己的略過。
    el('t-skip-all').hidden = step !== 0;
    el('t-next').textContent = nextLabel();
    document.querySelector('.tour-body').scrollTop = 0;
    if (step === 2 || step === 3) loadTeam();
  }

  // ---- 開始之前：git ----

  function gitError(message) {
    el('g-error').hidden = !message;
    el('g-error-text').textContent = message || '';
  }

  function mark(badge, done, todoText) {
    badge.className = 'status ' + (done ? 'ok' : 'bad');
    badge.textContent = done ? '已完成' : todoText;
  }

  function drawGit() {
    mark(el('g-install-status'), git.installed, '還沒安裝');
    el('g-install-todo').hidden = git.installed;
    const hasDir = Boolean(git.installerDir);
    el('g-where').hidden = !hasDir;
    el('g-open').hidden = !hasDir;
    el('g-no-dir').hidden = hasDir;
    el('g-dir').textContent = git.installerDir || '';
    const identityDone = Boolean(git.name && git.email);
    mark(el('g-identity-status'), identityDone, git.installed ? '還沒設定' : '裝好 git 之後再設定');
    // 還沒裝 git 時先不讓填：填了也存不進去。
    el('g-identity-todo').hidden = identityDone || !git.installed;
    if (!el('g-name').value) el('g-name').value = git.name || '';
    if (!el('g-email').value) el('g-email').value = git.email || '';
    el('t-next').textContent = git.installed ? '儲存並繼續' : '重新檢查';
  }

  function showGit() {
    for (let index = 0; index <= LAST_STEP; index += 1) el(`step-${index}`).hidden = true;
    atGit = true;
    el('step-git').hidden = false;
    el('dots').hidden = true;
    el('t-back').hidden = false;
    el('t-skip').hidden = false;
    el('t-skip-all').hidden = true;
    gitError('');
    drawGit();
    document.querySelector('.tour-body').scrollTop = 0;
  }

  // 按「開始」之後先檢查；都好了就直接進第 1 步，使用者不會看到這一頁。
  async function enterSteps() {
    git = await Deska.call('git_state');
    if (git.ok && !git.ready) showGit(); else show(1);
  }

  async function gitNext() {
    if (!git.installed) {
      git = await Deska.call('git_state');
      if (!git.installed) { drawGit(); gitError('還是找不到 git。安裝完成了嗎？裝好之後再按一次「重新檢查」；已經裝好卻還是找不到的話，把 Deska 結束再重新開啟。'); return; }
      if (git.ready) { show(1); return; }
      gitError('');
      drawGit();
      return;
    }
    const saved = await Deska.call('git_set_identity', el('g-name').value, el('g-email').value);
    if (!saved.ok) { gitError(saved.message || '儲存失敗'); return; }
    show(1);
  }

  el('g-open').addEventListener('click', () => busy(el('g-open'), async () => {
    const opened = await Deska.call('git_open_installer');
    gitError(opened.ok ? '' : opened.message);
  }));

  // ---- 第 1 步：模型 ----

  // 說明文字和設定頁「模型」分頁一致（js/settings.js 的 FORMAT_HINTS）。
  const FORMAT_HINTS = {
    openai: { format: '公司閘道這類 OpenAI 相容的端點（/chat/completions）。', url: '填到 /v1 這一層，不含 /chat/completions。', header: '金鑰要放在哪個 header。留空表示用標準的 Authorization: Bearer。' },
    anthropic: { format: 'Anthropic 的 Messages API（/v1/messages）。', url: '填到網域或 /v1 這一層，不含 /messages。', header: '金鑰要放在哪個 header。留空表示用標準的 x-api-key。' },
  };
  let apiFormat = 'openai';
  function showFormat() {
    const hints = FORMAT_HINTS[apiFormat] || FORMAT_HINTS.openai;
    for (const button of el('t-format').querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.value === apiFormat));
    el('t-format-hint').textContent = hints.format;
    el('t-url-hint').textContent = hints.url;
    el('t-key-header-hint').textContent = hints.header;
  }
  el('t-format').addEventListener('change', (event) => { apiFormat = event.detail; showFormat(); });

  function modelUpdate() {
    return { model: { api_format: apiFormat, base_url: el('t-url').value, model: el('t-model').value, api_key: el('t-key').value, api_key_header: el('t-key-header').value } };
  }

  function modelError(message) {
    el('t-model-error').hidden = !message;
    el('t-model-error-text').textContent = message || '';
  }

  async function saveModel() {
    const result = await Deska.call('save_settings', modelUpdate());
    if (!result.ok) { modelError((result.problems || ['儲存失敗']).join('；')); return false; }
    modelError('');
    return true;
  }

  el('t-test').addEventListener('click', () => busy(el('t-test'), async () => {
    const badge = el('t-test-result');
    badge.hidden = false;
    badge.className = 'status info';
    badge.textContent = '測試中，要等幾秒…';
    const result = await Deska.call('test_model', modelUpdate());
    badge.className = 'status ' + (result.ok ? 'ok' : 'bad');
    badge.textContent = result.ok ? '連線成功' : '連線失敗';
    modelError(result.ok ? '' : result.message);
  }));

  // ---- 第 2、3 步：團隊共享位置與知識庫 ----

  function drawTeam() {
    const roots = el('t-roots');
    roots.textContent = '';
    for (const root of team.roots) {
      const row = node('li');
      const found = team.entries.filter((entry) => entry.ok && String(entry.path).toLowerCase().startsWith(String(root).toLowerCase())).length;
      row.append(node('span', 'mono', root), node('span', 'status ' + (team.scanning ? 'info' : found > 0 ? 'ok' : ''), team.scanning ? '掃描中…' : `找到 ${found} 個知識庫`));
      roots.appendChild(row);
    }
    el('t-team-problems').hidden = team.problems.length === 0;
    el('t-team-problems-text').textContent = team.problems.join(' ');

    const list = el('t-picks');
    const before = new Set(picked());
    const hadList = list.children.length > 0;
    list.textContent = '';
    for (const entry of candidates()) {
      const item = node('li');
      const label = node('label', 'check');
      const input = node('input');
      input.type = 'checkbox';
      input.value = entry.path;
      // 第一次列出來時先全部勾好；之後照使用者勾的。
      input.checked = hadList ? before.has(entry.path) : true;
      input.addEventListener('change', () => { el('t-next').textContent = nextLabel(); });
      const text = node('span');
      text.append(node('b', '', entry.title || entry.name), node('span', 'hint', [entry.description, entry.owner ? `擁有者：${entry.owner}` : ''].filter(Boolean).join('　')));
      label.append(input, node('span', 'box'), text);
      item.appendChild(label);
      list.appendChild(item);
    }
    list.hidden = list.children.length === 0;
    el('t-picks-empty').hidden = list.children.length > 0 || team.scanning;
    if (step === 3) el('t-next').textContent = nextLabel();
  }

  async function loadTeam() {
    team = await Deska.call('team_state');
    drawTeam();
  }

  el('t-root-add').addEventListener('click', () => busy(el('t-root-add'), async () => {
    const root = el('t-root').value.trim();
    if (!root) { SAM.toast('請先填入共享資料夾的位置'); return; }
    team = await Deska.call('team_set_roots', team.roots.concat(root));
    el('t-root').value = '';
    drawTeam();
  }));
  el('t-root-browse').addEventListener('click', async () => {
    const chosen = await Deska.call('kb_browse');
    if (chosen) el('t-root').value = chosen;
  });
  Deska.on('team', (state) => { team = state; drawTeam(); });

  async function addPicked() {
    const failed = [];
    for (const path of picked()) {
      const outcome = await Deska.call('kb_add', path, false);
      if (!outcome.ok) failed.push(`${path}：${outcome.message}`);
    }
    el('t-picks-error').hidden = failed.length === 0;
    el('t-picks-error-text').textContent = failed.join('；');
    return failed.length === 0;
  }

  // ---- 第 4 步：熱鍵 ----

  function hotkeyError(message) {
    el('t-hotkey-error').hidden = !message;
    el('t-hotkey-error-text').textContent = message || '';
  }

  // 完成頁上顯示的熱鍵，跟著剛剛存的設定走；沒設熱鍵就說從系統匣開。
  function showKeys(hotkey, noteHotkey) {
    el('t-ask-key').textContent = hotkey || '系統匣選單';
    el('t-note-how').textContent = '';
    if (noteHotkey) {
      const key = document.createElement('span');
      key.className = 'tour-kbd';
      key.id = 't-note-key';
      key.textContent = noteHotkey;
      el('t-note-how').append('按 ', key);
    } else {
      el('t-note-how').textContent = '從系統匣選單選「隨手記」';
    }
  }

  async function saveHotkeys() {
    const result = await Deska.call('save_settings', { window: { hotkey: el('t-hotkey').value }, notes: { hotkey: el('t-note-hotkey').value } });
    if (!result.ok) { hotkeyError((result.problems || ['儲存失敗']).join('；')); return false; }
    // 存得進去不代表登記得上：被別的程式佔用時殼層會回報，留在這一步讓使用者換一組。
    const taken = [result.state && result.state.hotkeyError, result.state && result.state.noteHotkeyError].filter(Boolean);
    if (taken.length > 0) { hotkeyError(taken.join('；') + '　請換一組再存，或先略過這一步。'); return false; }
    hotkeyError('');
    showKeys(el('t-hotkey').value, el('t-note-hotkey').value);
    return true;
  }

  // ---- 按鈕 ----

  const finish = (action) => Deska.call('tour_finish', action || '');

  el('t-next').addEventListener('click', () => busy(el('t-next'), async () => {
    if (atGit) { await gitNext(); return; }
    if (step === 0) { await enterSteps(); return; }
    if (step === 1 && !(await saveModel())) return;
    if (step === 3 && picked().length > 0 && !(await addPicked())) return;
    if (step === 4 && !(await saveHotkeys())) return;
    if (step === LAST_STEP) { await finish(''); return; }
    show(step + 1);
  }));
  el('t-skip').addEventListener('click', () => show(atGit ? 1 : step + 1));
  el('t-back').addEventListener('click', () => show(atGit ? 0 : step - 1));
  // 全部略過：尊重使用者的選擇，直接關掉，不再多說。
  el('t-skip-all').addEventListener('click', () => finish(''));
  el('t-try-note').addEventListener('click', () => Deska.call('tour_try_note'));
  document.querySelectorAll('[data-finish]').forEach((card) => card.addEventListener('click', () => finish(card.dataset.finish)));

  async function start() {
    const state = await Deska.call('tour_state');
    if (state.ok) {
      el('tour-version').textContent = `版本 ${state.version}`;
      el('t-url').value = state.model.baseUrl;
      el('t-model').value = state.model.model;
      el('t-key-header').value = state.model.apiKeyHeader || '';
      apiFormat = state.model.apiFormat || 'openai';
      el('t-key').value = '';
      el('t-key').placeholder = state.model.hasKey ? '已設定，留空表示不變更' : '';
      el('t-hotkey').value = state.hotkey;
      el('t-note-hotkey').value = state.noteHotkey;
      if (!hotkeysReady) {
        hotkeysReady = true;
        DeskaHotkey.attach(el('t-hotkey'), { fallback: state.defaultHotkey });
        DeskaHotkey.attach(el('t-note-hotkey'), { fallback: state.defaultNoteHotkey, allowEmpty: true });
      }
      showKeys(state.hotkey, state.noteHotkey);
    }
    showFormat();
    el('t-test-result').hidden = true;
    modelError('');
    hotkeyError('');
    show(0);
  }

  Deska.on('restart', start);
  Deska.ready.then(start).catch((err) => SAM.toast(`讀取設定失敗：${err.message}`, 10000));
})();
