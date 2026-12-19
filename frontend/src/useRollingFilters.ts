import { useEffect, useMemo, useState } from 'react';
import { resolveRollingFilters, shanghaiDay } from './dashboardRollingDates';
import type { DashboardFilterRule } from './types';

export function useShanghaiDay(active: boolean) {
  const [, refresh] = useState(0);
  const today = shanghaiDay();
  useEffect(() => {
    if (!active) return;
    let timer: number;
    function check() {
      window.clearTimeout(timer);
      if (document.hidden) return;
      if (today !== shanghaiDay()) refresh(n => n + 1);
      else timer = window.setTimeout(check, Math.max(50, (today + 1) * 86400000 - 28800000 - Date.now() + 50));
    }
    check();
    document.addEventListener('visibilitychange', check);
    return () => { window.clearTimeout(timer); document.removeEventListener('visibilitychange', check); };
  }, [active, today]);
  return today;
}

// Resolve once per dashboard so cards, drilldowns and exports agree. The saved
// rule and its draft signature stay unchanged when the calendar rolls forward.
export function useRollingFilters(filters: DashboardFilterRule[]) {
  const active = filters.some(f => f.rollingDays);
  const today = useShanghaiDay(active);
  return useMemo(() => active ? resolveRollingFilters(filters, today) : filters, [active, filters, today]);
}
