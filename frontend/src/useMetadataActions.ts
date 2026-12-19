import { useCallback, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import type { AiAssistantPreset } from './AiAssistantPanel';
import {
  deleteConnector as deleteConnectorConfig,
  saveConnector as saveConnectorConfig,
  syncConnector as syncConnectorConfig,
} from './api';
import { fetchDashboardData } from './dashboardApi';
import { deleteImportJob as deleteImportJobConfig } from './importApi';
import type { ImportJobDeleteDialogState } from './DashboardDialogs';
import type { ImportFollowUpTarget } from './importJobModel';
import { ApiResponseError } from './apiErrors';
import { buildRelationshipDeleteReview } from './metadataImpact';
import type { ConnectorActionDialogState, RelationshipDeleteDialogState } from './MetadataDialogs';
import { deleteRelationship as deleteRelationshipConfig, saveRelationship as saveRelationshipConfig } from './relationshipApi';
import { useMetadataActionChannel, type ScopedMetadataDialog } from './useMetadataActionChannel';
import type { LatestRequestLease, useLatestRequest } from './useLatestRequest';
import { getPayloadRequestScope, getWorkspaceRequestScope, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';
import type { useDashboardDraft } from './useDashboardDraft';
import { isWorkspaceTableModule, type Area, type PanelKind } from './workspaceNavigation';
import type {
  DashboardDataPayload,
  DataConnectorConfig,
  DataRelationshipConfig,
  RelationshipSaveDraft,
  ImportJobLog,
  ModuleImportResult,
} from './types';

type DashboardDataLease = LatestRequestLease & { scope: WorkspaceRequestScope };

type UseMetadataActionsOptions = {
  payload: DashboardDataPayload | null;
  setPayload: Dispatch<SetStateAction<DashboardDataPayload | null>>;
  area: Area;
  dashboardDirty: boolean;
  activeDashboardKey: string;
  requireDeleteNameConfirmation: boolean;
  setArea: Dispatch<SetStateAction<Area>>;
  setActiveModuleKey: Dispatch<SetStateAction<string>>;
  setActiveViewKey: Dispatch<SetStateAction<string>>;
  setContextTableKey: Dispatch<SetStateAction<string>>;
  setDashboardRecommendationTableKey: Dispatch<SetStateAction<string>>;
  setEditMode: Dispatch<SetStateAction<boolean>>;
  setAiAssistantPreset: Dispatch<SetStateAction<AiAssistantPreset | null>>;
  dashboardDataRequest: ReturnType<typeof useLatestRequest>;
  cancelDashboardActions: () => void;
  cancelSourceViewActions: () => void;
  requestDiscardDashboardChanges: (actionLabel: string, action: (nextPayload?: DashboardDataPayload) => void) => void;
  loadDashboardFromPayload: (payload: DashboardDataPayload, dashboardKey: string) => void;
  reconcileDashboardRefresh: ReturnType<typeof useDashboardDraft>['reconcileDashboardRefresh'];
  openPanel: (kind: Exclude<PanelKind, null>) => void;
};

export function useMetadataActions({
  payload,
  setPayload,
  area,
  dashboardDirty,
  activeDashboardKey,
  requireDeleteNameConfirmation,
  setArea,
  setActiveModuleKey,
  setActiveViewKey,
  setContextTableKey,
  setDashboardRecommendationTableKey,
  setEditMode,
  setAiAssistantPreset,
  dashboardDataRequest,
  cancelDashboardActions,
  cancelSourceViewActions,
  requestDiscardDashboardChanges,
  loadDashboardFromPayload,
  reconcileDashboardRefresh,
  openPanel,
}: UseMetadataActionsOptions) {
  const [connectorActionDialog, setConnectorActionDialog] = useState<ScopedMetadataDialog<ConnectorActionDialogState> | null>(null);
  const [connectorActionBusy, setConnectorActionBusy] = useState(false);
  const [relationshipDeleteDialog, setRelationshipDeleteDialog] = useState<ScopedMetadataDialog<RelationshipDeleteDialogState & { signature: string }> | null>(null);
  const [relationshipDeleteBusy, setRelationshipDeleteBusy] = useState(false);
  const [importJobDeleteDialog, setImportJobDeleteDialog] = useState<ScopedMetadataDialog<ImportJobDeleteDialogState> | null>(null);
  const [importJobDeleteBusy, setImportJobDeleteBusy] = useState(false);
  const [refreshingDashboard, setRefreshingDashboard] = useState(false);
  const [refreshRevision, setRefreshRevision] = useState(0);
  const refreshTarget = useRef({ payload, area, activeDashboardKey, dashboardDirty });
  refreshTarget.current = { payload, area, activeDashboardKey, dashboardDirty };
  const resetMetadataBusyStates = useCallback(() => {
    setConnectorActionBusy(false);
    setRelationshipDeleteBusy(false);
    setImportJobDeleteBusy(false);
  }, []);
  const {
    begin: beginConfigActionRequest, cancel: cancelConfigActions, run: runConfigAction,
    isCurrent: isCurrentConfigActionRequest, finish: finishConfigActionRequest,
  } = useMetadataActionChannel(resetMetadataBusyStates);
  const beginDashboardDataRequest = useCallback((showRefreshIndicator = false, scope = getWorkspaceRequestScope()) => {
    cancelDashboardActions();
    cancelSourceViewActions();
    cancelConfigActions();
    const lease = Object.assign(dashboardDataRequest.begin(), { scope });
    setRefreshingDashboard(showRefreshIndicator);
    return lease;
  }, [
    cancelDashboardActions,
    cancelSourceViewActions,
    cancelConfigActions,
    dashboardDataRequest.begin,
  ]);

  const isCurrentDashboardDataRequest = useCallback((lease: DashboardDataLease) => (
    dashboardDataRequest.isCurrent(lease) && isCurrentWorkspaceRequestScope(lease.scope)
  ), [dashboardDataRequest.isCurrent]);

  const finishDashboardDataRequest = useCallback((lease: DashboardDataLease) => {
    const owned = dashboardDataRequest.isCurrent(lease);
    if (owned) setRefreshingDashboard(false);
    dashboardDataRequest.finish(lease);
    return owned;
  }, [dashboardDataRequest.finish, dashboardDataRequest.isCurrent]);

  const requestScope = getPayloadRequestScope(payload);

  function saveRelationship(relationship: RelationshipSaveDraft, onConflict?: (message: string) => void) {
    return runConfigAction(
      requestScope,
      (options) => saveRelationshipConfig(relationship, options),
      (nextPayload) => {
        const current = refreshTarget.current;
        if (!current.dashboardDirty && relationship.migrateWidgets
          && relationship.confirmedWidgets?.some(w => w.dashboardKey === current.activeDashboardKey)) {
          loadDashboardFromPayload(nextPayload, current.activeDashboardKey);
        } else setPayload(nextPayload);
        const migratedCount = nextPayload.relationshipMigrationReceipt?.migratedCount ?? 0;
        Toast.success(migratedCount
          ? `已保存关联“${relationship.name}”并迁移 ${migratedCount} 个组件`
          : `已保存关联“${relationship.name}”`);
      },
      '保存关系失败', undefined, false, 'relationship-save', JSON.stringify(relationship),
      (error) => {
        if (!onConflict || !(error instanceof ApiResponseError) || error.code !== 'RELATIONSHIP_EDIT_CONFLICT') return false;
        onConflict(error.message);
        return true;
      },
    );
  }

  function deleteRelationship(relationship: DataRelationshipConfig) {
    const review = payload && buildRelationshipDeleteReview(payload, relationship.relationKey);
    if (review) setRelationshipDeleteDialog({ ...review, requestScope, confirmName: '' });
  }

  function confirmDeleteRelationship() {
    const dialog = relationshipDeleteDialog;
    const scope = dialog?.requestScope;
    if (!payload || !dialog || !scope || !hasSameScope(scope, requestScope) || !isCurrentWorkspaceRequestScope(scope)) return;
    const review = buildRelationshipDeleteReview(payload, dialog.relationship.relationKey);
    if (!review) {
      setRelationshipDeleteDialog(null);
      Toast.warning('关系已不存在');
      return;
    }
    if (review.signature !== dialog.signature) {
      setRelationshipDeleteDialog({ ...review, requestScope: scope, confirmName: '' });
      Toast.warning('关系或受影响组件已更新，请重新确认');
      return;
    }
    const { relationship, affectedWidgets } = review;
    const force = affectedWidgets.length > 0;
    if ((requireDeleteNameConfirmation || force || relationship.dependentViews?.length) && dialog.confirmName.trim() !== relationship.name) {
      Toast.warning('请输入完整关系名称后再删除');
      return;
    }
    return runConfigAction(
      scope,
      (options) => deleteRelationshipConfig(relationship, options, {
        force, confirmedWidgets: dialog.confirmedWidgets, confirmedViews: relationship.dependentViews,
      }),
      (nextPayload) => {
        setPayload(nextPayload);
        setRelationshipDeleteDialog(null);
        Toast.success(`已删除关联“${relationship.name}”`);
      },
      '删除关系失败',
      setRelationshipDeleteBusy,
    );
  }

  function deleteImportJob(job: ImportJobLog) {
    setImportJobDeleteDialog({ requestScope, job });
  }

  function confirmDeleteImportJob() {
    const job = importJobDeleteDialog?.job;
    if (!job) return;
    return runConfigAction(
      importJobDeleteDialog.requestScope,
      (options) => deleteImportJobConfig(job.jobKey, options),
      (nextPayload) => {
        setPayload(nextPayload);
        setImportJobDeleteDialog(null);
        Toast.success('已删除导入任务日志，不影响业务数据');
      },
      '删除导入任务日志失败',
      setImportJobDeleteBusy,
    );
  }

  async function saveConnector(connector: {
    connectorKey?: string;
    name: string;
    type: string;
    provider: string;
    status: string;
    config: Record<string, unknown>;
    schedule: Record<string, unknown>;
  }) {
    await runConfigAction(
      requestScope,
      (options) => saveConnectorConfig(connector, options),
      (nextPayload) => {
        setPayload(nextPayload);
        Toast.success(`已保存连接器“${connector.name}”`);
      },
      '保存连接器失败',
    );
  }

  function deleteConnector(connector: DataConnectorConfig) {
    setConnectorActionDialog({ requestScope, action: 'delete', connector, confirmName: '' });
  }

  function syncConnector(connector: DataConnectorConfig) {
    if (!connector.capabilities.executable) return void Toast.warning(connector.capabilities.reason);
    setConnectorActionDialog({ requestScope, action: 'sync', connector, confirmName: '' });
  }

  function confirmConnectorAction() {
    const action = connectorActionDialog?.action;
    const connector = connectorActionDialog?.connector;
    if (!action || !connector) return;
    if ((action === 'sync' || requireDeleteNameConfirmation) && connectorActionDialog.confirmName.trim() !== connector.name) {
      Toast.warning(`请输入完整连接器名称后再${action === 'sync' ? '同步' : '删除'}`);
      return;
    }
    return runConfigAction(
      connectorActionDialog.requestScope,
      (options) => action === 'sync'
        ? syncConnectorConfig(connector, options)
        : deleteConnectorConfig(connector, options),
      (nextPayload) => {
        setPayload(nextPayload);
        setConnectorActionDialog(null);
        const syncPayload = nextPayload as DashboardDataPayload & {
          connectorSync?: { importResult?: ModuleImportResult };
          recoverySnapshot?: WorkspaceSnapshotInfo;
        };
        const result = action === 'sync'
          ? syncPayload.connectorSync?.importResult
          : undefined;
        const recoveryReceipt = action === 'sync' && syncPayload.recoverySnapshot?.status === 'ready'
          ? `；已创建恢复点“${syncPayload.recoverySnapshot.label}”`
          : '';
        if (result) {
          const changedRows = (result.insertedRows ?? 0) + (result.overwrittenRows ?? 0) + (result.updatedRows ?? 0);
          const receipt = result.jobKey ? `，任务回执 ${result.jobKey}` : '';
          if (changedRows === 0) {
            Toast.info(`同步完成：没有新增或变更，跳过 ${result.skippedRows ?? 0} 行${receipt}${recoveryReceipt}`);
          } else {
            Toast.success(`同步完成：导入 ${result.importedRows} 行，新增 ${result.insertedRows ?? 0} 行，覆盖 ${result.overwrittenRows ?? 0} 行，补齐 ${result.updatedRows ?? 0} 行，跳过 ${result.skippedRows ?? 0} 行${receipt}${recoveryReceipt}`);
          }
        } else {
          Toast.success(action === 'sync' ? `已同步连接器“${connector.name}”${recoveryReceipt}` : `已删除连接器“${connector.name}”`);
        }
      },
      action === 'sync' ? '连接器同步失败' : '删除连接器失败',
      setConnectorActionBusy,
      false,
      action === 'sync' ? 'connector-sync' : '',
      action === 'sync' ? `connector:${connector.connectorKey}:sync` : '',
    );
  }

  function resolveImportFollowUpModule(target: ImportFollowUpTarget, sourcePayload = payload) {
    return sourcePayload?.config.navigation.find((module) => (
      module.type === 'table'
      && module.tableKey
      && (module.tableKey === target.tableKey || module.moduleKey === target.moduleKey)
    ));
  }

  function openImportFollowUpTable(target: ImportFollowUpTarget, panelKind?: Exclude<PanelKind, null>) {
    const action = (nextPayload?: DashboardDataPayload) => {
      const module = resolveImportFollowUpModule(target, nextPayload ?? payload);
      if (!module?.tableKey) {
        Toast.warning(`找不到导入数据源：${target.tableName || target.tableKey || '未指定'}`);
        return;
      }
      setActiveModuleKey(module.moduleKey);
      setContextTableKey(module.tableKey);
      setArea('sources');
      if (panelKind) openPanel(panelKind);
    };
    if (area === 'dashboards') requestDiscardDashboardChanges('打开导入数据源', action);
    else action();
  }

  function openImportFollowUpRelationships(target: ImportFollowUpTarget) {
    const action = (nextPayload?: DashboardDataPayload) => {
      const module = resolveImportFollowUpModule(target, nextPayload ?? payload);
      if (module?.tableKey) {
        setActiveModuleKey(module.moduleKey);
        setContextTableKey(module.tableKey);
      }
      setArea('connectors');
      Toast.info(module?.name ? `已打开关联；点击“推荐关系”后可分析“${module.name}”相关候选` : '已打开关联；点击“推荐关系”开始分析');
    };
    if (area === 'dashboards') requestDiscardDashboardChanges('打开关联', action);
    else action();
  }

  function openImportFollowUpRecommendations(target: ImportFollowUpTarget) {
    requestDiscardDashboardChanges('打开推荐组件', (nextPayload) => {
      const sourcePayload = nextPayload ?? payload;
      if (!sourcePayload) return;
      const module = resolveImportFollowUpModule(target, sourcePayload);
      loadDashboardFromPayload(sourcePayload, activeDashboardKey);
      if (module?.tableKey) setDashboardRecommendationTableKey(module.tableKey);
      setArea('dashboards');
      setEditMode(true);
      Toast.success(module?.name ? `已按“${module.name}”打开看板推荐` : '已打开看板推荐');
    });
  }

  function askImportFollowUp(target: ImportFollowUpTarget) {
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const module = resolveImportFollowUpModule(target);
    const sourceName = target.tableName || module?.name || target.tableKey || '刚导入的数据源';
    const parts = [
      `我刚导入了「${sourceName}」`,
      target.filename ? `文件名：${target.filename}` : '',
      target.postImport
        ? `系统已有导入后结果：字段语义 ${target.postImport.semanticFields} 个、指标 ${target.postImport.metrics} 个、口径草案 ${target.postImport.calculatedFieldDrafts?.length ?? 0} 个、索引建议 ${target.postImport.indexRecommendations.length} 个；字段画像与关系候选尚未自动计算。`
        : '',
      '请分析字段、关系、口径并生成看板草案。',
      module?.tableKey ? `目标数据表：${module.name}（${module.tableKey}）` : `目标数据表：${target.tableKey}`,
    ].filter(Boolean).join('\n');
    setAiAssistantPreset({ key: `import-followup-${Date.now()}`, prompt: parts, autoRun: true, scope: requestScope });
    openPanel('agentAsk');
  }

  function handleImportComplete(nextPayload: DashboardDataPayload | undefined, result?: { tableKey?: string; moduleKey?: string }) {
    if (nextPayload) setPayload(nextPayload);
    if (result?.tableKey) setContextTableKey(result.tableKey);
    if (result?.moduleKey) setActiveModuleKey(result.moduleKey);
    if (result?.moduleKey || result?.tableKey) setArea('workflow');
  }

  function handleConfigApplied(nextPayload: DashboardDataPayload) {
    const nextDashboardKey = nextPayload.config.dashboards?.some((dashboard) => dashboard.key === activeDashboardKey)
      ? activeDashboardKey
      : nextPayload.config.dashboards?.[0]?.key ?? '';
    const firstTable = nextPayload.config.navigation.find(isWorkspaceTableModule);
    loadDashboardFromPayload(nextPayload, nextDashboardKey);
    setActiveModuleKey(firstTable?.moduleKey ?? '');
    setActiveViewKey(nextPayload.config.tableViews[0]?.viewKey ?? '');
    setArea('dashboards');
  }

  function refreshDashboard() {
    requestDiscardDashboardChanges('刷新数据', (saved) => {
      void performRefreshDashboard(saved ?? payload);
    });
  }

  const refreshDashboardDataOnly = useCallback(async (scope?: WorkspaceRequestScope) => {
    const lease = beginDashboardDataRequest(false, scope);
    try {
      const nextPayload = await fetchDashboardData({ signal: lease.controller.signal, scope: lease.scope });
      if (!isCurrentDashboardDataRequest(lease)) return;
      setPayload(nextPayload);
    } catch (error) {
      if (isCurrentDashboardDataRequest(lease)) throw error;
    } finally {
      finishDashboardDataRequest(lease);
    }
  }, [beginDashboardDataRequest, finishDashboardDataRequest, isCurrentDashboardDataRequest, setPayload]);

  async function performRefreshDashboard(expected: DashboardDataPayload | null) {
    const lease = beginDashboardDataRequest(true);
    try {
      const nextPayload = await fetchDashboardData({ signal: lease.controller.signal, scope: lease.scope });
      if (!isCurrentDashboardDataRequest(lease)) return;
      const target = refreshTarget.current;
      if (target.dashboardDirty || target.payload !== expected || target.area !== area || target.activeDashboardKey !== activeDashboardKey) {
        Toast.warning('刷新期间页面或看板已更新，已保留当前内容。需要时请重新刷新。');
        return;
      }
      const outcome = reconcileDashboardRefresh(nextPayload);
      if (outcome === 'blocked') {
        Toast.warning('刷新数据中的当前仪表盘已不存在，请先处理未保存改动');
        return;
      }
      setPayload(nextPayload);
      setActiveModuleKey((current) => nextPayload.config.navigation.some((module) => module.moduleKey === current)
        ? current
        : nextPayload.config.navigation.find(isWorkspaceTableModule)?.moduleKey ?? '');
      setActiveViewKey((current) => nextPayload.config.tableViews.some((view) => view.viewKey === current)
        ? current
        : nextPayload.config.tableViews[0]?.viewKey ?? '');
      setRefreshRevision(value => value + 1);
      if (outcome === 'applied') setDashboardRecommendationTableKey('');
      Toast.success('已刷新仪表盘数据和配置');
    } catch (error) {
      if (!isCurrentDashboardDataRequest(lease)) return;
      Toast.error(error instanceof Error ? error.message : '刷新失败');
    } finally {
      finishDashboardDataRequest(lease);
    }
  }

  return [
    [
      connectorActionDialog, setConnectorActionDialog, connectorActionBusy,
      relationshipDeleteDialog, setRelationshipDeleteDialog, relationshipDeleteBusy,
      importJobDeleteDialog, setImportJobDeleteDialog, importJobDeleteBusy,
    ],
    [
      refreshingDashboard, refreshRevision,
      beginDashboardDataRequest, isCurrentDashboardDataRequest, finishDashboardDataRequest,
      beginConfigActionRequest, isCurrentConfigActionRequest, finishConfigActionRequest,
    ],
    [
      saveRelationship, deleteRelationship, confirmDeleteRelationship,
      deleteImportJob, confirmDeleteImportJob,
      saveConnector, deleteConnector, syncConnector, confirmConnectorAction,
    ],
    [
      openImportFollowUpTable, openImportFollowUpRelationships,
      openImportFollowUpRecommendations, askImportFollowUp,
    ],
    [
      handleImportComplete, handleConfigApplied,
      refreshDashboard, refreshDashboardDataOnly,
    ],
  ] as const;
}
