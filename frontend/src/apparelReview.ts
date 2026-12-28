import type { ReviewMode, ReviewReport, Report } from './apparelApi';
import { display, reportCsv, reportFigures, reviewGap, scopeSummary, type ReportSource } from './apparelResults';
import { trackingFigures } from './reviewTracking';

export const modes: Record<ReviewMode, string> = {
  latest: '最近快照日', yesterday: '昨天', last7: '近 7 天',
};
function period({ start, end }: Report['analysisWindow']) {
  return start === end ? end : start + ' 至 ' + end;
}
function signed(value: number) {
  const text = display(value);
  return text === '-0' || text === '0' ? '0' : (value > 0 ? '+' : '') + text;
}
function movement(value: number, unit = '') {
  if (signed(value) === '0') return '持平';
  return (value < 0 ? '减少 ' : '增加 ') + display(Math.abs(value)) + (unit && unit !== '原表单位' ? ' ' + unit : '');
}
function shopChange(report: ReviewReport, unit: string) {
  let largest: { label: string; delta: number } | undefined;
  for (const { id, comparable, delta } of report.shopComparisons ?? []) {
    if (!comparable || delta == null) continue;
    const row = report.metrics.channelSellThrough[id];
    if (Math.abs(delta) > Math.abs(largest?.delta ?? 0)) {
      largest = { label: row.shopName && row.shopName !== id ? row.shopName + ' · ' + id : id, delta };
    }
  }
  return largest && signed(largest.delta) !== '0'
    ? '可比店铺中，「' + largest.label + '」净销量变化最大，较前期' + movement(largest.delta, unit) + '。'
    : '';
}

// Percentage points for rates, absolute differences for quantities and multiples.
// The raw values (including genuine zeros) also feed the two-period export.
export function reviewFigures(report: ReviewReport) {
  const { review, metrics: m, previous, operation } = report;
  const prior = { ...previous, operation };
  const { kpis, unit, currency } = reportFigures(report);
  const before = reportFigures(prior).kpis;
  const gap = reviewGap(review);
  const rows = kpis.map(([[label, current, units]], i) => {
    const old = before[i][0][1];
    const rate = units === '比例（1=100%）';
    const pause = (i === 1 ? reviewGap(review, 'netSalesQty') : gap) || (i >= 2 && review.stockPause);
    const change = pause || current == null || old == null ? null : (current - old) * (rate ? 100 : 1);
    const changeUnit = rate ? '个百分点' : units;
    return { label, current: display(current, units), previous: display(old, units), units: rate ? '%' : units,
      change, changeUnit, delta: change == null ? '不可比' : signed(change) + ' ' + changeUnit };
  });
  const current = period(report.analysisWindow), compare = period(previous.analysisWindow);
  const heading = '本期 ' + current + '　前期 ' + compare;
  const notes: string[] = [];
  if (review.stockPause) notes.push(review.stockPause + '，库存相关指标仅列实录值。');
  if (review.lagDays > 0) notes.push('本期结束日比昨天早 ' + review.lagDays + ' 天，请核对数据时效。');
  if (!review.lagDays && (!review.latestSnapshot || review.latestSnapshot < review.asOf)) notes.push('库存快照尚未更新至本期末，请核对库存数据。');
  if (!review.hasActivity || !review.previousHasActivity) {
    const missing = !review.hasActivity && !review.previousHasActivity ? '两期' : review.hasActivity ? '前期' : '本期';
    notes.push(missing + '未见有效销售或退货记录。请检查出库和售后数据，暂不判断销售变化。');
  } else if (gap) {
    notes.push(gap + '，请核对来源覆盖，暂停两期变化判断。');
  } else {
    const old = previous.metrics;
    if (rows[0].change != null && m.grossSalesAmount != null && old.grossSalesAmount != null && m.refundAmount != null && old.refundAmount != null) {
      notes.push('净销售额较前期' + movement(rows[0].change, currency) + '。销售额' + movement(m.grossSalesAmount - old.grossSalesAmount, currency)
        + '，退款额' + movement(m.refundAmount - old.refundAmount, currency) + '。');
    }
  }
  const scope = report.decision?.cards.map(scopeSummary).filter(Boolean) ?? [];
  notes.push(...scope);
  if (review.hasActivity && review.previousHasActivity && !reviewGap(review, 'shop')) {
    const shop = shopChange(report, unit);
    if (shop) notes.push(shop);
    if (!scope.length && report.shopNotice) notes.push(report.shopNotice);
  }
  if (!gap && m.netSalesAmount != null && m.netSalesAmount < 0) notes.push('本期退款额高于销售额，请核对跨期退货。');
  const diagnostics = [...report.diagnostics.map(d => '本期 · ' + d), ...prior.diagnostics.map(d => '前期 · ' + d)];
  const tracking = trackingFigures(report);
  const summary = ['经营复盘（上海时间）', heading, ...notes, ...(tracking?.lines ?? []),
    ...rows.map(r => r.label + '（' + r.units + '）　' + r.current + '，前期 ' + r.previous + '，变化 ' + r.delta),
    ...diagnostics, '计算任务 ' + operation.operationKey].join('\n');
  return { prior, current, compare, heading, notes, rows, diagnostics, summary, tracking };
}

export function reviewCsv(report: ReviewReport, sources: ReportSource[]) {
  const { prior, rows, notes, heading, tracking } = reviewFigures(report);
  const here = reportCsv(report, sources), there = reportCsv(prior, sources);
  const { start, end } = report.analysisWindow;
  const common = { 统计开始: start, 统计结束: end, 计算任务: report.operation.operationKey };
  const scopes = report.decision?.cards.flatMap(card => {
    const s = card.shopScope;
    if (!s) return [];
    const figures = { 实录差额: s.observed, 可比店前期: s.previous, 可比店本期: s.current,
      可比变化: s.change, 待核差额: s.gap, 可比变化率: s.rate };
    return Object.entries(figures).map(([label, value]) => ({ ...common, 期间: '复盘', 分组: '店铺范围',
      对象: card.label, 指标: label, 数值: value, 单位: label === '可比变化率' ? '比例（1=100%）' : card.unit,
      说明: '可比 ' + s.count + ' 家，待核 ' + s.excluded + ' 家。' + (card.pauseReason ?? '') }));
  }) ?? [];
  return {
    filename: '日常复盘_' + start + '_' + end,
    columns: ['期间', ...here.columns],
    rows: [
      ...notes.map(note => ({ ...common, 期间: '复盘', 分组: '摘要', 对象: heading, 说明: note })),
      ...scopes,
      ...(tracking?.evidence ?? []).map(row => ({ ...common, 期间: '复盘', ...row })),
      ...rows.map(r => ({ ...common, 期间: '复盘', 分组: '变化', 对象: heading, 指标: r.label, 数值: r.change,
        单位: r.changeUnit, 说明: r.change == null ? '不可比' : '本期减前期' })),
      ...here.rows.map(row => ({ 期间: '本期', ...row })),
      ...there.rows.map(row => ({ 期间: '前期', ...row })),
    ],
  };
}
