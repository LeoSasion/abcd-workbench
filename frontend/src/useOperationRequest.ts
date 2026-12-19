import { useCallback, useEffect, useRef, useState } from 'react';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { ApiResponseError } from './apiErrors';
import { cancelOperationAndWait, fetchOperationReceipt } from './operationApi';
import { isUnsuccessfulTerminalOperationStatus } from './operationStatus';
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
    if (error.operation?.status) return error.operation.status;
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

  const publishSettlement = useCallback((status: OperationStatus, receipt?: OperationReceipt | null, error = '') => {
    setState((current) => ({
      status,
      receipt: receipt ?? current.receipt,
      error,
      elapsedMs: receipt?.durationMs ?? current.elapsedMs,
      outcomeUnknown: false,
      recoveredAfterUnknown: false,
    }));
    setActiveLease(null);
  }, []);

  const complete = useCallback((lease: LatestRequestLease, receipt?: OperationReceipt | null) => {
    if (!latest.isCurrent(lease)) return false;
    publishSettlement('succeeded', receipt);
    latest.finish(lease);
    return true;
  }, [latest.finish, latest.isCurrent, publishSettlement]);

  const completeMutation = useCallback((lease: LatestRequestLease, receipt?: OperationReceipt | null) => {
    if (!latest.isCurrent(lease)) return false;
    publishSettlement('succeeded', receipt);
    latest.finishMutation(lease, 'succeeded');
    return true;
  }, [latest.finishMutation, latest.isCurrent, publishSettlement]);

  const fail = useCallback((lease: LatestRequestLease, error: unknown, fallback: string) => {
    if (!latest.isCurrent(lease)) return false;
    const receipt = error instanceof ApiResponseError ? error.operation : null;
    publishSettlement(statusFromError(error), receipt, error instanceof Error ? error.message : fallback);
    latest.finish(lease);
    return true;
  }, [latest.finish, latest.isCurrent, publishSettlement]);

  const failMutation = useCallback((
    lease: LatestRequestLease,
    error: unknown,
    actionLabel: string,
  ): StableMutationOutcome => {
    if (!latest.isCurrent(lease)) return 'unknown';
    const outcome = stableMutationFailureOutcome(error);
    const receipt = error instanceof ApiResponseError ? error.operation : null;
    if (outcome === 'unknown') {
      setState((current) => ({
        ...current,
        status: 'running',
        receipt: receipt ?? current.receipt,
        error: stableMutationErrorMessage(error, actionLabel),
        outcomeUnknown: true,
        recoveredAfterUnknown: false,
      }));
      return outcome;
    }
    publishSettlement(statusFromError(error), receipt, error instanceof Error ? error.message : `${actionLabel}失败`);
    latest.finishMutation(lease, outcome);
    return outcome;
  }, [latest.finishMutation, latest.isCurrent, publishSettlement]);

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
    let receipt: OperationReceipt | null;
    try {
      receipt = !localCancelOnly && lease.operationKey && lease.userWorkspaceKey && lease.workspaceKey
        ? await cancelOperationAndWait(lease.operationKey, {
          userWorkspaceKey: lease.userWorkspaceKey,
          workspaceKey: lease.workspaceKey,
        })
        : null;
    } catch (error) {
      if (!latest.isCurrent(lease)) return null;
      setState((current) => ({
        ...current,
        status: 'running',
        error: error instanceof Error ? `取消未确认：${error.message}` : '取消未确认，操作仍在运行',
      }));
      return null;
    }
    if (!latest.isCurrent(lease)) return null;
    if (!receipt) {
      setState((current) => ({ ...current, status: 'canceled', error: '本次结果未应用' }));
    } else if (receipt.status === 'succeeded') {
      setState((current) => ({ ...current, status: 'running', receipt }));
    } else {
      setState((current) => ({
        ...current,
        status: receipt.status,
        receipt,
        error: receipt.status === 'canceled' || receipt.status === 'timed-out' ? '本次结果未应用' : current.error,
        elapsedMs: receipt.durationMs,
        outcomeUnknown: false,
        recoveredAfterUnknown: false,
      }));
    }
    const ended = !receipt || isUnsuccessfulTerminalOperationStatus(receipt.status);
    if (ended) {
      setActiveLease(null);
      latest.finish(lease);
    }
    if (ended) lease.controller.abort();
    return receipt;
  }, [activeLease, latest.finish, latest.isCurrent, localCancelOnly]);

  const reset = useCallback(() => {
    abandon();
  }, [abandon]);

  useEffect(() => {
    if (!activeLease || (state.status !== 'running' && state.status !== 'canceling')) return undefined;
    const timer = window.setInterval(() => setState((current) => ({ ...current, elapsedMs: Date.now() - startedAt.current })), 1000);
    return () => window.clearInterval(timer);
  }, [activeLease, state.status]);

  useEffect(() => {
    if (
      !activeLease?.operationKey
      || !activeLease.userWorkspaceKey
      || !activeLease.workspaceKey
      || (state.status !== 'running' && state.status !== 'canceling')
    ) return undefined;
    const lease = activeLease;
    const controller = new AbortController();
    let timer = 0;
    let disposed = false;
    const queryPolling = kind === 'table-query' || kind === 'relationship-query';
    const poll = async () => {
      const scope = activeReadScope.current;
      if (scope && !isCurrentWorkspaceRequestScope(scope)) return;
      try {
        const receipt = await fetchOperationReceipt(lease.operationKey!, lease as Required<LatestRequestLease>, controller.signal);
        if (disposed || !latest.isCurrent(lease) || (scope && !isCurrentWorkspaceRequestScope(scope))) return;
        missingReceiptPollsRef.current = 0;
        if (receipt.status === 'succeeded' && state.outcomeUnknown) {
          setState((current) => ({
            ...current,
            status: 'succeeded',
            receipt,
            error: '',
            elapsedMs: receipt.durationMs,
            outcomeUnknown: false,
            recoveredAfterUnknown: true,
          }));
          latest.finishMutation(lease, 'succeeded');
          setActiveLease(null);
          return;
        }
        setState((current) => ({
          ...current,
          status: receipt.status === 'succeeded' ? current.status : receipt.status,
          receipt,
          elapsedMs: receipt.durationMs,
        }));
        if (isUnsuccessfulTerminalOperationStatus(receipt.status)) {
          lease.controller.abort();
          setState((current) => ({ ...current, outcomeUnknown: false }));
          if (state.outcomeUnknown) latest.finishMutation(lease, 'known-failure');
          else latest.finish(lease);
          setActiveLease(null);
          return;
        }
      } catch {
        if (disposed) return;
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
      disposed = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [activeLease, kind, latest.finish, latest.finishMutation, latest.isCurrent, state.outcomeUnknown, state.status]);

  return {
    ...state,
    begin,
    beginMutation,
    complete,
    completeMutation,
    fail,
    failMutation,
    abandon,
    canPublish,
    cancel,
    reset,
    isCurrent: latest.isCurrent,
  };
}
