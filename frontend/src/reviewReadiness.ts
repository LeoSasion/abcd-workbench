import type { DailyReport } from './DecisionBrief';
import type { matchReportSources } from './apparelModel';
import { shiftDay } from './apparelModel';
import { importJobGroup } from './importJobStatus';
import { formatJobTime } from './importJobModel';
import type { DashboardDataPayload, ImportJobLog } from './types';

type Status = '已更新' | '缺失' | '过期' | '异常' | '待确认' | '业务待核';
type Finding = { status: Status; note: string; jobs?: string[] };
export type SourceCheck = Finding & { name: string; table?: string; receipt?: string; count?: number };
type Match = ReturnType<typeof matchReportSources>;
type Job = { time: string; job: ImportJobLog };

// The job list merges durable tasks and older import receipts. Its order does
// not establish the last write. An unfinished task must not look successful.
function receipts({ config, workspace }: DashboardDataPayload) {
  const latest = new Map<string, Job>();
  if (!workspace?.userWorkspaceKey || !workspace.key) return latest;
  for (const job of config.importJobs ?? []) {
    const scope = job.requestScope;
    if (!job.tableKey || (scope && (scope.userWorkspaceKey !== workspace.userWorkspaceKey
      || scope.workspaceKey !== workspace.key))) continue;
    const time = job.committedAt || job.updatedAt || job.createdAt || '';
    const prior = latest.get(job.tableKey);
    if (!prior || time > prior.time || (time === prior.time && importJobGroup(job.status) !== 'success')) {
      latest.set(job.tableKey, { job, time });
    }
  }
  return latest;
}

function jobIssue(last?: Job): Finding | undefined {
  if (!last) return;
  const state = importJobGroup(last.job.status);
  if (state === 'success') return;
  const jobs = last.job.jobKey ? [last.job.jobKey] : [];
  if (state === 'failed') return { status: '异常', jobs,
    note: last.job.status === 'preview-stale' ? '预演已失效，请重新核对变化。' : '导入失败，请在原任务中检查原因。' };
  const note = state === 'preview' ? '预演尚未写入，请核对原任务。'
    : state === 'active' ? '更新进行中，等回执明确后再复盘。'
    : state === 'canceled' ? '最近一次更新已取消，请核对现有数据。'
    : '写入结果未确认，请核对原任务，避免重复更新。';
  return { status: '待确认', jobs, note };
}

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

export function sourceChecks(payload: DashboardDataPayload, match?: Match, report?: DailyReport): SourceCheck[] {
  const jobs = receipts(payload);
  function inspect(table: string, name: string, role?: string): SourceCheck {
    const last = jobs.get(table);
    const count = role && report ? report.rowCounts[role] ?? undefined : payload.summary.tableCounts?.[table];
    const pending = report?.decision.pendingUpdates?.filter(item => item.tableKey === table);
    if (pending?.length) {
      const jobs = [...new Set(pending.map(item => item.jobKey).filter(Boolean))];
      return { name, table, count, status: '待确认', jobs, note: '同批更新未齐，请先核对原任务。'
        + (pending.some(item => !item.jobKey)
          ? '部分任务不可见。请原操作者核对，副本或人员变更时由所有者在文件导入中核对本沙盒的更新缺口。' : '') };
    }
    const issue = jobIssue(last);
    const receipt = last && !issue ? formatJobTime(last.time) : undefined;
    const evidence = count === 0 ? { status: '缺失' as const, note: '表内没有记录，请核对导出范围和写入目标。' }
      : role && report ? coverage(role, report) : undefined;
    if (issue) return { name, table, count, ...issue,
      note: issue.note + (evidence && evidence.status !== '已更新' ? evidence.note : '') };
    if (evidence) return { name, table, count, receipt, ...evidence,
      status: receipt && evidence.status === '待确认' ? '业务待核' : evidence.status };
    return last && last.time
      ? { name, table, count, receipt, status: '已更新', note: '有成功导入回执，仍需核对业务覆盖。' }
      : { name, table, count, status: '待确认', note: '近期任务无可核对的成功时间，请查看原表。' };
  }
  if (!match) return payload.config.navigation.flatMap(t => t.type === 'table' && t.tableKey
    ? [inspect(t.tableKey, t.name)] : []);
  return match.inputs.map(({ name, key, selected, choices, closest, stale }) => {
    if (selected && match.duplicates.has(selected.key)) {
      return { name, status: '异常', note: '同一张表承担多个角色，请重新选表。' };
    }
    if (selected) return inspect(selected.key, name + ' · ' + selected.name, key);
    if (stale) return { name, status: '异常', note: '原表或字段已变化，暂停自动计算。请重新选表。' };
    if (choices.length) return { name, status: '待确认', note: '请在下方选择对应的业务表。' };
    if (closest) return { name, status: '缺失', table: closest.key,
      note: '「' + closest.name + '」缺少 ' + closest.missing.join('、') + '，请核对原表字段。' };
    return { name, status: '缺失', note: '未找到符合字段要求的表，补充来源后可计算。' };
  });
}
