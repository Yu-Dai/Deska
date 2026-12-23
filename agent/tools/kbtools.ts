// 入庫服務專用的工具。模型只能做三件事：執行白名單內的 kb 指令、讀寫 wiki/ 裡的頁面、列出頁面。
// 所有路徑都鎖在這一次入庫的工作區（git worktree）內，動不到正在被問答使用的主工作區。
import { execFile } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { z } from '#deps';
import { defineTool } from '../src/core/tools/registry.ts';
import type { AgentTool } from '../src/core/tools/registry.ts';

const KB_TIMEOUT_MS = 120_000;
const MAX_OUTPUT_BYTES = 8 * 1024 * 1024;
const MAX_PAGE_CHARS = 200_000;
const WIKI_DIR = 'wiki';
const READABLE_FILES = new Set(['SCHEMA.md', 'index.md', 'log.md', 'kb.json']);
const PAGE_PATH_PATTERN = /^wiki\/[a-z0-9]+(?:-[a-z0-9]+)*\/[a-z0-9]+(?:-[a-z0-9]+)*\.md$/;

// 允許的 kb 指令。不在這裡的（init、share、push、pull、clone、mount、config、undo、trust…）一律拒絕：
// 那些會動到工作區以外的東西，或需要使用者本人決定。
const ALLOWED: Record<string, readonly string[] | null> = {
  ingest: ['start', 'part', 'keep', 'commit', 'status', 'abort'],
  test: ['add', 'remove'],
  commit: null,
  lint: null,
  resolve: null,
  validate: null,
  check: null,
  search: null,
  info: null,
};
const FORBIDDEN_FLAGS = ['--kb', '--config', '--trust', '--yes'];
// wiki-maintain skill 的第一步是「先執行 kb --help 確認指令可以用」。這裡一定可以用，所以直接回覆可以繼續，
// 不要回錯誤：skill 寫著指令不能用時要停下來請使用者安裝，回錯誤會讓模型以為真的不能用。
const HELP_WORDS = new Set(['--help', '-h', 'help']);
const HELP_REPLY = [
  'kb 指令可以使用，不需要安裝任何東西，可以直接開始。',
  '這裡可用的指令：ingest start [來源檔]、ingest part <N>、ingest keep <頁面代號>、ingest commit、ingest status、ingest abort、',
  'resolve <來源引用>、validate <頁面檔>、search <關鍵字>、lint、test add / remove、commit "<說明>"、info、check。',
  '知識庫位置已經固定，不要加 --kb。',
].join('\n');

/** 把一行指令拆成參數。支援單引號與雙引號，不經過 shell，所以 ; | & 之類的符號沒有特殊意義。 */
export function splitArgs(line: string): string[] | string {
  const args: string[] = [];
  let current = '';
  let quote: string | null = null;
  let started = false;
  for (const char of line.trim()) {
    if (quote) {
      if (char === quote) quote = null;
      else current += char;
    } else if (char === '"' || char === "'") {
      quote = char;
      started = true;
    } else if (/\s/.test(char)) {
      if (started || current) args.push(current);
      current = '';
      started = false;
    } else {
      current += char;
    }
  }
  if (quote) return `引號沒有成對：${line}`;
  if (started || current) args.push(current);
  return args;
}

export function checkKbArgs(args: string[]): string | null {
  const [command, sub] = args;
  if (!command) return '請在 args 填入 kb 後面的指令，例如 ingest start raw/spec.md';
  if (!(command in ALLOWED)) return `這裡不能執行 kb ${command}。可用的指令：${Object.keys(ALLOWED).join('、')}`;
  const subs = ALLOWED[command];
  if (subs && sub !== undefined && !sub.startsWith('raw/') && !subs.includes(sub)) {
    return `kb ${command} 後面只能接：${subs.join('、')}`;
  }
  const bad = args.find((arg) => FORBIDDEN_FLAGS.some((flag) => arg === flag || arg.startsWith(`${flag}=`)));
  if (bad) return `不能使用 ${bad}：知識庫位置已經固定，不需要也不能指定`;
  return null;
}

