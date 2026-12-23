import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { generateText, streamText } from '#deps';
import type { LanguageModel } from '#deps';
import type { ResolvedConfig } from './config.ts';
import {
  COMPACTION_INSTRUCTIONS, buildMessages, estimateTokens, lastConversationEvent, pendingToolCalls, planCompaction,
} from './context.ts';
import type { BuildOptions, PendingCall } from './context.ts';
import type {
  AgentEvent, ApprovalDecision, EphemeralEvent, EventBody, EventOf, ToolCallRecord, TurnEndReason, Usage,
} from './events.ts';
import { isImageOutput } from './images.ts';
import type { ImageInput } from './images.ts';
import type { SessionStore } from './store.ts';
import { needsApproval } from './tools/approval.ts';
import type { SubagentRequest, ToolRegistry } from './tools/registry.ts';

const INLINE_HEAD_RATIO = 0.5;
const CHARS_PER_TOKEN_FALLBACK = 3;

export type LoopDeps = {
  config: ResolvedConfig;
  model: LanguageModel;
  registry: ToolRegistry;
  systemPrompt: string;
  store: SessionStore;
  emit: (body: EventBody) => AgentEvent;
  publish: (event: EphemeralEvent) => void;
  requestApproval: (call: ToolCallRecord, signal: AbortSignal) => Promise<ApprovalDecision>;
  signal: AbortSignal;
  runSubagent: ((request: SubagentRequest) => Promise<string>) | null;
  maxParallelTools: number;
};

function isAbortError(err: unknown): boolean {
  return err instanceof Error && (err.name === 'AbortError' || err.name === 'TimeoutError');
}

