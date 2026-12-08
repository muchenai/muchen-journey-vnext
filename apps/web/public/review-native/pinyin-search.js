// Zero-dependency Chinese Pinyin initial & multi-field search for recipient filtering.
const collator = typeof Intl !== 'undefined' && Intl.Collator
  ? new Intl.Collator('zh-CN-u-co-pinyin')
  : null;

// Exact lowest CJK Unified Ideograph per Pinyin initial bucket under ICU zh-CN-u-co-pinyin collation.
const PINYIN_BOUNDS = [
  ['a', '吖'], ['b', '丷'], ['c', '嚓'], ['d', '咑'], ['e', '妸'], ['f', '发'],
  ['g', '旮'], ['h', '哈'], ['j', '丌'], ['k', '咔'], ['l', '垃'], ['m', '呣'],
  ['n', '拏'], ['o', '喔'], ['p', '妑'], ['q', '七'], ['r', '呥'], ['s', '仨'],
  ['t', '他'], ['w', '屲'], ['x', '夕'], ['y', '丫'], ['z', '帀'],
];

// Common polyphonic Chinese surnames and given-name characters.
const POLYPHONIC_INITIALS = {
  曾: ['z', 'c'], 单: ['s', 'd', 'c'], 解: ['x', 'j'], 查: ['z', 'c'], 仇: ['q', 'c'],
  区: ['o', 'q'], 沈: ['s', 'c'], 翟: ['z', 'd'], 乐: ['l', 'y'], 重: ['c', 'z'],
  长: ['c', 'z'], 褚: ['c', 'z'], 覃: ['q', 't'], 尉: ['y', 'w'], 阿: ['a', 'e'],
  行: ['x', 'h'], 朝: ['z', 'c'], 盛: ['s', 'c'], 宿: ['s', 'x'], 贾: ['j', 'g'],
  秘: ['b', 'm'], 乜: ['n', 'm'], 种: ['c', 'z'], 哈: ['h', 'k'], 薄: ['b'],
};

const charCache = new Map();

export function charPinyinInitials(ch) {
  if (charCache.has(ch)) return charCache.get(ch);
  let result;
  if (Object.hasOwn(POLYPHONIC_INITIALS, ch)) {
    result = POLYPHONIC_INITIALS[ch];
  } else if (/^[A-Za-z0-9]$/.test(ch)) {
    result = [ch.toLowerCase()];
  } else if (collator && /^[\u4e00-\u9fa5]$/.test(ch)) {
    if (collator.compare(ch, PINYIN_BOUNDS[0][1]) < 0) {
      result = [''];
    } else {
      let lo = 0, hi = PINYIN_BOUNDS.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (collator.compare(ch, PINYIN_BOUNDS[mid][1]) >= 0) lo = mid + 1;
        else hi = mid - 1;
      }
      result = [PINYIN_BOUNDS[hi][0]];
    }
  } else {
    result = [''];
  }
  charCache.set(ch, result);
  return result;
}

export function pinyinInitialVariants(text, maxVariants = 16) {
  const clean = String(text ?? '').trim();
  if (!clean) return [];
  let variants = [''];
  for (const ch of clean) {
    const initials = charPinyinInitials(ch).filter(Boolean);
    if (!initials.length) continue;
    const next = [];
    for (const prefix of variants) {
      for (const letter of initials) {
        next.push(prefix + letter);
        if (next.length >= maxVariants) break;
      }
      if (next.length >= maxVariants) break;
    }
    variants = next;
  }
  return variants.filter(Boolean);
}

export function filterRecipients(learners, rawQuery) {
  const query = String(rawQuery ?? '').trim().toLowerCase();
  if (!query) return learners;
  const compact = query.replace(/\s+/g, '');
  const scored = [];
  for (const person of learners) {
    const name = String(person.name ?? '').trim();
    const nameLower = name.toLowerCase();
    const emp = String(person.employeeNo || person.detail || '').trim().toLowerCase();
    const initials = person._initials || (person._initials = pinyinInitialVariants(name));

    let rank = 0;
    if (emp && emp === compact) rank = 1;
    else if (nameLower === compact || nameLower === query) rank = 2;
    else if (emp && emp.startsWith(compact)) rank = 3;
    else if (nameLower.startsWith(compact)) rank = 4;
    else if (initials.some(code => code === compact)) rank = 5;
    else if (initials.some(code => code.startsWith(compact))) rank = 6;
    else if (emp && emp.includes(compact)) rank = 7;
    else if (nameLower.includes(compact) || nameLower.includes(query)) rank = 8;
    else if (initials.some(code => code.includes(compact))) rank = 9;

    if (rank > 0) scored.push({ person, rank });
  }
  scored.sort((a, b) => a.rank - b.rank);
  return scored.map(item => item.person);
}
