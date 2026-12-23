// 圖解 skill 的成品檢查：模型寫出 HTML 之後、使用者看到之前，先看圖的結構有沒有會讓畫面亂掉的問題。
// 有問題就寫在 write_file 的結果裡，模型會照著重寫。只查會讓圖看不懂的問題；字太長、少一條線這類不擋。
// 圖的寫法見 skills/diagram/SKILL.md：方塊是 class 含 node 的元素，一列是 diagram 底下的 layer 或 row，
// 連線是 <script type="application/json" class="edges"> 裡的陣列。

const EDGES_BLOCK = /<script[^>]*class="edges"[^>]*>([\s\S]*?)<\/script>/g;
const MAX_FAR_EDGES = 2;
const MAX_LAYER_EDGES = 8;

type Edge = { from?: unknown; to?: unknown; label?: unknown };
type Place = { row: number; col: number };

/** 一張圖（一個 diagram 與它的連線）裡，每個方塊在第幾列、列裡的第幾個。 */
function placeNodes(html: string): { places: Map<string, Place>; nestedRows: boolean; outside: string[] } {
  const places = new Map<string, Place>();
  const outside: string[] = [];
  const stack: string[] = [];
  let diagramDepth = -1; let rowDepth = -1; let row = -1; let col = 0; let nestedRows = false; let rowsInLayer = 0;
  const tags = /<(\/?)(section|div)\b([^>]*)>/g;
  for (let tag = tags.exec(html); tag; tag = tags.exec(html)) {
    if (tag[1]) {
      stack.pop();
      if (stack.length === rowDepth) rowDepth = -1;
      if (stack.length === diagramDepth) diagramDepth = -1;
      continue;
    }
    const classes = (/class="([^"]*)"/.exec(tag[3])?.[1] ?? '').split(/\s+/);
    const id = /id="([^"]*)"/.exec(tag[3])?.[1];
    const isRow = classes.includes('layer') || classes.includes('row');
    if (classes.includes('diagram') && diagramDepth < 0) diagramDepth = stack.length;
    else if (isRow && diagramDepth >= 0 && rowDepth < 0) { rowDepth = stack.length; row++; col = 0; rowsInLayer = 0; }
    else if (isRow && rowDepth >= 0 && ++rowsInLayer > 1) nestedRows = true;
    if (classes.includes('node') && id) {
      if (rowDepth >= 0) places.set(id, { row, col: col++ });
      else outside.push(id);
    }
    stack.push(tag[2]);
  }
  return { places, nestedRows, outside };
}

/** 回傳問題清單（給模型看的句子）。沒有圖或沒有問題就是空陣列。 */
export function checkDiagrams(html: string): string[] {
  const problems: string[] = [];
  let start = 0;
  for (const block of html.matchAll(EDGES_BLOCK)) {
    const part = html.slice(start, block.index);
    start = block.index + block[0].length;
    let edges: Edge[];
    try {
      const parsed = JSON.parse(block[1]) as unknown;
      if (!Array.isArray(parsed)) throw new Error('要是陣列');
      edges = parsed as Edge[];
    } catch (err) {
      problems.push(`連線的 JSON 格式有誤（${(err as Error).message}）。`);
      continue;
    }
    const { places, nestedRows, outside } = placeNodes(part);
    if (outside.length > 0) problems.push(`方塊 ${outside.join('、')} 不在任何一列裡：每個方塊都要放在 <div class="diagram"> 裡的 layer 或 row 裡面。`);
    if (nestedRows) problems.push('有 layer 裡面又放了好幾個 row：一個 layer 就是一列，裡面直接放方塊。流程圖不要用 layer，每一步用一個 row。');
    const far: string[] = [];
    for (const edge of edges) {
      const from = places.get(String(edge.from)); const to = places.get(String(edge.to));
      const missing = [edge.from, edge.to].filter((id) => !places.has(String(id)) && !outside.includes(String(id)));
      if (missing.length > 0) { problems.push(`連線用到不存在的 id：${missing.join('、')}。`); continue; }
      if (!from || !to) continue;
      const near = to.row === from.row + 1 || (to.row === from.row && Math.abs(to.col - from.col) === 1);
      if (!near) far.push(`${String(edge.from)} → ${String(edge.to)}`);
    }
    if (far.length > MAX_FAR_EDGES) problems.push(`有 ${far.length} 條線不是連到下一列或同一列相鄰的方塊（最多 ${MAX_FAR_EDGES} 條）：${far.join('、')}。調整方塊所在的列，或把多的關係改寫進圖下面的表格。`);
    if (/class="[^"]*\blayer\b/.test(part) && edges.length > MAX_LAYER_EDGES) problems.push(`分層架構圖的線太多（${edges.length} 條，最多 ${MAX_LAYER_EDGES} 條）：只留最重要的，其餘寫進「誰用誰」表格。`);
  }
  return [...new Set(problems)];
}

