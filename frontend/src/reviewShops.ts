import type { ReviewReport } from './apparelApi';
import { display } from './apparelResults';

type Period = ReviewReport['metrics']['channelSellThrough'][string];
type Amount = number | null;

function quantities(row: Period | undefined, active: boolean) {
  return {
    name: row?.shopName ?? '',
    net: active ? row?.netSalesQty ?? null : null,
    sold: active ? row?.grossSalesQty ?? null : null,
    returned: active ? row?.returnedQty ?? null : null,
  };
}

function diff(a: Amount, b: Amount) {
  return a == null || b == null ? null : Number((a - b).toPrecision(15));
}

export function shopRows(report: ReviewReport) {
  const now = new Map(Object.entries(report.metrics.channelSellThrough));
  const then = new Map(Object.entries(report.previous.metrics.channelSellThrough));
  const rule = report.tracking?.shopAlerts;
  const alerts = new Map(rule?.items.map(row => [row.id, row]));
  const ids = new Set([...now.keys(), ...then.keys()]);
  return [...ids].map(id => {
    const a = quantities(now.get(id), report.review.hasActivity);
    const b = quantities(then.get(id), report.review.previousHasActivity);
    const name = (a.name !== id && a.name) || b.name || id;
    const reason = report.review.partial ? '交易日期覆盖不足' : a.net == null && b.net == null ? '两期缺少交易'
      : a.net == null ? '本期缺少交易' : b.net == null ? '前期缺少交易'
      : b.net === 0 ? '前期净销量为零' : b.net < 0 ? '前期净销量为负' : '';
    const alert = !reason && alerts.get(id);
    const delta = report.review.partial ? () => null : diff;
    const change = delta(a.net, b.net);
    const rate = !reason && b.net && change != null
      ? alert && alert.dropPct != null ? -alert.dropPct : change / b.net * 100 : null;
    const status = reason || (alert ? '预警' : rule ? '未触发' : '未设阈值');
    return { id, name, a, b, status, reason, alerted: Boolean(alert), change, rate,
      sold: delta(a.sold, b.sold), returns: delta(b.returned, a.returned) };
  }).sort((a, b) => {
    if ((a.change == null) !== (b.change == null)) return a.change == null ? 1 : -1;
    return (a.change ?? 0) - (b.change ?? 0) || a.id.localeCompare(b.id, 'zh-CN');
  });
}

export type ShopRow = ReturnType<typeof shopRows>[number];

export function shopGroups(rows: ShopRow[], query: string) {
  const key = query.trim().toLowerCase();
  const all = key ? rows.filter(r => [r.id, r.a.name, r.b.name].some(t => t.toLowerCase().includes(key))) : rows;
  return {
    全部: all,
    预警: all.filter(r => r.alerted),
    净销量减少: all.filter(r => r.change != null && r.change < 0),
    不计降幅: all.filter(r => r.reason),
  };
}

export function signedQty(value: Amount) {
  if (value == null) return '—';
  const magnitude = display(Math.abs(value));
  if (!value) return '0';
  return (value > 0 ? '+' : '−') + (magnitude === '0' ? '<0.0001' : magnitude);
}

export function changeRate(row: ShopRow, threshold?: number) {
  if (row.rate == null) return '—';
  // A rounded display value must never appear to contradict the server's decision.
  if (!row.alerted && row.rate < 0 && threshold && display(-row.rate) === display(threshold)) {
    return '降幅 <' + display(threshold) + '%';
  }
  return signedQty(row.rate) + '%';
}

export function shopCsv(report: ReviewReport, rows: ShopRow[]) {
  const { start, end } = report.analysisWindow;
  const data = rows.map(({ id, a, b, change, rate, status, sold, returns }) => ({
    店铺编号: id, 本期名称: a.name, 前期名称: b.name, 预警判断: status,
    前期净销量: b.net, 本期净销量: a.net, 净销量变化: change, '变化率（%）': rate,
    前期销售量: b.sold, 本期销售量: a.sold, 销售量变化: sold,
    前期退货量: b.returned, 本期退货量: a.returned, '退货影响（前期减本期）': returns,
    '降幅阈值（%）': report.tracking?.shopAlerts?.threshold ?? null, 单位: report.definition.units.unit || '原表单位',
    本期开始: start, 本期结束: end, 前期开始: report.previous.analysisWindow.start, 前期结束: report.previous.analysisWindow.end,
    计算任务: report.operation.operationKey,
  }));
  return { filename: '店铺净销量核对_' + start + '_' + end, columns: Object.keys(data[0] ?? {}), rows: data };
}
