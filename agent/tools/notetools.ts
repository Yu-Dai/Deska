// 筆記助理的工具：查筆記、提出修改。
// 模型看得到整個筆記資料夾的 notes/，但改不到：所有修改都只記在這場對話自己的暫存檔（workspace/changes.json），
// 使用者在筆記本看過前後對照、按了確定，才由殼層寫進筆記（見 shell/deska/notes/assistant.py）。
// 模型之後讀到的是「套用這些修改之後」的樣子，所以可以接著改自己改過的頁面。
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { z } from '#deps';
import { defineTool } from '../src/core/tools/registry.ts';
import type { AgentTool, ToolContext } from '../src/core/tools/registry.ts';

export const CHANGES_FILE = 'changes.json';
// 超過這個長度的頁面不讓模型整頁重寫（小模型重寫長文會漏字），只能一段一段改。
export const REWRITE_LIMIT_CHARS = 6000;
const READ_LIMIT_CHARS = 24_000;
const MAX_HITS = 30;
const SNIPPET_CHARS = 280;
const NAME_MAX_CHARS = 80;
const LOST_MIN_CHARS = 2;
const LOST_SHOWN = 8;
const IMAGE_MD = /!\[([^\]\n]*)\]\(<?[^)\s>]*assets\/([\w.-]+)>?(?:\s+"([^"\n]*)")?\)/g;
const IMAGE_MARK = /\[圖片: ?([\w.-]+)\]/g;
const FRONT = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/;
const NUMBERED_STEM = / \(\d+\)$/;
const PENDING = '這項修改還沒生效：使用者在筆記本看過前後對照、按確定之後才會寫入。';

export type StagedPage = {
  base: string | null;      // 原本的檔案（notes/<分類>/<主題>.md）；新增的頁面是 null
  baseMd: string;           // 第一次動它時的內容：確定時用來發現「這段期間使用者自己改過」
  category: string;
  title: string;
  md: string;
  deleted: boolean;
};
export type Changes = { pages: Record<string, StagedPage> };
type Page = { key: string; base: string | null; category: string; title: string; md: string; summary: string; updated: string; changed: boolean };

