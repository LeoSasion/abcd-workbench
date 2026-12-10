import { useCallback, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { createTableView, updateNavigationModule, updateTableView } from './sourceApi';
import { buildSourceDeleteImpact } from './metadataImpact';
import { useMetadataActionChannel, type ScopedMetadataDialog } from './useMetadataActionChannel';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';
import { createDefaultPivotConfig } from './pivotModel';
import type {
  SourceDeleteDialogState,
  SourceRenameDialogState,
  ViewDeleteDialogState,
  ViewDialogState,
} from './ViewSourceDialogs';
import { isWorkspaceTableModule, type Area } from './workspaceNavigation';
import type { DashboardDataPayload, NavigationModule, TableViewConfig } from './types';
type UseSourceViewActionsOptions = {
  payload: DashboardDataPayload | null;
  setPayload: Dispatch<SetStateAction<DashboardDataPayload | null>>;
  activeModuleKey: string;
  activeViewKey: string;
  contextTableKey: string;
  requireDeleteNameConfirmation: boolean;
  setArea: Dispatch<SetStateAction<Area>>;
  setActiveModuleKey: Dispatch<SetStateAction<string>>;
  setActiveViewKey: Dispatch<SetStateAction<string>>;
  setContextTableKey: Dispatch<SetStateAction<string>>;
};
export function useSourceViewActions({
  payload,
  setPayload,
  activeModuleKey,
  activeViewKey,
  contextTableKey,
  requireDeleteNameConfirmation,
  setArea,
  setActiveModuleKey,
  setActiveViewKey,
  setContextTableKey,
}: UseSourceViewActionsOptions) {
  const [viewDialog, setViewDialog] = useState<ScopedMetadataDialog<ViewDialogState> | null>(null);
  const [viewDialogBusy, setViewDialogBusy] = useState(false);
  const [viewDeleteDialog, setViewDeleteDialog] = useState<ScopedMetadataDialog<ViewDeleteDialogState> | null>(null);
  const [viewDeleteBusy, setViewDeleteBusy] = useState(false);
  const [sourceRenameDialog, setSourceRenameDialog] = useState<ScopedMetadataDialog<SourceRenameDialogState> | null>(null);
  const [sourceRenameBusy, setSourceRenameBusy] = useState(false);
  const [sourceDeleteDialog, setSourceDeleteDialog] = useState<ScopedMetadataDialog<SourceDeleteDialogState> | null>(null);
  const [sourceDeleteBusy, setSourceDeleteBusy] = useState(false);
  const resetBusyStates = useCallback(() => {
    setViewDialogBusy(false);
    setViewDeleteBusy(false);
    setSourceRenameBusy(false);
    setSourceDeleteBusy(false);
  }, []);
  const {
    cancel: cancelSourceViewActions, begin: beginSourceViewActionRequest, run: runSourceViewAction,
    isCurrent: isCurrentSourceViewActionRequest, finish: finishSourceViewActionRequest,
  } = useMetadataActionChannel(resetBusyStates);

  const requestScope = getPayloadRequestScope(payload);

  function getContextTableModule() {
    if (!payload) return undefined;
    const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
    const activeView = payload.config.tableViews.find((view) => view.viewKey === activeViewKey);
    const activeModule = payload.config.navigation.find((module) => module.moduleKey === activeModuleKey);
    const activeViewModule = activeView
      ? tableModules.find((module) => module.moduleKey === activeView.moduleKey || module.tableKey === activeView.tableKey)
      : undefined;
    const activeTableModule = activeModule?.type === 'table' && activeModule.tableKey ? activeModule : undefined;
    const contextModule = contextTableKey
      ? tableModules.find((module) => module.tableKey === contextTableKey)
      : undefined;
    return activeViewModule ?? activeTableModule ?? contextModule ?? tableModules[0];
  }

  function openCreateView(module: NavigationModule | undefined, analysisType: 'detail' | 'pivot') {
    if (!module) {
      Toast.warning('请先导入一张数据源表');
      return;
    }
    setViewDialog({
      requestScope,
      mode: 'create',
      module,
      analysisType,
      name: analysisType === 'pivot' ? `${module.name}透视表` : `${module.name}视图`,
      tagName: analysisType === 'pivot' ? '交叉汇总分析' : '保存的筛选口径',
    });
  }

  function createViewFromContext() {
    openCreateView(getContextTableModule(), 'detail');
  }

  function createPivotViewFromSource(module: NavigationModule) {
    openCreateView(module, 'pivot');
  }

  function saveSourceView(module: NavigationModule, config: Record<string, unknown>) {
    setViewDialog({ requestScope, mode: 'saveSource', module, name: `${module.name}视图`, tagName: '保存的筛选口径', config });
  }

  function saveDrilldownView(module: NavigationModule, config: Record<string, unknown>, name: string) {
    setViewDialog({ requestScope, mode: 'saveDrilldown', module, name, tagName: '下钻明细', config });
  }

  function renameView(view: TableViewConfig) {
    setViewDialog({ requestScope, mode: 'rename', view, name: view.name, tagName: view.tagName });
  }

  function duplicateView(view: TableViewConfig) {
    setViewDialog({ requestScope, mode: 'duplicate', view, name: `${view.name} - 副本`, tagName: view.tagName || '保存的筛选口径' });
  }

  async function saveViewConfig(
    view: TableViewConfig, config: Record<string, unknown>, onCommitted?: (views: TableViewConfig[]) => void,
  ) {
    await runSourceViewAction(
      requestScope,
      (options) => updateTableView(view, { action: 'update', config }, options),
      (nextPayload) => {
        onCommitted?.(nextPayload.config.tableViews);
        setPayload(nextPayload);
        Toast.success(`已保存视图“${view.name}”的配置`);
      },
      '保存视图配置失败',
      undefined,
      true,
    );
  }

  function deleteView(view: TableViewConfig) {
    setViewDeleteDialog({ requestScope, view });
  }

  async function submitViewDialog() {
    if (!payload || !viewDialog) return;
    const name = viewDialog.name.trim();
    const tagName = viewDialog.tagName.trim();
    if (!name) {
      Toast.warning('请输入视图名称');
      return;
    }
    if (viewDialog.mode === 'rename') {
      const view = viewDialog.view;
      if (!view) {
        Toast.error('缺少要更新的视图');
        return;
      }
      if (name === view.name && tagName === view.tagName) {
        setViewDialog(null);
        return;
      }
      await runSourceViewAction(
        viewDialog.requestScope,
        (options) => updateTableView(view, { action: 'update', name, tagName }, options),
        (nextPayload) => {
          setPayload(nextPayload);
          setActiveViewKey(nextPayload.updatedViewKey ?? view.viewKey);
          setArea('views');
          setViewDialog(null);
          Toast.success(`已更新视图“${name}”`);
        },
        '保存视图失败',
        setViewDialogBusy,
      );
      return;
    }
    const view = viewDialog.view;
    const selectedCreateModule = viewDialog.mode === 'create'
      ? payload.config.navigation.find((item) => (
          item.type === 'table'
          && Boolean(item.tableKey)
          && item.moduleKey === viewDialog.module?.moduleKey
        ))
      : undefined;
    if (viewDialog.mode === 'create' && !selectedCreateModule?.tableKey) {
      Toast.warning('请选择有效的主数据源');
      return;
    }
    const module = selectedCreateModule
      ?? viewDialog.module
      ?? (view ? payload.config.navigation.find((item) => item.moduleKey === view.moduleKey || item.tableKey === view.tableKey) : undefined);
    if (!module && !view) {
      Toast.error('缺少视图来源数据表');
      return;
    }
    const tableKey = view?.tableKey ?? module?.tableKey ?? '';
    const moduleKey = view?.moduleKey ?? module?.moduleKey ?? '';
    const columns = payload.tableColumns[tableKey] ?? [];
    const defaultConfig = viewDialog.mode === 'create' && viewDialog.analysisType === 'pivot'
      ? createDefaultPivotConfig(payload, tableKey)
      : { columns, filters: [], sort: {}, search: '', rowHeight: 'standard' };
    await runSourceViewAction(
      viewDialog.requestScope,
      (options) => createTableView({
        moduleKey,
        tableKey,
        name,
        tagName,
        config: viewDialog.mode === 'duplicate' && view
          ? { ...view.config }
          : viewDialog.config
            ? { ...viewDialog.config }
            : defaultConfig,
      }, options),
      (nextPayload) => {
        setPayload(nextPayload);
        setActiveViewKey(nextPayload.createdViewKey
          ?? nextPayload.config.tableViews.find((item) => item.name === name && item.tableKey === tableKey)?.viewKey
          ?? nextPayload.config.tableViews[0]?.viewKey
          ?? '');
        if (moduleKey) setActiveModuleKey(moduleKey);
        setContextTableKey(tableKey);
        setArea('views');
        setViewDialog(null);
        Toast.success(viewDialog.mode === 'duplicate' ? `已复制视图“${name}”` : `已保存视图“${name}”`);
      },
      '保存视图失败',
      setViewDialogBusy,
    );
  }

  async function confirmDeleteView() {
    const view = viewDeleteDialog?.view;
    if (!view) return;
    await runSourceViewAction(
      viewDeleteDialog.requestScope,
      (options) => updateTableView(view, { action: 'delete' }, options),
      (nextPayload) => {
        setPayload(nextPayload);
        if (activeViewKey === view.viewKey) {
          const nextView = nextPayload.config.tableViews.find((item) => item.tableKey === view.tableKey);
          setActiveModuleKey(view.moduleKey);
          setContextTableKey(view.tableKey);
          setActiveViewKey(nextView?.viewKey ?? '');
        }
        setViewDeleteDialog(null);
        Toast.success(`已删除视图“${view.name}”`);
      },
      '删除视图失败',
      setViewDeleteBusy,
    );
  }

  function renameSource(module: NavigationModule) {
    setSourceRenameDialog({ requestScope, module, name: module.name });
  }

  async function submitSourceRename() {
    const module = sourceRenameDialog?.module;
    const nextName = sourceRenameDialog?.name.trim() ?? '';
    if (!module) return;
    if (!nextName) {
      Toast.warning('请输入数据源名称');
      return;
    }
    if (nextName === module.name) {
      setSourceRenameDialog(null);
      return;
    }
    await runSourceViewAction(
      sourceRenameDialog.requestScope,
      (options) => updateNavigationModule(module.moduleKey, { action: 'update', name: nextName }, options),
      (nextPayload) => {
        setPayload(nextPayload);
        setActiveModuleKey(module.moduleKey);
        setSourceRenameDialog(null);
        Toast.success(`已重命名为“${nextName}”`);
      },
      '重命名失败',
      setSourceRenameBusy,
    );
  }

  function deleteSource(module: NavigationModule) {
    if (!payload) return;
    setSourceDeleteDialog({ requestScope, module, confirmName: '', impact: buildSourceDeleteImpact(payload, module) });
  }

  async function confirmDeleteSource() {
    const module = sourceDeleteDialog?.module;
    const scope = sourceDeleteDialog?.requestScope;
    if (!module || !scope) return;
    if (requireDeleteNameConfirmation && sourceDeleteDialog.confirmName.trim() !== module.name) {
      Toast.warning('请输入完整数据源名称后再删除');
      return;
    }
    await runSourceViewAction(
      scope,
      (options) => updateNavigationModule(
        module.moduleKey,
        { action: 'delete' },
        options,
      ),
      (nextPayload) => {
        setPayload(nextPayload);
        const nextTable = nextPayload.config.navigation.find(isWorkspaceTableModule);
        setActiveModuleKey(nextTable?.moduleKey ?? '');
        setContextTableKey(nextTable?.tableKey ?? '');
        setSourceDeleteDialog(null);
        const recoveryReceipt = nextPayload.recoverySnapshot?.status === 'ready'
          ? `；已创建恢复点“${nextPayload.recoverySnapshot.label}”`
          : '';
        Toast.success(`已删除数据源“${module.name}”${recoveryReceipt}，页面将自动刷新`);
        window.setTimeout(() => { if (isCurrentWorkspaceRequestScope(scope)) window.location.reload(); }, 600);
      },
      '删除失败',
      setSourceDeleteBusy,
      false,
      'source-delete',
      `module:${module.moduleKey}`,
    );
  }

  return [
    [
      viewDialog, setViewDialog, viewDialogBusy,
      viewDeleteDialog, setViewDeleteDialog, viewDeleteBusy,
      sourceRenameDialog, setSourceRenameDialog, sourceRenameBusy,
      sourceDeleteDialog, setSourceDeleteDialog, sourceDeleteBusy,
    ],
    [
      cancelSourceViewActions,
      beginSourceViewActionRequest,
      isCurrentSourceViewActionRequest,
      finishSourceViewActionRequest,
    ],
    [
      createViewFromContext, createPivotViewFromSource, saveSourceView, saveDrilldownView,
      renameView, duplicateView, saveViewConfig, deleteView,
      submitViewDialog, confirmDeleteView,
      renameSource, submitSourceRename, deleteSource, confirmDeleteSource,
    ],
  ] as const;
}
