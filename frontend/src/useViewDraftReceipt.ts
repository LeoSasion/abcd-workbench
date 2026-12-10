import { useEffect, useRef, useState } from 'react';
import type { TableViewConfig } from './types';

type ViewDraftReceiptOptions = {
  view: TableViewConfig;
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
  view, onSaveConfig, savedSignature, sourceSignature, workspaceScope, views, draftSignature, rawInput, reload,
}: ViewDraftReceiptOptions) {
  const [savingConfig, setSavingConfig] = useState(false);
  const hydrated = useRef<{ config: string; source: string; scope: string }>();
  const committedSave = useRef<{
    views: TableViewConfig[];
    baseline: typeof hydrated.current;
    config: string;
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
      && receipt.config === savedSignature
      && (receipt.draft !== draftSignature || receipt.rawInput !== rawInput)) return;
    reload();
  }, [savedSignature, sourceSignature, workspaceScope]);

  async function save(config: Record<string, unknown>, submittedSignature: string) {
    const baseline = hydrated.current;
    setSavingConfig(true);
    try {
      await onSaveConfig(view, config, (views) => {
        committedSave.current = { views, baseline, config: submittedSignature, draft: draftSignature, rawInput };
      });
    } catch {
      // The request owner reports active save failures.
    } finally {
      setSavingConfig(false);
    }
  }

  return { savingConfig, save };
}
