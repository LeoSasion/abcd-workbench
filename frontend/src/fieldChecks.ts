// Keep the rules below aligned with field_checks.py. This code only runs on an explicit sample check.
export const checkOptions = {
  blank: ['空白值', '统计空值和去掉首尾空格后为空的记录。', '计数'],
  duplicates: ['重复编号', '非空编号去掉首尾空格，每个编号只保留一次后多出的行数。', '整列查重'],
  zeroDash: ['零值和短横线', '分别统计数值 0 和原文「-」，保留两者的区别。', '解析数值'],
  numberFormat: ['数值格式', '区分有效数值、短横线和无法识别的内容。支持千分位、货币符号和百分号。', '解析数值'],
  range: ['数值范围', '只比较有效数值，百分数按小数计算。', '最小值和最大值'],
  median: ['中位数', '有效数值从小到大排列后的中间值。', '计算分位数'],
  distribution: ['数值分布', '按负数、零和正数的不同区间统计行数。', '分段计数'],
  dateFormat: ['日期格式', '识别年-月-日或年/月/日，可带时分秒。短横线单独统计。', '解析日期'],
  dateRange: ['起止时间', '只比较能识别的日期时间，不转换时区。', '最早和最晚时间'],
  distinct: ['不同取值', '去掉首尾空格后，不重复的非空值有多少种。', '整列去重'],
  top: ['常见值和占比', '按出现次数列出前 8 种取值，占比以非空行为分母。', '分组并排序'],
  length: ['文字长度', '去掉首尾空格后，最短和最长的非空内容各有多少字。', '字符计数'],
  spaces: ['首尾空格', '统计非空内容前后有空格、制表符或换行的记录。', '比较首尾'],
} as const;

export type CheckName = keyof typeof checkOptions;
export type CheckChoice = { purpose: string; checks: CheckName[] };
export type CheckStats = {
  rows: number;
  blank?: number; duplicates?: number; zero?: number; dash?: number;
  numbers?: number; invalidNumbers?: number; minimum?: number | null; maximum?: number | null;
  median?: number | null; distribution?: number[];
  dates?: number; invalidDates?: number; earliest?: string | null; latest?: string | null;
  distinct?: number; nonEmpty?: number; top?: { value: string; count: number }[];
  shortest?: number | null; longest?: number | null; spaces?: number;
};
export type FieldCheckResult = CheckChoice & {
  field: string; scope: 'sample' | 'table'; stats: CheckStats;
  checkedAt: string; sampledAt?: string; cacheHit?: boolean;
};

export function suggestedChecks(role: string, column: string): {
  question: string; note: string; options: CheckName[]; initial: CheckName[];
} {
  switch (role) {
    case 'identifier':
      return { question: '编号有空白或重复吗？', note: '保留编号前的 0。一个订单可能有多行明细，重复编号要结合业务判断。',
        options: ['blank', 'duplicates', 'distinct', 'top'], initial: ['blank', 'duplicates'] };
    case 'measure':
      return { question: /额|收入|费用|成本|价格|价款/.test(column) ? '金额能否识别，零值有多少？' : '哪些值无法参与计算？',
        note: '原文「-」可能是占位符，核对时需要和数字 0 分开。',
        options: ['blank', 'zeroDash', 'numberFormat', 'range', 'median', 'distribution'], initial: ['blank', 'zeroDash'] };
    case 'time':
      return { question: '时间是否完整，覆盖哪几天？', note: '日期格式不一致可能让部分记录漏出筛选范围。',
        options: ['blank', 'dateFormat', 'dateRange'], initial: ['blank', 'dateFormat'] };
    case 'status':
    case 'dimension':
      return { question: role === 'status' ? '有哪些状态，各占多少？' : '有多少种取值，哪些最常见？',
        note: '相同内容会合并计数。空白单独统计，不计入常见值占比。',
        options: ['blank', 'distinct', 'top'], initial: ['blank', 'top'] };
    default:
      return { question: '有空白或多余的空格吗？', note: '首尾空格会影响匹配。检查只读取内容，保留原始文字。',
        options: ['blank', 'spaces', 'length', 'distinct'], initial: ['blank', 'spaces'] };
  }
}

export const distributionRanges = ['小于 0', '等于 0', '0 至 1（不含两端）', '1 至不足 10', '10 至不足 100',
  '100 至不足 1,000', '1,000 至不足 10,000', '10,000 及以上'];
