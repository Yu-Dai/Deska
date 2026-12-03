/* 聊天面板：把一段對話的事件畫成訊息，並處理追問、停止、對話紀錄。 */
(function () {
  'use strict';
  const DRAFT_RENDER_INTERVAL_MS = 120;
  const STICK_TO_BOTTOM_PX = 80;
  const ATTACHMENT_BLOCK = /<attachment name="([^"]*)"[^>]*>\n[\s\S]*?\n<\/attachment>/g;
  const ATTACHMENT_SAVED = /\[附件 (.+?) 共 \d+ 字元，已存到 workspace[^\]]*\]/g;
  const TURN_END_TEXT = {
    max_steps: '步數達到上限，還沒做完。可以請它繼續。',
    timeout: '執行時間達到上限，還沒做完。可以請它繼續。',
    token_budget: '用量達到上限，還沒做完。可以請它繼續。',
    interrupted: '已停止回答。',
  };
  const TOOL_LABELS = {
    wiki__GetWikiInfo: (input) => (input.kb ? `查看知識庫目錄：${input.kb}` : '查看有哪些知識庫'),
    wiki__SearchWiki: (input) => `搜尋知識庫：${input.terms || input.pattern || ''}`,
    wiki__ReadWiki: (input) => `閱讀頁面：${[].concat(input.pages || []).join('、')}`,
    wiki__FetchRaw: (input) => `查看原始來源：${input.path || ''}`,
    wiki__FetchImage: (input) => `查看圖片：${input.path || ''}`,
    // 查詢結果太長時會先存成暫存檔，模型再分段讀回來。這不是在讀你電腦上的其他檔案，所以不顯示路徑。
    read_file: (input) => (/tool-results/.test(input.path || '') ? '續讀較長的查詢結果' : `讀取附件：${String(input.path || '').split(/[\\/]/).pop()}`),
    list_dir: () => '列出附件',
  };

  const el = (id) => document.getElementById(id);
  const thread = el('thread');
  const scroll = el('scroll');
  const state = { sessionId: null, lastSeq: 0, running: false, loading: false, queue: [], imageBase: '', imageToken: '',
    draft: null, draftText: '', draftTimer: null, steps: new Map() };

  function node(tag, className, text) {
    const created = document.createElement(tag);
    if (className) created.className = className;
    if (text !== undefined) created.textContent = text;
    return created;
  }

  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'icon');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#' + name);
    svg.appendChild(use);
    return svg;
  }

  function nearBottom() {
    return scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < STICK_TO_BOTTOM_PX;
  }

  // 只有原本就在底部時才跟著捲動，使用者往上看舊訊息時不打斷。
  function append(child) {
    const stick = nearBottom();
    thread.appendChild(child);
    if (stick) scroll.scrollTop = scroll.scrollHeight;
    return child;
  }

  function images(refs) {
    const box = node('div', 'msg-images');
    for (const ref of refs) {
      const img = node('img');
      img.src = `${state.imageBase}${encodeURIComponent(ref.file)}?token=${encodeURIComponent(state.imageToken)}`;
      img.alt = '附圖';
      box.appendChild(img);
    }
    const wrap = node('div', 'msg');
    wrap.appendChild(box);
    return wrap;
  }

  // 點圖片或流程圖，在可以縮放的大視窗開啟。
  function openViewer(payload) {
    Deska.call('open_viewer', payload).then(() => {
      // 在瀏覽器裡開發時沒有殼層幫忙開視窗，改開新分頁。
      if (Deska.isMock) { try { localStorage.setItem('deska-view', JSON.stringify(payload)); } catch (err) { /* 忽略 */ } }
      if (Deska.isMock || Deska.isDev) window.open('viewer.html' + location.search.split('&')[0], 'deska-viewer');
    });
  }

  thread.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const diagram = target.closest('.diagram.is-zoomable');
    if (diagram) {
      const svg = diagram.querySelector('svg');
      if (svg) openViewer({ kind: 'svg', title: '圖表', content: svg.outerHTML });
      return;
    }
    if (target.tagName === 'IMG' && target.closest('.msg')) openViewer({ kind: 'image', title: target.alt || '圖片', content: target.src });
  });

  function showUser(event) {
    const names = [];
    const text = event.text
      .replace(ATTACHMENT_BLOCK, (match, name) => { names.push(name); return ''; })
      .replace(ATTACHMENT_SAVED, (match, name) => { names.push(name); return ''; })
      .trim();
    const bubble = node('div', 'msg-user', text);
    if (names.length > 0) {
      const chips = node('div', 'chips');
      for (const name of names) {
        const chip = node('span', 'chip');
        chip.append(icon('i-file'), node('span', 'chip-name', name));
        chips.appendChild(chip);
      }
      bubble.appendChild(chips);
    }
    if (event.images && event.images.length > 0) bubble.appendChild(images(event.images).firstChild);
    append(node('div', 'msg')).appendChild(bubble);
  }

  function endDraft() {
    clearTimeout(state.draftTimer);
    state.draftTimer = null;
    if (state.draft) state.draft.remove();
    state.draft = null;
    state.draftText = '';
  }

  function showDraft(text) {
    state.draftText += text;
    if (!state.draft) state.draft = append(node('div', 'msg md caret'));
    if (state.draftTimer) return;
    state.draftTimer = setTimeout(() => {
      state.draftTimer = null;
      if (!state.draft) return;
      const stick = nearBottom();
      DeskaRender.markdown(state.draft, state.draftText, { final: false });
      if (stick) scroll.scrollTop = scroll.scrollHeight;
    }, DRAFT_RENDER_INTERVAL_MS);
  }

  function showAssistant(event) {
    endDraft();
    if (event.text) {
      const block = append(node('div', 'msg md'));
      DeskaRender.markdown(block, event.text, { final: true }).then(() => { if (nearBottom()) scroll.scrollTop = scroll.scrollHeight; });
    }
    for (const call of event.toolCalls || []) {
      const describe = TOOL_LABELS[call.name];
      const input = call.input && typeof call.input === 'object' ? call.input : {};
      const row = node('div', 'step');
      row.append(icon('i-search'), node('span', 'step-text', describe ? describe(input) : `使用工具：${call.name}`));
      state.steps.set(call.id, append(row));
    }
  }

  function showToolResult(event) {
    const row = state.steps.get(event.callId);
    if (row) {
      row.replaceChild(icon(event.ok ? 'i-check' : 'i-alert'), row.firstChild);
      if (!event.ok) {
        row.classList.add('is-failed');
        row.querySelector('.step-text').textContent += '（沒有成功）';
      }
    }
    if (event.images && event.images.length > 0) append(images(event.images));
  }

  function showAlert(kind, text) {
    const box = node('div', 'alert ' + kind);
    box.append(icon(kind === 'info' ? 'i-info' : 'i-alert'), node('div', '', text));
    append(box);
  }

  function setRunning(running) {
    state.running = running;
    el('working').hidden = !running;
    el('composer').hidden = running;
  }

  function apply(event) {
    if (typeof event.seq === 'number') {
      if (event.seq <= state.lastSeq) return;
      state.lastSeq = event.seq;
    }
    switch (event.type) {
      case 'session.created': el('session-title').textContent = event.title || 'Deska'; break;
      case 'user.message': showUser(event); break;
      case 'turn.started': setRunning(true); break;
      case 'text.delta': showDraft(event.text); break;
      case 'assistant.message': showAssistant(event); break;
      case 'tool.result': showToolResult(event); break;
      case 'context.compacted': showAlert('info', '對話較長，較早的內容已整理成摘要。'); break;
      case 'error': showAlert('bad', `發生錯誤：${event.message}。請確認設定頁的模型 URL、金鑰與網路後再試一次。`); break;
      case 'turn.finished':
        endDraft();
        setRunning(false);
        if (TURN_END_TEXT[event.reason]) showAlert(event.reason === 'interrupted' ? 'info' : 'warn', TURN_END_TEXT[event.reason]);
        break;
      default: break;
    }
  }

  function reset(sessionId) {
    endDraft();
    thread.textContent = '';
    state.steps.clear();
    state.sessionId = sessionId;
    state.lastSeq = 0;
    state.queue = [];
    setRunning(false);
    el('empty').hidden = sessionId !== null;
    el('session-title').textContent = 'Deska';
    el('session-sub').textContent = sessionId ? '知識庫助理' : '新對話';
    composer.setPlaceholder(sessionId ? '繼續追問' : '問知識庫任何問題');
  }

  async function load(sessionId) {
    reset(sessionId);
    if (!sessionId) { composer.focus(); return; }
    state.loading = true;
    try {
      const snapshot = await Deska.call('load_session', sessionId);
      if (state.sessionId !== sessionId) return;
      if (!snapshot.ok) { showAlert('bad', snapshot.error); return; }
      state.imageBase = snapshot.imageBase;
      state.imageToken = snapshot.imageToken;
      for (const event of snapshot.events) apply(event);
      if (snapshot.draft) {
        showDraft(snapshot.draft);
        // 草稿已包含載入期間收到的片段，只補上有序號的事件。
        state.queue = state.queue.filter((event) => typeof event.seq === 'number');
      }
      for (const event of state.queue) apply(event);
      scroll.scrollTop = scroll.scrollHeight;
    } catch (err) {
      showAlert('bad', `讀取這段對話失敗：${err.message}`);
    } finally {
      state.loading = false;
      state.queue = [];
      composer.focus();
    }
  }

  const composer = DeskaComposer.create(el('composer'), {
    onSubmit: async (payload) => {
      const result = await Deska.call('submit', { ...payload, sessionId: state.sessionId, fromChat: true });
      if (!result.ok) throw new Error(result.error);
      if (result.sessionId !== state.sessionId) await load(result.sessionId);
    },
  });

  // ---- 對話紀錄 ----
  const STATUS_TEXT = { running: ['info', '進行中'], waiting_approval: ['info', '進行中'], interrupted: ['warn', '未完成'], idle: ['', ''] };

  async function openDrawer() {
    const list = el('drawer-list');
    list.textContent = '';
    el('drawer').hidden = false;
    const result = await Deska.call('list_sessions');
    if (!result.ok) { list.appendChild(node('li', 'muted', result.error)); return; }
    if (result.sessions.length === 0) { list.appendChild(node('li', 'muted', '還沒有對話。')); return; }
    for (const session of result.sessions) {
      const button = node('button', 'drawer-item');
      button.type = 'button';
      if (session.id === state.sessionId) button.setAttribute('aria-current', 'true');
      const meta = node('span');
      meta.appendChild(node('span', 'mono num', new Date(session.createdAt).toLocaleString('zh-TW', { hour12: false }).slice(0, -3)));
      const [tone, label] = STATUS_TEXT[session.status] || STATUS_TEXT.idle;
      if (label) meta.appendChild(node('span', 'status ' + tone, label));
      if (session.unread) meta.appendChild(node('span', 'status ok', '有新回覆'));
      button.append(node('b', '', session.title || '（沒有標題）'), meta);
      button.addEventListener('click', () => { el('drawer').hidden = true; load(session.id); });

      // 刪除要按兩次：先按垃圾桶，同一列變成確認，再按「刪除」才會真的刪，避免誤按。
      const item = node('li');
      const row = node('div', 'drawer-row');
      const trash = node('button', 'btn btn-ghost btn-icon btn-sm');
      trash.type = 'button';
      trash.setAttribute('aria-label', `刪除對話：${session.title || '沒有標題'}`);
      trash.setAttribute('data-tip', '刪除這段對話');
      trash.appendChild(icon('i-trash'));
      trash.addEventListener('click', () => {
        const confirm = node('div', 'drawer-confirm');
        const actions = node('div', 'row');
        const cancel = node('button', 'btn btn-secondary btn-sm', '保留');
        cancel.type = 'button';
        cancel.addEventListener('click', () => { confirm.replaceWith(row); });
        const erase = node('button', 'btn btn-danger btn-sm', '刪除');
        erase.type = 'button';
        erase.addEventListener('click', async () => {
          const result = await Deska.call('delete_session', session.id);
          if (!result.ok) { SAM.toast(result.message, 8000); confirm.replaceWith(row); return; }
          item.remove();
          if (session.id === state.sessionId) load(null);
          if (!list.querySelector('li')) list.appendChild(node('li', 'muted', '還沒有對話。'));
        });
        actions.append(cancel, erase);
        confirm.append(node('span', '', `刪除「${session.title || '沒有標題'}」？`), actions);
        row.replaceWith(confirm);
        cancel.focus();
      });
      row.append(button, trash);
      item.appendChild(row);
      list.appendChild(item);
    }
  }

  el('btn-history').addEventListener('click', () => (el('drawer').hidden ? openDrawer() : (el('drawer').hidden = true)));
  el('drawer-close').addEventListener('click', () => { el('drawer').hidden = true; });
  el('btn-new').addEventListener('click', () => load(null));
  el('btn-settings').addEventListener('click', () => Deska.call('open_settings', 'model'));
  el('empty-settings').addEventListener('click', () => Deska.call('open_settings', 'kb'));
  el('btn-stop').addEventListener('click', () => { if (state.sessionId) Deska.call('interrupt', state.sessionId); });

  Deska.on('open-session', (payload) => load(payload.sessionId));
  Deska.on('session-event', (payload) => {
    if (payload.sessionId !== state.sessionId) return;
    if (state.loading) state.queue.push(payload.event);
    else apply(payload.event);
  });
  Deska.ready.then(() => Deska.call('chat_ready')).then((initial) => load(initial && initial.sessionId ? initial.sessionId : null));
})();
