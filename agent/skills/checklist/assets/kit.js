// 畫出 .diagram 裡的連線。連線寫在 <script type="application/json" class="edges">：[{from,to,label,style,color}]
// 排法：兩列之間的空隙切成一條一條的通道，每條線佔一條（標籤也放在通道上，所以不會壓到方塊或彼此重疊）；
// 跨過好幾列的線、往回走的線從外側繞；同一列相鄰的方塊直接橫向連，中間的距離依標籤寬度拉開。
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const LANE = 24, PAD = 16, GUTTER = 16;
  function draw(diagram) {
    diagram.querySelectorAll(':scope > svg.edges, :scope > .elabel').forEach((el) => el.remove());
    const rows = [...diagram.querySelectorAll(':scope > .layer, :scope > .row')];
    rows.forEach((row) => { row.style.marginTop = ''; row.querySelectorAll('.node').forEach((n) => { n.style.marginLeft = ''; }); });
    Object.assign(diagram.style, { gap: '0', paddingTop: '', paddingBottom: '', paddingLeft: '', paddingRight: '' });
    const holder = diagram.querySelector('script.edges') || (diagram.nextElementSibling && diagram.nextElementSibling.matches('script.edges') ? diagram.nextElementSibling : null);
    let edges = [];
    if (holder) { try { edges = JSON.parse(holder.textContent); } catch (err) { report(diagram, '連線的 JSON 格式有誤：' + err.message); } }
    if (!Array.isArray(edges)) { report(diagram, '連線要寫成 JSON 陣列'); edges = []; }
    const merged = new Map();
    for (const e of edges) { const k = e.from + '>' + e.to, m = merged.get(k); if (m) { if (e.label) m.label = m.label ? m.label + '／' + e.label : e.label; } else merged.set(k, { ...e }); }
    edges = [...merged.values()];
    // 方塊所在的列：往上找到 diagram 的直接子元素（列裡面再包一層也算）
    const rowOf = (el) => { let at = el; while (at && at.parentElement !== diagram) at = at.parentElement; return rows.indexOf(at); };
    const plan = [];
    const gaps = new Map(); // 空隙編號（-1 是第一列上面，i 是第 i 列下面）→ 用掉幾條通道
    const lane = (gap) => { const n = gaps.get(gap) || 0; gaps.set(gap, n + 1); return n; };
    let rightGutter = 0, leftGutter = 0;
    const sideNeed = new Map();
    for (const edge of edges) {
      const from = document.getElementById(edge.from), to = document.getElementById(edge.to);
      if (!from || !to) { report(diagram, `連線指到不存在的方塊：${!from ? edge.from : edge.to}`); continue; }
      const ri = rowOf(from), rj = rowOf(to);
      if (ri < 0 || rj < 0) { report(diagram, `方塊要放在 layer 或 row 裡面：${ri < 0 ? edge.from : edge.to}`); continue; }
      const tag = document.createElement('span');
      tag.className = 'elabel'; tag.textContent = edge.label || ''; tag.style.visibility = 'hidden';
      diagram.appendChild(tag);
      const item = { edge, from, to, ri, rj, tag, width: edge.label ? tag.getBoundingClientRect().width / scaleOf(diagram) : 0 };
      if (ri === rj) {
        const nodes = [...rows[ri].querySelectorAll('.node')], i = nodes.indexOf(from), j = nodes.indexOf(to);
        if (Math.abs(i - j) === 1) { item.kind = 'side'; const right = nodes[Math.max(i, j)]; sideNeed.set(right, Math.max(sideNeed.get(right) || 0, item.width + 36)); } else { item.kind = 'under'; item.l1 = lane(ri); }
      } else if (rj === ri + 1) { item.kind = 'down'; item.l1 = lane(ri); } else { item.kind = 'far'; item.l1 = lane(ri); item.l2 = lane(rj - 1); const mid = diagram.getBoundingClientRect(), fr = from.getBoundingClientRect(); item.right = rj > ri || (fr.left + fr.right) / 2 >= (mid.left + mid.right) / 2; item.g = item.right ? rightGutter++ : leftGutter++; }
      plan.push(item);
    }
    // 先把空間留出來，再量位置
    const room = (gap) => (gaps.get(gap) ? gaps.get(gap) * LANE + 2 * PAD : 0);
    rows.forEach((row, i) => { if (i > 0) row.style.marginTop = Math.max(room(i - 1), 36) + 'px'; });
    diagram.style.paddingTop = room(-1) + 'px'; diagram.style.paddingBottom = room(rows.length - 1) + 'px';
    diagram.style.paddingRight = rightGutter ? rightGutter * GUTTER + 20 + 'px' : ''; diagram.style.paddingLeft = leftGutter ? leftGutter * GUTTER + 20 + 'px' : '';
    sideNeed.forEach((need, node) => { const gap = parseFloat(getComputedStyle(node.parentElement).columnGap) || 0; if (need > gap) node.style.marginLeft = need - gap + 'px'; });

    const base = diagram.getBoundingClientRect();
    const k = scaleOf(diagram);
    const box = (el) => { const r = el.getBoundingClientRect(); return { l: (r.left - base.left) / k, r: (r.right - base.left) / k, t: (r.top - base.top) / k, b: (r.bottom - base.top) / k, cx: ((r.left + r.right) / 2 - base.left) / k }; };
    const rowBox = rows.map(box);
    const laneY = (gap, n) => (gap < 0 ? rowBox[0].t - PAD - LANE * n - LANE / 2 : rowBox[gap].b + PAD + LANE * n + LANE / 2);
    const nodeBox = [...diagram.querySelectorAll('.node')].map(box);
    const hasLayer = rows.some((r) => r.matches('.layer'));
    const inner = hasLayer ? { l: Math.min(...rowBox.map((r) => r.l)), r: Math.max(...rowBox.map((r) => r.r)) } : { l: Math.min(...nodeBox.map((r) => r.l)) - 12, r: Math.max(...nodeBox.map((r) => r.r)) + 12 };
    // 方塊上下邊的接點：同一邊有好幾條線時錯開，照另一端的左右位置排，減少交叉
    const ports = new Map();
    const want = (el, side, item, otherX) => { const key = side + '|' + el.id; if (!ports.has(key)) ports.set(key, []); ports.get(key).push({ item, otherX }); };
    for (const item of plan) {
      const a = box(item.from), b = box(item.to);
      Object.assign(item, { a, b });
      if (item.kind === 'side') continue;
      const gx = item.kind === 'far' ? (item.right ? inner.r + 12 + GUTTER * item.g : inner.l - 12 - GUTTER * item.g) : null;
      item.gx = gx;
      want(item.from, 'bottom', item, gx === null ? b.cx : gx);
      want(item.to, item.kind === 'under' ? 'bottom' : 'top', item, gx === null ? a.cx : gx);
    }
    const at = new Map();
    ports.forEach((list, key) => { list.sort((p, q) => p.otherX - q.otherX); list.forEach((p, i) => at.set(key + '|' + plan.indexOf(p.item), (i + 1) / (list.length + 1))); });
    const portX = (el, side, item, b) => b.l + (b.r - b.l) * at.get(side + '|' + el.id + '|' + plan.indexOf(item));

    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'edges');
    svg.innerHTML = '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="context-stroke"/></marker></defs>';
    diagram.prepend(svg);
    for (const item of plan) {
      const { edge, a, b, kind, tag } = item;
      let d, lx, ly;
      if (kind === 'side') {
        const forward = b.l >= a.r, both = plan.some((o) => o !== item && o.kind === 'side' && o.from === item.to && o.to === item.from);
        const y = both ? a.t + (a.b - a.t) * (forward ? 0.3 : 0.7) : (Math.max(a.t, b.t) + Math.min(a.b, b.b)) / 2;
        const x1 = forward ? a.r : a.l, x2 = forward ? b.l : b.r;
        d = `M${x1} ${y}H${x2}`; lx = (x1 + x2) / 2; ly = both ? y + (forward ? -11 : 11) : y;
      } else {
        const x1 = portX(item.from, 'bottom', item, a), y1 = laneY(item.ri, item.l1);
        if (kind === 'down') { const x2 = portX(item.to, 'top', item, b); d = Math.abs(x1 - x2) < 2 ? `M${x1} ${a.b}V${b.t}` : `M${x1} ${a.b}V${y1}H${x2}V${b.t}`; lx = (x1 + x2) / 2; ly = y1; }
        else if (kind === 'under') { const x2 = portX(item.to, 'bottom', item, b); d = `M${x1} ${a.b}V${y1}H${x2}V${b.b}`; lx = (x1 + x2) / 2; ly = y1; }
        else { const x2 = portX(item.to, 'top', item, b), y2 = laneY(item.rj - 1, item.l2); d = `M${x1} ${a.b}V${y1}H${item.gx}V${y2}H${x2}V${b.t}`; lx = x1 + Math.sign(item.gx - x1) * Math.min(Math.abs(item.gx - x1) / 2, item.width / 2 + 18); ly = y1; }
      }
      const color = edge.color === 'warn' ? 'var(--warn)' : edge.color === 'ok' ? 'var(--ok)' : edge.color === 'accent' ? 'var(--accent)' : 'var(--edge)';
      const path = document.createElementNS(NS, 'path');
      path.setAttribute('d', d); path.setAttribute('fill', 'none'); path.setAttribute('stroke', color); path.setAttribute('stroke-width', '1.6');
      path.setAttribute('stroke-linejoin', 'round'); path.setAttribute('marker-end', 'url(#ah)');
      if (edge.style === 'dashed') path.setAttribute('stroke-dasharray', '5 4');
      svg.appendChild(path);
      if (edge.label) { tag.style.left = lx + 'px'; tag.style.top = ly + 'px'; tag.style.visibility = ''; if (edge.color) tag.style.color = color; } else tag.remove();
    }
  }
  // 放在縮放過的容器裡（投影片）時，畫面上的大小和排版用的大小差幾倍
  function scaleOf(el) { const w = el.offsetWidth; return w ? el.getBoundingClientRect().width / w || 1 : 1; }
  function report(diagram, text) { const p = document.createElement('p'); p.className = 'note kit-error'; p.textContent = text; diagram.after(p); }
  let busy = false;
  function adopt() { document.querySelectorAll('.diagram').forEach((d) => { if (d.querySelector('.node')) return; const strays = []; let at = d.previousElementSibling; while (at && at.matches('.layer, .row')) { strays.unshift(at); at = at.previousElementSibling; } at = d.nextElementSibling; const after = []; while (at && (at.matches('.layer, .row') || at.matches('script.edges'))) { if (!at.matches('script')) after.push(at); at = at.nextElementSibling; } d.append(...strays, ...after); }); }
  function all() { if (busy) return; busy = true; adopt(); document.querySelectorAll('.kit-error').forEach((el) => el.remove()); document.querySelectorAll('.diagram').forEach((d) => { if (d.offsetWidth) draw(d); }); busy = false; }
  window.addEventListener('load', all); window.addEventListener('resize', all);
  document.addEventListener('toggle', all, true);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(all);
})();

