import { useCallback, useEffect, useRef } from 'react';
import { ApiResponseError } from './apiErrors';
import { createOperationKey, requestOperationCancel } from './operationApi';
import { isUnsuccessfulTerminalOperationStatus } from './operationStatus';
import { getWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export type LatestRequestLease = {
  controller: AbortController;
  operationKey?: string;
  userWorkspaceKey?: string;
  workspaceKey?: string;
};

export type StableMutationOutcome = 'succeeded' | 'known-failure' | 'unknown';

export function stableMutationFailureOutcome(error: unknown): StableMutationOutcome {
  if (!(error instanceof ApiResponseError) || error.status >= 500 || error.operation?.error?.requiresReview) return 'unknown';
  if (error.committed === false) return 'known-failure';
  if (isUnsuccessfulTerminalOperationStatus(error.operation?.status)) {
    return 'known-failure';
  }
  return 'unknown';
}

export function stableMutationErrorMessage(error: unknown, actionLabel: string): string {
  const detail = error instanceof Error && error.message ? ` 原因：${error.message}` : '';
  return `${actionLabel}结果尚未确认。请先刷新页面或相关列表核对；若仍未完成，可保持当前条件不变后重试。${detail}`;
}

export function useLatestRequest(localCancelOnly = false) {
  const leaseRef = useRef<LatestRequestLease | null>(null);
  const stableMutationRef = useRef<{ intentKey: string; operationKey: string } | null>(null);

  const cancel = useCallback(() => {
    const lease = leaseRef.current;
    leaseRef.current = null;
    if (!localCancelOnly && lease?.operationKey && lease.userWorkspaceKey && lease.workspaceKey) {
      void requestOperationCancel(lease.operationKey, {
        userWorkspaceKey: lease.userWorkspaceKey,
        workspaceKey: lease.workspaceKey,
      }).catch(() => undefined);
    }
    lease?.controller.abort();
  }, [localCancelOnly]);

  const createLease = useCallback((kind = '', operationKey = '', scope?: WorkspaceRequestScope): LatestRequestLease => {
    cancel();
    const requestScope = kind ? (scope ?? getWorkspaceRequestScope()) : undefined;
    const lease: LatestRequestLease = {
      controller: new AbortController(),
      operationKey: kind ? (operationKey || createOperationKey(kind)) : undefined,
      userWorkspaceKey: requestScope?.userWorkspaceKey,
      workspaceKey: requestScope?.workspaceKey,
    };
    leaseRef.current = lease;
    return lease;
  }, [cancel]);

  const begin = useCallback((kind = '', scope?: WorkspaceRequestScope): LatestRequestLease => {
    stableMutationRef.current = null;
    return createLease(kind, '', scope);
  }, [createLease]);

  const beginMutation = useCallback((kind: string, intentKey: string, scope = getWorkspaceRequestScope()): LatestRequestLease => {
    const normalizedIntent = `${scope.userWorkspaceKey}:${scope.workspaceKey}:${kind}:${intentKey}`;
    const operationKey = stableMutationRef.current?.intentKey === normalizedIntent
      ? stableMutationRef.current.operationKey
      : createOperationKey(kind);
    stableMutationRef.current = { intentKey: normalizedIntent, operationKey };
    return createLease(kind, operationKey, scope);
  }, [createLease]);

  const isCurrent = useCallback((lease: LatestRequestLease) => {
    return leaseRef.current === lease && !lease.controller.signal.aborted;
  }, []);

  const finish = useCallback((lease: LatestRequestLease) => {
    if (leaseRef.current === lease) leaseRef.current = null;
  }, []);

  const finishMutation = useCallback((lease: LatestRequestLease, outcome: StableMutationOutcome) => {
    if (
      outcome !== 'unknown'
      && lease.operationKey
      && stableMutationRef.current?.operationKey === lease.operationKey
    ) {
      stableMutationRef.current = null;
    }
    finish(lease);
  }, [finish]);

  const resetMutation = useCallback(() => {
    stableMutationRef.current = null;
  }, []);

  useEffect(() => cancel, [cancel]);

  return {
    begin,
    beginMutation,
    cancel,
    finish,
    finishMutation,
    isCurrent,
    resetMutation,
  };
}
