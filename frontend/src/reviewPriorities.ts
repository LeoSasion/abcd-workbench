import type { DailyReport, DecisionCard } from './DecisionBrief';

export function reviewRate(c: DecisionCard) {
  return c.comparable && c.delta != null && c.previous != null && c.previous > 0
    ? c.delta / c.previous : null;
}

function gap(c: DecisionCard) {
  if (c.pauseReason) return c.pauseReason;
  if (c.invalidDates) return '全表有日期异常';
  if (c.rejected || c.priorRejected) return '有重复、缺键或异常记录';
  if (c.pendingRefunds || c.priorPendingRefunds) return '有售后未结束或状态不明';
  if (c.currentOnlyShops || c.priorOnlyShops) return '两期店铺范围不同';
  return '记录或日期覆盖不足';
}

function priority(c: DecisionCard, lag: number) {
  const level = lag || !c.comparable ? 'check' : c.adverse ? 'risk' : 'ok';
  const note = lag ? c.label + '先核对更新日 · 距上海昨日 ' + lag + ' 天'
    : !c.comparable ? c.label + '暂不可比，请先核对数据 · ' + gap(c)
    : c.adverse ? c.label + (c.key === 'refundAmount' ? '上升，优先检查退款商品' : '下降，优先检查商品和店铺')
    : c.label + (c.delta === 0 ? '两期持平' : '本期未见不利变化');
  return { ...c, level, note } as const;
}

// Amounts in one report share a verified currency. Counts and quantities
// are a separate class and never compete with the monetary delta.
const amount = (c: DecisionCard) => Number(c.key === 'netSalesAmount' || c.key === 'refundAmount');
const impact = (c: DecisionCard) => c.comparable ? Math.abs(c.delta ?? 0) : 0;

export function reviewPriorities(report: DailyReport) {
  return report.decision.cards.map(c => priority(c, report.review.lagDays))
    .sort((a, b) => Number(a.comparable) - Number(b.comparable)
      || Number(b.adverse) - Number(a.adverse)
      || amount(b) - amount(a)
      || impact(b) - impact(a)
      || Math.abs(reviewRate(b) ?? 0) - Math.abs(reviewRate(a) ?? 0));
}

export function reviewBasis(report: DailyReport, card: DecisionCard, names: Record<string, string>) {
  const order = card.key === 'orderLines', refund = card.key === 'refundAmount';
  const roles = report.platform ? [order ? 'orders' : 'sales', ...(!order ? ['orders'] : []), 'funds']
    : ['salesOutboundHeader', 'salesOutboundItem', 'aftersalesHeader', 'aftersalesItem'];
  const tables = roles.filter(k => report.bindings[k]).map(k => names[k] || report.bindings[k]).join('、');
  const rule = report.platform
    ? order ? '按提交日统计店内唯一子订单，含未支付和取消。'
      : '按申请日统计店内唯一售后单，仅计末项状态为退款成功的退商品金额。处理进度会影响往期值。'
    : refund ? '按售后确认日统计退货退款明细中为正的实际退款。有效销售行供核对覆盖，贡献为零。'
    : '按完成日统计已确认且已发货的销售出库，扣除已确认的退货退款。'
      + (card.key === 'netSalesQty' ? '按明细数量相减。' : '按出库金额减实际退款。');
  return { tables, rule };
}

export function platformReviewCsv(report: DailyReport, names: Record<string, string>, current: string, prior: string) {
  const { cards, issues, notes = [] } = report.decision;
  const { days, lagDays } = report.review;
  const overall = [...issues.filter(i => !i.includes('示例')), ...notes, '按业务日统计，非到账口径'].join('。');
  const columns = ['项目', '单位', '本期', '本期值', '前期', '前期值', '变化', '核对提示',
    '来源表', '记录覆盖', '统计口径', '整体提示', '计算任务', '实录差额', '可比店数', '可比店前期',
    '可比店本期', '可比变化', '可比变化率（1=100%）', '待核店数', '待核差额'];
  const rows = cards.map(c => {
    const { tables, rule } = reviewBasis(report, c, names);
    const scope = c.shopScope;
    return { 项目: c.label, 单位: c.unit, 本期: current, 本期值: c.value, 前期: prior, 前期值: c.previous,
      变化: c.comparable ? c.delta : null, 核对提示: priority(c, lagDays).note, 来源表: tables,
      记录覆盖: `本期 ${c.currentDays ?? 0}/${days} 天，前期 ${c.priorDays ?? 0}/${days} 天`,
      统计口径: rule, 整体提示: overall, 计算任务: report.operation.operationKey,
      实录差额: scope?.observed, 可比店数: scope?.count, 可比店前期: scope?.previous, 可比店本期: scope?.current,
      可比变化: scope?.change, '可比变化率（1=100%）': scope?.rate, 待核店数: scope?.excluded, 待核差额: scope?.gap };
  });
  return { columns, rows };
}