function messageOf(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function eventsOfCurrentTurn(events: readonly AgentEvent[]): AgentEvent[] {
  const startedAt = events.findLastIndex((e) => e.type === 'turn.started');
  return startedAt === -1 ? [] : events.slice(startedAt);
}

// 這一輪花在等 subagent 的時間。幾個 subagent 同時進行時，重疊的時間只算一次。
function waitedForSubagents(turn: readonly AgentEvent[]): number {
  const open = new Map<string, number>();
  const spans: Array<[number, number]> = [];
  for (const e of turn) {
    if (e.type === 'subagent.started') open.set(e.subagentId, Date.parse(e.ts));
    else if (e.type === 'subagent.finished' && open.has(e.subagentId)) {
      spans.push([open.get(e.subagentId)!, Date.parse(e.ts)]);
      open.delete(e.subagentId);
    }
  }
  for (const from of open.values()) spans.push([from, Date.now()]);
  spans.sort((a, b) => a[0] - b[0]);
  let total = 0;
  let end = -Infinity;
  for (const [from, to] of spans) {
    if (to <= end) continue;
    total += to - Math.max(from, end);
    end = to;
  }
  return total;
}

function checkLimits(deps: LoopDeps): TurnEndReason | null {
  const { limits } = deps.config;
  const turn = eventsOfCurrentTurn(deps.store.events);
  const steps = turn.filter((e): e is EventOf<'assistant.message'> => e.type === 'assistant.message');
  if (steps.length >= limits.maxSteps) return 'max_steps';

  const separate = deps.config.subagents.separateBudget;
  const started = turn[0];
  if (started && Date.now() - Date.parse(started.ts) - (separate ? waitedForSubagents(turn) : 0) >= limits.maxTurnMs) return 'timeout';

  const spent = steps.reduce((sum, step) => {
    const output = step.usage.outputTokens ?? Math.ceil(JSON.stringify(step).length / CHARS_PER_TOKEN_FALLBACK);
    return sum + (step.usage.inputTokens ?? 0) + output;
  }, 0);
  const delegated = separate ? 0 : turn.reduce((sum, e) => sum + (e.type === 'subagent.finished' ? e.tokens : 0), 0);
  if (spent + delegated >= limits.maxTurnTokens) return 'token_budget';
  return null;
}

function stringifyOutput(output: unknown): string {
  if (typeof output === 'string') return output;
  if (output === undefined) return '(沒有輸出)';
  return JSON.stringify(output, null, 2);
}

function storeOutput(deps: LoopDeps, callKey: string, output: string): { output: string; outputPath?: string } {
  const limit = deps.config.context.maxInlineToolOutputChars;
  if (output.length <= limit) return { output };
  const outputPath = join(deps.store.toolResultsDir, `${callKey}.txt`);
  writeFileSync(outputPath, output);
  const head = output.slice(0, Math.floor(limit * INLINE_HEAD_RATIO));
  const note = `\n\n[輸出共 ${output.length} 字元，以上只是開頭。完整內容在 ${outputPath}，用 read_file 搭配 offset 分段讀取]`;
  return { output: head + note, outputPath };
}

// 主對話自己讀了很多之後，在工具結果後面附一句提醒：接下來改用交辦，上下文才不會被原文塞滿。
// 只提醒、不擋；這一輪已經交辦過，或自己就是 subagent（不能再交辦）時不提醒。
function delegateNudge(deps: LoopDeps, call: ToolCallRecord): string {
  const nudge = deps.config.context.delegateNudge;
  if (!nudge || !deps.runSubagent || call.name !== nudge.tool) return '';
  const calls = eventsOfCurrentTurn(deps.store.events)
    .flatMap((e) => (e.type === 'assistant.message' ? e.toolCalls : []));
  if (calls.some((c) => c.name === nudge.delegateTool)) return '';
  const total = calls.filter((c) => c.name === nudge.tool).reduce((sum, c) => {
    const value = (c.input as Record<string, unknown> | null)?.[nudge.countField];
    return sum + (Array.isArray(value) ? value.length : 1);
  }, 0);
  return total >= nudge.threshold ? `\n\n${nudge.text.replace('{count}', String(total))}` : '';
}

function emitResult(deps: LoopDeps, pending: PendingCall, ok: boolean, output: string, startedAt: number, extra: { unknownOutcome?: true; images?: ImageInput[] } = {}): void {
  const { call } = pending;
  const stored = storeOutput(deps, pending.callKey, output);
  const { images: rawImages, ...flags } = extra;
  const images = deps.store.saveImages(`tool-${pending.callKey}`, rawImages ?? []);
  deps.emit({
    type: 'tool.result', callId: call.id, name: call.name, ok, ...stored, ...(images.length > 0 ? { images } : {}),
    durationMs: Date.now() - startedAt, ...flags,
  });
}

async function settleToolCall(deps: LoopDeps, pending: PendingCall): Promise<void> {
  const { call } = pending;
  const now = Date.now();
  const definition = deps.registry.get(call.name);
  const resuming = pending.started && definition?.resumable === true;

  // 上次執行到一半行程就結束了：工具可能做完也可能沒做，重跑有重複執行的風險，所以交給模型自己判斷。
  // 標示為可接續的工具例外，它們再執行一次會從原本的進度繼續。
  if (pending.started && !resuming) {
    emitResult(deps, pending, false, '執行中斷，結果未知。這個工具可能已經生效也可能沒有，請先檢查實際狀態再決定是否重做。', now, { unknownOutcome: true });
    return;
  }
  if (call.invalid && call.truncated) {
    // 參數寫到一半就被輸出上限截斷：告訴模型真正的原因。只說「格式錯誤」的話，它會原樣再寫一次、再被截斷。
    emitResult(deps, pending, false, '這次工具呼叫沒有寫完：你的輸出達到長度上限被截斷了，參數不完整，所以沒有執行。請把內容縮短後再呼叫一次：不要先寫說明，內容多就拆成幾次較小的呼叫。', now);
    return;
  }
  if (call.invalid) {
    emitResult(deps, pending, false, `工具參數格式錯誤：${call.invalid}。請依照工具的參數定義修正後再呼叫一次。`, now);
    return;
  }
  if (!definition) {
    const available = deps.registry.list().map((t) => t.name).join('、');
    emitResult(deps, pending, false, `沒有名為 ${call.name} 的工具。可用的工具：${available}`, now);
    return;
  }

  let decision = pending.decision;
  if (decision === null && needsApproval(definition, deps.config.approval)) {
    // 每次進入等待都發一筆新的詢問事件，前端只要認「turn.finished 之後舊的詢問全部失效」這一條規則。
    deps.emit({ type: 'tool.approval_requested', callId: call.id, name: call.name, input: call.input });
    try {
      decision = await deps.requestApproval(call, deps.signal);
    } catch (err) {
      if (isAbortError(err) || deps.signal.aborted) return;
      throw err;
    }
    deps.emit({ type: 'tool.approval_resolved', callId: call.id, decision });
  }
  if (decision === 'deny') {
    emitResult(deps, pending, false, '使用者拒絕執行這個工具。不要重試同一個操作，改用其他做法或詢問使用者。', now);
    return;
  }

  if (!resuming) deps.emit({ type: 'tool.started', callId: call.id, name: call.name });
  const startedAt = Date.now();
  try {
    const output = await definition.execute(call.input, {
      callId: call.id,
      callKey: pending.callKey,
      sessionDir: deps.store.dir,
      workspaceDir: deps.store.workspaceDir,
      toolResultsDir: deps.store.toolResultsDir,
      signal: deps.signal,
      runSubagent: async (request) => {
        if (!deps.runSubagent) throw new Error('這裡不能再交辦給 subagent。');
        return deps.runSubagent(request);
      },
    });
    if (isImageOutput(output)) emitResult(deps, pending, true, output.text, startedAt, { images: output.images });
    else emitResult(deps, pending, true, stringifyOutput(output) + delegateNudge(deps, call), startedAt);
  } catch (err) {
    // 可接續的工具被中斷時不記結果，保持「已開始、未完成」，續跑時才能接著做。
    if (definition.resumable && deps.signal.aborted) return;
    emitResult(deps, pending, false, `工具執行失敗：${messageOf(err)}`, startedAt);
  }
}

async function settleConcurrently(deps: LoopDeps, calls: PendingCall[]): Promise<void> {
  const queue = [...calls];
  const worker = async () => {
    while (queue.length > 0 && !deps.signal.aborted) {
      await settleToolCall(deps, queue.shift() as PendingCall);
    }
  };
  const workers = Array.from({ length: Math.min(deps.maxParallelTools, queue.length) }, worker);
  const outcomes = await Promise.allSettled(workers);
  const failed = outcomes.find((o): o is PromiseRejectedResult => o.status === 'rejected');
  if (failed) throw failed.reason;
}

function buildOptions(deps: LoopDeps, trimOldToolResults: boolean): BuildOptions {
  const { context } = deps.config;
  return {
    trimOldToolResults,
    keepRecentToolResults: context.keepRecentToolResults,
    ...(context.elideToolInputs ? { elideToolInputs: context.elideToolInputs, keepRecentToolInputs: context.keepRecentToolInputs } : {}),
    ...(context.sendImages ? { loadImage: (ref) => deps.store.readImage(ref) } : {}),
  };
}

async function compactIfNeeded(deps: LoopDeps): Promise<void> {
  const { context } = deps.config;
  const full = buildMessages(deps.store.events, buildOptions(deps, false));
  if (estimateTokens(deps.systemPrompt, full) <= context.maxContextTokens) return;
  const trimmed = buildMessages(deps.store.events, buildOptions(deps, true));
  if (estimateTokens(deps.systemPrompt, trimmed) <= context.maxContextTokens) return;

  const plan = planCompaction(deps.store.events, context);
  if (!plan) return;
  const result = await generateText({
    model: deps.model,
    instructions: COMPACTION_INSTRUCTIONS,
    prompt: plan.transcript,
    abortSignal: deps.signal,
    maxRetries: deps.config.limits.modelRetries,
  });
  deps.emit({ type: 'context.compacted', summary: result.text, uptoSeq: plan.uptoSeq });
}

function contextForModel(deps: LoopDeps) {
  const { context } = deps.config;
  const full = buildMessages(deps.store.events, buildOptions(deps, false));
  if (estimateTokens(deps.systemPrompt, full) <= context.maxContextTokens) return full;
  return buildMessages(deps.store.events, buildOptions(deps, true));
}

function toUsage(usage: { inputTokens?: number; outputTokens?: number } | undefined): Usage {
  return { inputTokens: usage?.inputTokens ?? null, outputTokens: usage?.outputTokens ?? null };
}

async function callModel(deps: LoopDeps): Promise<void> {
  await compactIfNeeded(deps);

  const result = streamText({
    model: deps.model,
    instructions: deps.systemPrompt,
    messages: contextForModel(deps),
    tools: deps.registry.toModelTools(),
    abortSignal: deps.signal,
    maxRetries: deps.config.limits.modelRetries,
    ...(deps.config.limits.maxOutputTokens ? { maxOutputTokens: deps.config.limits.maxOutputTokens } : {}),
    // SDK 預設會把錯誤印到 console。core 不直接輸出，錯誤改由下方的 error 片段進入事件紀錄。
    onError: () => {},
  });

  let text = '';
  let reasoning = '';
  const toolCalls: ToolCallRecord[] = [];
  let usage: Usage = { inputTokens: null, outputTokens: null };
  let finishReason = 'unknown';

  for await (const part of result.fullStream as AsyncIterable<any>) {
    if (part.type === 'text-delta') {
      text += part.text;
      deps.publish({ type: 'text.delta', text: part.text });
    } else if (part.type === 'reasoning-delta') {
      // 模型的思考過程。即時送給前端顯示，並隨這則回覆一起記錄；組給模型的訊息時不會帶上它。
      const piece = String(part.text ?? part.delta ?? '');
      if (piece) {
        reasoning += piece;
        deps.publish({ type: 'reasoning.delta', text: piece });
      }
    } else if (part.type === 'tool-input-delta') {
      // 工具呼叫的內容也是一段一段產生的（寫一整頁時會持續很久）。只通知字數，介面才不會像停住。
      const chars = String(part.delta ?? '').length;
      if (chars > 0) deps.publish({ type: 'toolcall.delta', chars });
    } else if (part.type === 'tool-call') {
      toolCalls.push({
        id: part.toolCallId,
        name: part.toolName,
        input: part.input,
        ...(part.invalid ? { invalid: messageOf(part.error) } : {}),
      });
    } else if (part.type === 'finish-step') {
      usage = toUsage(part.usage);
      finishReason = String(part.finishReason);
    } else if (part.type === 'abort') {
      return;
    } else if (part.type === 'error') {
      throw part.error;
    }
  }
  if (deps.signal.aborted) return;
  if (finishReason === 'length') for (const call of toolCalls) if (call.invalid) call.truncated = true;
  // 模型有時回一則完全空白的訊息（沒有文字、沒有工具呼叫）。照收的話這一輪會「正常結束」而什麼都沒做，使用者看不出原因。
  // 當成錯誤丟出去：這則空白訊息不留在紀錄裡，上層（殼層）接續時會重問一次，再不行就把錯誤顯示出來。
  // 被輸出長度上限截斷（finishReason 是 length）的不算：那是另一種情況，上層會照「輸出太長」處理。
  if (text.trim() === '' && toolCalls.length === 0 && finishReason !== 'length') {
    throw new Error(`模型回了空白的內容（沒有文字也沒有工具呼叫，結束原因：${finishReason}）`);
  }
  deps.emit({ type: 'assistant.message', text, ...(reasoning ? { reasoning } : {}), toolCalls, usage, finishReason, contextLimit: deps.config.context.maxContextTokens });
}

// 迴圈本身不記狀態：每一圈都從事件紀錄判斷「現在該做什麼」，所以中斷後重新進來會自然接續。
export async function runTurn(deps: LoopDeps): Promise<TurnEndReason> {
  while (true) {
    if (deps.signal.aborted) return 'interrupted';

    const pending = pendingToolCalls(deps.store.events);
    if (pending.length > 0) {
      // 有副作用的工具照順序一個一個做；彼此獨立的（例如交辦給 subagent）才同時進行。
      const isConcurrent = (p: PendingCall) => deps.registry.get(p.call.name)?.concurrent === true;
      for (const call of pending.filter((p) => !isConcurrent(p))) {
        if (deps.signal.aborted) return 'interrupted';
        await settleToolCall(deps, call);
      }
      await settleConcurrently(deps, pending.filter(isConcurrent));
      if (deps.signal.aborted) return 'interrupted';
      continue;
    }

    const last = lastConversationEvent(deps.store.events);
    if (last === null || last.type === 'assistant.message') return 'done';

    const limitReached = checkLimits(deps);
    if (limitReached) return limitReached;

    try {
      await callModel(deps);
    } catch (err) {
      if (deps.signal.aborted || isAbortError(err)) return 'interrupted';
      throw err;
    }
  }
}
