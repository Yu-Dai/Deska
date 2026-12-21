// Deska 連模型端點的方式。取代 Node 內建的 fetch，原因有兩個：
//
// 1. 內建的 fetch 會重複使用閒置的連線。公司網路的設備常常會悄悄切斷閒置的連線而不通知兩端，
//    下一個請求就被送進一條已經死掉的連線，一直等到 5 分鐘的預設逾時才發現。
//    這裡每個請求都開一條新連線，不重複使用。多花的時間遠小於模型回應的時間。
// 2. 內建的 fetch 沒有「多久沒收到資料就放棄」的設定。模型端點卡住時會等非常久。
//    這裡只要連線上超過指定秒數沒有任何資料（還沒回應，或回應到一半停住），就中斷並回報錯誤，
//    骨幹會自動重試。
//
// 每個請求的時間會印到標準錯誤，殼層會收進 deska.log，回應慢的時候可以對照。
import http from 'node:http';
import https from 'node:https';
import { Readable } from 'node:stream';
import { createOpenAICompatible } from '#deps';
import type { LanguageModel } from '#deps';
// @ts-expect-error 打包好的檔案沒有型別宣告（來源與打包方式見 tools/agent-anthropic/）
import { createAnthropic } from './vendor/anthropic.mjs';

const ANTHROPIC_FORMAT = 'anthropic';
const ANTHROPIC_EFFORTS: Record<string, string> = { none: 'low', minimal: 'low', low: 'low', medium: 'medium', high: 'high' };

const DEFAULT_IDLE_TIMEOUT_SECONDS = 300;
const MS_PER_SECOND = 1000;
const NO_BODY_STATUSES = new Set([204, 205, 304]);
let requestSerial = 0;

function seconds(sinceMs: number): string {
  return ((Date.now() - sinceMs) / MS_PER_SECOND).toFixed(1);
}

/** 在送給模型的請求內容裡加上額外的欄位（例如思考程度）。內容不是 JSON 物件時原樣送出。 */
function withExtraBody(body: string, extra: Record<string, unknown>): string {
  try {
    const parsed: unknown = JSON.parse(body);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return JSON.stringify({ ...parsed, ...extra });
  } catch { /* 不是 JSON：不動它 */ }
  return body;
}

export function createModelFetch(options: { idleTimeoutMs: number; log?: (line: string) => void; extraBody?: Record<string, unknown> }): typeof fetch {
  const extraBody = options.extraBody && Object.keys(options.extraBody).length > 0 ? options.extraBody : null;
  const log = options.log ?? ((line: string) => process.stderr.write(`${line}\n`));
  const idleSeconds = Math.round(options.idleTimeoutMs / MS_PER_SECOND);

  return (input, init) => new Promise<Response>((resolve, reject) => {
    const url = new URL(typeof input === 'string' || input instanceof URL ? String(input) : input.url);
    const serial = (requestSerial += 1);
    const startedAt = Date.now();
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((value, key) => { headers[key] = value; });
    headers.connection = 'close';
    const body = extraBody && typeof init?.body === 'string' ? withExtraBody(init.body, extraBody) : init?.body;
    if (typeof body === 'string') headers['content-length'] = String(Buffer.byteLength(body));
    const signal = init?.signal ?? undefined;
    let settled = false;

    if (signal?.aborted) {
      reject(signal.reason ?? new DOMException('已中斷', 'AbortError'));
      return;
    }

    const request = (url.protocol === 'https:' ? https : http).request(url, {
      method: init?.method ?? 'GET', headers,
      agent: false, // 不放進連線池：這個請求專用一條新連線，結束就關
    }, (response) => {
      settled = true;
      log(`[model #${serial}] ${seconds(startedAt)} 秒後開始回應（HTTP ${response.statusCode}）`);
      response.once('end', () => log(`[model #${serial}] 完成，共 ${seconds(startedAt)} 秒`));
      response.once('error', (err) => log(`[model #${serial}] 回應中斷：${err.message}（${seconds(startedAt)} 秒）`));
      const responseHeaders = new Headers();
      for (const [key, value] of Object.entries(response.headers)) {
        if (value === undefined) continue;
        for (const item of Array.isArray(value) ? value : [value]) responseHeaders.append(key, item);
      }
      const status = response.statusCode ?? 502;
      const stream = NO_BODY_STATUSES.has(status) ? null : (Readable.toWeb(response) as unknown as ReadableStream<Uint8Array>);
      resolve(new Response(stream, { status, statusText: response.statusMessage, headers: responseHeaders }));
    });

    // 連線閒置的時限：涵蓋「送出後一直沒回應」與「回應到一半停住」兩種情況。
    request.setTimeout(options.idleTimeoutMs, () => {
      // 注意：錯誤的名稱不能叫 TimeoutError 或 AbortError，骨幹會把那兩種當成「使用者按了停止」而不重試。
      const error = new Error(`模型端點超過 ${idleSeconds} 秒沒有回應（${settled ? '回應到一半停住' : '送出請求後沒有任何回應'}）`);
      log(`[model #${serial}] ${error.message}`);
      request.destroy(error);
    });
    request.on('error', (err) => {
      if (!settled) {
        if (signal?.aborted) {
          reject(err);
          return;
        }
        log(`[model #${serial}] 連線失敗：${err.message}（${seconds(startedAt)} 秒）`);
        // 包成和內建 fetch 相同的錯誤形式，SDK 才會把它當成「連不上，可以重試」。真正的原因放在 cause。
        reject(new TypeError('fetch failed', { cause: err }));
      }
    });
    signal?.addEventListener('abort', () => {
      request.destroy(signal.reason instanceof Error ? signal.reason : new DOMException('已中斷', 'AbortError'));
    }, { once: true });

    if (typeof body === 'string' || body instanceof Uint8Array) request.end(body);
    else if (body == null) request.end();
    else reject(new TypeError('模型請求的內容格式不支援'));
  });
}

