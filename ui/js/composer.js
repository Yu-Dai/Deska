/*
 * 輸入框：文字、附加文字檔與圖片、Enter 送出。底部輸入視窗與聊天面板共用。
 *   const composer = DeskaComposer.create(document.getElementById('composer'), { onSubmit, onResize, onEscape });
 * onSubmit(payload) 要回傳 Promise；payload 是 { text, images:[{mediaType,data}], files:[{name,text}] }。
 */
(function () {
  'use strict';
  const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
  const NEEDS_CONVERSION = /\.(pdf|docx?|docm|xlsx?|xlsm|pptx?|pptm|msg|eml)$/i;
  const MAX_IMAGES = 8;
  const MAX_FILES = 10;
  const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
  const MAX_TEXT_CHARS = 2000000;
  const MAX_TEXT_HEIGHT_PX = 200;

  function readAsArrayBuffer(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsArrayBuffer(file);
    });
  }

  function toBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = '';
    const CHUNK = 0x8000;
    for (let i = 0; i < bytes.length; i += CHUNK) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    return btoa(binary);
  }

  function create(root, options) {
    const text = root.querySelector('[data-role="text"]');
    const chips = root.querySelector('[data-role="chips"]');
    const notice = root.querySelector('[data-role="notice"]');
    const picker = root.querySelector('[data-role="picker"]');
    const attach = root.querySelector('[data-role="attach"]');
    const send = root.querySelector('[data-role="send"]');
    const state = { images: [], files: [], busy: false };

    function say(message) {
      notice.textContent = message || '';
      notice.hidden = !message;
      resize();
    }

    function resize() {
      text.style.height = 'auto';
      text.style.height = Math.min(text.scrollHeight, MAX_TEXT_HEIGHT_PX) + 'px';
      if (options.onResize) options.onResize();
    }

    function renderChips() {
      chips.textContent = '';
      const add = (label, kind, list, index) => {
        const chip = document.createElement('span');
        chip.className = 'chip';
        const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        icon.setAttribute('class', 'icon');
        const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
        use.setAttribute('href', kind === 'image' ? '#i-grid' : '#i-file');
        icon.appendChild(use);
        const name = document.createElement('span');
        name.className = 'chip-name';
        name.textContent = label;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'chip-x';
        remove.setAttribute('aria-label', '移除 ' + label);
        remove.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
        remove.addEventListener('click', () => { list.splice(index, 1); renderChips(); });
        chip.append(icon, name, remove);
        chips.appendChild(chip);
      };
      state.images.forEach((image, index) => add(image.name, 'image', state.images, index));
      state.files.forEach((file, index) => add(file.name, 'file', state.files, index));
      chips.hidden = state.images.length + state.files.length === 0;
      resize();
    }

    async function addFiles(fileList) {
      const problems = [];
      for (const file of Array.from(fileList)) {
        const name = file.name || '貼上的圖片.png';
        try {
          if (IMAGE_TYPES.includes(file.type)) {
            if (state.images.length >= MAX_IMAGES) { problems.push(`一次最多附 ${MAX_IMAGES} 張圖片，${name} 沒有加入`); continue; }
            if (file.size > MAX_IMAGE_BYTES) { problems.push(`${name} 超過 5 MB，請先縮小`); continue; }
            state.images.push({ name, mediaType: file.type, data: toBase64(await readAsArrayBuffer(file)) });
          } else if (NEEDS_CONVERSION.test(name)) {
            problems.push(`${name} 不是文字檔，不能直接附加。請先轉成 Markdown 或另存成文字檔`);
          } else {
            if (state.files.length >= MAX_FILES) { problems.push(`一次最多附 ${MAX_FILES} 個檔案，${name} 沒有加入`); continue; }
            let content;
            try {
              content = new TextDecoder('utf-8', { fatal: true }).decode(await readAsArrayBuffer(file));
            } catch (err) {
              problems.push(`${name} 不是 UTF-8 文字檔，不能附加`);
              continue;
            }
            if (content.includes('\u0000')) { problems.push(`${name} 不是文字檔，不能附加`); continue; }
            if (content.length > MAX_TEXT_CHARS) { problems.push(`${name} 太大（超過 ${MAX_TEXT_CHARS / 1000000} 百萬字元），請只附需要的部分`); continue; }
            state.files.push({ name, text: content });
          }
        } catch (err) {
          problems.push(`${name} 讀取失敗`);
        }
      }
      renderChips();
      say(problems.join('；'));
    }

    function setBusy(busy) {
      state.busy = busy;
      send.setAttribute('aria-disabled', String(busy));
      text.readOnly = busy;
      // 按 Enter 送出時也要看得出來正在送：送出鈕換成轉圈。
      send.classList.toggle('is-busy', busy);
      const spinner = send.querySelector(':scope > .busy-spinner');
      if (busy && !spinner) { const made = document.createElement('span'); made.className = 'spinner busy-spinner'; send.insertBefore(made, send.firstChild); }
      if (!busy && spinner) spinner.remove();
    }

    async function submit() {
      if (state.busy) return;
      const value = text.value.trim();
      if (!value && state.images.length + state.files.length === 0) return;
      setBusy(true);
      say('');
      try {
        await options.onSubmit({
          text: value,
          images: state.images.map(({ mediaType, data }) => ({ mediaType, data })),
          files: state.files.map(({ name, text: content }) => ({ name, text: content })),
        });
        clear();
      } catch (err) {
        say(err && err.message ? err.message : String(err));
      } finally {
        setBusy(false);
        text.focus();
      }
    }

    function clear() {
      text.value = '';
      state.images.length = 0;
      state.files.length = 0;
      renderChips();
      say('');
    }

    // 開頭打「/」：列出啟用中的 skill，按 Tab 帶入第一個。訊息以「/名稱」開頭就是指定這次要用那個 skill。
    const slash = { skills: null, found: [], showing: false };
    async function slashHint() {
      const typed = /^\/([A-Za-z0-9_-]*)$/.exec(text.value);
      if (!typed) {
        if (slash.showing) { slash.showing = false; slash.found = []; say(''); }
        return;
      }
      if (slash.skills === null || typed[1] === '') {
        const result = await window.Deska.call('skill_list').catch(() => null);
        slash.skills = result && result.ok ? result.skills.filter((skill) => skill.enabled) : [];
        if (!/^\/[A-Za-z0-9_-]*$/.test(text.value)) return slashHint();
      }
      const now = /^\/([A-Za-z0-9_-]*)$/.exec(text.value)[1];
      slash.found = slash.skills.filter((skill) => skill.name.startsWith(now));
      slash.showing = true;
      say(slash.found.length > 0
        ? `按 Tab 帶入　${slash.found.map((skill) => `/${skill.name}（${skill.description.slice(0, 22)}${skill.description.length > 22 ? '…' : ''}）`).join('　')}`
        : (slash.skills.length > 0 ? '沒有這個名稱的 skill。' : '目前沒有啟用的 skill。') + '可以在設定的「Skill」分頁查看。');
    }

    text.addEventListener('input', () => { resize(); slashHint(); });
    text.addEventListener('keydown', (event) => {
      // 注音、倉頡等輸入法選字時的 Enter 不是送出。
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === 'Tab' && slash.showing && slash.found.length > 0) {
        event.preventDefault();
        text.value = `/${slash.found[0].name} `;
        slashHint();
        return;
      }
      if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); }
      else if (event.key === 'Escape' && options.onEscape) { event.preventDefault(); options.onEscape(); }
    });
    text.addEventListener('paste', (event) => {
      const pasted = Array.from(event.clipboardData ? event.clipboardData.files : []);
      if (pasted.length > 0) { event.preventDefault(); addFiles(pasted); }
    });
    root.addEventListener('dragover', (event) => { event.preventDefault(); root.classList.add('is-drop'); });
    root.addEventListener('dragleave', () => root.classList.remove('is-drop'));
    root.addEventListener('drop', (event) => {
      event.preventDefault();
      root.classList.remove('is-drop');
      if (event.dataTransfer && event.dataTransfer.files.length > 0) addFiles(event.dataTransfer.files);
    });
    attach.addEventListener('click', () => picker.click());
    picker.addEventListener('change', () => { addFiles(picker.files); picker.value = ''; });
    root.addEventListener('submit', (event) => { event.preventDefault(); submit(); });

    resize();
    return { focus: () => text.focus(), clear, say, setPlaceholder: (value) => { text.placeholder = value; } };
  }

  window.DeskaComposer = { create };
})();
