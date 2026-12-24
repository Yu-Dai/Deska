/*
 * 筆記的頁面走一遍：寫隨手記、整理、預覽、存檔、提醒、設定頁的筆記分頁。殼層是真的，模型用假端點。
 *   DESKA_DATA_DIR=暫存資料夾 DESKA_NOTES_HOME=暫存資料夾 node tools/ui-check/notes-check.js python執行檔 輸出資料夾
 * 另外用 file:// 直接開頁面確認樣式載得到：正式執行時筆記的視窗就是這樣載入的。
 */
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const [py, out] = process.argv.slice(2);
const ROOT = path.join(__dirname, '..', '..');

(async () => {
  const child = spawn(py, [path.join(__dirname, 'notes_backend.py')], { env: { ...process.env }, stdio: ['pipe', 'pipe', 'inherit'] });
  const info = await new Promise((resolve) => child.stdout.once('data', (d) => resolve(JSON.parse(String(d).split('\n')[0]))));
  const problems = [];
  const browser = await chromium.launch();
  const open = async (name, url, viewport) => {
    const page = await browser.newPage({ viewport });
    page.on('pageerror', (e) => problems.push(`${name}: ${e.message}`));
    page.on('console', (m) => { if (m.type() === 'error') problems.push(`${name} console: ${m.text()}`); });
    await page.goto(url);
    return page;
  };
  const shot = (page, name) => page.screenshot({ path: path.join(out, name) });
  try {
    // 筆記本先開著：隨手記按「整理」時，殼層會把指令送給它。
    const notebook = await open('notebook', info.base + '/notes/notebook.html', { width: 1120, height: 760 });
    // 第一次打開筆記本：還沒有任何筆記，要說明怎麼開始；側邊欄可以直接去問知識庫
    await notebook.waitForSelector('#firstRun', { timeout: 15000 }).catch(() => problems.push('筆記本是空的時候沒有顯示第一次使用的說明'));
    const firstText = await notebook.locator('#firstRun').innerText().catch(() => '');
    if (!firstText.includes('筆記本還是空的') || !firstText.includes('寫隨手記') || !firstText.includes('加入知識庫')) problems.push('第一次使用的說明內容不對：' + firstText.slice(0, 120));
    if (!(await notebook.locator('#firstNote').isVisible()) || !(await notebook.locator('#firstManual').isVisible())) problems.push('第一次使用的說明要有兩個開始的按鈕');
    if (await notebook.locator('#btnAsk, #btnChat').count()) problems.push('筆記本側邊欄不該再有「問知識庫」與「開啟對話」（改成筆記助理）');
    if (!(await notebook.locator('#btnAssist').isVisible())) problems.push('筆記本側邊欄要有「筆記助理」');
    await shot(notebook, 'notebook-first-run.png');
    // 側邊欄底部是一列只有圖示的按鈕，滑鼠移上去才顯示名稱
    const foot = await notebook.evaluate(() => { const b = [...document.querySelectorAll('.side-foot .iconbtn')].map((x) => x.getBoundingClientRect()); return { count: b.length, oneRow: b.every((r) => Math.abs(r.top - b[0].top) < 1), text: document.querySelector('.side-foot').innerText.trim() }; });
    if (foot.count !== 3 || !foot.oneRow || foot.text) problems.push('側邊欄底部要是一列三個只有圖示的按鈕：' + JSON.stringify(foot));
    await notebook.hover('#btnAssist');
    if (!(await notebook.evaluate(() => getComputedStyle(document.getElementById('btnAssist'), '::after').content)).includes('筆記助理')) problems.push('滑鼠移到圖示上要顯示名稱');
    await shot(notebook, 'notebook-foot-tip.png');
    await notebook.mouse.move(600, 300);
    const sticky = await open('sticky', info.base + '/notes/sticky.html', { width: 360, height: 320 });
    await sticky.waitForSelector('.ProseMirror', { timeout: 15000 });
    await sticky.click('.ProseMirror');
    await sticky.keyboard.type('vpn 連不上，重開 GlobalProtect 就好了');
    await sticky.keyboard.press('Enter');
    await sticky.keyboard.type('下週一 15:00 跟 Amy 確認 VPN 帳號');
    await sticky.waitForTimeout(1500);
    await shot(sticky, 'notes-sticky.png');
    const pages = JSON.parse(fs.readFileSync(path.join(info.notes, 'pages.json'), 'utf8'));
    if (!pages[0].md.includes('GlobalProtect')) problems.push('隨手記的內容沒有自動儲存');
    if (await sticky.locator('text=QuickNote').count()) problems.push('隨手記還出現 QuickNote 字樣');

    await sticky.click('#btnOrganize');
    await sticky.click('text=整理這一頁');
    // 整理中要看得到模型在做什麼，不能只有一個轉圈。
    await notebook.waitForFunction(() => /思考 \d+ 字/.test(document.querySelector('#workStat')?.textContent || ''), null, { timeout: 8000 }).catch(() => problems.push('整理中沒有顯示模型思考的進度'));
    if (!(await notebook.locator('#workTail').innerText().catch(() => '')).includes('VPN')) problems.push('整理中沒有顯示模型最新的輸出');
    await shot(notebook, 'notes-working.png');
    await notebook.waitForSelector('text=取消，先不整理', { timeout: 20000 }).catch(() => problems.push('筆記本沒有出現整理結果的預覽'));
    await notebook.waitForTimeout(600);
    const preview = await notebook.locator('#main').innerText();
    if (!preview.includes('VPN 連線')) problems.push('預覽沒有顯示頁面名稱：' + preview.slice(0, 120));
    if (!preview.includes('跟 Amy 確認 VPN 帳號')) problems.push('預覽沒有列出要加入的提醒');
    await shot(notebook, 'notes-preview.png');
    // 新頁面改名、換主題都只是改歸類：不用再請 AI 整理，預覽裡的內容留著。
    const band = await notebook.locator('.band').innerText();
    if (!band.includes('新頁面') || !band.includes('未分類')) problems.push('整理完應該是還沒分類的新頁面，放哪裡由使用者選：' + band);
    await notebook.evaluate(() => retarget('VPN 連線問題', '網路'));
    await notebook.waitForTimeout(400);
    if (await notebook.locator('#workStat').count()) problems.push('新頁面改名不應該再請 AI 整理');
    const renamed = await notebook.locator('#main').innerText();
    if (!renamed.includes('VPN 連線問題') || !renamed.includes('網路') || !renamed.includes('現象')) problems.push('新頁面改名後，名稱、主題或內容不對：' + renamed.slice(0, 160));
    await notebook.evaluate(() => retarget('VPN 連線', 'IT'));
    await notebook.waitForTimeout(400);
    await notebook.locator('#main button.btn-primary').last().click();
    await notebook.waitForTimeout(1500);
    const file = path.join(info.notes, 'notes', 'IT', 'VPN 連線.md');
    if (!fs.existsSync(file)) problems.push('存檔後沒有產生筆記檔');
    else if (!fs.readFileSync(file, 'utf8').includes('## 現象')) problems.push('筆記檔的內容不對');
    if (!(await notebook.locator('#nav').innerText()).includes('VPN 連線')) problems.push('側邊欄沒有列出新的筆記');
    if (await notebook.locator('text=QuickNote').count()) problems.push('筆記本還出現 QuickNote 字樣');
    await shot(notebook, 'notes-notebook.png');
    const reminders = JSON.parse(fs.readFileSync(path.join(info.notes, 'reminders.json'), 'utf8'));
    if (reminders.length !== 1 || reminders[0].due !== info.due) problems.push('提醒沒有照預覽加入：' + JSON.stringify(reminders));

    // 加入知識庫：第一次要選知識庫，鎖住的不能選；送出後顯示進度，確認後變成已加入，改過變成更新。
    const kb = notebook.locator('#kbActions');
    if ((await kb.innerText()).trim() !== '加入知識庫') problems.push('還沒選過知識庫時，按鈕應該是「加入知識庫」：' + await kb.innerText());
    await kb.locator('.btn').click();
    await notebook.waitForSelector('.menu', { timeout: 5000 });
    await shot(notebook, 'notes-kb-menu.png');
    if (!(await notebook.locator('.menu-item', { hasText: '產品規格' }).isDisabled())) problems.push('不能加入的知識庫沒有鎖住');
    await notebook.locator('.menu-item', { hasText: '團隊手冊' }).click();
    await notebook.waitForFunction(() => document.querySelector('#kbActions')?.innerText.includes('正在加入「團隊手冊」'), null, { timeout: 5000 }).catch(() => problems.push('送出後沒有顯示正在加入'));
    if (!(await notebook.locator('.toast').last().innerText()).includes('整理進度')) problems.push('送出後沒有提示到整理進度確認');
    await shot(notebook, 'notes-kb-queued.png');
    await notebook.waitForFunction(() => document.querySelector('#kbActions')?.innerText.includes('已加入「團隊手冊」'), null, { timeout: 8000 }).catch(() => problems.push('確認合併後沒有變成已加入'));
    if (!(await notebook.locator('#nav .kb-mark.is-added').count())) problems.push('側邊欄沒有標示已加入');
    await notebook.click('#main .ProseMirror');
    await notebook.keyboard.press('Control+End');
    await notebook.keyboard.type(' 補一句');
    await notebook.waitForFunction(() => document.querySelector('#kbActions')?.innerText.includes('更新到「團隊手冊」'), null, { timeout: 8000 }).catch(() => problems.push('筆記改過後按鈕沒有變成更新'));
    await shot(notebook, 'notes-kb-changed.png');
    const links = JSON.parse(fs.readFileSync(path.join(info.notes, 'kb-links.json'), 'utf8'));
    if (Object.values(links)[0]?.source !== '筆記/IT/VPN 連線.md') problems.push('來源名稱不對：' + JSON.stringify(links));

    // 整理存檔時順便加入：選過知識庫之後，預覽的頁尾多一個開關，開了會記住。
    await sticky.click('.ProseMirror');
    await sticky.keyboard.type('換了新的 VPN 憑證');
    await sticky.waitForTimeout(1200);
    await sticky.click('#btnOrganize');
    await sticky.click('text=整理這一頁');
    await notebook.waitForSelector('text=取消，先不整理', { timeout: 20000 }).catch(() => problems.push('第二次整理沒有出現預覽'));
    const after = notebook.locator('.footbar .switch', { hasText: '存檔後加入「團隊手冊」' });
    if (!(await after.count())) problems.push('預覽頁尾沒有「存檔後加入」的開關');
    else {
      await after.click();
      await shot(notebook, 'notes-kb-after-save.png');
      await notebook.locator('#main button.btn-primary').last().click();
      await notebook.waitForFunction(() => document.querySelector('#kbActions')?.innerText.includes('正在加入「團隊手冊」'), null, { timeout: 8000 }).catch(() => problems.push('存檔後沒有自動送去知識庫'));
      if (!(await notebook.evaluate(() => window.api.listNotes())).addAfterSave) problems.push('「存檔後加入」沒有記住');
    }

    // 整理的時候可以去看別的畫面：側邊欄有「整理中」可以回來；好了不打斷，通知並在側邊欄等著。
    await sticky.click('.ProseMirror');
    await sticky.keyboard.type('邊整理邊看別的');
    await sticky.waitForTimeout(1200);
    await sticky.click('#btnOrganize');
    await sticky.click('text=整理這一頁');
    await notebook.waitForSelector('#workStat', { timeout: 8000 });
    await notebook.locator('#nav .nav-item', { hasText: '提醒' }).click();
    await notebook.waitForSelector('#workStat', { state: 'detached', timeout: 3000 }).catch(() => problems.push('整理中不能切到別的畫面'));
    if (!(await notebook.locator('#nav .nav-item', { hasText: '整理中' }).count())) problems.push('離開整理中的畫面後，側邊欄沒有「整理中」可以回去');
    await shot(notebook, 'notes-working-away.png');
    await notebook.waitForSelector('#nav >> text=整理好了，查看結果', { timeout: 20000 }).catch(() => problems.push('在別的畫面時，整理好了沒有出現在側邊欄'));
    if (await notebook.locator('text=取消，先不整理').count()) problems.push('整理好了不應該把使用者從別的畫面帶走');
    await notebook.click('#nav >> text=整理好了，查看結果');
    await notebook.waitForSelector('text=取消，先不整理', { timeout: 5000 }).catch(() => problems.push('按「整理好了，查看結果」沒有打開預覽'));
    await notebook.click('text=取消，先不整理');

    // 取消整理：模型還在想的時候按取消，回到待整理，隨手記的內容還在。
    await sticky.click('.ProseMirror');
    await sticky.keyboard.type('再記一筆');
    await sticky.waitForTimeout(1200);
    await sticky.click('#btnOrganize');
    await sticky.click('text=整理這一頁');
    await notebook.waitForSelector('text=取消整理', { timeout: 8000 });
    await notebook.waitForTimeout(600);
    await notebook.click('text=取消整理');
    await notebook.waitForFunction(() => !document.querySelector('#workStat'), null, { timeout: 8000 }).catch(() => problems.push('按了取消整理，畫面還停在整理中'));
    if (!(await notebook.locator('.toast').last().innerText()).includes('已取消整理')) problems.push('取消後沒有提示');
    if (!JSON.parse(fs.readFileSync(path.join(info.notes, 'pages.json'), 'utf8')).some((p) => p.md.includes('再記一筆'))) problems.push('取消後隨手記的內容不見了');

    // 從網頁、Word、Teams 複製含圖片的內容貼上：圖片要存成檔案，不能把整張圖變成一長串字留在筆記裡。
    await sticky.click('#btnAdd');
    await sticky.click('.ProseMirror');
    await sticky.evaluate(() => {
      const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
      const data = new DataTransfer();
      data.setData('text/html', `<p>貼上的截圖</p><p><img src="data:image/png;base64,${png}"></p>`);
      data.setData('text/plain', '貼上的截圖');
      document.querySelector('.ProseMirror').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
    });
    await sticky.waitForTimeout(1800);
    const pasted = JSON.parse(fs.readFileSync(path.join(info.notes, 'pages.json'), 'utf8')).find((p) => p.md.includes('貼上的截圖'));
    if (!pasted) problems.push('貼上含圖片的內容後，隨手記沒有存到');
    else if (pasted.md.includes('base64') || !/assets\/[\w.-]+\.png/.test(pasted.md)) problems.push('貼上的圖片沒有存成檔案：' + pasted.md.slice(0, 120));

    // 圖片放大看：點兩下圖片，會請殼層在檢視視窗打開（點一下只是選取，不能開）
    const viewed = [];
    const onRequest = (request) => { if (request.url().endsWith('/notes-api/view_image')) viewed.push(JSON.parse(request.postData())[0]); };
    sticky.on('request', onRequest);
    const picture = sticky.locator('.ProseMirror img[src]').first();
    if (await picture.count() === 0) problems.push('貼上的圖片沒有顯示在隨手記裡');
    else {
      if (await picture.evaluate((img) => getComputedStyle(img).cursor) !== 'zoom-in' || !(await picture.getAttribute('title') || '').includes('放大')) problems.push('圖片要看得出來可以放大（游標與提示）');
      await picture.click(); await sticky.waitForTimeout(200);
      if (viewed.length) problems.push('編輯中的圖片點一下不該開檢視視窗（那是選取）');
      await picture.dblclick(); await sticky.waitForTimeout(500);
      if (viewed.length !== 1 || !/\.png$/.test(viewed[0])) problems.push('點兩下圖片沒有請殼層放大顯示：' + JSON.stringify(viewed));
      if (await sticky.locator('.toast').count()) problems.push('放大圖片時出現錯誤訊息：' + await sticky.locator('.toast').first().innerText());
    }
    sticky.off('request', onRequest);

    // 待整理一次看一頁，用左右按鈕或左右鍵換頁。
    await sticky.click('#btnAdd');
    await sticky.click('.ProseMirror');
    await sticky.keyboard.type('第二頁的內容');
    await sticky.waitForTimeout(1200);
    await notebook.locator('#nav .nav-item', { hasText: '待整理的隨手記' }).click();
    await notebook.waitForSelector('#pendAt', { timeout: 5000 }).catch(() => problems.push('待整理沒有換頁的按鈕'));
    const total = Number((await notebook.locator('#pendAt').innerText()).split('/')[1]);
    if (!(total >= 2)) problems.push('待整理應該至少有兩頁：' + total);
    if (await notebook.locator('.pend-card').count() !== 1) problems.push('待整理一次只應該顯示一頁');
    await notebook.evaluate(() => { document.querySelector('#pendPrev').disabled || document.querySelector('#pendPrev').click(); });
    for (let i = 0; i < total; i += 1) await notebook.keyboard.press('ArrowLeft');
    if ((await notebook.locator('#pendAt').innerText()) !== `1 / ${total}`) problems.push('按左鍵沒有回到第一頁');
    if (!(await notebook.locator('#pendPrev').isDisabled())) problems.push('第一頁的「上一頁」應該不能按');
    for (let i = 1; i < total; i += 1) await notebook.click('#pendNext');
    if ((await notebook.locator('#pendAt').innerText()) !== `${total} / ${total}`) problems.push('按下一頁沒有到最後一頁');
    if (!(await notebook.locator('.pend-card').innerText()).includes('第二頁的內容')) problems.push('最後一頁應該是剛寫的那一頁');
    if (!(await notebook.locator('#pendNext').isDisabled())) problems.push('最後一頁的「下一頁」應該不能按');
    await shot(notebook, 'notes-pending-page.png');

    // 提醒視窗：加一筆已經到期的。
    const alert = await open('alert', info.base + '/notes/alert.html', { width: 380, height: 300 });
    await alert.evaluate(() => window.api.addReminder({ title: '交週報', due: '2020-01-01T09:00' }));
    await alert.waitForSelector('text=交週報', { timeout: 8000 }).catch(() => problems.push('提醒視窗沒有顯示到期的提醒'));
    await shot(alert, 'notes-alert.png');

    // 主題旁邊的 + 直接新增頁面：只問頁面名稱，建在這個主題底下。
    await notebook.locator('#nav .nav-add').first().click();
    await notebook.waitForSelector('.dialog', { timeout: 5000 });
    if (!(await notebook.locator('.dialog').innerText()).includes('在「IT」新增頁面')) problems.push('按主題旁邊的 + 應該問要在這個主題新增什麼頁面');
    await notebook.fill('#dlg-title', '手動寫的頁面');
    await shot(notebook, 'notes-new-page.png');
    await notebook.keyboard.press('Enter');
    await notebook.waitForTimeout(1200);
    if (!fs.existsSync(path.join(info.notes, 'notes', 'IT', '手動寫的頁面.md'))) problems.push('按 + 沒有在這個主題底下建立頁面');
    // 新增主題：主題用打的，連同第一個頁面一起建立。
    await notebook.click('#btnNew');
    await notebook.fill('#dlg-category', '會議');
    await notebook.fill('#dlg-title', '週會');
    await notebook.keyboard.press('Enter');
    await notebook.waitForTimeout(1200);
    if (!fs.existsSync(path.join(info.notes, 'notes', '會議', '週會.md'))) problems.push('新增主題沒有建立主題與第一個頁面');
    await shot(notebook, 'notes-topics.png');
    // 整理好的內容改成接在現有頁面的最後：不問、不請 AI，原本的內容不動；再改回新頁面，內容還是這次整理的那一份。
    await notebook.evaluate(() => {
      const group = { title: '乙頁面', category: '未分類', source: '乙', images: [], originals: {}, tags: [], summary: '乙的摘要', reminders: [], into: '', body: '乙頁面 的內容' };
      P = { results: [{ title: '乙頁面', category: '未分類', isNew: true, rel: null, md: '乙頁面 的內容', oldMd: '', tags: [], summary: '', digest: '', reminders: [], group }], pageIds: [], cur: 0, level: 1, custom: '' };
      view = { type: 'preview' };
      render();
    });
    await notebook.waitForTimeout(500);
    const before = fs.readFileSync(path.join(info.notes, 'notes', 'IT', 'VPN 連線.md'), 'utf8');
    await notebook.evaluate(() => retarget('VPN 連線'));
    await notebook.waitForTimeout(700);
    if (await notebook.locator('.dialog').count() || await notebook.locator('#workStat').count()) problems.push('改成接在現有頁面不應該再問、也不應該請 AI 整理');
    const onto = await notebook.evaluate(() => ({ isNew: P.results[0].isNew, rel: P.results[0].rel, md: P.results[0].md, band: document.querySelector('.band').innerText }));
    if (onto.isNew || !onto.rel || !onto.md.endsWith('## 乙頁面\n\n乙頁面 的內容') || !onto.md.includes('現象') || !onto.band.includes('接在這個頁面的最後')) problems.push('接在現有頁面的結果不對：' + JSON.stringify(onto).slice(0, 300));
    await shot(notebook, 'notes-append.png');
    if (fs.readFileSync(path.join(info.notes, 'notes', 'IT', 'VPN 連線.md'), 'utf8') !== before) problems.push('還沒按存檔，現有頁面就被改了');
    await notebook.evaluate(() => retarget('丙頁面', '會議'));
    await notebook.waitForTimeout(700);
    const back = await notebook.evaluate(() => [P.results[0].isNew, P.results[0].title, P.results[0].category, P.results[0].md].join('|'));
    if (back !== 'true|丙頁面|會議|乙頁面 的內容') problems.push('從現有頁面改回新頁面後不對：' + back);
    // 另存時主題用選的。
    await notebook.evaluate(() => { Object.assign(P.results[0], { isNew: false, rel: null, refine: true }); render(); });
    await notebook.click('text=另存成新頁面');
    await notebook.waitForSelector('.dialog .select', { timeout: 5000 }).catch(() => problems.push('另存時主題應該用選的'));
    await notebook.locator('.dialog .select').click();
    await notebook.waitForTimeout(200);
    await shot(notebook, 'notes-pick-topic.png');
    if (!(await notebook.locator('.menu').innerText().catch(() => '')).includes('新的主題')) problems.push('選主題的清單沒有「新的主題」');
    await notebook.keyboard.press('Escape');
    if (!(await notebook.locator('.dialog').count())) problems.push('關掉下拉時不應該連對話框一起關掉');
    await notebook.keyboard.press('Escape');
    await notebook.click('text=取消，先不整理');

    // 開始整理前先指定歸到哪裡：列出主題與頁面，取消就不開始。
    await notebook.locator('#nav .nav-item', { hasText: '待整理的隨手記' }).click();
    await notebook.click('text=整理到指定的地方');
    await notebook.waitForSelector('.dialog .select', { timeout: 5000 }).catch(() => problems.push('「整理到指定的地方」沒有出現選擇的對話框'));
    await notebook.locator('.dialog .select').click();
    await notebook.waitForTimeout(200);
    await shot(notebook, 'notes-pick-target.png');
    const targets = await notebook.locator('.menu').innerText().catch(() => '');
    for (const expected of ['整理完再決定', '主題「IT」', 'VPN 連線', '週會']) if (!targets.includes(expected)) problems.push(`指定歸類的清單少了「${expected}」`);
    await notebook.keyboard.press('Escape');
    await notebook.keyboard.press('Escape');
    await notebook.waitForTimeout(300);
    if (await notebook.locator('#workStat').count()) problems.push('取消指定歸類後不應該開始整理');

    // 勾選想整理的頁：只整理勾起來的，其他留著。
    await notebook.locator('#nav .nav-item', { hasText: '待整理的隨手記' }).click();
    const pendingBefore = await notebook.evaluate(() => pending().length);
    await notebook.locator('label.switch', { hasText: '勾選這一頁' }).click();
    await notebook.waitForTimeout(200);
    if (!(await notebook.locator('.topbar').innerText()).includes('整理勾選的 1 頁')) problems.push('勾選後沒有出現「整理勾選的 1 頁」：' + await notebook.locator('.topbar').innerText());
    await shot(notebook, 'notes-pending-picked.png');
    await notebook.click('text=整理勾選的 1 頁');
    await notebook.waitForSelector('text=取消，先不整理', { timeout: 20000 }).catch(() => problems.push('整理勾選的頁沒有出現預覽'));
    if ((await notebook.evaluate(() => P && P.pageIds.length)) !== 1) problems.push('整理勾選的頁時，應該只送勾選的那一頁');
    await notebook.click('text=取消，先不整理');
    // 不整理，直接歸檔：原樣存成頁面，這一頁隨手記就不在待整理裡了。
    await notebook.click('text=不整理，直接歸檔');
    await notebook.waitForSelector('.dialog', { timeout: 5000 });
    await notebook.fill('#dlg-title', '隨手亂記');
    await shot(notebook, 'notes-file-as-is.png');
    await notebook.keyboard.press('Enter');
    await notebook.waitForTimeout(1200);
    if (!fs.existsSync(path.join(info.notes, 'notes', 'IT', '隨手亂記.md'))) problems.push('直接歸檔沒有產生頁面');
    if ((await notebook.evaluate(() => pending().length)) !== pendingBefore - 1) problems.push('直接歸檔後，那一頁隨手記應該從待整理消失');
    if (!(await notebook.locator('.toast').last().innerText()).includes('已歸檔成「隨手亂記」')) problems.push('直接歸檔後沒有提示');

    // ---- 筆記助理：右側面板。助理的修改要先看前後對照、按寫入才生效 ----
    const readNotes = () => { const all = {}; for (const cat of fs.readdirSync(path.join(info.notes, 'notes'))) for (const file of fs.readdirSync(path.join(info.notes, 'notes', cat))) all[`${cat}/${file}`] = fs.readFileSync(path.join(info.notes, 'notes', cat, file), 'utf8'); return all; };
    const notesBefore = readNotes();
    if (await notebook.locator('#assist').isVisible()) problems.push('筆記助理的面板一開始應該是收著的');
    await notebook.click('#btnAssist');
    // 左側面板與筆記助理的寬度可以拖：拖完版面跟著變，重新整理後還記得，點兩下恢復預設。
    {
      const width = (sel) => notebook.evaluate((q) => Math.round(document.querySelector(q).getBoundingClientRect().width), sel);
      const drag = async (sel, dx) => {
        const box = await notebook.locator(sel).boundingBox();
        await notebook.mouse.move(box.x + box.width / 2, box.y + 200);
        await notebook.mouse.down();
        await notebook.mouse.move(box.x + box.width / 2 + dx, box.y + 200, { steps: 6 });
        await notebook.mouse.up();
      };
      await notebook.waitForTimeout(300);
      const [side0, assist0, main0] = [await width('.side'), await width('#assist'), await width('#main')];
      await drag('#sideResize', 90);
      await drag('#assistResize', -120);
      const [side1, assist1, main1] = [await width('.side'), await width('#assist'), await width('#main')];
      if (Math.abs(side1 - side0 - 90) > 3 || Math.abs(assist1 - assist0 - 120) > 3) problems.push(`拖動後寬度不對：左側 ${side0}→${side1}，助理 ${assist0}→${assist1}`);
      if (Math.abs(main0 - main1 - 210) > 6) problems.push(`兩邊拉寬後中間應該跟著變窄：${main0}→${main1}`);
      await shot(notebook, 'notes-resized.png');
      const stored = await notebook.evaluate(() => [localStorage.getItem('notes.sideWidth'), localStorage.getItem('notes.assistWidth')]);
      if (Number(stored[0]) !== side1 || Number(stored[1]) !== assist1) problems.push('拖動後的寬度沒有記下來：' + JSON.stringify(stored));
      await drag('#sideResize', -900);
      if ((await width('.side')) !== 180) problems.push('左側面板應該有最小寬度 180：' + await width('.side'));
      await notebook.locator('#sideResize').dblclick();
      await notebook.locator('#assistResize').dblclick();
      if ((await width('.side')) !== side0 || (await width('#assist')) !== assist0) problems.push('點兩下沒有恢復預設寬度');
    }
    await notebook.waitForSelector('#assist:not([hidden]) .assist-empty', { timeout: 5000 }).catch(() => problems.push('按了筆記助理，面板沒有打開'));
    if (!(await notebook.locator('.assist-empty').innerText()).includes('按「寫入」才會存進筆記')) problems.push('助理的面板要先說明修改不會直接生效');
    await shot(notebook, 'assist-empty.png');
    // 只是問問題：回答，不會有待確認的修改
    await notebook.fill('#assistInput', '哪幾頁有提到亂記？');
    await notebook.keyboard.press('Enter');
    await notebook.waitForSelector('.assist-msg.is-answer', { timeout: 30000 }).catch(() => problems.push('筆記助理沒有回答'));
    await notebook.waitForFunction(() => document.getElementById('assistSend').textContent === '送出', null, { timeout: 10000 }).catch(() => problems.push('助理回答完，按鈕沒有變回「送出」'));
    if (!(await notebook.locator('.assist-msg.is-answer').innerText()).includes('IT/隨手亂記')) problems.push('助理的回答沒有顯示出來');
    if ((await notebook.locator('.assist-msg.is-user').innerText()) !== '哪幾頁有提到亂記？') problems.push('我的訊息要照原樣顯示（不含給模型看的附註）：' + await notebook.locator('.assist-msg.is-user').innerText());
    if (await notebook.locator('#assistChanges').isVisible()) problems.push('只是問問題，不該出現待確認的修改');
    // 交辦整理：做完列出兩頁（修改、刪除），筆記還沒被動到
    await notebook.fill('#assistInput', '把隨手亂記整理到另一頁');
    await notebook.keyboard.press('Enter');
    await notebook.waitForSelector('.assist-steps .assist-step', { timeout: 30000, state: 'attached' }).catch(() => problems.push('助理做事的時候沒有顯示步驟'));
    await notebook.waitForSelector('#assistChanges .change', { timeout: 30000 }).catch(() => problems.push('助理做完沒有列出待確認的修改'));
    const changeRows = await notebook.locator('#assistChanges .change').allInnerTexts();
    if (changeRows.length !== 2 || !changeRows.some((row) => row.includes('修改')) || !changeRows.some((row) => row.includes('刪除') && row.includes('IT/隨手亂記'))) problems.push('待確認的清單應該是一頁修改、一頁刪除：' + JSON.stringify(changeRows));
    if (JSON.stringify(readNotes()) !== JSON.stringify(notesBefore)) problems.push('還沒按寫入，筆記檔就被改了');
    const assistSteps = await notebook.locator('.assist-step').allTextContents();
    if (await notebook.locator('.assist-steps[open]').count()) problems.push('助理回答之後，步驟應該收起來');
    if (assistSteps.length !== 2 || !assistSteps[0].includes('加內容') || !assistSteps[1].includes('刪除 IT/隨手亂記') || await notebook.locator('.assist-step .spinner').count()) problems.push('步驟要用看得懂的話寫，做完打勾：' + JSON.stringify(assistSteps));
    // 清單可以收起來，讓出位置看對話；再按一次展開
    await notebook.click('.changes-toggle');
    if (await notebook.locator('#assistChanges .change').count() || !(await notebook.locator('.changes-toggle').innerText()).includes('2 頁等你確認') || !(await notebook.locator('text=全部寫入').isVisible())) problems.push('待確認的清單收起來後，應該只留一列標題與按鈕');
    await notebook.click('.changes-toggle');
    if (await notebook.locator('#assistChanges .change').count() !== 2) problems.push('待確認的清單展開後應該看得到兩頁');
    if (!(await notebook.locator('.assist-steps summary').last().textContent()).includes('操作了 2 個步驟')) problems.push('步驟那一組的標題不對：' + await notebook.locator('.assist-steps summary').last().textContent());
    await shot(notebook, 'assist-changes.png');
    // 點一頁看前後對照：新加的段落標出來，沒變的收起來或照常顯示
    await notebook.locator('#assistChanges .change', { hasText: '修改' }).click();
    await notebook.waitForSelector('.review .diff-new', { timeout: 8000 }).catch(() => problems.push('點了修改的頁面，沒有顯示前後對照'));
    await notebook.waitForTimeout(600);
    if (!(await notebook.locator('.review .diff-new').first().innerText()).includes('隨手亂記搬來的')) problems.push('前後對照裡，新加的內容沒有標出來');
    if (!(await notebook.locator('.topbar').innerText()).includes('還沒寫入')) problems.push('對照畫面要說明這是還沒寫入的修改');
    if (await notebook.locator('#assistChanges .change.is-active').count() !== 1) problems.push('清單上要標出正在看哪一頁');
    await shot(notebook, 'assist-review.png');
    await notebook.locator('#assistChanges .change', { hasText: '刪除' }).click();
    await notebook.waitForSelector('.review .diff-gone', { timeout: 8000 }).catch(() => problems.push('要刪除的頁面沒有顯示它原本的內容'));
    if (!(await notebook.locator('.review-what').innerText()).includes('最近刪除')) problems.push('刪除的對照要說明可以還原');
    if (await notebook.locator('.review-lost').count()) problems.push('內容已經搬到別頁，不該警告內容不見了');
    await shot(notebook, 'assist-review-delete.png');
    // 全部寫入：這時候才真的改筆記；可以復原
    await notebook.click('text=全部寫入');
    await notebook.waitForFunction(() => [...document.querySelectorAll('.toast')].some((t) => t.textContent.includes('已寫入 2 頁')), null, { timeout: 8000 }).catch(() => problems.push('寫入後沒有提示'));
    const notesAfter = readNotes();
    if ('IT/隨手亂記.md' in notesAfter || !Object.values(notesAfter).some((text) => text.includes('隨手亂記搬來的'))) problems.push('按了全部寫入，筆記沒有照著改');
    if (await notebook.evaluate(() => view.type) !== 'note') problems.push('寫入之後應該回到筆記頁面，現在是：' + await notebook.evaluate(() => view.type));
    if (!(await notebook.locator('#assistChanges').innerText()).includes('復原這次寫入')) problems.push('寫入之後要可以復原');
    await shot(notebook, 'assist-applied.png');
    await notebook.click('text=復原這次寫入');
    await notebook.waitForFunction(() => [...document.querySelectorAll('.toast')].some((t) => t.textContent.includes('已復原 2 頁')), null, { timeout: 8000 }).catch(() => problems.push('復原後沒有提示'));
    const notesRestored = readNotes();
    if (!('IT/隨手亂記.md' in notesRestored) || Object.values(notesRestored).some((text) => text.includes('隨手亂記搬來的'))) problems.push('復原之後筆記沒有回到原樣');
    // 重新整理頁面：對話紀錄還在
    await notebook.reload();
    await notebook.waitForSelector('.assist-msg.is-user', { timeout: 10000 }).catch(() => problems.push('重新打開筆記本，助理的對話紀錄不見了'));
    if (await notebook.locator('.assist-msg.is-user').count() !== 2) problems.push('重新打開後應該看得到先前的兩則訊息');
    // 開新對話、收起面板
    await notebook.click('#assistNew');
    await notebook.waitForSelector('.assist-empty', { timeout: 5000 }).catch(() => {});
    if (fs.readdirSync(path.join(process.env.DESKA_DATA_DIR, 'note-sessions')).length) problems.push('開新對話後，先前那場對話的紀錄應該刪掉');
    if (await notebook.locator('.assist-msg').count() || !(await notebook.locator('.assist-empty').isVisible())) problems.push('開新對話後應該回到空白的說明');
    await notebook.keyboard.press('Control+j');
    if (await notebook.locator('#assist').isVisible()) problems.push('Ctrl+J 應該可以收起助理');
    if (!(await notebook.locator('.assist-open').isVisible())) problems.push('助理收起來時，右上角要有按鈕可以再叫出來');

    // 設定頁的筆記分頁。

    // 在一頁裡尋找與取代，以及從「搜尋全部筆記」點進去直接標出來
    {
      const rel = await notebook.evaluate(async () => {
        const rel = await api.writeNote({ title: '尋找測試', category: 'IT', tags: [], summary: '', md: '# Alpha 設定\n\n第一段有 alpha，也有 **Al**pha 跨粗體。\n\n- 清單裡的 ALPHA\n- 另一行沒有\n\n| 欄 | 值 |\n| --- | --- |\n| alpha | 1 |\n' });
        await reload();
        go({ type: 'note', rel });
        return rel;
      });
      await notebook.waitForSelector('.sheet .ProseMirror', { timeout: 8000 });
      await notebook.waitForFunction(() => open && open.ed, null, { timeout: 8000 });
      await notebook.keyboard.press('Control+f');
      await notebook.waitForSelector('.find-bar .find-input', { timeout: 3000 }).catch(() => problems.push('按 Ctrl+F 沒有出現搜尋列'));
      await notebook.keyboard.type('alpha');
      await notebook.waitForTimeout(200);
      const hits = () => notebook.locator('.sheet .find-hit').count();
      const count = () => notebook.locator('.find-count').innerText();
      // 跨粗體的那一個會被切成兩段標示，所以畫面上的標示數可能比找到的數量多
      if (await count() !== '1 / 5') problems.push('尋找的數量不對（不分大小寫應該 5 個）：' + await count());
      if ((await hits()) < 5 || (await notebook.locator('.sheet .find-hit.is-current').count()) < 1) problems.push('找到的地方沒有標出來');
      await shot(notebook, 'notes-find.png');
      await notebook.keyboard.press('Enter');
      if (await count() !== '2 / 5') problems.push('按 Enter 沒有跳到下一個：' + await count());
      await notebook.keyboard.press('Shift+Enter');
      await notebook.keyboard.press('Shift+Enter');
      if (await count() !== '5 / 5') problems.push('按 Shift+Enter 沒有往回繞到最後一個：' + await count());
      await notebook.click('.find-case');
      if (!(await count()).endsWith('/ 2')) problems.push('區分大小寫後應該剩 2 個：' + await count());
      await notebook.click('.find-case');
      // 取代一個、全部取代、復原
      await notebook.keyboard.press('Control+h');
      await notebook.locator('.find-bar .find-input').nth(1).fill('beta');
      await notebook.locator('.find-bar .find-input').nth(1).press('Enter');
      await notebook.waitForTimeout(200);
      if (!(await count()).endsWith('/ 4')) problems.push('取代一個之後應該剩 4 個：' + await count());
      await notebook.click('.find-bar button:has-text("全部取代")');
      await notebook.waitForTimeout(300);
      if (await count() !== '找不到') problems.push('全部取代之後不應該還找得到：' + await count());
      const replaced = await notebook.evaluate(() => open.ed.getMarkdown());
      if (/alpha/i.test(replaced) || (replaced.match(/beta/g) || []).length !== 5 || !replaced.includes('| beta | 1 |') || !replaced.includes('# beta 設定')) problems.push('全部取代後的內容不對：' + replaced);
      if (!(await notebook.locator('.toast').last().innerText()).includes('已取代 4 處')) problems.push('全部取代後沒有說換了幾處');
      await notebook.locator('.toast button:has-text("復原")').last().click();
      await notebook.waitForTimeout(300);
      if (!(await count()).endsWith('/ 4')) problems.push('全部取代後按復原，應該一次全部回來：' + await count());
      await notebook.waitForTimeout(1500);   // 等自動存檔
      const saved = fs.readFileSync(path.join(info.notes, rel), 'utf8');
      if ((saved.match(/beta/g) || []).length !== 1 || saved.includes('find-hit')) problems.push('尋找的標示不該寫進檔案，取代的結果要存檔：' + saved);
      await notebook.keyboard.press('Escape');
      if (await notebook.locator('.find-bar').count() || await hits()) problems.push('按 Esc 沒有關掉搜尋列並清掉標示');
      // 搜尋全部筆記：結果寫出有幾處，點進去直接標出來
      await notebook.evaluate(() => go({ type: 'pending' }));
      await notebook.keyboard.press('Control+Shift+f');
      if (!(await notebook.evaluate(() => document.activeElement.id === 'search'))) problems.push('Ctrl+Shift+F 沒有跳到「搜尋全部筆記」');
      await notebook.keyboard.type('ALPHA');
      await notebook.waitForSelector('.nav-snippet', { timeout: 5000 }).catch(() => problems.push('搜尋全部筆記沒有結果'));
      const row = notebook.locator('#nav .nav-item', { hasText: '尋找測試' });
      if (!(await row.innerText()).includes('4 處')) problems.push('搜尋結果沒有寫出有幾處：' + await row.innerText());
      await row.click();
      await notebook.waitForSelector('.sheet .find-hit', { timeout: 8000 }).catch(() => problems.push('從搜尋結果點進頁面，沒有標出找的字'));
      if ((await notebook.inputValue('.find-bar .find-input')) !== 'ALPHA') problems.push('從搜尋結果點進頁面，搜尋列沒有帶入找的字');
      await shot(notebook, 'notes-find-all.png');
      await notebook.keyboard.press('Escape');
      await notebook.fill('#search', '');
      await notebook.evaluate(async (rel) => { await api.deleteNote(rel); await reload(); go({ type: 'pending' }); }, rel);
    }
    const settings = await open('settings', info.base + '/settings.html?dev', { width: 920, height: 760 });
    await settings.waitForTimeout(800);
    await settings.click('#tabbtn-notes');
    if (await settings.inputValue('#n-hotkey') !== 'Alt+`') problems.push('筆記分頁沒有顯示預設熱鍵');
    if (await settings.inputValue('#n-dir') !== info.notes) problems.push('筆記分頁顯示的資料夾不對：' + await settings.inputValue('#n-dir'));
    await settings.click('#n-level button[data-value="5"]');
    if (!(await settings.locator('#f-n-prompt').isVisible())) problems.push('選自訂 Prompt 後沒有出現輸入欄');
    await settings.fill('#n-prompt', '先列結論');
    await settings.click('#n-hotkey'); await settings.keyboard.press('Control+Alt+Space');
    await settings.click('#save');
    await settings.waitForSelector('.toast', { timeout: 5000 });
    if (!(await settings.locator('.toast').last().innerText()).includes('同一組熱鍵')) problems.push('兩組熱鍵相同時沒有被擋下');
    await settings.click('#n-hotkey'); await settings.keyboard.press('Control+Alt+KeyN');
    await settings.click('#save');
    await settings.waitForTimeout(800);
    await shot(settings, 'settings-notes.png');
    const config = await alert.evaluate(() => window.api.getConfig());
    if (config.level !== 5 || config.customPrompt !== '先列結論' || config.hotkey !== 'Ctrl+Alt+N') problems.push('設定頁存的筆記設定沒有生效：' + JSON.stringify(config));

    // file:// 載入：樣式與字型用的是上一層的 assets/，頁面的安全性設定不能把它們擋掉。
    for (const name of ['sticky', 'notebook', 'alert']) {
      const page = await browser.newPage();
      const blocked = [];
      page.on('console', (m) => { if (/Content Security Policy|Not allowed to load/i.test(m.text())) blocked.push(m.text()); });
      await page.goto('file://' + path.join(ROOT, 'ui', 'notes', name + '.html'));
      await page.waitForTimeout(600);
      const styled = await page.evaluate(() => getComputedStyle(document.body).fontFamily.includes('IBM Plex') && !!document.querySelector('.logo') && document.querySelector('.logo').naturalWidth > 0);
      if (!styled) problems.push(`${name}.html 用 file:// 開啟時樣式或 Logo 沒有載入`);
      if (blocked.length) problems.push(`${name}.html 用 file:// 開啟時有資源被擋：${blocked[0]}`);
      await page.close();
    }
  } catch (err) {
    problems.push('檢查中斷：' + err.message);
  } finally {
    await browser.close();
    child.stdin.write('\n');
  }
  console.log(problems.length ? '發現問題：\n- ' + problems.join('\n- ') : '沒有發現問題');
  process.exit(problems.length ? 1 : 0);
})();
