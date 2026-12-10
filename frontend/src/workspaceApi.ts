import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import type {
  AppBootstrapResponse,
  UserWorkspaceInfo,
  UserWorkspaceRegistryResponse,
  WorkspaceInfo,
  WorkspaceMemberInfo,
  WorkspaceMemberRole,
  WorkspaceCreationSettingsReceipt,
  WorkspaceRegistryResponse,
  RequestOptions,
  ScopedRequestOptions,
} from './types';
import { getUserWorkspaceToken, type WorkspaceRequestScope } from './workspaceClient';
import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';
const targetHeaders = (userWorkspaceKey: string, contentType = false, operationKey = '') => ({
  ...(contentType ? { 'Content-Type': 'application/json' } : {}),
  ...(operationKey ? { 'X-BI-Operation-Key': operationKey } : {}),
  'X-BI-User-Workspace-Key': userWorkspaceKey,
  'X-BI-User-Workspace-Token': getUserWorkspaceToken(userWorkspaceKey),
});

const isAppBootstrap = (value: unknown) => isObject(value)
  && isObject(value.userWorkspaceRegistry) && Array.isArray(value.userWorkspaceRegistry.userWorkspaces)
  && isObject(value.workspaceRegistry) && Array.isArray(value.workspaceRegistry.workspaces)
  && isObject(value.session) && ['owner', 'editor', 'viewer'].includes(String(value.session.role || ''))
  && isObject(value.dashboardData) && isObject(value.dashboardData.config)
  && Array.isArray(value.dashboardData.config.navigation);

export async function fetchUserWorkspaces(options: RequestOptions = {}): Promise<UserWorkspaceRegistryResponse> {
  const response = await request('/api/user-workspaces', { signal: options.signal }, '用户工作区加载失败', { workspaceScope: 'none' });
  return parseJsonResponse(response, '用户工作区加载失败');
}

export async function fetchAppBootstrap(options: RequestOptions & { scope?: WorkspaceRequestScope } = {}): Promise<AppBootstrapResponse> {
  const response = await request('/api/app-bootstrap', { signal: options.signal }, '应用初始化失败', { scope: options.scope });
  return parseJsonResponse(response, '应用初始化失败', isAppBootstrap);
}

export async function createUserWorkspace(payload: { name: string; passwordMode: 'set' | 'none'; password: string; confirmPassword: string; sourceWorkspaceKey?: string }, options: RequestOptions = {}): Promise<{ userWorkspace: UserWorkspaceInfo; workspace: WorkspaceInfo; token: string } & WorkspaceCreationSettingsReceipt> {
  const response = await request('/api/user-workspaces', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), signal: options.signal,
  }, '创建用户工作区失败');
  return parseJsonResponse(response, '创建用户工作区失败');
}

export async function verifyUserWorkspace(userWorkspaceKey: string, password: string, memberKey = 'local-owner', options: RequestOptions = {}): Promise<{ verified: boolean; userWorkspaceKey: string; token: string; memberKey: string; role: WorkspaceMemberRole }> {
  const response = await request(`/api/user-workspaces/${encodeURIComponent(userWorkspaceKey)}/verify`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password, memberKey }), signal: options.signal,
  }, '用户工作区验证失败', { workspaceScope: 'none' });
  return parseJsonResponse(response, '用户工作区验证失败');
}

export async function updateUserWorkspacePassword(userWorkspaceKey: string, payload: { password: string; confirmPassword: string; currentPassword?: string; clear?: boolean }, options: RequestOptions = {}): Promise<{ userWorkspace: UserWorkspaceInfo; token: string }> {
  const response = await request(`/api/user-workspaces/${encodeURIComponent(userWorkspaceKey)}/password`, {
    method: 'POST', headers: targetHeaders(userWorkspaceKey, true), body: JSON.stringify(payload), signal: options.signal,
  }, '更新用户工作区密码失败');
  return parseJsonResponse(response, '更新用户工作区密码失败');
}

export async function updateUserWorkspaceStatus(userWorkspaceKey: string, action: 'archive' | 'restore' | 'delete', options: RequestOptions & { confirmationName?: string; replayProof?: string } = {}): Promise<{ userWorkspace: UserWorkspaceInfo; userWorkspaces: UserWorkspaceInfo[]; activeUserWorkspaceKey: string }> {
  const response = await request(`/api/user-workspaces/${encodeURIComponent(userWorkspaceKey)}`, {
    method: 'POST',
    headers: targetHeaders(userWorkspaceKey, true, options.operationKey),
    body: JSON.stringify({ action, ...(action === 'delete' ? { confirmationName: options.confirmationName ?? '', replayProof: options.replayProof ?? '' } : {}) }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function fetchWorkspaces(options: RequestOptions = {}): Promise<WorkspaceRegistryResponse> {
  const response = await request('/api/workspaces', { signal: options.signal }, '工作区加载失败');
  return parseJsonResponse(response, '工作区加载失败');
}
export async function createWorkspace(payload: { name: string; mode: 'blank' | 'clone'; sourceWorkspaceKey?: string }, options: ScopedRequestOptions = {}): Promise<{ workspace: WorkspaceInfo; workspaces: WorkspaceInfo[] } & WorkspaceCreationSettingsReceipt> {
  return postJson('/api/workspaces', payload, options, '创建工作区失败');
}

export async function updateWorkspaceStatus(workspaceKey: string, action: 'archive' | 'restore' | 'delete', options: ScopedRequestOptions & { confirmationName?: string } = {}): Promise<{
  workspace: WorkspaceInfo;
  workspaces: WorkspaceInfo[];
  recoverySnapshot?: WorkspaceSnapshotInfo;
}> {
  const label = action === 'archive' ? '归档工作区失败' : action === 'restore' ? '恢复工作区失败' : '彻底删除工作区失败';
  return postJson(`/api/workspaces/${encodeURIComponent(workspaceKey)}`,
    { action, ...(action === 'delete' ? { confirmationName: options.confirmationName ?? '' } : {}) }, options, label);
}

export function updateWorkspaceLifecycleStatus(workspace: UserWorkspaceInfo | WorkspaceInfo, action: 'archive' | 'restore' | 'delete', options: ScopedRequestOptions & { confirmationName?: string; replayProof?: string }) {
  return 'defaultWorkspaceKey' in workspace
    ? updateUserWorkspaceStatus(workspace.key, action, options)
    : updateWorkspaceStatus(workspace.key, action, options);
}

export async function fetchUserWorkspaceMembers(userWorkspaceKey: string, options: RequestOptions = {}): Promise<{ userWorkspaceKey: string; members: WorkspaceMemberInfo[]; count: number }> {
  const response = await request(`/api/user-workspaces/${encodeURIComponent(userWorkspaceKey)}/members`, {
    headers: targetHeaders(userWorkspaceKey), signal: options.signal,
  });
  return parseJsonResponse(response);
}

export async function saveUserWorkspaceMember(userWorkspaceKey: string, member: { memberKey: string; displayName: string; role: WorkspaceMemberRole; enabled?: boolean; password?: string }, options: RequestOptions = {}): Promise<{ userWorkspaceKey: string; member: WorkspaceMemberInfo }> {
  const response = await request(`/api/user-workspaces/${encodeURIComponent(userWorkspaceKey)}/members`, {
    method: 'POST', headers: targetHeaders(userWorkspaceKey, true), body: JSON.stringify(member), signal: options.signal,
  });
  return parseJsonResponse(response);
}
