import {
  getActiveUserWorkspaceKey,
  getActiveWorkspaceKey,
  getUserWorkspaceToken,
  WorkspaceSelectorError,
  type WorkspaceRequestScope,
} from './workspaceClient';
import { parseJsonResponse, type JsonContract } from './apiResponse';
import { batchTableQuery } from './tableQueryBatch';
import type { ScopedRequestOptions } from './types';

export { ApiResponseError } from './apiErrors';
export { hasNumbers, isObject, parseJsonResponse, type JsonContract } from './apiResponse';

export async function request(
  input: RequestInfo | URL,
  init?: RequestInit,
  fallbackLabel = '网络请求失败',
  { workspaceScope = 'full', scope }: { workspaceScope?: 'full' | 'user' | 'none'; scope?: WorkspaceRequestScope } = {},
): Promise<Response> {
  try {
    const headers = new Headers(init?.headers);
    if (workspaceScope !== 'none') {
      const requestUserWorkspaceKey = headers.get('X-BI-User-Workspace-Key') || (scope?.userWorkspaceKey ?? getActiveUserWorkspaceKey());
      if (!requestUserWorkspaceKey) throw new WorkspaceSelectorError('本地用户工作区选择已损坏，请重新选择');
      if (!headers.has('X-BI-User-Workspace-Key')) headers.set('X-BI-User-Workspace-Key', requestUserWorkspaceKey);
      const token = getUserWorkspaceToken(requestUserWorkspaceKey);
      if (token && !headers.has('X-BI-User-Workspace-Token')) headers.set('X-BI-User-Workspace-Token', token);
      if (workspaceScope === 'full') {
        const workspaceKey = headers.get('X-BI-Workspace-Key') || (scope?.workspaceKey ?? getActiveWorkspaceKey());
        if (!workspaceKey) throw new WorkspaceSelectorError('本地沙盒工作区选择已损坏，请重新选择');
        if (!headers.has('X-BI-Workspace-Key')) headers.set('X-BI-Workspace-Key', workspaceKey);
      }
    }
    const prepared = { ...init, headers };
    return await ((input === '/api/table-query' || input === '/api/relationship-query') && init?.method === 'POST'
      ? batchTableQuery(input, prepared, fetch)
      : fetch(input, prepared));
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new DOMException('请求已取消', 'AbortError');
    }
    if (error instanceof WorkspaceSelectorError) throw error;
    throw new Error(`${fallbackLabel}：请确认本地 BI 服务正在运行，或检查网络连接`);
  }
}

export async function postJson<T = unknown>(
  input: RequestInfo | URL,
  payload: unknown,
  options: ScopedRequestOptions & { headers?: HeadersInit } = {},
  fallbackLabel = '请求失败',
  contract?: JsonContract,
): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set('Content-Type', 'application/json');
  if (options.operationKey) headers.set('X-BI-Operation-Key', options.operationKey);
  const response = await request(input, {
    method: 'POST', headers,
    body: JSON.stringify(payload),
    signal: options.signal,
  }, fallbackLabel, { scope: options.requestScope });
  return parseJsonResponse<T>(response, fallbackLabel, contract);
}