// 來源檔名有空白（例如 raw/Weekly Note 2026.md）而模型忘了加引號時，路徑會被拆成好幾個參數，kb 就找不到檔案。
// 這裡把拆開的片段接回去：只有接起來之後真的是 raw/ 底下存在的檔案才接，其他情況不動。
const PATH_COMMANDS: Record<string, number> = { 'ingest start': 2, resolve: 1, validate: 1 };

export function joinSplitPath(args: string[], workspace: string): void {
  const start = PATH_COMMANDS[`${args[0]} ${args[1]}`] ?? PATH_COMMANDS[args[0]];
  if (start === undefined || args.length <= start + 1 || args.slice(start).some((arg) => arg.startsWith('--'))) return;
  const joined = args.slice(start).join(' ');
  const file = joined.split(/[#:]/)[0];
  const target = insideWorkspace(workspace, file);
  if (target && existsSync(target) && statSync(target).isFile()) args.splice(start, args.length - start, joined);
}

function insideWorkspace(root: string, requested: string): string | null {
  const target = resolve(root, requested);
  const fromRoot = relative(root, target);
  if (fromRoot.startsWith('..') || resolve(root, fromRoot) !== target) return null;
  // 已存在的上層資料夾若是符號連結，解析後也必須還在工作區內。
  let existing = target;
  while (!existsSync(existing)) existing = dirname(existing);
  const real = realpathSync(existing);
  const realRoot = realpathSync(root);
  return real === realRoot || real.startsWith(realRoot + sep) ? target : null;
}

function listPages(root: string): string[] {
  const base = join(root, WIKI_DIR);
  if (!existsSync(base)) return [];
  const found: string[] = [];
  for (const category of readdirSync(base).sort()) {
    const dir = join(base, category);
    if (!statSync(dir).isDirectory()) continue;
    for (const name of readdirSync(dir).sort()) if (name.endsWith('.md')) found.push(`${WIKI_DIR}/${category}/${name}`);
  }
  return found;
}

const PAGE_ID_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*\/[a-z0-9]+(?:-[a-z0-9]+)*$/;
const MAX_FLOWS = 3;

export interface PlanInput {
  groups: { name: string; files: string[]; focus?: string }[];
  shared?: { topic: string; page: string; group: number }[];
  flows?: { title: string; start?: string; hint?: string }[];
}

/** 檢查分工表。合格回傳 null，不合格回傳要給模型看的說明。expected 是這一批來源（raw/ 開頭）。 */
export function checkPlan(plan: PlanInput, expected: string[]): string | null {
  const normalize = (file: string) => {
    const path = file.trim().replace(/\\/g, '/');
    return path.startsWith('raw/') ? path : `raw/${path}`;
  };
  const seen = new Map<string, number>();
  for (const [index, group] of plan.groups.entries()) {
    if (group.files.length === 0) return `第 ${index + 1} 組沒有檔案`;
    for (const file of group.files.map(normalize)) {
      if (!expected.includes(file)) return `第 ${index + 1} 組的 ${file} 不在這一批檔案裡。檔名要和任務列出的完全相同`;
      if (seen.has(file)) return `${file} 同時出現在第 ${seen.get(file)} 組與第 ${index + 1} 組，每個檔案只能在一組`;
      seen.set(file, index + 1);
    }
  }
  const missing = expected.filter((file) => !seen.has(file));
  if (missing.length > 0) return `這些檔案沒有被分到任何一組：${missing.join('、')}`;
  for (const item of plan.shared ?? []) {
    if (!PAGE_ID_PATTERN.test(item.page)) return `共用主題「${item.topic}」的頁面代號「${item.page}」不合格，要寫成 分類/名稱（小寫英數與連字號），不含 wiki/ 與 .md`;
    if (!Number.isInteger(item.group) || item.group < 1 || item.group > plan.groups.length) return `共用主題「${item.topic}」的負責組別要是 1 到 ${plan.groups.length} 的整數`;
  }
  if ((plan.flows ?? []).length > MAX_FLOWS) return `流程走查最多 ${MAX_FLOWS} 條`;
  return null;
}

export interface KbToolOptions {
  workspace: string;
  node: string;
  kbCli: string;
  /** 整包規劃用：分工表寫到 file，sourcesFile 是這一批來源的清單（JSON 陣列，raw/ 開頭）。 */
  plan?: { file: string; sourcesFile: string };
  /** 總檢查用：允許刪除重複的頁面。 */
  allowDelete?: boolean;
}

const BROKEN_LINK_MARK = '指到不存在的頁面';

/**
 * 把 kb validate 的輸出整理成 write_page 的回覆。
 * 寫一頁就檢查一頁：問題只和剛寫的這一頁有關，模型當下就能改好，不會全部累積到 commit 才一次爆出來。
 * 連到「還不存在的頁面」不算這一頁的錯（那一頁可能接下來才寫），只提醒，留到 commit 才檢查。
 */
export function pageFeedback(saved: string, code: number, output: string): string {
  const blocks: string[][] = [];
  for (const line of output.split('\n')) {
    if (line.startsWith('[錯誤]') || line.startsWith('[警告]')) blocks.push([line]);
    else if (blocks.length > 0 && line.startsWith('  ') && !line.startsWith('  下一步：')) blocks[blocks.length - 1].push(line);
  }
  const isError = (block: string[]) => block[0].startsWith('[錯誤]');
  const pending = blocks.filter((block) => isError(block) && block[0].includes(BROKEN_LINK_MARK));
  const errors = blocks.filter((block) => isError(block) && !block[0].includes(BROKEN_LINK_MARK));
  const warnings = blocks.filter((block) => !isError(block));
  const text = (list: string[][]) => list.map((block) => block.join('\n')).join('\n');
  const out: string[] = [];
  if (errors.length > 0) {
    out.push(`${saved}，但這一頁有 ${errors.length} 處不合格。現在就修正：用 write_page 把整頁重新寫回，其他頁面等這一頁合格再寫。`, text(errors));
  } else if (code !== 0 && blocks.length === 0) {
    // 檢查本身沒跑成功：檔案已經寫好，把原因講出來，不要假裝檢查過。
    out.push(`${saved}（這一頁的格式檢查沒有執行成功，commit 時會再檢查：${output.trim().slice(-300) || '沒有輸出'}）`);
  } else {
    out.push(`${saved}，格式檢查通過。`);
  }
  if (pending.length > 0) {
    out.push('這些連結指到的頁面目前還不存在。接下來會寫那一頁就不用處理；不會寫的話，把連結拿掉或改成已經存在的頁面：', text(pending));
  }
  if (warnings.length > 0) out.push(text(warnings));
  return out.join('\n');
}

export function createKbTools(options: KbToolOptions): AgentTool[] {
  const { workspace, node, kbCli } = options;

  const runKb = (args: string[], signal?: AbortSignal) => new Promise<{ code: number; output: string }>((done) => {
    execFile(node, [kbCli, '--kb', workspace, ...args], {
      cwd: workspace, windowsHide: true, timeout: KB_TIMEOUT_MS, maxBuffer: MAX_OUTPUT_BYTES, signal,
      // 每一份來源由殼層安排一段對話處理：commit 之後不要提示「處理下一份來源」，模型會照著去開下一份。
      env: { ...process.env, KB_ONE_SOURCE_PER_RUN: '1' },
    }, (error, stdout, stderr) => {
      const output = [String(stdout).trim(), String(stderr).trim()].filter(Boolean).join('\n');
      const code = error ? (typeof (error as { code?: unknown }).code === 'number' ? (error as { code: number }).code : 1) : 0;
      done({ code, output });
    });
  });

  const kb = defineTool({
    name: 'kb',
    description: '執行 kb 指令（這裡沒有終端機，所有 kb 指令都用這個工具執行）。args 填「kb」後面的部分，例如 "ingest commit"、"resolve raw/spec.md#3.2"、"search --grep uart_init --scope raw"。要用哪個指令，任務裡會寫。回傳指令的完整輸出，裡面會寫下一步或怎麼修正；任務另有交代時以任務為準。',
    risk: 'read',
    inputSchema: z.object({ args: z.string().describe('kb 後面的指令與參數，不要包含開頭的 kb') }),
    async execute(input: { args: string }, context) {
      const line = input.args.trim().replace(/^kb\s+/, '');
      const args = splitArgs(line);
      if (typeof args === 'string') throw new Error(args);
      if (args.length > 0 && HELP_WORDS.has(args[0])) return HELP_REPLY;
      const problem = checkKbArgs(args);
      if (problem) throw new Error(problem);
      joinSplitPath(args, workspace);
      const { code, output } = await runKb(args, context.signal);
      return `${output || '(沒有輸出)'}\n\n[kb 結束碼 ${code}${code === 0 ? '' : '：指令沒有成功。任務有交代沒成功時怎麼做就照任務；沒有交代才照上面的訊息處理'}]`;
    },
  });

  const writePage = defineTool({
    name: 'write_page',
    description: '新增或覆寫一個 wiki 頁面。path 一定是 wiki/<分類>/<名稱>.md，分類與名稱只能用小寫英數與連字號。content 是整個檔案的內容（含最上面的 --- 區塊）。寫完會立刻檢查這一頁的格式：回覆說有不合格的地方時，先把這一頁修好再寫下一頁。',
    risk: 'read',
    inputSchema: z.object({
      path: z.string().describe('例如 wiki/uart/baud-rate.md'),
      content: z.string().describe('整個頁面檔的內容'),
    }),
    async execute(input: { path: string; content: string }, context) {
      const path = input.path.trim().replace(/\\/g, '/');
      if (!PAGE_PATH_PATTERN.test(path)) {
        throw new Error(`路徑 ${path} 不合格。只能寫 wiki/<分類>/<名稱>.md，分類與名稱用小寫英數與連字號，例如 wiki/uart/baud-rate.md`);
      }
      if (input.content.length > MAX_PAGE_CHARS) throw new Error(`頁面超過 ${MAX_PAGE_CHARS} 字元，請拆成多頁`);
      const target = insideWorkspace(workspace, path);
      if (!target) throw new Error('路徑超出知識庫範圍');
      const existed = existsSync(target);
      mkdirSync(dirname(target), { recursive: true });
      // 知識庫規定 UTF-8、LF 換行。
      writeFileSync(target, input.content.replace(/\r\n/g, '\n'));
      // 寫完當下就檢查這一頁（草稿模式：updated 之後由程式填）。
      const checked = await runKb(['validate', path, '--draft'], context?.signal);
      return pageFeedback(`${existed ? '已覆寫' : '已新增'} ${path}`, checked.code, checked.output);
    },
  });

  const readPage = defineTool({
    name: 'read_page',
    description: '讀取知識庫內的一個檔案：SCHEMA.md、index.md、wiki/ 的頁面。路徑從知識庫根目錄寫起（例如 SCHEMA.md、wiki/uart/baud-rate.md），不要寫絕對路徑。來源（raw/）的內容通常已經附在任務裡；還要看別段時用 kb 工具的 resolve（例如 resolve raw/spec.md#3.2）。',
    risk: 'read',
    inputSchema: z.object({ path: z.string().describe('例如 SCHEMA.md 或 wiki/uart/baud-rate.md') }),
    async execute(input: { path: string }) {
      let path = input.path.trim().replace(/\\/g, '/').replace(/^\.\//, '');
      // 模型有時會自己拼出絕對路徑。落在這個知識庫裡的就換算成相對路徑照常讀；其他的說明正確寫法。
      const root = realpathSync(workspace).replace(/\\/g, '/');
      const lowered = path.toLowerCase();
      if (lowered.startsWith(`${root.toLowerCase()}/`)) path = path.slice(root.length + 1);
      else if (/^([a-z]:)?\//i.test(path)) {
        const tail = path.match(/(?:^|\/)(wiki\/.+|SCHEMA\.md|index\.md)$/);
        if (!tail) throw new Error(`不要用絕對路徑。路徑從知識庫根目錄寫起，例如 SCHEMA.md、wiki/uart/baud-rate.md。目前的頁面：${listPages(workspace).join('、') || '（還沒有頁面）'}`);
        path = tail[1];
      }
      if (path.startsWith('raw/')) throw new Error('來源檔不用 read_page 讀。請用 kb 工具：ingest start <來源檔> 會給內容，較長的用 ingest part <N> 讀下一段，查某一段用 resolve <來源引用>');
      if (!(path.startsWith(`${WIKI_DIR}/`) || READABLE_FILES.has(path))) {
        throw new Error('只能讀 SCHEMA.md、index.md、wiki/ 裡的頁面。路徑從知識庫根目錄寫起');
      }
      const target = insideWorkspace(workspace, path);
      if (!target || !existsSync(target) || !statSync(target).isFile()) {
        throw new Error(`找不到 ${path}。目前的頁面：${listPages(workspace).join('、') || '（還沒有頁面）'}`);
      }
      return readFileSync(target, 'utf8');
    },
  });

  const listPagesTool = defineTool({
    name: 'list_pages',
    description: '列出知識庫目前所有的 wiki 頁面檔。',
    risk: 'read',
    inputSchema: z.object({}),
    async execute() {
      const pages = listPages(workspace);
      return pages.length > 0 ? pages.join('\n') : '（還沒有頁面）';
    },
  });

  const tools: AgentTool[] = [kb, writePage, readPage, listPagesTool];

  if (options.allowDelete) {
    tools.push(defineTool({
      name: 'delete_page',
      description: '刪除一個 wiki 頁面。只在把兩頁重複的內容併成一頁之後，用來刪掉多出來的那一頁。刪除後要把其他頁面裡指向它的 [[連結]] 改掉，再執行 kb commit。',
      risk: 'read',
      inputSchema: z.object({ path: z.string().describe('例如 wiki/uart/baud-rate.md') }),
      async execute(input: { path: string }) {
        const path = input.path.trim().replace(/\\/g, '/');
        if (!PAGE_PATH_PATTERN.test(path)) throw new Error(`路徑 ${path} 不合格。只能刪除 wiki/<分類>/<名稱>.md`);
        const target = insideWorkspace(workspace, path);
        if (!target || !existsSync(target)) throw new Error(`找不到 ${path}。目前的頁面：${listPages(workspace).join('、') || '（還沒有頁面）'}`);
        rmSync(target);
        return `已刪除 ${path}。記得修改其他頁面裡指向它的連結，然後執行 kb commit`;
      },
    }));
  }

  if (options.plan) {
    const { file, sourcesFile } = options.plan;
    tools.push(defineTool({
      name: 'submit_plan',
      description: '交出整包檔案的分工表。任務要求你規劃分工時才使用。每個檔案都要剛好分到一組；不合格會告訴你哪裡不對，修正後再交一次。',
      risk: 'read',
      inputSchema: z.object({
        groups: z.array(z.object({
          name: z.string().describe('這一組在講什麼，例如「I2C 傳輸」'),
          files: z.array(z.string()).describe('這一組的檔案，寫成 raw/…，和任務列出的檔名完全相同'),
          focus: z.string().optional().describe('這一組要寫清楚的重點，一兩句話'),
        })).min(1),
        shared: z.array(z.object({
          topic: z.string().describe('好幾組都會提到的共用主題，例如某個核心結構'),
          page: z.string().describe('負責寫這個主題的頁面代號，分類/名稱'),
          group: z.number().describe('由第幾組負責寫（從 1 開始）'),
        })).optional(),
        flows: z.array(z.object({
          title: z.string().describe('一條跨多個檔案、值得從頭走一遍的流程，例如「從中斷到回報觸控點」'),
          start: z.string().optional().describe('從哪個檔案的哪個函式開始'),
          hint: z.string().optional().describe('會經過哪些檔案或函式'),
        })).optional(),
      }),
      async execute(input: PlanInput) {
        const expected = JSON.parse(readFileSync(sourcesFile, 'utf8')) as string[];
        const problem = checkPlan(input, expected);
        if (problem) throw new Error(`分工表不合格：${problem}。請修正後再呼叫一次 submit_plan`);
        writeFileSync(file, JSON.stringify(input, null, 2));
        return `已收到分工表：${input.groups.length} 組、${(input.shared ?? []).length} 個共用主題、${(input.flows ?? []).length} 條流程。`;
      },
    }));
  }

  return tools;
}
