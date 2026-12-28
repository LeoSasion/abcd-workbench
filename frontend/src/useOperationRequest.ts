import { useCallback, useEffect, useRef, useState } from 'react';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { ApiResponseError } from './apiErrors';
import { cancelOperationAndWait, fetchOperationReceipt } from './operationApi';
import { isActiveOperationStatus, isUnsuccessfulTerminalOperationStatus } from './operationStatus';
import type { OperationReceipt, OperationStatus } from './types';
import {
  stableMutationErrorMessage,
  stableMutationFailureOutcome,
  useLatestRequest,
  type LatestRequestLease,
  type StableMutationOutcome,
} from './useLatestRequest';

export type OperationRequestState = {
  status: OperationStatus;
  receipt: OperationReceipt | null;
  error: string;
  elapsedMs: number;
  outcomeUnknown: boolean;
  recoveredAfterUnknown: boolean;
};

const INITIAL_STATE: OperationRequestState = {
  status: 'idle',
  receipt: null,
  error: '',
  elapsedMs: 0,
  outcomeUnknown: false,
  recoveredAfterUnknown: false,
};

function statusFromError(error: unknown): OperationStatus {
  if (error instanceof ApiResponseError) {
    if (error.operation && isUnsuccessfulTerminalOperationStatus(error.operation.status)) return error.operation.status;
    if (error.code === 'OPERATION_CANCELED') return 'canceled';
    if (error.code === 'OPERATION_TIMED_OUT') return 'timed-out';
  }
  return 'failed';
}

