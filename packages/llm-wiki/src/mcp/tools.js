// 五個唯讀檢索工具。每個函式吃 (mounts, args)，回傳給模型看的文字；FetchImage 讀到圖片時另外附上圖片內容。
// 回傳內容本身就是引導：查無結果、參數錯誤、輸出被截斷時，都說明下一步。

import fs from 'node:fs';
import path from 'node:path';
import {
  IMAGE_EXTENSIONS, LIMITS, MARKDOWN_EXTENSIONS, formatGrepHits, grepAdvice, grepSearch, listFiles, listHeadings, parsePageId, parseContext, parseSourceRef, pathToPageId, readFilesForGrep,
  readTextFile, resolveSourceRef, searchRaw, searchWiki, splitLines,
} from '../core/index.js';
import { CONFIG_EXAMPLE } from './config.js';

export const SERVER_INSTRUCTIONS = [
  '這是唯讀的 wiki 知識庫：每個知識庫是一批文件整理成的頁面，頁面後面有它根據的原始來源。回答問題前先查，典型流程：',
  '1. SearchWiki：用關鍵字搜尋頁面的內文（同一件事的中文、英文、縮寫各放一個詞），找出哪些頁面提到這件事。不填 kb 就是搜尋全部知識庫。\n   GrepWiki：知道確切的寫法或格式時用（函式名、巨集、暫存器位址、錯誤碼、設定鍵），用 regex 樣式逐行比對並列出命中的行；找程式碼時加 scope="raw"。\n   GetWikiInfo：想知道有哪些知識庫、或瀏覽某個知識庫有哪些頁面時用。它只列標題與摘要，看不到內文，不要只靠它挑頁面。',
  '2. ReadWiki：讀取頁面全文。搜尋結果裡「命中」那一句和問題有關的頁面都讀，不要只讀第一筆，也不要只看標題。頁面用「分類/名稱」這種代號指稱，例如 uart/baud-rate；不同知識庫的頁面寫成「知識庫代號:分類/名稱」可以一次讀。',
  '3. 頁面內容不夠細時，用 FetchRaw 讀取頁面「來源」列出的原始檔段落。',
  '4. 頁面有圖片、而且需要看圖才能回答時，用 FetchImage 讀取頁面「本頁的圖片」列出的路徑。',
  '5. 讀過的頁面沒有問題要的具體內容時，換個說法再搜尋一次，或讀其他知識庫命中的頁面，不要直接下結論。',
  '回答時註明依據的頁面代號。知識庫沒有的內容要明說查不到，不要自行編造。',
].join('\n');

const asList = (v) => (Array.isArray(v) ? v : v === undefined || v === null || v === '' ? [] : [v]).map((x) => String(x).trim()).filter(Boolean);
const q = (s) => JSON.stringify(s);

function noMounts(mounts) {
  if (mounts.scope) return `使用者指定這場對話只查：${mounts.scope.join('、')}，但這些知識庫目前都沒有掛載。\n下一步：告訴使用者這個範圍裡沒有可以查的知識庫，請他改選範圍。不要改查其他知識庫。`;
  const out = ['目前沒有掛載任何知識庫。'];
  if (mounts.problems.length) out.push('', '問題：', ...mounts.problems.map((p) => `- ${p}`));
  out.push('', '下一步：請使用者檢查 wiki MCP 的設定檔，確認 knowledge_bases 列出的路徑存在且是知識庫資料夾。設定檔範例：', CONFIG_EXAMPLE);
  return out.join('\n');
}

/** 找出要用的知識庫。只掛載一個時可省略代號。 */
function pickKb(mounts, name) {
  if (mounts.all().length === 0) return { error: noMounts(mounts) };
  const names = mounts.names();
  if (name === undefined || name === null || name === '') {
    if (names.length === 1) return { kb: mounts.get(names[0]) };
    return { error: `需要指定 kb。可用的知識庫代號：${names.join('、')}` };
  }
  const kb = mounts.get(String(name).trim());
  if (!kb && mounts.outside?.(String(name).trim())) {
    return { error: `知識庫「${name}」不在這場對話要查的範圍內。使用者指定只查：${names.join('、') || '（範圍內的知識庫目前都沒有掛載）'}。\n下一步：只用範圍內的知識庫回答，不要再查其他知識庫，也不要用其他知識庫的內容；範圍內查不到就明說查不到。` };
  }
  if (!kb) return { error: `沒有「${name}」這個知識庫。可用的知識庫代號：${names.join('、')}\n下一步：改用上面其中一個代號再呼叫一次。` };
  return { kb };
}

