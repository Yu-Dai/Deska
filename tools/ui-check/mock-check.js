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
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.woff2': 'font/woff2' };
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
    ['input', '/input.html?mock', 720, 130, 'light', 400],
    ['orb', '/orb.html?mock&unread=2', 96, 96, 'light', 700],
    ['toast', '/toast.html?mock', 380, 170, 'dark', 400],
  ];
  const problems = [];
  for (const [name, url, width, height, scheme, wait] of shots) {
    const page = await browser.newPage({ viewport: { width, height }, colorScheme: scheme, deviceScaleFactor: 1 });
    page.on('console', (m) => { if (m.type() === 'error') problems.push(`${name}: console ${m.text()}`); });
    page.on('pageerror', (e) => problems.push(`${name}: ${e.message}`));
    await page.goto(base + url);
    await page.waitForTimeout(wait);
    if (name.startsWith('input') || name === 'orb' || name === 'toast') await page.evaluate(() => { document.documentElement.style.background = 'repeating-conic-gradient(#8884 0 25%, #0000 0 50%) 0 0/16px 16px'; });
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
  const diagrams = await page.locator('.diagram svg').count();
  if (diagrams !== 1) problems.push(`mermaid 圖數量 ${diagrams}`);
  await page.fill('#message', '那奇偶校驗呢');
  await page.keyboard.press('Shift+Enter');
  await page.keyboard.type('第二行');
  if (!(await page.inputValue('#message')).includes('\n')) problems.push('Shift+Enter 沒有換行');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(400);
  if (!(await page.locator('#working').isVisible())) problems.push('送出後沒有顯示進行中');
  await page.waitForSelector('#working', { state: 'hidden', timeout: 8000 });
  const last = await page.locator('.msg.md').last().innerText();
  if (!last.includes('示範回覆')) problems.push('沒有收到串流回覆：' + last);
  if (await page.inputValue('#message') !== '') problems.push('送出後輸入框沒有清空');
  await page.click('#btn-history'); await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(out, 'chat-history.png') });
  // 設定頁：加入知識庫的錯誤訊息、切換開關
  const s = await browser.newPage({ viewport: { width: 900, height: 700 } });
  s.on('pageerror', (e) => problems.push(`settings: ${e.message}`));
  await s.goto(base + '/settings.html?mock'); await s.waitForTimeout(500);
  await s.click('#kb-add'); await s.waitForTimeout(200);
  if (!(await s.locator('#kb-path-field.is-error').count())) problems.push('空路徑沒有顯示錯誤');
  if (await s.locator('.kb-item').count() !== 3) problems.push('知識庫清單數量不對');
  await s.locator('#kb-switch-1').evaluate((n) => n.click()); await s.waitForTimeout(300);
  if (!(await s.locator('#kb-count').innerText()).includes('已啟用 3 個')) problems.push('切換開關後計數沒更新：' + await s.locator('#kb-count').innerText());
  await browser.close(); server.close();
  console.log(problems.length ? problems.join('\n') : '沒有發現問題');
})();
