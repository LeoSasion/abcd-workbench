import { useCallback, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { ApiResponseError } from './apiClient';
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
function updatedView(payload: DashboardDataPayload, view: TableViewConfig) {
  return payload.config.tableViews.find(v => v.viewKey === view.viewKey);
}

type UseSourceViewActionsOptions = {
  viewDrafts?: import('./viewDrafts').ViewDrafts;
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
  payload, viewDrafts,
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

  function saveSourceView(module: NavigationModule, config: Record<string, unknown>, summary?: string) {
    setViewDialog({ requestScope, mode: 'saveSource', module, name: `${module.name}视图`, tagName: summary ? '明细筛选' : '默认字段', config, summary });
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

  async function saveViewConfig(view: TableViewConfig, config: Record<string, unknown>, onCommitted?: (views: TableViewConfig[]) => void) {
    // Switching away and back remounts the editor. A reset to the old baseline
    // during the write becomes an unsaved edit if the submitted version wins.
    const draft = viewDrafts?.read(view);
    if (draft) draft.saving = config;
    try {
      await runSourceViewAction(
        requestScope,
        (options) => updateTableView(view, { action: 'update', config }, options),
        (nextPayload) => {
          onCommitted?.(nextPayload.config.tableViews);
          viewDrafts?.accepted(view, updatedView(nextPayload, view), config);
          setPayload(nextPayload);
          Toast.success(`已保存视图“${view.name}”的配置`);
        },
        '保存视图配置失败',
        undefined,
        true,
      );
    } catch (error) {
      if (!(error instanceof ApiResponseError) || error.committed !== false) throw error;
      if (draft?.saving === config && draft.reverted && viewDrafts?.read(view) === draft) viewDrafts.remember(view);
      if (error.code !== 'VIEW_EDIT_CONFLICT') throw error;
      const module = payload?.config.navigation.find(m => m.moduleKey === view.moduleKey && m.tableKey === view.tableKey);
      if (module) setViewDialog({ requestScope, mode: 'recover', name: view.name + ' · 本页副本', module, view, tagName: view.tagName, config });
    } finally {
      if (draft?.saving === config) delete draft.saving;
    }
  }

  function deleteView(view: TableViewConfig) {
    setViewDeleteDialog({ requestScope, view, dirty: Boolean(viewDrafts?.read(view)) });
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
          viewDrafts?.accepted(view, updatedView(nextPayload, view));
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
      ?? (view ? payload.config.navigation.find((item) => item.moduleKey === view.moduleKey && item.tableKey === view.tableKey) : undefined);
    if (!module?.sourceRevision) {
      Toast.error('无法确认来源表，请刷新后重新选择');
      return;
    }
    const tableKey = view?.tableKey ?? module?.tableKey ?? '';
    const moduleKey = view?.moduleKey ?? module?.moduleKey ?? '';
    const columns = payload.tableColumns[tableKey] ?? [];
    const defaultConfig = viewDialog.mode === 'create' && viewDialog.analysisType === 'pivot'
      ? createDefaultPivotConfig(payload, tableKey)
      : { columns, filters: [], sort: {}, search: '', rowHeight: 'standard' };
    const input = {
      moduleKey, tableKey, name, tagName, expectedSourceRevision: module.sourceRevision,
      config: viewDialog.mode === 'duplicate' && view ? view.config : viewDialog.config ?? defaultConfig,
    };
    await runSourceViewAction(
      viewDialog.requestScope,
      (options) => createTableView(input, options),
      (nextPayload) => {
        const key = nextPayload.createdViewKey;
        if (!key || !nextPayload.config.tableViews.some(item => item.viewKey === key && item.tableKey === tableKey)) {
          setViewDialog(null);
          throw new Error('创建回执缺少视图，请刷新列表核对，避免重复提交');
        }
        if (view && viewDialog.mode === 'recover') viewDrafts?.accepted(view, undefined, viewDialog.config);
        setPayload(nextPayload);
        setActiveViewKey(key);
        setActiveModuleKey(moduleKey);
        setContextTableKey(tableKey);
        setArea('views');
        setViewDialog(null);
        Toast.success(viewDialog.mode === 'duplicate' ? `已复制视图“${name}”` : `已保存视图“${name}”`);
      },
      '保存视图失败',
      setViewDialogBusy,
      false, 'view-create', JSON.stringify(input),
    );
  }

  async function confirmDeleteView() {
    const view = viewDeleteDialog?.view;
    if (!view) return;
    await runSourceViewAction(
      viewDeleteDialog.requestScope,
      (options) => updateTableView(view, { action: 'delete' }, options),
      (nextPayload) => {
        viewDrafts?.remember(view);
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
