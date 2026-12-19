import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { TableViewConfig } from './types';
import type { ViewDrafts } from './viewDrafts';

type ViewDraftReceiptOptions = {
  view: TableViewConfig;
  viewDrafts?: ViewDrafts;
  draftConfig: TableViewConfig['config'];
  onSaveConfig: SaveViewConfig;
  savedSignature: string;
  sourceSignature: string;
  workspaceScope?: string;
  views: TableViewConfig[];
  draftSignature: string;
  rawInput?: string;
  reload: () => void;
};

export type SaveViewConfig = (
  view: TableViewConfig, config: Record<string, unknown>, onCommitted?: (views: TableViewConfig[]) => void,
) => Promise<void>;

export function useViewDraftReceipt({
  view, viewDrafts, draftConfig, onSaveConfig, savedSignature, sourceSignature, workspaceScope, views, draftSignature, rawInput, reload,
}: ViewDraftReceiptOptions) {
  const hasDraftChanges = savedSignature !== draftSignature;
  const origin = viewDrafts?.read(view)?.origin ?? view;
  useLayoutEffect(() => viewDrafts?.remember(view, draftConfig, hasDraftChanges), [viewDrafts, view, draftConfig, hasDraftChanges]);
  const [savingConfig, setSavingConfig] = useState(false);
  const hydrated = useRef<{ config: string; source: string; scope: string }>();
  const committedSave = useRef<{
    views: TableViewConfig[];
    baseline: typeof hydrated.current;
    draft: string;
    rawInput?: string;
  }>();

  useEffect(() => {
    const previous = hydrated.current;
    const scope = workspaceScope || previous?.scope || '';
    const sameSource = previous?.source === sourceSignature && (!previous.scope || previous.scope === scope);
    const receipt = committedSave.current;
    committedSave.current = undefined;
    if (sameSource && previous.config === savedSignature) {
      // Keep the baseline identity when workspace metadata is filled in.
      previous.scope = scope;
      return;
    }
    hydrated.current = { config: savedSignature, source: sourceSignature, scope };
    if (sameSource && receipt && receipt.baseline === previous && receipt.views === views
      && receipt.draft === savedSignature
      && (receipt.draft !== draftSignature || receipt.rawInput !== rawInput)) return;
    if (!viewDrafts?.read(view)) reload();
  }, [savedSignature, sourceSignature, workspaceScope]);

  async function save() {
    if (!hasDraftChanges || savingConfig) return;
    const baseline = hydrated.current;
    setSavingConfig(true);
    try {
      await onSaveConfig(origin, draftConfig, (views) => {
        committedSave.current = { views, baseline, draft: draftSignature, rawInput };
      });
    } catch {
      // The request owner reports active save failures.
    } finally {
      setSavingConfig(false);
    }
  }

  return { savingConfig, save, hasDraftChanges };
}
