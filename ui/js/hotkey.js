/*
 * 熱鍵欄位：點一下，直接在鍵盤上按想用的組合鍵，不用自己打「Ctrl+Alt+Space」這種字。
 *   DeskaHotkey.attach(input, { fallback: 'Ctrl+Alt+Space', allowEmpty: false, onChange });
 * 值仍然放在 input.value（格式和殼層 hotkey.py 認得的一樣），所以讀寫設定的程式不用改。
 * 規則和殼層一致：至少要有 Ctrl、Alt、Shift、Win 其中一個；F1–F24 可以單獨用。
 */
(function () {
  'use strict';
  // KeyboardEvent.code → 殼層認得的按鍵名稱（shell/deska/hotkey.py）
  const NAMED = {
    Space: 'Space', Enter: 'Enter', NumpadEnter: 'Enter', Tab: 'Tab', Backspace: 'Backspace', Insert: 'Insert', Delete: 'Delete',
    Home: 'Home', End: 'End', PageUp: 'PageUp', PageDown: 'PageDown', ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right',
    Backquote: '`', Semicolon: ';', Slash: '/',
  };
  const MODIFIER_KEYS = new Set(['Control', 'Alt', 'Shift', 'Meta', 'OS']);
  const WAITING = '請按下想用的組合鍵…';

  function mainKey(event) {
    const code = event.code || '';
    if (/^Key[A-Z]$/.test(code)) return code.slice(3);
    if (/^Digit[0-9]$/.test(code)) return code.slice(5);
    if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) return code;
    return NAMED[code] || null;
  }

  function modifiers(event) {
    return [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift', event.metaKey && 'Win'].filter(Boolean);
  }

  function attach(input, options) {
    const settings = options || {};
    let recording = false;
    let before = '';

    input.readOnly = true;
    input.classList.add('hotkey-input');
    input.setAttribute('role', 'button');
    input.setAttribute('aria-label', (input.getAttribute('aria-label') || '熱鍵') + '，按 Enter 之後直接按想用的組合鍵');

    const row = document.createElement('div');
    row.className = 'hotkey-row';
    input.parentNode.insertBefore(row, input);
    row.appendChild(input);
    const note = document.createElement('span');
    note.className = 'hint hotkey-note';
    note.setAttribute('role', 'status');
    row.insertAdjacentElement('afterend', note);

    function button(text, work) {
      const made = document.createElement('button');
      made.type = 'button';
      made.className = 'btn btn-ghost btn-sm';
      made.textContent = text;
      made.addEventListener('click', () => { stop(false); work(); });
      row.appendChild(made);
      return made;
    }
    function set(value) {
      input.value = value;
      say('');
      if (settings.onChange) settings.onChange(value);
    }
    if (settings.fallback) button('恢復預設', () => set(settings.fallback));
    if (settings.allowEmpty) button('不使用熱鍵', () => set(''));

    function say(text, bad) {
      note.textContent = text;
      note.classList.toggle('is-bad', Boolean(bad));
      note.hidden = !text;
    }
    function start() {
      if (recording) return;
      recording = true;
      before = input.value;
      input.value = '';
      input.placeholder = WAITING;
      input.classList.add('is-recording');
      say('按 Esc 取消。');
    }
    function stop(keep) {
      if (!recording) return;
      recording = false;
      input.classList.remove('is-recording');
      input.placeholder = settings.allowEmpty ? '不使用熱鍵' : '';
      if (!keep) { input.value = before; say(''); }
    }

    input.placeholder = settings.allowEmpty ? '不使用熱鍵' : '';
    say('');
    input.addEventListener('click', start);
    input.addEventListener('blur', () => stop(false));
    input.addEventListener('keydown', (event) => {
      if (!recording) {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); start(); }
        return;
      }
      const held = modifiers(event);
      // 沒按修飾鍵的 Esc 是取消，Tab 是離開這一欄（不把用鍵盤操作的人困在這裡）。
      if (held.length === 0 && event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); stop(false); return; }
      if (held.length === 0 && event.key === 'Tab') { stop(false); return; }
      event.preventDefault();
      event.stopPropagation();
      if (MODIFIER_KEYS.has(event.key)) { input.placeholder = held.concat('…').join('+'); return; }
      const key = mainKey(event);
      if (!key) { say('這個按鍵不能當熱鍵，請換一個（字母、數字、F1–F12、Space、方向鍵這類）。', true); return; }
      if (held.length === 0 && !/^F\d+$/.test(key)) { say('要搭配 Ctrl、Alt、Shift 或 Win 一起按，否則平常打字時會一直跳出來（F1–F12 可以單獨用）。', true); return; }
      recording = false;
      input.classList.remove('is-recording');
      input.placeholder = settings.allowEmpty ? '不使用熱鍵' : '';
      set(held.concat(key).join('+'));
    });
    input.addEventListener('keyup', () => { if (recording) input.placeholder = WAITING; });

    return { say, isRecording: () => recording };
  }

  window.DeskaHotkey = { attach };
})();
