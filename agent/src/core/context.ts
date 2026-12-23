import type { ModelMessage } from '#deps';
import type { ContextLimits } from './config.ts';
import type { AgentEvent, ApprovalDecision, EventOf, ToolCallRecord } from './events.ts';
import { IMAGE_TOKEN_ESTIMATE } from './images.ts';
import type { ImageRef } from './images.ts';

// 粗估用：中英文混合時一個 token 約 3 個字元。只用來判斷要不要壓縮，不需要精準。
const CHARS_PER_TOKEN = 3;
const TRANSCRIPT_TOOL_OUTPUT_CHARS = 500;
const SUMMARY_HEADER = '[以下是較早對話的摘要，原始內容已不在上下文中]\n';

export type PendingCall = {
  call: ToolCallRecord;
  // 模型端給的呼叫編號不保證在整個 session 內唯一，所以加上所屬訊息的序號，作為檔名與子 session 編號的依據。
  callKey: string;
  started: boolean;
  decision: ApprovalDecision | null;
};

const UNSAFE_KEY_CHARS = /[^A-Za-z0-9_-]/g;

type ConversationEvent = EventOf<'user.message'> | EventOf<'assistant.message'> | EventOf<'tool.result'>;

function isConversation(event: AgentEvent): event is ConversationEvent {
  return event.type === 'user.message' || event.type === 'assistant.message' || event.type === 'tool.result';
}

export function lastConversationEvent(events: readonly AgentEvent[]): ConversationEvent | null {
  for (let i = events.length - 1; i >= 0; i -= 1) {
    const event = events[i];
    if (isConversation(event)) return event;
  }
  return null;
}

export function pendingToolCalls(events: readonly AgentEvent[]): PendingCall[] {
  const lastAssistantAt = events.findLastIndex((e) => e.type === 'assistant.message');
  if (lastAssistantAt === -1) return [];
  const assistant = events[lastAssistantAt] as EventOf<'assistant.message'>;
  const after = events.slice(lastAssistantAt + 1);
  const finished = new Set(after.filter((e) => e.type === 'tool.result').map((e) => (e as EventOf<'tool.result'>).callId));
  return assistant.toolCalls
    .filter((call) => !finished.has(call.id))
    .map((call) => {
      const resolved = after.find((e) => e.type === 'tool.approval_resolved' && e.callId === call.id) as
        | EventOf<'tool.approval_resolved'>
        | undefined;
      return {
        call,
        callKey: `${assistant.seq}-${call.id.replace(UNSAFE_KEY_CHARS, '_')}`,
        started: after.some((e) => e.type === 'tool.started' && e.callId === call.id),
        decision: resolved?.decision ?? null,
      };
    });
}

function lastCompaction(events: readonly AgentEvent[]): EventOf<'context.compacted'> | null {
  const found = events.findLast((e) => e.type === 'context.compacted');
  return (found as EventOf<'context.compacted'> | undefined) ?? null;
}

function trimmedPlaceholder(event: EventOf<'tool.result'>): string {
  return event.outputPath
    ? `[較早的工具輸出已省略，完整內容在 ${event.outputPath}]`
    : '[較早的工具輸出已省略]';
}

export type BuildOptions = {
  trimOldToolResults: boolean;
  keepRecentToolResults: number;
  // 讀出圖片內容。沒給（或讀不到檔案）時，圖片改用一行文字說明，不送給模型。
  loadImage?: (ref: ImageRef) => Uint8Array | null;
  // 見 ContextLimits.elideToolInputs。
  elideToolInputs?: Record<string, string[]>;
  keepRecentToolInputs?: number;
};

function elidedNote(value: string): string {
  return `[這段內容已經送出並處理完成，為了節省上下文在這裡省略，共 ${value.length} 字。需要時重新讀取]`;
}

