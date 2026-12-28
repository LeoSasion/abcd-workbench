import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react';

const useBeforePaint = typeof window === 'undefined' ? useEffect : useLayoutEffect;

type Versions = Record<string, string>;
type Snapshot = { sourceVersions?: Versions; tableKey?: string; sourceVersion?: string };

// Compare only the underlying tables. Different filters or measures
// intentionally have different query versions on an identical snapshot.
export function conflictingCards(cards: Map<string, Versions>) {
  const seen = new Map<string, string>();
  const mixed = new Set<string>();
  for (const versions of cards.values()) for (const [table, version] of Object.entries(versions)) {
    if (seen.has(table) && seen.get(table) !== version) mixed.add(table);
    seen.set(table, version);
  }
  const blocked = new Set<string>();
  for (const [id, versions] of cards) {
    if (Object.keys(versions).some(table => mixed.has(table))) blocked.add(id);
  }
  return blocked;
}

export function useDashboardSources(refresh: () => void) {
  const [cards, setCards] = useState(() => new Map<string, Versions>());
  const track = useCallback((id: string, result: Snapshot) => {
    const versions = result.sourceVersions ?? (result.tableKey && result.sourceVersion
      ? { [result.tableKey]: result.sourceVersion } : null);
    if (!versions) return;
    setCards(previous => new Map(previous).set(id, versions));
    return () => setCards(previous => {
      if (previous.get(id) !== versions) return previous;
      const next = new Map(previous);
      next.delete(id);
      return next;
    });
  }, []);
  const blocked = useMemo(() => conflictingCards(cards), [cards]);
  return { track, blocked, refresh };
}

export type DashboardSources = ReturnType<typeof useDashboardSources>;

export function useSourceConflict(guard: DashboardSources | undefined, id: string, result: Snapshot | null) {
  const track = guard?.track;
  // Mount and release before paint. Include a labelled previous result
  // in the comparison while its values remain visible.
  useBeforePaint(() => result ? track?.(id, result) : undefined, [track, id, result]);
  if (!guard?.blocked.has(id)) return null;
  return <div role="alert" className="missing-source-state">
    <strong>同源数据版本不一致</strong>
    <button type="button" className="table-action-button" title="保留草稿，重新查询看板数据"
      onClick={event => { event.stopPropagation(); guard.refresh(); }}>重新核对看板</button>
  </div>;
}
