// 提醒時間到了跳出來的小視窗：列出到期的提醒，可以標成完成、延後，或打開相關的筆記。
// 直接關掉視窗不會再跳，但提醒會留在筆記本的「提醒」清單裡。
const list = document.getElementById('list');
const fail = (e) => toast(e.message || String(e), { kind: 'error' });

function snoozeChoices(item) {
  const tomorrow = new Date();
  tomorrow.setDate(tomorrow.getDate() + 1);
  tomorrow.setHours(9, 0, 0, 0);
  const untilTomorrow = Math.max(1, Math.round((tomorrow - Date.now()) / 60000));
  return [['10 分鐘後', 10], ['1 小時後', 60], ['3 小時後', 180], ['明天早上 9 點', untilTomorrow]].map(([label, minutes]) => ({
    label,
    onPick: () => api.snoozeReminder(item.id, minutes).then(load, fail),
  }));
}

function row(item) {
  const later = el('button', { type: 'button', class: 'btn btn-sm', textContent: '延後', 'aria-haspopup': 'menu' });
  later.addEventListener('click', () => showMenu(later, snoozeChoices(item)));
  return el('article', { class: 'alert-item' },
    el('div', { class: 'alert-title', textContent: item.title }),
    el('div', { class: 'alert-when', textContent: formatDue(item.due) }),
    el('div', { class: 'alert-actions' },
      el('button', { type: 'button', class: 'btn btn-sm btn-primary', textContent: '完成', onclick: () => api.updateReminder(item.id, { done: true }).then(load, fail) }),
      later,
      item.rel ? el('button', { type: 'button', class: 'btn btn-sm', textContent: '開啟筆記', onclick: () => api.openReminder(item.id).catch(fail) }) : null));
}

async function load() {
  const { alerts } = await api.listAlerts();
  document.getElementById('heading').textContent = alerts.length > 1 ? `提醒（${alerts.length}）` : '提醒';
  if (!alerts.length) {
    list.replaceChildren(el('p', { class: 'alert-empty', textContent: '沒有到期的提醒。' }));
    api.closeAlert();
    return;
  }
  list.replaceChildren(...alerts.map(row));
}

document.getElementById('btnClose').addEventListener('click', () => api.closeAlert());
document.getElementById('btnList').addEventListener('click', () => api.openNotebook({ type: 'reminders' }));
document.addEventListener('keydown', (e) => e.key === 'Escape' && api.closeAlert());
api.onDataChanged(() => load().catch(fail));
load().catch(fail);
