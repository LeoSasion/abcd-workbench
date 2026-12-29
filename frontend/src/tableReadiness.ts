import type { DailyReport } from './DecisionBrief';
import { importJobGroup } from './importJobStatus';
import { formatJobTime } from './importJobModel';
import type { DashboardDataPayload, ImportJobLog } from './types';

type Status = '已更新' | '缺失' | '过期' | '异常' | '待确认' | '业务待核';
export type Finding = { status: Status; note: string; jobs?: string[]; batch?: boolean };
export type SourceCheck = Finding & { name: string; table?: string; receipt?: string; count?: number };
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

export function tableInspector(payload: DashboardDataPayload, report?: DailyReport) {
  const jobs = receipts(payload);
  return function inspect(table: string, name: string, role?: string, coverage?: Finding): SourceCheck {
    const last = jobs.get(table);
    const count = role && report ? report.rowCounts[role] ?? undefined : payload.summary.tableCounts?.[table];
    const pending = report?.decision.pendingUpdates?.filter(item => item.tableKey === table);
    if (pending?.length) {
      const jobs = [...new Set(pending.map(item => item.jobKey).filter(Boolean))];
      return { name, table, count, status: '待确认', jobs, batch: true, note: '同批更新未齐，请先核对原任务。'
        + (pending.some(item => !item.jobKey)
          ? '部分任务不可见。请原操作者核对，副本或人员变更时由所有者在文件导入中核对本沙盒的更新缺口。' : '') };
    }
    const issue = jobIssue(last);
    const receipt = last && !issue ? formatJobTime(last.time) : undefined;
    const evidence = count === 0 ? { status: '缺失' as const, note: '表内没有记录，请核对导出范围和写入目标。' }
      : coverage;
    if (issue) return { name, table, count, ...issue,
      note: issue.note + (evidence && evidence.status !== '已更新' ? evidence.note : '') };
    if (evidence) return { name, table, count, receipt, ...evidence,
      status: receipt && evidence.status === '待确认' ? '业务待核' : evidence.status };
    return last && last.time
      ? { name, table, count, receipt, status: '已更新', note: '有成功导入回执，仍需核对业务覆盖。' }
      : { name, table, count, status: '待确认', note: '近期任务无可核对的成功时间，请查看原表。' };
  };
}

export function tableChecks(payload: DashboardDataPayload) {
  const inspect = tableInspector(payload);
  return payload.config.navigation.flatMap(t => t.type === 'table' && t.tableKey
    ? [inspect(t.tableKey, t.name)] : []);
}
