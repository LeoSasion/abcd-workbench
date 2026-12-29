import { parseJsonResponse, request } from './apiClient';
import type { OperationScope } from './operationApi';
import type { SavedPlan } from './apparelApi';
import type { Pending } from './reviewRecovery';
import type { ScopedRequestOptions } from './types';

type Options = ScopedRequestOptions & { requestScope: OperationScope };
export type Impact = { revision: string; impactKey: string; pending: number; closed: number; samples: number };

async function scoped<T>(response: Response, scope: OperationScope) {
  const result = await parseJsonResponse<T & OperationScope>(response);
  if (!scope.userWorkspaceKey || !scope.workspaceKey || result?.userWorkspaceKey !== scope.userWorkspaceKey
    || result.workspaceKey !== scope.workspaceKey) throw Error('复盘记录与当前工作区不符，请重新核对。');
  return result;
}

export async function readPlanAccess({ signal, requestScope: scope }: Options) {
  return scoped<SavedPlan & { memberKey: string; role: string; freshness: string }>(await request('/api/apparel-review-plan?access=1',
    { signal, cache: 'no-store' }, '核对方案权限失败', { scope }), scope);
}

export async function readPlanImpact({ signal, requestScope: scope }: Options) {
  return scoped<Impact>(await request('/api/apparel-review-history?impact=1',
    { signal, cache: 'no-store' }, '核对影响范围失败', { scope }), scope);
}

export async function readArchive<T>(params: URLSearchParams, { signal, requestScope: scope }: Options) {
  return scoped<T>(await request(`/api/apparel-review-history?${params}`,
    { signal, cache: 'no-store' }, '读取复盘历史失败', { scope }), scope);
}

export async function lookupReceipt(pending: Pending, { signal, requestScope: scope }: Options) {
  const result = await scoped<Pending & { status: string; eventKey?: string }>(await request(
    `/api/apparel-followup?${new URLSearchParams(pending)}`, { method: 'GET', signal, cache: 'no-store' },
    '核对回执失败', { scope }), scope);
  if (pending.requestKey !== result.requestKey || result.action !== pending.action) throw Error('回执与原请求不符。');
  return result.status === 'committed' && result.eventKey ? result.eventKey : undefined;
}
