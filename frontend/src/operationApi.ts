import { parseJsonResponse, request } from './apiClient';
import { isTerminalOperationStatus } from './operationStatus';
import type { OperationReceipt } from './types';

export type OperationScope = {
  userWorkspaceKey: string;
  workspaceKey: string;
};
export type OperationWaitOptions = { signal?: AbortSignal; timeoutMs?: number };

export function createOperationKey(kind: string): string {
  const prefix = kind.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'operation';
  const suffix = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '')
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  return `${prefix}-${suffix}`.slice(0, 128);
}

function scopeHeaders(scope: OperationScope): Headers {
  return new Headers({
    'X-BI-User-Workspace-Key': scope.userWorkspaceKey,
    'X-BI-Workspace-Key': scope.workspaceKey,
  });
}

export async function fetchOperationReceipt(
  operationKey: string,
  scope: OperationScope,
  signal?: AbortSignal,
): Promise<OperationReceipt> {
  const response = await request(`/api/operations/${encodeURIComponent(operationKey)}`, {
    headers: scopeHeaders(scope),
    signal,
  });
  const envelope = await parseJsonResponse<{
    operation: OperationReceipt | null;
    pendingRegistration?: boolean;
  }>(response, '读取操作状态失败');
  if (!envelope.operation) throw new Error('操作尚未注册');
  return envelope.operation;
}

export async function requestOperationCancel(
  operationKey: string,
  scope: OperationScope,
  signal?: AbortSignal,
): Promise<OperationReceipt | null> {
  const response = await request(`/api/operations/${encodeURIComponent(operationKey)}/cancel`, {
    method: 'POST',
    headers: scopeHeaders(scope),
    signal,
  });
  const envelope = await parseJsonResponse<{ operation: OperationReceipt | null }>(response, '取消操作失败');
  return envelope.operation;
}

function wait(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}

export async function cancelOperationAndWait(
  operationKey: string,
  scope: OperationScope,
  options: OperationWaitOptions = {},
): Promise<OperationReceipt | null> {
  options.signal?.throwIfAborted();
  let receipt = await requestOperationCancel(operationKey, scope, options.signal);
  if (!receipt) return null;
  const deadline = Date.now() + (options.timeoutMs ?? 6000);
  while (!isTerminalOperationStatus(receipt.status) && receipt.cancelRequested && Date.now() < deadline) {
    await wait(150);
    options.signal?.throwIfAborted();
    receipt = await fetchOperationReceipt(operationKey, scope, options.signal);
  }
  return receipt;
}