// 找出哪些工具呼叫的輸入可以省略：設定裡有列、已經成功完成、而且不是最近的幾次。回傳「訊息序號:呼叫編號」。
function elidableCalls(visible: readonly AgentEvent[], options: BuildOptions): Set<string> {
  const fields = options.elideToolInputs;
  if (!fields || Object.keys(fields).length === 0) return new Set();
  const waiting = new Map<string, string>();
  const finished: string[] = [];
  for (const event of visible) {
    if (event.type === 'assistant.message') {
      for (const call of event.toolCalls) if (fields[call.name]) waiting.set(call.id, `${event.seq}:${call.id}`);
    } else if (event.type === 'tool.result') {
      const key = waiting.get(event.callId);
      if (key === undefined) continue;
      waiting.delete(event.callId);
      if (event.ok) finished.push(key);
    }
  }
  const keep = Math.max(0, options.keepRecentToolInputs ?? 0);
  return new Set(keep > 0 ? finished.slice(0, -keep) : finished);
}

function elideInput(input: Record<string, unknown>, fields: string[]): Record<string, unknown> {
  const copy: Record<string, unknown> = { ...input };
  for (const field of fields) {
    const value = copy[field];
    if (typeof value === 'string' && value.length > 0) copy[field] = elidedNote(value);
  }
  return copy;
}

function imageParts(refs: readonly ImageRef[] | undefined, options: BuildOptions): { parts: any[]; skipped: number } {
  const parts: any[] = [];
  let skipped = 0;
  for (const ref of refs ?? []) {
    const data = options.loadImage?.(ref) ?? null;
    if (data) parts.push({ type: 'image', image: data, mediaType: ref.mediaType });
    else skipped += 1;
  }
  return { parts, skipped };
}

function skippedNote(count: number): string {
  return count > 0 ? `\n[另有 ${count} 張圖片沒有送給模型：目前的設定不傳送圖片，或圖片檔已不存在。這些圖片不在 workspace 裡，用工具也讀不到；直接告訴使用者你沒有收到圖片]` : '';
}

// 模型有時明明收到了圖片，卻以為要用讀檔工具去 workspace 找（實際發生過：先說「無法直接讀取」再去列出附件）。明講圖片就在訊息裡。
function attachedNote(count: number): string {
  return count > 0 ? `\n[這則訊息附了 ${count} 張圖片，圖片就在這則訊息裡，你可以直接看到。不需要、也不能用工具去找或讀取它]` : '';
}

export function buildMessages(events: readonly AgentEvent[], options: BuildOptions): ModelMessage[] {
  const compaction = lastCompaction(events);
  const visible = events.filter((e) => e.seq > (compaction?.uptoSeq ?? 0));
  const resultCount = visible.filter((e) => e.type === 'tool.result').length;
  const trimBelow = options.trimOldToolResults ? resultCount - options.keepRecentToolResults : 0;
  const elidable = elidableCalls(visible, options);

  const messages: ModelMessage[] = [];
  if (compaction) messages.push({ role: 'user', content: SUMMARY_HEADER + compaction.summary });

  // OpenAI 相容格式的工具結果只能放文字，所以工具回傳的圖片改用緊接在後的一則 user 訊息帶給模型。
  // 要等同一批工具結果都排完才能插入，否則會把工具結果和它所屬的 assistant 訊息拆開。
  const toolImages: any[] = [];
  const flushToolImages = () => {
    if (toolImages.length === 0) return;
    messages.push({ role: 'user', content: [{ type: 'text', text: '[以上工具回傳的圖片]' }, ...toolImages.splice(0)] });
  };

  let resultIndex = 0;
  for (const event of visible) {
    if (event.type === 'user.message') {
      flushToolImages();
      const { parts, skipped } = imageParts(event.images, options);
      const text = event.text + attachedNote(parts.length) + skippedNote(skipped);
      messages.push({ role: 'user', content: parts.length > 0 ? [{ type: 'text', text }, ...parts] : text });
    } else if (event.type === 'assistant.message') {
      flushToolImages();
      const parts: any[] = [];
      if (event.text) parts.push({ type: 'text', text: event.text });
      for (const call of event.toolCalls) {
        const raw = call.input !== null && typeof call.input === 'object' ? (call.input as Record<string, unknown>) : {};
        const input = elidable.has(`${event.seq}:${call.id}`) ? elideInput(raw, options.elideToolInputs?.[call.name] ?? []) : raw;
        parts.push({ type: 'tool-call', toolCallId: call.id, toolName: call.name, input });
      }
      if (parts.length > 0) messages.push({ role: 'assistant', content: parts });
    } else if (event.type === 'tool.result') {
      const trimmed = resultIndex < trimBelow;
      resultIndex += 1;
      let value = trimmed ? trimmedPlaceholder(event) : event.output;
      if (!trimmed && event.images?.length) {
        const { parts, skipped } = imageParts(event.images, options);
        toolImages.push(...parts);
        value += skippedNote(skipped);
      }
      const part = {
        type: 'tool-result' as const,
        toolCallId: event.callId,
        toolName: event.name,
        output: { type: event.ok ? ('text' as const) : ('error-text' as const), value },
      };
      const previous = messages[messages.length - 1];
      if (previous?.role === 'tool') (previous.content as any[]).push(part);
      else messages.push({ role: 'tool', content: [part] });
    }
  }
  flushToolImages();
  return messages;
}

