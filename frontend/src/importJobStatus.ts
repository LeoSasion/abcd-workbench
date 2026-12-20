import type { WorkspaceRequestScope } from './workspaceClient';

// Reconcile reads only. The server owns writes. A sealed preview can still advance.
const states = {
  staging: { group: 'active', order: 0 },
  planning: { group: 'active', order: 1 },
  'preview-ready': { group: 'preview', order: 2 },
  committing: { group: 'active', order: 3 },
  succeeded: { group: 'success', order: 4 },
  failed: { group: 'failed', order: 4 },
  'preview-stale': { group: 'failed', order: 4 },
  canceled: { group: 'canceled', order: 4 },
} as const;

export type PersistentImportJobStatus = keyof typeof states;
type Group = (typeof states)[PersistentImportJobStatus]['group'];

function isJobStatus(value: string): value is PersistentImportJobStatus {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(states, value);
}

export function importJobGroup(status: string): Group | 'unknown' {
  if (status === 'running') return 'active';
  if (status === 'success') return 'success';
  return isJobStatus(status) ? states[status].group : 'unknown';
}

export function importJobStopsPolling(status: PersistentImportJobStatus): boolean {
  return isJobStatus(status) && states[status].group !== 'active';
}

export function importJobIsTerminal(status: PersistentImportJobStatus): boolean {
  return status !== 'preview-ready' && importJobStopsPolling(status);
}

type JobReceipt = WorkspaceRequestScope & { jobKey: string; status: string };

export function checkImportJobReceipt(job: JobReceipt, scope?: WorkspaceRequestScope, jobKey?: string): void {
  if (typeof job?.jobKey !== 'string' || !job.jobKey.trim() || !job.userWorkspaceKey || !job.workspaceKey
    || (jobKey !== undefined && job.jobKey !== jobKey)
    || (scope && (job.userWorkspaceKey !== scope.userWorkspaceKey || job.workspaceKey !== scope.workspaceKey))) {
    throw new Error('导入回执与当前任务或工作区不匹配，请到原工作区核对任务。');
  }
  if (!isJobStatus(job.status)) throw new Error('无法识别导入进度，请到任务中心核对原任务。');
}

export function shouldApplyJobUpdate(
  listed: { status: string; updatedAt: string },
  update: { status: PersistentImportJobStatus; updatedAt: string },
  source: 'poll' | 'detail' = 'poll',
): boolean {
  if (!isJobStatus(listed.status) || !isJobStatus(update.status)) return false;
  if (source === 'poll' && importJobIsTerminal(listed.status)) return false;
  return states[update.status].order > states[listed.status].order
    || (update.status === listed.status && update.updatedAt >= listed.updatedAt);
}
