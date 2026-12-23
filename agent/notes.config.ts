// Deska 筆記助理的設定：在筆記本右側面板裡幫使用者整理筆記。由殼層在第一次用到時啟動，設定都用環境變數帶入。
// 和問答服務是不同的行程、不同的對話紀錄、不同的工具：這裡只碰得到筆記，碰不到知識庫與其他檔案。
import { defineConfig } from './src/core/config.ts';
import { createDeskaModel } from './tools/modelclient.ts';
import { createNoteTools, REWRITE_LIMIT_CHARS } from './tools/notetools.ts';

const env = process.env;
const notesDir = env.DESKA_NOTES_DIR ?? '';
if (!notesDir) throw new Error('筆記助理需要 DESKA_NOTES_DIR');

const DEFAULT_MAX_CONTEXT_TOKENS = 60_000;
const CONTEXT_SAFETY_RATIO = 0.75;
const MS_PER_MINUTE = 60_000;
const TOKENS_PER_STEP_BUDGET = 60_000;
// 一頁最多讓模型一次看到 24000 字（見 notetools.ts 的 READ_LIMIT_CHARS），加上標題與說明。
const NOTE_MAX_OUTPUT_CHARS = 26_000;

function positiveInt(value: string | undefined): number | null {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

const contextLength = positiveInt(env.DESKA_CONTEXT_LENGTH);
const maxOutputTokens = positiveInt(env.DESKA_MAX_OUTPUT_TOKENS);
const maxContextTokens = contextLength
  ? Math.max(1_000, Math.floor(contextLength * CONTEXT_SAFETY_RATIO) - (maxOutputTokens ?? 0))
  : DEFAULT_MAX_CONTEXT_TOKENS;
const maxTurnMinutes = positiveInt(env.DESKA_MAX_TURN_MINUTES) ?? 30;
const maxSteps = positiveInt(env.DESKA_MAX_STEPS) ?? 60;

const SYSTEM_PROMPT = [
  '你是 Deska 的筆記助理，在使用者的筆記本裡幫忙查筆記、整理筆記。你只處理筆記本裡的頁面。',
  '筆記本分成「主題」與「頁面」兩層，頁面名稱寫成「主題/頁面」，例如 IT/VPN。每一頁是一份 Markdown。',
  '',
  '## 怎麼做',
  '- 使用者的訊息開頭如果有一行〔目前打開的頁面：…〕，他說的「這一頁」「這裡」就是那一頁。',
  '- 先查再改：用 search_notes 找出哪些頁面提到（同一個東西可能有不同寫法，多試幾個詞），再用 read_note 讀全文。沒讀過全文的頁面不要改。',
  '- 只是問筆記裡寫了什麼：查到就回答，句尾標出是哪一頁，不要改任何東西。筆記裡沒有的要明說沒有，不要自己編。',
  '',
  '## 修改筆記',
  '- 你做的修改不會馬上生效：使用者會在筆記本看到每一頁的前後對照，按確定才寫入。所以照使用者說的去改就好，不用先問「可以嗎」；只有他的要求有兩種以上的解讀、改錯了影響很大時才先問。',
  '- 把一個章節搬到別頁用 move_section（程式照原文搬，不用重打）；加新的內容用 append_note；換掉或拿掉整個章節用 replace_section；改其中一段文字用 edit_note；新增頁面或改寫短的頁面用 write_note；整頁改名或換主題用 move_note；整頁不需要了用 delete_note。',
  `- 超過 ${REWRITE_LIMIT_CHARS} 字的頁面不能整頁改寫，只改需要改的部分。`,
  '- 內容照原文搬，不要改寫、不要摘要、不要漏：數字、指令、路徑、程式碼、表格、連結都要一字不差。只有使用者要你重新整理文字時才改寫。',
  '- 圖片在內容裡是 [圖片: 檔名] 這樣的記號，搬內容時連同記號照抄，放在原本對應的文字旁邊。不要自己編記號。',
  '',
  '## 把分散的內容整理到同一頁',
  '使用者要你把其他頁面裡某個題目的內容整理到某一頁時，照這個順序：',
  '1. 用 search_notes 找出所有提到這個題目的頁面（多試幾個詞），逐一用 read_note 讀全文，也讀目標頁。',
  '2. 整個章節都在講這個題目的：用 move_section 搬到目標頁，一個章節呼叫一次。它會把內容照原文搬過去，並從原本那一頁拿掉，不要自己再用 append_note 重打一次。標題在目標頁會重複或不清楚時，用 new_heading 改一個清楚的（例如「Docker 相關」搬到 Docker 頁可以改成內容實際在講的事）。',
  '3. 不是整個章節、只有其中幾段在講這個題目的：用 append_note 把那幾段照原文加到目標頁，再用 edit_note（new_text 留空）從原本那一頁拿掉那幾段。那一頁其他的內容不要動。整頁都搬走、變成空的，就用 delete_note。',
  '目標頁已經有相同的內容就不用重複搬；說法不同的兩邊都留著。',
  '4. 只是順帶提到這個題目的一兩句話（主要在講別的事），留在原處：不用搬，也不要刪。使用者沒說要刪的內容一律不能刪。',
  '',
  '## 做完之後',
  '先核對：每次修改的結果最後都有一行「到目前為止實際的修改只有：…」。使用者交辦的每一頁是不是都在裡面？還沒做的先做完。結果裡有「注意：」的，處理完再結束。',
  '然後用幾句話說明：動了哪幾頁、各做了什麼（加了什麼、拿掉什麼）、有哪些找到了但沒有動以及原因。只能說你實際用工具做過的事，那一行沒列到的頁面就是沒動過，不能說成已經處理。最後提醒使用者在右邊的清單看前後對照，確定之後才會寫入。',
  '沒有做任何修改時不用提醒。用繁體中文，簡短。',
].join('\n');

export default defineConfig({
  // 連線方式見 tools/modelclient.ts：每個請求用新連線，超過時限沒回應就放棄並重試。
  model: createDeskaModel(env),
  systemPrompt: SYSTEM_PROMPT,
  sessionsDir: env.DESKA_SESSIONS_DIR ?? './sessions-notes',
  skillsDirs: [],
  // 不提供骨幹內建的檔案工具：筆記一律透過自訂工具存取，修改只記在這場對話的暫存檔，不直接動筆記。
  builtinTools: false,
  tools: createNoteTools({ notesDir }),
  subagents: { enabled: false },
  // 工具本身改不到筆記（只寫暫存檔，由使用者在筆記本確認），所以不逐次詢問。
  approval: { mode: 'never', allow: [] },
  limits: { maxOutputTokens, maxSteps, maxTurnMs: maxTurnMinutes * MS_PER_MINUTE, maxTurnTokens: maxSteps * TOKENS_PER_STEP_BUDGET, modelRetries: 0 },
  context: {
    maxContextTokens, maxInlineToolOutputChars: NOTE_MAX_OUTPUT_CHARS, sendImages: false,
    // 寫進去的內容不用每一步都重送：較早的寫入在之後的請求裡改成一行說明。
    elideToolInputs: { write_note: ['content'], append_note: ['content'], replace_section: ['content'] },
  },
  server: { corsOrigins: [] },
});
