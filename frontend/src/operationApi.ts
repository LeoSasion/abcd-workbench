import { parseJsonResponse, request } from './apiClient';
import { isOperationReceiptStatus, isTerminalOperationStatus } from './operationStatus';
import type { OperationReceipt } from './types';

export type OperationScope = import('./workspaceClient').WorkspaceRequestScope;
export type OperationWaitOptions = { signal?: AbortSignal; timeoutMs?: number };

type OperationResponse = {
  operation: OperationReceipt | null;
  pendingRegistration?: boolean;
  cancelAccepted?: boolean;
};

export function createOperationKey(kind: string): string {
  const prefix = kind.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '') || 'operation';
  const suffix = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
    ? crypto.randomUUID().replace(/-/g, '')
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  return `${prefix}-${suffix}`.slice(0, 128);
}

function ownedReceipt(operation: OperationReceipt, key: string, scope: OperationScope): OperationReceipt {
  if (!operation || !isOperationReceiptStatus(operation.status) || operation.operationKey !== key
    || operation.userWorkspaceKey !== scope.userWorkspaceKey || operation.workspaceKey !== scope.workspaceKey) {
    throw new Error('操作回执与当前任务或工作区不匹配');
  }
  return operation;
}

export async function fetchOperationReceipt(
  operationKey: string,
  scope: OperationScope,
  signal?: AbortSignal,
): Promise<OperationReceipt> {
  const response = await request(`/api/operations/${encodeURIComponent(operationKey)}`, { signal }, undefined, { scope });
  const envelope = await parseJsonResponse<OperationResponse>(response, '读取操作状态失败');
  if (!envelope.operation) throw new Error('操作尚未注册');
  return ownedReceipt(envelope.operation, operationKey, scope);
}

export async function requestOperationCancel(
  operationKey: string,
  scope: OperationScope,
  signal?: AbortSignal,
): Promise<OperationReceipt | null> {
  const response = await request(`/api/operations/${encodeURIComponent(operationKey)}/cancel`, {
    method: 'POST',
    signal,
  }, undefined, { scope });
  const envelope = await parseJsonResponse<OperationResponse>(response, '取消操作失败');
  if (envelope.operation === null && envelope.pendingRegistration === true && envelope.cancelAccepted === true) return null;
  if (!envelope.operation) throw new Error('尚未收到取消回执');
  return ownedReceipt(envelope.operation, operationKey, scope);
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
