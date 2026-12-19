import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { appRouteUrl, readAppRoute } from './appRoute';
import type { AppRouteState } from './appRoute';

type UseAppRouteSyncOptions = {
  enabled: boolean;
  dashboardDirty: boolean;
  route: AppRouteState;
  onApplyRoute: (route: AppRouteState) => void | boolean;
};

type ClassicPosition = [owner: number, segment: number, index: number];

function positionFor(owner: number): string | ClassicPosition | undefined {
  const nativeKey = window.navigation?.currentEntry?.key;
  if (nativeKey) return nativeKey;
  const marker: unknown = window.history.state?.abcdRoute;
  if (Array.isArray(marker) && marker[0] === owner && Number.isSafeInteger(marker[1]) && Number.isSafeInteger(marker[2])) {
    return marker as ClassicPosition;
  }
}

function currentUrl() {
  return window.location.pathname + window.location.search + window.location.hash;
}

export function useAppRouteSync({ enabled, dashboardDirty, route, onApplyRoute }: UseAppRouteSyncOptions): void {
  const [owner] = useState(Math.random);
  const sync = useRef({
    position: undefined as ReturnType<typeof positionFor>,
    url: '', segment: 0, arriving: false, restoring: false as boolean | Promise<unknown>,
  }).current;
  const latest = useRef({ dashboardDirty, onApplyRoute });
  latest.current = { dashboardDirty, onApplyRoute };

  useEffect(() => {
    if (!enabled) return undefined;
    const navigation = window.navigation;
    let retryTimer = 0;
    function abandonRestore() {
      window.clearTimeout(retryTimer);
      sync.restoring = false;
    }
    function onNavigation(event: NavigateEvent) {
      if (!event.destination.sameDocument) abandonRestore();
    }
    function restoreNative(acceptedKey: string, rejectedKey: string, allowRetry = true) {
      const { committed, finished } = navigation.traverseTo(acceptedKey);
      const attempt = Promise.all([committed, finished]);
      sync.restoring = attempt;
      void attempt.catch((error) => {
        if (sync.restoring !== attempt) return;
        sync.restoring = false;
        if (!allowRetry || error?.name !== 'AbortError') return;
        // A superseding history action may abort this restore without producing another arrival.
        retryTimer = window.setTimeout(() => {
          if (!sync.restoring && sync.position === acceptedKey && navigation.currentEntry?.key === rejectedKey) {
            restoreNative(acceptedKey, rejectedKey, false);
          }
        });
      });
    }
    function traverse() {
      window.clearTimeout(retryTimer);
      const { dashboardDirty, onApplyRoute } = latest.current;
      const next = positionFor(owner);
      const from = sync.position;
      const offset = Array.isArray(from) && Array.isArray(next) && from[1] === next[1] ? from[2] - next[2] : undefined;
      const restored = typeof from === 'string' ? from === next : offset === 0 || (offset === undefined && currentUrl() === sync.url);
      if (sync.restoring && restored) {
        sync.restoring = false;
        return;
      }
      if (!dashboardDirty) {
        let blocked = false;
        // Keep the browser arrival active through the React route commit.
        sync.arriving = true;
        try {
          flushSync(() => { blocked = onApplyRoute(readAppRoute()) === false; });
        } finally {
          sync.arriving = false;
        }
        if (!blocked) {
          sync.restoring = false;
          sync.position = positionFor(owner);
          sync.url = currentUrl();
          return;
        }
      }
      if (!restored && typeof from === 'string' && typeof next === 'string') {
        restoreNative(from, next);
      } else if (offset) {
        sync.restoring = true;
        window.history.go(offset);
      } else if (dashboardDirty && offset === undefined && typeof from !== 'string') {
        sync.restoring = true;
        window.history.forward();
      }
      if (dashboardDirty) Toast.warning('当前仪表盘有未保存改动，请先保存或丢弃后再使用浏览器返回');
    }
    window.addEventListener('popstate', traverse);
    navigation?.addEventListener('navigate', onNavigation);
    return () => {
      abandonRestore();
      navigation?.removeEventListener('navigate', onNavigation);
      window.removeEventListener('popstate', traverse);
    };
  }, [enabled, owner]);

  useLayoutEffect(() => {
    if (!enabled) return;
    const url = currentUrl();
    const next = appRouteUrl(route);
    const position = positionFor(owner);
    const previous: unknown = window.history.state;
    if (next !== url && sync.url && !sync.arriving) {
      const biScope = window.history.state?.biScope;
      window.history.pushState(typeof position === 'string' ? { biScope } : {
        biScope, abcdRoute: position ? [owner, position[1], position[2] + 1] : [owner, ++sync.segment, 0],
      }, '', next);
    } else if (!sync.url && !position && (previous == null || Object.getPrototypeOf(previous) === Object.prototype)) {
      window.history.replaceState({ ...previous as object, abcdRoute: [owner, ++sync.segment, 0] }, '', next);
    } else if (next !== url) {
      window.history.replaceState(previous, '', next);
    }
    sync.position = positionFor(owner);
    sync.url = next;
    sync.restoring = false;
  }, [enabled, route.area, route.dashboardKey, route.moduleKey, route.panel, route.viewKey]);
}
