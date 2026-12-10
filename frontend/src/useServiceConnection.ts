import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { fetchSystemStatus } from './systemApi';

export type ServiceConnectionState = 'connected' | 'disconnected' | 'reconnecting';

type UseServiceConnectionOptions = {
  enabled: boolean;
  suspended: boolean;
  refreshData: () => Promise<boolean>;
};

type ServiceConnectionResult = {
  state: ServiceConnectionState;
  retryDelayMs: number;
  retry: (manual?: boolean) => Promise<void>;
};

export function useServiceConnection({ enabled, suspended, refreshData }: UseServiceConnectionOptions): ServiceConnectionResult {
  const [state, setState] = useState<ServiceConnectionState>('connected');
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [pageVisible, setPageVisible] = useState(() => document.visibilityState !== 'hidden');
  const mountedRef = useRef(true);
  const suspendedRef = useRef(suspended);
  const failureCountRef = useRef(0);
  const probeInFlightRef = useRef(false);
  const retryDelayMs = state === 'disconnected' ? Math.min(30000, 2000 * (2 ** retryAttempt)) : 15000;

  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  useLayoutEffect(() => {
    suspendedRef.current = suspended;
  }, [suspended]);

  const retry = useCallback(async (manual = false) => {
    if (probeInFlightRef.current) return;
    probeInFlightRef.current = true;
    if (manual) setState('reconnecting');
    try {
      await fetchSystemStatus();
      if (!mountedRef.current) return;
      if (state !== 'connected') {
        if (!manual && suspendedRef.current) return;
        if (!await refreshData()) {
          if (mountedRef.current) setState('disconnected');
          return;
        }
      }
      if (!mountedRef.current) return;
      failureCountRef.current = 0;
      setState('connected');
      setRetryAttempt(0);
      if (state !== 'connected') Toast.success('服务已恢复，数据已重新加载');
    } catch {
      if (!mountedRef.current) return;
      failureCountRef.current += 1;
      if (manual || !window.navigator.onLine || failureCountRef.current >= 2) {
        setState('disconnected');
        setRetryAttempt((attempt) => Math.min(attempt + 1, 4));
      }
      if (manual) Toast.warning('仍无法连接本地 BI 服务，将继续自动重试');
    } finally {
      probeInFlightRef.current = false;
    }
  }, [refreshData, state]);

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
    if (!enabled || suspended || !pageVisible) return undefined;
    const handleOffline = () => setState('disconnected');
    const handleOnline = () => void retry(false);
    window.addEventListener('offline', handleOffline);
    window.addEventListener('online', handleOnline);
    const timer = window.setInterval(() => void retry(false), retryDelayMs);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('offline', handleOffline);
      window.removeEventListener('online', handleOnline);
    };
  }, [enabled, pageVisible, retry, retryDelayMs, suspended]);

  return { state, retryDelayMs, retry };
}
