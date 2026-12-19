import { useRef, useState } from 'react';
import type { Layout } from 'react-grid-layout';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  createDashboard as createDashboardConfig, fetchDashboardData, saveDashboardModules,
  updateDashboard as updateDashboardConfig,
} from './dashboardApi';
import { cloneDashboardStateForCopy } from './dashboardCreateModel';
import { restoreDashboardState } from './dashboardModel';
import { createOperationKey } from './operationApi';
import type { DashboardDeleteDialogState, DashboardDialogState } from './DashboardDialogs';
import type { DashboardDataPayload } from './types';
import type { useDashboardActionRequest } from './useDashboardActionRequest';
import type { useDashboardDraft } from './useDashboardDraft';
import { getPayloadRequestScope } from './workspaceClient';

type Options = {
  payload: DashboardDataPayload | null;
  activeDashboardKey: string;
  dashboardDirty: boolean;
  currentDraft: ReturnType<typeof useDashboardDraft>['draft'];
  getDashboardModuleCounts: (deleting: boolean) => Map<string, number>;
  dashboardActionRequest: ReturnType<typeof useDashboardActionRequest>;
  requireDeleteNameConfirmation: boolean;
  requestDiscardDashboardChanges: (label: string, action: (data?: DashboardDataPayload) => void) => void;
  loadDashboardFromPayload: (data: DashboardDataPayload, key: string) => void;
  setPayload: (data: DashboardDataPayload) => void;
  setArea: (area: 'dashboards') => void;
  setEditMode: (edit: boolean) => void;
};

