import { parseJsonResponse, postJson, request } from './apiClient';
import type { PersistentImportJob } from './importApi';
import type { PersistentImportJobStatus } from './importJobStatus';
import type { WorkspaceRequestScope } from './workspaceClient';

export type ImportUpdateIntent = { batchKey: string; tableKeys: string[]; replacesJobKey?: string };
export type ImportUpdateItem = {
  tableKey: string;
  jobKey: string;
  status: PersistentImportJobStatus | 'unplanned' | 'unknown';
};
export type ImportUpdateBatch = {
  batchKey: string;
  items: ImportUpdateItem[];
  completed: number;
  started: boolean;
  digest: string;
  canClose?: boolean;
  closed?: boolean;
  covered?: boolean;
  staleTables?: string[];
  requestKey?: string;
};

export type ImportReceipt = Pick<PersistentImportJob, 'userWorkspaceKey' | 'workspaceKey' | 'tableKey' | 'jobKey'
  | 'action' | 'status' | 'updatedAt' | 'message'> & { batchKey?: string };

export type UpdateGap = {
  gapKey: string;
  copied: boolean;
  tableKeys: string[];
  pendingTables: string[];
  reason?: string;
  batchKey?: string;
};
type CoverageProof = UpdateGap & { batchKey: string; digest: string };
export type CoverageConfirmation = CoverageProof & { requestKey: string };
type CoverageReply = WorkspaceRequestScope & {
  gaps?: UpdateGap[];
  preview?: CoverageProof;
  receipt?: CoverageConfirmation;
  committed?: boolean;
};
const coverageRoute = '/api/import-update-batches/coverage';

export async function readUpdateCoverage(scope: WorkspaceRequestScope, signal?: AbortSignal,
  gap?: UpdateGap, requestKey?: string) {
  const query = requestKey ? '?' + new URLSearchParams({ requestKey })
    : gap?.batchKey ? '?' + new URLSearchParams({ gapKey: gap.gapKey, batchKey: gap.batchKey }) : '';
  return parseJsonResponse<CoverageReply>(await request(coverageRoute + query,
    { signal, cache: 'no-store' }, undefined, { scope }), '更新缺口核对失败');
}

export async function confirmUpdateCoverage(scope: WorkspaceRequestScope, item: CoverageConfirmation, signal?: AbortSignal) {
  const { gapKey, batchKey, requestKey, digest } = item;
  return postJson<CoverageReply>(coverageRoute,
    { userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.workspaceKey,
      gapKey, batchKey, requestKey, digest, confirm: true },
    { requestScope: scope, signal }, '核对未完成');
}

// Unlike polling an active import, this route never starts or resumes work.
export async function readImportReceipt(scope: WorkspaceRequestScope, job: string, signal?: AbortSignal) {
  const url = '/api/import-jobs/' + encodeURIComponent(job) + '/receipt';
  return parseJsonResponse<ImportReceipt>(
    await request(url, { signal, cache: 'no-store' }, undefined, { scope }), '未能核对原任务');
}

export async function readImportUpdates(scope: WorkspaceRequestScope, key = '', signal?: AbortSignal) {
  const url = '/api/import-update-batches' + (key ? '?batchKey=' + encodeURIComponent(key) : '');
  const result = await parseJsonResponse<WorkspaceRequestScope & { batches: ImportUpdateBatch[] }>(
    await request(url, { signal, cache: 'no-store' }, undefined, { scope }), '读取多表更新失败');
  if (result.userWorkspaceKey !== scope.userWorkspaceKey || result.workspaceKey !== scope.workspaceKey
    || !Array.isArray(result.batches) || (key && (result.batches.length !== 1 || result.batches[0].batchKey !== key))) {
    throw new Error('未找到当前工作区的原批次，请核对批次号。');
  }
  return result.batches;
}

export async function closeImportUpdate(scope: WorkspaceRequestScope, batch: ImportUpdateBatch, requestKey: string, signal?: AbortSignal) {
  const result = await postJson<WorkspaceRequestScope & { batch: ImportUpdateBatch; committed: boolean }>(
    '/api/import-update-batches/close',
    { userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.workspaceKey,
      batchKey: batch.batchKey, digest: batch.digest, confirm: true, requestKey },
    { requestScope: scope, signal }, '结束多表更新失败');
  if (result.userWorkspaceKey !== scope.userWorkspaceKey || result.workspaceKey !== scope.workspaceKey
    || !result.committed || !result.batch?.closed || result.batch.requestKey !== requestKey
    || result.batch.digest !== batch.digest || result.batch.batchKey !== batch.batchKey) {
    throw new Error('未收到原批次结束回执。');
  }
  return result.batch;
}