// ---- 其他積木：資料寫成 JSON 的區塊（圖表、位元欄位圖、時序圖），以及投影片的字數 ----
const DATA_BLOCK = /<script[^>]*class="(chart|bits|sequence)"[^>]*>([\s\S]*?)<\/script>/g;
const SLIDE = /<section[^>]*class="[^"]*\bslide\b[^"]*"[^>]*>([\s\S]*?)<\/section>/g;
const MAX_SLIDE_ITEMS = 7;
const MAX_SLIDE_CHARS = 330;

function checkChart(data: Record<string, unknown>): string | null {
  const labels = data.labels; const series = data.series;
  if (!Array.isArray(labels) || labels.length === 0 || !Array.isArray(series) || series.length === 0) return '圖表要有 labels 和 series';
  for (const item of series as { name?: unknown; values?: unknown }[]) {
    if (!Array.isArray(item.values) || item.values.length !== labels.length) return `「${String(item.name ?? '')}」的 values 要和 labels 一樣多（${labels.length} 個）`;
    if (item.values.some((v) => typeof v !== 'number' || !Number.isFinite(v))) return 'values 只能放數字，不要加引號或單位（單位寫在 unit）';
  }
  return null;
}

function checkBits(data: Record<string, unknown>): string | null {
  const width = Number(data.width) || 32;
  if (!Array.isArray(data.fields)) return '位元欄位圖要有 fields';
  const used = new Set<number>();
  for (const field of data.fields as { bits?: unknown; name?: unknown }[]) {
    const m = /^\s*(\d+)\s*(?::\s*(\d+))?\s*$/.exec(String(field.bits));
    if (!m) return `bits 要寫成 "7:4" 或 "3"，現在是 ${JSON.stringify(field.bits)}`;
    const a = Number(m[1]); const b = m[2] === undefined ? a : Number(m[2]);
    for (let bit = Math.min(a, b); bit <= Math.max(a, b); bit++) {
      if (bit >= width) return `欄位 ${String(field.name)} 的位元 ${bit} 超出寬度 ${width}（width 寫對了嗎）`;
      if (used.has(bit)) return `位元 ${bit} 被兩個欄位用到（${String(field.name)}）`;
      used.add(bit);
    }
  }
  return null;
}

function checkSequence(data: Record<string, unknown>): string | null {
  const actors = data.actors; const steps = data.steps;
  if (!Array.isArray(actors) || actors.length < 2 || !Array.isArray(steps)) return '時序圖要有 actors（至少 2 個）和 steps';
  for (const step of steps as { from?: unknown; to?: unknown; at?: unknown; note?: unknown }[]) {
    const names = step.note !== undefined ? (step.at === undefined ? [] : [step.at]) : [step.from, step.to];
    const unknown = names.find((name) => !actors.includes(name));
    if (unknown !== undefined) return `steps 用到 actors 裡沒有的名稱「${String(unknown)}」（要一字不差）`;
  }
  return null;
}

const DATA_CHECKS = { chart: checkChart, bits: checkBits, sequence: checkSequence };
const DATA_NAMES = { chart: '數據圖表', bits: '位元欄位圖', sequence: '時序圖' };

/** 整頁的檢查：圖的連線，加上其他會讓畫面壞掉或看不清楚的問題。回傳給模型看的句子。 */
export function checkPage(html: string): string[] {
  const problems = checkDiagrams(html);
  for (const block of html.matchAll(DATA_BLOCK)) {
    const kind = block[1] as keyof typeof DATA_CHECKS;
    let problem: string | null;
    try {
      const parsed = JSON.parse(block[2]) as unknown;
      problem = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? DATA_CHECKS[kind](parsed as Record<string, unknown>) : '要是一個 JSON 物件';
    } catch (err) {
      problem = `JSON 格式有誤（${(err as Error).message}）`;
    }
    if (problem) problems.push(`${DATA_NAMES[kind]}畫不出來：${problem}。`);
  }
  let index = 0;
  for (const slide of html.matchAll(SLIDE)) {
    index++;
    const items = (slide[1].match(/<li\b/g) ?? []).length;
    const text = slide[1].replace(/<script[\s\S]*?<\/script>/g, '').replace(/<[^>]+>/g, '').replace(/\s+/g, '');
    if (items > MAX_SLIDE_ITEMS) problems.push(`第 ${index} 張投影片有 ${items} 點，太多了（一張最多 5 點）：拆成兩張，或只留最重要的。`);
    else if (text.length > MAX_SLIDE_CHARS) problems.push(`第 ${index} 張投影片字太多（${text.length} 字）：一張只講一件事，拆成兩張或刪掉細節。`);
  }
  if (/href="[^"]*kit\.css"/.test(html) && !/src="[^"]*kit\.js"/.test(html)) problems.push('最後一行少了載入 kit.js 的 <script>：沒有它，圖、圖表、投影片都不會出現。');
  return [...new Set(problems)];
}
