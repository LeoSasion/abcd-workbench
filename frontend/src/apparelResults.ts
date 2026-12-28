import type { Report, ReviewReport } from './apparelApi';

export type ReportSource = [role: string, table: string, rows: number | null];
type Amount = number | null;
export type BreakdownRow = [string, ...(string | Amount)[]];
export type Sort = { column: number; descending: boolean };
type Figure = [label: string, value: Amount, unit: string];
type Kpi = [figure: Figure, first: Figure, second: Figure, operator: string];
type Table = { title: string; heads: string[]; units: string[]; rows: [string, ...Amount[]][] };

const rate = '比例（1=100%）';
const fmt = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 4 });
export const display = (n: Amount, unit?: string) => n == null ? '—'
  : unit === rate ? fmt.format(100 * n) + '%' : fmt.format(n);
export const reviewGap = (r: ReviewReport['review'], metric = 'netSalesAmount') =>
  (metric === 'shop' ? r.shopPause : r.pauses?.[metric])
  || (r.shopCoverageChanged ? '两期店铺范围不同' : r.partial ? '交易日期覆盖不足' : '');

export function scopeSummary(card: import('./DecisionBrief').DecisionCard) {
  const s = card.shopScope;
  if (!s?.excluded) return '';
  const matched = s.count ? '可比 ' + s.count + ' 家，前期 ' + display(s.previous) + '，本期 ' + display(s.current)
    + '，可比变化 ' + display(s.change) + (s.rate == null ? '（前期非正）' : '（' + display(s.rate, rate) + '）')
    : '无可比店铺';
  return card.label + '（' + (card.unit || '原表单位') + '）实录差额 ' + display(s.observed) + '。'
    + matched + '。待核 ' + s.excluded + ' 家，待核差额 ' + display(s.gap) + '。';
}

export function visibleRows(rows: BreakdownRow[], query: string, sort?: Sort) {
  const term = query.trim().toLowerCase();
  const matches = rows.filter(([name]) => name.toLowerCase().includes(term));
  if (!sort) return matches;
  const { column, descending } = sort;
  return matches.sort((a, b) => {
    const x = a[column], y = b[column];
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    const delta = typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), 'zh-CN');
    return descending ? -delta : delta;
  });
}

// Display and export use the same projection of one completed server calculation.
export function reportFigures({ metrics: m, definition: d }: Report) {
  const { currency = '原币', unit = '原表单位' } = d.units;
  const net: Figure = ['净销量', m.netSalesQty, unit];
  const kpis: Kpi[] = [
    [['净销售额', m.netSalesAmount, currency], ['销售额', m.grossSalesAmount, currency], ['退款额', m.refundAmount, currency], '−'],
    [net, ['销售量', m.grossSalesQty, unit], ['退货量', m.returnedQty, unit], '−'],
    [['动销率', m.dynamicSalesRate, rate], ['动销 SKU', m.movingSkuCount, '个'], ['可售 SKU', m.eligibleSkuCount, '个'], '/'],
    [['公司售罄率', m.companySellThroughRate, rate], net, ['可供销售', m.companySellThroughDenominator, unit], '/'],
    [['库销比', m.stockSalesRatio, '倍'], ['期末可售', m.endingAvailableInventoryQty, unit], ['近 30 天净销量', m.last30NetSalesQty, unit], '/'],
    [['库存周转率', m.inventoryTurnoverRate, '次'], ['净销售成本', m.netSalesCost, currency], ['平均库存成本', m.averageInventoryCost, currency], '/'],
  ];
  const tables: Table[] = [
    { title: '期间对比', heads: ['日期', '销售量', '退货量', '净销量', '净销售额', '净销售成本'],
      units: [unit, unit, unit, currency, currency],
      rows: Object.entries(m.windows).map(([k, r]) => [k.replace('/', ' 至 '), r.grossSalesQty, r.returnedQty, r.netSalesQty, r.netSalesAmount, r.netSalesCost]) },
    { title: '店铺售罄', heads: ['店铺', '调入', '调出', '净销量', '可供销售', '售罄率'],
      units: [unit, unit, unit, unit, rate],
      rows: Object.entries(m.channelSellThrough).map(([k, r]) => [r.shopName && r.shopName !== k ? r.shopName + ' · ' + k : k, r.transferInQty, r.transferOutQty, r.netSalesQty, r.sellThroughDenominator, r.sellThroughRate]) },
    { title: '仓库库存', heads: ['仓库', '期末可售', '近 30 天净销量', '库销比'], units: [unit, unit, '倍'],
      rows: Object.entries(m.warehouseDrilldown).map(([k, r]) => [k, r.endingAvailableInventoryQty, r.netSalesQty, r.stockSalesRatio]) },
  ];
  const notes = [
    `期初快照 ${d.openingSnapshot}　期末快照 ${d.endingSnapshot}　库销比销售期从 ${d.stockSalesStart} 起`,
    d.sales, d.returns, d.eligible, d.company, d.shop, d.cost, d.lateData, `平均库存成本计算方法　${d.averageInventoryMethod}`,
  ];
  return { kpis, tables, notes, currency, unit };
}

export function reportCsv(report: Report, sources: ReportSource[]) {
  const { kpis, tables, notes } = reportFigures(report);
  const { start, end } = report.analysisWindow;
  const rows: Record<string, unknown>[] = [];
  function add(group: string, subject: string, figure?: Figure, note = '') {
    rows.push({ 统计开始: start, 统计结束: end, 分组: group, 对象: subject, 指标: figure?.[0],
      数值: figure?.[1], 单位: figure?.[2], 说明: figure && figure[1] == null ? '无法计算' : note, 计算任务: report.operation.operationKey });
  }
  for (const [value, first, second, op] of kpis) {
    add('总体', '公司', value, first[0] + ' ' + op + ' ' + second[0]);
    add('计算依据', value[0], first);
    add('计算依据', value[0], second);
  }
  for (const { title, heads, units, rows } of tables) {
    for (const [key, ...values] of rows) values.forEach((v, i) => add(title, key, [heads[i + 1], v, units[i]]));
  }
  report.diagnostics.forEach(note => add('数据提示', '', undefined, note));
  sources.forEach(([role, table, count]) => add('数据来源', role, ['来源总行数', count, '行'], table));
  notes.forEach(note => add('口径', '', undefined, note));
  return { filename: `经营分析_${start}_${end}`, columns: Object.keys(rows[0]), rows };
}