// 圖片的位元組不算進字元數（否則一張圖就會被當成幾十萬 token），改成每張算固定的估計值。
export function estimateTokens(systemPrompt: string, messages: ModelMessage[]): number {
  let images = 0;
  const text = JSON.stringify(messages, (key, value) => {
    if (key !== 'image') return value;
    images += 1;
    return undefined;
  });
  return Math.ceil((systemPrompt.length + text.length) / CHARS_PER_TOKEN) + images * IMAGE_TOKEN_ESTIMATE;
}

export type CompactionPlan = { uptoSeq: number; transcript: string };

// 切點一定落在 user 或 assistant 訊息之前，這樣 tool 結果永遠跟著它所屬的 assistant 訊息，不會被切開。
export function planCompaction(events: readonly AgentEvent[], limits: ContextLimits): CompactionPlan | null {
  const compaction = lastCompaction(events);
  const visible = events.filter((e) => e.seq > (compaction?.uptoSeq ?? 0));
  const turns = visible.filter((e) => e.type === 'user.message' || e.type === 'assistant.message');
  if (turns.length <= limits.keepRecentMessages) return null;
  const firstKept = turns[turns.length - limits.keepRecentMessages];
  const uptoSeq = firstKept.seq - 1;

  const lines: string[] = [];
  if (compaction) lines.push(`先前的摘要：\n${compaction.summary}\n`);
  for (const event of visible) {
    if (event.seq > uptoSeq) break;
    if (event.type === 'user.message') lines.push(`使用者：${event.text}${event.images?.length ? `（附了 ${event.images.length} 張圖片）` : ''}`);
    else if (event.type === 'assistant.message') {
      if (event.text) lines.push(`助理：${event.text}`);
      for (const call of event.toolCalls) lines.push(`助理呼叫工具 ${call.name}：${JSON.stringify(call.input)}`);
    } else if (event.type === 'tool.result') {
      const status = event.ok ? '成功' : '失敗';
      lines.push(`工具 ${event.name} ${status}：${event.output.slice(0, TRANSCRIPT_TOOL_OUTPUT_CHARS)}${event.images?.length ? `（回傳了 ${event.images.length} 張圖片）` : ''}`);
    }
  }
  if (lines.length === 0) return null;
  return { uptoSeq, transcript: lines.join('\n') };
}

export const COMPACTION_INSTRUCTIONS = [
  '你要把一段助理與使用者的工作紀錄濃縮成摘要，讓助理之後只看摘要也能接著做。',
  '保留：使用者的目標與限制、已完成的事、做過的決定與原因、重要的檔案路徑、查過的頁面或資料的代號與出處、數值、尚未完成的事。',
  '省略：寒暄、重複內容、已經不重要的中間嘗試。',
  '直接輸出摘要內容，不要加開場白。',
].join('\n');
