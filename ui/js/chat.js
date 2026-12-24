/* 聊天面板：把一段對話的事件畫成訊息，並處理追問、停止、對話紀錄。 */
(function () {
  'use strict';
  const DRAFT_RENDER_INTERVAL_MS = 120;
  const STICK_TO_BOTTOM_PX = 80;
  const ATTACHMENT_BLOCK = /<attachment name="([^"]*)"[^>]*>\n[\s\S]*?\n<\/attachment>/g;
  // 訊息以「/skill 名稱」開頭時，問答服務會把那個 skill 的說明附在訊息後面給模型看；畫面上只顯示用了哪一個。
  const SKILL_BLOCK = /<skill name="([^"]*)">\n[\s\S]*?\n<\/skill>/g;
  // 圖有問題、被退回重寫的那一次不算成品（見 agent/tools/artifact.ts）。
  const ARTIFACT_REJECTED = '但頁面有下面的問題';
  const ARTIFACT_FILE = /\.html?$/i;
  const ATTACHMENT_SAVED = /\[附件 (.+?) 共 \d+ 字元，已存到 workspace[^\]]*\]/g;
  const TURN_END_TEXT = {
    max_steps: '步數達到上限，還沒做完。可以請它繼續。',
    timeout: '執行時間達到上限，還沒做完。可以請它繼續。',
    token_budget: '用量達到上限，還沒做完。可以請它繼續。',
    interrupted: '已停止回答。',
  };
  const TOOL_LABELS = {
    wiki__GetWikiInfo: (input) => (input.kb ? `查看知識庫目錄：${input.kb}` : '查看有哪些知識庫'),
    wiki__SearchWiki: (input) => `搜尋知識庫：${[].concat(input.terms || []).join('、')}`,
    wiki__GrepWiki: (input) => `比對知識庫${input.scope === 'raw' ? '的原始檔' : ''}：${input.pattern || ''}`,
    wiki__ReadWiki: (input) => `閱讀頁面：${[].concat(input.pages || []).join('、')}`,
    wiki__FetchRaw: (input) => `查看原始來源：${input.path || ''}`,
    wiki__FetchImage: (input) => `查看圖片：${input.path || ''}`,
    delegate: (input) => `分頭查詢：${String(input.goal || '').slice(0, 60)}`,
    // 查詢結果太長時會先存成暫存檔，模型再分段讀回來。這不是在讀你電腦上的其他檔案，所以不顯示路徑。
    read_file: (input) => (/tool-results/.test(input.path || '') ? '續讀較長的查詢結果' : `讀取附件：${String(input.path || '').split(/[\\/]/).pop()}`),
    list_dir: () => '列出附件',
    load_skill: (input) => `讀取 skill：${input.name || ''}`,
    write_file: (input) => `寫出成品：${String(input.path || '').split(/[\\/]/).pop()}`,
  };

  const el = (id) => document.getElementById(id);
  const thread = el('thread');
  const scroll = el('scroll');
  const state = { sessionId: null, lastSeq: 0, running: false, loading: false, queue: [], imageBase: '', imageToken: '',
    draft: null, draftText: '', draftTimer: null, steps: new Map(), subs: new Map(),
    pending: null, pendingLabel: '', pendingSince: 0, think: null, reads: [], external: new Map(), writes: new Map(), question: '', hinted: new Set() };
  const SLOW_SECONDS = 45;
  const THINK_OPEN = /<think>/i;
  const THINK_BLOCK = /<think>([\s\S]*?)(<\/think>|$)/gi;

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
    // 等待中的狀態列永遠留在最下面，新的內容插在它前面。
    if (state.pending && child !== state.pending) thread.insertBefore(child, state.pending);
    else thread.appendChild(child);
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
    if (target.tagName === 'IMG' && target.closest('.msg')) { openViewer({ kind: 'image', title: target.alt || '圖片', content: target.src }); return; }
    const link = target.closest('a[href]');
    if (link) {
      event.preventDefault();
      openLink({ href: link.getAttribute('href'), ...(link.dataset.kb ? { kb: link.dataset.kb } : {}) });
    }
  });

  // 模型常把出處寫成一般文字（`知識庫/分類/頁面`、raw/檔名.md）而不是連結，那樣點不了。
  // 回答排版好之後，把看起來像路徑的文字交給殼層確認，知識庫裡真的有的才變成連結；沒有的維持原樣，不會出現點了才說找不到的假連結。
  const SOURCE_LIKE = /^(?:\[\[)?[^\s\[\]|<>]+\/[^\s\[\]|<>]+(?:\]\])?$/;
  async function linkSources(block) {
    const spots = [];
    for (const code of block.querySelectorAll('code')) {
      if (code.closest('pre, a')) continue;
      const text = code.textContent.trim();
      if (SOURCE_LIKE.test(text)) spots.push({ element: code, href: text.replace(/^\[\[|\]\]$/g, '') });
    }
    // 清單裡整行就是一條路徑、沒有加任何格式的也算
    for (const item of block.querySelectorAll('li')) {
      if (item.children.length) continue;
      const text = item.textContent.trim();
      if (SOURCE_LIKE.test(text)) spots.push({ element: item, href: text.replace(/^\[\[|\]\]$/g, ''), inside: true });
    }
    if (!spots.length) return;
    const known = new Set(await Deska.call('known_links', spots.map((spot) => spot.href)).catch(() => []));
    for (const spot of spots) {
      if (!known.has(spot.href) || !spot.element.isConnected) continue;
      const link = document.createElement('a');
      link.setAttribute('href', spot.href);
      link.title = '在檢視視窗打開';
      if (spot.inside) { link.textContent = spot.element.textContent; spot.element.textContent = ''; spot.element.appendChild(link); }
      else { spot.element.replaceWith(link); link.appendChild(spot.element); }
    }
  }

  // 回答裡的連結：網址用瀏覽器開；知識庫裡的檔案由殼層找出來，在檢視視窗顯示。
  async function openLink(request) {
    let result;
    try {
      result = await Deska.call('open_link', request);
    } catch (err) {
      result = { ok: false, message: `開啟連結失敗：${err.message}` };
    }
    if (result.ok) return;
    if (!result.choices) { SAM.toast(result.message || '打不開這個連結', 9000); return; }
    // 好幾個知識庫都有同名的檔案：列出來讓使用者選。
    const box = append(node('div', 'alert alert-info link-choices'));
    box.appendChild(node('div', '', result.message));
    const row = node('div', 'row');
    for (const choice of result.choices) {
      const pick = node('button', 'btn btn-secondary btn-sm', `${choice.title}：${choice.path}`);
      pick.type = 'button';
      pick.addEventListener('click', () => { box.remove(); openLink({ href: choice.path, kb: choice.kb }); });
      row.appendChild(pick);
    }
    box.appendChild(row);
    scroll.scrollTop = scroll.scrollHeight;
  }

  function showUser(event) {
    state.reads = [];
    state.external = new Map();
    state.question = String(event.text || '').replace(ATTACHMENT_BLOCK, '').replace(SKILL_BLOCK, '').trim();
    const names = [];
    const used = [];
    const text = event.text
      .replace(SKILL_BLOCK, (match, name) => { used.push(name); return ''; })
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
    for (const name of used) bubble.appendChild(node('div', 'msg-skill', `使用 skill：${name}`));
    if (event.images && event.images.length > 0) bubble.appendChild(images(event.images).firstChild);
    append(node('div', 'msg')).appendChild(bubble);
    // 使用者剛送出訊息：不管原本捲到哪裡，都捲到最下面，才看得到接下來的等待狀態與回答。
    if (!state.loading) scroll.scrollTop = scroll.scrollHeight;
  }

  // ---- 等待中的狀態列 ----

  function setPending(label) {
    if (!label) {
      if (state.pending) state.pending.remove();
      state.pending = null;
      state.pendingLabel = '';
      return;
    }
    if (!state.pending) {
      const row = node('div', 'pending');
      row.setAttribute('role', 'status');
      const dots = node('span', 'pending-dots');
      dots.append(node('i'), node('i'), node('i'));
      row.append(dots, node('span', 'pending-label'), node('span', 'pending-time'));
      state.pending = append(row);
      if (nearBottom()) scroll.scrollTop = scroll.scrollHeight;
    }
    if (label !== state.pendingLabel) {
      state.pendingLabel = label;
      state.pendingSince = Date.now();
    }
    tickPending();
  }

  function tickPending() {
    if (!state.pending) return;
    const seconds = Math.floor((Date.now() - state.pendingSince) / 1000);
    state.pending.querySelector('.pending-label').textContent = state.pendingLabel;
    const time = seconds >= 60 ? `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
    state.pending.querySelector('.pending-time').textContent = seconds < 2 ? '' : (seconds >= SLOW_SECONDS ? `${time}，模型回應較慢，仍在等待` : time);
  }
  setInterval(tickPending, 1000);

  // ---- 思考過程 ----

  // 有些模型把思考寫在回覆文字裡的 <think>…</think>。拆出來，正文不顯示這一段。
  function splitThink(text) {
    if (!THINK_OPEN.test(text)) return { think: '', rest: text };
    let think = '';
    const rest = text.replace(THINK_BLOCK, (match, inner) => { think += inner; return ''; });
    return { think: think.trim(), rest: rest.trim() };
  }

  function thinkBlock() {
    const box = node('div', 'think');
    const head = node('button', 'think-head');
    head.type = 'button';
    head.setAttribute('aria-expanded', 'false');
    head.append(icon('i-chevron'), node('span', 'think-title', '思考過程'));
    const body = node('div', 'think-body md');
    body.hidden = true;
    const block = { box, head, body, text: '', final: false, timer: null };
    head.addEventListener('click', () => {
      body.hidden = !body.hidden;
      head.setAttribute('aria-expanded', String(!body.hidden));
      // 收起時不排版（省時間），展開的當下才把目前的內容排出來。
      if (!body.hidden) renderThink(block);
    });
    box.append(head, body);
    return block;
  }

  // 思考內容和回覆一樣是 Markdown。收起時不排版；思考進行中每隔一小段時間排一次，不是每收到幾個字就排。
  function renderThink(block) {
    if (block.body.hidden) return;
    DeskaRender.markdown(block.body, block.text, { final: block.final });
    if (!block.final) block.body.scrollTop = block.body.scrollHeight;
  }

  function showThinking(text, replace) {
    if (!state.think) {
      state.think = thinkBlock();
      state.think.head.querySelector('.think-title').textContent = '正在思考';
      // 思考區塊要排在這一輪的回覆草稿前面。
      if (state.draft) thread.insertBefore(state.think.box, state.draft); else append(state.think.box);
    }
    const block = state.think;
    block.text = replace ? text : block.text + text;
    if (block.body.hidden || block.timer) return;
    block.timer = setTimeout(() => { block.timer = null; renderThink(block); }, DRAFT_RENDER_INTERVAL_MS);
  }

  function endThinking(finalText) {
    const text = (finalText || (state.think ? state.think.text : '')).trim();
    if (!text) {
      if (state.think) state.think.box.remove();
      state.think = null;
      return;
    }
    const block = state.think || thinkBlock();
    if (!state.think) append(block.box);
    clearTimeout(block.timer);
    block.timer = null;
    block.text = text;
    block.final = true;
    renderThink(block);
    block.head.querySelector('.think-title').textContent = `思考過程（${text.length} 字）`;
    state.think = null;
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
    const parts = splitThink(state.draftText);
    if (parts.think) showThinking(parts.think, true);
    if (!parts.rest) {
      // 目前收到的都還是思考內容，正文還沒開始。
      setPending('模型正在思考');
      return;
    }
    setPending(null);
    if (!state.draft) state.draft = append(node('div', 'msg md caret'));
    if (state.draftTimer) return;
    state.draftTimer = setTimeout(() => {
      state.draftTimer = null;
      if (!state.draft) return;
      const stick = nearBottom();
      DeskaRender.markdown(state.draft, splitThink(state.draftText).rest, { final: false });
      if (stick) scroll.scrollTop = scroll.scrollHeight;
    }, DRAFT_RENDER_INTERVAL_MS);
  }

  // 標題列的用量環：這段對話目前佔了模型上下文的多少。用的是模型回報的實際 token 數，不是估計。
  const USAGE_WARN = 0.8;
  const USAGE_BAD = 0.95;
  const RING_LENGTH = 2 * Math.PI * 9;

  function showUsage(event) {
    const used = event && event.usage && typeof event.usage.inputTokens === 'number'
      ? event.usage.inputTokens + (event.usage.outputTokens || 0) : null;
    const limit = event && event.contextLimit;
    const box = el('usage');
    if (used === null || !limit) { if (!event) box.hidden = true; return; }
    const share = Math.min(1, used / limit);
    const percent = Math.round(share * 100);
    const fill = el('usage-fill');
    fill.style.strokeDasharray = String(RING_LENGTH);
    fill.style.strokeDashoffset = String(RING_LENGTH * (1 - share));
    box.dataset.level = share >= USAGE_BAD ? 'bad' : share >= USAGE_WARN ? 'warn' : '';
    el('usage-text').textContent = `${percent}%`;
    const left = Math.max(0, limit - used);
    const text = `這段對話已用 ${used.toLocaleString()} / ${limit.toLocaleString()} token，還剩 ${left.toLocaleString()}。`
      + '用滿時較早的內容會自動整理成摘要；想要完整的上下文可以開新對話。';
    box.setAttribute('data-tip', text);
    box.setAttribute('aria-label', text);
    box.hidden = false;
  }

  function showAssistant(event) {
    showUsage(event);
    endDraft();
    const parts = splitThink(event.text || '');
    endThinking(event.reasoning || parts.think);
    if (parts.rest) {
      const block = append(node('div', 'msg md'));
      DeskaRender.markdown(block, parts.rest, { final: true }).then(() => { linkSources(block); if (nearBottom()) scroll.scrollTop = scroll.scrollHeight; });
      // 每則回答底下一個複製按鈕：複製的是 Markdown 原文，貼到別處格式還在。
      const actions = node('div', 'msg-actions');
      actions.appendChild(DeskaRender.copyButton(() => parts.rest, '複製這則回答（Markdown 原文）'));
      block.appendChild(actions);
      // 最後的回答（沒有再呼叫工具）：列出這一輪讀過的頁面與它們的入庫日期。
      if ((event.toolCalls || []).length === 0 && state.external.size > 0) { showExternalUsed(block, state.external); state.external = new Map(); }
      if ((event.toolCalls || []).length === 0 && state.reads.length > 0) showReadPages(block, state.reads.splice(0), state.question);
      // 剛回答完（不是重看舊對話）：看團隊有沒有還沒加入、但可能有相關內容的知識庫。
      if ((event.toolCalls || []).length === 0 && !state.loading && state.question) showTeamHints(state.question);
    }
    noteReads(event.toolCalls);
    for (const call of event.toolCalls || []) {
      const row = node('div', 'step');
      row.append(icon('i-search'), node('span', 'step-text', describeCall(call)));
      state.steps.set(call.id, append(row));
      if (call.name === 'write_file' && call.input && ARTIFACT_FILE.test(String(call.input.path || ''))) state.writes.set(call.id, String(call.input.path));
    }
    const calls = event.toolCalls || [];
    const making = calls.length > 0 && calls.every((call) => call.name === 'write_file' || call.name === 'load_skill');
    setPending(calls.length === 0 ? null : making ? '正在製作成品' : calls.every((call) => externalOf(call.name)) ? '正在查詢 MCP' : '正在查詢知識庫');
  }

  // ---- 這一輪讀過的頁面：列在回答下面，附入庫日期，太久以前的標示出來 ----
  function noteReads(calls) {
    for (const call of calls || []) {
      if (call.name === 'wiki__ReadWiki' && call.input && typeof call.input === 'object') state.reads.push({ kb: call.input.kb || '', pages: call.input.pages });
      const external = externalOf(call.name);
      if (external) {
        if (!state.external.has(external.title)) state.external.set(external.title, new Set());
        state.external.get(external.title).add(external.tool);
      }
    }
  }

  // 這一輪用過的 MCP：列在回答下面，讓人知道這段答案不只來自知識庫。
  function showExternalUsed(block, used) {
    const box = node('div', 'msg-sources');
    box.appendChild(node('span', 'msg-sources-label', '用了 MCP'));
    for (const [title, tools] of used) box.appendChild(node('span', 'msg-source', `${title}：${[...tools].join('、')}`));
    block.insertBefore(box, block.querySelector('.msg-actions'));
  }

  async function showReadPages(block, reads, question) {
    const facts = await Deska.call('page_facts', reads).catch(() => null);
    if (!facts || !facts.ok || facts.pages.length === 0 || !block.isConnected) return;
    const stick = nearBottom();
    const box = node('div', 'msg-sources');
    box.appendChild(node('span', 'msg-sources-label', '讀過的頁面'));
    for (const page of facts.pages) {
      const item = node('span', 'msg-source');
      const link = node('a', '', `${page.title}／${page.page}`);
      link.setAttribute('href', `wiki/${page.page}.md`);
      link.dataset.kb = page.kb;
      link.title = '在檢視視窗打開';
      item.appendChild(link);
      if (page.date) item.appendChild(node('span', 'num', `${page.date} 入庫`));
      if (page.old) {
        const old = node('span', 'status warn', '較舊');
        old.setAttribute('data-tip', '這一頁的來源超過一年沒有更新，內容可能已經過時');
        item.appendChild(old);
      }
      box.appendChild(item);
    }
    for (const note of facts.notes) box.appendChild(node('span', 'msg-sources-note', note));
    const wrong = node('button', 'btn btn-ghost btn-sm msg-wrong', '內容有錯');
    wrong.type = 'button';
    wrong.setAttribute('data-tip', '這些頁面寫的不對？寫下正確的內容，讓知識庫更正');
    wrong.addEventListener('click', () => { wrong.hidden = true; askCorrection(box, wrong, facts.pages, question); });
    box.appendChild(wrong);
    block.insertBefore(box, block.querySelector('.msg-actions'));
    if (stick) scroll.scrollTop = scroll.scrollHeight;
  }

  // ---- 內容有錯：寫下正確的內容。可以寫的知識庫由整理模型更正（一樣要確認才合併），唯讀的請使用者找擁有者 ----
  function askCorrection(box, opener, pages, question) {
    const form = node('div', 'msg-fix');
    const kbs = [...new Map(pages.map((page) => [page.kb, page.title])).entries()];
    let chosen = kbs[0][0];
    if (kbs.length > 1) {
      const pick = node('div', 'msg-fix-kbs');
      pick.appendChild(node('span', '', '哪個知識庫有錯：'));
      kbs.forEach(([kb, title], index) => {
        const label = node('label', 'radio');
        const input = document.createElement('input');
        input.type = 'radio'; input.name = `fix-${Date.now()}`; input.checked = index === 0;
        input.addEventListener('change', () => { chosen = kb; });
        label.append(input, node('span', 'box'), node('span', '', title));
        pick.appendChild(label);
      });
      form.appendChild(pick);
    }
    const input = node('textarea', 'textarea');
    input.placeholder = '哪裡有錯、正確的是什麼？例如：誤差容許範圍不是 2%，新版規格書改成 3%。';
    input.setAttribute('aria-label', '哪裡有錯、正確的是什麼');
    const status = node('div', 'msg-fix-status');
    status.hidden = true;
    const send = node('button', 'btn btn-primary btn-sm', '送出更正');
    const cancel = node('button', 'btn btn-secondary btn-sm', '取消');
    send.type = 'button'; cancel.type = 'button';
    const row = node('div', 'msg-fix-row');
    row.append(send, cancel);
    cancel.addEventListener('click', () => { form.remove(); opener.hidden = false; });
    send.addEventListener('click', async () => {
      send.disabled = true;
      const outcome = await Deska.call('report_error', { kb: chosen, pages: pages.filter((page) => page.kb === chosen).map((page) => page.page), question, note: input.value })
        .catch((err) => ({ ok: false, message: String(err) }));
      send.disabled = false;
      status.hidden = false;
      status.textContent = outcome.message;
      if (!outcome.ok && !outcome.readonly) return;   // 沒送成：留著表單讓使用者改
      input.remove(); row.remove();
      form.querySelector('.msg-fix-kbs')?.remove();
      if (outcome.ok) {
        const open = node('button', 'btn btn-secondary btn-sm', '查看整理進度');
        open.type = 'button';
        open.addEventListener('click', () => Deska.call('open_add'));
        form.appendChild(open);
      }
    });
    form.append(input, status, row);
    box.after(form);
    input.focus();
  }

  // ---- 團隊還有相關的知識庫沒加入：提醒一次，可以直接加入再問 ----
  async function showTeamHints(question) {
    const sessionId = state.sessionId;
    const result = await Deska.call('team_hints', question).catch(() => null);
    if (!result || !result.ok || state.sessionId !== sessionId) return;
    for (const hint of result.hints) {
      if (state.hinted.has(hint.path)) continue;   // 同一場對話裡每個知識庫只提醒一次
      state.hinted.add(hint.path);
      const why = hint.pages.length > 0 ? `有這些頁面：${hint.pages.join('、')}` : hint.files.length > 0 ? `收過 ${hint.files.join('、')}` : '名稱與說明相近';
      const box = node('div', 'alert info team-hint');
      const text = node('div', 'team-hint-text', `團隊的「${hint.title || hint.name}」可能也有相關內容（${why}），你還沒加入。${hint.owner ? `擁有者：${hint.owner}。` : ''}`);
      const button = node('button', 'btn btn-secondary btn-sm', '加入');
      button.type = 'button';
      button.addEventListener('click', async () => {
        if (button.dataset.added) {
          button.disabled = true;
          const sent = await Deska.call('submit', { text: question, sessionId: state.sessionId, fromChat: true }).catch((err) => ({ ok: false, error: String(err) }));
          if (!sent.ok) { button.disabled = false; showAlert('bad', `沒有送出：${sent.error}`); }
          return;
        }
        button.disabled = true;
        const outcome = await Deska.call('kb_add', hint.path, false).catch((err) => ({ ok: false, message: String(err) }));
        button.disabled = false;
        if (!outcome.ok) { text.textContent = `沒有加入「${hint.title || hint.name}」：${outcome.message}`; return; }
        text.textContent = `已加入「${hint.title || hint.name}」，之後的問題都會查它。`;
        button.textContent = '用它再問一次';
        button.dataset.added = '1';
      });
      box.append(icon('i-info'), text, button);
      const stick = nearBottom();
      append(box);
      if (stick) scroll.scrollTop = scroll.scrollHeight;
    }
  }

  // ---- 分頭查詢（subagent）：每一個顯示它目前在做什麼 ----
  // 只收「開始、每一步用了什麼工具、結束」，不收逐字輸出；經過的時間由畫面自己每秒算。

  const SUB_END_TEXT = { max_steps: '步數用完，沒有做完', timeout: '超過時間上限', token_budget: '用量達到上限', error: '模型端發生錯誤', interrupted: '已停止' };

  // 使用者加入的 MCP 伺服器的工具名稱是「代號__工具」。wiki 是內附的知識庫，不算。
  function externalOf(name) {
    const at = String(name || '').indexOf('__');
    if (at <= 0 || name.slice(0, at) === 'wiki') return null;
    const id = name.slice(0, at);
    const known = scope.tools().find((tool) => tool.id === id);
    return { id, title: known ? known.title : id, tool: name.slice(at + 2) };
  }

  function describeCall(call) {
    const describe = TOOL_LABELS[call.name];
    const input = call.input && typeof call.input === 'object' ? call.input : {};
    if (describe) return describe(input);
    const external = externalOf(call.name);
    if (!external) return `使用工具：${call.name}`;
    // 帶出第一個文字參數（通常是查詢的字），讓人看得出它在查什麼。
    const hint = Object.values(input).find((value) => typeof value === 'string' && value.trim());
    return `查詢 ${external.title}（${external.tool}）${hint ? `：${hint.trim().slice(0, 60)}` : ''}`;
  }

  function span(ms) {
    const seconds = Math.max(0, Math.floor(ms / 1000));
    return seconds >= 60 ? `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒` : `${seconds} 秒`;
  }

  function subStarted(event) {
    const row = state.steps.get(event.callId);
    if (!row) return;
    const line = node('div', 'step-sub');
    row.after(line);
    state.subs.set(event.subagentId, { line, steps: 0, action: '準備中', since: Date.parse(event.ts) || Date.now(), done: false });
    tickSubs();
  }

  function subEvent(event) {
    const sub = state.subs.get(event.subagentId);
    if (!sub || sub.done) return;
    const inner = event.event || {};
    if (inner.type === 'assistant.message') {
      noteReads(inner.toolCalls);
      sub.steps += 1;
      const calls = inner.toolCalls || [];
      sub.action = calls.length > 0 ? describeCall(calls[0]) + (calls.length > 1 ? ` 等 ${calls.length} 項` : '') : '整理摘要';
    } else if (inner.type === 'tool.result' || inner.type === 'turn.started') {
      sub.action = '思考中';
    } else if (inner.type === 'error') {
      sub.action = '模型回應中斷，重試中';
    }
    tickSubs();
  }

  function subFinished(event) {
    const sub = state.subs.get(event.subagentId);
    if (!sub) return;
    sub.done = true;
    const took = span((Date.parse(event.ts) || Date.now()) - sub.since);
    const steps = sub.steps > 0 ? `${sub.steps} 步，` : '';
    sub.line.textContent = event.reason === 'done' ? `已交回摘要（${steps}${took}）` : `沒有完成：${SUB_END_TEXT[event.reason] || event.reason}（${steps}${took}）`;
    sub.line.classList.toggle('is-failed', event.reason !== 'done');
  }

  function tickSubs() {
    for (const sub of state.subs.values()) {
      if (sub.done) continue;
      sub.line.textContent = `${sub.action}（${sub.steps > 0 ? `第 ${sub.steps} 步，` : ''}已 ${span(Date.now() - sub.since)}）`;
    }
  }
  setInterval(tickSubs, 1000);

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
    const written = state.writes.get(event.callId);
    state.writes.delete(event.callId);
    // 檔名用工具回報的（相對於那場對話的資料夾）：模型偶爾會寫絕對路徑。
    const saved = /^已寫入 (.+?)（\d+ 字元）/.exec(String(event.output || ''));
    if (written && event.ok && saved && !String(event.output).includes(ARTIFACT_REJECTED)) showArtifact(saved[1]);
    setPending(written ? '模型正在整理回答' : '模型正在閱讀查到的內容');
  }

  // ---- 成品：模型寫出來的一頁 HTML。對話裡是一張卡片，點了在檢視視窗打開 ----
  function showArtifact(path) {
    // 同一個檔案重寫過：只留最新的一張。
    for (const old of thread.querySelectorAll('.artifact')) if (old.dataset.path === path) old.remove();
    const card = node('button', 'artifact');
    card.type = 'button';
    card.dataset.path = path;
    const text = node('span', 'artifact-text');
    text.append(node('b', '', path.split('/').pop()), node('span', '', '成品　點一下打開'));
    card.append(icon('i-file'), text);
    const sessionId = state.sessionId;
    card.addEventListener('click', async () => {
      const result = await Deska.call('open_artifact', { sessionId, path }).catch((err) => ({ ok: false, message: err.message }));
      if (!result.ok) SAM.toast(result.message || '打不開這個成品', 8000);
    });
    append(card);
  }

  function showAlert(kind, text) {
    const box = node('div', 'alert ' + kind);
    box.append(icon(kind === 'info' ? 'i-info' : 'i-alert'), node('div', '', text));
    append(box);
  }

  const WORKING_TEXT = '正在處理這個問題，可以繼續做其他事';
  function setRunning(running) {
    state.running = running;
    state.heardAt = Date.now();
    el('working').hidden = !running;
    el('composer').hidden = running;
    if (!state.stopping) el('working-text').textContent = WORKING_TEXT;
  }

  // 回答進行中，畫面卻一陣子沒收到任何更新：自己去問殼層現在的狀況，不要只是乾等。
  //   殼層那邊其實有進度（或已經結束）→ 畫面漏接了，重新讀一次這段對話
  //   殼層那邊也沒有新的 → 是模型還沒輸出，把等了多久寫出來
  const QUIET_CHECK_MS = 5000;
  const QUIET_AFTER_MS = 20000;
  async function checkQuiet() {
    const sessionId = state.sessionId;
    if (!sessionId || !state.running || state.loading || state.stopping) return;
    const quiet = Date.now() - state.heardAt;
    if (quiet < QUIET_AFTER_MS) return;
    let now;
    try { now = await Deska.call('session_state', sessionId); } catch (err) { return; }
    if (state.sessionId !== sessionId || !state.running || state.loading || state.stopping || Date.now() - state.heardAt < QUIET_AFTER_MS) return;
    if (!now.running || now.lastSeq > state.lastSeq || now.draftChars > state.draftText.length) {
      await load(sessionId);
      if (now.pushStuckSeconds) showAlert('warn', '畫面一度沒有跟上回答的進度，已經重新讀取。如果常常發生，請到設定頁的「關於與支援」匯出診斷資料。');
      return;
    }
    el('working-text').textContent = `模型已經 ${Math.round(quiet / 1000)} 秒沒有新的輸出，可以繼續等，或按停止`;
  }
  setInterval(() => { checkQuiet(); }, QUIET_CHECK_MS);

  // 停止回答：按下去馬上有反應。殼層會等問答服務停下來，停不下來就強制結束它再重新啟動，所以這個呼叫可能要十幾秒。
  // 結果不只等推送過來的通知，等不到就自己重新讀一次。
  const STOP_WAIT_MS = 1500;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  async function stopAnswer() {
    const sessionId = state.sessionId;
    if (!sessionId || state.stopping) return;
    state.stopping = true;
    el('btn-stop').disabled = true;
    el('working-text').textContent = '正在停止…';
    try {
      const result = await Deska.call('interrupt', sessionId).catch((err) => ({ stopped: false, forced: false, message: `停止時發生錯誤：${err.message}` }));
      const deadline = Date.now() + STOP_WAIT_MS;
      while (state.sessionId === sessionId && state.running && Date.now() < deadline) await sleep(150);
      if (state.sessionId !== sessionId) return;
      if (state.running) await load(sessionId);   // 沒等到通知：直接讀現在的狀況（可能早就結束了，只是畫面沒跟上）
      if (state.sessionId !== sessionId) return;
      if (result && result.message) showAlert('warn', result.message);
      if (state.running) showAlert('warn', '已經要求停止，但這段對話還是顯示進行中。可以再按一次；還是不行的話，從系統匣結束 Deska 再重新開啟。');
    } finally {
      state.stopping = false;
      el('btn-stop').disabled = false;
      if (state.running) el('working-text').textContent = WORKING_TEXT;
    }
  }

  function apply(event) {
    if (typeof event.seq === 'number') {
      if (event.seq <= state.lastSeq) return;
      state.lastSeq = event.seq;
    }
    switch (event.type) {
      case 'session.created': el('session-title').textContent = event.title || 'Deska'; break;
      case 'user.message': showUser(event); break;
      case 'turn.started': setRunning(true); setPending('已送出，等待模型回應'); break;
      case 'reasoning.delta': setPending('模型正在思考'); showThinking(event.text, false); break;
      case 'text.delta': showDraft(event.text); break;
      case 'assistant.message': showAssistant(event); break;
      case 'tool.result': showToolResult(event); break;
      case 'subagent.started': subStarted(event); break;
      case 'subagent.event': subEvent(event); break;
      case 'subagent.finished': subFinished(event); break;
      case 'context.compacted': showAlert('info', '對話較長，較早的內容已整理成摘要。'); break;
      case 'error': showAlert('bad', `發生錯誤：${event.message}。請確認設定頁的模型 URL、金鑰與網路後再試一次。`); break;
      case 'turn.finished':
        // 這一輪結束時還沒交回的分頭查詢不會再有消息（被停止或上層先結束），不要讓它一直計時。
        for (const [id, sub] of state.subs) if (!sub.done) subFinished({ subagentId: id, reason: 'interrupted', ts: event.ts });
        endDraft();
        endThinking('');
        setPending(null);
        setRunning(false);
        if (TURN_END_TEXT[event.reason]) showAlert(event.reason === 'interrupted' ? 'info' : 'warn', TURN_END_TEXT[event.reason]);
        break;
      default: break;
    }
  }

  function reset(sessionId) {
    state.writes = new Map();
    endDraft();
    state.pending = null;
    state.pendingLabel = '';
    state.think = null;
    thread.textContent = '';
    showUsage(null);
    state.steps.clear();
    state.subs.clear();
    state.sessionId = sessionId;
    state.lastSeq = 0;
    state.queue = [];
    setRunning(false);
    el('empty').hidden = sessionId !== null;
    el('session-title').textContent = 'Deska';
    el('session-sub').textContent = sessionId ? '知識庫助理' : '新對話';
    composer.setPlaceholder(sessionId ? '繼續追問' : '問知識庫任何問題');
    // 範圍跟著對話走：開新對話回到全部，打開舊對話時由 load 填回它的範圍。
    scope.reset();
    showScopeNote();
  }

  async function load(sessionId) {
    reset(sessionId);
    if (!sessionId) { composer.focus(); return; }
    state.loading = true;
    try {
      const snapshot = await Deska.call('load_session', sessionId);
      if (state.sessionId !== sessionId) return;
      if (!snapshot.ok) { showAlert('bad', snapshot.error); return; }
      scope.set(snapshot.scope || []);
      showScopeNote();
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

  // 提問範圍：這場對話只查哪幾個知識庫。每次送出都帶著，在對話中途改了也會生效。
  function showScopeNote() { el('scope-note').hidden = scope.get().length === 0; }
  const scope = DeskaScope.create({
    button: el('scope-btn'), panel: el('scope-panel'),
    onChange: showScopeNote,
    onDone: () => composer.focus(),
  });
  // 用 capture：清單點選後會重畫，等事件往上傳到這裡時被點的那一列已經不在畫面上了。
  document.addEventListener('click', (event) => { if (scope.isOpen() && !event.target.closest('.scope-bar')) scope.open(false); }, true);

  const composer = DeskaComposer.create(el('composer'), {
    onSubmit: async (payload) => {
      const result = await Deska.call('submit', { ...payload, sessionId: state.sessionId, fromChat: true, scope: scope.get() });
      if (!result.ok) throw new Error(result.error);
      scope.open(false);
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
  el('btn-stop').addEventListener('click', stopAnswer);

  Deska.on('open-session', (payload) => load(payload.sessionId));
  Deska.on('session-event', (payload) => {
    if (payload.sessionId !== state.sessionId) return;
    state.heardAt = Date.now();
    if (state.running && !state.stopping && el('working-text').textContent !== WORKING_TEXT) el('working-text').textContent = WORKING_TEXT;
    if (state.loading) state.queue.push(payload.event);
    else apply(payload.event);
  });
  Deska.ready.then(() => Deska.call('chat_ready')).then((initial) => load(initial && initial.sessionId ? initial.sessionId : null));
})();
