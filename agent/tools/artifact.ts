// 成品（Artifact）：模型用 write_file 把一頁 HTML 寫進這場對話自己的資料夾，使用者在檢視視窗打開。
// 只能寫在這場對話的 workspace 裡：知識庫、筆記、其他對話的檔案都碰不到。不提供執行指令。
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { z } from '#deps';
import { resolveAllowedPath } from '../src/core/tools/builtin.ts';
import { defineTool } from '../src/core/tools/registry.ts';
import type { AgentTool } from '../src/core/tools/registry.ts';
import { checkPage } from './diagramcheck.ts';

// 同一個檔案最多退回這麼多次。再寫就照收：一直退回只會讓使用者等不到東西。
const MAX_REJECTIONS = 2;

const LOCAL_REF = /<(?:link\b[^>]*\bhref|script\b[^>]*\bsrc)="([^":#?]+\.(?:css|js))"/g;

/**
 * 成品應該照某個 skill 的說明寫：讀 skill 的時候，它附帶的版型才會被放進這場對話的資料夾。
 * 沒讀 skill 就自己手寫整頁（小模型手寫的版面常常是壞的），或引用了不存在的版型檔，都請它先去讀 skill。
 */
function skillProblems(html: string, pageDir: string, workspaceDir: string, name: string): string[] {
  const refs = [...new Set([...html.matchAll(LOCAL_REF)].map((m) => m[1]))];
  const missing = refs.filter((ref) => !existsSync(join(pageDir, ref)));
  // 最常見的錯：把成品寫進 skill 附帶檔案的那個資料夾，相對路徑就對不上了
  if (missing.length > 0 && pageDir !== workspaceDir && missing.every((ref) => existsSync(join(workspaceDir, ref)))) {
    return [`成品要直接寫在最上層：path 只寫檔名（${name.split('/').pop()}），不要放進資料夾。內容不用改。`];
  }
  if (missing.length > 0) return [`頁面引用了 ${missing.join('、')}，但這些檔案不存在。先用 load_skill 讀對應的 skill（讀了才會有這些檔案），第一行與最後一行照那個 skill 的說明寫，資料夾名稱不要改。`];
  const loaded = readdirSync(workspaceDir, { withFileTypes: true }).some((entry) => entry.isDirectory() && entry.name !== 'tool-results');
  if (refs.length === 0 && !loaded) return ['這一頁沒有照任何 skill 的說明寫。先用 load_skill 讀適合的 skill（系統提示的「可用的 Skill」有列出），再照它的說明重寫；樣式與畫圖的程式 skill 已經準備好，不用自己寫。沒有適合的 skill 才自己寫，那就用同樣的內容再寫一次。'];
  return [];
}

export function createWriteFileTool(): AgentTool {
  const rejections = new Map<string, number>();
  return defineTool({
    name: 'write_file',
    description: '把文字寫入 workspace 內的檔案，會覆寫既有內容，自動建立上層資料夾。要交給使用者看的成品（圖解、報告、投影片…）寫成 .html 檔，使用者可以直接打開。寫 .html 之前一定要先用 load_skill 讀適合的 skill，照它的說明寫，不要自己從頭寫整頁 HTML。',
    risk: 'write',
    inputSchema: z.object({
      path: z.string().describe('workspace 內的檔案路徑'),
      content: z.string().describe('完整檔案內容'),
    }),
    async execute(input: { path: string; content: string }, ctx) {
      const file = resolveAllowedPath(input.path, ctx.workspaceDir, [ctx.workspaceDir]);
      mkdirSync(dirname(file), { recursive: true });
      writeFileSync(file, input.content);
      const name = relative(ctx.workspaceDir, file).split('\\').join('/');
      const written = `已寫入 ${name}（${input.content.length} 字元）`;
      if (!/\.html?$/i.test(file)) return written;
      const problems = [...skillProblems(input.content, dirname(file), ctx.workspaceDir, name), ...checkPage(input.content)];
      const count = rejections.get(file) ?? 0;
      // 寫明已經完成：不講的話，模型常常會再重寫幾次一樣的內容，使用者白等。
      if (problems.length === 0 || count >= MAX_REJECTIONS) return `${written}。成品已經完成，不用再重寫，直接回答使用者。`;
      rejections.set(file, count + 1);
      return `${written}，但頁面有下面的問題，使用者看到的會是壞的。請修正後用同一個 path 重寫整個檔案：\n${problems.map((p) => `- ${p}`).join('\n')}`;
    },
  });
}
