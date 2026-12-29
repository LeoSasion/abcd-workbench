import { postJson } from './apiClient';
import type { DailyReport } from './DecisionBrief';
import type { HeldPage } from './ReviewHeld';
import type { OperationReceipt, ScopedRequestOptions } from './types';

export type Days = 7 | 14 | 30;
type Amount = number | null;
type Path = ({ key: string; name: string } | null)[];
export type Target =
  | Pick<HeldPage, 'action' | 'group' | 'page'>
  | { action: 'trend'; days: Days }
  | { action: 'split'; path: Path; page: number }
  | { action: 'records'; path: Path; page: number; period: 'current' | 'previous' | 'day'; day?: string };
type Pair = {
  current: Amount; prior: Amount; delta: Amount; reason: string | null; currentDays: number; priorDays: number;
};
type Page = { page: number; pageSize: number; total: number };
export type Split = Page & {
  action: 'split'; dimension: string; next: string | null; rows: (Pair & { key: string; name: string })[];
  current: Amount; prior: Amount; eligible: number; movement: Amount; gap: Amount;
};
export type RecordsPage = Page & {
  action: 'records'; start: string; end: string; value: Amount; included: number;
  rows: { day: string; role: string; shop: string | null; product: string | null; host: string | null;
    document: string | null; detail: string | null; original: string | null; status: string | null;
    amount: Amount; exclusion: string | null; pending: boolean; unmatched: boolean; linked: boolean }[];
};
export type Trend = Pair & {
  action: 'trend'; days: Days; points: (Pair & { day: string; priorDay: string })[];
};
export type Result = (Trend | Split | RecordsPage | HeldPage) & { metric: string; operation: OperationReceipt };

export async function fetchReviewEvidence(report: DailyReport, metric: string, target: Target,
  options: ScopedRequestOptions): Promise<Result> {
  const input = 'path' in target ? { ...target, path: target.path.map(x => x?.key ?? null) } : target;
  const result = await postJson<Result>('/api/apparel-metrics', {
    bindings: report.bindings, evidence: report.decision.evidence, metric, ...input,
  }, options);
  const { operation: op } = result;
  if (op?.status !== 'succeeded' || op.operationKey !== options.operationKey
      || op.userWorkspaceKey !== report.operation.userWorkspaceKey
      || op.workspaceKey !== report.operation.workspaceKey || metric !== result.metric
      || (target.action === 'held' && (result.action !== 'held' || result.group !== target.group))
      || result.action !== target.action || (target.action === 'trend'
        ? result.action !== 'trend' || result.days !== target.days || result.points.length !== target.days
        : result.action === 'trend' || result.page !== target.page || result.rows.length > result.pageSize)) {
    throw Error('回执与当前复盘不一致。');
  }
  return result;
}
