import { clearWebAgentSession, saveWebAgentSession } from './webAgentApi';
import type { WorkspaceRequestScope } from './workspaceClient';

type SnapshotWrite = Pick<Parameters<typeof saveWebAgentSession>[0], 'snapshot' | 'currentRunKey' | 'workflowKey'>;

// One writer per mounted workspace. The server still arbitrates competing tabs by version.
export function createWebAgentSessionWriter(requestScope: WorkspaceRequestScope | undefined, enabled: boolean) {
  let active = { key: '', version: 0 };
  let pending = Promise.resolve();

  function enqueue(write: () => Promise<void>) {
    const result = pending.then(write);
    pending = result.catch(() => undefined);
    return result;
  }

  return {
    get key() { return active.key; },
    get enabled() { return enabled; },
    adopt(key: string, version?: number) {
      if (key !== active.key) active = { key, version: version ?? 0 };
      else if (version !== undefined) active.version = version;
    },
    enable() { enabled = true; },
    save(snapshot: SnapshotWrite) {
      if (!requestScope || !enabled) return Promise.resolve();
      const target = active;
      return enqueue(async () => {
        if (target !== active || !enabled) return;
        const saved = await saveWebAgentSession({
          ...snapshot, sessionKey: target.key, keep: true, expectedVersion: target.version,
        }, { requestScope });
        if (!saved?.sessionKey?.trim() || (target.key && saved.sessionKey !== target.key)
          || !Number.isSafeInteger(saved.version) || saved.version <= target.version) {
          throw new Error('未收到匹配的会话回执');
        }
        target.key = saved.sessionKey;
        target.version = saved.version;
      });
    },
    clear(disable = false) {
      if (disable) enabled = false;
      const target = active;
      active = { key: '', version: 0 };
      // A pending first save may still be assigning the outgoing session's key.
      return enqueue(async () => {
        if (requestScope && target.key?.trim()) await clearWebAgentSession(target.key, { requestScope });
      });
    },
  };
}
