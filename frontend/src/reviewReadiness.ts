import type { DailyReport } from './DecisionBrief';
import type { matchReportSources } from './apparelModel';
import { shiftDay } from './apparelModel';
import type { DashboardDataPayload } from './types';
import { tableInspector, type SourceCheck, type Finding } from './tableReadiness';

type Match = ReturnType<typeof matchReportSources>;

// Use the report's dates. Upload success alone cannot establish coverage.
function coverage(role: string, report: DailyReport): Finding | undefined {
  const { decision, review } = report;
  const expected = shiftDay(review.today, -1);
  const latest = role === 'orders' || role === 'sales' ? decision.latest?.[role]
    : role === 'inventorySnapshot' ? review.latestSnapshot : undefined;
  if (role === 'funds' && decision.invalidFunds) {
    return { status: '异常', note: '动账金额异常，流水无法完整核对。请检查金额列。' };
  }
  if (role === 'inventorySnapshot' && report.platform !== true && report.metrics.endingAvailableInventoryQty == null) {
    return { status: '缺失', note: '期末库存依据不足，请核对快照日期、经营仓和 SKU 覆盖。' };
  }
  const metric = role === 'orders' ? 'orderLines' : role === 'sales' ? 'refundAmount'
    : ['salesOutboundHeader', 'salesOutboundItem', 'aftersalesHeader', 'aftersalesItem'].includes(role)
      ? 'netSalesAmount' : undefined;
  const card = decision.cards.find(c => c.key === metric);
  if (card?.invalidDates || card?.rejected || card?.priorRejected) {
    return { status: '异常', note: card.invalidDates ? '存在无效业务日期，暂停比较。请核对日期列。'
      : '两期有排除记录，暂停比较。请核对店铺、单号和必填值。' };
  }
  if (card?.pendingRefunds || card?.priorPendingRefunds) {
    return { status: '待确认', note: '售后未结束或状态不明，暂不能比较退款。请核对末项状态。' };
  }
  if (latest === null) return { status: '缺失', note: '未找到已结束的业务日，请核对日期和导出范围。' };
  if (latest && latest < expected) {
    return { status: '过期', note: '最近记录为 ' + latest + '，未覆盖上海昨日。请核对导出截止日。' };
  }
  if (card?.shopScope?.excluded) {
    return { status: '业务待核', note: card.shopScope.excluded + ' 家店铺不满足两期比较条件，请核对交易日期与导出范围。' };
  }
  if (card?.currentOnlyShops || card?.priorOnlyShops) {
    return { status: '待确认', note: '两期交易店铺范围不同，暂停比较。请核对两次导出的店铺清单。' };
  }
  if (card && !card.comparable) {
    const dates = (window: DailyReport['analysisWindow']) =>
      window.start === window.end ? window.start : window.start + ' 至 ' + window.end;
    return { status: '待确认', note: '两期交易依据不足，暂停比较。请核对' +
      dates(report.previous.analysisWindow) + ' 和 ' + dates(report.analysisWindow) + ' 的有效记录。缺记录不能按零计算。' };
  }
  if (card?.unmatched || card?.noHost) {
    return { status: '待确认', note: card.unmatched ? '部分退款无法归属，请核对同店原单和商品标识。'
      : '部分订单无法归属主播，请核对达人 ID 和昵称。' };
  }
  return latest ? { status: '已更新', note: '最近业务日 ' + latest + '，请结合两期覆盖核对。' } : undefined;
}

export function sourceChecks(payload: DashboardDataPayload, match: Match, report?: DailyReport): SourceCheck[] {
  const inspect = tableInspector(payload, report);
  return match.inputs.map(({ name, key, selected, choices, closest, stale }) => {
    if (selected && match.duplicates.has(selected.key)) {
      return { name, status: '异常', note: '同一张表承担多个角色，请重新选表。' };
    }
    if (selected) return inspect(selected.key, name + ' · ' + selected.name, key, report && coverage(key, report));
    if (stale) return { name, status: '异常', note: '原表或字段已变化，暂停自动计算。请重新选表。' };
    if (choices.length) return { name, status: '待确认', note: '请在下方选择对应的业务表。' };
    if (closest) return { name, status: '缺失', table: closest.key,
      note: '「' + closest.name + '」缺少 ' + closest.missing.join('、') + '，请核对原表字段。' };
    return { name, status: '缺失', note: '未找到符合字段要求的表，补充来源后可计算。' };
  });
}
