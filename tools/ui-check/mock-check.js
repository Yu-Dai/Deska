/*
 * 用示範資料（?mock）檢查所有頁面：能否載入、有沒有腳本錯誤或橫向溢出、基本互動是否正常，並存下截圖。
 *   node tools/ui-check/mock-check.js ui 輸出資料夾
 * 需要 Playwright 與 Chromium。
 */
const { chromium } = require('playwright');
const path = require('path');
const http = require('http');
const fs = require('fs');
const root = process.argv[2], out = process.argv[3];
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.woff2': 'font/woff2', '.json': 'application/json' };
const server = http.createServer((req, res) => {
  const file = path.join(root, decodeURIComponent(req.url.split('?')[0]));
  if (!file.startsWith(root) || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'content-type': types[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
});
(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch();
  const shots = [
    ['chat-light', '/chat.html?mock&session=s-demo', 560, 820, 'light', 2500],
    ['chat-dark', '/chat.html?mock&session=s-demo', 560, 820, 'dark', 2500],
    ['settings-kb', '/settings.html?mock', 900, 700, 'light', 600],
    ['settings-model', '/settings.html?mock&tab=model', 900, 760, 'light', 600],
    ['settings-window-dark', '/settings.html?mock&tab=window', 900, 520, 'dark', 600],
    ['addkb', '/addkb.html?mock', 680, 980, 'light', 600],
    ['addkb-dark', '/addkb.html?mock', 680, 980, 'dark', 600],
    ['input', '/input.html?mock', 720, 130, 'light', 400],
    ['settings-about', '/settings.html?mock&tab=about', 920, 1000, 'light', 1400],
    ['settings-about-dark', '/settings.html?mock&tab=about', 920, 1000, 'dark', 1400],
    ['settings-kb-outdated', '/settings.html?mock&outdated', 900, 760, 'light', 600],
    ['tour', '/tour.html?mock', 760, 700, 'light', 500],
    ['tour-dark', '/tour.html?mock', 760, 700, 'dark', 500],
    ['orb', '/orb.html?mock&unread=2', 96, 96, 'light', 700],
  ];
  const problems = [];
  for (const [name, url, width, height, scheme, wait] of shots) {
    const page = await browser.newPage({ viewport: { width, height }, colorScheme: scheme, deviceScaleFactor: 1 });
    // 呼吸圖示的自訂圖 assets/orb.png 是選用的，不存在時的 404 不算問題。
    page.on('console', (m) => { if (m.type() === 'error' && name !== 'orb') problems.push(`${name}: console ${m.text()}`); });
    page.on('pageerror', (e) => problems.push(`${name}: ${e.message}`));
    await page.goto(base + url);
    await page.waitForTimeout(wait);
    if (name.startsWith('input') || name === 'orb') await page.evaluate(() => { document.documentElement.style.background = 'repeating-conic-gradient(#8884 0 25%, #0000 0 50%) 0 0/16px 16px'; });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    if (overflow) problems.push(`${name}: 橫向溢出`);
    await page.screenshot({ path: path.join(out, name + '.png') });
    await page.close();
  }
  // 互動：聊天面板送出追問，確認串流與完成
  const page = await browser.newPage({ viewport: { width: 560, height: 820 } });
  page.on('pageerror', (e) => problems.push(`interact: ${e.message}`));
  await page.goto(base + '/chat.html?mock&session=s-demo');
  await page.waitForTimeout(1500);
  // 回答下面列出這一輪讀過的頁面與入庫日期；超過一年的標「較舊」，本機複本落後時提醒
  const readText = await page.locator('.msg-sources').innerText().catch(() => '');
  if (!readText.includes('DB1 UART 範例知識庫／uart/baud-rate') || !readText.includes('2025-08-14 入庫') || !readText.includes('較舊') || !readText.includes('還沒取回')) problems.push('回答下面沒有列出讀過的頁面與入庫日期：' + readText);
  if (await page.locator('.msg-sources .status').count() !== 1) problems.push('只有超過一年的那一頁要標「較舊」');
  await page.locator('.msg-sources').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, 'chat-read-pages.png') });
  // 內容有錯：沒寫內容要擋下；唯讀的知識庫告訴使用者找誰；可以寫的送去更正
  await page.click('.msg-wrong'); await page.waitForTimeout(100);
  await page.click('.msg-fix >> text=送出更正'); await page.waitForTimeout(150);
  if (!(await page.locator('.msg-fix-status').innerText()).includes('請寫下') || !(await page.locator('.msg-fix textarea').isVisible())) problems.push('沒寫更正內容時要擋下並留著表單');
  await page.fill('.msg-fix textarea', '這個是唯讀的'); await page.click('.msg-fix >> text=送出更正'); await page.waitForTimeout(150);
  if (!(await page.locator('.msg-fix-status').innerText()).includes('擁有者是 kevin，請直接找他更正') || await page.locator('.msg-fix textarea').count() !== 0) problems.push('唯讀的知識庫要告訴使用者找擁有者');
  await page.evaluate(() => { document.querySelector('.msg-fix').remove(); document.querySelector('.msg-wrong').hidden = false; });
  await page.click('.msg-wrong'); await page.fill('.msg-fix textarea', '誤差容許範圍不是 2%，新版規格書改成 3%。');
  await page.locator('.msg-fix').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, 'chat-fix.png') });
  await page.click('.msg-fix >> text=送出更正'); await page.waitForTimeout(150);
  if (!(await page.locator('.msg-fix-status').innerText()).includes('已送去更正') || await page.locator('.msg-fix >> text=查看整理進度').count() !== 1) problems.push('送出更正後沒有說明，或沒有「查看整理進度」');
  // 用量環：有回覆之後顯示百分比；超過八成要變色提醒
  const usage = await page.evaluate(() => { const box = document.getElementById('usage'); return { hidden: box.hidden, text: document.getElementById('usage-text').textContent, level: box.dataset.level, tip: box.getAttribute('data-tip') || '' }; });
  if (usage.hidden || usage.text !== '84%' || usage.level !== 'warn' || !usage.tip.includes('還剩 7,160')) problems.push('用量環不對：' + JSON.stringify(usage));
  // 模型把出處寫成一般文字時：知識庫裡真的有的變成可以點的連結，其他像路徑的文字維持原樣
  const refs = await page.evaluate(() => [...document.querySelectorAll('.msg.md a')].map((link) => link.getAttribute('href')));
  if (!refs.includes('sample-uart/uart/baud-rate')) problems.push('寫成文字的出處沒有變成連結：' + JSON.stringify(refs));
  if (refs.includes('dev/ttyS0')) problems.push('不是知識庫檔案的路徑不應該變成連結');
  const diagrams = await page.locator('.diagram svg').count();
  if (diagrams !== 2) problems.push(`mermaid 圖數量 ${diagrams}`);
  await page.fill('#message', '那奇偶校驗呢');
  await page.keyboard.press('Shift+Enter');
  await page.keyboard.type('第二行');
  if (!(await page.inputValue('#message')).includes('\n')) problems.push('Shift+Enter 沒有換行');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(400);
  if (!(await page.locator('#working').isVisible())) problems.push('送出後沒有顯示進行中');
  // 等待期間要有會動的狀態列，說明目前在做什麼
  const firstLabel = await page.locator('.pending .pending-label').innerText().catch(() => '');
  if (!firstLabel.includes('等待模型回應')) problems.push('送出後沒有顯示等待中的狀態：' + firstLabel);
  await page.waitForFunction(() => (document.querySelector('.pending-label') || {}).textContent === '模型正在思考', null, { timeout: 4000 }).catch(() => problems.push('思考時狀態列沒有更新'));
  await page.waitForFunction(() => (document.querySelector('.pending-label') || {}).textContent === '正在查詢知識庫', null, { timeout: 4000 }).catch(() => problems.push('查知識庫時狀態列沒有更新'));
  if (!(await page.locator('.pending').isVisible()) || (await page.locator('.pending').boundingBox()).y > 820) problems.push('等待狀態列不在畫面內（送出後要捲到最下面）');
  await page.screenshot({ path: path.join(out, 'chat-pending.png') });
  await page.waitForSelector('#working', { state: 'hidden', timeout: 8000 });
  const last = await page.locator('.msg.md').last().innerText();
  if (!last.includes('示範回覆')) problems.push('沒有收到串流回覆：' + last);
  if (last.includes('think') || last.includes('整理成一句話')) problems.push('寫在 <think> 裡的思考不應該出現在正文：' + last);
  if (await page.locator('.pending').count() !== 0) problems.push('完成後等待狀態列應該消失');
  // 剛回答完：團隊有還沒加入、可能相關的知識庫時提醒，可以直接加入再問；重看舊對話時不提醒
  await page.waitForTimeout(200);
  if (await page.locator('.team-hint').count() !== 1) problems.push('回答完沒有提醒團隊還有相關的知識庫（或重看舊對話時也提醒了）：' + await page.locator('.team-hint').count());
  const hintText = await page.locator('.team-hint').innerText().catch(() => '');
  if (!hintText.includes('團隊的「DB1 UART 範例知識庫」可能也有相關內容') || !hintText.includes('UART 時序') || !hintText.includes('kevin')) problems.push('提醒的內容不對：' + hintText);
  await page.locator('.team-hint').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, 'chat-team-hint.png') });
  await page.click('.team-hint button'); await page.waitForTimeout(200);
  if (!(await page.locator('.team-hint').innerText()).includes('已加入') || (await page.locator('.team-hint button').innerText()) !== '用它再問一次') problems.push('按加入之後沒有變成可以再問一次');
  // 思考區塊：預設收起，點了才展開
  const thinks = page.locator('.think');
  if (await thinks.count() < 3) problems.push('思考區塊數量不對：' + await thinks.count());
  if (await page.locator('.think-body:visible').count() !== 0) problems.push('思考區塊應該預設收起');
  await thinks.last().locator('.think-head').click(); await page.waitForTimeout(100);
  if (!(await thinks.last().locator('.think-body').innerText()).includes('整理成一句話')) problems.push('展開後沒有顯示思考內容');
  if (await thinks.last().locator('.think-body strong').count() !== 1 || await thinks.last().locator('.think-body li').count() !== 2) problems.push('思考內容沒有排版成 Markdown');
  await page.screenshot({ path: path.join(out, 'chat-think.png') });
  await thinks.last().locator('.think-head').click();
  if (await page.inputValue('#message') !== '') problems.push('送出後輸入框沒有清空');
  // 提示文字不能超出視窗：最上方工具列的按鈕、最右邊的按鈕都要檢查
  for (const id of ['#btn-history', '#btn-settings']) {
    await page.hover(id); await page.waitForTimeout(150);
    const box = await page.locator('.tip').boundingBox();
    if (!box || box.y < 0 || box.x < 0 || box.x + box.width > 560 || box.y + box.height > 820) problems.push(`${id} 的提示超出視窗：${JSON.stringify(box)}`);
  }
  await page.screenshot({ path: path.join(out, 'chat-tip.png') });
  // 分頭查詢：每個 subagent 底下一行顯示目前的動作，做完收成一行
  const subs = await page.evaluate(async () => {
    const sid = new URLSearchParams(location.search).get('session');
    let seq = 9000;
    const send = (event) => Deska.emit('session-event', { sessionId: sid, event });
    send({ seq: ++seq, type: 'turn.started', ts: new Date().toISOString() });
    send({ seq: ++seq, type: 'assistant.message', text: '', toolCalls: [{ id: 'd1', name: 'delegate', input: { goal: 'UART 驅動的初始化流程' } }, { id: 'd2', name: 'delegate', input: { goal: '中斷處理' } }] });
    send({ seq: ++seq, type: 'subagent.started', callId: 'd1', subagentId: 'sub-1', goal: 'x', ts: new Date(Date.now() - 72000).toISOString() });
    send({ seq: ++seq, type: 'subagent.started', callId: 'd2', subagentId: 'sub-2', goal: 'y', ts: new Date(Date.now() - 48000).toISOString() });
    send({ type: 'subagent.event', subagentId: 'sub-1', event: { type: 'assistant.message', toolCalls: [{ name: 'wiki__ReadWiki', input: { pages: ['uart/init', 'uart/clock'] } }] } });
    send({ type: 'subagent.event', subagentId: 'sub-2', event: { type: 'assistant.message', toolCalls: [{ name: 'wiki__SearchWiki', input: { terms: 'ISR handler' } }] } });
    const running = [...document.querySelectorAll('.step-sub')].map((el) => el.textContent);
    send({ seq: ++seq, type: 'subagent.finished', callId: 'd2', subagentId: 'sub-2', reason: 'done', tokens: 1, ts: new Date().toISOString() });
    const afterOne = [...document.querySelectorAll('.step-sub')].map((el) => el.textContent);
    return { running, afterOne };
  });
  if (subs.running.length !== 2 || !subs.running[0].includes('閱讀頁面：uart/init、uart/clock') || !subs.running[0].includes('第 1 步') || !subs.running[0].includes('1 分 1')) problems.push('分頭查詢沒有顯示目前的動作：' + JSON.stringify(subs.running));
  if (!subs.afterOne[1].startsWith('已交回摘要（1 步，4')) problems.push('分頭查詢做完沒有收成一行：' + subs.afterOne[1]);
  await page.locator('.step-sub').first().scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, 'chat-subagents.png') });
  await page.evaluate(() => { const sid = new URLSearchParams(location.search).get('session'); Deska.emit('session-event', { sessionId: sid, event: { seq: 9999, type: 'turn.finished', reason: 'interrupted', ts: new Date().toISOString() } }); });
  const subStopped = await page.locator('.step-sub').first().innerText();
  if (!subStopped.startsWith('沒有完成：已停止')) problems.push('這一輪結束後分頭查詢還在計時：' + subStopped);
  // 按「停止回答」：馬上有反應；就算停止的通知沒有送到畫面，畫面也會自己去讀現在的狀況，不會一直停在「正在處理」。
  const startTurn = () => page.evaluate(() => { const sid = new URLSearchParams(location.search).get('session'); Deska.emit('session-event', { sessionId: sid, event: { type: 'turn.started' } }); });
  await startTurn();
  await page.click('#btn-stop');
  await page.waitForTimeout(200);
  if (!(await page.locator('#working-text').innerText()).includes('正在停止') || !(await page.locator('#btn-stop').isDisabled())) problems.push('按了停止回答，畫面沒有馬上顯示正在停止');
  await page.waitForFunction(() => document.getElementById('working').hidden, null, { timeout: 8000 }).catch(() => problems.push('停止的通知沒送到時，畫面一直停在處理中'));
  // 回答進行中卻很久沒有任何更新：畫面要自己去問。模型真的沒輸出就寫出等了多久；其實已經結束就重新讀取。
  await page.evaluate(() => { window.__realState = window.DeskaMock.session_state; window.DeskaMock.session_state = async () => ({ running: true, lastSeq: 0, draftChars: 0, pushStuckSeconds: 0 }); });
  await startTurn();
  await page.waitForFunction(() => /模型已經 \d+ 秒沒有新的輸出/.test(document.getElementById('working-text').textContent), null, { timeout: 40000 }).catch(() => problems.push('模型很久沒有輸出時，畫面沒有說明等了多久'));
  await page.evaluate(() => { window.DeskaMock.session_state = window.__realState; });
  await page.waitForFunction(() => document.getElementById('working').hidden, null, { timeout: 15000 }).catch(() => problems.push('回答其實已經結束、畫面沒收到通知時，沒有自己重新讀取'));
  // 複製按鈕：每則回答一個、每個程式碼區塊一個；按了要真的複製到 Markdown 原文
  if (await page.locator('.msg-actions .copy-btn').count() < 1) problems.push('回答底下沒有複製按鈕');
  await page.evaluate(() => { window.__copied = null; navigator.clipboard.writeText = async (text) => { window.__copied = text; }; });
  await page.locator('.msg-actions .copy-btn').first().click();
  await page.waitForTimeout(150);
  const copied = await page.evaluate(() => window.__copied);
  if (!copied || !copied.includes('```mermaid')) problems.push('複製的內容不是 Markdown 原文：' + String(copied).slice(0, 60));
  // 回答還在輸出時：寫完的圖馬上畫，不等整則結束；還在寫的圖不畫（邊寫邊畫會一直閃），只顯示說明
  const live = await page.evaluate(async () => {
    const box = document.createElement('div');
    document.body.appendChild(box);
    const closed = '前言\n\n```mermaid\nflowchart LR\n  A[開始] --> B[結束]\n```\n\n後面還在寫';
    await DeskaRender.markdown(box, closed, { final: false });
    const closedDrawn = box.querySelectorAll('.diagram svg').length;
    const open = '```mermaid\nflowchart LR\n  A[開始] --> B[中間]\n  B --> C[結';
    await DeskaRender.markdown(box, open, { final: false });
    const openDrawn = box.querySelectorAll('.diagram svg').length;
    const openText = box.textContent;
    await DeskaRender.markdown(box, '```js\nlet a = 1;\n```', { final: true });
    const codeCopy = box.querySelectorAll('.code-block .copy-btn').length;
    box.remove();
    return { closedDrawn, openDrawn, openText, codeCopy };
  });
  if (live.closedDrawn !== 1) problems.push('輸出途中，已經寫完的圖沒有馬上畫出來');
  if (live.openDrawn !== 0 || !live.openText.includes('流程圖產生中')) problems.push('還在寫的圖應該只顯示說明、寫完才畫：' + JSON.stringify(live));
  if (live.codeCopy !== 1) problems.push('程式碼區塊沒有複製按鈕');
  // 點相對路徑的連結：交給殼層找檔案，不是直接當網址開
  const asked = await page.evaluate(async () => {
    const calls = [];
    const original = Deska.call;
    Deska.call = (name, ...args) => { if (name === 'open_link') { calls.push(args[0]); return Promise.resolve({ ok: true }); } return original(name, ...args); };
    const link = document.createElement('a');
    link.href = 'uart/baud-rate.md'; link.textContent = '來源';
    document.querySelector('.msg.md').appendChild(link);
    link.click();
    await new Promise((r) => setTimeout(r, 50));
    Deska.call = original; link.remove();
    return calls;
  });
  if (asked.length !== 1 || asked[0].href !== 'uart/baud-rate.md') problems.push('點連結沒有交給殼層處理：' + JSON.stringify(asked));
  // 知識庫頁面在檢視視窗排版顯示
  const pageView = await browser.newPage({ viewport: { width: 900, height: 700 } });
  await pageView.goto(base + '/viewer.html?mock');
  await pageView.evaluate(() => localStorage.setItem('deska-view', JSON.stringify({ kind: 'page', title: '範例／wiki/uart/baud-rate.md', kb: 'sample', path: 'wiki/uart/baud-rate.md', content: '---\ntitle: 鮑率\n---\n\n# 鮑率設定\n\n見 [奇偶校驗](parity.md)。\n\n![拓撲圖](assets/manual/img-001.png)\n\n> [AI 描述，請對照原圖]\n>\n> 類型：方塊圖\n>\n> ```mermaid\n> flowchart LR\n> A["IC-S L1"] --> B["IC-M"]\n> ```\n\n![不見的圖](assets/manual/missing.png)' })));
  await pageView.reload(); await pageView.waitForTimeout(600);
  if (await pageView.locator('article.page h1').innerText().catch(() => '') !== '鮑率設定') problems.push('檢視視窗沒有排版顯示頁面');
  if (await pageView.locator('#zoom-in').isVisible()) problems.push('顯示頁面時不該出現縮放按鈕');
  await pageView.waitForTimeout(1500);
  const shown = await pageView.evaluate(() => [...document.querySelectorAll('article.page img')].map((img) => ({ src: img.getAttribute('src'), ok: img.naturalWidth > 0, alt: img.alt })));
  if (shown.length !== 1 || !shown[0].ok) problems.push('檢視視窗沒有顯示頁面引用的知識庫圖片：' + JSON.stringify(shown));
  if (!(await pageView.locator('article.page .img-missing').innerText().catch(() => '')).includes('assets/manual/missing.png')) problems.push('找不到的圖片沒有標出路徑');
  if (await pageView.locator('article.page blockquote .diagram svg').count() !== 1) problems.push('檢視視窗沒有畫出引用區塊裡的流程圖');
  await pageView.screenshot({ path: path.join(out, 'viewer-page.png') });
  await pageView.click('#mode'); await pageView.waitForTimeout(150);
  const sourceText = await pageView.locator('#canvas pre.source').innerText().catch(() => '');
  if (!sourceText.startsWith('---\ntitle: 鮑率') || !sourceText.includes('](assets/manual/img-001.png)')) problems.push('切到原始文字沒有顯示檔案原文');
  if (await pageView.locator('#mode').innerText() !== '看排版結果') problems.push('原始文字模式的按鈕文字不對');
  await pageView.screenshot({ path: path.join(out, 'viewer-source.png') });
  await pageView.click('#mode'); await pageView.waitForTimeout(300);
  if (await pageView.locator('article.page h1').count() !== 1) problems.push('切不回排版結果');
  await pageView.evaluate(() => localStorage.removeItem('deska-view'));
  await pageView.close();
  // 點流程圖：在放大檢視的分頁開啟，可以縮放
  const [viewer] = await Promise.all([page.context().waitForEvent('page'), page.locator('.diagram.is-zoomable').first().click()]);
  await viewer.waitForTimeout(800);
  // 第一張是流程圖：放大後框裡的文字要還在（流程圖的文字是 HTML，曾經被清掉只剩空框）
  if (!(await viewer.locator('#canvas').innerText()).includes('驅動程式初始化')) problems.push('放大檢視的流程圖沒有文字');
  viewer.on('pageerror', (e) => problems.push(`viewer: ${e.message}`));
  if (await viewer.locator('#canvas svg').count() !== 1) problems.push('放大檢視沒有顯示圖');
  const before = (await viewer.locator('#canvas svg').boundingBox()).width;
  await viewer.click('#zoom-in'); await viewer.waitForTimeout(100);
  const after = (await viewer.locator('#canvas svg').boundingBox()).width;
  if (!(after > before * 1.2)) problems.push(`放大沒有作用：${before} → ${after}`);
  await viewer.setViewportSize({ width: 1100, height: 760 }); await viewer.click('#zoom-fit'); await viewer.waitForTimeout(150);
  await viewer.screenshot({ path: path.join(out, 'viewer.png') });
  await viewer.close();
  await page.click('#btn-history'); await page.waitForTimeout(300);
  // 刪除對話：先按垃圾桶出現確認，按「保留」不刪；再按一次並確認才刪
  const rows = await page.locator('.drawer-row').count();
  await page.locator('.drawer-row .btn-icon').last().click(); await page.waitForTimeout(150);
  if (!(await page.locator('.drawer-confirm').innerText()).includes('刪除「GPIO')) problems.push('刪除對話沒有顯示確認');
  await page.screenshot({ path: path.join(out, 'chat-history.png') });
  await page.click('.drawer-confirm >> text=保留'); await page.waitForTimeout(150);
  if (await page.locator('.drawer-row').count() !== rows) problems.push('按保留後不應該刪除');
  await page.locator('.drawer-row .btn-icon').last().click(); await page.waitForTimeout(150);
  await page.click('.drawer-confirm >> text=刪除'); await page.waitForTimeout(300);
  if (await page.locator('.drawer-row').count() !== rows - 1) problems.push('確認後應該少一筆對話');
  // 設定頁：加入知識庫的錯誤訊息、切換開關
  const s = await browser.newPage({ viewport: { width: 900, height: 700 } });
  s.on('pageerror', (e) => problems.push(`settings: ${e.message}`));
  await s.goto(base + '/settings.html?mock'); await s.waitForTimeout(500);
  if (await s.locator('#kb-add-panel').isVisible()) problems.push('「加入現有的位置」的表單一開始應該收著');
  await s.click('#kb-add-open'); await s.waitForTimeout(150);
  await s.click('#kb-add'); await s.waitForTimeout(200);
  if (!(await s.locator('#kb-path-field.is-error').count())) problems.push('空路徑沒有顯示錯誤');
  if (await s.locator('#kb-list .kb-item').count() !== 4) problems.push('知識庫清單數量不對');
  if (!(await s.locator('.kb-item').first().locator('.kb-sources').innerText()).includes('4 份來源・9 頁・最後更新 2026-12-17')) problems.push('知識庫列表沒有顯示來源概況');
  await s.click('.kb-item .kb-sources button'); await s.waitForTimeout(300);
  if (await s.locator('.sources-dialog.is-open .sources-row').count() !== 4) problems.push('設定頁的來源面板沒有打開');
  await s.screenshot({ path: path.join(out, 'settings-sources.png') });
  // 移除來源：垃圾桶不會把那一列展開；要輸入檔名才能按移除
  if (await s.locator('.sources-dialog .sources-trash').count() !== 4) problems.push('每份來源右邊都要有移除按鈕');
  await s.locator('.sources-dialog .sources-trash').first().click(); await s.waitForTimeout(300);
  const removeText = await s.locator('.sources-dialog .dialog-body').innerText();
  if (!removeText.includes('會刪除 2 頁') || !removeText.includes('修改 1 頁') || !removeText.includes('原始檔不會動')) problems.push('移除確認畫面沒有列出影響範圍：' + removeText.slice(0, 200));
  const expected = (await s.locator('.sources-dialog .field .mono').first().innerText()).trim();
  if (!(await s.locator('.sources-dialog .btn-danger').isDisabled())) problems.push('還沒輸入檔名時，移除按鈕要是停用的');
  await s.fill('#remove-confirm', expected + 'x');
  if (!(await s.locator('.sources-dialog .btn-danger').isDisabled())) problems.push('檔名輸入不對時，移除按鈕要是停用的');
  await s.screenshot({ path: path.join(out, 'settings-remove-source.png') });
  await s.click('.sources-dialog .sources-actions .btn-secondary'); await s.waitForTimeout(200);
  if (await s.locator('.sources-dialog.is-open .sources-row').count() !== 4) problems.push('按「保留這份來源」要回到來源清單');
  await s.locator('.sources-dialog .sources-trash').first().click(); await s.waitForTimeout(300);
  await s.fill('#remove-confirm', expected);
  await s.click('.sources-dialog .btn-danger'); await s.waitForTimeout(300);
  if (await s.locator('.sources-dialog.is-open').count() !== 0) problems.push('確認移除後面板要關閉');
  await s.locator('#kb-switch-1').evaluate((n) => n.click()); await s.waitForTimeout(300);
  if (!(await s.locator('#kb-count').innerText()).includes('已啟用 4 個')) problems.push('切換開關後計數沒更新：' + await s.locator('#kb-count').innerText());
  if (!(await s.locator('#ingest-badge').innerText()).includes('整理中 1、等你確認合併 1')) problems.push('設定頁沒有顯示入庫概況：' + await s.locator('#ingest-badge').innerText());
  // 需要等待的操作：按鈕要顯示轉圈、不能連按，頂端出現進度線
  await s.click('#tabbtn-model');
  await s.click('#m-test'); await s.waitForTimeout(350);
  if (!(await s.locator('#m-test.is-busy .spinner').count())) problems.push('測試連線等待中，按鈕沒有顯示轉圈');
  if (!(await s.locator('.busy-bar').isVisible())) problems.push('等待中沒有顯示頂端的進度線');
  await s.waitForTimeout(600);
  if (await s.locator('#m-test.is-busy').count()) problems.push('完成後按鈕沒有恢復');
  // API 格式與整理用的另一個模型
  await s.click('#m-format button[data-value="anthropic"]');
  if (!(await s.locator('#m-base-url-hint').innerText()).includes('/messages')) problems.push('選 Anthropic 格式後，模型 URL 的說明沒有跟著換');
  await s.click('#m-format button[data-value="openai"]');
  if (await s.locator('#o-fields').isVisible()) problems.push('沒打開「整理用另一個模型」時不該看到它的欄位');
  await s.locator('#o-enabled').evaluate((box) => box.click());
  if (!(await s.locator('#o-model').isVisible())) problems.push('打開「整理用另一個模型」後沒有出現欄位');
  if ((await s.locator('#o-format button[aria-pressed="true"]').getAttribute('data-value')) !== 'anthropic') problems.push('整理用模型的 API 格式沒有照設定顯示');
  await s.locator('#o-test').scrollIntoViewIfNeeded();
  await s.screenshot({ path: path.join(out, 'settings-organize-model.png') });
  if (await s.locator('.busy-bar').isVisible()) problems.push('完成後進度線沒有消失');
  await s.click('#tabbtn-kb');
  if (await s.locator('#kb-team').isVisible()) problems.push('一開始應該顯示「我的知識庫」');
  await s.click('#kb-view button[data-value="team"]'); await s.waitForTimeout(150);
  if (await s.locator('#kb-mine').isVisible() || !(await s.locator('#kb-team').isVisible())) problems.push('切到「團隊的知識庫」沒有換畫面');
  if ((await s.locator('#kb-view-team').innerText()).trim() !== '2') problems.push('切換鈕上的團隊知識庫數量不對：' + await s.locator('#kb-view-team').innerText());
  // 團隊知識庫：列出共享位置上的知識庫、哪些已經加入、讀不到的可以信任；可以再加一個位置
  const teamText = await s.locator('#team-list').innerText();
  if (!teamText.includes('BSP 開機流程筆記') || !teamText.includes('已加入') || !teamText.includes('DB1 UART 範例知識庫')) problems.push('團隊知識庫沒有列出共享位置上的知識庫：' + teamText);
  if (!(await s.locator('#team-count').innerText()).includes('2 個知識庫，已加入 1 個')) problems.push('團隊知識庫的數量不對：' + await s.locator('#team-count').innerText());
  if (await s.locator('#team-list >> text=信任這個位置').count() !== 1) problems.push('讀不到的知識庫要有「信任這個位置」');
  if (!teamText.includes('涵蓋：boot（21 頁）、debug（14 頁）、power（11 頁）')) problems.push('團隊知識庫沒有列出涵蓋哪些分類：' + teamText);
  await s.locator('#team-list').scrollIntoViewIfNeeded();
  await s.screenshot({ path: path.join(out, 'settings-team.png') });
  // 搜尋入庫過的檔名：不分大小寫與底線，打錯一個字母也找得到；沒有的要說沒有
  const searchTeam = async (text) => { await s.fill('#team-search', text); await s.waitForTimeout(150); return s.locator('#team-list').innerText(); };
  let hitText = await searchTeam('uart console');
  if (!hitText.includes('boot/UART_Console_Setup_V3.md') || hitText.includes('DB1 UART 範例知識庫')) problems.push('用檔名搜尋沒有找到收過那份文件的知識庫：' + hitText);
  hitText = await searchTeam('鮑率');
  if (!hitText.includes('有 1 頁相關') || !hitText.includes('開機序列埠設定') || !hitText.includes('UART 時序')) problems.push('用頁面的關鍵字搜尋沒有找到：' + hitText);
  hitText = await searchTeam('regster');
  if (!hitText.includes('uart-register-map.md') || hitText.includes('BSP 開機流程筆記')) problems.push('打錯一個字母時應該還是找得到檔名：' + hitText);
  hitText = await searchTeam('uart');
  if (!hitText.includes('收過 2 份檔名相近的文件') || !hitText.includes('收過 1 份檔名相近的文件')) problems.push('搜尋 uart 應該列出兩個知識庫各收過哪些：' + hitText);
  await s.locator('#team-search').scrollIntoViewIfNeeded();
  await s.screenshot({ path: path.join(out, 'settings-team-search.png') });
  if (!(await searchTeam('zigbee')).includes('沒有符合的知識庫')) problems.push('找不到時要說明');
  await searchTeam('');
  await s.click('#team-list >> text=信任這個位置'); await s.waitForTimeout(300);
  if (!(await s.locator('#team-list').innerText()).includes('PMIC 規格整理')) problems.push('信任之後沒有顯示那個知識庫的內容');
  await s.fill('#team-root', 'D:\\share\\other'); await s.click('#team-add'); await s.waitForTimeout(300);
  if (await s.locator('#team-roots li').count() !== 2) problems.push('按 + 之後沒有多一個共享位置');
  await s.locator('#team-roots li button').nth(1).click(); await s.waitForTimeout(300);
  if (await s.locator('#team-roots li').count() !== 1) problems.push('移除共享位置沒有作用');
  await s.click('#kb-view button[data-value="mine"]'); await s.waitForTimeout(150);
  await s.locator('#tabbtn-kb').scrollIntoViewIfNeeded();
  // 每一列只留常用的按鈕，其餘在「⋯」裡
  const openMore = async (text) => { await s.locator('.kb-item', { has: s.locator(`.menu >> text=${text}`) }).first().locator('.kb-more').click(); await s.waitForTimeout(120); };
  if (await s.locator('#kb-list .kb-actions > .btn >> text=移除').count() !== 0) problems.push('「移除」應該收進「⋯」選單');
  await openMore('移除');
  if (!(await s.locator('.menu-wrap.is-open .menu >> text=移除').isVisible())) problems.push('按「⋯」沒有打開選單');
  await s.screenshot({ path: path.join(out, 'settings-kb-more.png') });
  await s.keyboard.press('Escape'); await s.mouse.click(5, 5); await s.waitForTimeout(120);
  // 共享：連結圖示、鎖、更新、推送、分享
  if (await s.locator('.kb-linked').count() !== 1) problems.push('連著共享位置的知識庫要有連結圖示');
  if (!(await s.locator('.kb-sync').first().innerText()).includes('本機 3 筆、共享位置 2 筆')) problems.push('沒有顯示和共享位置的差距');
  await s.screenshot({ path: path.join(out, 'settings-kb-shared.png') });
  // 推送要先確認；共享位置有新變更時推送會被擋下並說明
  await openMore('推送變更'); await s.click('.menu-wrap.is-open >> text=推送變更'); await s.waitForTimeout(250);
  if (await s.locator('#push-count').innerText() !== '3') problems.push('推送確認沒有顯示筆數');
  await s.click('#push-submit'); await s.waitForTimeout(300);
  if (!(await s.locator('#push-error-text').innerText()).includes('要先取得才能推送')) problems.push('共享位置有新變更時，推送沒有說明原因');
  await s.click('#dlg-push [data-close]'); await s.waitForTimeout(200);
  if (await s.locator('.kb-actions >> text=更新並合併').count() !== 1) problems.push('兩邊各自有新變更時，按鈕要寫「更新並合併」');
  await s.click('.kb-actions >> text=更新並合併'); await s.waitForTimeout(400);
  if (await s.locator('.kb-actions > .btn >> text=更新').count() !== 0) problems.push('更新之後「更新」按鈕應該消失');
  await openMore('推送變更'); await s.click('.menu-wrap.is-open >> text=推送變更'); await s.waitForTimeout(250);
  await s.click('#push-submit'); await s.waitForTimeout(400);
  if (!(await s.locator('.kb-sync').first().innerText()).includes('和共享位置一致')) problems.push('推送後沒有顯示和共享位置一致');
  // 已解鎖的鎖：可以換一把新的金鑰，新的金鑰只顯示一次
  await s.click('.kb-lock:not(.is-locked)'); await s.waitForTimeout(250);
  await s.click('#renew-submit'); await s.waitForTimeout(350);
  if (await s.locator('#key-value').innerText() !== 'WXYZ-2345-6789-ABCD') problems.push('換金鑰後沒有顯示新的金鑰');
  await s.click('#dlg-key [data-close]'); await s.waitForTimeout(200);
  // 分享：選共享資料夾、顯示會建立的路徑、完成後顯示維護金鑰
  await s.click('.kb-actions >> text=分享'); await s.waitForTimeout(250);
  await s.click('#share-submit'); await s.waitForTimeout(250);
  if (!(await s.locator('#share-error-text').innerText()).includes('請選擇共享資料夾')) problems.push('沒選共享資料夾時沒有提示');
  await s.fill('#share-folder', '\\\\fileserver\\share\\kb');
  if (await s.locator('#share-path').innerText() !== '\\\\fileserver\\share\\kb\\boot-notes.git') problems.push('分享路徑預覽不對：' + await s.locator('#share-path').innerText());
  await s.screenshot({ path: path.join(out, 'settings-share.png') });
  await s.click('#share-submit'); await s.waitForTimeout(400);
  if (await s.locator('#key-value').innerText() !== 'ABCD-EFGH-JKMN-PQRS' || !(await s.locator('#key-path').innerText()).includes('boot-notes.git')) problems.push('分享後沒有顯示維護金鑰與路徑');
  await s.screenshot({ path: path.join(out, 'settings-key.png') });
  await s.click('#dlg-key [data-close]'); await s.waitForTimeout(200);
  if (await s.locator('.kb-linked').count() !== 2) problems.push('分享後那一列要出現連結圖示');
  // 共享知識庫的鎖：金鑰不對要說明，對了就取回可編輯的複本、鎖打開
  await s.click('.kb-lock.is-locked'); await s.waitForTimeout(300);
  if (!(await s.inputValue('#unlock-folder')).includes('touch-driver')) problems.push('複本的預設資料夾不對');
  await s.fill('#unlock-key', 'AAAA-AAAA-AAAA-AAAA');
  await s.click('#unlock-submit'); await s.waitForTimeout(300);
  if (!(await s.locator('#unlock-error-text').innerText()).includes('維護金鑰不對')) problems.push('金鑰不對時沒有說明');
  await s.screenshot({ path: path.join(out, 'settings-unlock.png') });
  await s.fill('#unlock-key', 'abcd efgh jkmn pqrs');
  await s.click('#unlock-submit'); await s.waitForTimeout(400);
  if (await s.locator('.kb-lock.is-locked').count() !== 0 || await s.locator('.kb-linked').count() !== 3) problems.push('解鎖後那一列應該變成已連結、鎖打開的本機知識庫');
  // 建立知識庫：代號帶動資料夾、錯誤要顯示、成功後清單多一筆
  await s.click('#kb-create-open'); await s.waitForTimeout(300);
  if (!(await s.locator('#c-git').isVisible())) problems.push('git 沒設定時應該顯示名稱與信箱欄位');
  await s.fill('#c-name', 'Bad Name'); await s.click('#c-submit'); await s.waitForTimeout(200);
  if (!(await s.locator('#c-error-text').innerText()).includes('小寫英數')) problems.push('代號不合格時沒有顯示原因');
  // 建立前提醒：團隊已經有相近的知識庫
  await s.fill('#c-name', 'uart-notes'); await s.waitForTimeout(700);
  if (!(await s.locator('#c-similar').isVisible()) || !/DB1 UART 範例知識庫[\s\S]*有這些頁面：UART 時序、暫存器總覽/.test(await s.locator('#c-similar-list').innerText())) problems.push('建立知識庫時沒有提醒團隊已經有相近的');
  await s.locator('#c-similar').scrollIntoViewIfNeeded();
  await s.screenshot({ path: path.join(out, 'settings-create-similar.png') });
  await s.fill('#c-name', 'my-notes'); await s.waitForTimeout(100); await s.waitForTimeout(600);
  if (await s.locator('#c-similar').isVisible()) problems.push('沒有相近的知識庫時不該顯示提醒');
  if (!(await s.inputValue('#c-folder')).endsWith('知識庫\\my-notes')) problems.push('資料夾沒有跟著代號變：' + await s.inputValue('#c-folder'));
  await s.fill('#c-title', '我的筆記'); await s.fill('#c-description', '個人筆記'); await s.fill('#c-category', 'notes');
  // 表單比視窗高時，標題與「建立知識庫」按鈕都要留在畫面內
  for (const selector of ['#dlg-create-t', '#c-submit']) {
    const box = await s.locator(selector).boundingBox();
    if (!box || box.y < 0 || box.y + box.height > 700) problems.push(`建立表單的 ${selector} 不在畫面內：${JSON.stringify(box)}`);
  }
  await s.screenshot({ path: path.join(out, 'settings-create.png') });
  await s.click('#c-submit'); await s.waitForTimeout(400);
  if (!(await s.locator('#dlg-created').isVisible())) problems.push('建立成功後沒有顯示下一步');
  await s.click('#dlg-created [data-close]'); await s.waitForTimeout(200);
  if (await s.locator('#kb-list .kb-item').count() !== 5) problems.push('建立後清單應該多一筆');
  // 刪除知識庫：沒輸入正確的代號之前不能按；輸入後才刪得掉
  const beforeDelete = await s.locator('.kb-item').count();
  await openMore('刪除'); await s.click('.menu-wrap.is-open >> text=刪除'); await s.waitForTimeout(300);
  const dialogText = await s.locator('#dlg-delete').innerText();
  if (!dialogText.includes('D:\\kb\\sample-kb') || !dialogText.includes('12 個頁面') || !dialogText.includes('3 筆變更還沒推送') || !dialogText.includes('資源回收筒')) problems.push('刪除確認沒有顯示完整資訊：' + dialogText);
  if (!(await s.locator('#delete-submit').isDisabled())) problems.push('還沒輸入代號，刪除按鈕應該不能按');
  await s.fill('#delete-name', 'sample'); await s.waitForTimeout(100);
  if (!(await s.locator('#delete-submit').isDisabled())) problems.push('代號輸入不完整，刪除按鈕應該不能按');
  await s.screenshot({ path: path.join(out, 'settings-delete.png') });
  await s.fill('#delete-name', 'sample-uart'); await s.waitForTimeout(100);
  if (await s.locator('#delete-submit').isDisabled()) problems.push('輸入正確代號後，刪除按鈕應該可以按');
  await s.click('#delete-submit'); await s.waitForTimeout(400);
  if (await s.locator('.kb-item').count() !== beforeDelete - 1) problems.push('刪除後清單應該少一筆');
  if (await s.locator('.kb-item', { has: s.locator('.tag', { hasText: '共享' }) }).locator('.kb-actions >> text=刪除').count() !== 0) problems.push('共享與有問題的知識庫不應該有刪除按鈕');
  // 版本不符的知識庫：標「需要更新 Deska」、開關關著不能開、有「怎麼更新」
  const o = await browser.newPage({ viewport: { width: 900, height: 760 } });
  o.on('pageerror', (e) => problems.push(`outdated: ${e.message}`));
  await o.goto(base + '/settings.html?mock&outdated'); await o.waitForTimeout(500);
  const old = o.locator('.kb-item.is-outdated');
  const oldText = await old.innerText().catch(() => '');
  if (!oldText.includes('需要更新 Deska') || !oldText.includes('格式第 2 版') || !oldText.includes('其他知識庫不受影響')) problems.push('版本不符的知識庫沒有白話說明：' + oldText);
  if (!(await old.locator('input[type=checkbox]').isDisabled()) || await old.locator('input[type=checkbox]').isChecked()) problems.push('版本不符的知識庫開關應該關著而且不能開');
  await old.locator('text=怎麼更新').click(); await o.waitForTimeout(900);
  if (!(await o.locator('#tab-about').isVisible())) problems.push('按「怎麼更新」沒有切到關於與支援');
  // 關於與支援：版本、狀態表、匯出診斷資料、重新開始導覽
  if ((await o.locator('#about-version').innerText()) !== '0.1.0' || !(await o.locator('#about-format').innerText()).includes('第 1 版')) problems.push('關於頁沒有顯示版本');
  const statusText = await o.locator('#status-list').innerText();
  if (await o.locator('#status-list li').count() !== 7 || !statusText.includes('要處理') || !statusText.includes('怎麼處理：到「知識庫」分頁看原因')) problems.push('狀態表不對：' + statusText.slice(0, 200));
  if (!(await o.locator('#status-summary').innerText()).includes('1 項要處理')) problems.push('狀態表的摘要不對');
  await o.click('#diag-export'); await o.waitForTimeout(700);
  if (!(await o.locator('#diag-result').innerText()).includes('Deska-診斷-20261222-0930.zip')) problems.push('匯出後沒有顯示存到哪裡');
  await o.click('#tour-restart'); await o.waitForTimeout(100);
  if (!(await o.evaluate(() => window.__tourOpened))) problems.push('「重新開始導覽」沒有作用');
  await o.close();
  // 初次導覽：四步，每步可略過；全部略過直接關掉
  const t = await browser.newPage({ viewport: { width: 760, height: 700 } });
  t.on('pageerror', (e) => problems.push(`tour: ${e.message}`));
  await t.goto(base + '/tour.html?mock'); await t.waitForTimeout(400);
  if (!(await t.locator('#t-skip-all').isVisible())) problems.push('歡迎頁要有「全部略過」');
  await t.click('#t-next'); await t.waitForTimeout(150);
  if ((await t.inputValue('#t-url')) !== 'http://llm.corp.example/v1' || (await t.inputValue('#t-model')) !== 'qwen3.6-35b') problems.push('導覽第 1 步沒有預填模型位址與名稱');
  if (await t.locator('#t-skip-all').isVisible()) problems.push('開始之後不該再出現「全部略過」');
  if ((await t.inputValue('#t-key-header')) !== 'api-key' || !(await t.locator('#t-format button[data-value="openai"][aria-pressed="true"]').count())) problems.push('導覽第 1 步要帶入設定裡的 API 格式與 API Key Header');
  await t.click('#t-format button[data-value="anthropic"]'); await t.waitForTimeout(100);
  if (!(await t.locator('#t-key-header-hint').innerText()).includes('x-api-key')) problems.push('導覽切換 API 格式時說明要跟著換');
  await t.click('#t-format button[data-value="openai"]');
  await t.fill('#t-key', 'k'); await t.click('#t-test'); await t.waitForTimeout(900);
  if (!(await t.locator('#t-test-result').innerText()).includes('連線成功')) problems.push('導覽的測試連線沒有顯示結果');
  await t.screenshot({ path: path.join(out, 'tour-1-model.png') });
  await t.click('#t-next'); await t.waitForTimeout(300);
  if (!(await t.locator('#t-roots').innerText()).includes('找到 2 個知識庫')) problems.push('導覽第 2 步沒有顯示找到幾個知識庫：' + await t.locator('#t-roots').innerText());
  await t.screenshot({ path: path.join(out, 'tour-2-team.png') });
  await t.click('#t-next'); await t.waitForTimeout(300);
  const pickCount = await t.locator('#t-picks input').count();
  if (pickCount < 1 || !(await t.locator('#t-next').innerText()).includes(`加入這 ${pickCount} 個`)) problems.push('導覽第 3 步的按鈕要寫加入幾個：' + await t.locator('#t-next').innerText());
  await t.screenshot({ path: path.join(out, 'tour-3-pick.png') });
  await t.click('#t-skip'); await t.waitForTimeout(200);
  // 第 4 步：設定熱鍵。點欄位後直接按組合鍵，不用打字
  if ((await t.inputValue('#t-hotkey')) !== 'Ctrl+Alt+Space' || (await t.inputValue('#t-note-hotkey')) !== 'Alt+`') problems.push('導覽第 4 步要帶入目前的熱鍵');
  await t.click('#t-hotkey'); await t.waitForTimeout(80);
  if ((await t.getAttribute('#t-hotkey', 'placeholder')) !== '請按下想用的組合鍵…') problems.push('點熱鍵欄位後要提示按組合鍵');
  await t.keyboard.press('q'); await t.waitForTimeout(80);
  if (!(await t.locator('#step-4 .hotkey-note.is-bad').first().innerText()).includes('要搭配')) problems.push('只按一個字母鍵要擋下並說明');
  await t.keyboard.press('Control+Shift+KeyK'); await t.waitForTimeout(80);
  if ((await t.inputValue('#t-hotkey')) !== 'Ctrl+Shift+K') problems.push('按下組合鍵後沒有填入：' + await t.inputValue('#t-hotkey'));
  await t.click('#t-hotkey'); await t.keyboard.press('Escape'); await t.waitForTimeout(80);
  if ((await t.inputValue('#t-hotkey')) !== 'Ctrl+Shift+K') problems.push('按 Esc 取消後要留著原本的熱鍵');
  await t.click('#t-note-hotkey'); await t.keyboard.press('F8'); await t.waitForTimeout(80);
  if ((await t.inputValue('#t-note-hotkey')) !== 'F8') problems.push('F 鍵可以單獨當熱鍵：' + await t.inputValue('#t-note-hotkey'));
  await t.click('#t-note-hotkey'); await t.keyboard.press('Control+Shift+KeyK'); await t.waitForTimeout(80);
  await t.screenshot({ path: path.join(out, 'tour-4-hotkeys.png') });
  await t.click('#t-next'); await t.waitForTimeout(200);
  if (!(await t.locator('#t-hotkey-error').innerText()).includes('同一組熱鍵') || !(await t.locator('#step-4').isVisible())) problems.push('兩個熱鍵一樣時要擋在這一步');
  await t.locator('#step-4 .hotkey-row').nth(1).locator('text=不使用熱鍵').click(); await t.waitForTimeout(80);
  if ((await t.inputValue('#t-note-hotkey')) !== '') problems.push('「不使用熱鍵」要清空隨手記的熱鍵');
  await t.click('#t-next'); await t.waitForTimeout(250);
  if (JSON.stringify(await t.evaluate(() => window.__savedHotkeys)) !== JSON.stringify(['Ctrl+Shift+K', ''])) problems.push('導覽設定的熱鍵沒有存進去：' + JSON.stringify(await t.evaluate(() => window.__savedHotkeys)));
  const doneText = await t.locator('#step-5').innerText();
  if (!doneText.includes('Ctrl+Shift+K') || !doneText.includes('從系統匣選單選「隨手記」') || !doneText.includes('AI 會整理')) problems.push('完成頁要用剛設好的熱鍵介紹提問與隨手記：' + doneText.slice(0, 200));
  if (!(await t.locator('#t-try-note').isVisible())) problems.push('完成頁要有「現在試寫一則隨手記」');
  if (await t.locator('#step-5 .tour-card').count() !== 4) problems.push('完成頁要有四張卡片');
  await t.screenshot({ path: path.join(out, 'tour-5-done.png') });
  await t.click('#step-5 .tour-card[data-finish="support"]'); await t.waitForTimeout(100);
  if ((await t.evaluate(() => window.__tourFinished)) !== 'support') problems.push('完成頁的卡片沒有帶到對應的地方');
  await t.goto(base + '/tour.html?mock'); await t.waitForTimeout(400);
  await t.click('#t-skip-all'); await t.waitForTimeout(100);
  if ((await t.evaluate(() => window.__tourFinished)) !== 'done') problems.push('「全部略過」應該直接結束導覽');
  await t.close();
  // 提問範圍（對話視窗）：預設全部；勾一個變「只問：…」；送出時帶著範圍
  const c = await browser.newPage({ viewport: { width: 560, height: 820 } });
  c.on('pageerror', (e) => problems.push(`scope: ${e.message}`));
  await c.goto(base + '/chat.html?mock'); await c.waitForTimeout(600);
  if (!(await c.locator('#scope-btn').innerText()).includes('全部知識庫（2）')) problems.push('範圍按鈕預設要寫全部：' + await c.locator('#scope-btn').innerText());
  await c.click('#scope-btn'); await c.waitForTimeout(300);
  if (await c.locator('#scope-panel .scope-row').count() !== 2) problems.push('範圍清單只列開著、沒問題的知識庫');
  await c.locator('#scope-panel .scope-row').first().click(); await c.waitForTimeout(150);
  if (!(await c.locator('#scope-btn').innerText()).includes('只問：DB1 UART 範例知識庫') || !(await c.locator('#scope-btn.is-scoped').count())) problems.push('勾一個之後按鈕沒有變：' + await c.locator('#scope-btn').innerText());
  if (!(await c.locator('#scope-note').isVisible())) problems.push('選了範圍要提示這場對話都用這個範圍');
  await c.screenshot({ path: path.join(out, 'chat-scope.png') });
  await c.keyboard.press('2'); await c.waitForTimeout(150);
  if (!(await c.locator('#scope-btn').innerText()).includes('全部知識庫')) problems.push('全部勾起來等於全部');
  await c.keyboard.press('1'); await c.keyboard.press('Enter'); await c.waitForTimeout(150);
  if (await c.locator('#scope-panel').isVisible()) problems.push('在清單按 Enter 要收起清單');
  await c.fill('#message', '鮑率怎麼設'); await c.keyboard.press('Enter'); await c.waitForTimeout(500);
  const sentScope = await c.evaluate(() => window.__lastSubmit && window.__lastSubmit.scope);
  if (JSON.stringify(sentScope) !== JSON.stringify(['sample-uart'])) problems.push('送出時沒有帶範圍：' + JSON.stringify(sentScope));
  if (!(await c.locator('#scope-btn').innerText()).includes('只問：DB1 UART 範例知識庫')) problems.push('送出後同一場對話要沿用範圍');
  await c.click('#btn-new'); await c.waitForTimeout(200);
  if (!(await c.locator('#scope-btn').innerText()).includes('全部知識庫')) problems.push('開新對話要回到全部');
  await c.close();
  // 提問範圍（熱鍵輸入框）：Ctrl+K 打開、上次用的範圍、數字鍵、視窗跟著長高
  const i = await browser.newPage({ viewport: { width: 720, height: 420 } });
  i.on('pageerror', (e) => problems.push(`input-scope: ${e.message}`));
  await i.goto(base + '/input.html?mock'); await i.waitForTimeout(500);
  if (!(await i.locator('.bar-keys').innerText()).includes('Ctrl+K 選範圍')) problems.push('輸入框要提示 Ctrl+K');
  await i.keyboard.press('Control+k'); await i.waitForTimeout(350);
  if (!(await i.locator('#scope-panel').isVisible()) || !(await i.locator('.scope-last').innerText()).includes('DB1 UART 範例知識庫')) problems.push('Ctrl+K 沒有打開範圍清單，或沒有「上次用的範圍」');
  if (await i.locator('.scope-key').count() !== 2) problems.push('每一列要標數字鍵');
  await i.evaluate(() => { document.documentElement.style.background = '#8884'; });
  await i.screenshot({ path: path.join(out, 'input-scope.png') });
  await i.click('.scope-last'); await i.waitForTimeout(150);
  if (!(await i.locator('#scope-btn').innerText()).includes('只問：DB1 UART 範例知識庫')) problems.push('按「上次用的範圍」沒有套用');
  await i.keyboard.press('Enter'); await i.waitForTimeout(100);
  await i.fill('#question', '測試'); await i.keyboard.press('Enter'); await i.waitForTimeout(300);
  if (JSON.stringify(await i.evaluate(() => window.__lastSubmit.scope)) !== JSON.stringify(['sample-uart'])) problems.push('輸入框送出時沒有帶範圍');
  if (!(await i.locator('#scope-btn').innerText()).includes('全部知識庫')) problems.push('送出後輸入框要回到全部');
  await i.close();
  // 有 MCP 時的提問範圍：多一組 MCP，預設可以用；可以個別關掉，或關掉知識庫只用 MCP
  const x = await browser.newPage({ viewport: { width: 560, height: 820 } });
  x.on('pageerror', (e) => problems.push(`scope-ext: ${e.message}`));
  await x.goto(base + '/chat.html?mock&ext'); await x.waitForTimeout(600);
  const scopeText = () => x.locator('#scope-btn').innerText();
  const sent = () => x.evaluate(() => JSON.stringify(window.__lastSubmit && window.__lastSubmit.scope));
  if (!(await scopeText()).includes('全部知識庫（2）＋Jira')) problems.push('有 MCP 時按鈕要寫出來：' + await scopeText());
  await x.click('#scope-btn'); await x.waitForTimeout(300);
  if (await x.locator('#scope-panel .scope-row').count() !== 4) problems.push('範圍清單要有 2 個知識庫、1 個 MCP、1 列「不查知識庫」');
  if (await x.locator('.scope-row[data-name="!tool:jira"]').getAttribute('aria-checked') !== 'true') problems.push('MCP 預設要勾著');
  await x.screenshot({ path: path.join(out, 'chat-scope-ext.png') });
  await x.click('.scope-row[data-name="!tool:jira"]'); await x.waitForTimeout(150);
  if ((await scopeText()).includes('Jira') || !(await x.locator('#scope-btn.is-scoped').count())) problems.push('關掉 MCP 後按鈕不該再寫它：' + await scopeText());
  if (await x.locator('.scope-row[data-name="!kb"]').getAttribute('aria-disabled') !== 'true') problems.push('MCP 都關掉時不能再關知識庫');
  await x.click('.scope-row[data-name="!kb"]', { force: true }); await x.waitForTimeout(150);
  if ((await scopeText()).includes('只用')) problems.push('MCP 都關掉時「不查知識庫」不該生效');
  await x.keyboard.press('Escape');
  await x.fill('#message', '關掉 Jira 問'); await x.keyboard.press('Enter'); await x.waitForTimeout(300);
  if (await sent() !== JSON.stringify(['!tool:jira'])) problems.push('關掉 MCP 後送出的範圍不對：' + await sent());
  await x.waitForTimeout(8000); // 等上一題的示範回答跑完
  await x.click('#scope-btn'); await x.waitForTimeout(300);
  await x.click('.scope-row[data-name="!tool:jira"]'); await x.click('.scope-row[data-name="!kb"]'); await x.waitForTimeout(150);
  if (!(await scopeText()).includes('只用：Jira')) problems.push('只用 MCP 時按鈕要寫「只用：Jira」：' + await scopeText());
  await x.screenshot({ path: path.join(out, 'chat-scope-only-ext.png') });
  // 這時把最後一個 MCP 關掉：知識庫要自己開回來，不能變成沒有地方可以查
  await x.click('.scope-row[data-name="!tool:jira"]'); await x.waitForTimeout(150);
  if ((await scopeText()).includes('只用') || !(await scopeText()).includes('全部知識庫')) problems.push('最後一個 MCP 關掉時知識庫要開回來：' + await scopeText());
  await x.click('.scope-row[data-name="!tool:jira"]'); await x.click('.scope-row[data-name="!kb"]'); await x.keyboard.press('Escape');
  await x.fill('#message', '只問 Jira'); await x.keyboard.press('Enter');
  await x.waitForTimeout(300);
  if (await sent() !== JSON.stringify(['!kb'])) problems.push('只用 MCP 時送出的範圍不對：' + await sent());
  // 回答：MCP 的步驟寫名稱，回答下面列出用了哪個 MCP
  await x.waitForTimeout(1500);
  const stepTexts = await x.locator('.step .step-text').allInnerTexts();
  if (!stepTexts.some((text) => text.startsWith('查詢 Jira（search_issues）：'))) problems.push('MCP 的步驟要寫工具的名稱與查什麼：' + JSON.stringify(stepTexts.slice(-3)));
  const used = await x.locator('.msg-sources').allInnerTexts();
  if (!used.some((text) => text.includes('用了 MCP') && text.includes('Jira：search_issues'))) problems.push('回答下面要列出用了哪個 MCP：' + JSON.stringify(used));
  await x.screenshot({ path: path.join(out, 'chat-ext-answer.png') });
  await x.close();

  // 設定頁的「MCP」分頁：貼上設定帶入欄位、測試連線列出工具、儲存、移除要按兩次
  const e = await browser.newPage({ viewport: { width: 980, height: 900 } });
  e.on('pageerror', (err) => problems.push(`exttools: ${err.message}`));
  await e.goto(base + '/settings.html?mock&tab=tools'); await e.waitForTimeout(700);
  if (!(await e.locator('#tab-tools').isVisible()) || await e.locator('#ext-list .kb-item').count() !== 1) problems.push('MCP 分頁沒有列出已加入的工具');
  await e.click('#ext-add-open');
  await e.fill('#ext-paste', '{ "mcpServers": { "jira-ai-hub": { "type": "streamableHttp", "url": "https://jira.example.com/mcp", "headers": { "Authorization": "Bearer <YOUR_JIRA_PAT>" } } } }');
  await e.click('#ext-parse'); await e.waitForTimeout(200);
  if (await e.inputValue('#ext-title') !== 'jira-ai-hub' || await e.inputValue('#ext-url') !== 'https://jira.example.com/mcp') problems.push('貼上設定沒有帶入名稱與網址');
  if (await e.inputValue('#ext-token') !== '' || !(await e.locator('#ext-notes').innerText()).includes('佔位文字')) problems.push('佔位的金鑰要提示去填，不能帶進欄位');
  await e.click('#ext-test'); await e.waitForTimeout(1000);
  if (!(await e.locator('#ext-test-status').innerText()).includes('拒絕了這把金鑰')) problems.push('測試連線失敗要顯示原因');
  await e.fill('#ext-token', 'my-token'); await e.fill('#ext-purpose', '公司的問題單');
  await e.click('#ext-test'); await e.waitForTimeout(1000);
  if (await e.locator('#ext-test-tools li').count() !== 2) problems.push('測試連線成功要列出工具');
  await e.screenshot({ path: path.join(out, 'settings-exttools.png'), fullPage: true });
  await e.click('#ext-save'); await e.waitForTimeout(300);
  if (await e.locator('#ext-list .kb-item').count() !== 2 || await e.locator('#ext-form').isVisible()) problems.push('儲存後要出現在清單並收起表格');
  const removeButton = e.locator('#ext-list .kb-item').last().locator('button', { hasText: '移除' });
  await removeButton.click(); await e.waitForTimeout(100);
  if (await e.locator('#ext-list .kb-item').count() !== 2 || !(await e.locator('#ext-list .kb-item').last().innerText()).includes('確定移除？')) problems.push('移除要先問一次，不能按一下就刪');
  await e.locator('#ext-list .kb-item').last().locator('button', { hasText: '確定移除？' }).click(); await e.waitForTimeout(300);
  if (await e.locator('#ext-list .kb-item').count() !== 1) problems.push('確認後沒有移除');
  await e.emulateMedia({ colorScheme: 'dark' });
  await e.screenshot({ path: path.join(out, 'settings-exttools-dark.png') });
  await e.close();

  // Skill 與成品：打「/」列出啟用的 skill、Tab 帶入；回答裡出現成品卡片；點開在隔離的框架裡顯示
  const k = await browser.newPage({ viewport: { width: 620, height: 860 } });
  k.on('pageerror', (e) => problems.push(`skill: ${e.message}`));
  await k.goto(base + '/chat.html?mock&session=s-demo'); await k.waitForTimeout(1500);
  await k.fill('#message', '/'); await k.waitForTimeout(400);
  const slashHint = await k.locator('#composer [data-role="notice"]').innerText();
  if (!slashHint.includes('/diagram') || !slashHint.includes('/xlsx') || slashHint.includes('release-notes')) problems.push('打 / 要列出啟用中的 skill（停用的不列）：' + slashHint);
  await k.fill('#message', '/dia'); await k.waitForTimeout(200);
  if ((await k.locator('#composer [data-role="notice"]').innerText()).includes('/xlsx')) problems.push('打了開頭幾個字，提示要跟著篩選');
  await k.press('#message', 'Tab');
  if (await k.inputValue('#message') !== '/diagram ') problems.push('按 Tab 要帶入 skill 名稱：' + await k.inputValue('#message'));
  if (await k.locator('#composer [data-role="notice"]').isVisible()) problems.push('帶入之後提示要收起來');
  await k.type('#message', '畫出 OTA 更新流程'); await k.press('#message', 'Enter'); await k.waitForTimeout(7000);
  const skillSteps = await k.locator('.step-text').allInnerTexts();
  if (!skillSteps.includes('讀取 skill：diagram') || !skillSteps.includes('寫出成品：ota-flow.html')) problems.push('步驟要寫出讀了哪個 skill、寫了哪個成品：' + skillSteps.slice(-4).join(' | '));
  if (await k.locator('.artifact').count() !== 1 || !(await k.locator('.artifact').innerText()).includes('ota-flow.html')) problems.push('回答裡要有一張成品卡片');
  // 被退回重寫的那一次不出卡片；同一個檔案重寫成功只留一張
  await k.evaluate(() => {
    const send = (event) => window.Deska.emit('session-event', { sessionId: 's-demo', event });
    send({ seq: 900, type: 'user.message', text: '再畫一張\n\n<skill name="diagram">\n使用者指定這次要用這個 skill，照它的說明做。\n很長的說明\n</skill>' });
    send({ seq: 901, type: 'assistant.message', text: '', toolCalls: [{ id: 'w1', name: 'write_file', input: { path: 'ota-flow.html', content: '' } }] });
    send({ seq: 902, type: 'tool.result', callId: 'w1', name: 'write_file', ok: true, output: '已寫入 ota-flow.html（10 字元），但頁面有下面的問題，使用者看到的會是壞的。' });
    send({ seq: 903, type: 'assistant.message', text: '', toolCalls: [{ id: 'w2', name: 'write_file', input: { path: 'ota-flow.html', content: '' } }, { id: 'w3', name: 'write_file', input: { path: 'notes.txt', content: '' } }] });
    send({ seq: 904, type: 'tool.result', callId: 'w2', name: 'write_file', ok: true, output: '已寫入 ota-flow.html（10 字元）' });
    send({ seq: 905, type: 'tool.result', callId: 'w3', name: 'write_file', ok: true, output: '已寫入 notes.txt（3 字元）' });
  });
  await k.waitForTimeout(300);
  if (await k.locator('.artifact').count() !== 1) problems.push('同一個成品重寫後只該有一張卡片（退回的那次、不是 HTML 的檔案都不出卡片）：' + await k.locator('.artifact').count());
  const forced = await k.locator('.msg-user').last().innerText();
  if (!forced.includes('使用 skill：diagram') || forced.includes('很長的說明')) problems.push('指定 skill 的訊息只顯示用了哪一個，不顯示整份說明：' + forced);
  await k.screenshot({ path: path.join(out, 'chat-artifact.png') });
  const [artifactView] = await Promise.all([k.waitForEvent('popup'), k.locator('.artifact').click()]);
  artifactView.on('pageerror', (e) => problems.push(`成品檢視: ${e.message}`));
  await artifactView.waitForTimeout(1800);
  if (await artifactView.locator('#stage iframe').getAttribute('sandbox') !== 'allow-scripts') problems.push('成品要放在隔離的框架裡（只准執行頁面自己的程式）');
  if (!(await artifactView.locator('#save').isVisible()) || await artifactView.locator('#zoom-in').isVisible()) problems.push('成品要有「另存新檔」，不需要縮放按鈕');
  const inner = artifactView.frames().find((frame) => frame !== artifactView.mainFrame());
  const probe = inner ? await inner.evaluate(async (origin) => ({
    lines: document.querySelectorAll('svg.edges path').length,
    parent: (() => { try { return String(window.parent.document.title); } catch (err) { return 'blocked'; } })(),
    bridge: (() => { try { return typeof window.parent.Deska; } catch (err) { return 'blocked'; } })(),
    network: await fetch(origin + '/chat.html').then(() => 'reached', () => 'blocked'),
    image: await new Promise((done) => { const img = new Image(); img.onload = () => done('reached'); img.onerror = () => done('blocked'); img.src = origin + '/assets/logo.png'; }),
  }), base) : null;
  if (!probe || probe.lines < 5) problems.push('成品裡的圖沒有畫出連線：' + JSON.stringify(probe));
  if (probe && (probe.parent !== 'blocked' || probe.bridge !== 'blocked')) problems.push('成品裡的程式不該碰得到檢視視窗：' + JSON.stringify(probe));
  if (probe && (probe.network !== 'blocked' || probe.image !== 'blocked')) problems.push('成品不該能連網：' + JSON.stringify(probe));
  await artifactView.screenshot({ path: path.join(out, 'viewer-artifact.png') });
  await artifactView.click('#save'); await artifactView.waitForTimeout(300);
  if (!(await artifactView.locator('body').innerText()).includes('已存到')) problems.push('另存之後要告訴使用者存到哪裡');
  await artifactView.close(); await k.close();

  const sk = await browser.newPage({ viewport: { width: 900, height: 820 } });
  sk.on('pageerror', (e) => problems.push(`skill 設定: ${e.message}`));
  await sk.goto(base + '/settings.html?mock&tab=skills'); await sk.waitForTimeout(700);
  if (!(await sk.locator('#tab-skills').isVisible()) || await sk.locator('#skill-list .kb-item').count() !== 5) problems.push('Skill 分頁沒有列出 skill');
  const skillPage = await sk.locator('#tab-skills').innerText();
  if (!skillPage.includes('暫不支援需要執行腳本的 skill') || !skillPage.includes('需要執行腳本，Deska 不支援')) problems.push('Skill 分頁要註明不支援需要執行腳本的 skill，並標出是哪幾個');
  if (!(await sk.locator('#skill-count').innerText()).includes('已啟用 4 個，共 5 個')) problems.push('Skill 的數量不對：' + await sk.locator('#skill-count').innerText());
  await sk.locator('#skill-list .kb-item').nth(3).locator('.switch').click(); await sk.waitForTimeout(300);
  if (!(await sk.locator('#skill-count').innerText()).includes('已啟用 5 個')) problems.push('打開開關後數量要更新');
  if (await sk.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1)) problems.push('Skill 分頁有橫向溢出');
  await sk.screenshot({ path: path.join(out, 'settings-skills.png'), fullPage: true });
  await sk.emulateMedia({ colorScheme: 'dark' });
  await sk.screenshot({ path: path.join(out, 'settings-skills-dark.png') });
  await sk.close();

  // 殼層比較晚才就緒（啟動時電腦忙）：之後的呼叫要照常，不能整個視窗從此都說連不上
  const late = await browser.newPage({ viewport: { width: 900, height: 700 } });
  await late.goto(base + '/viewer.html'); await late.waitForTimeout(11000);
  await late.evaluate(() => {
    window.__calls = [];
    window.pywebview = { api: {
      get_view: async () => ({ kind: 'page', title: '晚到的頁面', content: '# 標題\n\n[連結](other.md)', kb: 'k', path: 'a.md', canReveal: true }),
      reveal_view: async () => { window.__calls.push('reveal'); return { ok: true }; },
      open_link: async (payload) => { window.__calls.push('link:' + payload.href); return { ok: true }; },
      page_images: async () => ({}), hide_window: async () => ({}),
    } };
    window.dispatchEvent(new CustomEvent('pywebviewready'));
    window.Deska.emit('view', { kind: 'page', title: '晚到的頁面', content: '# 標題\n\n[連結](other.md)', kb: 'k', path: 'a.md', canReveal: true });
  });
  await late.waitForTimeout(300);
  await late.click('#reveal'); await late.click('#canvas a'); await late.waitForTimeout(300);
  const lateCalls = await late.evaluate(() => window.__calls.join(','));
  if (lateCalls !== 'reveal,link:other.md') problems.push('殼層晚就緒之後，檢視視窗的按鈕與連結要能用：' + lateCalls + ' ' + await late.locator('.toast').allInnerTexts());
  await late.close();

  // 知識庫很多：清單自己捲動，輸入列不能被擠出視窗（視窗最高 520）
  for (const scheme of ['light', 'dark']) {
    const m = await browser.newPage({ viewport: { width: 720, height: 520 }, colorScheme: scheme });
    m.on('pageerror', (e) => problems.push(`input-many: ${e.message}`));
    await m.goto(base + '/input.html?mock&many'); await m.waitForTimeout(500);
    await m.keyboard.press('Control+k'); await m.waitForTimeout(450);
    const fit = await m.evaluate(() => { const b = document.getElementById('bar').getBoundingClientRect(); const l = document.querySelector('.scope-list'); return { top: b.top, height: b.height, scrolls: l.scrollHeight > l.clientHeight, sent: window.__lastInputHeight }; });
    if (fit.top < 0 || fit.height > 520 - 24) problems.push(`知識庫很多時輸入列被擠出視窗：top=${fit.top} height=${fit.height}`);
    if (!fit.scrolls) problems.push('知識庫很多時清單應該可以捲動');
    if (!(await m.locator('#question').isVisible()) || !(await m.locator('.scope-hint').isVisible())) problems.push('知識庫很多時輸入框與說明都要看得到');
    for (let n = 0; n < 15; n += 1) await m.keyboard.press('ArrowDown');
    await m.waitForTimeout(150);
    if (!(await m.evaluate(() => { const r = document.activeElement.getBoundingClientRect(); const l = document.querySelector('.scope-list').getBoundingClientRect(); return r.top >= l.top - 1 && r.bottom <= l.bottom + 1; }))) problems.push('用方向鍵移到下面的知識庫時，清單要跟著捲');
    await m.evaluate(() => { document.documentElement.style.background = '#8884'; });
    await m.screenshot({ path: path.join(out, `input-scope-many-${scheme}.png`) });
    await m.close();
  }
  await s.click('#tabbtn-window'); await s.click('#w-after button[data-value="stay"]'); await s.waitForTimeout(100);
  if (!(await s.locator('#w-after-hint').innerText()).includes('不收起')) problems.push('送出後行為的說明沒有跟著切換');
  if (await s.locator('#tabbtn-notify').count() !== 0) problems.push('通知分頁應該已移除');
  await s.screenshot({ path: path.join(out, 'settings-window.png') });
  // 加入我的知識庫：沒選知識庫或轉檔方式時要擋下並說明；合併後狀態更新
  const a = await browser.newPage({ viewport: { width: 680, height: 980 } });
  a.on('pageerror', (e) => problems.push(`addkb: ${e.message}`));
  // 和現有知識庫的比對還沒做完：「開始加入」鎖住並說明原因，比對完才開放
  await a.goto(base + '/addkb.html?mock&dupwait=1500'); await a.waitForTimeout(500);
  if (await a.locator('#submit').getAttribute('aria-disabled') !== 'true' || (await a.locator('#submit').innerText()) !== '比對中…' || !(await a.locator('#receiving').innerText()).includes('比對完才能開始加入')) problems.push('比對還沒做完時，「開始加入」應該鎖住並說明原因');
  await a.waitForTimeout(1500);
  if (await a.locator('#submit').getAttribute('aria-disabled') === 'true' || (await a.locator('#submit').innerText()) !== '開始加入' || await a.locator('#receiving').isVisible()) problems.push('比對完之後「開始加入」應該開放');
  await a.goto(base + '/addkb.html?mock'); await a.waitForTimeout(500);
  if (await a.locator('#items').isVisible()) problems.push('檔案清單應該預設收起');
  if (!(await a.locator('#items-count').innerText()).includes('共 5 個檔案')) problems.push('檔案統計不對：' + await a.locator('#items-count').innerText());
  if (await a.locator('#picked li').count() !== 3) problems.push('上方只列使用者選的 3 個項目');
  if (!(await a.locator('#bundle-panel').isVisible()) || !(await a.locator('#bundle-off').isChecked())) problems.push('有兩份以上文件時要能選「各自獨立」或「整包一起看」，沒有建議時預設各自獨立');
  await a.click('#items-toggle'); await a.waitForTimeout(100);
  if (await a.locator('#items li').count() !== 5) problems.push('展開後應該列出 5 個檔案');
  await a.click('text=顯示轉檔訊息與回報'); await a.waitForTimeout(200);
  if (await a.locator('.report .md strong').count() < 2) problems.push('回報沒有排版成 Markdown');
  if (!(await a.locator('#jobs').innerText()).includes('2 份沒有變，跳過')) problems.push('再加入時沒有顯示和知識庫比對的結果');
  if (await a.locator('#jobs details.name-list').count() !== 2) problems.push('沒有列出跳過的與已經不存在的來源');
  if (!(await a.locator('#jobs .job-sources').innerText()).includes('更新')) problems.push('有更新的來源沒有標示');
  if (!(await a.locator('#redo').count()) || await a.locator('#redo').isChecked()) problems.push('「沒有變的也重新整理」要有，而且預設不勾');
  // 右鍵多選、檔案還在陸續進來：頂端跑進度線、說明文字、「開始加入」鎖住；時間到沒有新的才開放
  await a.evaluate(async () => { Deska.emit('add-state', { ...(await Deska.call('add_state')), receiving: { waitMs: 700, count: 3 } }); });
  await a.waitForTimeout(100);
  if (!(await a.locator('#receiving').innerText()).includes('這次已加入 3 個') || !(await a.locator('.busy-bar').isVisible())) problems.push('接收檔案時沒有顯示進度線與說明');
  if (await a.locator('#submit').getAttribute('aria-disabled') !== 'true') problems.push('接收檔案時「開始加入」應該鎖住');
  await a.screenshot({ path: path.join(out, 'addkb-receiving.png') });
  await a.waitForTimeout(900);
  if (await a.locator('#receiving').isVisible() || await a.locator('.busy-bar').isVisible() || await a.locator('#submit').getAttribute('aria-disabled')) problems.push('檔案到齊後沒有開放「開始加入」');
  // 合併共享位置的變更：確認之前可以逐項檢視與調整
  const m = await browser.newPage({ viewport: { width: 680, height: 980 } });
  m.on('pageerror', (e) => problems.push(`addkb merge: ${e.message}`));
  await m.goto(base + '/addkb.html?mock&merge'); await m.waitForTimeout(500);
  const review = await m.locator('.merge-review').innerText();
  if (!review.includes('對方 3 筆變更、你 2 筆變更') || !review.includes('2 個項目兩邊都動過') || !review.includes('王小明，2026-12-17') || !review.includes('保留你新增的腳位表')) problems.push('合併的確認畫面內容不完整：' + review);
  await m.locator('.merge-item').first().locator('text=看對方的').click(); await m.waitForTimeout(250);
  if (!(await m.locator('.merge-item').first().locator('.merge-text').innerText()).includes('取樣 16 次')) problems.push('沒有顯示對方的版本');
  await m.locator('.merge-item').nth(1).locator('text=看對方的').click(); await m.waitForTimeout(250);
  if (!(await m.locator('.merge-item').nth(1).locator('.merge-text').innerText()).includes('把它刪掉了')) problems.push('對方刪掉的頁面沒有說明');
  await m.screenshot({ path: path.join(out, 'addkb-merge.png') });
  if (await m.locator('.merge-item').nth(1).locator('text=重新合併').count() !== 0) problems.push('對方刪掉的頁面不應該有「重新合併」');
  await m.locator('.merge-item').first().locator('text=重新合併').click(); await m.waitForTimeout(200);
  await m.locator('.merge-item').first().locator('.field .btn-primary').click(); await m.waitForTimeout(200);
  await m.locator('.merge-item').first().locator('.field input').fill('時序以對方的為準');
  await m.locator('.merge-item').first().locator('.field .btn-primary').click(); await m.waitForTimeout(300);
  if (!(await m.locator('.merge-item').first().innerText()).includes('照你的指示重新合併：時序以對方的為準')) problems.push('重新合併沒有帶上指示');
  await m.locator('.merge-item').nth(1).locator('text=用對方的').click(); await m.waitForTimeout(300);
  if (!(await m.locator('.merge-item').nth(1).innerText()).includes('用對方的版本')) problems.push('改用對方的版本後沒有更新');
  if (await m.locator('.merge-item').first().locator('text=重新檢查').count() !== 0) problems.push('還沒開啟檔案前不應該有「重新檢查」');
  await m.locator('.merge-item').first().locator('text=手動修改').click(); await m.waitForTimeout(300);
  await m.locator('.merge-item').first().locator('text=重新檢查').click(); await m.waitForTimeout(300);
  if (!(await m.locator('.merge-item').first().innerText()).includes('你手動修改過')) problems.push('手動修改後重新檢查沒有更新');
  if (await m.locator('#jobs >> text=同意，合併進我的知識庫').count() !== 1 || await m.locator('#jobs >> text=放棄這次合併').count() !== 1) problems.push('合併的確認按鈕不對');
  await m.close();
  await a.screenshot({ path: path.join(out, 'addkb-open.png') });
  await a.click('#submit'); await a.waitForTimeout(100);
  if (!(await a.locator('#submit-alert-text').innerText()).includes('選擇要加入哪個知識庫')) problems.push('沒選知識庫時沒有提示');
  if (!(await a.locator('#target-2').isDisabled())) problems.push('共享知識庫應該不能選');
  // 選了知識庫：顯示它已有的來源，清單裡之前加入過的檔案有標示，可以打開來源面板
  // 知識庫裡可能已經有了：不用先選知識庫就會比對（包含團隊共享位置上還沒加入的）。
  const dupText = await a.locator('#duplicates-panel').innerText().catch(() => '');
  if (!dupText.includes('同一個檔案已經在「DB1 UART 範例知識庫」的 uart-timing.md') || !dupText.includes('團隊的知識庫，還沒加入')) problems.push('沒有提醒這份檔案已經在團隊的知識庫裡：' + dupText);
  if (!dupText.includes('有 46% 內容相同') || !dupText.includes('有 3 段相同')) problems.push('部分相同的沒有說明重疊多少：' + dupText);
  await a.locator('#duplicates-panel').scrollIntoViewIfNeeded();
  await a.screenshot({ path: path.join(out, 'addkb-duplicates.png') });
  // 檔名只差版本或日期：選了知識庫之後問要不要取代舊版，預設取代，可以取消。
  if (await a.locator('#versions-panel').isVisible()) problems.push('還沒選知識庫時不應該出現新版的提示');
  await a.locator('#target-0').evaluate((n) => n.click()); await a.waitForTimeout(300);
  const versionText = await a.locator('#versions-panel').innerText().catch(() => '');
  if (!versionText.includes('gpio_V2_20261201.md') || !versionText.includes('取代舊版：gpio.md')) problems.push('沒有提示這個檔案看起來是舊來源的新版：' + versionText);
  if (!(await a.locator('#versions input').first().isChecked())) problems.push('預設應該是取代舊版');
  await a.locator('#versions-panel').scrollIntoViewIfNeeded();
  await a.screenshot({ path: path.join(out, 'addkb-versions.png') });
  if (!(await a.locator('#targets .kb-sources').innerText()).includes('4 份來源・9 頁')) problems.push('選了知識庫後沒有顯示它已有幾份來源');
  if (!(await a.locator('#picked').innerText()).includes('之前加入過')) problems.push('之前加入過的檔案沒有標示（要轉檔的以轉檔後的檔名比對）');
  await a.click('#targets .kb-sources button'); await a.waitForTimeout(300);
  if (await a.locator('.sources-dialog.is-open .sources-row').count() !== 4) problems.push('來源面板應該列出 4 份來源');
  if (await a.locator('.sources-dialog .sources-group').count() !== 2) problems.push('來源面板要照資料夾分組');
  await a.fill('.sources-dialog input[type=search]', 'bringup'); await a.waitForTimeout(100);
  if (await a.locator('.sources-dialog .sources-row').count() !== 1) problems.push('來源面板的篩選沒有作用');
  await a.click('.sources-dialog .sources-row summary'); await a.waitForTimeout(100);
  const sourceDetail = await a.locator('.sources-dialog .sources-row').innerText();
  if (!sourceDetail.includes('更新過 1 次') || !sourceDetail.includes('原始檔：D:\\doc\\notes\\bringup.md') || !sourceDetail.includes('guide/bringup')) problems.push('來源的詳細資料不完整：' + sourceDetail);
  await a.screenshot({ path: path.join(out, 'addkb-sources.png') });
  await a.keyboard.press('Escape'); await a.waitForTimeout(100);
  if (await a.locator('.sources-dialog.is-open').count()) problems.push('來源面板按 Esc 沒有關閉');
  // 選精準才展開「同時請模型看幾張圖」，預設是上次記住的
  if (await a.locator('#mode-panel').isVisible()) {
    if (await a.locator('#parallel-row').isVisible()) problems.push('沒選精準時不應該出現同時看幾張圖的選項');
    await a.locator('#mode-precise').evaluate((n) => n.click()); await a.waitForTimeout(100);
    if (!(await a.locator('#parallel-row').isVisible())) problems.push('選了精準應該展開同時看幾張圖的選項');
    if (await a.locator('#parallel button').count() !== 5) problems.push('同時看幾張圖應該有 1 到 5 張可以選');
    if ((await a.locator('#parallel button[aria-pressed="true"]').innerText()) !== '3 張') problems.push('同時看幾張圖應該預設上次選的 3 張');
    await a.locator('#parallel button').nth(4).click(); await a.waitForTimeout(100);
    if ((await a.locator('#parallel button[aria-pressed="true"]').innerText()) !== '5 張') problems.push('同時看幾張圖點了沒有換');
    await a.locator('#parallel-row').scrollIntoViewIfNeeded();
    await a.screenshot({ path: path.join(out, 'addkb-parallel.png') });
    await a.locator('#mode-fast').evaluate((n) => n.click()); await a.waitForTimeout(100);
    if (await a.locator('#parallel-row').isVisible()) problems.push('改回快速後同時看幾張圖的選項應該收起');
  } else problems.push('範例清單裡有要轉檔的檔案，應該出現轉檔方式');
  await a.locator('#target-0').evaluate((n) => n.click()); await a.click('#submit'); await a.waitForTimeout(300);
  if (!(await a.locator('#mode-fast').isChecked())) problems.push('轉檔方式應該預設選快速');
  await a.waitForTimeout(200);
  if (await a.locator('#form').isVisible()) problems.push('送出後表單應該收起');
  if (await a.locator('#jobs .panel').count() !== 2) problems.push('送出後應該多一筆入庫工作');
  await a.waitForTimeout(1200);
  const activity = await a.locator('.activity').first().innerText();
  if (!/這個階段已進行 1 分 \d+ 秒，上一步：第 4 步/.test(activity)) problems.push('整理中沒有顯示階段經過時間與上一步：' + activity);
  const modelNow = await a.locator('.model-now').allInnerTexts();
  if (!/模型思考中 4\d 秒，已收到 3,260 字/.test(modelNow[0] || '')) problems.push('整理中沒有顯示模型正在思考與收到的字數：' + modelNow[0]);
  if (!/等待模型回應 \d+ 秒/.test(modelNow[1] || '')) problems.push('整理中沒有顯示正在等待模型回應：' + modelNow[1]);
  // 同時進行的每一項各一列，寫出在做哪一步；還沒輪到的說明有幾份在等
  const workers = await a.locator('#jobs .panel').first().locator('.job-workers li').allInnerTexts();
  if (workers.length !== 2 || !workers[0].includes('寫入中') || !workers[1].includes('檢查中')) problems.push('同時進行的項目顯示不對：' + workers.join(' | '));
  if (!(await a.locator('#jobs .panel').first().innerText()).includes('還有 1 份在等')) problems.push('沒有顯示還有幾份在等');
  await a.locator('.job-workers').first().scrollIntoViewIfNeeded();
  await a.screenshot({ path: path.join(out, 'addkb-working.png') });
  // 精準轉檔請模型看圖：整體完成幾張，加上正在看的每一張各一列（哪張圖、思考幾字、最新一句）
  await a.evaluate(() => {
    const now = Date.now() / 1000;
    window.__keptAddState = window.__lastAddState;
    const state = JSON.parse(JSON.stringify(window.__lastAddState));
    state.jobs = [{ ...state.jobs[state.jobs.length - 1], id: 'j-look', state: 'converting', step: '請模型看圖：共 27 張，同時看 3 張', step_started_at: now - 75, activity: '已完成 4/27 張，正在看 3 張',
      workers: [
        { label: 'UserGuide.docx：image7.png', phase: '看圖中', source: '', activity: '', started_at: now - 21, model_state: 'thinking', model_since: now - 18, model_chars: 1240, model_last_at: now, model_tail: '這張是設定畫面的截圖，上面有三個欄位', model_note: '' },
        { label: 'UserGuide.docx：image8.png', phase: '看圖中', source: '', activity: '', started_at: now - 9, model_state: 'writing', model_since: now - 3, model_chars: 310, model_last_at: now, model_tail: '', model_note: '' },
        { label: 'Install.pptx：slide-03.png', phase: '看圖中', source: '', activity: '', started_at: now - 4, model_state: 'waiting', model_since: now - 4, model_chars: 0, model_last_at: now, model_tail: '', model_note: '' }] }];
    window.Deska.emit('add-state', state);
  });
  await a.waitForTimeout(1200);
  const looking = await a.locator('#jobs .panel').first().innerText();
  for (const expected of ['請模型看圖：共 27 張，同時看 3 張', '最近的動作：已完成 4/27 張', 'UserGuide.docx：image7.png', '模型思考中', '已收到 1,240 字', '設定畫面的截圖', '這張圖已進行']) {
    if (!looking.includes(expected)) problems.push(`看圖中的畫面少了「${expected}」：` + looking.slice(0, 300));
  }
  await a.locator('#jobs .panel').first().scrollIntoViewIfNeeded();
  await a.screenshot({ path: path.join(out, 'addkb-looking.png') });
  // 沒成功的來源可以手動處理：顯示資料夾、擋下的原因，以及「再檢查並提交」
  await a.evaluate(() => {
    const state = JSON.parse(JSON.stringify(window.__keptAddState));
    const base = { ...state.jobs[state.jobs.length - 1], id: 'j-rescue', state: 'ready', step: '完成 1 份，1 份沒有成功，等你確認是否合併', workers: [], pending: [], activity: '',
      sources: [
        { name: 'uart-timing.md', ok: true, kind: 'source', pages_added: ['uart/timing'], pages_modified: [], pages_deleted: [], merged: [], error: '', change: '', rescue: false, author_report: '', checker_report: '' },
        { name: 'notes/bringup.md', ok: false, kind: 'source', pages_added: [], pages_modified: [], pages_deleted: [], merged: [], change: '', rescue: true, author_report: '', checker_report: '',
          error: '頁面寫好了，但沒有通過 kb ingest commit 的檢查。最後一次沒成功的動作：\n執行 kb ingest commit\nwiki/guide/bringup.md：缺少「## 相關頁面」段落' }] };
    window.__rescueIdle = { ...state, jobs: [{ ...base, rescue: {} }] };
    window.__rescueOn = { ...state, jobs: [{ ...base, rescue: { name: 'notes/bringup.md', folder: 'C:\\Users\\me\\AppData\\Local\\Deska\\ingest\\wt\\j-rescue\\wiki', pages: ['wiki/guide/bringup.md'], start: 'abc',
      error: '執行 kb ingest commit\nwiki/guide/bringup.md：缺少「## 相關頁面」段落\n正確寫法：在「## 來源」之前加上「## 相關頁面」\n下一步：修改後重新執行 kb ingest commit' } }] };
    window.Deska.emit('add-state', window.__rescueIdle);
  });
  await a.waitForTimeout(200);
  const idle = await a.locator('#jobs .panel').first().innerText();
  if (!idle.includes('手動處理') || !idle.includes('重試這一份')) problems.push('沒成功而且有留下頁面的來源，應該有「手動處理」與「重試這一份」：' + idle.slice(0, 200));
  await a.evaluate(() => window.Deska.emit('add-state', window.__rescueOn));
  await a.waitForTimeout(200);
  const rescuing = await a.locator('#jobs .panel').first().innerText();
  for (const expected of ['手動處理中：notes/bringup.md', 'j-rescue\\wiki', '缺少「## 相關頁面」段落', '再檢查並提交', '開啟資料夾', '先不處理', '放棄這次入庫']) {
    if (!rescuing.includes(expected)) problems.push(`手動處理的畫面少了「${expected}」`);
  }
  if (rescuing.includes('合併已完成的') || rescuing.includes('重試這一份')) problems.push('手動處理期間不應該出現合併或重試的按鈕');
  await a.locator('.rescue').scrollIntoViewIfNeeded();
  await a.screenshot({ path: path.join(out, 'addkb-rescue.png') });
  await a.evaluate(() => window.Deska.emit('add-state', window.__keptAddState));
  await a.waitForTimeout(200);
  // 進行中可以停止；停止後有繼續與放棄；繼續後顯示排隊的原因
  await a.locator('#jobs .panel').first().locator('text=停止').click(); await a.waitForTimeout(300);
  const stopped = await a.locator('#jobs .panel').first().innerText();
  if (!stopped.includes('你按了停止') || !stopped.includes('還有 3 份沒處理') || !stopped.includes('繼續') || !stopped.includes('放棄這次入庫')) problems.push('停止後的顯示不完整：' + stopped);
  await a.screenshot({ path: path.join(out, 'addkb-stopped.png') });
  await a.locator('#jobs .panel').first().locator('text=繼續').click(); await a.waitForTimeout(300);
  if (!(await a.locator('#jobs .panel').first().innerText()).includes('已達上限（5）')) problems.push('排隊中沒有說明在等什麼');
  await a.click('text=合併到知識庫'); await a.waitForTimeout(300);
  if (!(await a.locator('#jobs').innerText()).includes('已合併')) problems.push('合併後狀態沒有更新');
  await browser.close(); server.close();
  console.log(problems.length ? problems.join('\n') : '沒有發現問題');
})();
