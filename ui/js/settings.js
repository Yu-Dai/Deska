/* 設定頁：知識庫掛載、模型、對話視窗、通知。 */
(function () {
  'use strict';
  const el = (id) => document.getElementById(id);
  const KIND_TEXT = { local: '本機', shared: '共享' };
  let afterSend = 'orb';
  const AFTER_HINTS = {
    orb: '從輸入框送出後收起，螢幕右下角出現呼吸圖示：工作中緩慢起伏，完成後停下並顯示未讀數，點它開啟對話。在聊天面板追問時面板留著。',
    hide: '從輸入框送出後收起，在背景執行。完成後從系統匣圖示開啟對話。在聊天面板追問時面板留著。',
    stay: '不收起：從輸入框送出會直接開啟聊天面板，追問時面板留在畫面上。不顯示呼吸圖示。',
  };

  function showAfterSend() {
    for (const button of el('w-after').querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.value === afterSend));
    el('w-after-hint').textContent = AFTER_HINTS[afterSend] || '';
  }

  // 整理筆記的程度。說明文字和筆記本裡選程度時看到的一致（ui/notes/common.js）。
  const NOTE_LEVEL_HINTS = { 1: '原字不改，只分小節。', 2: '修錯字，讓句子通順，不刪減。', 3: '合併重複，精簡內容，事實全部保留。', 4: '同上，另外可以補充背景說明；AI 補充的內容會另外標示。', 5: '用你自己寫的整理要求。' };
  let noteLevel = 2;
  // API 格式：對話用（m）與整理用（o）各一個。提示文字跟著格式換。
  const formats = { m: 'openai', o: 'openai' };
  const FORMAT_HINTS = {
    openai: {
      format: '公司閘道這類 OpenAI 相容的端點（/chat/completions）。',
      url: '填到 /v1 這一層，不含 /chat/completions。', urlExample: 'https://閘道位址/v1',
      header: '金鑰要放在哪個 header。留空表示用標準的 Authorization: Bearer。',
      output: '單次回覆的上限。留空由模型端決定。',
    },
    anthropic: {
      format: 'Anthropic 的 Messages API（/v1/messages），例如用 Claude Sonnet。',
      url: '填到網域或 /v1 這一層，不含 /messages。', urlExample: 'https://api.anthropic.com',
      header: '金鑰要放在哪個 header。留空表示用標準的 x-api-key。',
      output: '單次回覆的上限。留空時整理筆記與看圖用 32000，問答與加入知識庫用該模型的上限；經過閘道、模型名稱不是原本的名字時請自己填。',
    },
  };
  function showFormat(prefix) {
    const hints = FORMAT_HINTS[formats[prefix]] || FORMAT_HINTS.openai;
    for (const button of el(`${prefix}-format`).querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.value === formats[prefix]));
    el(`${prefix}-format-hint`).textContent = hints.format;
    el(`${prefix}-base-url-hint`).textContent = hints.url;
    el(`${prefix}-base-url`).placeholder = hints.urlExample;
    el(`${prefix}-api-key-header-hint`).textContent = hints.header;
    el(`${prefix}-output-hint`).textContent = hints.output;
  }
  function showNoteLevel() {
    el('n-level').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(Number(button.dataset.value) === noteLevel)));
    el('n-level-hint').textContent = NOTE_LEVEL_HINTS[noteLevel] || '';
    el('f-n-prompt').hidden = noteLevel !== 5;
  }

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }

  // ---- 載入與儲存 ----

  let hotkeysReady = false;
  function fill(state) {
    const { model, window: win, notes } = state.settings;
    if (!hotkeysReady) {
      // 熱鍵欄位：點一下直接按組合鍵（js/hotkey.js）
      hotkeysReady = true;
      DeskaHotkey.attach(el('w-hotkey'), { fallback: state.defaultHotkey });
      DeskaHotkey.attach(el('n-hotkey'), { fallback: state.defaultNoteHotkey, allowEmpty: true });
    }
    const organize = state.settings.organize || {};
    formats.m = model.api_format || 'openai';
    formats.o = organize.api_format || 'openai';
    showFormat('m');
    showFormat('o');
    el('o-enabled').checked = organize.enabled === true;
    el('o-fields').hidden = organize.enabled !== true;
    el('o-base-url').value = organize.base_url || '';
    el('o-model').value = organize.model || '';
    el('o-api-key').value = '';
    el('o-api-key').placeholder = organize.api_key_set ? '已設定，留空表示不變更' : '';
    el('o-api-key-header').value = organize.api_key_header || '';
    el('o-context').value = organize.context_length || '';
    el('o-output').value = organize.max_output_tokens || '';
    el('o-effort').value = organize.reasoning_effort || '';
    el('o-images').checked = organize.supports_images !== false;
    el('m-base-url').value = model.base_url;
    el('m-model').value = model.model;
    el('m-api-key').value = '';
    el('m-api-key').placeholder = model.api_key_set ? '已設定，留空表示不變更' : '';
    el('m-api-key-hint').textContent = state.settings.key_storage_encrypted
      ? '金鑰會用 Windows 帳號加密後存在這台電腦，不會顯示出來。'
      : '注意：目前不是 Windows，金鑰沒有加密（只供開發測試）。';
    el('m-api-key-header').value = model.api_key_header;
    el('m-context').value = model.context_length || '';
    el('m-output').value = model.max_output_tokens || '';
    el('m-images').checked = model.supports_images;
    el('m-subagents').checked = model.use_subagents === true;
    el('m-prompt').value = model.custom_prompt;
    el('w-hotkey').value = win.hotkey;
    el('m-minutes').value = model.max_turn_minutes || '';
    el('m-steps').value = model.max_steps || '';
    el('m-timeout').value = model.request_timeout_seconds || '';
    el('m-effort').value = model.reasoning_effort || '';
    el('m-parallel').value = model.max_parallel_ingest || '';
    el('m-per-kb').value = model.parallel_per_kb || '';
    afterSend = win.after_send;
    showAfterSend();
    el('w-autostart').checked = win.auto_launch === true;
    el('n-hotkey').value = notes.hotkey;
    el('n-dir').value = notes.notes_dir;
    el('n-prompt').value = notes.custom_prompt;
    el('n-skip').checked = notes.skip_preview === true;
    noteLevel = notes.level;
    showNoteLevel();
    el('version').textContent = `知識庫助理 ${state.version || ''}`;
    showServiceProblems(state);
  }

  function showServiceProblems(state) {
    const problems = [].concat(state.serviceError || [], state.warnings || [], state.hotkeyError || [], state.noteHotkeyError || []);
    el('service-alert').hidden = problems.length === 0;
    el('service-alert-text').textContent = problems.join('；');
  }

  function collect() {
    return {
      organize: {
        enabled: el('o-enabled').checked, api_format: formats.o, base_url: el('o-base-url').value, model: el('o-model').value, api_key: el('o-api-key').value,
        api_key_header: el('o-api-key-header').value, context_length: el('o-context').value, max_output_tokens: el('o-output').value,
        reasoning_effort: el('o-effort').value.trim().toLowerCase(), supports_images: el('o-images').checked,
      },
      model: {
        api_format: formats.m, base_url: el('m-base-url').value, model: el('m-model').value, api_key: el('m-api-key').value,
        api_key_header: el('m-api-key-header').value, context_length: el('m-context').value,
        max_output_tokens: el('m-output').value, supports_images: el('m-images').checked, use_subagents: el('m-subagents').checked, custom_prompt: el('m-prompt').value,
        max_turn_minutes: el('m-minutes').value, max_steps: el('m-steps').value, request_timeout_seconds: el('m-timeout').value, reasoning_effort: el('m-effort').value.trim().toLowerCase(), max_parallel_ingest: el('m-parallel').value, parallel_per_kb: el('m-per-kb').value,
      },
      window: { hotkey: el('w-hotkey').value, after_send: afterSend, auto_launch: el('w-autostart').checked },
      notes: { hotkey: el('n-hotkey').value, notes_dir: el('n-dir').value, level: noteLevel, custom_prompt: el('n-prompt').value, skip_preview: el('n-skip').checked },
    };
  }

  async function busy(button, work) {
    if (button.getAttribute('aria-disabled') === 'true') return;
    button.setAttribute('aria-disabled', 'true');
    try { await work(); } catch (err) { SAM.toast(`操作失敗：${err.message}`, 8000); } finally { button.removeAttribute('aria-disabled'); }
  }

  el('save').addEventListener('click', () => busy(el('save'), async () => {
    const result = await Deska.call('save_settings', collect());
    if (!result.ok) { SAM.toast(result.problems.join('；'), 9000); return; }
    fill(result.state);
    SAM.toast(result.warning ? `已儲存設定。${result.warning}` : '已儲存設定', result.warning ? 9000 : undefined);
  }));

  function testButton(prefix, which) {
    el(`${prefix}-test`).addEventListener('click', () => busy(el(`${prefix}-test`), async () => {
      const badge = el(`${prefix}-test-result`);
      badge.hidden = false;
      badge.className = 'status info';
      badge.textContent = '測試中';
      const result = await Deska.call('test_model', { ...collect(), which });
      badge.className = 'status ' + (result.ok ? 'ok' : 'bad');
      badge.textContent = result.ok ? '連線成功' : '連線失敗';
      SAM.toast(result.message, result.ok ? 3600 : 12000);
    }));
  }
  testButton('m', 'chat');
  testButton('o', 'organize');
  for (const prefix of ['m', 'o']) el(`${prefix}-format`).addEventListener('change', (event) => { formats[prefix] = event.detail; showFormat(prefix); });
  el('o-enabled').addEventListener('change', () => { el('o-fields').hidden = !el('o-enabled').checked; });

  el('w-reset').addEventListener('click', async () => { await Deska.call('reset_positions'); SAM.toast('已放回預設位置'); });
  el('w-after').addEventListener('change', (event) => { afterSend = event.detail; showAfterSend(); });
  el('n-level').addEventListener('change', (event) => { noteLevel = Number(event.detail); showNoteLevel(); });
  el('n-pick').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) el('n-dir').value = picked;
  });

  // ---- 知識庫 ----

  function renderKnowledgeBases(result) {
    const list = el('kb-list');
    list.textContent = '';
    if (!result.ok) {
      el('kb-empty').hidden = true;
      el('kb-count').textContent = '';
      const item = node('li', 'kb-item');
      const box = node('div', 'alert bad');
      box.innerHTML = '<svg class="icon"><use href="#i-alert"/></svg>';
      box.appendChild(node('div', '', result.error));
      item.appendChild(box);
      list.appendChild(item);
      return;
    }
    const all = result.knowledgeBases;
    el('kb-empty').hidden = all.length > 0;
    el('kb-count').textContent = all.length > 0 ? `已啟用 ${all.filter((kb) => kb.enabled).length} 個，共 ${all.length} 個` : '';
    el('kb-view-mine').textContent = String(all.length);
    const myVersion = result.version || '';
    all.forEach((kb, index) => {
      // 用比較新的 Deska 建立的知識庫：這一版讀不了，不會出現在回答裡。開關關著、不能開。
      const outdated = kb.needsUpdate > 0;
      const item = node('li', 'kb-item' + (outdated ? ' is-outdated' : ''));
      const toggle = node('label', 'switch');
      const input = node('input');
      input.type = 'checkbox';
      input.id = `kb-switch-${index}`;
      input.checked = kb.enabled && !outdated;
      input.disabled = outdated;
      input.setAttribute('aria-label', `掛載 ${kb.name || kb.target}`);
      toggle.append(input, node('span', 'track'));

      const main = node('div', 'kb-main');
      const head = node('div', 'row');
      head.append(node('b', '', kb.title || kb.name || '（尚未取得名稱）'), node('span', 'tag', KIND_TEXT[kb.kind] || kb.kind));
      if (kb.name) head.appendChild(node('span', 'tag mono', kb.name));
      head.appendChild(node('span', 'status ' + (outdated ? 'warn' : kb.problem ? 'bad' : kb.enabled ? 'ok' : ''), outdated ? '需要更新 Deska' : kb.problem ? '有問題' : kb.enabled ? '使用中' : '未掛載'));
      const link = kb.link;
      if (link) {
        const linked = node('span', 'kb-linked' + (link.reachable === false ? ' is-offline' : ''));
        linked.innerHTML = '<svg class="icon"><use href="#i-link"/></svg>';
        linked.setAttribute('data-tip', (link.reachable === false ? '連不到共享位置：' : '已連結共享位置：') + link.origin);
        linked.setAttribute('aria-label', '已連結共享位置');
        head.appendChild(linked);
      }
      if (link || (kb.kind === 'shared' && !kb.problem)) head.appendChild(lockButton(kb));
      main.append(head, node('span', 'kb-path mono', kb.target));
      if (outdated) main.appendChild(node('span', 'kb-update', `這個知識庫是用比較新的 Deska 建立的（格式第 ${kb.needsUpdate} 版），你的版本（${myVersion}）讀不了。請更新 Deska 再使用；更新前它不會出現在回答裡，其他知識庫不受影響。`));
      else if (kb.problem) main.appendChild(node('span', 'hint', kb.problem));
      else if (kb.note) main.appendChild(node('span', 'hint', kb.note));

      if (kb.sources) {
        // 這個知識庫裡入庫過哪些原始檔（已經合併的）。
        const line = node('div', 'kb-sources');
        line.appendChild(node('span', 'num', DeskaSources.summaryText(kb.sources)));
        if (kb.sources.count > 0) {
          const view = node('button', 'btn btn-ghost btn-sm', '查看來源');
          view.type = 'button';
          view.addEventListener('click', () => DeskaSources.open(kb.target, kb.title || kb.name));
          line.appendChild(view);
        }
        main.appendChild(line);
      }
      if (link) main.appendChild(syncLine(kb));

      const actions = node('div', 'kb-actions');
      // 常用的留在外面（更新、取得可編輯的複本、分享），其餘收進「⋯」。
      const more = [];
      if (outdated) {
        actions.appendChild(action('btn-secondary', 'i-info', '怎麼更新', '到「關於與支援」看目前的版本', () => selectTab('about')));
      }
      if (kb.kind === 'shared' && !kb.problem) {
        actions.appendChild(action('btn-secondary', 'i-lock', kb.keyed ? '輸入金鑰來編輯' : '取得可編輯的複本', '', () => openUnlock(kb)));
      }
      if (link && link.behind > 0) {
        const both = link.ahead > 0;
const pull = action('btn-primary', 'i-download', both ? '更新並合併' : '更新', link.busy || (both ? '兩邊各自有新的變更：會開一筆合併，完成後等你確認' : `取得共享位置的 ${link.behind} 筆新變更`), () => pullChanges(kb, pull));
        if (link.busy) pull.setAttribute('aria-disabled', 'true');
        actions.appendChild(pull);
      }
      if (link && link.ahead > 0) {
        const locked = link.key === 'locked';
        more.push({ label: '推送變更', tip: locked ? '要先輸入維護金鑰才能推送' : `把 ${link.ahead} 筆變更推送到共享位置`, disabled: locked, run: () => openPush(kb) });
      }
      if (kb.kind === 'local' && kb.name && !kb.problem && !link) {
        actions.appendChild(action('btn-secondary', 'i-upload', '分享', '放上共享資料夾，讓其他人也能使用', () => openShare(kb)));
      }
      more.push({ label: '移除', tip: '只從清單移除，不會刪除知識庫的檔案', run: async () => {
        const outcome = await Deska.call('kb_remove', kb.target);
        SAM.toast(outcome.ok ? `已從清單移除 ${kb.name || kb.target}` : outcome.message, outcome.ok ? 3600 : 10000);
        refreshKnowledgeBases();
      } });
      if (kb.kind === 'local' && kb.name && !kb.problem) {
        more.push({ label: '刪除', tip: '刪除整個知識庫資料夾（會先請你確認）', danger: true, run: () => openDelete(kb) });
      }
      actions.appendChild(moreMenu(more, kb.title || kb.name || kb.target));

      input.addEventListener('change', async () => {
        input.disabled = true;
        const outcome = await Deska.call('kb_set_enabled', kb.target, input.checked);
        SAM.toast(outcome.ok ? (input.checked ? `已掛載 ${kb.name || kb.target}` : `已停止掛載 ${kb.name || kb.target}`) : outcome.message, outcome.ok ? 3600 : 10000);
        refreshKnowledgeBases();
      });
      item.append(toggle, main, actions);
      list.appendChild(item);
    });
  }

  // 「⋯」選單：每列比較少用的動作。
  function moreMenu(entries, name) {
    const wrap = node('div', 'menu-wrap');
    const trigger = node('button', 'btn btn-ghost btn-icon btn-sm kb-more');
    trigger.type = 'button';
    trigger.innerHTML = '<svg class="icon"><use href="#i-more"/></svg>';
    trigger.setAttribute('aria-label', `${name} 的其他動作`);
    trigger.setAttribute('aria-haspopup', 'menu');
    const menu = node('div', 'menu');
    menu.setAttribute('role', 'menu');
    for (const entry of entries) {
      const button = node('button', entry.danger ? 'is-danger' : '', entry.label);
      button.type = 'button';
      button.setAttribute('role', 'menuitem');
      if (entry.tip) button.title = entry.tip;
      if (entry.disabled) button.setAttribute('aria-disabled', 'true');
      button.addEventListener('click', () => {
        if (entry.disabled) { SAM.toast(entry.tip, 6000); return; }
        wrap.classList.remove('is-open');
        entry.run();
      });
      menu.appendChild(button);
    }
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      const open = !wrap.classList.contains('is-open');
      document.querySelectorAll('.menu-wrap.is-open').forEach((other) => other.classList.remove('is-open'));
      wrap.classList.toggle('is-open', open);
      trigger.setAttribute('aria-expanded', String(open));
    });
    wrap.append(trigger, menu);
    return wrap;
  }

  function action(tone, icon, label, tip, onClick) {
    const button = node('button', `btn ${tone} btn-sm`);
    button.type = 'button';
    button.innerHTML = `<svg class="icon"><use href="#${icon}"/></svg>`;
    button.appendChild(node('span', '', label));
    if (tip) button.setAttribute('data-tip', tip);
    button.addEventListener('click', () => { if (button.getAttribute('aria-disabled') !== 'true') onClick(); });
    return button;
  }

  // 鎖：鎖著表示要輸入維護金鑰才能編輯；打開表示這台電腦可以加內容與推送。
  function lockButton(kb) {
    const open = kb.kind === 'local' && kb.link.key !== 'locked';
    const button = node('button', 'kb-lock' + (open ? '' : ' is-locked'));
    button.type = 'button';
    button.innerHTML = `<svg class="icon"><use href="#${open ? 'i-unlock' : 'i-lock'}"/></svg>`;
    const tip = kb.kind === 'shared' ? (kb.keyed ? '唯讀。輸入維護金鑰就能編輯' : '唯讀。取回可編輯的複本就能編輯')
      : kb.link.key === 'locked' ? '還沒解鎖。輸入維護金鑰才能加內容與推送'
        : kb.link.key === 'unlocked' ? '已解鎖：可以加內容與推送' : '這個共享位置沒有設定維護金鑰';
    button.setAttribute('data-tip', tip);
    button.setAttribute('aria-label', tip);
    button.addEventListener('click', () => (open ? openRenew(kb) : openUnlock(kb)));
    return button;
  }

  // 和共享位置的差距：幾筆還沒推送、共享位置有幾筆新的、連不連得上。
  function syncLine(kb) {
    const link = kb.link;
    const line = node('div', 'kb-sync');
    const parts = [];
    if (link.behind > 0 && link.ahead > 0) parts.push(`本機與共享位置各自有新的變更（本機 ${link.ahead} 筆、共享位置 ${link.behind} 筆）`);
    else if (link.behind > 0) parts.push(`共享位置有 ${link.behind} 筆新變更`);
    else if (link.ahead > 0) parts.push(`有 ${link.ahead} 筆變更尚未推送`);
    else parts.push('和共享位置一致');
    if (link.reachable === false) parts.push('目前連不到共享位置，這是上次知道的狀態');
    if (link.key === 'locked') parts.push('尚未解鎖');
    line.appendChild(node('span', '', parts.join('；')));
    return line;
  }

  function showKey(title, intro, key, path) {
    el('dlg-key-t').textContent = title;
    el('key-intro').textContent = intro;
    el('key-value').textContent = key;
    el('key-mount').hidden = !path;
    el('key-path').textContent = path || '';
    SAM.openDialog('dlg-key');
  }
  el('key-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(el('key-value').textContent); SAM.toast('已複製金鑰'); }
    catch (err) { SAM.toast('無法自動複製，請直接選取金鑰複製', 7000); }
  });

  // ---- 分享 ----

  let shareTarget = null;

  function sharePath() {
    const folder = el('share-folder').value.trim().replace(/^"|"$/g, '');
    if (!folder) return '';
    if (/\.git$/i.test(folder)) return folder;
    const slash = folder.includes('/') && !folder.includes('\\') ? '/' : '\\';
    return folder.replace(/[\\/]+$/, '') + slash + shareTarget.name + '.git';
  }
  function openShare(kb) {
    shareTarget = kb;
    el('share-title').textContent = kb.title || kb.name;
    el('share-folder').value = '';
    el('share-path').textContent = '';
    el('share-trust').checked = false;
    showError('share', '');
    SAM.openDialog('dlg-share');
    el('share-folder').focus();
  }
  el('share-folder').addEventListener('input', () => { el('share-path').textContent = sharePath(); });
  el('share-browse').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) { el('share-folder').value = picked; el('share-path').textContent = sharePath(); }
  });
  el('share-submit').addEventListener('click', () => busy(el('share-submit'), async () => {
    const outcome = await Deska.call('kb_share', shareTarget.target, el('share-folder').value, el('share-trust').checked);
    if (!outcome.ok) { showError('share', outcome.message); return; }
    SAM.closeDialog(el('dlg-share'));
    await refreshKnowledgeBases();
    if (outcome.key) showKey('已分享，這是維護金鑰', `「${shareTarget.title || shareTarget.name}」已經放上共享資料夾。`, outcome.key, outcome.path);
    else SAM.toast(outcome.message + '。這個共享位置原本就有內容，沿用它原本的維護金鑰。', 9000);
  }));

  // ---- 更新、推送 ----

  async function pullChanges(kb, button) {
    await busy(button, async () => {
      const outcome = await Deska.call('kb_pull', kb.target);
      SAM.toast(outcome.message, outcome.ok ? 5000 : 14000);
      await refreshKnowledgeBases();
    });
  }

  let pushTarget = null;
  function openPush(kb) {
    pushTarget = kb;
    el('push-title').textContent = kb.title || kb.name;
    el('push-count').textContent = String(kb.link.ahead);
    el('push-origin').textContent = kb.link.origin;
    showError('push', '');
    SAM.openDialog('dlg-push');
  }
  el('push-submit').addEventListener('click', () => busy(el('push-submit'), async () => {
    const outcome = await Deska.call('kb_push', pushTarget.target);
    if (!outcome.ok) { showError('push', outcome.message); await refreshKnowledgeBases(); return; }
    SAM.closeDialog(el('dlg-push'));
    SAM.toast(outcome.message, 6000);
    await refreshKnowledgeBases();
  }));

  // ---- 換一把新的維護金鑰 ----

  let renewTarget = null;
  function openRenew(kb) {
    renewTarget = kb;
    const has = kb.link.key === 'unlocked';
    el('renew-intro').textContent = has ? '這台電腦已經解鎖，可以加內容與推送。金鑰外流或有人不再維護時，可以換一把新的。'
      : '這個共享位置還沒有設定維護金鑰，現在任何取得複本的人都能推送。可以替它設定一把。';
    el('renew-warn').hidden = !has;
    el('renew-submit').textContent = has ? '換一把新的金鑰' : '設定維護金鑰';
    showError('renew', '');
    SAM.openDialog('dlg-renew');
  }
  el('renew-submit').addEventListener('click', () => busy(el('renew-submit'), async () => {
    const outcome = await Deska.call('kb_key_new', renewTarget.target);
    if (!outcome.ok) { showError('renew', outcome.message); return; }
    SAM.closeDialog(el('dlg-renew'));
    await refreshKnowledgeBases();
    showKey('新的維護金鑰', '舊的金鑰已經失效。', outcome.key, '');
  }));

  // ---- 建立新的知識庫 ----

  let createLevel = 'internal';
  let createFolderEdited = false;
  let createDefaults = { home: '', owner: '', identity: { name: '', email: '' } };
  let createdPath = '';

  function showError(prefix, message) {
    el(`${prefix}-error`).hidden = !message;
    el(`${prefix}-error-text`).textContent = message || '';
  }

  function suggestedFolder() {
    const separator = createDefaults.home.includes('\\') ? '\\' : '/';
    const name = el('c-name').value.trim();
    return name ? `${createDefaults.home}${separator}${name}` : createDefaults.home;
  }

  el('kb-create-open').addEventListener('click', async () => {
    createDefaults = await Deska.call('kb_create_defaults');
    for (const id of ['c-name', 'c-title', 'c-description', 'c-category', 'c-git-name', 'c-git-email']) el(id).value = '';
    el('c-owner').value = createDefaults.owner;
    createFolderEdited = false;
    el('c-folder').value = suggestedFolder();
    el('c-git').hidden = Boolean(createDefaults.identity.name && createDefaults.identity.email);
    el('c-git-name').value = createDefaults.identity.name;
    el('c-git-email').value = createDefaults.identity.email;
    showError('c', '');
    el('c-similar').hidden = true;
    SAM.openDialog('dlg-create');
    el('c-name').focus();
  });
  el('c-name').addEventListener('input', () => { if (!createFolderEdited) el('c-folder').value = suggestedFolder(); });
  el('c-folder').addEventListener('input', () => { createFolderEdited = true; });
  el('c-level').addEventListener('change', (event) => { createLevel = event.detail; });
  el('c-browse').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) { el('c-folder').value = picked; createFolderEdited = true; }
  });
  el('c-submit').addEventListener('click', () => busy(el('c-submit'), async () => {
    const needsIdentity = !el('c-git').hidden;
    const outcome = await Deska.call('kb_create', {
      folder: el('c-folder').value, name: el('c-name').value, title: el('c-title').value, description: el('c-description').value,
      owner: el('c-owner').value, category: el('c-category').value, confidentiality: createLevel,
      gitName: needsIdentity ? el('c-git-name').value : '', gitEmail: needsIdentity ? el('c-git-email').value : '',
    });
    if (!outcome.ok) { showError('c', outcome.message); return; }
    SAM.closeDialog(el('dlg-create'));
    createdPath = outcome.path;
    el('created-path').textContent = createdPath;
    await refreshKnowledgeBases();
    SAM.openDialog('dlg-created');
  }));
  el('created-schema').addEventListener('click', async () => {
    const separator = createdPath.includes('\\') ? '\\' : '/';
    const opened = await Deska.call('open_path', `${createdPath}${separator}SCHEMA.md`);
    if (!opened) SAM.toast(`無法自動開啟，請自己到 ${createdPath} 開啟 SCHEMA.md`, 9000);
  });
  el('created-add').addEventListener('click', () => Deska.call('open_add'));

  // ---- 刪除本機知識庫 ----
  // 刪除是救不太回來的動作：先顯示會刪掉什麼，並要求親手輸入代號，「刪除知識庫」按鈕才能按。

  let deleteTarget = null;
  let deleteExpected = '';

  async function openDelete(kb) {
    const info = await Deska.call('kb_delete_info', kb.target);
    if (!info.ok) { SAM.toast(info.message, 9000); return; }
    deleteTarget = kb.target;
    deleteExpected = info.name;
    el('delete-title').textContent = info.title;
    el('delete-path').textContent = info.path;
    el('delete-counts').textContent = `${info.pages} 個頁面，${info.sources} 份原始來源`;
    el('delete-recycle').textContent = info.recycle ? '資料夾會移到資源回收筒。' : '';
    el('delete-unpushed').hidden = !info.unpushed;
    if (info.unpushed) el('delete-unpushed-text').textContent = `有 ${info.unpushed.count} 筆變更還沒推送到共享位置，刪除後這些變更就沒有了。`;
    el('delete-blocked').hidden = !info.blocked;
    el('delete-blocked-text').textContent = info.blocked || '';
    el('delete-confirm-field').hidden = Boolean(info.blocked);
    el('delete-expected').textContent = info.name;
    el('delete-name').value = '';
    el('delete-submit').disabled = true;
    showError('delete', '');
    SAM.openDialog('dlg-delete');
    if (!info.blocked) el('delete-name').focus();
  }

  el('delete-name').addEventListener('input', () => {
    el('delete-submit').disabled = el('delete-name').value.trim() !== deleteExpected || !el('delete-blocked').hidden;
  });
  el('delete-submit').addEventListener('click', () => busy(el('delete-submit'), async () => {
    const outcome = await Deska.call('kb_delete', deleteTarget, el('delete-name').value);
    if (!outcome.ok) { showError('delete', outcome.message); await refreshKnowledgeBases(); return; }
    SAM.closeDialog(el('dlg-delete'));
    SAM.toast(outcome.message, 8000);
    await refreshKnowledgeBases();
  }));

  // ---- 輸入維護金鑰：本機複本是解鎖；共享知識庫是取回可編輯的複本 ----

  let unlockTarget = null;

  function openUnlock(kb) {
    unlockTarget = kb;
    const shared = kb.kind === 'shared';
    const needsKey = shared ? Boolean(kb.keyed) : true;
    el('dlg-unlock-t').textContent = needsKey ? '輸入維護金鑰' : '取得可編輯的複本';
    el('unlock-intro').textContent = shared
      ? (needsKey ? '這個共享知識庫是唯讀的。輸入維護金鑰後，會取回一份可編輯的複本到這台電腦，之後就能加內容；問答會改讀這份複本。'
        : '這個共享知識庫是唯讀的，而且沒有設定維護金鑰。取回一份到這台電腦後，就可以加內容；問答會改讀這份複本。')
      : '這個共享知識庫有維護金鑰。輸入之後，這台電腦才能加內容與推送。';
    el('unlock-key-field').hidden = !needsKey;
    el('unlock-clone').hidden = !shared;
    el('unlock-key').value = '';
    el('unlock-folder').value = kb.cloneFolder || '';
    el('unlock-trust').checked = false;
    el('unlock-submit').textContent = shared ? (needsKey ? '解鎖並取回複本' : '取回複本') : '解鎖';
    showError('unlock', '');
    SAM.openDialog('dlg-unlock');
    if (needsKey) el('unlock-key').focus();
  }

  el('unlock-browse').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) el('unlock-folder').value = picked;
  });
  el('unlock-submit').addEventListener('click', () => busy(el('unlock-submit'), async () => {
    const outcome = await Deska.call('kb_unlock', unlockTarget.target, el('unlock-key').value, el('unlock-folder').value, el('unlock-trust').checked);
    if (!outcome.ok) { showError('unlock', outcome.message); return; }
    SAM.closeDialog(el('dlg-unlock'));
    SAM.toast(outcome.message, 6000);
    await refreshKnowledgeBases();
  }));

  async function refreshKnowledgeBases() {
    renderKnowledgeBases(await Deska.call('kb_list'));
  }

  // ---- 團隊知識庫：共享位置上有哪些知識庫 ----

  let team = { roots: [], entries: [], problems: [], scanning: false };

  function renderTeam(state) {
    team = state;
    const roots = el('team-roots');
    roots.textContent = '';
    state.roots.forEach((root) => {
      const row = node('li');
      const remove = node('button', 'btn btn-ghost btn-icon btn-sm');
      remove.type = 'button';
      remove.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
      remove.setAttribute('aria-label', `移除共享位置 ${root}`);
      remove.setAttribute('data-tip', '不再列出這個位置的知識庫（不會刪除任何東西）');
      remove.addEventListener('click', async () => renderTeam(await Deska.call('team_set_roots', team.roots.filter((item) => item !== root))));
      row.append(node('span', 'mono', root), remove);
      roots.appendChild(row);
    });
    el('team-problems').hidden = state.problems.length === 0;
    el('team-problems-text').textContent = state.problems.join(' ');
    el('team-refresh').hidden = state.roots.length === 0;
    const ready = state.entries.filter((entry) => entry.ok);
    el('team-count').textContent = state.scanning ? '掃描中…' : state.roots.length > 0 ? `${ready.length} 個知識庫，已加入 ${ready.filter((entry) => entry.mounted).length} 個` : '';
    el('team-search-field').hidden = ready.length === 0;
    el('kb-view-team').textContent = state.roots.length > 0 ? String(ready.length) : '';
    drawTeamList();
  }

  // 模糊比對：每個詞都要對得上才算。分數越高越像（完全包含 3、不分底線連字號 2、差一兩個字母或中文大致相同 1）。
  function editDistance(a, b, limit) {
    if (Math.abs(a.length - b.length) > limit) return limit + 1;
    let row = Array.from({ length: b.length + 1 }, (_, index) => index);
    for (let i = 1; i <= a.length; i += 1) {
      const next = [i];
      for (let j = 1; j <= b.length; j += 1) next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      row = next;
    }
    return row[b.length];
  }
  const compact = (text) => text.replace(/[^a-z0-9\u4e00-\u9fff]/g, '');
  function wordScore(word, text, squeezed, tokens) {
    if (text.includes(word)) return 3;
    const tight = compact(word);
    if (!tight) return 0;
    if (squeezed.includes(tight)) return 2;
    if (/^[a-z0-9]+$/.test(tight)) {
      if (tight.length < 4) return 0;
      const limit = tight.length >= 8 ? 2 : 1;
      // 打到一半也算：拿檔名裡每個詞的前段來比。
      return tokens.some((token) => editDistance(tight, token, limit) <= limit || (token.length > tight.length && editDistance(tight, token.slice(0, tight.length), limit) <= limit)) ? 1 : 0;
    }
    if (tight.length < 3) return 0;
    let same = 0;
    for (let index = 0; index < tight.length - 1; index += 1) if (squeezed.includes(tight.slice(index, index + 2))) same += 1;
    return same / (tight.length - 1) >= 0.5 ? 1 : 0;
  }
  function fuzzyScore(words, source) {
    const text = source.toLowerCase();
    const squeezed = compact(text);
    const tokens = text.split(/[^a-z0-9]+/).filter(Boolean);
    let total = 0;
    for (const word of words) {
      const score = wordScore(word, text, squeezed, tokens);
      if (score === 0) return 0;
      total += score;
    }
    return total;
  }

  function drawTeamList() {
    const list = el('team-list');
    list.textContent = '';
    const words = el('team-search').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    // 搜尋同時比知識庫本身（名稱、說明…）和它入庫過的檔名；檔名有對到的列在那一筆底下，最像的排前面。
    const hits = new Map();
    let shown = team.entries;
    if (words.length > 0) {
      const ranked = [];
      team.entries.forEach((entry) => {
        const own = fuzzyScore(words, [entry.title, entry.name, entry.description, entry.owner, entry.category, entry.path].join(' '));
        const best = (list) => list.filter((item) => item.score > 0).sort((a, b) => b.score - a.score);
        const files = best((entry.files || []).map((file) => ({ text: file, score: fuzzyScore(words, file) })));
        // 頁面：比標題、代號，和整理時寫的關鍵字與別名。
        const topics = best((entry.topics || []).map((topic) => ({ text: topic.title || topic.id, score: fuzzyScore(words, [topic.title, topic.id, ...topic.words].join(' ')) })));
        if (own === 0 && files.length === 0 && topics.length === 0) return;
        hits.set(entry, { files: files.map((item) => item.text), topics: topics.map((item) => item.text) });
        ranked.push({ entry, score: Math.max(own, files.length > 0 ? files[0].score : 0, topics.length > 0 ? topics[0].score : 0) });
      });
      shown = ranked.sort((a, b) => b.score - a.score).map((item) => item.entry);
    }
    if (words.length > 0 && shown.length === 0) list.appendChild(node('li', 'kb-item muted', '沒有符合的知識庫，也沒有哪個知識庫收過檔名相近的文件。'));
    shown.forEach((entry) => {
      const item = node('li', 'kb-item');
      const main = node('div', 'kb-main');
      const actions = node('div', 'kb-actions');
      if (!entry.ok) {
        main.append(node('span', 'kb-path mono', entry.path), node('span', 'hint', entry.problem));
        if (entry.untrusted) {
          const trust = node('button', 'btn btn-secondary btn-sm', '信任這個位置');
          trust.type = 'button';
          trust.addEventListener('click', () => busy(trust, async () => {
            const outcome = await Deska.call('team_trust', entry.path);
            if (!outcome.ok) SAM.toast(outcome.message, 9000);
            renderTeam(outcome.state);
          }));
          actions.appendChild(trust);
        }
        item.append(main, actions);
        list.appendChild(item);
        return;
      }
      const head = node('div', 'row');
      head.append(node('b', '', entry.title || entry.name), node('span', 'tag mono', entry.name));
      if (entry.category) head.appendChild(node('span', 'tag', entry.category));
      if (entry.mounted) head.appendChild(node('span', 'status ok', '已加入'));
      main.appendChild(head);
      if (entry.description) main.appendChild(node('span', '', entry.description));
      // 人寫的說明通常只有一句；這一行從頁面的分類算出來，看得出實際收了什麼。
      if ((entry.covers || []).length > 0) {
        const covers = entry.covers.slice(0, 6).map(([category, count]) => `${category}（${count} 頁）`).join('、');
        main.appendChild(node('span', 'hint', `涵蓋：${covers}${entry.covers.length > 6 ? ` 等 ${entry.covers.length} 類` : ''}`));
      }
      const line = node('div', 'kb-sources');
      const facts = [entry.owner ? `擁有者 ${entry.owner}` : '', DeskaSources.summaryText({ count: entry.count, pages: entry.pages, last: entry.last })].filter(Boolean);
      line.appendChild(node('span', 'num', facts.join('　')));
      if (entry.count > 0) {
        const view = node('button', 'btn btn-ghost btn-sm', '查看來源');
        view.type = 'button';
        view.addEventListener('click', () => DeskaSources.open(entry.path, entry.title || entry.name, 'team_sources'));
        line.appendChild(view);
      }
      const found = hits.get(entry) || { files: [], topics: [] };
      if (found.topics.length > 0) {
        const box = node('div', 'stack');
        box.appendChild(node('span', 'hint', `有 ${found.topics.length} 頁相關：`));
        const names = node('ul', 'team-hits');
        found.topics.slice(0, 5).forEach((title) => names.appendChild(node('li', '', title)));
        box.appendChild(names);
        if (found.topics.length > 5) box.appendChild(node('span', 'hint', `還有 ${found.topics.length - 5} 頁。`));
        main.appendChild(box);
      }
      if (found.files.length > 0) {
        const box = node('div', 'stack');
        box.appendChild(node('span', 'hint', `收過 ${found.files.length} 份檔名相近的文件：`));
        const names = node('ul', 'team-hits mono');
        found.files.slice(0, 5).forEach((file) => names.appendChild(node('li', '', file)));
        box.appendChild(names);
        if (found.files.length > 5) box.appendChild(node('span', 'hint', `還有 ${found.files.length - 5} 份，按「查看來源」看全部。`));
        main.appendChild(box);
      }
      main.append(line, node('span', 'kb-path mono', entry.path));
      if (!entry.mounted) {
        const add = node('button', 'btn btn-secondary btn-sm', '加入');
        add.type = 'button';
        add.setAttribute('data-tip', '掛載這個知識庫，問答時就查得到（唯讀）');
        add.addEventListener('click', () => busy(add, async () => {
          const outcome = await Deska.call('kb_add', entry.path, false);
          if (!outcome.ok) { SAM.toast(outcome.message, 9000); return; }
          SAM.toast(`已加入「${entry.title || entry.name}」`);
          await refreshKnowledgeBases();
          renderTeam(await Deska.call('team_state'));
        }));
        actions.appendChild(add);
      }
      item.append(main, actions);
      list.appendChild(item);
    });
  }

  el('team-add').addEventListener('click', () => busy(el('team-add'), async () => {
    const root = el('team-root').value.trim();
    if (!root) { SAM.toast('請先填入共享資料夾的路徑'); return; }
    el('team-root').value = '';
    renderTeam(await Deska.call('team_set_roots', [...team.roots, root]));
  }));
  el('team-browse').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) el('team-root').value = picked;
  });
  el('team-refresh').addEventListener('click', async () => renderTeam(await Deska.call('team_refresh')));
  el('team-search').addEventListener('input', drawTeamList);
  Deska.on('team', renderTeam);

  // 建立知識庫前，先看團隊是不是已經有相近的。
  let similarTimer = 0;
  function checkSimilar() {
    clearTimeout(similarTimer);
    similarTimer = setTimeout(async () => {
      const result = await Deska.call('kb_similar', { name: el('c-name').value, title: el('c-title').value, description: el('c-description').value, category: el('c-category').value });
      const list = el('c-similar-list');
      list.textContent = '';
      for (const entry of result.similar) {
        const row = node('li');
        row.append(node('b', '', entry.title || entry.name), node('span', 'muted', `　${[entry.description, entry.owner ? `擁有者 ${entry.owner}` : ''].filter(Boolean).join('　')}`));
        // 名稱和說明看不出關係時，說明是哪幾頁、哪份檔案對到的。
        const why = entry.pages.length > 0 ? `有這些頁面：${entry.pages.join('、')}` : entry.files.length > 0 ? `收過 ${entry.files.join('、')}` : '';
        if (why) row.appendChild(node('span', 'hint', why));
        list.appendChild(row);
      }
      el('c-similar').hidden = result.similar.length === 0;
    }, 350);
  }
  for (const id of ['c-name', 'c-title', 'c-description', 'c-category']) el(id).addEventListener('input', checkSimilar);

  el('kb-add').addEventListener('click', () => busy(el('kb-add'), async () => {
    const field = el('kb-path-field');
    const outcome = await Deska.call('kb_add', el('kb-path').value, el('kb-trust').checked);
    field.classList.toggle('is-error', !outcome.ok);
    el('kb-path-hint').textContent = outcome.ok
      ? '本機知識庫填資料夾（裡面有 kb.json）；共享知識庫填共享資料夾上 .git 結尾的路徑。'
      : outcome.message;
    if (outcome.ok) {
      el('kb-path').value = '';
      el('kb-trust').checked = false;
      SAM.toast('已加入知識庫');
      await refreshKnowledgeBases();
    }
  }));

  el('kb-browse').addEventListener('click', async () => {
    const picked = await Deska.call('kb_browse');
    if (picked) el('kb-path').value = picked;
  });

  // ---- 加入檔案與右鍵選單 ----

  function showContextMenu(status) {
    el('menu-toggle').checked = status.installed;
    el('menu-toggle').disabled = !status.supported;
    if (!status.supported) el('menu-hint').textContent = '右鍵選單只支援 Windows。';
    if (status.error) SAM.toast(status.error, 10000);
  }

  // 入庫概況：離開「加入我的知識庫」視窗後，在這裡也看得到進度，並可以回去看詳細內容。
  function showIngest(summary) {
    const badge = el('ingest-badge');
    const parts = [];
    if (summary.working > 0) parts.push(`整理中 ${summary.working}`);
    if (summary.queued > 0) parts.push(`排隊中 ${summary.queued}`);
    if (summary.stopped > 0) parts.push(`已停止 ${summary.stopped}`);
    if (summary.ready > 0) parts.push(`等你確認合併 ${summary.ready}`);
    if (summary.failed > 0) parts.push(`沒有完成 ${summary.failed}`);
    badge.className = 'status ' + (summary.ready > 0 ? 'ok' : summary.working > 0 ? 'info' : summary.failed > 0 ? 'bad' : summary.stopped > 0 ? 'warn' : '');
    badge.textContent = parts.length > 0 ? parts.join('、') : '目前沒有整理中的工作';
    el('ingest-step').textContent = summary.step || '';
  }

  el('open-add').addEventListener('click', () => Deska.call('open_add'));
  el('open-progress').addEventListener('click', () => Deska.call('open_add'));
  Deska.on('ingest-summary', showIngest);
  // 背景連到共享位置查到新的狀態（例如有人推送了新變更）：重畫清單。
  Deska.on('kb-changed', () => refreshKnowledgeBases());
  el('menu-toggle').addEventListener('change', async () => {
    const status = await Deska.call('context_menu', el('menu-toggle').checked);
    showContextMenu(status);
    if (!status.error) SAM.toast(status.installed ? '已加入右鍵選單' : '已從右鍵選單移除');
  });

  // ---- 知識庫分頁的版面：我的／團隊的，加入現有的位置 ----

  function showKbView(view) {
    el('kb-mine').hidden = view !== 'mine';
    el('kb-team').hidden = view !== 'team';
    for (const button of el('kb-view').querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.value === view));
  }
  el('kb-view').addEventListener('change', (event) => showKbView(event.detail));
  function showAddPanel(open) {
    el('kb-add-panel').hidden = !open;
    el('kb-add-open').setAttribute('aria-expanded', String(open));
    if (open) { showKbView('mine'); el('kb-path').focus(); }
  }
  el('kb-add-open').addEventListener('click', () => showAddPanel(el('kb-add-panel').hidden));
  el('kb-add-close').addEventListener('click', () => showAddPanel(false));

  // ---- 關於與支援 ----

  const STATE_TEXT = { ok: ['ok', '正常'], bad: ['bad', '要處理'], off: ['', '沒有用到'] };
  let versionText = '';
  let statusLoaded = false;

  function drawStatus(rows) {
    const list = el('status-list');
    list.textContent = '';
    for (const row of rows) {
      const item = node('li');
      const [tone, label] = STATE_TEXT[row.state] || STATE_TEXT.bad;
      item.append(node('b', '', row.title), node('span', `status ${tone}`, label), node('span', 'detail', row.detail));
      if (row.fix) item.appendChild(node('span', 'fix', `怎麼處理：${row.fix}`));
      list.appendChild(item);
    }
    const bad = rows.filter((row) => row.state === 'bad').length;
    el('status-summary').textContent = bad > 0 ? `${bad} 項要處理` : '都正常';
  }

  async function checkStatus() {
    statusLoaded = true;
    el('status-summary').textContent = '檢查中，模型連線要等幾秒…';
    const result = await Deska.call('support_status');
    if (!result.ok) { el('status-summary').textContent = ''; SAM.toast(result.message || '檢查失敗', 9000); return; }
    drawStatus(result.rows);
  }

  async function loadAbout() {
    const info = await Deska.call('support_about');
    if (!info.ok) return;
    versionText = info.versionText;
    el('about-version').textContent = info.version;
    el('about-format').textContent = `第 ${info.kbFormat} 版`;
    el('about-install').textContent = info.installDir;
    el('about-data').textContent = info.dataDir;
  }

  el('tabbtn-about').addEventListener('click', () => { if (!statusLoaded) checkStatus(); });
  el('status-check').addEventListener('click', () => busy(el('status-check'), checkStatus));
  el('about-copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(versionText); SAM.toast('已複製版本資訊'); } catch (err) { SAM.toast(versionText, 12000); }
  });
  el('diag-export').addEventListener('click', () => busy(el('diag-export'), async () => {
    el('diag-result').textContent = '整理中…';
    const result = await Deska.call('support_export');
    el('diag-result').textContent = result.message || (result.ok ? '已匯出' : '匯出失敗');
    if (!result.ok) SAM.toast(result.message || '匯出失敗', 10000);
  }));
  el('tour-restart').addEventListener('click', () => Deska.call('open_tour'));

  // ---- 啟動 ----

  function selectTab(name) {
    const button = el(`tabbtn-${name}`);
    if (button) button.click();
  }

  Deska.on('select-tab', (payload) => selectTab(payload.tab));
  Deska.on('state', showServiceProblems);
  Deska.ready
    .then(() => Deska.call('get_state'))
    .then((state) => { fill(state); if (state.initialTab) selectTab(state.initialTab); return refreshKnowledgeBases(); })
    .then(async () => renderTeam(await Deska.call('team_state')))
    .then(() => Deska.call('context_menu', null)).then(showContextMenu)
    .then(() => Deska.call('ingest_summary')).then(showIngest)
    .then(loadAbout)
    .catch((err) => SAM.toast(`讀取設定失敗：${err.message}`, 10000));
})();