// ---- 其他積木：數據圖表、位元欄位圖、時序圖、投影片、檢查清單、報告的目錄 ----
// 模型只寫資料（JSON）或結構（HTML），畫法都在這裡。資料有問題時在原地顯示原因，不讓整頁壞掉。
(function () {
  const NS = 'http://www.w3.org/2000/svg';
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const svgEl = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text !== undefined) e.textContent = text; return e; };
  const ARROW = '<defs><marker id="kah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="context-stroke"/></marker></defs>';
  const fmt = (v) => v.toLocaleString('en-US', { maximumFractionDigits: 2 });

  function blocks(cls, render) {
    document.querySelectorAll('script.' + cls).forEach((holder) => {
      let out = holder.nextElementSibling;
      if (!out || !out.matches('.kit-out')) { out = el('div', 'kit-out'); holder.after(out); }
      if (!out.offsetParent && out.dataset.done) return; // 看不到的（別張投影片）先不重畫
      out.textContent = '';
      try { render(JSON.parse(holder.textContent), out); out.dataset.done = '1'; } catch (err) { out.appendChild(el('p', 'note warn kit-fail', '這一塊畫不出來：' + err.message)); }
    });
  }

  // 圖表第一次畫出來、而且捲到看得見時才播進場動畫；之後因為視窗大小改變而重畫就不再播。
  const seen = typeof IntersectionObserver === 'function' ? new IntersectionObserver((entries) => { for (const e of entries) if (e.isIntersecting) { e.target.classList.add('go'); seen.unobserve(e.target); } }, { threshold: 0.35 }) : null;
  function animate(fig, out) { if (out.dataset.done) return; fig.classList.add('anim'); if (seen) seen.observe(fig); else fig.classList.add('go'); }

  // 圓餅圖：一組數字各佔多少。labels 是每一塊的名稱，series 只取第一組。
  function pie(data, fig, out) {
    const labels = data.labels, values = data.series[0].values;
    if (values.some((v) => v < 0)) throw new Error('圓餅圖的 values 不能是負數');
    const total = values.reduce((a, b) => a + b, 0);
    if (total <= 0) throw new Error('圓餅圖的 values 加起來要大於 0');
    const row = el('div', 'pie-row'), size = 220, r = 78, c = size / 2, id = 'kpm' + Math.random().toString(36).slice(2, 8);
    const svg = svgEl('svg', { viewBox: `0 0 ${size} ${size}`, width: size, height: size, role: 'img', class: 'pie' });
    const mask = svgEl('mask', { id, maskUnits: 'userSpaceOnUse', x: 0, y: 0, width: size, height: size }); mask.appendChild(svgEl('circle', { cx: c, cy: c, r, fill: 'none', stroke: '#fff', 'stroke-width': 46, pathLength: 100, 'stroke-dasharray': 100, class: 'pie-sweep', transform: `rotate(-90 ${c} ${c})` }));
    svg.appendChild(mask);
    const ring = svgEl('g', { mask: `url(#${id})` });
    let at = 0;
    values.forEach((v, i) => {
      const share = v / total * 100;
      if (share > 0) ring.appendChild(svgEl('circle', { cx: c, cy: c, r, fill: 'none', stroke: 'currentColor', 'stroke-width': 44, pathLength: 100, 'stroke-dasharray': `${Math.max(0, share - 0.6)} ${100 - Math.max(0, share - 0.6)}`, 'stroke-dashoffset': -at, class: 's' + (i % 6), transform: `rotate(-90 ${c} ${c})` }));
      at += share;
    });
    svg.appendChild(ring);
    svg.appendChild(svgEl('text', { x: c, y: c - 2, 'text-anchor': 'middle', class: 'pie-total' }, fmt(total)));
    svg.appendChild(svgEl('text', { x: c, y: c + 17, 'text-anchor': 'middle', class: 'tick' }, data.unit ? `合計（${data.unit}）` : '合計'));
    row.appendChild(svg);
    const list = el('ul', 'pie-list');
    values.forEach((v, i) => {
      const item = el('li', 's' + (i % 6)); item.style.setProperty('--i', i);
      item.append(el('i'), el('span', 'pie-name', String(labels[i])), el('b', '', fmt(v)), el('span', 'pie-share', (v / total * 100).toFixed(v / total >= 0.1 ? 0 : 1) + '%'));
      list.appendChild(item);
    });
    row.appendChild(list); fig.appendChild(row); animate(fig, out);
  }

  // 數據圖表：{type:'bar'|'line'|'pie', title, unit, labels:[…], series:[{name, values:[…]}]}
  function niceMax(v) { if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))), m = v / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p; }
  function chart(data, out) {
    const labels = data.labels, series = data.series;
    if (!Array.isArray(labels) || labels.length === 0 || !Array.isArray(series) || series.length === 0) throw new Error('圖表要有 labels 和 series');
    for (const s of series) {
      if (!Array.isArray(s.values) || s.values.length !== labels.length) throw new Error(`「${s.name || ''}」的 values 要和 labels 一樣多（${labels.length} 個）`);
      if (s.values.some((v) => typeof v !== 'number' || !isFinite(v))) throw new Error('values 只能放數字（單位寫在 unit）');
    }
    const fig = el('figure', 'chart');
    if (data.title) fig.appendChild(el('figcaption', '', data.title + (data.unit ? `（${data.unit}）` : '')));
    out.appendChild(fig);
    if (data.type === 'pie') { pie(data, fig, out); return; }
    const W = Math.max(320, Math.round(fig.clientWidth) || 640), H = 280, L = 56, R = 14, T = 20, B = 34;
    const values = series.flatMap((s) => s.values), top = niceMax(Math.max(...values, 0)), low = Math.min(...values, 0), bottom = low < 0 ? -niceMax(-low) : 0;
    const y = (v) => T + (H - T - B) * (1 - (v - bottom) / (top - bottom));
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img' });
    for (let i = 0; i <= 4; i++) {
      const v = bottom + (top - bottom) * i / 4;
      svg.appendChild(svgEl('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: v === 0 ? 'axis' : 'grid' }));
      svg.appendChild(svgEl('text', { x: L - 8, y: y(v) + 4, 'text-anchor': 'end', class: 'tick' }, fmt(v)));
    }
    if (bottom < 0) svg.appendChild(svgEl('line', { x1: L, x2: W - R, y1: y(0), y2: y(0), class: 'axis' }));
    const band = (W - L - R) / labels.length, every = Math.ceil(labels.length / 14), room = band * every - 6;
    // 標籤放不下時截短：中文字約 12.5px 寬，英數約 7px
    const fit = (text) => { let w = 0, i = 0; for (; i < text.length; i++) { w += text.charCodeAt(i) > 255 ? 12.5 : 7; if (w > room) break; } return i >= text.length ? text : text.slice(0, Math.max(1, i - 1)) + '…'; };
    labels.forEach((label, i) => {
      if (i % every) return;
      const text = String(label), tag = svgEl('text', { x: L + band * (i + 0.5), y: H - 12, 'text-anchor': 'middle', class: 'tick' }, fit(text));
      tag.appendChild(svgEl('title', {}, text)); svg.appendChild(tag);
    });
    const few = labels.length * series.length <= 14;
    series.forEach((s, j) => {
      const group = svgEl('g', { class: 's' + (j % 6) });
      if (data.type === 'line') {
        const points = s.values.map((v, i) => [L + band * (i + 0.5), y(v)]);
        group.appendChild(svgEl('path', { d: 'M' + points.map((p) => p.join(' ')).join('L'), fill: 'none', stroke: 'currentColor', 'stroke-width': 2.2, 'stroke-linejoin': 'round', pathLength: 1, class: 'line' }));
        points.forEach((p, i) => { group.appendChild(svgEl('circle', { cx: p[0], cy: p[1], r: 3.5, fill: 'currentColor', class: 'dot', style: `--i:${i}` })); if (few) group.appendChild(svgEl('text', { x: p[0], y: p[1] - 9, 'text-anchor': 'middle', class: 'value' }, fmt(s.values[i]))); });
      } else {
        const width = band * 0.72 / series.length;
        s.values.forEach((v, i) => {
          const x = L + band * i + band * 0.14 + width * j, y0 = y(0), y1 = y(v);
          group.appendChild(svgEl('rect', { x, y: Math.min(y0, y1), width: Math.max(1, width - 3), height: Math.max(1, Math.abs(y1 - y0)), rx: 2, fill: 'currentColor', class: v < 0 ? 'bar down' : 'bar', style: `--i:${i}` }));
          if (few) group.appendChild(svgEl('text', { x: x + (width - 3) / 2, y: (v < 0 ? Math.max(y0, y1) + 14 : Math.min(y0, y1) - 6), 'text-anchor': 'middle', class: 'value' }, fmt(v)));
        });
      }
      svg.appendChild(group);
    });
    fig.appendChild(svg); animate(fig, out);
    if (series.length > 1) {
      const legend = el('div', 'chart-legend');
      series.forEach((s, j) => { const item = el('span', 's' + (j % 6)); item.append(el('i'), el('span', '', s.name || `第 ${j + 1} 組`)); legend.appendChild(item); });
      fig.appendChild(legend);
    }
  }

  // 位元欄位圖：{name, width:32, fields:[{bits:'7:4', name, desc, access, reset}]}。沒寫到的位元自動標成保留。
  function bits(data, out) {
    const width = Number(data.width) || 32;
    if (!Array.isArray(data.fields)) throw new Error('位元欄位圖要有 fields');
    const fields = data.fields.map((f) => {
      const m = /^\s*(\d+)\s*(?::\s*(\d+))?\s*$/.exec(String(f.bits));
      if (!m) throw new Error(`bits 要寫成 "7:4" 或 "3"：${f.bits}`);
      const a = Number(m[1]), b = m[2] === undefined ? a : Number(m[2]), hi = Math.max(a, b), lo = Math.min(a, b);
      if (hi >= width) throw new Error(`位元 ${hi} 超出寬度 ${width}`);
      return { ...f, hi, lo };
    }).sort((p, q) => q.hi - p.hi);
    const cells = [];
    let next = width - 1;
    for (const f of fields) {
      if (f.hi > next) throw new Error(`欄位 ${f.name} 和別的欄位重疊（位元 ${f.hi}）`);
      if (f.hi < next) cells.push({ hi: next, lo: f.hi + 1, reserved: true, name: '保留' });
      cells.push(f); next = f.lo - 1;
    }
    if (next >= 0) cells.push({ hi: next, lo: 0, reserved: true, name: '保留' });
    const wrap = el('div', 'bits');
    if (data.name) wrap.appendChild(el('div', 'bits-name', data.name));
    const per = width > 16 ? 16 : width;
    for (let rowHi = width - 1; rowHi >= 0; rowHi -= per) {
      const rowLo = Math.max(0, rowHi - per + 1), row = el('div', 'bits-row');
      row.style.gridTemplateColumns = `repeat(${rowHi - rowLo + 1},minmax(0,1fr))`;
      for (const c of cells) {
        const hi = Math.min(c.hi, rowHi), lo = Math.max(c.lo, rowLo);
        if (hi < lo) continue;
        const cell = el('div', 'bit' + (c.reserved ? ' reserved' : ''));
        cell.style.gridColumn = 'span ' + (hi - lo + 1); cell.title = `${c.name}［${c.hi === c.lo ? c.hi : c.hi + ':' + c.lo}］`;
        cell.append(el('span', 'bit-no', hi === lo ? String(hi) : `${hi}…${lo}`), el('b', '', c.name));
        row.appendChild(cell);
      }
      wrap.appendChild(row);
    }
    out.appendChild(wrap);
    const named = fields.filter((f) => f.desc || f.access || f.reset !== undefined);
    if (named.length === 0) return;
    const hasAccess = fields.some((f) => f.access), hasReset = fields.some((f) => f.reset !== undefined);
    const table = el('table'), head = el('tr');
    ['位元', '名稱', ...(hasAccess ? ['存取'] : []), ...(hasReset ? ['預設值'] : []), '說明'].forEach((t) => head.appendChild(el('th', '', t)));
    table.appendChild(el('thead')).appendChild(head);
    const body = table.appendChild(el('tbody'));
    for (const f of fields) {
      const tr = el('tr'); tr.appendChild(el('td', '', f.hi === f.lo ? String(f.hi) : `${f.hi}:${f.lo}`));
      tr.appendChild(el('td')).appendChild(el('code', '', f.name));
      if (hasAccess) tr.appendChild(el('td', '', f.access || '')); if (hasReset) tr.appendChild(el('td', '', f.reset === undefined ? '' : String(f.reset)));
      tr.appendChild(el('td', '', f.desc || '')); body.appendChild(tr);
    }
    out.appendChild(table);
  }

  // 時序圖：{actors:[…], steps:[{from, to, text, style:'dashed'} 或 {note, at}]}
  function sequence(data, out) {
    const actors = data.actors, steps = data.steps;
    if (!Array.isArray(actors) || actors.length < 2 || !Array.isArray(steps)) throw new Error('時序圖要有 actors（至少 2 個）和 steps');
    const index = (name) => { const i = actors.indexOf(name); if (i < 0) throw new Error(`steps 用到 actors 裡沒有的名稱：${name}`); return i; };
    const wrap = el('div', 'seq'); out.appendChild(wrap);
    const W = Math.max(actors.length * 170, Math.round(wrap.clientWidth) || 640), col = W / actors.length, x = (i) => col * (i + 0.5), HEAD = 50, STEP = 48, H = HEAD + steps.length * STEP + 20;
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img' }); svg.innerHTML = ARROW;
    const box = Math.min(col - 20, 190);
    actors.forEach((name, i) => {
      svg.appendChild(svgEl('line', { x1: x(i), x2: x(i), y1: 40, y2: H - 6, class: 'life' }));
      svg.appendChild(svgEl('rect', { x: x(i) - box / 2, y: 4, width: box, height: 36, rx: 8, class: 'actor' }));
      svg.appendChild(svgEl('text', { x: x(i), y: 27, 'text-anchor': 'middle', class: 'actor-name' }, String(name)));
    });
    let n = 0;
    steps.forEach((s, k) => {
      const yy = HEAD + STEP * k + 32;
      if (s.note !== undefined) {
        const i = s.at === undefined ? -1 : index(s.at), w = i < 0 ? W - 40 : Math.min(col * 1.6, 300), cx = i < 0 ? W / 2 : Math.min(Math.max(x(i), w / 2 + 4), W - w / 2 - 4);
        svg.appendChild(svgEl('rect', { x: cx - w / 2, y: yy - 22, width: w, height: 30, rx: 6, class: 'seq-note' }));
        svg.appendChild(svgEl('text', { x: cx, y: yy - 2, 'text-anchor': 'middle', class: 'seq-text' }, String(s.note)));
        return;
      }
      const a = index(s.from), b = index(s.to), text = `${++n}. ${s.text || ''}`, cls = 'msg' + (s.style === 'dashed' ? ' dashed' : '');
      if (a === b) {
        svg.appendChild(svgEl('path', { d: `M${x(a)} ${yy - 12}h30v16h-30`, class: cls, 'marker-end': 'url(#kah)' }));
        svg.appendChild(svgEl('text', { x: x(a) + 38, y: yy, class: 'seq-text' }, text));
      } else {
        svg.appendChild(svgEl('line', { x1: x(a), x2: x(b), y1: yy, y2: yy, class: cls, 'marker-end': 'url(#kah)' }));
        svg.appendChild(svgEl('text', { x: (x(a) + x(b)) / 2, y: yy - 7, 'text-anchor': 'middle', class: 'seq-text' }, text));
      }
    });
    wrap.appendChild(svg);
  }

  // 報告：依小節標題自動產生目錄（放在 <nav class="toc"></nav>）
  function toc() {
    const nav = document.querySelector('nav.toc'); if (!nav || nav.dataset.done) return;
    nav.dataset.done = '1';
    const heads = [...document.querySelectorAll('h2')].filter((h) => !h.closest('.summary, .slide'));
    if (heads.length < 3) { nav.remove(); return; }
    nav.appendChild(el('b', '', '目錄'));
    const list = nav.appendChild(el('ol'));
    heads.forEach((h, i) => { if (!h.id) h.id = 'sec-' + (i + 1); const a = el('a', '', h.textContent); a.href = '#' + h.id; a.target = '_self'; a.addEventListener('click', (event) => { event.preventDefault(); h.scrollIntoView({ behavior: 'smooth' }); }); list.appendChild(el('li')).appendChild(a); });
  }

  // 檢查清單：每一項前面加上可以勾的方塊，上面顯示進度。存成檔案用瀏覽器打開時，勾選狀態會記在那個瀏覽器裡。
  function checklists() {
    const items = [...document.querySelectorAll('.checklist > li')];
    if (items.length === 0 || document.querySelector('.check-bar')) return;
    const key = 'kit-check:' + document.title;
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(key) || '[]'); } catch (err) { saved = []; }
    const bar = el('div', 'check-bar'), meter = el('div', 'check-meter'), fill = meter.appendChild(el('i')), count = el('span'), reset = el('button', '', '全部清除');
    reset.type = 'button'; bar.append(count, meter, reset);
    const boxes = items.map((li, i) => { const box = document.createElement('input'); box.type = 'checkbox'; box.checked = Boolean(saved[i]); box.setAttribute('aria-label', '完成'); li.prepend(box); return box; });
    function update() {
      const done = boxes.filter((b) => b.checked).length;
      boxes.forEach((b, i) => items[i].classList.toggle('done', b.checked));
      count.textContent = `已完成 ${done} / ${boxes.length}`; fill.style.width = (boxes.length ? done / boxes.length * 100 : 0) + '%';
      try { localStorage.setItem(key, JSON.stringify(boxes.map((b) => b.checked))); } catch (err) { /* 檢視視窗裡不能記，存成檔案後才行 */ }
    }
    boxes.forEach((b) => b.addEventListener('change', update));
    reset.addEventListener('click', () => { boxes.forEach((b) => { b.checked = false; }); update(); });
    const first = document.querySelector('.checklist'), lead = document.querySelector('.lead') || document.querySelector('h1');
    (lead || first).after(bar); if (!lead) first.before(bar);
    update();
  }

  // 投影片：一次顯示一張，縮放到剛好塞滿視窗。左右鍵、空白鍵或下面的按鈕換頁；列印時一張一頁。
  let deckState = null;
  function deck() {
    const root = document.querySelector('.deck'); if (!root) return;
    if (!deckState) {
      const slides = [...root.querySelectorAll(':scope > .slide')]; if (slides.length === 0) return;
      document.body.classList.add('has-deck');
      const bar = el('div', 'deck-bar'), prev = el('button', '', '‹ 上一張'), count = el('span'), next = el('button', '', '下一張 ›');
      prev.type = next.type = 'button'; bar.append(prev, count, next); document.body.appendChild(bar);
      deckState = { slides, at: 0, count, prev, next };
      const go = (i) => { deckState.at = Math.min(Math.max(i, 0), slides.length - 1); show(); window.dispatchEvent(new Event('resize')); };
      prev.addEventListener('click', () => go(deckState.at - 1)); next.addEventListener('click', () => go(deckState.at + 1));
      document.addEventListener('keydown', (event) => {
        if (event.target.closest && event.target.closest('input, textarea, summary')) return;
        if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter'].includes(event.key)) { event.preventDefault(); go(deckState.at + 1); }
        else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace'].includes(event.key)) { event.preventDefault(); go(deckState.at - 1); }
        else if (event.key === 'Home') go(0); else if (event.key === 'End') go(slides.length - 1);
      });
      show();
    }
    const k = Math.min(window.innerWidth / 1280, (window.innerHeight - 46) / 720);
    root.style.transform = `scale(${k})`; root.style.left = (window.innerWidth - 1280 * k) / 2 + 'px'; root.style.top = Math.max(0, (window.innerHeight - 46 - 720 * k) / 2) + 'px';
    // 內容太多放不下時把字縮小一點（最多縮到六成）
    const slide = deckState.slides[deckState.at];
    slide.style.fontSize = '';
    for (let size = 95; slide.scrollHeight > slide.clientHeight + 1 && size >= 60; size -= 5) slide.style.fontSize = size + '%';
  }
  function show() {
    const { slides, at, count, prev, next } = deckState;
    slides.forEach((s, i) => s.classList.toggle('is-current', i === at));
    count.textContent = `${at + 1} / ${slides.length}`; prev.disabled = at === 0; next.disabled = at === slides.length - 1;
  }

  let working = false;
  function render() {
    if (working) return; working = true;
    try { deck(); toc(); checklists(); blocks('chart', chart); blocks('bits', bits); blocks('sequence', sequence); } finally { working = false; }
  }
  window.addEventListener('load', render); window.addEventListener('resize', render);
  document.addEventListener('toggle', render, true);
})();