function localTime(iso) {
  if (!iso) return '時間不明';
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** 共享知識庫在名片上註明快取日期。 */
function sharedNote(kb) {
  if (!kb.shared) return '';
  const checking = kb.shared.state === 'pending' || kb.shared.state === 'syncing' ? '，正在檢查更新' : '';
  return `｜共享（本機快取更新於 ${localTime(kb.shared.synced)}${checking}）`;
}

const pageLine = (p) => `- ${p.id}｜${p.title}｜${p.summary}`;

// ---------------------------------------------------------------- GetWikiInfo

export function getWikiInfo(mounts, args = {}) {
  mounts.refresh();
  if (mounts.all().length === 0) return noMounts(mounts);
  const category = args.category ? String(args.category).trim() : null;
  const offset = Math.max(0, Number(args.offset) || 0);

  if (!args.kb) {
    let kbs = mounts.all();
    if (category) {
      kbs = kbs.filter((k) => k.meta.category === category);
      if (kbs.length === 0) {
        const cats = [...new Set(mounts.all().map((k) => k.meta.category))];
        return `沒有分類為「${category}」的知識庫。現有的知識庫分類：${cats.join('、')}\n下一步：不帶參數呼叫 GetWikiInfo 看全部知識庫。`;
      }
    }
    const out = [`已掛載 ${kbs.length} 個知識庫${category ? `（分類 ${category}）` : ''}：`, ''];
    for (const k of kbs) {
      out.push(`- 代號 ${k.name}｜${k.meta.title}｜分類 ${k.meta.category}｜${k.pages.size} 頁${sharedNote(k)}`);
      out.push(`  ${k.meta.description}`);
      if (k.shared?.state === 'failed') out.push(`  注意：這次無法從共享資料夾更新（${k.shared.error}），目前使用的是本機快取，內容可能不是最新的。`);
    }
    if (mounts.problems.length) out.push('', '注意，以下知識庫沒有掛載成功（請轉告使用者）：', ...mounts.problems.map((p) => `- ${p}`));
    out.push('', `下一步：要找某件事寫在哪一頁，用 SearchWiki(terms=["關鍵字"]) 搜尋全部知識庫的內文；想瀏覽某個知識庫有哪些頁面，用 GetWikiInfo(kb=${q(kbs[0].name)})。`);
    return out.join('\n');
  }

  const { kb, error } = pickKb(mounts, args.kb);
  if (error) return error;
  const byCat = new Map();
  for (const p of kb.pageList) {
    const c = p.id.split('/')[0];
    if (!byCat.has(c)) byCat.set(c, []);
    byCat.get(c).push(p);
  }
  const head = `知識庫 ${kb.name}｜${kb.meta.title}｜共 ${kb.pages.size} 頁`;
  const readHint = `這裡只有標題與摘要，看不到內文。下一步：ReadWiki(kb=${q(kb.name)}, pages=["分類/名稱"]) 讀取頁面；要找某件事寫在哪一頁，用 SearchWiki(terms=["關鍵字"]) 搜尋內文。`;

  if (category) {
    const pages = byCat.get(category);
    if (!pages) return `知識庫 ${kb.name} 沒有「${category}」這個分類。現有分類：${[...byCat.keys()].join('、')}\n下一步：改用上面其中一個分類再呼叫一次。`;
    const shown = pages.slice(offset, offset + LIMITS.indexMaxLines);
    const out = [head, '', `分類 ${category}（${pages.length} 頁${pages.length > shown.length ? `，顯示第 ${offset + 1}-${offset + shown.length} 頁` : ''}）：`, ...shown.map(pageLine), ''];
    if (offset + shown.length < pages.length) out.push(`還有 ${pages.length - offset - shown.length} 頁沒列出：再呼叫一次並加上 offset=${offset + shown.length}。`);
    out.push(readHint);
    return out.join('\n');
  }

  if (kb.pages.size > LIMITS.indexFlatMaxPages) {
    const out = [head, '', '頁面較多，先列出分類大綱：', ...[...byCat].map(([c, ps]) => `- ${c}（${ps.length} 頁）`), ''];
    out.push(`下一步：GetWikiInfo(kb=${q(kb.name)}, category="分類") 列出該分類的頁面；或 SearchWiki(terms=["關鍵字"], kb=${q(kb.name)}) 直接搜尋。`);
    return out.join('\n');
  }

  const out = [head, kb.meta.description, ''];
  for (const [c, ps] of byCat) out.push(`分類 ${c}（${ps.length} 頁）：`, ...ps.map(pageLine), '');
  if (kb.pages.size === 0) out.push('這個知識庫還沒有頁面。', '');
  out.push(readHint);
  return out.join('\n');
}

// ----------------------------------------------------------------- SearchWiki

export function searchWikiTool(mounts, args = {}) {
  mounts.refresh();
  if (mounts.all().length === 0) return noMounts(mounts);
  const terms = asList(args.terms);
  const usage = '用法：SearchWiki(terms=["鮑率", "baud rate"])，任一命中即算。';
  if (args.pattern !== undefined && args.pattern !== null && String(args.pattern).trim()) {
    return `SearchWiki 只做關鍵字搜尋，沒有 pattern 這個參數。\n下一步：樣式比對改用 GrepWiki(pattern=${q(String(args.pattern))})。`;
  }
  if (terms.length === 0) return `缺少 terms。\n${usage}\n要用 regex 樣式找函式名、位址、錯誤碼這類有固定格式的東西，改用 GrepWiki(pattern="regex 樣式")。`;
  return widening(mounts, args, (targets, scope, where, { limit, offset }) => termsReport(mounts, targets, terms, { scope, where, limit, offset }));
}

/** GrepWiki：用 regex 樣式逐行比對頁面或原始來源檔。 */
export function grepWikiTool(mounts, args = {}) {
  mounts.refresh();
  if (mounts.all().length === 0) return noMounts(mounts);
  const pattern = args.pattern === undefined || args.pattern === null ? '' : String(args.pattern);
  const usage = '用法：GrepWiki(pattern="uart_\\w+_init", scope="raw")，逐行比對、不分大小寫。';
  if (!pattern.trim()) return `缺少 pattern。\n${usage}\n要找某個主題的頁面，改用 SearchWiki(terms=["關鍵字"])。`;
  if (pattern.length > LIMITS.grepMaxPatternChars) return `pattern 太長（${pattern.length} 字，上限 ${LIMITS.grepMaxPatternChars} 字）。\n下一步：改用較短的樣式，或改用 SearchWiki(terms=["關鍵字"]) 關鍵字搜尋。`;
  const context = parseContext(args.context);
  return widening(mounts, args, (targets, scope, where, { limit, offset, narrowed }) => grepReport(targets, pattern, { scope, where, limit, offset, context, narrowed }));
}

/**
 * SearchWiki 與 GrepWiki 共用：決定查哪些知識庫、查頁面還是原始來源檔；查無結果時自己把範圍放大再查。
 * run(知識庫, scope, 範圍的說法, { limit, offset, narrowed }) 回傳 { none, place, what, advice, text }。
 */
function widening(mounts, args, run) {
  const scope = args.scope ? String(args.scope).trim() : 'wiki';
  if (scope !== 'wiki' && scope !== 'raw') return `scope 只能是 "wiki"（整理過的頁面，預設）或 "raw"（原始來源檔），目前是 ${q(scope)}。`;

  let kbs = mounts.all();
  if (args.kb) {
    const { kb, error } = pickKb(mounts, args.kb);
    if (error) return error;
    kbs = [kb];
  }
  const limit = Math.min(Math.max(1, Number(args.limit) || LIMITS.searchDefaultLimit), LIMITS.searchMaxLimit);
  const offset = Math.max(0, Number(args.offset) || 0);
  const all = mounts.all();
  const whole = `全部 ${all.length} 個知識庫`;
  const first = run(kbs, scope, args.kb ? `知識庫 ${kbs[0].name}` : whole, { limit, offset, narrowed: Boolean(args.kb) });
  if (!first.none) {
    // 指定了一個知識庫而且有結果時，順便看其他知識庫：只回指定的那一個，呼叫的一方不會知道別處也有寫，而答案可能正好在那裡。
    if (!args.kb || all.length < 2 || offset > 0) return first.text;
    const rest = all.filter((k) => k !== kbs[0]);
    const other = run(rest, scope, rest.length === 1 ? `知識庫 ${rest[0].name}` : `其他 ${rest.length} 個知識庫`, { limit: OTHER_KB_PREVIEW, offset: 0, narrowed: false });
    if (other.none) return first.text;
    return [first.text, '', `--- 你指定了 kb=${q(kbs[0].name)}，但其他知識庫也有命中（不同人整理的，內容可能互相補充或有出入，回答前也要看）---`, other.text].join('\n');
  }

  // 查無結果時，工具自己把範圍放大再查，不等呼叫的一方想到：
  // 指定了一個知識庫就改查其餘的知識庫；查的是頁面就再查原始來源檔。
  // 答案常常在另一個知識庫，或只留在原文裡；只回「查無結果」的話，呼叫的一方多半就此下結論說沒有。
  const wider = [];
  if (args.kb && all.length > 1) wider.push({ kbs: all.filter((k) => k !== kbs[0]), scope, where: all.length === 2 ? `知識庫 ${all.find((k) => k !== kbs[0]).name}` : `其他 ${all.length - 1} 個知識庫` });
  if (scope === 'wiki') wider.push({ kbs: all, scope: 'raw', where: whole });
  const tried = [first.place];
  for (const step of wider) {
    const next = run(step.kbs, step.scope, step.where, { limit, offset, narrowed: false });
    if (!next.none) return [`${tried.join('、')}查無結果，已自動放大範圍。以下是${next.place}的結果：`, '', next.text].join('\n');
    tried.push(next.place);
  }
  if (wider.length === 0) return first.text;
  return [`${first.what}：查無結果。已經查過：`, ...tried.map((place) => `- ${place}`), '', '下一步（擇一）：', ...first.advice].join('\n');
}

/**
 * 一次查好幾個知識庫時，說明每個知識庫各命中多少。
 * 結果照相關程度排、只顯示前幾筆：某個知識庫的頁面標題都有這個詞時會佔滿整頁，
 * 另一個知識庫只在內文提到的那一頁就看不到了，而答案可能正好在那裡。
 */
function perKb(byKb, shown, kbs, unit, argHint) {
  if (kbs.length < 2 || !byKb || byKb.length === 0) return [];
  const lines = [`各知識庫命中：${byKb.map((k) => `${k.kb} ${k.count} ${unit}`).join('、')}。`];
  const hidden = byKb.filter((k) => !shown.some((r) => r.kb === k.kb)).map((k) => k.kb);
  if (hidden.length > 0) lines.push(`${hidden.join('、')} 的結果不在這次顯示的結果裡：要看的話加上 kb 再查一次，例如 ${argHint}, kb=${q(hidden[0])})。`);
  return lines;
}

// 指定了知識庫時，順便列出其他知識庫的前幾筆
const OTHER_KB_PREVIEW = 3;
// 搜尋結果最後的讀取範例最多示範幾個知識庫
const READ_EXAMPLE_KBS = 4;

/** SearchWiki 的關鍵字搜尋。回傳 { none, place, what, advice, text }：none 是完全沒有命中。 */
function termsReport(mounts, kbs, terms, { scope, where, limit, offset }) {
  const place = `${where}的${scope === 'raw' ? '原始來源檔' : '頁面'}`;
  const what = `搜尋「${terms.join('、')}」`;
  const label = `${what}（${where}，${scope === 'raw' ? '原始來源檔' : '頁面'}）`;

  const found = scope === 'wiki'
    ? searchWiki(kbs.map((k) => k.index), terms, { limit: offset + limit })
    : searchRaw(kbs.map((k) => ({ kb: k.name, files: mounts.rawTexts(k) })), terms, { limit: offset + limit });
  const shown = found.results.slice(offset);

  if (shown.length === 0) {
    const advice = [
      '- 換關鍵字再搜尋：同義詞、英文、縮寫、較短的詞。這裡是關鍵字比對，不是語意搜尋。',
      '- 要找有固定格式的東西（函式名、位址、錯誤碼），改用樣式比對：GrepWiki(pattern="regex 樣式")。',
      ...(scope === 'raw' ? ['- 去掉 scope，搜尋整理過的頁面。'] : []),
      `- 用 GetWikiInfo(kb=${q(kbs[0].name)}) 看頁面目錄，直接挑頁面。`,
    ];
    const text = [`${label}：${found.total === 0 ? '查無結果' : `共 ${found.total} 筆，offset=${offset} 已超過範圍`}。`, '', '下一步（擇一）：', ...advice].join('\n');
    return { none: found.total === 0, place, what, advice, text };
  }

  const out = [`${label}：共 ${found.total} 筆，顯示第 ${offset + 1}-${offset + shown.length} 筆。`, ...perKb(found.byKb, shown, kbs, '筆', 'SearchWiki(terms=[…]'), ''];
  shown.forEach((r, i) => {
    if (scope === 'wiki') {
      out.push(`${offset + i + 1}. 知識庫 ${r.kb}｜頁面 ${r.id}｜${r.title}`);
      out.push(`   摘要：${r.summary}`);
      if (r.snippet) out.push(`   命中：${r.snippet}`);
    } else {
      out.push(`${offset + i + 1}. 知識庫 ${r.kb}｜${r.path}（${r.hitCount ? `命中 ${r.hitCount} 行` : '檔名命中'}）`);
      for (const h of r.hits) out.push(`   L${h.line}: ${h.text}`);
    }
  });
  out.push('');
  if (found.total > offset + shown.length) out.push(`還有 ${found.total - offset - shown.length} 筆：再呼叫一次並加上 offset=${offset + shown.length}，或改用更精確的關鍵字。`);
  const first = shown[0];
  if (scope === 'wiki') {
    // 範例直接示範「每個知識庫排最前面的那一頁一起讀」：只示範第一筆的話，提問的一方通常就只讀第一筆。
    const tops = [...new Map(shown.map((r) => [r.kb, r]).reverse()).values()].reverse().slice(0, READ_EXAMPLE_KBS);
    if (tops.length > 1) {
      out.push(`下一步：ReadWiki(pages=[${tops.map((r) => q(`${r.kb}:${r.id}`)).join(', ')}]) 讀取頁面全文（不同知識庫的頁面可以這樣一次讀）。`);
      out.push('「命中」那一句和問題有關的頁面都要讀，不要只看標題、也不要只讀第一筆：答案常常寫在標題不像的頁面內文裡；不同知識庫是不同人整理的，內容可能互相補充或有出入。');
    } else {
      out.push(`下一步：ReadWiki(kb=${q(first.kb)}, pages=[${q(first.id)}]) 讀取頁面全文。「命中」那一句和問題有關的頁面都要讀，不要只看標題挑。`);
    }
  }
  else {
    const at = first.hits[0]?.line ?? 1;
    out.push(`下一步：FetchRaw(kb=${q(first.kb)}, path=${q(first.path)}, start_line=${Math.max(1, at - 10)}, end_line=${at + 30}) 讀取命中位置前後的內容。`);
  }
  return { none: false, place, text: out.join('\n') };
}

/** GrepWiki 的比對與回報：逐行比對頁面檔或原始來源檔，列出命中的行。回傳的形狀和 termsReport 相同。 */
function grepReport(kbs, pattern, { scope, where, limit, offset, context, narrowed }) {
  const sources = kbs.map((k) => ({ kb: k.name, files: readFilesForGrep(k.root, scope === 'raw' ? k.rawFiles : k.pageList.map((p) => `wiki/${p.id}.md`)) }));
  const found = grepSearch(sources, pattern, { context, offset, limit });
  const place = `${where}的${scope === 'raw' ? '原始來源檔' : '頁面'}`;
  const what = `用樣式 ${q(pattern)} 比對`;
  const label = `${what}（${where}，${scope === 'raw' ? '原始來源檔' : '頁面'}）`;
  if (!found.ok) {
    const why = found.reason === 'timeout' ? `${found.message}，已中止。這個樣式太複雜（常見原因：巢狀的重複，例如 (a+)+ 或 (.*)*）` : `無法執行（${found.message}）`;
    return { none: false, place, text: `${label}：${why}。\n下一步：改用較簡單的樣式，或改用 SearchWiki(terms=["關鍵字"]) 關鍵字搜尋。` };
  }
  const note = found.literal ? '注意：這個樣式不是合法的 regex，已當成一般文字比對。\n' : '';
  const shown = found.results.slice(offset, offset + limit);
  if (shown.length === 0) {
    const advice = [
      '- 放寬樣式再試。比對不分大小寫，一次比對一行，不能跨行。「或」要寫成 (a|b)，不是 \\(a\\|b\\)。',
      ...(scope === 'raw' ? ['- 去掉 scope，比對整理過的頁面。'] : []),
      '- 改用關鍵字搜尋：SearchWiki(terms=["關鍵字"])。',
    ];
    const text = [`${note}${label}：${found.total === 0 ? '查無結果' : `共 ${found.total} 筆，offset=${offset} 已超過範圍`}。`, '', '下一步（擇一）：', ...advice].join('\n');
    return { none: found.total === 0, place, what, advice, text };
  }
  const unit = scope === 'raw' ? '個檔案' : '個頁面';
  const out = [`${note}${label}：共 ${found.total} ${unit}、${found.totalHits} 行命中，顯示第 ${offset + 1}-${offset + shown.length} ${unit.slice(0, 1)}。`, ...perKb(found.byKb, shown, kbs, unit, 'GrepWiki(pattern=…'), ''];
  const byName = new Map(kbs.map((k) => [k.name, k]));
  shown.forEach((r, i) => {
    const id = scope === 'raw' ? null : pathToPageId(r.path);
    const what = id ? `頁面 ${id}｜${byName.get(r.kb).pages.get(id)?.title ?? ''}` : r.path;
    out.push(`${offset + i + 1}. 知識庫 ${r.kb}｜${what}（命中 ${r.hitCount} 行${r.hitCount > r.hits.length ? `，顯示前 ${r.hits.length} 行` : ''}）`);
    out.push(...formatGrepHits(r));
  });
  out.push('');
  out.push(...grepAdvice(found, { contextArg: '再呼叫一次並加上 context=20', narrow: narrowed ? '或改用 FetchRaw 讀其中一筆' : '或加上 kb 只比對一個知識庫' }));
  if (found.total > offset + shown.length) out.push(`還有 ${found.total - offset - shown.length} ${unit}：再呼叫一次並加上 offset=${offset + shown.length}，或改用更精確的樣式。`);
  const first = shown[0];
  if (scope === 'raw') {
    const at = first.hits[0].line;
    out.push(`下一步：FetchRaw(kb=${q(first.kb)}, path=${q(first.path)}, start_line=${Math.max(1, at - 10)}, end_line=${at + 30}) 讀取命中位置前後的內容。`);
  } else out.push(`下一步：ReadWiki(kb=${q(first.kb)}, pages=[${q(pathToPageId(first.path))}]) 讀取頁面全文。`);
  return { none: false, place, text: out.join('\n') };
}

// ------------------------------------------------------------------- ReadWiki

/** 寬鬆接受各種頁面代號寫法：[[a/b|文字]]、kb:a/b、wiki/a/b.md。 */
export function normalizePageRef(ref) {
  let s = String(ref).trim().replace(/^\[\[/, '').replace(/\]\]$/, '');
  s = s.split('|')[0].trim().split('\\').join('/');
  let kb = null;
  const colon = s.indexOf(':');
  if (colon > 0 && !s.slice(0, colon).includes('/')) {
    kb = s.slice(0, colon);
    s = s.slice(colon + 1);
  }
  s = s.replace(/^\/+/, '').replace(/^wiki\//, '').replace(/\.md$/i, '').toLowerCase();
  return { kb, id: s };
}

function suggestPages(kb, id) {
  const [cat, name] = id.includes('/') ? id.split('/') : [null, id];
  const hits = kb.pageList.filter((p) => (name && p.id.split('/')[1].includes(name)) || (name && name.includes(p.id.split('/')[1])));
  const sameCat = kb.pageList.filter((p) => cat && p.id.startsWith(`${cat}/`));
  return [...new Set([...hits, ...sameCat])].slice(0, 8);
}

// 讀一頁時順便列出其他知識庫的相關頁面：用這一頁的前幾個關鍵字找，至少命中兩個詞才算相關，最多列三頁。
const RELATED_MAX_TERMS = 8;
const RELATED_MIN_MATCHED = 2;
const RELATED_CANDIDATES = 10;
const RELATED_SHOWN = 3;

const IMAGE_URL_SCHEME = 'kb://';
const imageUrl = (kb, rel) => `${IMAGE_URL_SCHEME}${kb.name}/${rel}`;

function renderPage(mounts, kb, page) {
  const body = page.body.replace(/(!\[[^\]\n]*\]\()assets\//g, `$1${imageUrl(kb, 'assets/')}`);
  const out = [`===== 知識庫 ${kb.name}｜頁面 ${page.id} =====`, `標題：${page.title}`, `類型：${page.type}｜更新：${page.updated ?? '未知'}`, `摘要：${page.summary}`, '', body, ''];
  const seen = new Set();
  const linkLines = [];
  for (const l of page.links) {
    const key = `${l.kb ?? ''}:${l.id}`;
    if (seen.has(key) || (!l.kb && l.id === page.id)) continue;
    seen.add(key);
    const targetKb = l.kb ? mounts.get(l.kb) : kb;
    const target = targetKb?.pages.get(l.id);
    if (target) linkLines.push(`- ${l.kb ? `${l.kb}:` : ''}${target.id}｜${target.title}｜${target.summary}`);
    else if (l.kb && !targetKb) linkLines.push(`- ${l.kb}:${l.id}（知識庫 ${l.kb} 沒有掛載）`);
    else linkLines.push(`- ${l.kb ? `${l.kb}:` : ''}${l.id}（頁面不存在）`);
  }
  if (linkLines.length) out.push('--- 本頁連到的頁面（可用 ReadWiki 讀取）---', ...linkLines, '');
  if (page.sources.length) out.push('--- 本頁的來源（這一頁寫得不夠細、要看原文時用 FetchRaw 讀取，path 直接填下面的寫法）---', ...page.sources.map((s) => `- ${s.ref}`), '');
  // 別的知識庫有同代號或同標題的頁面時主動說：模型通常讀到第一個就回答，兩邊寫的不一樣也不會發現。
  const sameTitle = (other) => other.title.trim().toLowerCase() === page.title.trim().toLowerCase();
  const twins = [];
  for (const other of mounts.all()) {
    if (other === kb) continue;
    for (const p of other.pageList) if (p.id === page.id || sameTitle(p)) twins.push(`- ReadWiki(kb=${q(other.name)}, pages=[${q(p.id)}])｜${p.title}｜${p.summary}`);
  }
  if (twins.length) out.push('--- 其他知識庫也有同主題的頁面（不同人整理的，內容可能有出入：回答前也要讀；說法不同時每一種都列出來並標明出處）---', ...twins, '');
  // 其他知識庫裡提到這一頁關鍵字的頁面：讀到一頁概念性的說明就回答，是最常見的漏查；
  // 具體的做法常常寫在別人整理的另一個知識庫（例如自己的筆記）。用這一頁自己的關鍵字去找，不用猜使用者問了什麼。
  const terms = [...new Set([...page.keywords, ...page.aliases].map((t) => String(t).trim()).filter(Boolean))].slice(0, RELATED_MAX_TERMS);
  const others = mounts.all().filter((k) => k !== kb);
  if (terms.length >= RELATED_MIN_MATCHED && others.length > 0) {
    const twinKeys = new Set(twins);
    const related = searchWiki(others.map((k) => k.index), terms, { limit: RELATED_CANDIDATES }).results
      .filter((r) => r.matched.length >= RELATED_MIN_MATCHED)
      .map((r) => ({ r, line: `- ReadWiki(kb=${q(r.kb)}, pages=[${q(r.id)}])｜${r.title}｜${r.summary}` }))
      .filter(({ line }) => !twinKeys.has(line))
      .slice(0, RELATED_SHOWN);
    if (related.length) {
      out.push('--- 其他知識庫裡也提到這一頁關鍵字的頁面（不同人整理的，可能有這一頁沒寫的細節：這一頁沒有問題要的具體內容時，先讀這些）---',
        ...related.flatMap(({ r, line }) => (r.snippet ? [line, `  命中：${r.snippet}`] : [line])), '');
    }
  }
  const images = [...new Map(page.images.map((i) => [i.path, i])).values()];
  if (images.length) out.push('--- 本頁的圖片（需要看圖時用 FetchImage 讀取，path 直接填下面的寫法）---', ...images.map((i) => `- ${imageUrl(kb, i.path)}｜${i.alt}`), '');
  return out.join('\n');
}

export function readWiki(mounts, args = {}) {
  mounts.refresh();
  if (mounts.all().length === 0) return noMounts(mounts);
  const refs = asList(args.pages ?? args.page);
  if (refs.length === 0) return '缺少 pages。請給一個或多個頁面代號（分類/名稱）。\n正確寫法：ReadWiki(kb="知識庫代號", pages=["uart/baud-rate"])\n不知道代號時先用 GetWikiInfo 或 SearchWiki。';

  const parts = [];
  const problems = [];
  const deferred = [];
  let used = 0;
  for (const ref of refs) {
    const n = normalizePageRef(ref);
    // 寫成「知識庫代號/分類/名稱」也接受：第一段是掛載中的知識庫代號、後面剛好是分類/名稱。
    const segments = n.id.split('/');
    if (!n.kb && segments.length === 3 && mounts.get(segments[0])) {
      n.kb = segments[0];
      n.id = segments.slice(1).join('/');
    }
    const { kb, error } = pickKb(mounts, n.kb ?? args.kb);
    if (error) {
      problems.push(`「${ref}」：${error}`);
      continue;
    }
    if (!parsePageId(n.id)) {
      problems.push(`「${ref}」不是合法的頁面代號。頁面代號是「分類/名稱」，例如 ${kb.pageList[0]?.id ?? 'uart/baud-rate'}。`);
      continue;
    }
    const page = kb.pages.get(n.id);
    if (!page) {
      const sug = suggestPages(kb, n.id);
      problems.push(`知識庫 ${kb.name} 沒有頁面「${n.id}」。${sug.length ? `相近的頁面：\n${sug.map(pageLine).join('\n')}` : `用 SearchWiki(terms=["關鍵字"], kb=${q(kb.name)}) 找正確的代號。`}`);
      continue;
    }
    let text = renderPage(mounts, kb, page);
    if (used > 0 && used + text.length > LIMITS.readMaxChars) {
      deferred.push({ kb: kb.name, id: page.id });
      continue;
    }
    if (text.length > LIMITS.readMaxChars) {
      text = `${text.slice(0, LIMITS.readMaxChars)}\n\n（這一頁超過輸出上限，後面的內容被截斷。需要細節時用 FetchRaw 讀取來源：${page.sources.map((s) => s.ref).join('、')}）\n`;
    }
    used += text.length;
    parts.push(text);
  }

  if (problems.length) parts.push(['--- 沒有讀到的頁面 ---', ...problems].join('\n'), '');
  // 讀到的頁面沒有要找的內容時，往同一份來源挖不是唯一的路：別的頁面、別的知識庫可能才有。
  if (parts.length) parts.push('（這幾頁沒有問題要的具體內容時：用 SearchWiki 換個關鍵詞搜尋全部知識庫的內文，別的頁面或別的知識庫可能才有。）');
  if (deferred.length) {
    const byKb = new Map();
    for (const d of deferred) byKb.set(d.kb, [...(byKb.get(d.kb) ?? []), d.id]);
    parts.push(['--- 因輸出上限尚未回傳的頁面，請再呼叫一次 ---', ...[...byKb].map(([k, ids]) => `ReadWiki(kb=${q(k)}, pages=[${ids.map(q).join(', ')}])`)].join('\n'), '');
  }
  return parts.join('\n').trimEnd();
}

// ------------------------------------------------------------------- FetchRaw

function numbered(lines, startLine) {
  return lines.map((l, i) => `${String(startLine + i).padStart(5)}  ${l}`);
}

export function fetchRaw(mounts, args = {}) {
  mounts.refresh();
  const { kb, error } = pickKb(mounts, args.kb);
  if (error) return error;
  const example = `FetchRaw(kb=${q(kb.name)}, path="raw/spec.md#3.2") 或 FetchRaw(kb=${q(kb.name)}, path="raw/drv.c", start_line=120, end_line=180)`;
  if (!args.path) return `缺少 path。\n正確寫法：${example}\n可用的來源檔：${kb.rawFiles.slice(0, 30).join('、') || '（沒有）'}`;

  // path 可以直接是來源引用（raw/x.md#章節、raw/x.c:L1-L20），也可以另外給 section 或行數
  let ref = String(args.path).trim().split('\\').join('/').replace(/^\.?\/+/, '');
  if (!ref.startsWith('raw/')) ref = `raw/${ref}`;
  let filePath = ref;
  let section = args.section ? String(args.section).trim().replace(/^#/, '') : null;
  let start = Number(args.start_line) || null;
  let end = Number(args.end_line) || null;
  const parsed = parseSourceRef(ref);
  if (parsed.ok) {
    filePath = parsed.path;
    if (parsed.kind === 'section') section ??= parsed.anchor;
    else {
      start ??= parsed.start;
      end ??= parsed.end;
    }
  }

  if (!kb.rawFiles.includes(filePath)) {
    const base = path.posix.basename(filePath).toLowerCase();
    const near = kb.rawFiles.filter((f) => f.toLowerCase().includes(base) || base.includes(path.posix.basename(f).toLowerCase()));
    const list = (near.length ? near : kb.rawFiles).slice(0, 30);
    return `知識庫 ${kb.name} 沒有來源檔「${filePath}」。${near.length ? '相近的檔案' : '可用的來源檔'}：${list.join('、') || '（沒有）'}\n下一步：改用上面的路徑再呼叫一次。FetchRaw 只能讀 raw/ 底下的檔案。`;
  }
  const file = readTextFile(path.join(kb.root, ...filePath.split('/')));
  if (!file.ok) return `${filePath} 不是 UTF-8 文字檔，無法讀取。`;
  const all = splitLines(file.text);
  if (all.length > 1 && all[all.length - 1] === '') all.pop();
  const total = all.length;

  let heading = null;
  if (section) {
    const r = resolveSourceRef(kb.root, `${filePath}#${section}`);
    if (!r.ok) return `${r.reason}\n${r.hint ?? ''}\n下一步：改用上面列出的章節，或用 start_line 與 end_line 指定行數（全檔共 ${total} 行）。`;
    start = r.startLine;
    end = r.endLine;
    heading = r.heading;
  } else if (start === null) {
    // 沒有指定位置：小檔案整份回傳，大的 markdown 回章節大綱
    const headings = MARKDOWN_EXTENSIONS.includes(path.extname(filePath).toLowerCase()) ? listHeadings(all) : [];
    if (total > LIMITS.rawMaxLines && headings.length) {
      const out = [`知識庫 ${kb.name}｜${filePath}｜全檔共 ${total} 行，內容較長，先列出章節：`, ''];
      out.push(...headings.slice(0, 200).map((h) => `${'  '.repeat(h.level - 1)}- ${h.text}（第 ${h.line} 行）`), '');
      out.push(`下一步：FetchRaw(kb=${q(kb.name)}, path=${q(filePath)}, section="章節編號或標題") 讀取指定章節。`);
      return out.join('\n');
    }
    start = 1;
    end = total;
  }
  if (start < 1 || start > total) return `start_line=${start} 超出範圍，${filePath} 全檔共 ${total} 行。`;
  end = Math.min(end ?? start + LIMITS.rawMaxLines - 1, total);
  if (end < start) return `行數範圍顛倒：start_line=${start}、end_line=${end}。`;

  // 輸出上限：行數與字數
  let cut = Math.min(end, start + LIMITS.rawMaxLines - 1);
  let chars = 0;
  for (let i = start; i <= cut; i++) {
    chars += all[i - 1].length + 8;
    if (chars > LIMITS.rawMaxChars && i > start) {
      cut = i - 1;
      break;
    }
  }
  const out = [`知識庫 ${kb.name}｜${filePath} 第 ${start}-${cut} 行${heading ? `（章節：${heading}）` : ''}｜全檔共 ${total} 行`, '', ...numbered(all.slice(start - 1, cut), start), ''];
  if (cut < end) out.push(`已達輸出上限，第 ${cut + 1}-${end} 行尚未回傳。繼續讀取：FetchRaw(kb=${q(kb.name)}, path=${q(filePath)}, start_line=${cut + 1}, end_line=${end})`);
  return out.join('\n').trimEnd();
}

// ----------------------------------------------------------------- FetchImage

const IMAGE_MIME = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp' };
const SVG_EXTENSION = '.svg';

/**
 * 讀取知識庫 assets/ 裡的一張圖片。
 * @returns {string | { text: string, image: { data: string, mimeType: string } }} 讀不到時只回說明文字；SVG 是文字格式，以原始碼回傳
 */
export function fetchImage(mounts, args = {}) {
  mounts.refresh();
  if (mounts.all().length === 0) return noMounts(mounts);
  const raw = args.path === undefined || args.path === null ? '' : String(args.path).trim();
  // path 可以直接是頁面裡的寫法 kb://知識庫代號/assets/檔名，這時知識庫代號從路徑取得
  let rel = raw.split('\\').join('/');
  let kbName = args.kb;
  if (rel.startsWith(IMAGE_URL_SCHEME)) {
    const rest = rel.slice(IMAGE_URL_SCHEME.length);
    const cut = rest.indexOf('/');
    kbName = (kbName === undefined || kbName === null || kbName === '') && cut > 0 ? rest.slice(0, cut) : kbName;
    rel = cut > 0 ? rest.slice(cut + 1) : '';
  }
  rel = rel.replace(/^\.?\/+/, '');
  const { kb, error } = pickKb(mounts, kbName);
  if (error) return error;

  const available = listFiles(kb.root, 'assets').filter((f) => IMAGE_EXTENSIONS.includes(path.extname(f).toLowerCase()));
  const example = `FetchImage(kb=${q(kb.name)}, path=${q(available[0] ?? 'assets/uart-frame.png')})`;
  if (!rel) return `缺少 path。\n正確寫法：${example}\n圖片路徑從 ReadWiki 回傳的「本頁的圖片」取得。`;
  if (!rel.startsWith('assets/')) rel = `assets/${rel}`;
  if (!available.includes(rel)) {
    const base = path.posix.basename(rel).toLowerCase();
    const near = available.filter((f) => f.toLowerCase().includes(base) || base.includes(path.posix.basename(f).toLowerCase()));
    const list = (near.length ? near : available).slice(0, 30);
    return `知識庫 ${kb.name} 沒有圖片「${rel}」。${near.length ? '相近的圖片' : '可用的圖片'}：${list.join('、') || '（這個知識庫沒有圖片）'}\n下一步：改用上面的路徑再呼叫一次。FetchImage 只能讀 assets/ 底下的圖片，路徑從 ReadWiki 回傳的「本頁的圖片」取得。`;
  }

  const abs = path.join(kb.root, ...rel.split('/'));
  const captions = [...new Set(kb.pageList.flatMap((p) => p.images.filter((i) => i.path === rel).map((i) => i.alt)))];
  const head = [`知識庫 ${kb.name}｜${rel}`, ...(captions.length ? [`頁面對這張圖的說明：${captions.join('／')}`] : [])];
  const size = fs.statSync(abs).size;
  if (size > LIMITS.imageMaxBytes) {
    return [...head, '', `這張圖片有 ${Math.ceil(size / 1024)} KB，超過可回傳的上限 ${LIMITS.imageMaxBytes / 1024} KB，無法讀取。`, '下一步：依上面的說明文字回答，並告訴使用者圖片的路徑。'].join('\n');
  }
  const ext = path.extname(rel).toLowerCase();
  if (ext === SVG_EXTENSION) {
    const svg = fs.readFileSync(abs, 'utf8');
    const cut = svg.length > LIMITS.rawMaxChars;
    return [...head, '', '這是 SVG 向量圖，以下是它的原始碼：', cut ? svg.slice(0, LIMITS.rawMaxChars) : svg, ...(cut ? ['（原始碼超過輸出上限，後面被截斷）'] : [])].join('\n');
  }
  return {
    text: [...head, '', '圖片內容附在這則回覆裡。如果你看不到圖片，代表目前的環境不支援圖片：依上面的說明文字回答，並告訴使用者圖片的路徑。'].join('\n'),
    image: { data: fs.readFileSync(abs).toString('base64'), mimeType: IMAGE_MIME[ext] },
  };
}
