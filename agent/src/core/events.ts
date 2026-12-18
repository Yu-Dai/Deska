import type { ImageRef } from './images.ts';

export type ToolCallRecord = {
  id: string;
  name: string;
  input: unknown;
  invalid?: string;
  /** 這次呼叫的參數沒有寫完：模型的輸出達到長度上限被截斷。 */
  truncated?: boolean;
};

export type Usage = { inputTokens: number | null; outputTokens: number | null };

export type ApprovalDecision = 'allow' | 'deny';

export type TurnEndReason = 'done' | 'max_steps' | 'token_budget' | 'timeout' | 'interrupted' | 'error';

export type EventBody =
  | { type: 'session.created'; title: string; modelId: string }
  | { type: 'user.message'; text: string; images?: ImageRef[] }
  | { type: 'turn.started' }
  // reasoning：模型在回答前的思考內容（端點有提供時才有）。只給人看，不會再送回給模型。
  | { type: 'assistant.message'; text: string; reasoning?: string; toolCalls: ToolCallRecord[]; usage: Usage; finishReason: string; contextLimit?: number }
  | { type: 'tool.approval_requested'; callId: string; name: string; input: unknown; subagentId?: string }
  | { type: 'tool.approval_resolved'; callId: string; decision: ApprovalDecision; subagentId?: string }
  | { type: 'tool.started'; callId: string; name: string }
  | { type: 'tool.result'; callId: string; name: string; ok: boolean; output: string; outputPath?: string; images?: ImageRef[]; durationMs: number; unknownOutcome?: true }
  | { type: 'subagent.started'; callId: string; subagentId: string; agentType: string; goal: string; resumed: boolean }
  | { type: 'subagent.finished'; callId: string; subagentId: string; reason: TurnEndReason; tokens: number }
  | { type: 'context.compacted'; summary: string; uptoSeq: number }
  | { type: 'turn.finished'; reason: TurnEndReason }
  | { type: 'error'; where: string; message: string; stack?: string };

export type AgentEvent = EventBody & { seq: number; ts: string };

export type EventOf<T extends EventBody['type']> = Extract<AgentEvent, { type: T }>;

export type TextDeltaEvent = { type: 'text.delta'; text: string };
export type ReasoningDeltaEvent = { type: 'reasoning.delta'; text: string };

// 模型正在產生某個工具呼叫的內容（例如要寫入的整頁文字）。只帶字數，讓介面知道模型還在輸出。
export type ToolCallDeltaEvent = { type: 'toolcall.delta'; chars: number };

export type EphemeralEvent =
  | TextDeltaEvent
  | ReasoningDeltaEvent
  | ToolCallDeltaEvent
  | { type: 'subagent.event'; subagentId: string; event: AgentEvent | TextDeltaEvent }
  | { type: 'fatal'; message: string };

export type StreamEvent = AgentEvent | EphemeralEvent;

export type SessionStatus = 'idle' | 'running' | 'waiting_approval' | 'interrupted';

export function isPersisted(event: StreamEvent): event is AgentEvent {
  return 'seq' in event;
}
