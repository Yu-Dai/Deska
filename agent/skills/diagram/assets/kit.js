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
      const item = { edge, from, to, ri, rj, tag, width: edge.label ? tag.getBoundingClientRect().width : 0 };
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
    const box = (el) => { const r = el.getBoundingClientRect(); return { l: r.left - base.left, r: r.right - base.left, t: r.top - base.top, b: r.bottom - base.top, cx: (r.left + r.right) / 2 - base.left }; };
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
  function report(diagram, text) { const p = document.createElement('p'); p.className = 'note kit-error'; p.textContent = text; diagram.after(p); }
  let busy = false;
  function adopt() { document.querySelectorAll('.diagram').forEach((d) => { if (d.querySelector('.node')) return; const strays = []; let at = d.previousElementSibling; while (at && at.matches('.layer, .row')) { strays.unshift(at); at = at.previousElementSibling; } at = d.nextElementSibling; const after = []; while (at && (at.matches('.layer, .row') || at.matches('script.edges'))) { if (!at.matches('script')) after.push(at); at = at.nextElementSibling; } d.append(...strays, ...after); }); }
  function all() { if (busy) return; busy = true; adopt(); document.querySelectorAll('.kit-error').forEach((el) => el.remove()); document.querySelectorAll('.diagram').forEach(draw); busy = false; }
  window.addEventListener('load', all); window.addEventListener('resize', all);
  document.addEventListener('toggle', all, true);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(all);
})();