/** 和殼層 store.safe_name 相同：標題變成可以當檔名的字串。 */
export function safeName(text: string): string {
  const name = text.replace(/[\\/:*?"<>|\r\n\t]/g, ' ').replace(/\s+/g, ' ').replace(/^[. ]+|[. ]+$/g, '').slice(0, NAME_MAX_CHARS);
  return name || '未命名';
}

function parseNote(raw: string): { meta: Record<string, string>; md: string } {
  const text = raw.replace(/^\ufeff/, '');
  const meta: Record<string, string> = {};
  const front = FRONT.exec(text);
  if (!front) return { meta, md: text.replace(/\r\n/g, '\n').trim() };
  for (const row of front[1].split(/\r?\n/)) {
    const found = /^([A-Za-z_][\w-]*):[ \t]*(.*)$/.exec(row);
    if (found) meta[found[1]] = found[2].trim().replace(/^"([^"]*)"$/, '$1');
  }
  return { meta, md: text.slice(front[0].length).replace(/\r\n/g, '\n').trim() };
}

function diskPages(notesDir: string): Page[] {
  const root = join(notesDir, 'notes');
  if (!existsSync(root)) return [];
  const pages: Page[] = [];
  for (const category of readdirSync(root, { withFileTypes: true })) {
    if (!category.isDirectory() || category.name.startsWith('.')) continue;
    for (const file of readdirSync(join(root, category.name))) {
      if (!file.endsWith('.md')) continue;
      const path = join(root, category.name, file);
      const { meta, md } = parseNote(readFileSync(path, 'utf8'));
      const stem = file.slice(0, -3);
      const title = meta.title && safeName(meta.title) === stem.replace(NUMBERED_STEM, '') ? meta.title : stem;
      const rel = `notes/${category.name}/${file}`;
      pages.push({ key: rel, base: rel, category: category.name, title, md, summary: meta.summary ?? '',
        updated: meta.updated || statSync(path).mtime.toISOString().slice(0, 10), changed: false });
    }
  }
  return pages;
}

export function loadChanges(workspaceDir: string): Changes {
  const file = join(workspaceDir, CHANGES_FILE);
  if (!existsSync(file)) return { pages: {} };
  return JSON.parse(readFileSync(file, 'utf8')) as Changes;
}

function saveChanges(workspaceDir: string, changes: Changes): void {
  mkdirSync(workspaceDir, { recursive: true });
  writeFileSync(join(workspaceDir, CHANGES_FILE), JSON.stringify(changes, null, 1));
}

/** 套用暫存的修改之後，筆記看起來的樣子。 */
function view(notesDir: string, changes: Changes): Page[] {
  const pages = diskPages(notesDir).filter((page) => !changes.pages[page.key]);
  for (const [key, staged] of Object.entries(changes.pages)) {
    if (staged.deleted) continue;
    pages.push({ key, base: staged.base, category: staged.category, title: staged.title, md: staged.md, summary: '', updated: '', changed: true });
  }
  return pages.sort((a, b) => `${a.category}/${a.title}`.localeCompare(`${b.category}/${b.title}`, 'zh-Hant'));
}

const nameOf = (page: { category: string; title: string }) => `${page.category}/${page.title}`;
const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** 把模型寫的頁面名稱拆成分類與主題。可以寫「分類/主題」，也可以只寫主題。 */
function splitName(name: string): { category: string; title: string } {
  const clean = name.trim().replace(/\\/g, '/').replace(/^notes\//, '').replace(/\.md$/i, '');
  const cut = clean.indexOf('/');
  return cut < 0 ? { category: '', title: clean } : { category: clean.slice(0, cut).trim(), title: clean.slice(cut + 1).trim() };
}

function find(pages: Page[], name: string): Page | string {
  const { category, title } = splitName(name);
  if (!title) return '請填頁面名稱，寫成「主題/頁面」，例如 IT/VPN。';
  const byTitle = pages.filter((page) => same(page.title, title));
  const exact = byTitle.filter((page) => !category || same(page.category, category));
  if (exact.length === 1) return exact[0];
  if (exact.length > 1) return `有好幾頁都叫「${title}」：${exact.map(nameOf).join('、')}。請寫出完整的「主題/頁面」。`;
  if (byTitle.length === 1 && category) return `「${category}」裡沒有「${title}」這一頁，但有 ${nameOf(byTitle[0])}。請確認要的是不是那一頁。`;
  const near = pages.filter((page) => page.title.toLowerCase().includes(title.toLowerCase()) || title.toLowerCase().includes(page.title.toLowerCase()));
  return `找不到「${name.trim()}」這一頁。${near.length ? `名稱接近的有：${near.slice(0, 8).map(nameOf).join('、')}。` : '用 list_notes 看有哪些頁面。'}`;
}

// ---- 圖片：給模型看的是一行記號（照抄記號比照抄一長串路徑不容易錯），寫回來時換回原本的寫法 ----

const toMarks = (md: string) => md.replace(IMAGE_MD, (_all, _alt, file) => `[圖片: ${file}]`);

function imageSources(notesDir: string, changes: Changes): Map<string, string> {
  const found = new Map<string, string>();
  const scan = (md: string) => { for (const match of md.matchAll(IMAGE_MD)) if (!found.has(match[2])) found.set(match[2], match[0]); };
  for (const page of diskPages(notesDir)) scan(page.md);
  for (const staged of Object.values(changes.pages)) { scan(staged.baseMd); scan(staged.md); }
  return found;
}

function fromMarks(text: string, notesDir: string, changes: Changes): string {
  const sources = imageSources(notesDir, changes);
  return text.replace(IMAGE_MARK, (_all, file: string) => {
    const known = sources.get(file);
    if (known) return known;
    if (existsSync(join(notesDir, 'assets', file))) return `![](../../assets/${file})`;
    throw new Error(`沒有 ${file} 這張圖片。圖片的記號要照原本的樣子抄，不能自己編檔名。`);
  });
}

const images = (md: string) => [...md.matchAll(IMAGE_MD)].map((match) => match[2]);

// ---- 章節 ----

type Section = { heading: string; level: number; start: number; end: number };

/** 依標題切出各節（行號範圍，含標題那一行；end 不含）。程式碼區塊裡的 # 不算標題。 */
function sections(lines: string[]): Section[] {
  const found: Section[] = [];
  let fenced = false;
  lines.forEach((line, index) => {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
    const heading = fenced ? null : /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
    if (heading) found.push({ heading: heading[2].trim(), level: heading[1].length, start: index, end: lines.length });
  });
  found.forEach((section, index) => {
    const next = found.slice(index + 1).find((other) => other.level <= section.level);
    if (next) section.end = next.start;
  });
  return found;
}

function findSection(md: string, heading: string): { lines: string[]; section: Section } | string {
  const lines = md.split('\n');
  const all = sections(lines);
  const wanted = heading.replace(/^#+\s*/, '').trim();
  const hits = all.filter((section) => same(section.heading, wanted));
  if (hits.length === 1) return { lines, section: hits[0] };
  if (hits.length > 1) return `這一頁有 ${hits.length} 個章節都叫「${wanted}」，沒辦法分辨。改用 edit_note 指出要改的那段文字。`;
  return `這一頁沒有「${wanted}」這個章節。${all.length ? `有的章節：${all.map((section) => section.heading).join('、')}。` : '這一頁沒有任何章節標題。'}`;
}

// ---- 暫存修改 ----

function stage(changes: Changes, page: Page, next: Partial<Pick<StagedPage, 'category' | 'title' | 'md' | 'deleted'>>): void {
  const current = changes.pages[page.key];
  const staged: StagedPage = current ?? { base: page.base, baseMd: page.md, category: page.category, title: page.title, md: page.md, deleted: false };
  Object.assign(staged, next);
  // 新增的頁面又被刪掉，或改回原樣：等於沒有這項修改
  const untouched = staged.base !== null && !staged.deleted && staged.md === staged.baseMd && page.base !== null
    && same(nameOf(staged), nameOf(splitName(staged.base))) ;
  if ((staged.base === null && staged.deleted) || untouched) delete changes.pages[page.key];
  else changes.pages[page.key] = staged;
}

/** 目前還沒出現在任何頁面的圖片（原本在被修改或刪除的頁面裡）。 */
function droppedImages(notesDir: string, changes: Changes): string[] {
  const before = new Set(Object.values(changes.pages).flatMap((staged) => images(staged.baseMd)));
  const after = new Set(view(notesDir, changes).flatMap((page) => images(page.md)));
  return [...before].filter((file) => !after.has(file));
}

/** 比對用：一行內容去掉 Markdown 記號與空白。標題、表格分隔線、程式碼圍欄、太短的行不比（回傳空字串）。 */
export function plainLine(line: string): string {
  if (/^\s*(#{1,6}\s|```|~~~)/.test(line) || /^\s*\|?[\s:|-]+\|?\s*$/.test(line)) return '';
  const text = line.replace(IMAGE_MD, ' ').replace(/^\s*(>+|[-*+]|\d+[.)])\s+/, '').replace(/[*_`~|\\\s]/g, '').toLowerCase();
  return text.length >= LOST_MIN_CHARS ? text : '';
}

/** 原本有、現在不在任何頁面的內容（一行一筆，照原文）。搬到別頁的不算；被刪掉、或搬的時候改了字的才算。 */
export function lostLines(notesDir: string, changes: Changes): { page: string; line: string }[] {
  const kept = new Set(view(notesDir, changes).flatMap((item) => item.md.split('\n').map(plainLine)));
  const lost: { page: string; line: string }[] = [];
  for (const staged of Object.values(changes.pages)) {
    if (!staged.base) continue;
    const from = nameOf(splitName(staged.base));
    for (const line of staged.baseMd.split('\n')) {
      const plain = plainLine(line);
      if (plain && !kept.has(plain)) { lost.push({ page: from, line: line.trim() }); kept.add(plain); }
    }
  }
  return lost;
}

/** 這場對話到目前為止實際做了哪些修改。模型的說明常常和實際做的對不上，所以每次都列給它看。 */
function summary(changes: Changes): string {
  const rows = Object.values(changes.pages).map((staged) => {
    const from = staged.base ? nameOf(splitName(staged.base)) : '';
    if (staged.deleted) return `${from}（刪除整頁）`;
    if (!staged.base) return `${nameOf(staged)}（新增，${staged.md.length} 字）`;
    const moved = same(from, nameOf(staged)) ? '' : `改名成 ${nameOf(staged)}，`;
    const delta = staged.md.length - staged.baseMd.length;
    return `${from}（${moved}${delta === 0 ? (staged.md === staged.baseMd ? '內容沒變' : '字數不變') : `${delta > 0 ? '多' : '少'}了 ${Math.abs(delta)} 字`}）`;
  });
  return rows.length ? `\n到目前為止實際的修改只有：${rows.join('、')}。沒列在這裡的頁面都還沒動。` : '\n目前沒有任何修改。';
}

function done(message: string, notesDir: string, changes: Changes): string {
  const dropped = droppedImages(notesDir, changes);
  const lost = lostLines(notesDir, changes);
  const notes: string[] = [];
  if (dropped.length) notes.push(`這些圖片原本在筆記裡，現在不在任何頁面：${dropped.map((file) => `[圖片: ${file}]`).join(' ')}。把記號放回它該在的位置。`);
  if (lost.length) {
    const shown = lost.slice(0, LOST_SHOWN).map((item) => `- （原本在 ${item.page}）${item.line.slice(0, 160)}`).join('\n');
    notes.push(`下面這些原本的內容現在不在任何頁面（被拿掉了，或搬的時候字被改了）${lost.length > LOST_SHOWN ? `，共 ${lost.length} 行，只列前 ${LOST_SHOWN} 行` : ''}：\n${shown}\n使用者沒有要你刪掉或改寫的話，照原文放回原處，或加到它該去的頁面。`);
  }
  return `${message}${PENDING}${notes.length ? `\n注意：${notes.join('\n')}` : ''}${summary(changes)}`;
}

const tidy = (text: string) => text.replace(/\r\n/g, '\n').replace(/[ \t]+$/gm, '').replace(/\n{3,}/g, '\n\n').trim();

export function createNoteTools(options: { notesDir: string }): AgentTool[] {
  const { notesDir } = options;
  const open = (ctx: ToolContext) => { const changes = loadChanges(ctx.workspaceDir); return { changes, pages: view(notesDir, changes) }; };
  const page = z.string().describe('頁面名稱，寫成「主題/頁面」，例如 IT/VPN');

  const listNotes = defineTool({
    name: 'list_notes',
    description: '列出筆記本裡所有的頁面：主題、頁面名稱、字數、章節標題。要找某個內容在哪幾頁時用 search_notes 比較快。',
    risk: 'read',
    concurrent: true,
    inputSchema: z.object({}),
    async execute(_input: Record<string, never>, ctx) {
      const { pages } = open(ctx);
      if (pages.length === 0) return '筆記本裡還沒有任何頁面。';
      return pages.map((item) => {
        const heads = sections(item.md.split('\n')).filter((section) => section.level <= 3).map((section) => section.heading);
        const parts = [`${item.md.length} 字`, item.updated && `更新 ${item.updated}`, item.changed && '有還沒確定的修改'].filter(Boolean).join('，');
        return `- ${nameOf(item)}（${parts}）${item.summary ? `：${item.summary}` : ''}${heads.length ? `\n  章節：${heads.slice(0, 20).join('、')}` : ''}`;
      }).join('\n');
    },
  });

  const searchNotes = defineTool({
    name: 'search_notes',
    description: '在所有頁面裡找關鍵字，回傳哪一頁、哪個章節的哪一段提到。query 可以用空白隔開好幾個詞，只要提到其中一個就會列出，提到越多個的排越前面。同一個東西可能有不同寫法（中英文、縮寫），多試幾個詞。',
    risk: 'read',
    concurrent: true,
    inputSchema: z.object({ query: z.string().describe('要找的關鍵字，可以用空白隔開好幾個') }),
    async execute(input: { query: string }, ctx) {
      const words = [...new Set(input.query.toLowerCase().split(/\s+/).filter(Boolean))];
      if (words.length === 0) return '請填要找的關鍵字。';
      const hits: { score: number; text: string }[] = [];
      for (const item of open(ctx).pages) {
        const lines = item.md.split('\n');
        const heads = sections(lines);
        const titleHit = words.filter((word) => nameOf(item).toLowerCase().includes(word)).length;
        if (titleHit) hits.push({ score: titleHit + 0.5, text: `- ${nameOf(item)}：頁面名稱裡有這個詞（整頁 ${item.md.length} 字）` });
        let start = 0;
        for (let index = 0; index <= lines.length; index += 1) {
          if (index < lines.length && lines[index].trim() !== '') continue;
          const block = lines.slice(start, index).join('\n').trim();
          const at = start;
          start = index + 1;
          if (!block) continue;
          const score = words.filter((word) => block.toLowerCase().includes(word)).length;
          if (!score) continue;
          const head = heads.filter((section) => section.start <= at && at < section.end).pop();
          const snippet = toMarks(block).replace(/\s+/g, ' ');
          hits.push({ score, text: `- ${nameOf(item)}${head ? ` › ${head.heading}` : ''}：${snippet.slice(0, SNIPPET_CHARS)}${snippet.length > SNIPPET_CHARS ? '…' : ''}` });
        }
      }
      if (hits.length === 0) return `沒有任何頁面提到「${input.query.trim()}」。換別的寫法再找一次（中英文、縮寫、相近的說法）。`;
      hits.sort((a, b) => b.score - a.score);
      const more = hits.length > MAX_HITS ? `\n（還有 ${hits.length - MAX_HITS} 段沒列出，把關鍵字寫得更明確再找一次）` : '';
      return `找到 ${hits.length} 段：\n${hits.slice(0, MAX_HITS).map((hit) => hit.text).join('\n')}${more}\n\n這裡只是片段。要搬移或修改之前，先用 read_note 讀那一頁的全文。`;
    },
  });

  const readNote = defineTool({
    name: 'read_note',
    description: '讀一頁的全文（Markdown）。很長的頁面可以用 section 只讀某一個章節。圖片會顯示成 [圖片: 檔名] 這樣的記號。',
    risk: 'read',
    concurrent: true,
    inputSchema: z.object({ page, section: z.string().optional().describe('只讀這個章節（填章節標題）。不填就讀整頁') }),
    async execute(input: { page: string; section?: string }, ctx) {
      const found = find(open(ctx).pages, input.page);
      if (typeof found === 'string') return found;
      let md = found.md;
      let label = `${nameOf(found)}（整頁 ${found.md.length} 字${found.changed ? '，包含還沒確定的修改' : ''}）`;
      if (input.section?.trim()) {
        const part = findSection(found.md, input.section);
        if (typeof part === 'string') return part;
        md = part.lines.slice(part.section.start, part.section.end).join('\n').trim();
        label = `${nameOf(found)} › ${part.section.heading}`;
      }
      const text = toMarks(md);
      if (text.length <= READ_LIMIT_CHARS) return `# ${label}\n\n${text || '（這一頁是空的）'}`;
      const heads = sections(found.md.split('\n')).map((section) => section.heading);
      return `# ${label}\n\n${text.slice(0, READ_LIMIT_CHARS)}\n\n（太長，只顯示前 ${READ_LIMIT_CHARS} 字。用 section 分別讀各章節：${heads.join('、')}）`;
    },
  });

  const writeNote = defineTool({
    name: 'write_note',
    description: `新增一頁，或把一頁短的頁面整頁改寫。content 是整頁的內文（Markdown，不用寫頁面標題）。超過 ${REWRITE_LIMIT_CHARS} 字的頁面不能整頁改寫，要用 append_note、replace_section 或 edit_note 改其中一部分。`,
    risk: 'write',
    inputSchema: z.object({ page, content: z.string().describe('整頁的內文（Markdown）') }),
    async execute(input: { page: string; content: string }, ctx) {
      const { changes, pages } = open(ctx);
      const md = tidy(fromMarks(input.content, notesDir, changes));
      if (!md) return '內容是空的。要刪除整頁用 delete_note。';
      const { category, title } = splitName(input.page);
      const existing = pages.find((item) => same(item.title, title) && (!category || same(item.category, category)));
      if (existing) {
        if (existing.md.length > REWRITE_LIMIT_CHARS) {
          return `${nameOf(existing)} 有 ${existing.md.length} 字，太長了不能整頁改寫（容易漏掉內容）。加內容用 append_note，改某個章節用 replace_section，改某一段用 edit_note。`;
        }
        stage(changes, existing, { md });
        saveChanges(ctx.workspaceDir, changes);
        return done(`已改寫 ${nameOf(existing)}（${existing.md.length} 字 → ${md.length} 字）。`, notesDir, changes);
      }
      if (!category || !title) return '新增頁面要寫出主題與頁面名稱，例如 IT/VPN。現有的主題可以用 list_notes 看。';
      const fresh: Page = { key: `new:${safeName(category)}/${safeName(title)}`, base: null, category: safeName(category), title: title.trim(), md: '', summary: '', updated: '', changed: true };
      stage(changes, fresh, { md });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已新增 ${nameOf(fresh)}（${md.length} 字）。`, notesDir, changes);
    },
  });

  const appendNote = defineTool({
    name: 'append_note',
    description: '在一頁裡加新的內容，原本的內容不動。填 section 就加在那個章節的最後面；不填就加在整頁最後面。要把別頁的整個章節搬過來，用 move_section（不用重打內容）。',
    risk: 'write',
    inputSchema: z.object({ page, content: z.string().describe('要加進去的內容（Markdown）'), section: z.string().optional().describe('加在這個章節的最後面（填章節標題）。不填就加在整頁最後') }),
    async execute(input: { page: string; content: string; section?: string }, ctx) {
      const { changes, pages } = open(ctx);
      const found = find(pages, input.page);
      if (typeof found === 'string') return found;
      const added = tidy(fromMarks(input.content, notesDir, changes));
      if (!added) return '內容是空的。';
      const have = new Set(found.md.split('\n').map(plainLine));
      const fresh = added.split('\n').map(plainLine).filter(Boolean);
      if (fresh.length > 0 && fresh.every((line) => have.has(line))) return `這些內容 ${nameOf(found)} 已經有了，不用再加一次。${summary(changes)}`;
      let md: string;
      if (input.section?.trim()) {
        const part = findSection(found.md, input.section);
        if (typeof part === 'string') return part;
        const before = part.lines.slice(0, part.section.end).join('\n').trimEnd();
        const after = part.lines.slice(part.section.end).join('\n').trimStart();
        md = `${before}\n\n${added}${after ? `\n\n${after}` : ''}`;
      } else {
        md = found.md ? `${found.md.trimEnd()}\n\n${added}` : added;
      }
      stage(changes, found, { md: tidy(md) });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已在 ${nameOf(found)}${input.section?.trim() ? `「${input.section.trim()}」` : ''}加入 ${added.length} 字。`, notesDir, changes);
    },
  });

  const replaceSection = defineTool({
    name: 'replace_section',
    description: '把一頁裡的某個章節（標題與它底下的內容，含更小的子章節）整個換成新的內容。content 要包含章節標題那一行。content 留空就是把整個章節拿掉（使用者要刪掉這個章節時用；要搬到別頁用 move_section，它會自己從原本那一頁拿掉）。',
    risk: 'write',
    inputSchema: z.object({ page, section: z.string().describe('章節標題'), content: z.string().describe('新的章節內容，包含標題那一行。留空表示拿掉整個章節') }),
    async execute(input: { page: string; section: string; content: string }, ctx) {
      const { changes, pages } = open(ctx);
      const found = find(pages, input.page);
      if (typeof found === 'string') return found;
      const part = findSection(found.md, input.section);
      if (typeof part === 'string') return part;
      const fresh = tidy(fromMarks(input.content, notesDir, changes));
      const before = part.lines.slice(0, part.section.start).join('\n').trimEnd();
      const after = part.lines.slice(part.section.end).join('\n').trimStart();
      const old = part.lines.slice(part.section.start, part.section.end).join('\n').trim();
      stage(changes, found, { md: tidy([before, fresh, after].filter(Boolean).join('\n\n')) });
      saveChanges(ctx.workspaceDir, changes);
      const what = fresh ? `換成新的內容（${old.length} 字 → ${fresh.length} 字）` : `拿掉（${old.length} 字）`;
      return done(`已把 ${nameOf(found)} 的「${part.section.heading}」${what}。`, notesDir, changes);
    },
  });

  const moveSection = defineTool({
    name: 'move_section',
    description: '把一頁裡的某個章節（標題與它底下的內容）原封不動搬到另一頁，原本那一頁的這個章節會拿掉。內容由程式照原文搬，不用你重打，不會漏字。把別頁的內容整理到同一頁時優先用這個。to_section 填了就接在目標頁那個章節的最後面（變成它的子章節）；不填就加在目標頁最後。new_heading 可以順便幫搬過去的章節改標題。',
    risk: 'write',
    inputSchema: z.object({
      page: z.string().describe('內容原本在哪一頁（主題/頁面）'),
      section: z.string().describe('要搬的章節標題'),
      to_page: z.string().describe('搬到哪一頁（主題/頁面）。還沒有這一頁的話會自動新增'),
      to_section: z.string().optional().describe('接在目標頁的這個章節最後面。不填就加在整頁最後'),
      new_heading: z.string().optional().describe('搬過去之後的章節標題。不填就用原本的'),
    }),
    async execute(input: { page: string; section: string; to_page: string; to_section?: string; new_heading?: string }, ctx) {
      const { changes, pages } = open(ctx);
      const from = find(pages, input.page);
      if (typeof from === 'string') return from;
      let to = find(pages, input.to_page);
      if (typeof to === 'string') {
        // 目標頁還不存在，而且名稱寫得完整：直接新增這一頁
        const wanted = splitName(input.to_page);
        if (!wanted.category || !wanted.title || pages.some((item) => same(item.title, wanted.title))) return to;
        to = { key: `new:${safeName(wanted.category)}/${safeName(wanted.title)}`, base: null, category: safeName(wanted.category), title: wanted.title, md: '', summary: '', updated: '', changed: true };
      }
      if (from.key === to.key) return '來源和目標是同一頁。要在同一頁裡調整，用 replace_section 或 edit_note。';
      const part = findSection(from.md, input.section);
      if (typeof part === 'string') return part;
      const moved = part.lines.slice(part.section.start, part.section.end);
      const rest = tidy([part.lines.slice(0, part.section.start).join('\n').trimEnd(), part.lines.slice(part.section.end).join('\n').trimStart()].filter(Boolean).join('\n\n'));
      const emptied = rest ? '' : `${nameOf(from)} 搬完之後是空的，不需要這一頁的話用 delete_note 刪掉。`;
      // 目標頁已經有一模一樣的內容（例如先前自己重打過一次）：不重複加，只把原本那一頁的拿掉
      const have = new Set(to.md.split('\n').map(plainLine));
      const content = moved.map(plainLine).filter(Boolean);
      if (content.length > 0 && content.every((line) => have.has(line))) {
        stage(changes, from, { md: rest });
        saveChanges(ctx.workspaceDir, changes);
        return done(`${nameOf(to)} 已經有這些內容了，沒有重複加；已把 ${nameOf(from)} 的「${part.section.heading}」拿掉。${emptied}`, notesDir, changes);
      }
      let depth = part.section.level;
      let targetMd = to.md;
      let where = '最後面';
      let insertAt: { lines: string[]; end: number } | null = null;
      if (input.to_section?.trim()) {
        const target = findSection(to.md, input.to_section);
        if (typeof target === 'string') return `目標頁 ${nameOf(to)}：${target}`;
        depth = Math.min(6, target.section.level + 1);
        insertAt = { lines: target.lines, end: target.section.end };
        where = `「${target.section.heading}」底下`;
      } else {
        // 加在整頁最後：和目標頁最上層的章節同一層
        const tops = sections(to.md.split('\n')).map((section) => section.level);
        depth = tops.length ? Math.min(...tops) : 2;
      }
      // 標題層級跟著目標位置調整，子章節保持相對的層級
      const shift = depth - part.section.level;
      let fenced = false;
      const body = moved.map((line, index) => {
        if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
        const heading = fenced ? null : /^(#{1,6})(\s+.*)$/.exec(line);
        if (!heading) return line;
        const level = Math.max(1, Math.min(6, heading[1].length + shift));
        return '#'.repeat(level) + (index === 0 && input.new_heading?.trim() ? ` ${input.new_heading.replace(/^#+\s*/, '').trim()}` : heading[2]);
      }).join('\n').trim();
      if (insertAt) {
        const before = insertAt.lines.slice(0, insertAt.end).join('\n').trimEnd();
        const after = insertAt.lines.slice(insertAt.end).join('\n').trimStart();
        targetMd = `${before}\n\n${body}${after ? `\n\n${after}` : ''}`;
      } else {
        targetMd = to.md ? `${to.md.trimEnd()}\n\n${body}` : body;
      }
      stage(changes, to, { md: tidy(targetMd) });
      stage(changes, from, { md: rest });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已把 ${nameOf(from)} 的「${part.section.heading}」（${body.length} 字）搬到 ${nameOf(to)} 的${where}。${emptied}`, notesDir, changes);
    },
  });

  const editNote = defineTool({
    name: 'edit_note',
    description: '把一頁裡的一段文字換成別的。old_text 要從 read_note 的結果照抄（一字不差），而且在那一頁只出現一次；太短會對到好幾處，多抄幾個字。new_text 留空就是把那段拿掉。',
    risk: 'write',
    inputSchema: z.object({ page, old_text: z.string().describe('原本的文字，照抄'), new_text: z.string().describe('換成的文字。留空表示拿掉') }),
    async execute(input: { page: string; old_text: string; new_text: string }, ctx) {
      const { changes, pages } = open(ctx);
      const found = find(pages, input.page);
      if (typeof found === 'string') return found;
      const source = toMarks(found.md);
      const old = input.old_text.replace(/\r\n/g, '\n').trim();
      if (!old) return 'old_text 是空的。要加內容用 append_note。';
      const count = source.split(old).length - 1;
      if (count === 0) return `在 ${nameOf(found)} 找不到這段文字。old_text 要和頁面上的文字完全一樣（標點、空白、換行都要一樣）。先用 read_note 再讀一次，照抄要改的那段。`;
      if (count > 1) return `這段文字在 ${nameOf(found)} 出現 ${count} 次，不知道要改哪一處。把 old_text 前後多抄幾個字，讓它只對到一處。`;
      // 在「圖片換成記號」的文字上取代，再把記號換回來：這樣 old_text 裡有圖片記號也對得上。
      const md = tidy(fromMarks(source.replace(old, () => input.new_text.replace(/\r\n/g, '\n').trim()), notesDir, changes));
      stage(changes, found, { md });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已修改 ${nameOf(found)}（${found.md.length} 字 → ${md.length} 字）。`, notesDir, changes);
    },
  });

  const moveNote = defineTool({
    name: 'move_note',
    description: '把一頁改名，或搬到另一個主題底下。內容不變。',
    risk: 'write',
    inputSchema: z.object({ page, new_page: z.string().describe('新的名稱，寫成「主題/頁面」') }),
    async execute(input: { page: string; new_page: string }, ctx) {
      const { changes, pages } = open(ctx);
      const found = find(pages, input.page);
      if (typeof found === 'string') return found;
      const next = splitName(input.new_page);
      const category = safeName(next.category || found.category);
      const title = next.title.trim();
      if (!title) return '請填新的名稱，寫成「主題/頁面」。';
      const taken = pages.find((item) => item.key !== found.key && same(item.category, category) && same(item.title, title));
      if (taken) return `${nameOf(taken)} 已經有一頁了。要把內容合併進去：有章節的用 move_section 一個章節一個章節搬過去，沒有章節標題的內容用 append_note 照原文加過去，最後用 delete_note 刪掉這一頁。`;
      const from = nameOf(found);
      stage(changes, found, { category, title });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已把 ${from} 改成 ${category}/${title}。`, notesDir, changes);
    },
  });

  const deleteNote = defineTool({
    name: 'delete_note',
    description: '刪除一頁。內容已經合併到別頁、這一頁不需要了的時候用。使用者確定之後會放進「最近刪除」，30 天內可以還原。',
    risk: 'write',
    inputSchema: z.object({ page }),
    async execute(input: { page: string }, ctx) {
      const { changes, pages } = open(ctx);
      const found = find(pages, input.page);
      if (typeof found === 'string') return found;
      stage(changes, found, { deleted: true });
      saveChanges(ctx.workspaceDir, changes);
      return done(`已把 ${nameOf(found)} 標成刪除。`, notesDir, changes);
    },
  });

  return [listNotes, searchNotes, readNote, moveSection, appendNote, replaceSection, editNote, writeNote, moveNote, deleteNote];
}
