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

export function getActiveWorkspaceKey(): string {
  return readWorkspaceSelector('biActiveWorkspaceKey', DEFAULT_WORKSPACE_KEY);
}

export function setActiveWorkspaceKey(workspaceKey: string): void {
  if (typeof window === 'undefined') return;
  const key = String(workspaceKey || '').trim().toLowerCase();
  if (!WORKSPACE_KEY_PATTERN.test(key)) throw new Error('工作区键格式错误');
  window.localStorage.setItem('biActiveWorkspaceKey', key);
}

export function getActiveUserWorkspaceKey(): string {
  return readWorkspaceSelector('biActiveUserWorkspaceKey', DEFAULT_USER_WORKSPACE_KEY);
}

export function setActiveUserWorkspaceKey(userWorkspaceKey: string): void {
  if (typeof window === 'undefined') return;
  const key = String(userWorkspaceKey || '').trim().toLowerCase();
  if (!WORKSPACE_KEY_PATTERN.test(key)) throw new Error('用户工作区键格式错误');
  window.localStorage.setItem('biActiveUserWorkspaceKey', key);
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
