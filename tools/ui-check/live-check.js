/*
 * 用真實的殼層、Agent 服務與 wiki MCP（模型用假端點）在瀏覽器裡走一遍：設定模型、加入知識庫、提問、看到回答與圖。
 *   DESKA_DATA_DIR=暫存資料夾 DESKA_LLM_WIKI=llm-wiki路徑 node tools/ui-check/live-check.js python執行檔 tools/ui-check/live_backend.py 輸出資料夾
 * 需要 Playwright 與 Chromium、Node 22.18 以上、已安裝相依套件的 llm-wiki。
 */
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const [py, script, out] = process.argv.slice(2);
(async () => {
  const child = spawn(py, [script], { env: { ...process.env }, stdio: ['pipe', 'pipe', 'inherit'] });
  const info = await new Promise((resolve) => child.stdout.once('data', (d) => resolve(JSON.parse(String(d).split('\n')[0]))));
  const problems = [];
  const browser = await chromium.launch();
  const settings = await browser.newPage({ viewport: { width: 920, height: 760 } });
  settings.on('pageerror', (e) => problems.push('settings: ' + e.message));
  await settings.goto(info.base + '/settings.html?dev');
  await settings.waitForTimeout(800);
  // 模型設定
  await settings.click('#tabbtn-model');
  await settings.fill('#m-base-url', info.model);
  await settings.fill('#m-model', 'fake-model');
  await settings.fill('#m-api-key', 'secret-key');
  await settings.fill('#m-api-key-header', 'api-key');
  await settings.click('#m-test');
  await settings.waitForFunction(() => /連線成功|連線失敗/.test(document.getElementById('m-test-result').textContent), null, { timeout: 15000 });
  if (!(await settings.locator('#m-test-result').innerText()).includes('連線成功')) problems.push('測試連線沒有成功');
  await settings.click('#save');
  await settings.waitForTimeout(2500);
  if (await settings.inputValue('#m-api-key') !== '') problems.push('儲存後金鑰欄位應該清空');
  if (!(await settings.getAttribute('#m-api-key', 'placeholder')).includes('已設定')) problems.push('沒有顯示金鑰已設定');
  // 知識庫
  await settings.click('#tabbtn-kb');
  await settings.fill('#kb-path', '/no/such');
  await settings.click('#kb-add'); await settings.waitForTimeout(1500);
  if (!(await settings.locator('#kb-path-hint').innerText()).includes('找不到')) problems.push('錯誤路徑沒有顯示原因：' + await settings.locator('#kb-path-hint').innerText());
  await settings.fill('#kb-path', info.kb);
  await settings.click('#kb-add');
  await settings.waitForSelector('.kb-item', { timeout: 15000 });
  await settings.waitForTimeout(500);
  await settings.screenshot({ path: path.join(out, 'live-settings.png') });
  if (!(await settings.locator('.kb-item').first().innerText()).includes('DB1 UART 範例知識庫')) problems.push('清單沒有顯示知識庫名稱');
  await settings.waitForTimeout(4000); // 等服務重啟完成

  const chat = await browser.newPage({ viewport: { width: 560, height: 820 } });
  chat.on('pageerror', (e) => problems.push('chat: ' + e.message));
  await chat.goto(info.base + '/chat.html?dev');
  await chat.waitForTimeout(800);
  await chat.fill('#message', 'UART 的鮑率怎麼設定？');
  await chat.keyboard.press('Enter');
  await chat.waitForSelector('.diagram svg', { timeout: 30000 }).catch(() => problems.push('沒有畫出 mermaid 圖'));
  await chat.waitForTimeout(500);
  const text = await chat.locator('#thread').innerText();
  if (!text.includes('搜尋知識庫：baud rate')) problems.push('沒有顯示查詢知識庫的步驟');
  if (!text.includes('鮑率由 BAUD 暫存器設定')) problems.push('沒有顯示回覆：' + text.slice(0, 200));
  if (!(await chat.locator('#composer').isVisible())) problems.push('完成後輸入框沒有回來');
  if ((await chat.locator('#session-title').innerText()) !== 'UART 的鮑率怎麼設定？') problems.push('標題沒有更新');
  await chat.screenshot({ path: path.join(out, 'live-chat.png') });
  // 重新整理後，從紀錄打開同一段對話
  await chat.reload(); await chat.waitForTimeout(1500);
  if (!(await chat.locator('#thread').innerText()).includes('鮑率由 BAUD 暫存器設定')) problems.push('重新載入後沒有還原對話');
  await chat.click('#btn-history'); await chat.waitForTimeout(600);
  if (await chat.locator('.drawer-item').count() !== 1) problems.push('對話紀錄數量不對');
  await browser.close();
  child.stdin.write('\n');
  console.log(problems.length ? problems.join('\n') : '整合測試：沒有發現問題');
})();