export function useDashboardPageActions({
  payload, activeDashboardKey, dashboardDirty, currentDraft, getDashboardModuleCounts, dashboardActionRequest,
  requireDeleteNameConfirmation, requestDiscardDashboardChanges,
  loadDashboardFromPayload, setPayload, setArea, setEditMode,
}: Options) {
  const [dashboardDialog, setDashboardDialog] = useState<DashboardDialogState | null>(null);
  const [dashboardDeleteDialog, setDashboardDeleteDialog] = useState<DashboardDeleteDialogState | null>(null);
  const dashboardModuleCounts = getDashboardModuleCounts(Boolean(dashboardDeleteDialog));
  const { beginWrite, canPublish, finish, busyAction } = dashboardActionRequest;
  const dashboardDialogBusy = busyAction === 'form';
  const dashboardDeleteBusy = busyAction === 'delete';
  const latestDraft = useRef(currentDraft);
  latestDraft.current = currentDraft;

  function manageDashboard(key: string, mode: 'rename' | 'duplicate' | 'delete', actionLabel: string) {
    function show(data = payload) {
      const dashboard = data?.config.dashboards.find(item => item.key === key);
      if (!dashboard) return Toast.warning('未找到目标看板，请刷新后再操作');
      const scope = getPayloadRequestScope(data);
      if (mode === 'delete') setDashboardDeleteDialog({ dashboard, confirmName: '', scope });
      else setDashboardDialog({ mode, dashboard, scope, name: dashboard.name + (mode === 'duplicate' ? ' - 副本' : ''),
        copyKey: mode === 'duplicate' ? createOperationKey('dashboard') : undefined });
    }
    if (key === activeDashboardKey) requestDiscardDashboardChanges(actionLabel, show);
    else show();
  }
  function renameDashboard(dashboardKey: string) {
    manageDashboard(dashboardKey, 'rename', '重命名仪表盘');
  }
  function duplicateDashboard(dashboardKey: string) {
    manageDashboard(dashboardKey, 'duplicate', '复制仪表盘');
  }
  function deleteDashboard(dashboardKey: string) {
    manageDashboard(dashboardKey, 'delete', '删除仪表盘');
  }
  async function reloadConflictedDashboard() {
    const key = dashboardDialog?.draft?.key;
    if (!key || key !== activeDashboardKey || dashboardDialogBusy) return;
    const lease = beginWrite(dashboardDialog?.scope, 'form');
    if (!lease) return;
    try {
      const next = await fetchDashboardData({ signal: lease.options.signal, scope: lease.options.requestScope });
      if (!canPublish(lease) || key !== latestDraft.current.dashboardKey || currentDraft.signature !== latestDraft.current.signature) return;
      if (!payload?.workspace || next.workspace?.userWorkspaceKey !== payload.workspace.userWorkspaceKey
        || next.workspace?.key !== payload.workspace.key) throw new Error('工作区已切换，已保留本页草稿');
      loadDashboardFromPayload(next, key);
      setDashboardDialog(null);
      setEditMode(false);
      Toast.success('已加载最新保存的内容');
    } catch (error) {
      if (canPublish(lease)) Toast.error(error instanceof Error ? error.message : '加载失败');
    } finally {
      finish(lease);
    }
  }
  function showDashboardAfterAction(data: DashboardDataPayload, nextKey: string, targetKey: string) {
    if ((dashboardDirty && targetKey !== activeDashboardKey) || latestDraft.current.signature !== currentDraft.signature) {
      setPayload(data);
      return;
    }
    loadDashboardFromPayload(data, nextKey);
    setArea('dashboards');
  }
  async function submitDashboardDialog() {
    if (!dashboardDialog) return;
    const name = dashboardDialog.name.trim();
    if (!name) {
      Toast.warning('请输入仪表盘名称');
      return;
    }
    const lease = beginWrite(dashboardDialog?.scope, 'form');
    if (!lease) return;
    try {
      if (dashboardDialog.mode === 'create') {
        const nextPayload = await createDashboardConfig({
          name,
          createdBy: dashboardDialog.createdBy,
          agentManaged: dashboardDialog.agentManaged,
        }, lease.options);
        if (!canPublish(lease)) return null;
        const previousDashboardKeys = new Set(payload?.config.dashboards.map((dashboard) => dashboard.key) ?? []);
        const createdCandidates = nextPayload.config.dashboards.filter((dashboard) => !previousDashboardKeys.has(dashboard.key));
        const createdDashboardKey = nextPayload.createdDashboardKey ?? (createdCandidates.length === 1 ? createdCandidates[0].key : '');
        if (!createdDashboardKey) {
          setPayload(nextPayload);
          setDashboardDialog(null);
          throw new Error('创建响应缺少可确认的仪表盘 ID，请刷新检查结果，不要重复提交');
        }
        loadDashboardFromPayload(nextPayload, createdDashboardKey);
        dashboardDialog.onCreated?.(createdDashboardKey);
        setArea('dashboards');
        Toast.success(`已新建仪表盘“${name}”`);
      } else if (dashboardDialog.mode === 'duplicate' || dashboardDialog.mode === 'recover') {
        const { dashboard, draft, copyKey: newKey } = dashboardDialog;
        const key = draft?.key ?? dashboard?.key;
        const scope = payload?.workspace;
        if (!payload || !key || !newKey || !scope?.key || !scope.userWorkspaceKey || (draft && key !== activeDashboardKey)) {
          throw new Error('看板或工作区已切换，请重新核对');
        }
        const source = draft ? currentDraft : restoreDashboardState(payload, key);
        const cloned = cloneDashboardStateForCopy(source.widgets, source.layout as Layout, source.filters, newKey);
        const savedPayload = await saveDashboardModules({
          dashboardKey: newKey, dashboardName: name, canvasWidthMode: source.canvasWidthMode,
          copyIntent: {
            mode: draft ? 'draft' : 'saved', sourceKey: key, revision: dashboard?.templateRevision ?? '',
            userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.key,
          },
          widgets: cloned.widgets, layout: cloned.layout.map(item => ({ ...item })), filters: cloned.filters,
        }, lease.options);
        if (!canPublish(lease)) return;
        if (savedPayload.savedDashboardKey !== newKey || !savedPayload.config.dashboards.some(d => d.key === newKey)) {
          throw new Error('未能确认副本标识，请先核对看板列表');
        }
        showDashboardAfterAction(savedPayload, newKey, key);
        Toast.success(`已另存为“${name}”`);
      } else {
        const dashboard = dashboardDialog.dashboard;
        if (!dashboard) throw new Error('缺少要重命名的仪表盘');
        if (name === dashboard.name) {
          setDashboardDialog(null);
          return;
        }
        const nextPayload = await updateDashboardConfig(dashboard.key, { action: 'update', name, expectedDashboardRevision: dashboard.templateRevision ?? '' }, lease.options);
        if (!canPublish(lease)) return;
        showDashboardAfterAction(nextPayload, dashboard.key, dashboard.key);
        Toast.success(`已重命名为“${name}”`);
      }
      setDashboardDialog(null);
    } catch (error) {
      if (!canPublish(lease)) return null;
      Toast.error(error instanceof Error ? error.message : '保存仪表盘失败');
    } finally {
      finish(lease);
    }
  }
  async function confirmDeleteDashboard() {
    const dashboard = dashboardDeleteDialog?.dashboard;
    if (!dashboard) return;
    if (requireDeleteNameConfirmation && dashboardDeleteDialog.confirmName.trim() !== dashboard.name) {
      Toast.warning('请输入完整仪表盘名称后再删除');
      return;
    }
    const lease = beginWrite(dashboardDeleteDialog.scope, 'delete');
    if (!lease) return;
    try {
      const nextPayload = await updateDashboardConfig(dashboard.key, { action: 'delete', expectedDashboardRevision: dashboard.templateRevision ?? '' }, lease.options);
      if (!canPublish(lease)) return null;
      const nextKey = nextPayload.config.dashboards?.[0]?.key ?? '';
      showDashboardAfterAction(nextPayload, nextKey, dashboard.key);
      setDashboardDeleteDialog(null);
      Toast.success(`已删除仪表盘“${dashboard.name}”`);
    } catch (error) {
      if (!canPublish(lease)) return;
      Toast.error(error instanceof Error ? error.message : '删除仪表盘失败');
    } finally {
      finish(lease);
    }
  }

  return {
    dashboardModuleCounts, setDashboardDialog, renameDashboard, duplicateDashboard, deleteDashboard,
    dashboardForm: {
      state: dashboardDialog?.draft ? {
        ...dashboardDialog, draft: { ...dashboardDialog.draft, widgets: currentDraft.widgets.length, filters: currentDraft.filters.length },
      } : dashboardDialog,
      busy: dashboardDialogBusy, onReload: reloadConflictedDashboard,
      onChange: (patch: Partial<Pick<DashboardDialogState, 'name'>>) =>
        setDashboardDialog(current => current ? { ...current, ...patch } : current),
      onClose: () => { if (!dashboardDialogBusy) setDashboardDialog(null); },
      onSubmit: submitDashboardDialog,
    },
    dashboardDelete: {
      state: dashboardDeleteDialog, busy: dashboardDeleteBusy, requireNameConfirmation: requireDeleteNameConfirmation,
      widgetCount: dashboardDeleteDialog && payload
        ? dashboardDeleteDialog.dashboard.templateWidgetCount ?? dashboardModuleCounts.get(dashboardDeleteDialog.dashboard.key) ?? 0 : 0,
      filterCount: dashboardDeleteDialog?.dashboard.filters?.length ?? 0,
      onChange: (confirmName: string) => setDashboardDeleteDialog(current => current ? { ...current, confirmName } : current),
      onClose: () => { if (!dashboardDeleteBusy) setDashboardDeleteDialog(null); },
      onConfirm: confirmDeleteDashboard,
    },
  };
}
