// 關鍵字搜尋：沒有 embedding，靠正規化後的子字串比對。
// 排序：命中的詞越多、越稀有的頁面越前面；同一個詞命中在標題、關鍵字比命中在內文高一點。

import { LIMITS } from './constants.js';
import { normalizeText } from './text.js';

// 一個詞在一頁裡只算命中位置最好的那一處（標題、關鍵字、摘要、內文），不把每一處加起來：
// 加起來的話，標題像的頁面會比「答案寫在內文」的頁面高出一二十倍，後者永遠排在最後。
// 標題仍然比內文高一點（查名稱時標題命中的那頁通常就是要的），但差距在兩倍以內。
const WEIGHT = { titleExact: 3, title: 2.5, tagExact: 3, tag: 2.5, summary: 2, body: 1.5 };
// 內文出現很多次再加一點，最多加到這個數。
const BODY_REPEAT_BONUS = 0.1;
const BODY_REPEAT_MAX = 5;

function snippet(body, term) {
  // 優先取內文行，標題行排最後
  const lines = body.split('\n');
  const ordered = [...lines.filter((l) => !/^#{1,6}\s/.test(l)), ...lines.filter((l) => /^#{1,6}\s/.test(l))];
  for (const line of ordered) {
    const norm = normalizeText(line);
    const at = norm.indexOf(term);
    if (at === -1) continue;
    const text = line.trim();
    if (text.length <= LIMITS.snippetChars) return text;
    const start = Math.max(0, Math.min(at - 30, text.length - LIMITS.snippetChars));
    return `${start > 0 ? '…' : ''}${text.slice(start, start + LIMITS.snippetChars)}${start + LIMITS.snippetChars < text.length ? '…' : ''}`;
  }
  return null;
}

/** 把一頁的各個欄位正規化好，搜尋時每個詞都要用。 */
function fieldsOf(page) {
  return {
    title: normalizeText(page.title),
    tags: [...page.keywords, ...page.aliases].map(normalizeText),
    summary: normalizeText(page.summary),
    body: normalizeText(page.body),
  };
}

function hasTerm(f, term) {
  return f.title.includes(term) || f.tags.some((t) => t.includes(term)) || f.summary.includes(term) || f.body.includes(term);
}

/** rarity：每個詞的稀有程度（到處都有的詞分數低，只有少數頁面有的詞分數高）。 */
function scorePage(page, f, terms, rarity) {
  let score = 0;
  const matched = [];
  const where = new Set();
  let snip = null;
  let snipRarity = 0;
  for (const term of terms) {
    let best = 0;
    if (f.title === term) { best = Math.max(best, WEIGHT.titleExact); where.add('title'); }
    else if (f.title.includes(term)) { best = Math.max(best, WEIGHT.title); where.add('title'); }
    if (f.tags.includes(term)) { best = Math.max(best, WEIGHT.tagExact); where.add('keywords'); }
    else if (f.tags.some((t) => t.includes(term))) { best = Math.max(best, WEIGHT.tag); where.add('keywords'); }
    if (f.summary.includes(term)) { best = Math.max(best, WEIGHT.summary); where.add('summary'); }
    let repeat = 0;
    if (f.body.includes(term)) {
      best = Math.max(best, WEIGHT.body);
      repeat = Math.min(f.body.split(term).length - 1, BODY_REPEAT_MAX) * BODY_REPEAT_BONUS;
      where.add('body');
      // 命中的那一句取最稀有的詞所在的那一行：它最能說明這一頁為什麼相關。
      if (rarity.get(term) > snipRarity) {
        const line = snippet(page.body, term);
        if (line) { snip = line; snipRarity = rarity.get(term); }
      }
    }
    if (best > 0) { score += rarity.get(term) * (best + repeat); matched.push(term); }
  }
  return { score, matched, where: [...where], snippet: snip };
}

function clip(line, at) {
  const text = line.trim();
  if (text.length <= LIMITS.snippetChars) return text;
  const start = Math.max(0, Math.min(at - 30, text.length - LIMITS.snippetChars));
  return `${start > 0 ? '…' : ''}${text.slice(start, start + LIMITS.snippetChars)}${start + LIMITS.snippetChars < text.length ? '…' : ''}`;
}

/**
 * 搜尋 raw 檔案的內容，以檔案為單位回傳，命中行數多的排前面。
 * @param {{ kb: string|null, files: { path: string, text: string }[] }[]} sources
 * @param {string[]} terms
 * @param {{ limit?: number }} [opts]
 * @returns {{ results: { kb: string|null, path: string, hitCount: number, hits: { line: number, text: string }[] }[], total: number }}
 */
export function searchRaw(sources, terms, opts = {}) {
  const limit = opts.limit ?? LIMITS.searchDefaultLimit;
  const norm = [...new Set(terms.map((t) => normalizeText(t).trim()).filter(Boolean))];
  const out = [];
  for (const src of sources) {
    for (const file of src.files) {
      const hits = [];
      let hitCount = 0;
      const nameHit = norm.some((t) => normalizeText(file.path).includes(t));
      file.text.split(/\r?\n/).forEach((line, i) => {
        const n = normalizeText(line);
        const term = norm.find((t) => n.includes(t));
        if (!term) return;
        hitCount++;
        if (hits.length < LIMITS.rawHitsPerFile) hits.push({ line: i + 1, text: clip(line, n.indexOf(term)) });
      });
      if (hitCount > 0 || nameHit) out.push({ kb: src.kb, path: file.path, hitCount, hits, nameHit });
    }
  }
  out.sort((a, b) => Number(b.nameHit) - Number(a.nameHit) || b.hitCount - a.hitCount || (a.path < b.path ? -1 : 1));
  return { results: out.slice(0, limit), total: out.length, byKb: countByKb(out) };
}

/** 每個知識庫各命中幾筆，多的在前。只顯示前幾筆時，靠這個看得出其他知識庫也有結果。 */
export function countByKb(hits) {
  const counts = new Map();
  for (const hit of hits) counts.set(hit.kb, (counts.get(hit.kb) ?? 0) + 1);
  return [...counts].map(([kb, count]) => ({ kb, count })).sort((a, b) => b.count - a.count || (a.kb < b.kb ? -1 : 1));
}

/**
 * @param {{ kb: string|null, pages: object[] }[]} indexes 一個或多個知識庫的搜尋索引
 * @param {string[]} terms 關鍵字，任一命中即算
 * @param {{ limit?: number }} [opts]
 * @returns {{ results: object[], total: number, terms: string[], byKb: { kb: string|null, count: number }[] }}
 */
export function searchWiki(indexes, terms, opts = {}) {
  const limit = opts.limit ?? LIMITS.searchDefaultLimit;
  const norm = [...new Set(terms.map((t) => normalizeText(t).trim()).filter(Boolean))];
  const pages = indexes.flatMap((index) => index.pages.map((page) => ({ kb: index.kb, page, f: fieldsOf(page) })));
  // 稀有程度：1 + ln(總頁數 / 有這個詞的頁數)。每一頁都有的詞是 1，越少頁面有的詞越高。
  const rarity = new Map(norm.map((term) => {
    const df = pages.filter(({ f }) => hasTerm(f, term)).length;
    return [term, df > 0 ? 1 + Math.log(pages.length / df) : 0];
  }));
  const hits = [];
  for (const { kb, page, f } of pages) {
    const r = scorePage(page, f, norm, rarity);
    if (r.score > 0) {
      hits.push({ kb, id: page.id, title: page.title, summary: page.summary, score: Math.round(r.score * 10) / 10, matched: r.matched, where: r.where, snippet: r.snippet });
    }
  }
  hits.sort((a, b) => b.score - a.score || (`${a.kb}:${a.id}` < `${b.kb}:${b.id}` ? -1 : 1));
  return { results: hits.slice(0, limit), total: hits.length, terms: norm, byKb: countByKb(hits) };
}
