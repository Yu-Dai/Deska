// 成品（Artifact）：模型用 write_file 把一頁 HTML 寫進這場對話自己的資料夾，使用者在檢視視窗打開。
// 只能寫在這場對話的 workspace 裡：知識庫、筆記、其他對話的檔案都碰不到。不提供執行指令。
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, relative } from 'node:path';
import { z } from '#deps';
import { resolveAllowedPath } from '../src/core/tools/builtin.ts';
import { defineTool } from '../src/core/tools/registry.ts';
import type { AgentTool } from '../src/core/tools/registry.ts';
import { checkDiagrams } from './diagramcheck.ts';

// 同一個檔案最多退回這麼多次。再寫就照收：一直退回只會讓使用者等不到東西。
const MAX_REJECTIONS = 2;

export function createWriteFileTool(): AgentTool {
  const rejections = new Map<string, number>();
  return defineTool({
    name: 'write_file',
    description: '把文字寫入 workspace 內的檔案，會覆寫既有內容，自動建立上層資料夾。要交給使用者看的成品（一頁圖解、報告）寫成 .html 檔，使用者可以直接打開。',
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
      const problems = checkDiagrams(input.content);
      const count = rejections.get(file) ?? 0;
      // 寫明已經完成：不講的話，模型常常會再重寫幾次一樣的內容，使用者白等。
      if (problems.length === 0 || count >= MAX_REJECTIONS) return `${written}。成品已經完成，不用再重寫，直接回答使用者。`;
      rejections.set(file, count + 1);
      return `${written}，但圖有下面的問題，使用者看到的會是亂的。請修正後用同一個 path 重寫整個檔案：\n${problems.map((p) => `- ${p}`).join('\n')}`;
    },
  });
}
