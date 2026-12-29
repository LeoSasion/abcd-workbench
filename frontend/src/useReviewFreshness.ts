import { useEffect, useState } from 'react';
import type { ReviewSnapshot } from './DailyWorkbench';
import type { DashboardDataPayload } from './types';
import { readPlanAccess } from './reviewRecoveryApi';
import type { DailyReport } from './DecisionBrief';
import type { OperationScope } from './operationApi';

function watch(check: () => void) {
  window.addEventListener('focus', check);
  document.addEventListener('visibilitychange', check);
  return () => {
    window.removeEventListener('focus', check);
    document.removeEventListener('visibilitychange', check);
  };
}

function matches(next: Awaited<ReturnType<typeof readPlanAccess>>, freshness: string, revision?: string) {
  return freshness && next.freshness === freshness &&
    (!revision || (next.plan && !next.invalidReason && next.revision === revision));
}

// The summary may be empty while a calculation is pending. If focus changes
// before it arrives, verify that result before showing it or enabling exports.
export async function waitForReview(calculation: Promise<DailyReport>, revision: string | undefined,
  requestScope: OperationScope, signal: AbortSignal) {
  let changed = document.hidden;
  const stop = watch(() => { changed = true; });
  try {
    const report = await calculation;
    while (changed) {
      changed = false;
      const next = await readPlanAccess({ requestScope, signal });
      if (!matches(next, report.freshness, revision)) throw Error('计算期间复盘依据已变化，请重新计算。');
    }
    return report;
  } finally {
    stop();
  }
}

// The panel and the summary belong to the same calculation. A late response
// must never invalidate a newer one, even with the same saved plan.
export function useReviewFreshness(snapshot: ReviewSnapshot | undefined, workspace: DashboardDataPayload['workspace'],
  onStale?: (key: string) => void) {
  const [outdated, mark] = useState<string>();
  const { userWorkspaceKey, key: workspaceKey } = workspace ?? {};
  const current = snapshot?.operationKey === outdated ? undefined : snapshot;
  useEffect(() => {
    if (!userWorkspaceKey || !workspaceKey || !current) return;
    const { revision, freshness, operationKey } = current;
    const requestScope = { userWorkspaceKey, workspaceKey };
    let controller: AbortController | undefined;
    async function verify() {
      controller?.abort();
      if (document.hidden) return;
      controller = new AbortController();
      const { signal } = controller;
      try {
        const next = await readPlanAccess({ requestScope, signal });
        if (matches(next, freshness, revision)) return;
      } catch { /* A failed verification cannot establish freshness. */ }
      if (!signal.aborted) {
        mark(operationKey);
        onStale?.(operationKey);
      }
    }
    const stop = watch(verify);
    return () => { controller?.abort(); stop(); };
  }, [current, userWorkspaceKey, workspaceKey, onStale]);
  return current;
}
