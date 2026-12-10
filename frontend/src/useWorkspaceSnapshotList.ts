import { useCallback, useEffect, useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { useLatestRequest } from './useLatestRequest';
import type { WorkspaceRequestScope } from './workspaceClient';
import { fetchWorkspaceSnapshots, type WorkspaceSnapshotInfo } from './workspaceSnapshotApi';

export function useWorkspaceSnapshotList(
  requestScope: WorkspaceRequestScope | undefined,
  scopeIsCurrent: (scope: WorkspaceRequestScope) => boolean,
  setError: (message: string) => void,
) {
  const [snapshots, setSnapshots] = useState<WorkspaceSnapshotInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const { begin, finish, isCurrent } = useLatestRequest();
  const pending = useRef<Set<string> | null>(null);

  const loadSnapshots = useCallback(async (showReceipt = false) => {
    if (!requestScope || !scopeIsCurrent(requestScope)) {
      setLoading(false);
      return;
    }
    const lease = begin();
    const created = new Set<string>();
    pending.current = created;
    setError('');
    if (!showReceipt) setLoading(true);
    const canPublish = () => isCurrent(lease) && scopeIsCurrent(requestScope);
    try {
      const listed = await fetchWorkspaceSnapshots({ signal: lease.controller.signal, requestScope });
      if (!canPublish()) return;
      // The list may have been read before a creation receipt arrived.
      setSnapshots((current) => [
        ...current.filter(({ snapshotKey }) => created.has(snapshotKey) && !listed.some((item) => item.snapshotKey === snapshotKey)),
        ...listed,
      ]);
      if (showReceipt) Toast.success('恢复点列表已刷新');
    } catch (loadError) {
      if (!canPublish() || (loadError instanceof DOMException && loadError.name === 'AbortError')) return;
      const message = loadError instanceof Error ? loadError.message : '恢复点加载失败';
      setError(message);
      if (showReceipt) Toast.error(message);
    } finally {
      if (isCurrent(lease)) {
        pending.current = null;
        setLoading(false);
      }
      finish(lease);
    }
  }, [begin, finish, isCurrent, requestScope, scopeIsCurrent, setError]);

  useEffect(() => {
    void loadSnapshots();
  }, [loadSnapshots]);

  function includeCreatedSnapshot(snapshot: WorkspaceSnapshotInfo) {
    pending.current?.add(snapshot.snapshotKey);
    setSnapshots((current) => [snapshot, ...current.filter((item) => item.snapshotKey !== snapshot.snapshotKey)]);
  }

  function includeVerifiedSnapshot(snapshot: WorkspaceSnapshotInfo) {
    setSnapshots((current) => current.map((item) => item.snapshotKey === snapshot.snapshotKey ? snapshot : item));
  }

  return { snapshots, loading, loadSnapshots, includeCreatedSnapshot, includeVerifiedSnapshot };
}