const numberPattern = /^[￥¥$]?[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?%?$/;
function numberValue(text: string) {
  if (!numberPattern.test(text)) return null;
  const value = Number(text.replace(/[￥¥$,%]/g, ''));
  return Number.isFinite(value) ? (text.endsWith('%') ? value / 100 : value) : null;
}

function dateValue(text: string) {
  const match = /^([1-9]\d{3})-(\d{1,2})-(\d{1,2})(?:[ T]((?:[01]\d|2[0-3]):[0-5]\d)(?::([0-5]\d)(?:\.(\d{1,6}))?)?)?$/.exec(text.replace(/\//g, '-'));
  if (!match) return null;
  const [, year, month, day, hm = '00:00', seconds = '00', fraction = ''] = match;
  const date = year + '-' + month.padStart(2, '0') + '-' + day.padStart(2, '0');
  const stamp = new Date(date + 'T00:00:00Z');
  if (!Number.isFinite(stamp.getTime()) || stamp.toISOString().slice(0, 10) !== date) return null;
  const decimals = fraction.replace(/0+$/, '');
  return date + ' ' + hm + ':' + seconds + (decimals ? '.' + decimals : '');
}

export function checkSample(rows: Record<string, unknown>[], field: string, checks: CheckName[]): CheckStats {
  const want = new Set(checks);
  if (!want.size || !rows.length || rows.some(row => !Object.prototype.hasOwnProperty.call(row, field))) throw new Error('缺少检查项或可用样本');
  const raw = rows.map(row => String(row[field] ?? ''));
  const texts = raw.map(text => text.replace(/^[ \t\n\r\f\v\u00a0\u3000]+|[ \t\n\r\f\v\u00a0\u3000]+$/g, ''));
  const filled = texts.filter(Boolean);
  const stats: CheckStats = { rows: rows.length };
  if (want.has('blank')) stats.blank = rows.length - filled.length;
  if (want.has('spaces')) stats.spaces = texts.filter((text, i) => text && raw[i] !== text).length;
  if (want.has('length')) {
    const lengths = filled.map(text => [...text].length);
    stats.shortest = lengths.length ? Math.min(...lengths) : null;
    stats.longest = lengths.length ? Math.max(...lengths) : null;
  }
  if (want.has('top') || want.has('distinct') || want.has('duplicates')) {
    const counts = new Map<string, number>();
    for (const text of filled) counts.set(text, (counts.get(text) ?? 0) + 1);
    if (want.has('distinct')) stats.distinct = counts.size;
    if (want.has('duplicates')) stats.duplicates = filled.length - counts.size;
    if (want.has('top')) {
      stats.nonEmpty = filled.length;
      stats.top = [...counts].sort(([a, countA], [b, countB]) => countB - countA || (a < b ? -1 : 1))
        .slice(0, 8).map(([value, count]) => ({ value, count }));
    }
  }
  if (want.has('zeroDash') || want.has('numberFormat') || want.has('dateFormat')) {
    stats.dash = filled.filter(text => text === '-').length;
  }
  if (want.has('dateFormat') || want.has('dateRange')) {
    const dates = filled.map(dateValue).filter((date): date is string => date !== null);
    if (want.has('dateFormat')) {
      stats.dates = dates.length;
      stats.invalidDates = filled.length - dates.length - (stats.dash ?? 0);
    }
    if (want.has('dateRange')) {
      stats.earliest = dates.length ? dates.reduce((a, b) => a < b ? a : b) : null;
      stats.latest = dates.length ? dates.reduce((a, b) => a > b ? a : b) : null;
    }
  }
  if (want.has('zeroDash')) stats.zero = filled.filter(text => /^[￥¥$]?[+-]?(?:(?:0+|0{1,3}(?:,000)+)(?:\.0*)?|\.0+)(?:[eE][+-]?[0-9]+)?%?$/.test(text)).length;
  if (want.has('numberFormat') || want.has('range') || want.has('median') || want.has('distribution')) {
    const numbers = filled.map(numberValue).filter((n): n is number => n !== null);
    if (want.has('numberFormat')) {
      stats.numbers = numbers.length;
      stats.invalidNumbers = filled.length - numbers.length - (stats.dash ?? 0);
    }
    if (want.has('range')) {
      stats.minimum = numbers.length ? Math.min(...numbers) : null;
      stats.maximum = numbers.length ? Math.max(...numbers) : null;
    }
    if (want.has('median')) {
      numbers.sort((a, b) => a - b);
      const i = Math.floor(numbers.length / 2);
      stats.median = !numbers.length ? null : numbers.length % 2 ? numbers[i] : numbers[i - 1] / 2 + numbers[i] / 2;
    }
    if (want.has('distribution')) {
      const bins = distributionRanges.map(() => 0);
      for (const n of numbers) bins[n < 0 ? 0 : n === 0 ? 1 : n < 1 ? 2 : n < 10 ? 3 : n < 100 ? 4 : n < 1000 ? 5 : n < 10000 ? 6 : 7]++;
      stats.distribution = bins;
    }
  }
  return stats;
}
