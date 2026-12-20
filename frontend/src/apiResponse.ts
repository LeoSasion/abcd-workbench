import { ApiResponseError } from './apiErrors';
import { isOperationReceiptStatus } from './operationStatus';
import type { OperationReceipt } from './types';

export type JsonContract = (value: unknown) => boolean;
export const isObject = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value));
export const hasNumbers = (value: Record<string, unknown>, keys: string[]) => keys.every((key) => typeof value[key] === 'number');

function parseOperationReceipt(value: unknown): OperationReceipt | null {
  // Error envelopes retain the existing non-queued receipt contract.
  if (!isObject(value) || value.status === 'queued' || !isOperationReceiptStatus(value.status)) return null;
  if (
    typeof value.operationKey !== 'string'
    || typeof value.userWorkspaceKey !== 'string'
    || typeof value.workspaceKey !== 'string'
    || typeof value.kind !== 'string'
    || typeof value.stage !== 'string'
    || (value.progress !== null && typeof value.progress !== 'number')
    || typeof value.message !== 'string'
    || typeof value.startedAt !== 'string'
    || (value.finishedAt !== null && typeof value.finishedAt !== 'string')
    || typeof value.durationMs !== 'number'
    || typeof value.timeoutSeconds !== 'number'
    || typeof value.cancelRequested !== 'boolean'
    || typeof value.cancelable !== 'boolean'
    || !isObject(value.result)
  ) return null;
  let operationError: OperationReceipt['error'] = null;
  if (value.error !== null) {
    if (!isObject(value.error) || typeof value.error.code !== 'string' || typeof value.error.message !== 'string') return null;
    operationError = { code: value.error.code, message: value.error.message };
    if (typeof value.error.retryable === 'boolean') operationError.retryable = value.error.retryable;
    if (typeof value.error.requiresReview === 'boolean') operationError.requiresReview = value.error.requiresReview;
  }
  return {
    operationKey: value.operationKey,
    userWorkspaceKey: value.userWorkspaceKey,
    workspaceKey: value.workspaceKey,
    kind: value.kind,
    status: value.status,
    stage: value.stage,
    progress: value.progress,
    message: value.message,
    startedAt: value.startedAt,
    finishedAt: value.finishedAt,
    durationMs: value.durationMs,
    timeoutSeconds: value.timeoutSeconds,
    cancelRequested: value.cancelRequested,
    cancelable: value.cancelable,
    error: operationError,
    result: value.result,
  };
}

export async function parseJsonResponse<T = unknown>(response: Response, fallbackLabel = '请求失败', contract?: JsonContract): Promise<T> {
  const rawText = await response.text();
  let data: unknown = null;
  if (rawText.trim()) {
    try {
      data = JSON.parse(rawText);
    } catch {
      const statusText = response.statusText ? ` ${response.statusText}` : '';
      if (!response.ok) throw new Error(`${fallbackLabel}：${response.status}${statusText}`);
      throw new Error('服务器返回了无法解析的数据');
    }
  }
  if (!response.ok) {
    const errorPayload = isObject(data) ? data : {};
    const errorMessage = 'error' in errorPayload ? String(errorPayload.error || '') : '';
    const statusText = response.statusText ? ` ${response.statusText}` : '';
    throw new ApiResponseError(
      errorMessage || `${fallbackLabel}：${response.status}${statusText}`,
      String(errorPayload.code || ''),
      parseOperationReceipt(errorPayload.operation),
      response.status,
      typeof errorPayload.committed === 'boolean' ? errorPayload.committed : null,
    );
  }
  const result = data ?? {};
  if (contract && !contract(result)) throw new Error(`${fallbackLabel}：服务响应结构不符合预期`);
  return result as T;
}