/** Anthropic 格式（/v1/messages）。網址填到網域或 /v1 都可以。金鑰預設放在 x-api-key；有填 API Key Header 就另外放一份在那個 header。 */
function createAnthropicModel(options: { baseURL: string; modelId: string; apiKey: string; apiKeyHeader: string; idleTimeoutMs: number; reasoningEffort: string }): LanguageModel {
  const trimmed = options.baseURL.replace(/\/+$/, '');
  const baseURL = /\/v1$/i.test(trimmed) ? trimmed : `${trimmed}/v1`;
  // 思考程度：Anthropic 格式放在 output_config.effort，最低是 low。
  const effort = ANTHROPIC_EFFORTS[options.reasoningEffort];
  const custom = options.apiKeyHeader && options.apiKeyHeader.toLowerCase() !== 'x-api-key';
  const provider = createAnthropic({
    baseURL, apiKey: options.apiKey || 'none',
    ...(custom ? { headers: { [options.apiKeyHeader]: options.apiKey } } : {}),
    fetch: createModelFetch({ idleTimeoutMs: options.idleTimeoutMs, ...(effort ? { extraBody: { output_config: { effort } } } : {}) }),
  });
  return provider(options.modelId) as unknown as LanguageModel;
}

/** 依環境變數建立模型。問答服務與入庫服務共用。 */
export function createDeskaModel(env: NodeJS.ProcessEnv): LanguageModel | { baseURL: string; modelId: string } {
  const baseURL = env.AGENT_BASE_URL ?? '';
  const modelId = env.AGENT_MODEL ?? '';
  // 沒設定好時交回原本的設定物件，讓骨幹用它既有的訊息說明缺了什麼。
  if (!baseURL || !modelId) return { baseURL, modelId };
  const apiKey = env.AGENT_API_KEY ?? '';
  const apiKeyHeader = env.AGENT_API_KEY_HEADER ?? '';
  const timeoutSeconds = Number(env.DESKA_MODEL_TIMEOUT_SECONDS);
  const idleTimeoutMs = (Number.isFinite(timeoutSeconds) && timeoutSeconds > 0 ? timeoutSeconds : DEFAULT_IDLE_TIMEOUT_SECONDS) * MS_PER_SECOND;
  // 思考程度：設定頁有填才帶。模型端不支援時通常會忽略這個欄位。
  const reasoningEffort = (env.DESKA_REASONING_EFFORT ?? '').trim();
  if ((env.AGENT_API_FORMAT ?? '').trim().toLowerCase() === ANTHROPIC_FORMAT) {
    return createAnthropicModel({ baseURL, modelId, apiKey, apiKeyHeader, idleTimeoutMs, reasoningEffort });
  }
  const provider = createOpenAICompatible({
    name: 'custom', baseURL, includeUsage: true,
    ...(apiKeyHeader ? { headers: { [apiKeyHeader]: apiKey } } : { apiKey }),
    fetch: createModelFetch({ idleTimeoutMs, ...(reasoningEffort ? { extraBody: { reasoning_effort: reasoningEffort } } : {}) }),
  });
  return provider.chatModel(modelId);
}