export function useOperationRequest(kind: string, { localCancelOnly = false } = {}) {
  const latest = useLatestRequest(localCancelOnly);
  const [activeLease, setActiveLease] = useState<LatestRequestLease | null>(null);
  const startedAt = useRef(0);
  const [state, setState] = useState<OperationRequestState>(INITIAL_STATE);
  const active = isActiveOperationStatus(state.status);
  const missingReceiptPollsRef = useRef(0);
  const activeReadScope = useRef<WorkspaceRequestScope | undefined>(undefined);

  const start = useCallback((lease: LatestRequestLease) => {
    missingReceiptPollsRef.current = 0;
    setActiveLease(lease);
    startedAt.current = Date.now();
    setState({ ...INITIAL_STATE, status: 'running' });
    return lease;
  }, []);

  const begin = useCallback((scope?: WorkspaceRequestScope) => {
    activeReadScope.current = scope;
    return start(latest.begin(kind, scope));
  }, [kind, latest.begin, start]);

  const beginMutation = useCallback((intentKey: string) => {
    activeReadScope.current = undefined;
    return start(latest.beginMutation(kind, intentKey));
  }, [kind, latest.beginMutation, start]);

  const publishSettlement = useCallback((
    status: OperationStatus, receipt?: OperationReceipt | null, error = '', recoveredAfterUnknown = false,
  ) => {
    setState((current) => ({
      status,
      receipt: receipt ?? current.receipt,
      error,
      elapsedMs: receipt?.totalMs ?? receipt?.durationMs ?? current.elapsedMs,
      outcomeUnknown: false,
      recoveredAfterUnknown,
    }));
    setActiveLease(null);
  }, []);

  const complete = useCallback((lease: LatestRequestLease, receipt?: OperationReceipt | null) => {
    if (!latest.isCurrent(lease)) return false;
    publishSettlement('succeeded', receipt);
    latest.finishMutation(lease, 'succeeded');
    return true;
  }, [latest.finishMutation, latest.isCurrent, publishSettlement]);

  const fail = useCallback((lease: LatestRequestLease, error: unknown, fallback: string) => {
    if (!latest.isCurrent(lease)) return false;
    const receipt = error instanceof ApiResponseError ? error.operation : null;
    publishSettlement(statusFromError(error), receipt, error instanceof Error ? error.message : fallback);
    latest.finishMutation(lease, 'known-failure');
    return true;
  }, [latest.finishMutation, latest.isCurrent, publishSettlement]);

  const failMutation = useCallback((
    lease: LatestRequestLease,
    error: unknown,
    actionLabel: string,
  ): StableMutationOutcome => {
    if (!latest.isCurrent(lease)) return 'unknown';
    const outcome = stableMutationFailureOutcome(error);
    if (outcome === 'unknown') {
      setState((current) => ({
        ...current,
        status: 'running',
        receipt: error instanceof ApiResponseError ? error.operation ?? current.receipt : current.receipt,
        error: stableMutationErrorMessage(error, actionLabel),
        outcomeUnknown: true,
        recoveredAfterUnknown: false,
      }));
      return outcome;
    }
    fail(lease, error, `${actionLabel}失败`);
    return outcome;
  }, [fail, latest.isCurrent]);

  const abandon = useCallback(() => {
    latest.cancel();
    setActiveLease(null);
    startedAt.current = 0;
    setState(INITIAL_STATE);
  }, [latest.cancel]);

  const canPublish = useCallback((lease: LatestRequestLease) => {
    if (!latest.isCurrent(lease)) return false;
    const scope = activeReadScope.current;
    if (!scope || isCurrentWorkspaceRequestScope(scope)) return true;
    abandon();
    return false;
  }, [abandon, latest.isCurrent]);

  const cancel = useCallback(async () => {
    const lease = activeLease;
    if (!lease || !latest.isCurrent(lease)) return null;
    setState((current) => ({ ...current, status: 'canceling', error: '' }));
    const { operationKey, userWorkspaceKey, workspaceKey } = lease;
    const local = localCancelOnly || !operationKey || !userWorkspaceKey || !workspaceKey;
    let receipt: OperationReceipt | null;
    try {
      receipt = !local
        ? await cancelOperationAndWait(operationKey, { userWorkspaceKey, workspaceKey })
        : null;
    } catch (error) {
      if (!latest.isCurrent(lease)) return null;
      setState((current) => ({
        ...current,
        status: 'running',
        error: error instanceof Error ? `取消未确认：${error.message}` : '取消未确认，仍在等待服务端结果',
      }));
      return null;
    }
    if (!latest.isCurrent(lease)) return null;
    if (!receipt || isUnsuccessfulTerminalOperationStatus(receipt.status)) {
      publishSettlement(receipt?.status ?? (local ? 'stopped-locally' : 'cancel-accepted'), receipt,
        receipt?.status === 'failed' ? '' : '本次结果未应用');
      latest.finish(lease);
      lease.controller.abort();
    } else {
      // A successful operation can still be delivering its response body.
      setState((current) => ({
        ...current, receipt, status: receipt.status === 'succeeded' ? 'running' : receipt.status,
      }));
    }
    return receipt;
  }, [activeLease, latest.finish, latest.isCurrent, localCancelOnly, publishSettlement]);

  useEffect(() => {
    if (!activeLease || !active) return undefined;
    const timer = window.setInterval(() => setState((current) => ({ ...current, elapsedMs: Date.now() - startedAt.current })), 1000);
    return () => window.clearInterval(timer);
  }, [activeLease, active]);

  useEffect(() => {
    if (
      !activeLease?.operationKey
      || !activeLease.userWorkspaceKey
      || !activeLease.workspaceKey
      || !active
    ) return undefined;
    const lease = activeLease;
    const controller = new AbortController();
    let timer = 0;
    const currentLease = () => !controller.signal.aborted && latest.isCurrent(lease)
      && (!activeReadScope.current || isCurrentWorkspaceRequestScope(activeReadScope.current));
    const queryPolling = kind === 'table-query' || kind === 'relationship-query';
    const poll = async () => {
      if (!currentLease()) return;
      try {
        const receipt = await fetchOperationReceipt(lease.operationKey!, lease as Required<LatestRequestLease>, controller.signal);
        if (!currentLease()) return;
        missingReceiptPollsRef.current = 0;
        if (receipt.status === 'succeeded' && state.outcomeUnknown) {
          publishSettlement('succeeded', receipt, '', true);
          latest.finishMutation(lease, 'succeeded');
          return;
        }
        if (isUnsuccessfulTerminalOperationStatus(receipt.status)) {
          publishSettlement(receipt.status, receipt, receipt.error?.message);
          latest.finishMutation(lease, receipt.error?.requiresReview ? 'unknown' : 'known-failure');
          lease.controller.abort();
          return;
        }
        setState((current) => ({
          ...current,
          status: receipt.status === 'succeeded' ? 'running' : current.status === 'canceling' ? 'canceling' : receipt.status,
          receipt,
          elapsedMs: receipt.totalMs ?? receipt.durationMs,
        }));
      } catch {
        if (!currentLease()) return;
        if (state.outcomeUnknown && ++missingReceiptPollsRef.current >= 10) {
          setState((current) => ({ ...current, status: 'failed' }));
          latest.finishMutation(lease, 'unknown');
          setActiveLease(null);
          return;
        }
      }
      timer = window.setTimeout(poll, queryPolling ? 5000 : 500);
    };
    timer = window.setTimeout(poll, queryPolling ? 1500 : 650);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active, activeLease, kind, latest.finishMutation, latest.isCurrent, publishSettlement, state.outcomeUnknown]);

  return {
    ...state,
    active,
    begin,
    beginMutation,
    complete,
    completeMutation: complete,
    fail,
    failMutation,
    abandon,
    canPublish,
    cancel,
    reset: abandon,
    isCurrent: latest.isCurrent,
  };
}
