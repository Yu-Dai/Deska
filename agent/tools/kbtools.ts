// 入庫服務專用的工具。模型只能做三件事：執行白名單內的 kb 指令、讀寫 wiki/ 裡的頁面、列出頁面。
// 所有路徑都鎖在這一次入庫的工作區（git worktree）內，動不到正在被問答使用的主工作區。
import { execFile } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, realpathSync, statSync, writeFileSync } from 'node:fs';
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

export function createKbTools(options: { workspace: string; node: string; kbCli: string }): AgentTool[] {
  const { workspace, node, kbCli } = options;

  const kb = defineTool({
    name: 'kb',
    description: '執行 kb 指令（這裡沒有終端機，所有 kb 指令都用這個工具執行）。args 填「kb」後面的部分，例如 "ingest start raw/spec.md"、"ingest commit"、"resolve raw/spec.md#3.2"。回傳指令的完整輸出，照輸出的「下一步」做。',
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
      return await new Promise<string>((done) => {
        execFile(node, [kbCli, '--kb', workspace, ...args], {
          cwd: workspace, windowsHide: true, timeout: KB_TIMEOUT_MS, maxBuffer: MAX_OUTPUT_BYTES, signal: context.signal,
        }, (error, stdout, stderr) => {
          const output = [String(stdout).trim(), String(stderr).trim()].filter(Boolean).join('\n');
          const code = error ? (typeof (error as { code?: unknown }).code === 'number' ? (error as { code: number }).code : 1) : 0;
          done(`${output || '(沒有輸出)'}\n\n[kb 結束碼 ${code}${code === 0 ? '' : '：指令沒有成功，請照上面的訊息處理'}]`);
        });
      });
    },
  });

  const writePage = defineTool({
    name: 'write_page',
    description: '新增或覆寫一個 wiki 頁面。path 一定是 wiki/<分類>/<名稱>.md，分類與名稱只能用小寫英數與連字號。content 是整個檔案的內容（含最上面的 --- 區塊）。',
    risk: 'read',
    inputSchema: z.object({
      path: z.string().describe('例如 wiki/uart/baud-rate.md'),
      content: z.string().describe('整個頁面檔的內容'),
    }),
    async execute(input: { path: string; content: string }) {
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
      return `${existed ? '已覆寫' : '已新增'} ${path}`;
    },
  });

  const readPage = defineTool({
    name: 'read_page',
    description: '讀取知識庫內的一個檔案：SCHEMA.md、index.md、wiki/ 的頁面。路徑從知識庫根目錄寫起（例如 SCHEMA.md、wiki/uart/baud-rate.md），不要寫絕對路徑。要看來源（raw/）的內容請用 kb 工具（ingest start、ingest part、resolve）。',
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

  return [kb, writePage, readPage, listPagesTool];
}
