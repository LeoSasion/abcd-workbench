import { useCallback, useState } from 'react';
import { useLatestRequest, type LatestRequestLease } from './useLatestRequest';
import { hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

type DashboardActionKind = 'form' | 'business' | 'delete';
export type DashboardWriteLease = LatestRequestLease & {
  options: { signal: AbortSignal; requestScope: WorkspaceRequestScope };
};

export function useDashboardActionRequest(getPayloadScope: () => WorkspaceRequestScope | undefined) {
  const [busyAction, setBusyAction] = useState<DashboardActionKind | null>(null);
  const { begin: beginRequest, cancel: cancelRequest, finish: finishRequest, isCurrent } = useLatestRequest();

  const begin = useCallback((action: DashboardActionKind | null = null) => {
    setBusyAction(action);
    return beginRequest();
  }, [beginRequest]);

  function matchesCurrentScope(scope: WorkspaceRequestScope) {
    return hasSameScope(scope, getPayloadScope()) && isCurrentWorkspaceRequestScope(scope);
  }

  function beginWrite(requestScope: WorkspaceRequestScope | undefined, action?: DashboardActionKind): DashboardWriteLease | undefined {
    if (!requestScope || !matchesCurrentScope(requestScope)) return;
    const lease = begin(action);
    return Object.assign(lease, { options: { signal: lease.controller.signal, requestScope } });
  }

  const cancel = useCallback(() => {
    cancelRequest();
    setBusyAction(null);
  }, [cancelRequest]);

  const finish = useCallback((lease: LatestRequestLease) => {
    if (isCurrent(lease)) setBusyAction(null);
    finishRequest(lease);
  }, [finishRequest, isCurrent]);

  function canPublish(lease: DashboardWriteLease) {
    return isCurrent(lease) && matchesCurrentScope(lease.options.requestScope);
  }

  return { busyAction, begin, beginWrite, cancel, finish, isCurrent, canPublish, matchesCurrentScope };
}
