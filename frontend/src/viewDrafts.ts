import { useEffect, useMemo, useReducer } from 'react';
import type { DashboardDataPayload, TableViewConfig } from './types';

type Config = TableViewConfig['config'];
type Draft = { origin: TableViewConfig; config: Config; saving?: Config; reverted?: TableViewConfig };

// Tab-local. Do not persist search text or filters.
export class ViewDrafts {
  private entries = new Map<string, Draft>();

  constructor(readonly scope: string, private notify: () => void) {}

  get size() { return this.entries.size; }

  read(view: TableViewConfig) {
    const entry = this.entries.get(view.viewKey);
    const base = entry?.origin;
    return base && base.id === view.id && base.tableKey === view.tableKey && base.moduleKey === view.moduleKey
      && base.config.analysisType === view.config.analysisType ? entry : undefined;
  }

  initial(view: TableViewConfig) {
    const entry = this.read(view);
    return entry ? { ...view, config: entry.config } : view;
  }

  remember(view: TableViewConfig, config?: Config, dirty = true) {
    const entry = this.read(view);
    // A remount with the same stale snapshot cannot resolve an interrupted save.
    if (config && (entry?.saving || entry?.reverted === view)) {
      entry.config = config;
      entry.reverted = dirty ? undefined : view;
      return;
    }
    if (!dirty) config = undefined;
    if (config) this.entries.set(view.viewKey, { origin: entry?.origin ?? view, config });
    else this.entries.delete(view.viewKey);
    if (Boolean(entry) !== Boolean(config)) this.notify();
  }

  accepted(view: TableViewConfig, next?: TableViewConfig, submitted?: Config) {
    const entry = this.read(view);
    if (!entry || entry.origin.viewRevision !== view.viewRevision) return;
    if (submitted && JSON.stringify(entry.config) === JSON.stringify(submitted)) {
      this.remember(view);
    } else if (next && this.read(next) === entry) {
      entry.origin = next;
    }
  }

  prune(views: TableViewConfig[]) {
    if (!this.size) return;
    const current = new Set(views.filter(view => this.read(view)).map(view => view.viewKey));
    for (const key of this.entries.keys()) if (!current.has(key)) this.entries.delete(key);
  }
}

export function useViewDrafts(payload: DashboardDataPayload | null, session: { memberKey: string; role: string }, writable: boolean) {
  const user = payload?.workspace?.userWorkspaceKey;
  const workspace = payload?.workspace?.key;
  const scope = user && workspace && session.memberKey && writable ? JSON.stringify([user, workspace, session.memberKey, session.role]) : '';
  const [, notify] = useReducer(n => n + 1, 0);
  const drafts = useMemo(() => scope ? new ViewDrafts(scope, notify) : undefined, [scope]);
  useEffect(() => {
    if (payload) drafts?.prune(payload.config.tableViews);
  }, [drafts, payload]);
  const dirty = Boolean(drafts?.size);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (!drafts?.size) return;
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty, drafts]);
  return drafts;
}
