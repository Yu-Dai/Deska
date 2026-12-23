import { cpSync, existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { z } from '#deps';
import { defineTool } from './tools/registry.ts';
import type { AgentTool } from './tools/registry.ts';

const SKILL_FILE = 'SKILL.md';
export const LOAD_SKILL_TOOL_NAME = 'load_skill';
const FRONTMATTER_FENCE = '---';
// skill 資料夾裡的 assets/ 是成品會用到的檔案（樣式、程式）。讀取 skill 時複製到 workspace 的「skill 名稱/」底下，成品用相對路徑引用。
const ASSETS_DIR = 'assets';
const SLASH_PATTERN = /^\/([A-Za-z0-9_-]+)(?=\s|$)/;

export type SkillEntry = { name: string; description: string; dir: string; file: string };

// 只支援「key: 單行值」的 frontmatter，這是 SKILL.md 的慣用寫法；多行 YAML 值不會被讀到。
function parseFrontmatter(text: string): { fields: Record<string, string>; body: string } {
  const lines = text.split(/\r?\n/);
  if (lines[0]?.trim() !== FRONTMATTER_FENCE) return { fields: {}, body: text };
  const end = lines.findIndex((line, index) => index > 0 && line.trim() === FRONTMATTER_FENCE);
  if (end === -1) return { fields: {}, body: text };
  const fields: Record<string, string> = {};
  for (const line of lines.slice(1, end)) {
    const colon = line.indexOf(':');
    if (colon <= 0) continue;
    fields[line.slice(0, colon).trim()] = line.slice(colon + 1).trim().replace(/^["']|["']$/g, '');
  }
  return { fields, body: lines.slice(end + 1).join('\n').trim() };
}

export function loadSkillIndex(skillsDirs: string[], disabled: string[] = []): SkillEntry[] {
  const skills: SkillEntry[] = [];
  for (const root of skillsDirs) {
    if (!existsSync(root)) continue;
    for (const entry of readdirSync(root, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const dir = join(root, entry.name);
      const file = join(dir, SKILL_FILE);
      if (!existsSync(file)) continue;
      const { fields } = parseFrontmatter(readFileSync(file, 'utf8'));
      const name = fields.name || entry.name;
      if (disabled.includes(name) || skills.some((s) => s.name === name)) continue;
      skills.push({ name, description: fields.description ?? '', dir, file });
    }
  }
  return skills;
}

export function renderSkillIndex(skills: SkillEntry[]): string {
  if (skills.length === 0) return '';
  const lines = skills.map((s) => `- ${s.name}：${s.description}`);
  return [
    '## 可用的 Skill',
    '每個 skill 是做某一種成品或某一種工作的操作說明，這裡只列名稱與用途。使用者要的東西符合其中一個時，先用 load_skill 讀它的完整說明，再照說明做。',
    ...lines,
  ].join('\n');
}

export function createLoadSkillTool(skills: SkillEntry[]): AgentTool {
  return defineTool({
    name: LOAD_SKILL_TOOL_NAME,
    description: '讀取某個 skill 的完整說明。name 必須是系統提示裡列出的 skill 名稱。',
    risk: 'read',
    inputSchema: z.object({ name: z.string().describe('skill 名稱') }),
    async execute(input: { name: string }, ctx) {
      const skill = skills.find((s) => s.name === input.name);
      if (!skill) {
        const available = skills.map((s) => s.name).join('、') || '(沒有任何 skill)';
        throw new Error(`找不到 skill「${input.name}」。可用的有：${available}`);
      }
      return skillText(skill, ctx.workspaceDir);
    },
  });
}

/** skill 的完整說明。有 assets/ 的 skill 會先把它複製進 workspace。 */
export function skillText(skill: SkillEntry, workspaceDir: string): string {
  const { body } = parseFrontmatter(readFileSync(skill.file, 'utf8'));
  const assets = join(skill.dir, ASSETS_DIR);
  let note = '';
  if (existsSync(assets)) {
    cpSync(assets, join(workspaceDir, skill.name), { recursive: true });
    note = `\n這個 skill 附帶的檔案（${readdirSync(assets).join('、')}）已經放在 workspace 的 ${skill.name}/ 資料夾。成品寫在 workspace 最上層（path 只寫檔名），用相對路徑 ${skill.name}/檔名 引用這些檔案；不要把成品寫進 ${skill.name}/ 資料夾。`;
  }
  return `SKILL_DIR = ${skill.dir}\n（說明中提到的其他檔案都在這個資料夾，可用 read_file 讀取）${note}\n\n${body}`;
}

/** 使用者的訊息以「/skill 名稱」開頭時，把那個 skill 的說明直接附在訊息後面：不靠模型自己決定要不要讀。名稱不是啟用中的 skill 就原樣送出。 */
export function applySlashSkill(text: string, skills: SkillEntry[], workspaceDir: string): string {
  const match = SLASH_PATTERN.exec(text);
  const skill = match && skills.find((s) => s.name === match[1]);
  if (!match || !skill) return text;
  const rest = text.slice(match[0].length).trim();
  return [rest, `<skill name="${skill.name}">\n使用者指定這次要用這個 skill，照它的說明做。\n${skillText(skill, workspaceDir)}\n</skill>`].filter(Boolean).join('\n\n');
}
