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
