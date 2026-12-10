import { useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { ApiResponseError } from './apiClient';
import { createUserWorkspace as createUserWorkspaceConfig, createWorkspace as createWorkspaceConfig, updateUserWorkspacePassword, updateWorkspaceLifecycleStatus, verifyUserWorkspace } from './workspaceApi';
import { getActiveWorkspaceKey, getUserWorkspaceToken, setActiveUserWorkspaceKey, setActiveWorkspaceKey, setUserWorkspaceToken, type WorkspaceRequestScope } from './workspaceClient';
import type { UserWorkspaceInfo, WorkspaceInfo } from './types';
import type { WorkspaceScopeGuard, WorkspaceNavigationRegistry } from './workspaceNavigationTypes';
import { stableMutationErrorMessage, stableMutationFailureOutcome, useLatestRequest, type StableMutationOutcome } from './useLatestRequest';

const newReplayProof = () => crypto.randomUUID() + crypto.randomUUID();

export function useWorkspaceActions({
  requestScope,
  scopeIsCurrent,
  activeUserWorkspace,
  activeWorkspace,
  setUserWorkspaces,
  setWorkspaces,
  requestDiscardDashboardChanges: guardDashboardChanges,
}: WorkspaceScopeGuard & Omit<WorkspaceNavigationRegistry, 'userWorkspaces' | 'workspaces'> & {
  activeUserWorkspace?: UserWorkspaceInfo;
  activeWorkspace?: WorkspaceInfo;
}) {
  const [task, setTask] = useState<{ label?: string; targetKey?: string; action?: string } | null>(null);
  const busy = task !== null;
  const deleteRequest = useLatestRequest();
  const replayProofRef = useRef<{ operationKey: string; proof: string } | null>(null);

  function sandboxRequestScope(workspace?: WorkspaceInfo) {
    if (requestScope && (!workspace || workspace.userWorkspaceKey === requestScope.userWorkspaceKey) && scopeIsCurrent(requestScope)) return requestScope;
  }

  function publishRegistry(response: Awaited<ReturnType<typeof updateWorkspaceLifecycleStatus>>) {
    if ('userWorkspaces' in response) setUserWorkspaces(response.userWorkspaces);
    else setWorkspaces(response.workspaces);
  }

  async function runTask(
    run: (isCurrent: () => boolean) => Promise<void>,
    fallback: string,
    status: NonNullable<typeof task> & { requestScope?: WorkspaceRequestScope } = {},
  ) {
    const isCurrent = () => !status.requestScope || scopeIsCurrent(status.requestScope);
    if (busy || !isCurrent()) return;
    setTask(status);
    try {
      await run(isCurrent);
    } catch (error) {
      if (isCurrent()) Toast.error(error instanceof Error ? error.message : fallback);
    } finally {
      setTask(null);
    }
  }

  function activate(workspaceKey: string, userWorkspaceKey = '') {
    if (userWorkspaceKey) setActiveUserWorkspaceKey(userWorkspaceKey);
    setActiveWorkspaceKey(workspaceKey);
    window.location.reload();
  }

  function switchUserWorkspace(workspace: UserWorkspaceInfo, password = '', memberKey = 'local-owner') {
    if (workspace.key === activeUserWorkspace?.key) return;
    guardDashboardChanges('切换用户工作区', () => {
      void runTask(async () => {
        if (workspace.passwordRequired && !getUserWorkspaceToken(workspace.key)) {
          const verification = await verifyUserWorkspace(workspace.key, password, memberKey);
          setUserWorkspaceToken(workspace.key, verification.token);
        }
        activate(workspace.defaultWorkspaceKey, workspace.key);
      }, '切换用户工作区失败');
    });
  }

  function createUserWorkspace(name: string, passwordMode: 'set' | 'none', password: string, confirmPassword: string) {
    guardDashboardChanges('创建并切换用户工作区', () => {
      void runTask(async () => {
        const response = await createUserWorkspaceConfig({ name, passwordMode, password, confirmPassword,
          sourceWorkspaceKey: activeWorkspace?.key ?? getActiveWorkspaceKey() });
        setUserWorkspaceToken(response.userWorkspace.key, response.token);
        Toast.success(`已创建用户工作区：${response.userWorkspace.name}`);
        activate(response.workspace.key, response.userWorkspace.key);
      }, '创建用户工作区失败');
    });
  }

  function updateWorkspaceLifecycle(
    workspace: WorkspaceInfo | UserWorkspaceInfo,
    action: 'archive' | 'restore',
    operationKey?: string,
    onSuccess?: () => void,
  ) {
    const user = 'defaultWorkspaceKey' in workspace;
    const requestScope = user ? undefined : sandboxRequestScope(workspace);
    if (!user && (!requestScope || (action === 'archive' && workspace.key === requestScope.workspaceKey))) return;
    const restoring = action === 'restore';
    const verb = restoring ? '恢复' : '归档';
    void runTask(async (isCurrent) => {
      const response = await updateWorkspaceLifecycleStatus(workspace, action, { requestScope, operationKey });
      if (!isCurrent()) return;
      publishRegistry(response);
      onSuccess?.();
      if (!restoring && 'userWorkspaces' in response && response.activeUserWorkspaceKey !== workspace.key) {
        setActiveUserWorkspaceKey(response.activeUserWorkspaceKey);
        window.location.reload();
        return;
      }
      Toast.success(`已${verb}：${workspace.name}`);
    }, `${verb}${user ? '用户' : ''}工作区失败`, {
      label: `正在${verb}“${workspace.name}”${restoring ? (user ? '并验证全部沙盒' : '并验证数据库') : ''}`,
      targetKey: workspace.key, action, requestScope,
    });
  }

  function changeUserWorkspacePassword(workspace: UserWorkspaceInfo, password: string, confirmPassword: string) {
    void runTask(async () => {
      const response = await updateUserWorkspacePassword(workspace.key, { password, confirmPassword });
      setUserWorkspaceToken(workspace.key, response.token);
      setUserWorkspaces((current) => current.map((item) => item.key === workspace.key ? response.userWorkspace : item));
      Toast.success('用户工作区密码已保存');
    }, '更新用户工作区密码失败');
  }

  function switchWorkspace(workspace: WorkspaceInfo) {
    const requestScope = sandboxRequestScope(workspace);
    if (!requestScope || workspace.key === requestScope.workspaceKey || workspace.status === 'archived') return;
    guardDashboardChanges('切换工作区', () => {
      if (scopeIsCurrent(requestScope)) activate(workspace.key);
    });
  }

  function createWorkspace(name: string, mode: 'blank' | 'clone') {
    const requestScope = sandboxRequestScope();
    if (!requestScope) return;
    guardDashboardChanges('创建并切换工作区', () => {
      void runTask(async (isCurrent) => {
        const response = await createWorkspaceConfig({ name, mode,
          sourceWorkspaceKey: requestScope.workspaceKey }, { requestScope });
        if (!isCurrent()) return;
        setWorkspaces(response.workspaces);
        Toast.success(`已创建并切换到：${response.workspace.name}`);
        activate(response.workspace.key);
      }, '创建工作区失败', { requestScope });
    });
  }

  async function deleteNow(
    workspace: WorkspaceInfo | UserWorkspaceInfo,
    name: string,
    credentials?: { memberKey: string; password: string },
  ) {
    const user = 'defaultWorkspaceKey' in workspace;
    const requestScope = user ? undefined : sandboxRequestScope(workspace);
    if (busy || (!user && !requestScope)) return false;
    const scope = user ? 'user-workspace' : 'workspace';
    const lease = deleteRequest.beginMutation(`${scope}-delete`, `${scope}:${workspace.key}`, requestScope);
    let outcome: StableMutationOutcome = 'unknown';
    setTask({ label: `正在彻底删除“${workspace.name}”`, targetKey: workspace.key, action: 'delete' });
    try {
      if (user && workspace.passwordRequired && !getUserWorkspaceToken(workspace.key)) {
        const memberKey = credentials?.memberKey.trim() || 'local-owner';
        const password = credentials?.password ?? '';
        if (!password) throw new Error('请输入目标用户工作区的成员密码');
        const verification = await verifyUserWorkspace(workspace.key, password, memberKey, { signal: lease.controller.signal });
        if (!deleteRequest.isCurrent(lease)) return false;
        setUserWorkspaceToken(workspace.key, verification.token);
      }
      let replayProof: string | undefined;
      if (user) {
        const current = replayProofRef.current;
        replayProof = lease.operationKey && current?.operationKey === lease.operationKey ? current.proof : newReplayProof();
        if (lease.operationKey) replayProofRef.current = { operationKey: lease.operationKey, proof: replayProof };
      }
      const response = await updateWorkspaceLifecycleStatus(workspace, 'delete', {
        signal: lease.controller.signal,
        operationKey: lease.operationKey,
        confirmationName: name,
        replayProof, requestScope,
      });
      if (!deleteRequest.isCurrent(lease)) return false;
      outcome = 'succeeded';
      if (requestScope && !scopeIsCurrent(requestScope)) return false;
      publishRegistry(response);
      const receipt = 'recoverySnapshot' in response && response.recoverySnapshot?.status === 'ready'
        ? `；已创建恢复点“${response.recoverySnapshot.label}”` : '';
      Toast.success(`已彻底删除：${workspace.name}${receipt}`);
      return true;
    } catch (error) {
      if (!deleteRequest.isCurrent(lease)) return false;
      if (user && error instanceof ApiResponseError && [401, 403].includes(error.status)) setUserWorkspaceToken(workspace.key, '');
      outcome = stableMutationFailureOutcome(error);
      if (requestScope && !scopeIsCurrent(requestScope)) return false;
      Toast.error(outcome === 'unknown'
        ? stableMutationErrorMessage(error, user ? '彻底删除用户工作区' : '彻底删除工作区')
        : error instanceof Error ? error.message : '彻底删除工作区失败');
      return false;
    } finally {
      if (deleteRequest.isCurrent(lease)) setTask(null);
      if (outcome !== 'unknown' && replayProofRef.current?.operationKey === lease.operationKey) replayProofRef.current = null;
      deleteRequest.finishMutation(lease, outcome);
    }
  }
  return {
    task,
    switchUserWorkspace,
    createUserWorkspace,
    updateWorkspaceLifecycle,
    changeUserWorkspacePassword,
    switchWorkspace,
    createWorkspace,
    deleteNow,
  };
}
