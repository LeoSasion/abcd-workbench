import { useCallback } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { stableMutationErrorMessage, stableMutationFailureOutcome, useLatestRequest, type StableMutationOutcome } from './useLatestRequest';

import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export type ScopedMetadataDialog<T> = T & { requestScope: WorkspaceRequestScope | undefined };

export function useMetadataActionChannel(
  resetBusy?: (busy: boolean) => void,
  scopeIsCurrent = isCurrentWorkspaceRequestScope,
  reportError?: (message: string) => void | Promise<void>,
) {
  const { begin, beginMutation, cancel, finish, finishMutation, isCurrent, resetMutation } = useLatestRequest();
  const beginAction = useCallback((kind = '', intent = '', requestScope?: WorkspaceRequestScope) => {
    resetBusy?.(false);
    return intent ? beginMutation(kind, intent, requestScope) : begin(kind, requestScope);
  }, [begin, beginMutation, resetBusy]);
  const cancelAction = useCallback(() => {
    cancel();
    resetBusy?.(false);
  }, [cancel, resetBusy]);

  const run = useCallback(async function run<T>(
    requestScope: WorkspaceRequestScope | undefined,
    execute: (options: { requestScope: WorkspaceRequestScope; signal: AbortSignal; operationKey?: string }) => Promise<T>,
    apply: (result: T) => void,
    errorMessage: string,
    setBusy?: (busy: boolean) => void,
    rethrow = false,
    operationKind = '',
    mutationIntent = '',
    handleError?: (error: unknown) => boolean,
  ): Promise<boolean> {
    if (!requestScope || !scopeIsCurrent(requestScope)) return false;
    const lease = beginAction(operationKind, mutationIntent, requestScope);
    let outcome: StableMutationOutcome = 'unknown';
    setBusy?.(true);
    try {
      const result = await execute({ requestScope, signal: lease.controller.signal, operationKey: lease.operationKey });
      if (!isCurrent(lease)) return false;
      outcome = 'succeeded';
      if (!scopeIsCurrent(requestScope)) return false;
      apply(result);
      return true;
    } catch (error) {
      if (!isCurrent(lease)) return false;
      outcome = stableMutationFailureOutcome(error);
      if (!scopeIsCurrent(requestScope)) return false;
      if (handleError?.(error)) return false;
      const message = mutationIntent && outcome === 'unknown'
        ? stableMutationErrorMessage(error, errorMessage.replace(/失败$/, ''))
        : error instanceof Error ? error.message : errorMessage;
      if (reportError) await reportError(message);
      else Toast.error(message);
      if (rethrow) throw error;
      return false;
    } finally {
      if (isCurrent(lease)) setBusy?.(false);
      if (mutationIntent) finishMutation(lease, outcome);
      else finish(lease);
    }
  }, [beginAction, finish, finishMutation, isCurrent, scopeIsCurrent, reportError]);

  return { begin: beginAction, cancel: cancelAction, finish, isCurrent, resetMutation, run };
}
