import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { fetchSystemStatus } from './systemApi';
import type { WorkspaceRequestScope } from './workspaceClient';

export type ServiceConnectionState = 'connected' | 'disconnected' | 'reconnecting';

type UseServiceConnectionOptions = {
  enabled: boolean;
  requestScope?: WorkspaceRequestScope;
  suspended: boolean;
  refreshData: () => Promise<boolean>;
};

type ServiceConnectionResult = {
  state: ServiceConnectionState;
  retryDelayMs: number;
  retry: (manual?: boolean) => Promise<void>;
};

export function useServiceConnection({ enabled, suspended, requestScope, refreshData }: UseServiceConnectionOptions): ServiceConnectionResult {
  const [state, setState] = useState<ServiceConnectionState>('connected');
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [pageVisible, setPageVisible] = useState(() => document.visibilityState !== 'hidden');
  const connectionRef = useRef(state);
  const suspendedRef = useRef(suspended);
  const failureCountRef = useRef(0);
  const probeInFlightRef = useRef<AbortController | null>(null);
  const userWorkspaceKey = requestScope?.userWorkspaceKey;
  const workspaceKey = requestScope?.workspaceKey;
  const retryDelayMs = state === 'disconnected' ? Math.min(30000, 2000 * (2 ** retryAttempt)) : 15000;

  const transition = useCallback((next: ServiceConnectionState) => {
    connectionRef.current = next;
    setState(next);
  }, []);

  useLayoutEffect(() => {
    failureCountRef.current = 0;
    setRetryAttempt(0);
    transition('connected');
    return () => {
      probeInFlightRef.current?.abort();
      probeInFlightRef.current = null;
    };
  }, [enabled, userWorkspaceKey, workspaceKey]);

  useLayoutEffect(() => {
    suspendedRef.current = suspended;
  }, [suspended]);

  const retry = useCallback(async (manual = false) => {
    if (!enabled || probeInFlightRef.current) return;
    const paused = () => !manual && (suspendedRef.current || document.visibilityState === 'hidden');
    if (paused()) return;
    const recovering = connectionRef.current !== 'connected';
    const controller = new AbortController();
    const { signal } = controller;
    probeInFlightRef.current = controller;
    if (manual) transition('reconnecting');
    try {
      await fetchSystemStatus({
        signal, requestScope: userWorkspaceKey && workspaceKey ? { userWorkspaceKey, workspaceKey } : undefined,
      });
      if (signal.aborted || paused()) return;
      if (recovering && !await refreshData()) {
        if (!signal.aborted) transition('disconnected');
        return;
      }
      if (signal.aborted) return;
      failureCountRef.current = 0;
      transition('connected');
      setRetryAttempt(0);
      if (recovering) Toast.success('服务已恢复，数据已重新加载');
    } catch {
      if (signal.aborted) return;
      failureCountRef.current += 1;
      if (manual || !window.navigator.onLine || failureCountRef.current >= 2) {
        transition('disconnected');
        setRetryAttempt((attempt) => Math.min(attempt + 1, 4));
      }
      if (manual) Toast.warning('仍无法连接本地 BI 服务，将继续自动重试');
    } finally {
      if (probeInFlightRef.current === controller) probeInFlightRef.current = null;
    }
  }, [enabled, refreshData, transition, userWorkspaceKey, workspaceKey]);

  useEffect(() => {
    const handleVisibility = () => {
      const visible = document.visibilityState !== 'hidden';
      setPageVisible(visible);
      if (visible && enabled && !suspended) void retry(false);
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, [enabled, retry, suspended]);

  useEffect(() => {
    if (!enabled) return undefined;
    const handleOffline = () => {
      probeInFlightRef.current?.abort();
      probeInFlightRef.current = null;
      transition('disconnected');
    };
    window.addEventListener('offline', handleOffline);
    return () => window.removeEventListener('offline', handleOffline);
  }, [enabled, transition]);

  useEffect(() => {
    if (!enabled || suspended || !pageVisible) return undefined;
    const handleOnline = () => void retry(false);
    window.addEventListener('online', handleOnline);
    const timer = window.setInterval(() => void retry(false), retryDelayMs);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('online', handleOnline);
    };
  }, [enabled, pageVisible, retry, retryDelayMs, suspended]);

  return { state, retryDelayMs, retry };
}
