/*
 * 筆記的頁面（隨手記、筆記本、提醒視窗）與殼層之間的橋接。這些頁面只透過 window.api 和殼層溝通，
 * 對應殼層的 shell/deska/notes/bridge.py；Deska 其他頁面用的是 js/deska.js。
 *
 * 正常使用時頁面開在 pywebview 的視窗裡，呼叫走 window.pywebview.api，事件由殼層推送進來。
 * 頁面開在一般瀏覽器（python -m deska.devserver）時，呼叫走 HTTP，事件走事件流，功能相同。
 */
(function () {
  'use strict';
  const READY_TIMEOUT_MS = 15000;
  const isDev = location.protocol === 'http:' || location.protocol === 'https:';
  const handlers = new Map();

  // 由殼層呼叫。處理函式出錯不能影響其他處理函式。
  window.__notes = {
    emit(event, payload) {
      for (const handler of handlers.get(event) || []) {
        try {
          handler(payload);
        } catch (err) {
          console.error(err);
        }
      }
    },
  };
  const on = (event) => (handler) => {
    if (!handlers.has(event)) handlers.set(event, new Set());
    handlers.get(event).add(handler);
  };

  let ready;
  if (isDev) {
    const windowName = location.pathname.split('/').pop().replace('.html', '');
    new EventSource('/events?window=' + encodeURIComponent(windowName)).onmessage = (message) => {
      const { event, payload } = JSON.parse(message.data);
      window.__notes.emit(event, payload);
    };
    ready = Promise.resolve((name, args) =>
      fetch('/notes-api/' + name, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(args) }).then((r) => r.json())
    );
  } else {
    // 不在這裡設期限：背景程式啟動時可能十幾秒後才把方法放好。若在這裡逾時就判定失敗，這個視窗之後每一次呼叫都會失敗。
    // 等多久算太久由每一次呼叫自己決定（見 call）。
    ready = new Promise((resolve) => {
      const hasMethods = () => Boolean(window.pywebview && window.pywebview.api && Object.keys(window.pywebview.api).length > 0);
      const use = () => resolve((name, args) => {
        const method = window.pywebview.api[name];
        if (typeof method !== 'function') return Promise.reject(new Error('殼層沒有這個方法：' + name));
        return method(...args);
      });
      if (hasMethods()) return use();
      const poll = setInterval(() => { if (hasMethods()) done(); }, 250);
      function done() { clearInterval(poll); use(); }
      window.addEventListener('pywebviewready', done, { once: true });
    });
  }

  async function call(name, ...args) {
    const send = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Deska 的背景程式還沒準備好，請稍等幾秒再試一次。')), READY_TIMEOUT_MS);
      ready.then((value) => { clearTimeout(timer); resolve(value); }, (err) => { clearTimeout(timer); reject(err); });
    });
    const result = await send(name, args);
    if (!result || !result.ok) throw new Error((result && result.error) || '背景程式沒有回應');
    return result.data;
  }
  const method = (name) => (...args) => call(name, ...args);

  window.api = {
    listPages: method('list_pages'),
    addPage: method('add_page'),
    updatePage: method('update_page'),
    deletePage: method('delete_page'),
    rememberPage: method('remember_page'),

    requestOrganize: method('request_organize'),
    organize: method('organize'),
    remerge: method('remerge'),
    place: method('place'),
    commit: method('commit'),
    cancelOrganize: method('cancel_organize'),
    kbTargets: method('kb_targets'),
    addToKb: method('add_to_kb'),
    setAddAfterSave: method('set_add_after_save'),
    openKbProgress: method('open_kb_progress'),
    undo: method('undo'),

    listNotes: method('list_notes'),
    readNote: method('read_note'),
    noteStamp: method('note_stamp'),
    refine: method('refine'),
    writeNote: method('write_note'),
    deleteNote: method('delete_note'),
    revealNote: method('reveal_note'),
    search: method('search'),
    relocateNote: method('relocate_note'),
    renameCategory: method('rename_category'),
    revealCategory: method('reveal_category'),
    restoreTrash: method('restore_trash'),
    purgeTrash: method('purge_trash'),
    addAsset: method('add_asset'),
    viewImage: method('view_image'),

    assistantSend: method('assistant_send'),
    assistantStop: method('assistant_stop'),
    assistantSnapshot: method('assistant_snapshot'),
    assistantApply: method('assistant_apply'),
    assistantDiscard: method('assistant_discard'),
    assistantUndo: method('assistant_undo'),
    assistantForget: method('assistant_forget'),
    readClipboard: method('read_clipboard'),

    listAlerts: method('list_alerts'),
    addReminder: method('add_reminder'),
    updateReminder: method('update_reminder'),
    snoozeReminder: method('snooze_reminder'),
    deleteReminder: method('delete_reminder'),
    openReminder: method('open_reminder'),
    closeAlert: method('close_alert'),

    getConfig: method('get_config'),

    openNotebook: method('open_notebook'),
    openSettings: method('open_settings'),
    showSticky: method('show_sticky'),
    askKb: method('ask_kb'),
    openChat: method('open_chat'),
    openDataDir: method('open_data_dir'),
    openExternal: method('open_external'),
    hideSticky: method('hide_sticky'),
    stickyFocus: method('sticky_focus'),
    resizeSticky: method('resize_sticky'),

    onProgress: on('organize:progress'),
    onDataChanged: on('data:changed'),
    onStickyShown: on('sticky:shown'),
    onCommand: on('notebook:command'),
    onAssistantEvent: on('assistant:event'),
    onAssistantState: on('assistant:state'),

    // 筆記資料夾裡的圖片網址。視窗裡直接讀本機檔案；瀏覽器分頁由開發伺服器轉送。
    assetUrl(dataDir, file) {
      const name = String(file).split(/[\\/]/).pop();
      if (isDev) return '/data-assets/' + encodeURIComponent(name);
      const dir = String(dataDir).replace(/\\/g, '/').replace(/\/+$/, '');
      const path = `${dir}/assets/${name}`.split('/').map((part) => (/^[A-Za-z]:$/.test(part) ? part : encodeURIComponent(part))).join('/');
      if (dir.startsWith('//')) return 'file:' + path; // 網路磁碟：\\伺服器\資料夾
      return 'file://' + (path.startsWith('/') ? '' : '/') + path;
    },
  };
})();
