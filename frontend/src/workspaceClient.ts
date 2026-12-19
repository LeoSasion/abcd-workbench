import type { DashboardDataPayload } from './types';

export const DEFAULT_WORKSPACE_KEY = 'main';
export const DEFAULT_USER_WORKSPACE_KEY = 'user-main';

const WORKSPACE_KEY_PATTERN = /^[a-z0-9][a-z0-9_-]{0,63}$/;

export class WorkspaceSelectorError extends Error {
  readonly code = 'WORKSPACE_SELECTOR_INVALID';

  constructor(message = '本地工作区选择已失效，请重新选择工作区') {
    super(message);
    this.name = 'WorkspaceSelectorError';
  }
}

function readWorkspaceSelector(storageKey: string, defaultKey: string): string {
  if (typeof window === 'undefined') return defaultKey;
  try {
    const rawValue = window.localStorage.getItem(storageKey);
    if (rawValue === null) return defaultKey;
    const key = rawValue.trim().toLowerCase();
    return WORKSPACE_KEY_PATTERN.test(key) ? key : '';
  } catch {
    return '';
  }
}

// The two selectors belong to the rendered document. Other tabs can set the
// preference for a new window, but must never retarget an already open editor.
function readPageScope(): [string, string] {
  const saved = typeof window === 'undefined' ? undefined : window.history?.state?.biScope;
  if (saved !== undefined) {
    return Array.isArray(saved) && saved.length === 2 && saved.every(key => typeof key === 'string' && WORKSPACE_KEY_PATTERN.test(key))
      ? [saved[0], saved[1]] : ['', ''];
  }
  return [readWorkspaceSelector('biActiveUserWorkspaceKey', DEFAULT_USER_WORKSPACE_KEY),
    readWorkspaceSelector('biActiveWorkspaceKey', DEFAULT_WORKSPACE_KEY)];
}

const [owner, sandbox] = readPageScope();
export const getActiveWorkspaceKey = () => sandbox;
export const getActiveUserWorkspaceKey = () => owner;

export function acceptWorkspaceScope(user: string, workspace: string, data?: { userWorkspaceKey: string; key: string }) {
  if (!owner || !sandbox || user !== owner || workspace !== sandbox || data?.userWorkspaceKey !== owner || data.key !== sandbox) {
    throw new WorkspaceSelectorError();
  }
  const { biSwitch, ...state } = window.history.state ?? {};
  window.history.replaceState({ ...state, biScope: [owner, sandbox] }, '');
  // An old tab refreshing must not replace a newer window's preference.
  if (biSwitch) {
    window.localStorage.setItem('biActiveUserWorkspaceKey', owner);
    window.localStorage.setItem('biActiveWorkspaceKey', sandbox);
  }
}

let pendingScope: [string, string] | undefined;
function prepareWorkspaceNavigation() {
  const next = pendingScope;
  pendingScope = undefined;
  // A cancelled unload leaves this document alive. A later ordinary reload
  // must open the original pair, not the target of the cancelled switch.
  window.history.replaceState({ ...window.history.state, biScope: next ?? [owner, sandbox], biSwitch: !!next }, '');
}

export function reloadInWorkspace(workspaceKey: string, userKey = owner) {
  if (!WORKSPACE_KEY_PATTERN.test(workspaceKey) || !WORKSPACE_KEY_PATTERN.test(userKey)) throw new WorkspaceSelectorError();
  pendingScope = [userKey, workspaceKey];
  window.addEventListener('beforeunload', prepareWorkspaceNavigation);
  window.location.reload();
}

export type WorkspaceRequestScope = { userWorkspaceKey: string; workspaceKey: string };

export function hasSameScope(origin: WorkspaceRequestScope, scope?: WorkspaceRequestScope): boolean {
  return scope != null && origin.userWorkspaceKey === scope.userWorkspaceKey && origin.workspaceKey === scope.workspaceKey;
}

export function getWorkspaceRequestScope(workspace?: { userWorkspaceKey: string; key: string }): WorkspaceRequestScope {
  return {
    userWorkspaceKey: workspace?.userWorkspaceKey ?? getActiveUserWorkspaceKey(),
    workspaceKey: workspace?.key ?? getActiveWorkspaceKey(),
  };
}

export function getPayloadRequestScope(payload: DashboardDataPayload | null): WorkspaceRequestScope | undefined {
  const workspace = payload?.workspace;
  const scope = payload?.config.preferenceSettings?.context
    ?? (workspace && { userWorkspaceKey: workspace.userWorkspaceKey, workspaceKey: workspace.key });
  if (scope?.userWorkspaceKey && scope.workspaceKey) return scope;
}

export function getPayloadRequestScopeKey(payload: DashboardDataPayload): string {
  const scope = getPayloadRequestScope(payload);
  return scope ? `${scope.userWorkspaceKey}:${scope.workspaceKey}` : '';
}

export function isCurrentWorkspaceRequestScope(scope: WorkspaceRequestScope): boolean {
  return scope.userWorkspaceKey === getActiveUserWorkspaceKey() && scope.workspaceKey === getActiveWorkspaceKey();
}

export function getUserWorkspaceToken(userWorkspaceKey = getActiveUserWorkspaceKey()): string {
  if (typeof window === 'undefined' || !WORKSPACE_KEY_PATTERN.test(userWorkspaceKey)) return '';
  try {
    return window.sessionStorage.getItem(`biUserWorkspaceToken:${userWorkspaceKey}`) || '';
  } catch {
    return '';
  }
}

export function setUserWorkspaceToken(userWorkspaceKey: string, token: string): void {
  if (typeof window === 'undefined') return;
  const key = String(userWorkspaceKey || '').trim().toLowerCase();
  if (!WORKSPACE_KEY_PATTERN.test(key)) throw new Error('用户工作区键格式错误');
  try {
    if (token) window.sessionStorage.setItem(`biUserWorkspaceToken:${key}`, token);
    else window.sessionStorage.removeItem(`biUserWorkspaceToken:${key}`);
  } catch {
  }
}

function workspaceStorageKey(baseKey: string): string {
  const userWorkspaceKey = getActiveUserWorkspaceKey();
  const workspaceKey = getActiveWorkspaceKey();
  if (!userWorkspaceKey || !workspaceKey) throw new WorkspaceSelectorError();
  return `${baseKey}:${userWorkspaceKey}:${workspaceKey}`;
}

export function readWorkspaceStorage(baseKey: string): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(workspaceStorageKey(baseKey));
  } catch {
    return null;
  }
}

export function writeWorkspaceStorage(baseKey: string, value: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(workspaceStorageKey(baseKey), value);
  } catch {
  }
}

export function removeWorkspaceStorage(baseKey: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.removeItem(workspaceStorageKey(baseKey));
  } catch {
  }
}
