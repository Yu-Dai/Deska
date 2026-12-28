/*
 * 假的殼層，只在網址帶 ?mock 時載入。用途：在一般瀏覽器裡開發畫面、做自動化截圖，不需要啟動 Deska。
 * 這裡的資料都是示範用的假資料。
 */
(function () {
  'use strict';
  const TINY_IMAGE = 'data:image/svg+xml;utf8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="160" height="90"><rect width="160" height="90" fill="#EAF0F9"/><path d="M10 70 L50 30 L80 55 L110 20 L150 70" fill="none" stroke="#547CBC" stroke-width="3"/></svg>');
  const ANSWER = [
    '## 設定鮑率',
    '鮑率由 **BAUD** 暫存器（位址 `0x0C`）決定，公式是 `除數 = 時脈 / (16 × 鮑率)`（sample-uart: uart/baud-rate）。',
    '',
    '| 鮑率 | 除數（48 MHz） |',
    '| --- | --- |',
    '| 9600 | `0x0138` |',
    '| 115200 | `0x001A` |',
    '',
    '```c',
    'void uart_set_baud(uint32_t baud) {',
    '    UART->BAUD = CLOCK_HZ / (16u * baud);  // 先停用再寫入',
    '}',
    '```',
    '',
    '```mermaid',
    'flowchart TD',
    '  A[驅動程式初始化] --> B{裝置存在?}',
    '  B -- 是 --> C[註冊中斷]',
    '```',
    '',
    '```mermaid',
    'sequenceDiagram',
    '  participant D as 驅動程式',
    '  participant U as UART 控制器',
    '  D->>U: CTRL.EN = 0',
    '  D->>U: 寫入 BAUD',
    '  D->>U: CTRL.EN = 1',
    '  U-->>D: STATUS.RDY',
    '```',
    '',
    '來源：',
    '- `sample-uart/uart/baud-rate`',
    '- `dev/ttyS0`',
  ].join('\n');

  const sessions = [
    { id: 's-demo', title: 'UART 的鮑率怎麼設定？', createdAt: '2026-12-01T03:20:00Z', status: 'idle', unread: true },
    { id: 's-old', title: 'GPIO 腳位多工的設定順序', createdAt: '2026-11-30T08:05:00Z', status: 'idle', unread: false },
  ];
  const demoEvents = [
    { seq: 1, type: 'session.created', title: 'UART 的鮑率怎麼設定？' },
    { seq: 2, type: 'user.message', text: 'UART 的鮑率怎麼設定？附上我量到的波形。\n\n<attachment name="uart-log.txt">\nrx overrun at 115200\n</attachment>', images: [{ file: 'demo.svg', mediaType: 'image/svg+xml' }] },
    { seq: 3, type: 'turn.started' },
    { seq: 4, type: 'assistant.message', text: '', reasoning: '使用者問的是 UART 的鮑率設定，還附了波形與紀錄檔。\n先搜尋知識庫裡和 baud rate 有關的頁面，再讀內容。', toolCalls: [{ id: 'c1', name: 'wiki__SearchWiki', input: { terms: 'baud rate 鮑率' } }, { id: 'c2', name: 'wiki__ReadWiki', input: { kb: 'sample-uart', pages: ['uart/baud-rate'] } }] },
    { seq: 5, type: 'tool.result', callId: 'c1', name: 'wiki__SearchWiki', ok: true, output: '…' },
    { seq: 6, type: 'tool.result', callId: 'c2', name: 'wiki__ReadWiki', ok: true, output: '…' },
    { seq: 7, type: 'assistant.message', text: ANSWER, toolCalls: [], usage: { inputTokens: 37200, outputTokens: 640 }, contextLimit: 45000 },
    { seq: 8, type: 'turn.finished', reason: 'done' },
  ];
  const knowledgeBases = [
    { name: 'sample-uart', kind: 'local', target: 'D:\\kb\\sample-kb', title: 'DB1 UART 範例知識庫', confidentiality: 'public', enabled: true, problem: '', note: '', sources: { count: 4, pages: 9, last: '2026-12-17' },
      link: { origin: '\\\\fileserver\\share\\kb\\sample-uart.git', ahead: 3, behind: 2, reachable: true, error: '', key: 'unlocked', busy: '' } },
    { name: 'touch-driver', kind: 'shared', target: '\\\\fileserver\\share\\kb\\touch-driver.git', title: '觸控驅動移植', confidentiality: 'internal', enabled: false, problem: '', note: '', keyed: true, cloneFolder: 'C:\\Users\\sam\\Deska\\知識庫\\touch-driver' },
    { name: 'boot-notes', kind: 'local', target: 'D:\\kb\\boot-notes', title: '開機流程筆記', confidentiality: 'internal', enabled: true, problem: '', note: '', sources: { count: 1, pages: 2, last: '2026-12-10' }, link: null },
    { name: '', kind: 'shared', target: '\\\\fileserver\\share\\kb\\old.git', title: '', confidentiality: '', enabled: true, problem: '找不到這個路徑（共享資料夾連不上，或路徑錯誤）', note: '' },
  ];
  const query = new URLSearchParams(location.search);
  // ?outdated：多一個「用比較新的 Deska 建立」的知識庫，看版本不符時的樣子。
  if (query.has('outdated')) {
    knowledgeBases.push({ name: 'pmic-spec', kind: 'shared', target: '\\\\fileserver\\share\\kb\\pmic-spec.git', title: 'PMIC 規格整理', confidentiality: '', enabled: true,
      problem: '這個知識庫的格式是第 2 版，這個程式只讀得懂到第 1 版，需要更新程式才能使用', note: '', needsUpdate: 2 });
  }
  let lastScope = ['sample-uart'];
  const sessionScopes = {};
  const state = {
    version: '0.1.0（示範資料）', serviceError: null, warnings: [], hotkeyError: null, initialTab: new URLSearchParams(location.search).get('tab'), defaultHotkey: 'Ctrl+Alt+Space', defaultNoteHotkey: 'Alt+`',
    settings: {
      organize: { enabled: false, api_format: 'anthropic', base_url: 'https://api.anthropic.com', model: 'claude-sonnet-5-5', api_key_set: true, api_key_header: '', context_length: null, max_output_tokens: null, supports_images: true, reasoning_effort: '' },
      model: { api_format: 'openai', base_url: 'https://gateway.example/v1', model: 'demo-model', api_key_set: true, api_key_header: 'api-key', context_length: 32000, max_output_tokens: 4000, custom_prompt: '', supports_images: true, max_turn_minutes: 30, max_steps: 60, request_timeout_seconds: 300, reasoning_effort: 'low', use_subagents: false, max_parallel_ingest: 5, parallel_per_kb: 3 },
      window: { hotkey: 'Ctrl+Alt+Space', after_send: 'orb', auto_launch: false }, key_storage_encrypted: true,
      notes: { hotkey: 'Alt+`', notes_dir: 'C:\\Users\\you\\Deska\\筆記', level: 2, custom_prompt: '', skip_preview: false },
    },
  };
  const TEAM_ENTRIES = [
    { ok: true, path: '\\\\fileserver\\team-kb\\bsp\\bsp-notes.git', name: 'bsp-notes', title: 'BSP 開機流程筆記', description: '各平台 bring-up 的步驟、常見問題與量測紀錄。', owner: 'kevin', category: '韌體', count: 18, pages: 46, last: '2026-12-10', files: ['bringup-checklist.md', 'boot/UART_Console_Setup_V3.md', 'boot/pmic-sequence.md'], covers: [['boot', 21], ['debug', 14], ['power', 11]], topics: [{ id: 'boot/console', title: '開機序列埠設定', words: ['console', 'UART', '鮑率', 'baud rate'] }, { id: 'power/pmic-sequence', title: 'PMIC 上電順序', words: ['PMIC', 'power sequence'] }], mounted: true, problem: '', untrusted: false },
    { ok: true, path: '\\\\fileserver\\team-kb\\db1-uart.git', name: 'db1-uart', title: 'DB1 UART 範例知識庫', description: 'DB1 平台 UART 的暫存器、時序與除錯筆記。', owner: 'kevin', category: '韌體', count: 2, pages: 7, last: '2026-11-03', files: ['uart-timing.md', 'uart-register-map.md'], covers: [['uart', 7]], topics: [{ id: 'uart/timing', title: 'UART 時序', words: ['timing', '鮑率', 'baud rate'] }, { id: 'uart/registers', title: '暫存器總覽', words: ['register', 'BRR'] }], mounted: false, problem: '', untrusted: false },
    { ok: false, path: '\\\\fileserver\\team-kb\\pmic-spec.git', name: '', title: '', description: '', owner: '', category: '', count: 0, pages: 0, last: '', mounted: false, problem: '這個位置是別人建立的，git 還不信任它，所以讀不到內容。', untrusted: true },
  ];
  const teamState = { ok: true, roots: ['\\\\fileserver\\team-kb'], entries: TEAM_ENTRIES.slice(), problems: [], scanning: false, scannedAt: 1 };
  const addState = {
    paths: ['D:\\doc\\uart-timing.pdf', 'D:\\doc\\gpio_V2_20261201.md', 'D:\\doc\\notes'],
    items: [
      { name: 'gpio_V2_20261201.md', path: 'D:\\doc\\gpio_V2_20261201.md', rel: 'gpio_V2_20261201.md', kind: 'text', reason: '' },
      { name: 'uart-timing.pdf', path: 'D:\\doc\\uart-timing.pdf', rel: 'uart-timing.pdf', kind: 'convert', reason: '' },
      { name: 'bringup.md', path: 'D:\\doc\\notes\\bringup.md', rel: 'notes/bringup.md', kind: 'text', reason: '' },
      { name: 'wiring.png', path: 'D:\\doc\\notes\\img\\wiring.png', rel: 'notes/img/wiring.png', kind: 'asset', reason: '圖片：被同一批的文件引用時，會一起歸檔到知識庫的 assets' },
      { name: 'old-spec.doc', path: 'D:\\doc\\notes\\old-spec.doc', rel: 'notes/old-spec.doc', kind: 'skip', reason: '舊格式不能直接轉，請用 Office 開啟後另存成 .docx 再加入' },
    ],
    truncated: false, targetsError: '', needsConversion: true, bundle: { available: true, suggested: false, reason: '' },
    targets: [
      { name: 'sample-uart', title: 'DB1 UART 範例知識庫', target: 'D:\\kb\\sample-kb', kind: 'local', enabled: true, writable: true, reason: '' },
      { name: 'my-notes', title: '我的筆記', target: 'D:\\kb\\my-notes', kind: 'local', enabled: true, writable: true, reason: '' },
      { name: 'touch-driver', title: '觸控驅動移植', target: '\\\\fileserver\\share\\kb\\touch-driver.git', kind: 'shared', enabled: true, writable: false, reason: '共享知識庫是唯讀的。要加入內容，請先用 kb clone 取得工作複本，再把那個資料夾加入 Deska' },
    ],
    converter: { available: true, reason: '' }, precise: { available: true, reason: '', parallel: 3, parallelMax: 5 },
    jobs: [{
      id: 'j-demo', kb_title: '我的筆記', state: 'ready', step: '完成 1 份，等你確認是否合併', error: '', pending: [], stop_reason: '', queue_note: '', rescue: {}, workers: [],
      messages: ['[完成] gpio.docx -> gpio.md（tables=1，paragraphs=15，images=1）', '  [檢查] 文字覆蓋通過'],
      sources: [{ name: 'gpio.md', ok: true, pages_added: ['gpio/pin-mux', 'gpio/summary'], pages_modified: ['guide/bringup'], author_report: '**來源檔**：raw/gpio.md\n\n- 新增 `gpio/pin-mux`\n- 新增 `gpio/summary`\n\n成功。', checker_report: '**檢查了 3 頁**，修正 1 處位址。\n\n**沒解決的問題：** 無。', error: '', kind: 'source', merged: ['guide/bringup'], change: 'updated' }],
      compare_note: '和知識庫裡現有的內容比對：2 份沒有變，跳過；1 份有更新，只改受影響的頁面。', skipped: ['uart.md', 'spi.md'], missing: ['old-notes.md'], updated: ['gpio.md'],
    }],
  };
  // 加上 ?merge：整理進度只放一筆「合併共享位置的變更」，用來看確認畫面。
  const MERGE_TEXT = {
    merged: '---\ntitle: 鮑率設定\n---\n\n## 內容\n\n鮑率由 BAUD 暫存器設定。\n\n腳位表：TX=PA9、RX=PA10。\n\n時序：起始位元後取樣 16 次。\n',
    mine: '---\ntitle: 鮑率設定\n---\n\n## 內容\n\n鮑率由 BAUD 暫存器設定。\n\n腳位表：TX=PA9、RX=PA10。\n',
    theirs: '---\ntitle: 鮑率設定\n---\n\n## 內容\n\n鮑率由 BAUD 暫存器設定。\n\n時序：起始位元後取樣 16 次。\n',
  };
  if (new URLSearchParams(location.search).has('merge')) {
    addState.jobs = [{
      id: 'j-merge', kb_title: 'DB1 UART 範例知識庫', state: 'ready', step: '合併好了，等你確認', error: '', pending: [], stop_reason: '', queue_note: '', rescue: {}, workers: [], messages: [],
      merge: true, sources: [{ name: '合併共享位置的變更', kind: 'merge', ok: true, pages_added: [], pages_modified: ['uart/baud'], merged: [], author_report: '', checker_report: '' }],
      merge_info: { mine: 2, theirs: 3, adopted: 5, adoptedPages: ['uart/parity', 'uart/flow-control'], mineRef: 'a', theirsRef: 'b', done: true },
      merge_items: [
        { path: 'wiki/uart/baud.md', id: 'uart/baud', kind: 'page', mine: 'modified', theirs: 'modified', theirsBy: '王小明', theirsDate: '2026-12-17', how: 'merged', note: '保留你新增的腳位表，加入對方補的時序說明，沒有互相矛盾的地方。' },
        { path: 'wiki/uart/legacy.md', id: 'uart/legacy', kind: 'page', mine: 'modified', theirs: 'deleted', theirsBy: '王小明', theirsDate: '2026-12-16', how: 'mine', note: '其中一邊刪除了它，先保留本機還有內容的版本。' },
      ],
    }];
  }
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // 示範用的 MCP（設定頁的「MCP」分頁）
  // 示範用的 skill 清單與一份成品（?skill：示範回答會寫出一頁圖解）
  const skills = [
    { name: 'diagram', description: '使用者要架構圖、流程圖、示意圖，或要把內容整理成一頁有圖有表的圖解時用。成品是一個可以打開看的 HTML 檔。', source: 'bundled', enabled: true, needsScripts: false },
    { name: 'report', description: '使用者要一份報告、分析、比較幾個方案、把一件事的來龍去脈整理成文件時用。成品是一頁有摘要、章節、表格與圖表的 HTML 檔。', source: 'bundled', enabled: true, needsScripts: false },
    { name: 'slides', description: '使用者要簡報、投影片，或要把內容做成可以拿去報告的幾頁重點時用。', source: 'bundled', enabled: true, needsScripts: false },
    { name: 'release-notes', description: '把改動整理成發行說明', source: 'user', enabled: false, needsScripts: false },
    { name: 'xlsx', description: '讀寫試算表', source: 'user', enabled: true, needsScripts: true },
  ];
  const skillList = () => ({ ok: true, skills, folder: 'C:\\Users\\you\\AppData\\Local\\Deska\\skills' });
  const extTools = [{ id: 'jira', title: 'Jira', url: 'https://jira.example.com/jira-ai-hub-mcp/mcp', type: 'http', purpose: '公司的問題單、客訴、已知 bug', enabled: true, tokenSet: true, otherHeaders: [] }];

  async function play(sessionId, question) {
    const send = (event) => window.Deska.emit('session-event', { sessionId, event });
    let seq = 100;
    send({ seq: ++seq, type: 'user.message', text: question });
    send({ seq: ++seq, type: 'turn.started' });
    await wait(700);
    const thought = '使用者在追問，先搜尋知識庫確認有沒有相關頁面。';
    for (let i = 0; i < thought.length; i += 6) { send({ type: 'reasoning.delta', text: thought.slice(i, i + 6) }); await wait(60); }
    send({ seq: ++seq, type: 'assistant.message', text: '', reasoning: thought, toolCalls: [{ id: 'x' + seq, name: 'wiki__SearchWiki', input: { terms: question.slice(0, 12) } }] });
    await wait(600);
    send({ seq: ++seq, type: 'tool.result', callId: 'x' + (seq - 1), name: 'wiki__SearchWiki', ok: true, output: '' });
    await wait(500);
    if (query.has('ext')) {
      // 有 MCP 時，示範再查一次 Jira
      send({ seq: ++seq, type: 'assistant.message', text: '', toolCalls: [{ id: 'x' + seq, name: 'jira__search_issues', input: { query: question.slice(0, 12) } }] });
      await wait(600);
      send({ seq: ++seq, type: 'tool.result', callId: 'x' + (seq - 1), name: 'jira__search_issues', ok: true, output: '' });
      await wait(400);
    }
    if (query.has('skill') || /^\/diagram\b/.test(question)) {
      // 示範用 skill 做出一份成品
      send({ seq: ++seq, type: 'assistant.message', text: '', toolCalls: [{ id: 'x' + seq, name: 'load_skill', input: { name: 'diagram' } }] });
      await wait(300);
      send({ seq: ++seq, type: 'tool.result', callId: 'x' + (seq - 1), name: 'load_skill', ok: true, output: '' });
      send({ seq: ++seq, type: 'assistant.message', text: '', toolCalls: [{ id: 'x' + seq, name: 'write_file', input: { path: 'ota-flow.html', content: '' } }] });
      await wait(500);
      send({ seq: ++seq, type: 'tool.result', callId: 'x' + (seq - 1), name: 'write_file', ok: true, output: '已寫入 ota-flow.html（3019 字元）' });
      await wait(300);
    }
    const reply = '<think>查到了，**整理成一句話**回答。\n\n- 先講結論\n- 再標來源</think>這是示範回覆：實際使用時，這裡會是根據知識庫內容寫出的答案，並標出來源頁面。';
    for (let i = 0; i < reply.length; i += 4) { send({ type: 'text.delta', text: reply.slice(i, i + 4) }); await wait(40); }
    send({ seq: ++seq, type: 'assistant.message', text: reply, toolCalls: [] });
    send({ seq: ++seq, type: 'turn.finished', reason: 'done' });
  }

  window.DeskaMock = {
    get_state: async () => state,
    save_settings: async (update) => {
      const problems = [];
      if (update.model && update.model.base_url && !/^https?:\/\//.test(update.model.base_url)) problems.push('模型 URL 要以 http:// 或 https:// 開頭');
      const keys = [(update.window || {}).hotkey || state.settings.window.hotkey, update.notes ? update.notes.hotkey : state.settings.notes.hotkey];
      if (keys[0] && keys[0] === keys[1]) problems.push('輸入框和隨手記不能用同一組熱鍵，請改掉其中一組');
      if (problems.length > 0) return { ok: false, problems };
      Object.assign(state.settings.model, update.model, { api_key_set: true });
      delete state.settings.model.api_key;
      Object.assign(state.settings.organize, update.organize);
      delete state.settings.organize.api_key;
      Object.assign(state.settings.window, update.window);
      Object.assign(state.settings.notes, update.notes);
      window.__savedHotkeys = [state.settings.window.hotkey, state.settings.notes.hotkey];
      return { ok: true, state };
    },
    test_model: async () => { await wait(600); return { ok: true, message: '連線成功，模型有回覆。' }; },
    kb_list: async () => ({ ok: true, knowledgeBases, version: '0.1.0', kbFormat: 1 }),
    scope_choices: async () => {
      const choices = knowledgeBases.filter((kb) => kb.enabled && !kb.problem && kb.name).map((kb) => ({ name: kb.name, title: kb.title || kb.name, kind: kb.kind }));
      // ?many：知識庫很多的情況，檢查清單不會把畫面擠壞
      if (query.has('many')) for (let n = 1; n <= 14; n += 1) choices.push({ name: `kb-${n}`, title: `第 ${n} 個知識庫`, kind: n % 3 ? 'local' : 'shared' });
      // ?ext：有加入 MCP 的情況
      const tools = query.has('ext') ? extTools.filter((tool) => tool.enabled).map((tool) => ({ id: tool.id, title: tool.title, purpose: tool.purpose })) : [];
      return { ok: true, choices, tools, last: lastScope.filter((name) => name.startsWith('!') || choices.some((choice) => choice.name === name)) };
    },
    skill_list: async () => skillList(),
    skill_toggle: async (name, enabled) => { skills.find((skill) => skill.name === name).enabled = enabled; return skillList(); },
    skill_refresh: async () => skillList(),
    skill_open_folder: async () => ({ ok: false, message: '示範模式沒有資料夾可以開' }),
    open_artifact: async () => {
      const demo = await fetch('assets/demo-artifact.json').then((response) => response.json());
      localStorage.setItem('deska-view', JSON.stringify({ kind: 'html', title: demo.title, content: demo.content, canSave: true, canReveal: true }));
      window.open('viewer.html?mock', 'deska-viewer');
      return { ok: true, message: '' };
    },
    save_artifact: async () => ({ ok: true, message: '已存到 C:\\Users\\you\\Desktop\\ota-flow.html' }),
    ext_list: async () => ({ ok: true, tools: extTools }),
    ext_parse: async (text) => {
      try {
        const data = JSON.parse(text);
        const servers = data.mcpServers || data.servers || {};
        const name = Object.keys(servers)[0];
        if (!name) return { ok: false, message: '這段設定裡找不到 MCP 伺服器。要有 url 欄位，外層通常叫 mcpServers 或 servers' };
        const auth = ((servers[name].headers || {}).Authorization || '').replace(/^Bearer /, '');
        const placeholder = /<[^<>]+>/.test(auth);
        return { ok: true, drafts: [{ suggestedId: name, title: name, url: servers[name].url, type: 'http', token: placeholder ? '' : auth, headers: {}, notes: placeholder ? ['金鑰還是範例裡的佔位文字，請填上你自己的 Token'] : [] }] };
      } catch (err) { return { ok: false, message: '看不懂這段設定。請貼上完整的 JSON（從第一個 { 到最後一個 }）' }; }
    },
    ext_test: async (entry) => {
      await wait(600);
      if (!entry.token && !entry.id) return { ok: false, message: '伺服器拒絕了這把金鑰。請確認 Token 有沒有貼完整、有沒有過期。（HTTP 401）', tools: [] };
      return { ok: true, message: '連線成功，提供 2 個工具', tools: [{ name: 'search_issues', description: '用關鍵字搜尋 Jira 議題' }, { name: 'get_issue', description: '讀取一筆議題的內容與留言' }] };
    },
    ext_save: async (entry) => {
      if (!String(entry.title || '').trim()) return { ok: false, message: '請填名稱' };
      const existing = extTools.find((tool) => tool.id === entry.id);
      const saved = existing || { id: String(entry.suggestedId || 'tool-1'), enabled: true, otherHeaders: [], type: 'http' };
      Object.assign(saved, { title: entry.title, url: entry.url, purpose: entry.purpose || '', tokenSet: Boolean(entry.token) || Boolean(saved.tokenSet) });
      if (!existing) extTools.push(saved);
      return { ok: true, tool: saved, tools: extTools };
    },
    ext_toggle: async (id, enabled) => { extTools.find((tool) => tool.id === id).enabled = enabled; return { ok: true, tools: extTools }; },
    ext_remove: async (id) => { extTools.splice(extTools.findIndex((tool) => tool.id === id), 1); return { ok: true, tools: extTools }; },
    support_about: async () => ({ ok: true, version: '0.1.0', kbFormat: 1, installDir: 'C:\\Program Files\\Deska', dataDir: 'C:\\Users\\sam\\AppData\\Roaming\\Deska', system: 'Windows-11',
      versionText: 'Deska 0.1.0\n知識庫格式：第 1 版\n系統：Windows-11\n安裝位置：C:\\Program Files\\Deska' }),
    support_status: async () => { await wait(500); return { ok: true, rows: [
      { key: 'model', title: '模型連線', state: 'ok', detail: 'demo-model：連線成功，模型有回覆。', fix: '' },
      { key: 'service', title: '問答服務', state: 'ok', detail: '執行中', fix: '' },
      { key: 'kb', title: '知識庫', state: 'bad', detail: '3 個使用中；1 個有問題', fix: '到「知識庫」分頁看原因' },
      { key: 'team', title: '團隊共享位置', state: 'ok', detail: '1 個位置，找到 2 個知識庫', fix: '' },
      { key: 'converter', title: '轉檔需要的套件', state: 'ok', detail: '可以轉 PDF 與 Office 檔', fix: '' },
      { key: 'notes', title: '筆記本', state: 'ok', detail: '12 頁筆記、2 頁隨手記待整理、3 筆提醒；存放在 C:\\Users\\sam\\Deska\\筆記', fix: '' },
      { key: 'git', title: 'git', state: 'off', detail: '沒有用到共享知識庫時不需要', fix: '' },
    ] }; },
    support_export: async () => { await wait(400); return { ok: true, path: 'C:\\Users\\sam\\Desktop\\Deska-診斷-20261222-0930.zip', message: '已存到 C:\\Users\\sam\\Desktop\\Deska-診斷-20261222-0930.zip' }; },
    open_tour: async () => { window.__tourOpened = true; },
    tour_state: async () => ({ ok: true, version: '0.1.0', seen: false, hotkey: 'Ctrl+Alt+Space', noteHotkey: 'Alt+`', defaultHotkey: 'Ctrl+Alt+Space', defaultNoteHotkey: 'Alt+`',
      model: { baseUrl: 'http://llm.corp.example/v1', model: 'qwen3.6-35b', hasKey: false, apiFormat: 'openai', apiKeyHeader: 'api-key' } }),
    // 導覽的 git 頁：?git=none 沒裝、?git=noid 裝了沒設定身分、不帶就是都好了。?nodir 表示沒有設定安裝程式的位置。
    git_state: async () => {
      const mode = window.__gitMode !== undefined ? window.__gitMode : new URLSearchParams(location.search).get('git');
      const dir = new URLSearchParams(location.search).has('nodir') ? '' : '\\\\fileserver\\software\\git';
      if (mode === 'none') return { ok: true, ready: false, installed: false, name: '', email: '', installerDir: dir };
      if (mode === 'noid') return { ok: true, ready: false, installed: true, name: '', email: '', installerDir: dir };
      return { ok: true, ready: true, installed: true, name: '王小明', email: 'ming@example.com', installerDir: dir };
    },
    git_set_identity: async (name, email) => {
      if (!String(name).trim()) return { ok: false, message: '請填名字' };
      if (!String(email).includes('@')) return { ok: false, message: 'Email 的格式不對，要像 name@example.com 這樣' };
      window.__gitIdentity = { name, email }; window.__gitMode = null;
      return { ok: true };
    },
    git_open_installer: async () => { window.__gitOpened = true; return { ok: true }; },
    tour_finish: async (action) => { window.__tourFinished = action || 'done'; return { ok: true }; },
    tour_try_note: async () => ({ ok: true }),
    show_input: async () => {}, open_notebook: async () => {}, open_settings: async () => {}, hide_window: async () => {},
    team_state: async () => teamState,
    team_set_roots: async (roots) => { teamState.roots = roots; teamState.entries = roots.length ? TEAM_ENTRIES.filter((entry) => roots.some((root) => entry.path.startsWith(root))) : []; teamState.problems = []; return teamState; },
    team_refresh: async () => teamState,
    team_trust: async (path) => { const entry = teamState.entries.find((item) => item.path === path); Object.assign(entry, { ok: true, untrusted: false, problem: '', name: 'pmic-spec', title: 'PMIC 規格整理', description: '電源管理 IC 的規格書與應用筆記。', owner: 'amy', category: '硬體', count: 12, pages: 40, last: '2026-12-01', mounted: false }); return { ok: true, state: teamState }; },
    team_sources: async (path) => ({ ok: true, kb: 'db1-uart', title: 'DB1 UART 範例知識庫', target: path, count: 2, pages: 7, last: '2026-11-03', sources: [{ path: 'uart-timing.md', date: '2026-11-03', pages: ['uart/timing'], state: 'done' }, { path: 'uart-register-map.md', date: '2026-10-28', pages: ['uart/registers', 'uart/overview'], state: 'done' }] }),
    team_hints: async (question) => ({ ok: true, hints: /uart|鮑率|奇偶/i.test(question) ? [{ path: '\\\\fileserver\\team-kb\\db1-uart.git', name: 'db1-uart', title: 'DB1 UART 範例知識庫', owner: 'kevin', pages: ['UART 時序', '暫存器總覽'], files: [] }] : [] }),
    kb_similar: async (form) => ({ ok: true, similar: /uart/i.test([form.name, form.title, form.description].join(' ')) ? [{ name: 'db1-uart', title: 'DB1 UART 範例知識庫', description: 'DB1 平台 UART 的暫存器、時序與除錯筆記。', owner: 'kevin', path: '\\\\fileserver\\team-kb\\db1-uart.git', pages: ['UART 時序', '暫存器總覽'], files: [] }] : [] }),
    kb_sources: async (target) => (target === 'D:\\kb\\my-notes' ? { ok: true, kb: 'my-notes', title: '我的筆記', target, count: 0, pages: 0, last: '', sources: [] } : {
      ok: true, kb: 'sample-uart', title: 'DB1 UART 範例知識庫', target, count: 4, pages: 9, last: '2026-12-17',
      removable: true, removing: [],
      sources: [
        { path: 'notes/bringup.md', date: '2026-12-17', times: 2, pages: ['guide/bringup', 'uart/baud-rate'], origin: 'D:\\doc\\notes\\bringup.md' },
        { path: 'notes/wiring.md', date: '2026-12-10', times: 1, pages: ['guide/wiring'], origin: '' },
        { path: 'uart-timing.md', date: '2026-12-10', times: 1, pages: ['uart/timing', 'uart/summary', 'uart/baud-rate'], origin: 'D:\\doc\\uart-timing.pdf' },
        { path: 'gpio.md', date: '2026-12-02', times: 1, pages: ['gpio/pin-mux', 'gpio/summary', 'guide/bringup'], origin: '' },
      ],
    }),
    kb_add: async (path) => {
      if (!path.trim()) return { ok: false, message: '請填入知識庫資料夾，或共享資料夾上 .git 結尾的路徑' };
      knowledgeBases.push({ name: 'new-kb', kind: 'local', target: path, title: '新加入的知識庫', confidentiality: 'internal', enabled: true, problem: '', note: '' });
      return { ok: true, message: '已加入' };
    },
    kb_set_enabled: async (target, enabled) => { knowledgeBases.find((kb) => kb.target === target).enabled = enabled; return { ok: true, message: '' }; },
    kb_remove: async (target) => { knowledgeBases.splice(knowledgeBases.findIndex((kb) => kb.target === target), 1); return { ok: true, message: '' }; },
    kb_browse: async () => 'D:\\kb\\picked-folder',
    submit: async (payload) => {
      const sessionId = payload.sessionId || 's-new';
      window.__lastSubmit = payload;
      if (Array.isArray(payload.scope)) { sessionScopes[sessionId] = payload.scope; if (payload.scope.length) lastScope = payload.scope; }
      if (!payload.sessionId) sessions.unshift({ id: sessionId, title: payload.text.slice(0, 40), createdAt: new Date().toISOString(), status: 'running', unread: false });
      setTimeout(() => play(sessionId, payload.text), 50);
      return { ok: true, sessionId };
    },
    list_sessions: async () => ({ ok: true, sessions }),
    delete_session: async (id) => { const index = sessions.findIndex((s) => s.id === id); if (index >= 0) sessions.splice(index, 1); return { ok: true, message: '' }; },
    load_session: async (sessionId) => ({
      ok: true, session: { id: sessionId }, draft: '', imageBase: '', imageToken: '', scope: sessionScopes[sessionId] || [],
      events: sessionId === 's-demo' ? demoEvents : [{ seq: 1, type: 'session.created', title: (sessions.find((s) => s.id === sessionId) || {}).title || '' }],
    }),
    chat_ready: async () => ({ sessionId: new URLSearchParams(location.search).get('session') }),
    interrupt: async () => ({ stopped: true, forced: false, message: '' }),
    session_state: async () => ({ running: false, lastSeq: 0, draftChars: 0, pushStuckSeconds: 0 }),
    report_error: async (payload) => (!payload.note.trim() ? { ok: false, message: '請寫下哪裡有錯、正確的是什麼' } : payload.note.includes('唯讀') ? { ok: false, readonly: true, message: '「DB1 UART 範例知識庫」在這台電腦上是唯讀的，不能直接修改。擁有者是 kevin，請直接找他更正。' } : { ok: true, message: '已送去更正「DB1 UART 範例知識庫」。整理完成後到「整理進度」看改了什麼，確認才會合併。' }),
    page_facts: async (reads) => ({ ok: true, pages: reads.length ? [{ kb: 'sample-uart', title: 'DB1 UART 範例知識庫', page: 'uart/baud-rate', date: '2025-08-14', old: true }, { kb: 'sample-uart', title: 'DB1 UART 範例知識庫', page: 'uart/controller', date: '2026-12-17', old: false }] : [], notes: ['「DB1 UART 範例知識庫」的共享位置有 2 筆更新還沒取回，這裡讀到的可能不是最新的。到設定頁的知識庫分頁按「更新」。'] }),
    known_links: async (hrefs) => hrefs.filter((href) => href.startsWith('sample-uart/') || href.startsWith('raw/')),
    open_chat: async () => {}, open_link: async (request) => ({ ok: false, message: `示範模式不能開啟檔案：${request.href}` }), open_settings: async () => {}, hide_window: async () => {}, resize_input: async () => {},
    orb_click: async () => {}, open_viewer: async () => {},
    page_images: async (request) => Object.fromEntries((request.srcs || []).filter((src) => !src.includes('missing')).map((src) => [src, 'assets/logo.png'])),
    get_view: async () => { try { return JSON.parse(localStorage.getItem('deska-view')); } catch (err) { return null; } },
    kb_create_defaults: async () => ({ home: 'C:\\Users\\sam\\Deska\\知識庫', owner: 'sam', identity: { name: '', email: '' }, levels: ['public', 'internal', 'confidential'] }),
    kb_create: async (form) => {
      if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(form.name)) return { ok: false, message: '代號與分類只能用小寫英數與連字號，例如 uart-driver' };
      knowledgeBases.push({ name: form.name, kind: 'local', target: form.folder, title: form.title, confidentiality: form.confidentiality, enabled: true, problem: '', note: '' });
      return { ok: true, message: '已建立知識庫', path: form.folder };
    },
    kb_unlock: async (target, key, folder) => {
      const kb = knowledgeBases.find((item) => item.target === target);
      if ((kb.kind === 'local' || kb.keyed) && key.replace(/[^a-z0-9]/gi, '').toUpperCase() !== 'ABCDEFGHJKMNPQRS') return { ok: false, message: '[錯誤] 維護金鑰不對\n  下一步：確認金鑰有沒有打錯；金鑰可能已經換過，請向分享這個知識庫的人要新的' };
      if (kb.kind === 'local') { kb.link.key = 'unlocked'; return { ok: true, message: '已解鎖。這個工作複本現在可以入庫與推送。' }; }
      Object.assign(kb, { kind: 'local', target: folder, enabled: true, cloneFolder: '', keyed: false, link: { origin: target, ahead: 0, behind: 0, reachable: true, error: '', key: 'unlocked', busy: '' } });
      return { ok: true, message: `已取回可編輯的複本：${folder}` };
    },
    kb_share: async (target, folder) => {
      if (!folder.trim()) return { ok: false, message: '請選擇共享資料夾' };
      const kb = knowledgeBases.find((item) => item.target === target);
      const path = folder.replace(/[\\/]+$/, '') + '\\' + kb.name + '.git';
      kb.link = { origin: path, ahead: 0, behind: 0, reachable: true, error: '', key: 'unlocked', busy: '' };
      return { ok: true, message: `已分享到：${path}`, path, key: 'ABCD-EFGH-JKMN-PQRS' };
    },
    kb_push: async (target) => { const kb = knowledgeBases.find((item) => item.target === target); if (kb.link.behind > 0) return { ok: false, message: `[錯誤] 共享位置有 ${kb.link.behind} 筆別人推送的新變更，要先取得才能推送` }; const count = kb.link.ahead; kb.link.ahead = 0; return { ok: true, message: `已推送 ${count} 筆變更到：${kb.link.origin}` }; },
    kb_pull: async (target) => { const kb = knowledgeBases.find((item) => item.target === target); const count = kb.link.behind; if (kb.link.ahead > 0) { kb.link.behind = 0; return { ok: true, merging: true, message: `本機與共享位置各自有新的變更（本機 ${kb.link.ahead} 筆、共享位置 ${count} 筆），已開始合併。進度在「整理進度」視窗，完成後等你確認。` }; } kb.link.behind = 0; return { ok: true, message: `已取得 ${count} 筆新變更，現在與共享位置一致。` }; },
    kb_key_new: async () => ({ ok: true, message: '', key: 'WXYZ-2345-6789-ABCD' }),
    open_path: async () => true,
    source_remove_info: async (target, name) => ({ ok: true, name, confirm: name.split('/').pop(), title: 'DB1 UART 範例知識庫', sole: ['gpio/pin-mux', 'gpio/summary'], shared: ['guide/bringup'] }),
    source_remove: async (target, name, typed) => (typed.trim() === name.split('/').pop()
      ? { ok: true, message: '已開始移除，進度在「整理進度」視窗。' } : { ok: false, message: `輸入的檔名不對。要移除請輸入：${name.split('/').pop()}` }),
    kb_delete_info: async (target) => { const kb = knowledgeBases.find((item) => item.target === target); return { ok: true, name: kb.name, title: kb.title, path: kb.target, pages: 12, sources: 5, unpushed: kb.name === 'sample-uart' ? { count: 3 } : null, recycle: true, blocked: '' }; },
    kb_delete: async (target, typed) => { const index = knowledgeBases.findIndex((item) => item.target === target); if (typed !== knowledgeBases[index].name) return { ok: false, message: '輸入的代號不對' }; const [gone] = knowledgeBases.splice(index, 1); return { ok: true, message: `已刪除「${gone.title}」，資料夾在資源回收筒，需要時可以還原` }; },
    context_menu: async (enable) => { if (typeof enable === 'boolean') state.menu = enable; return { supported: true, installed: !!state.menu, error: '' }; },
    open_add: async () => {},
    ingest_summary: async () => ({ working: 1, ready: 1, failed: 0, queued: 0, stopped: 0, step: '「我的筆記」：寫入與檢查中：已處理 1/2 份' }),
    orb_drag: async () => {},
    reset_positions: async () => ({ ok: true }),
    add_state: async () => { if (query.has('slow')) await new Promise((done) => setTimeout(done, 1500)); return addState; },
    add_jobs: async () => addState.jobs,
    // ?dupwait=毫秒：示範比對要花一點時間的情況
    add_duplicates: async () => (await new Promise((done) => setTimeout(done, Number(query.get('dupwait') || 0))), { ok: true, checking: false, note: '', items: [
      { path: 'D:\\doc\\uart-timing.pdf', name: 'uart-timing.md', matches: [
        { kb: 'db1-uart', title: 'DB1 UART 範例知識庫', repo: '\\\\fileserver\\team-kb\\db1-uart.git', source: 'uart-timing.md', date: '2026-11-03', level: 'same', ratio: 1, shared: 42, total: 42, exact: true, target: '', sameName: true },
        { kb: 'sample-kb', title: '範例知識庫', repo: 'D:\\kb\\sample-kb\\.git', source: 'uart/timing-notes.md', date: '2026-10-12', level: 'partial', ratio: 0.46, shared: 19, total: 42, exact: false, target: 'D:\\kb\\sample-kb', sameName: false },
      ] },
      { path: 'D:\\doc\\notes\\bringup.md', name: 'notes/bringup.md', matches: [
        { kb: 'bsp-notes', title: 'BSP 開機流程筆記', repo: '\\\\fileserver\\team-kb\\bsp\\bsp-notes.git', source: 'bringup-checklist.md', date: '2026-09-20', level: 'partial', ratio: 0.5, shared: 3, total: 6, exact: false, target: '', sameName: false },
      ] },
    ].filter((item) => addState.paths.some((p) => item.path === p || item.path.startsWith(p + '\\'))) }),
    add_versions: async (target) => ({ ok: true, versions: target === 'D:\\kb\\sample-kb' && addState.items.some((item) => item.name === 'gpio_V2_20261201.md') ? [{ path: 'D:\\doc\\gpio_V2_20261201.md', name: 'gpio_V2_20261201.md', old: 'gpio.md' }] : [] }),
    add_pick: async () => addState,
    add_remove_path: async (path) => { addState.paths = addState.paths.filter((p) => p !== path); addState.items = addState.items.filter((i) => i.path !== path); return addState; },
    add_clear: async () => { addState.paths = []; addState.items = []; return addState; },
    add_submit: async () => { addState.paths = []; addState.items = []; addState.jobs.push({ id: 'j-new', kb_title: 'DB1 UART 範例知識庫', state: 'working', step: '寫入與檢查中：已處理 0/3 份', step_started_at: Date.now() / 1000 - 95, activity: '', error: '', messages: [], sources: [], pending: ['uart-timing.md', 'notes/bringup.md', 'notes/pinout.md'], stop_reason: '', queue_note: '', rescue: {}, workers: [{ label: 'uart-timing.md', phase: '寫入中', source: 'uart-timing.md', activity: '第 4 步：寫入頁面 wiki/uart/timing.md', started_at: Date.now() / 1000 - 95, model_state: 'thinking', model_since: Date.now() / 1000 - 42, model_chars: 3260, model_last_at: Date.now() / 1000, model_tail: '這一段講的是鮑率誤差的容許範圍，應該放在 timing 頁而不是另開一頁', model_note: '' }, { label: 'notes/bringup.md', phase: '檢查中', source: 'notes/bringup.md', activity: '第 2 步：執行 kb resolve raw/notes/bringup.md#2', started_at: Date.now() / 1000 - 20, model_state: 'waiting', model_since: Date.now() / 1000 - 8, model_chars: 0, model_last_at: 0, model_tail: '', model_note: '' }] }); return { ok: true, state: addState }; },
    merge_versions: async (jobId, name) => (name === 'uart/legacy' ? { ok: true, merged: MERGE_TEXT.mine, mine: MERGE_TEXT.mine, theirs: null, file: 'x' } : { ok: true, ...MERGE_TEXT, file: 'x' }),
    merge_adjust: async (jobId, name, action, text) => {
      const item = addState.jobs[0].merge_items.find((entry) => entry.id === name);
      if (action === 'open') return { ok: true, message: '已開啟檔案。改完存檔後，按「重新檢查」。', state: addState };
      if (action === 'again') Object.assign(item, { how: 'merged', note: `照你的指示重新合併：${text}` });
      else if (action === 'recheck') Object.assign(item, { how: 'merged', note: '你手動修改過。' });
      else Object.assign(item, { how: action, note: `你選擇整個採用${action === 'mine' ? '本機' : '共享位置'}的版本。` });
      return { ok: true, message: '已更新。', state: addState };
    },
    preview_job_page: async () => ({ ok: true, message: '' }),
    ingest_action: async (action, id) => { const job = addState.jobs.find((j) => j.id === id);
      if (action === 'stop') { Object.assign(job, { state: 'stopped', step: '已停止', stop_reason: '你按了停止' }); return { ok: true, message: '已停止。', state: addState }; }
      if (action === 'resume' || action === 'retry') { Object.assign(job, { state: 'queued', step: '排隊中', queue_note: '同時整理的數量已達上限（5），下一個就輪到' }); return { ok: true, message: '', state: addState }; }
      if (action === 'dismiss') addState.jobs = addState.jobs.filter((j) => j.id !== id); else { job.state = action === 'merge' ? 'merged' : 'discarded'; job.step = action === 'merge' ? '已合併到知識庫' : '已捨棄，知識庫沒有變動'; } return { ok: true, message: action === 'merge' ? '已合併到「DB1 UART 範例知識庫」。' : '', state: addState }; },
    get_activity: async () => ({ running: Number(new URLSearchParams(location.search).get('running') || 1), unread: Number(new URLSearchParams(location.search).get('unread') || 0), failed: false }),
  };

  // 示範資料的圖片不經過服務，直接換成內嵌的示意圖。
  new MutationObserver(() => {
    document.querySelectorAll('img[src*="demo.svg"]').forEach((img) => { img.src = TINY_IMAGE; });
  }).observe(document.documentElement, { childList: true, subtree: true });
})();
