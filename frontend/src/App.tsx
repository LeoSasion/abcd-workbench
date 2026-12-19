import { InterfaceProvider } from './InterfaceMode';
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, Dispatch, KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent, SetStateAction } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconArrowLeft, IconClose, IconRefresh } from '@douyinfe/semi-icons';
import { saveDashboardModules } from './dashboardApi';
import { useDashboardPageActions } from './useDashboardPageActions';
import { fetchAppBootstrap, fetchUserWorkspaces } from './workspaceApi';
import { ApiResponseError } from './apiClient';
import { type AiAssistantPreset } from './AiAssistantPanel';
import { AssetPanel } from './AssetPanel';
import { AppNavigationRail } from './AppNavigationRail';
import { AppTopbar } from './AppTopbar';
import type { WidgetPreset, WidgetRecommendation } from './dashboardRecommendations';
import type { RelationshipEdgeUsageItem } from './metadataImpact';
import type { ImportRetryPreset } from './importJobModel';
import { WorkspaceEmpty, WorkspaceLoadBoundary, WorkspaceLoading } from './WorkspaceLoadBoundary';
import { useRollingFilters } from './useRollingFilters';
import type { LastReport } from './apparelApi';
import type { BusinessDashboardAction, DashboardDiscardDialogState, WidgetDeleteDialogState, WidgetDuplicateDialogState } from './DashboardDialogs';
import { useDashboardDraft } from './useDashboardDraft';
import { useDashboardActionRequest } from './useDashboardActionRequest';
import { useLatestRequest } from './useLatestRequest';
import { isWorkspaceTableModule, PANEL_TITLES, VIEWER_BLOCKED_PANELS, type Area, type PanelKind } from './workspaceNavigation';

import { appendCopiedDashboardWidgetLayout, appendDashboardLayoutItems } from './dashboardLayout';
import type { AgentActionExecutionResult, AgentCommandAction } from './agentActionModel';
import { applyThemePalette, cacheThemeBootstrap, getUserPreferences, resolveThemePalette } from './theme';
import { readStoredBoolean, readStoredInteger, writeStoredPreference } from './browserPreferences';
import {
  getActiveUserWorkspaceKey,
  getActiveWorkspaceKey,
  getPayloadRequestScope,
  getPayloadRequestScopeKey,
  getWorkspaceRequestScope,
  hasSameScope,
  isCurrentWorkspaceRequestScope,
  acceptWorkspaceScope,
  setUserWorkspaceToken,
  WorkspaceSelectorError,
  type WorkspaceRequestScope,
} from './workspaceClient';

import { readAppRoute } from './appRoute';
import {
  LazyAppPanelBody,
  LazyDashboardEditor,
  LazyJobsWorkspace,
  LazyRelationshipWorkspace,
  LazySourceWorkspace,
  LazyViewWorkspace,
  LazyWorkspaceAccessRecovery,
  LazyWorkspaceSwitcher,
  LazyWorkflowWorkspace,
  preloadAppPanelBody,
  preloadDashboardEditor,
  preloadJobsWorkspace,
  preloadRelationshipWorkspace,
  preloadSourceWorkspace,
  preloadViewWorkspace,
  preloadWorkflowWorkspace,
} from './appLazyModules';
import { useAppRouteSync } from './useAppRouteSync';
import { useServiceConnection } from './useServiceConnection';
import { resizeHorizontalPanelWithKeyboard, useHorizontalPanelResize } from './useHorizontalPanelResize';
import { useMetadataActions } from './useMetadataActions';
import { useViewDrafts } from './viewDrafts';
import { useSourceViewActions } from './useSourceViewActions';
import type { DashboardCreatePreset } from './dashboardCreateModel';
import type { BusinessDashboardContext, BusinessDashboardPreview } from './businessDashboardTemplates';
import { createOperationKey } from './operationApi';
import { findTableModule, getDefaultLayoutForType, getRecommendationDuplicateKey, getWidgetSemanticKey, inferMeasureColumns, invalidateWidgetAnalysisReceipt, isDateLikeColumn } from './dashboardModel';
import { getWidgetView, pickWidgetDimension } from './dashboardWidgetModel';
import { capabilityBoolean, capabilityDefault, getChartCapability, WIDGET_NAME } from './chartCapabilities';
import type { AppBootstrapResponse, DashboardDataPayload, DashboardWidget, TableViewConfig, UserWorkspaceInfo, WorkspaceInfo } from './types';
import { getVirtualViewport } from './viewportFloor';

const LazyAppDialogLayer = lazy(async () => {
  const module = await import('./AppDialogLayer');
  return { default: module.AppDialogLayer };
});

const ASSET_PANEL_WIDTH_MIN = 220;
const ASSET_PANEL_WIDTH_MAX = 420;
const ASSET_PANEL_WIDTH_DEFAULT = 264;
const ASSET_PANEL_TOGGLE_RESIZE_DELAY_MS = 260;
export default function App() {
  const initialRoute = useRef(readAppRoute()).current;
  const [payload, setPayload] = useState<DashboardDataPayload | null>(null);
  const viewNavigationPayloadRef = useRef(payload);
  useLayoutEffect(() => { viewNavigationPayloadRef.current = payload; }, [payload]);
  const [userWorkspaces, setUserWorkspaces] = useState<UserWorkspaceInfo[]>([]);
  const [workspaces, setWorkspaces] = useState<WorkspaceInfo[]>([]);
  const [workspaceSession, setWorkspaceSession] = useState<AppBootstrapResponse['session']>({ memberKey: 'local-owner', role: 'owner' });
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [workspaceAuthRequired, setWorkspaceAuthRequired] = useState(false);
  const [area, setArea] = useState<Area>(initialRoute.area);
  const [lastReport, setLastReport] = useState<LastReport>();
  const [activeModuleKey, setActiveModuleKey] = useState<string>(initialRoute.moduleKey);
  const [focusRelation, setFocusRelation] = useState('');
  const {
    draft: dashboardDraft,
    selectedWidgetId, setSelectedWidgetId,
    setWidgets, setLayout, setFilters, setCanvasWidthMode,
    dashboardDirty,
    applyDashboardState, reconcileDashboardRefresh,
    classifyDashboardSaveResponse,
    acknowledgeDashboardSave,
  } = useDashboardDraft(initialRoute.dashboardKey);
  const { dashboardKey: activeDashboardKey, activeDashboard, widgets, layout, filters, canvasWidthMode, signature: draftSignature } = dashboardDraft;
  const resolvedFilters = useRollingFilters(filters);
  const latestDashboard = useRef([activeDashboardKey, draftSignature] as const);
  latestDashboard.current = [activeDashboardKey, draftSignature];
  const payloadScope = getPayloadRequestScope(payload);
  const dashboardOwnsPayload = dashboardDraft.scope != null && hasSameScope(dashboardDraft.scope, payloadScope);
  const [assetPanelWidth, setAssetPanelWidth] = useState(() => readStoredInteger(
    'biAssetPanelWidth',
    ASSET_PANEL_WIDTH_DEFAULT,
    ASSET_PANEL_WIDTH_MIN,
    ASSET_PANEL_WIDTH_MAX,
  ));
  const [assetPanelCollapsed, setAssetPanelCollapsed] = useState(() => readStoredBoolean('biAssetPanelCollapsed', false));
  const [focusAssetPanelExpanded, setFocusAssetPanelExpanded] = useState(false);
  const [relationshipNavigatorHost, setRelationshipNavigatorHost] = useState<HTMLDivElement | null>(null);
  const [activeViewKey, setActiveViewKey] = useState<string>(initialRoute.viewKey);
  const [agentHighlightedWidgetId, setAgentHighlightedWidgetId] = useState<string>('');
  const [panel, setPanel] = useState<PanelKind>(initialRoute.panel);
  const [agentHistoryOpen, setAgentHistoryOpen] = useState(false);
  const [agentRequestBusy, setAgentRequestBusy] = useState(false);
  const [tableImportExitBlocked, setTableImportExitBlocked] = useState(false);
  const [importRetryPreset, setImportRetryPreset] = useState<ImportRetryPreset | null>(null);
  const [aiAssistantPreset, setAiAssistantPreset] = useState<AiAssistantPreset | null>(null);
  const [editMode, setEditMode] = useState(false);
  const [activeTableContextKey, setActiveTableContextKey] = useState<string>('');
  const [dashboardRecommendationTableKey, setDashboardRecommendationTableKey] = useState<string>('');
  const panelTriggerRef = useRef<HTMLElement | null>(null);
  const assetPanelToggleResizeActivatedRef = useRef(false);
  const [businessDashboardDraft, setBusinessDashboardDraft] = useState<BusinessDashboardContext | null>(null);
  const [dashboardDiscardDialog, setDashboardDiscardDialog] = useState<DashboardDiscardDialogState | null>(null);
  const [widgetDeleteDialog, setWidgetDeleteDialog] = useState<WidgetDeleteDialogState | null>(null);
  const [widgetDuplicateDialog, setWidgetDuplicateDialog] = useState<WidgetDuplicateDialogState | null>(null);
  const [themeRevision, setThemeRevision] = useState(0);
  const [themePreviewKey, setThemePreviewKey] = useState('');
  const refreshThemeRendering = useCallback(() => setThemeRevision((current) => current + 1), []);
  const beginAssetPanelResize = useHorizontalPanelResize({
    width: assetPanelWidth,
    setWidth: setAssetPanelWidth,
    minWidth: ASSET_PANEL_WIDTH_MIN,
    maxWidth: ASSET_PANEL_WIDTH_MAX,
    direction: 'right',
    disabled: assetPanelCollapsed,
  });
  const dashboardDataRequest = useLatestRequest();
  const dashboardActionRequest = useDashboardActionRequest(() => getPayloadRequestScope(viewNavigationPayloadRef.current));
  const {
    busyAction,
    begin: beginDashboardActionRequest,
    beginWrite: beginDashboardWrite,
    canPublish: canPublishDashboardAction,
    matchesCurrentScope: matchesDashboardPayloadScope,
    cancel: cancelDashboardActions,
    isCurrent: isCurrentDashboardActionRequest,
    finish: finishDashboardActionRequest,
  } = dashboardActionRequest;
  const businessDashboardBusy = busyAction === 'business';
  const userPreferences = getUserPreferences(payload);
  const isViewer = workspaceSession.role === 'viewer';
  const viewDrafts = useViewDrafts(payload, workspaceSession, !workspaceAuthRequired && !isViewer);
  const effectiveEditMode = editMode && !isViewer;
  const templateTarget = useRef(payload);
  templateTarget.current = area === 'dashboards' && effectiveEditMode ? payload : null;
  const setDashboardEditMode: Dispatch<SetStateAction<boolean>> = useCallback((value) => setEditMode(isViewer ? false : value), [isViewer]);
  const [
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
  ] = useSourceViewActions({
    payload, viewDrafts,
    setPayload,
    activeModuleKey,
    activeViewKey,
    contextTableKey: activeTableContextKey,
    requireDeleteNameConfirmation: userPreferences.requireDeleteNameConfirmation,
    setArea,
    setActiveModuleKey,
    setActiveViewKey,
    setContextTableKey: setActiveTableContextKey,
  });
  const countedDashboardModules = payload?.config.dashboardModules;
  const getDashboardModuleCounts = useMemo(() => {
    const counts = new Map<string, number>();
    return (deleting: boolean) => {
      if (area !== 'dashboards' && !deleting) return new Map<string, number>();
      if (!counts.size) for (const module of countedDashboardModules ?? []) {
        const key = module.dashboardKey ?? 'default';
        counts.set(key, (counts.get(key) ?? 0) + 1);
      }
      return counts;
    };
  }, [area, countedDashboardModules]);
  const {
    dashboardForm, dashboardDelete, setDashboardDialog, dashboardModuleCounts,
    renameDashboard, duplicateDashboard, deleteDashboard,
  } = useDashboardPageActions({
    payload, activeDashboardKey, dashboardDirty, currentDraft: dashboardDraft,
    getDashboardModuleCounts, dashboardActionRequest, requireDeleteNameConfirmation: userPreferences.requireDeleteNameConfirmation,
    requestDiscardDashboardChanges, loadDashboardFromPayload, setPayload, setArea, setEditMode,
  });
  const [
    [
      connectorActionDialog, setConnectorActionDialog, connectorActionBusy,
      relationshipDeleteDialog, setRelationshipDeleteDialog, relationshipDeleteBusy,
      importJobDeleteDialog, setImportJobDeleteDialog, importJobDeleteBusy,
    ],
    [
      refreshingDashboard, refreshRevision, beginDashboardDataRequest, isCurrentDashboardDataRequest, finishDashboardDataRequest,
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
  ] = useMetadataActions({
    payload, setPayload, area, dashboardDirty,
    activeDashboardKey,
    requireDeleteNameConfirmation: userPreferences.requireDeleteNameConfirmation,
    setArea, setActiveModuleKey, setActiveViewKey, setContextTableKey: setActiveTableContextKey,
    setDashboardRecommendationTableKey,
    setEditMode: setDashboardEditMode, setAiAssistantPreset,
    dashboardDataRequest,
    cancelDashboardActions,
    cancelSourceViewActions, requestDiscardDashboardChanges, loadDashboardFromPayload, reconcileDashboardRefresh, openPanel,
  });
  const dialogLayerOpen = Boolean(
    dashboardDiscardDialog || businessDashboardDraft || widgetDeleteDialog || widgetDuplicateDialog
    || viewDialog || viewDeleteDialog || sourceRenameDialog || sourceDeleteDialog || dashboardForm.state
    || dashboardDelete.state || connectorActionDialog || relationshipDeleteDialog || importJobDeleteDialog,
  );
  const dialogReturnFocusRef = useRef<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (dialogLayerOpen) {
      const active = document.activeElement;
      if (active instanceof HTMLElement && active !== document.body) dialogReturnFocusRef.current = active;
      return;
    }
    const target = dialogReturnFocusRef.current;
    requestAnimationFrame(() => { if (target?.isConnected) target.focus({ preventScroll: true }); });
  }, [dialogLayerOpen]);
  const applyViewSelection = useCallback((view: TableViewConfig, data: DashboardDataPayload) => {
    const module = data.config.navigation.find((item) => item.moduleKey === view.moduleKey || item.tableKey === view.tableKey);
    setActiveViewKey(view.viewKey);
    setActiveModuleKey(module?.moduleKey ?? view.moduleKey);
    setActiveTableContextKey(view.tableKey);
  }, []);
  const loadWorkspaceBootstrap = useCallback(async (reconnecting = false) => {
    const lease = beginDashboardDataRequest();
    if (!reconnecting) setLoading(true);
    if (!reconnecting) setLoadError('');
    try {
      const bootstrap = await fetchAppBootstrap({ signal: lease.controller.signal, scope: lease.scope });
      if (!isCurrentDashboardDataRequest(lease)) return false;
      const { userWorkspaceRegistry, workspaceRegistry, session, dashboardData: data } = bootstrap;
      if (!hasSameScope(lease.scope, getPayloadRequestScope(data))
        || (data.workspace && (data.workspace.userWorkspaceKey !== lease.scope.userWorkspaceKey || data.workspace.key !== lease.scope.workspaceKey))
        || userWorkspaceRegistry.activeUserWorkspaceKey !== lease.scope.userWorkspaceKey
        || !hasSameScope(lease.scope, { userWorkspaceKey: workspaceRegistry.activeUserWorkspaceKey, workspaceKey: workspaceRegistry.activeWorkspaceKey })) throw new Error('工作区响应与请求作用域不一致');
      setWorkspaceAuthRequired(false);
      acceptWorkspaceScope(userWorkspaceRegistry.activeUserWorkspaceKey, workspaceRegistry.activeWorkspaceKey, data.workspace);
      setWorkspaceSession(session);
      setUserWorkspaces(userWorkspaceRegistry.userWorkspaces);
      setWorkspaces(workspaceRegistry.workspaces);
      setPayload(data);
      if (reconnecting) return true;
      const route = readAppRoute();
      const tableModules = data.config.navigation.filter(isWorkspaceTableModule);
      const firstTable = tableModules.find((module) => module.moduleKey === route.moduleKey) ?? tableModules[0];
      const firstDashboardKey = data.config.dashboards?.find((dashboard) => dashboard.key === route.dashboardKey)?.key
        ?? data.config.dashboards?.find((dashboard) => data.config.dashboardModules.some((module) => module.dashboardKey === dashboard.key))?.key
        ?? data.config.dashboards?.[0]?.key ?? '';
      const firstView = data.config.tableViews.find((view) => view.viewKey === route.viewKey) ?? data.config.tableViews[0];
      if (route.area === 'views' && firstView) {
        applyViewSelection(firstView, data);
      } else {
        setActiveTableContextKey(firstTable?.tableKey ?? '');
        setActiveModuleKey(firstTable?.moduleKey ?? '');
        setActiveViewKey(firstView?.viewKey ?? '');
      }
      setArea(route.area);
      setPanel(route.panel);
      applyDashboardState(data, firstDashboardKey);
    } catch (error) {
      if (!isCurrentDashboardDataRequest(lease)) return false;
      if (reconnecting) throw error;
      const workspaceRecoveryRequired = error instanceof WorkspaceSelectorError
        || (error instanceof ApiResponseError && (
          error.status === 401
          || ([400, 404, 409].includes(error.status) && /(?:^|_)WORKSPACE_(?:NOT_FOUND|ARCHIVED|INACTIVE|SCOPE_(?:REQUIRED|INVALID))$/.test(error.code))
        ));
      if (workspaceRecoveryRequired) {
        const activeUserKey = lease.scope.userWorkspaceKey;
        let recoveryMessage = error.message || '当前工作区已失效，请重新选择或验证';
        if (activeUserKey) setUserWorkspaceToken(activeUserKey, '');
        try {
          const registry = await fetchUserWorkspaces({ signal: lease.controller.signal });
          if (!isCurrentDashboardDataRequest(lease)) return false;
          setUserWorkspaces(registry.userWorkspaces);
        } catch (registryError) {
          if (!isCurrentDashboardDataRequest(lease)) return false;
          recoveryMessage = registryError instanceof Error ? registryError.message : '用户工作区列表加载失败';
        }
        setPayload(null);
        setWorkspaceAuthRequired(true);
        setLoadError(recoveryMessage);
        return false;
      }
      const message = error instanceof Error && error.message
        ? error.message
        : '请确认本地 BI 服务正在 8765 端口运行';
      setPayload(null);
      setWorkspaceAuthRequired(false);
      setLoadError(message);
      Toast.error(message);
    } finally {
      if (finishDashboardDataRequest(lease)) setLoading(false);
    }
  }, [applyDashboardState, applyViewSelection, beginDashboardDataRequest, finishDashboardDataRequest, isCurrentDashboardDataRequest]);
  useEffect(() => {
    void loadWorkspaceBootstrap();
  }, [loadWorkspaceBootstrap]);
  useEffect(() => {
    if (panel !== 'agentAsk') setAgentHistoryOpen(false);
  }, [panel]);
  useEffect(() => {
    if (!isViewer) return;
    setEditMode(false);
    if (panel && VIEWER_BLOCKED_PANELS.has(panel)) setPanel(null);
  }, [isViewer, panel]);
  const activeModule = useMemo(() => {
    if (!payload) return undefined;
    return payload.config.navigation.find((module) => module.moduleKey === activeModuleKey);
  }, [payload, activeModuleKey]);
  const activeWorkspace = useMemo(() => (
    workspaces.find((workspace) => workspace.key === (payload?.workspace?.key ?? getActiveWorkspaceKey()))
      ?? payload?.workspace
      ?? workspaces[0]
  ), [payload?.workspace, workspaces]);
  const activeUserWorkspace = useMemo(() => (
    userWorkspaces.find((workspace) => workspace.key === getActiveUserWorkspaceKey())
      ?? userWorkspaces[0]
  ), [userWorkspaces]);
  const activeView = useMemo(() => {
    if (!payload) return undefined;
    return payload.config.tableViews.find((view) => view.viewKey === activeViewKey);
  }, [payload, activeViewKey]);
  useAppRouteSync({
    enabled: Boolean(payload),
    dashboardDirty,
    route: { area, dashboardKey: activeDashboardKey, moduleKey: activeModuleKey, viewKey: activeViewKey, panel },
    onApplyRoute: (route) => {
      if (!payload || !canSwitchPanel()) return false;
      setArea(route.area);
      setPanel(route.panel);
      if (route.dashboardKey && payload.config.dashboards.some((item) => item.key === route.dashboardKey)) {
        loadDashboardFromPayload(payload, route.dashboardKey);
      }
      const routeView = payload.config.tableViews.find((item) => item.viewKey === route.viewKey);
      if (route.area === 'views' && routeView) {
        applyViewSelection(routeView, payload);
        return true;
      }
      const module = payload.config.navigation.find((item) => item.moduleKey === route.moduleKey && item.type === 'table');
      if (module?.tableKey) {
        setActiveModuleKey(module.moduleKey);
        setActiveTableContextKey(module.tableKey);
      }
      if (routeView) setActiveViewKey(routeView.viewKey);
      return true;
    },
  });
  const activeTheme = useMemo(() => resolveThemePalette(payload, userPreferences), [payload, userPreferences.themeKey]);
  const previewTheme = panel === 'settings' && themePreviewKey
    ? payload?.config.themePalettes?.find((theme) => theme.themeKey === themePreviewKey)
    : undefined;
  const focusWorkspaceActive = area === 'workflow' || (area === 'dashboards' && effectiveEditMode);
  const effectiveAssetPanelCollapsed = assetPanelCollapsed || (focusWorkspaceActive && !focusAssetPanelExpanded);
  const markAssetPanelToggleResizeActive = useCallback(() => {
    assetPanelToggleResizeActivatedRef.current = true;
  }, []);
  const beginAssetPanelToggleResize = useHorizontalPanelResize({
    width: assetPanelWidth,
    setWidth: setAssetPanelWidth,
    minWidth: ASSET_PANEL_WIDTH_MIN,
    maxWidth: ASSET_PANEL_WIDTH_MAX,
    direction: 'right',
    disabled: effectiveAssetPanelCollapsed,
    activationDelayMs: ASSET_PANEL_TOGGLE_RESIZE_DELAY_MS,
    onResizeStart: markAssetPanelToggleResizeActive,
  });
  const handleAssetPanelToggleMouseDown = useCallback((event: ReactMouseEvent<HTMLButtonElement>) => {
    assetPanelToggleResizeActivatedRef.current = false;
    if (effectiveAssetPanelCollapsed || getVirtualViewport().virtualWidth < 861) return;
    beginAssetPanelToggleResize(event);
  }, [beginAssetPanelToggleResize, effectiveAssetPanelCollapsed]);
  const handleAssetPanelToggleClick = useCallback(() => {
    if (assetPanelToggleResizeActivatedRef.current) {
      assetPanelToggleResizeActivatedRef.current = false;
      return;
    }
    if (focusWorkspaceActive) {
      setFocusAssetPanelExpanded((value) => !value);
      return;
    }
    setAssetPanelCollapsed((value) => !value);
  }, [focusWorkspaceActive]);
  const handleAssetPanelResizeKeyDown = useCallback((event: ReactKeyboardEvent<HTMLDivElement>) => {
    resizeHorizontalPanelWithKeyboard(event, {
      setWidth: setAssetPanelWidth,
      minWidth: ASSET_PANEL_WIDTH_MIN,
      maxWidth: ASSET_PANEL_WIDTH_MAX,
      direction: 'right',
      step: event.shiftKey ? 32 : 16,
    });
  }, []);
  const shellClassName = [
    'bi-shell',
    effectiveAssetPanelCollapsed ? 'asset-panel-collapsed' : '',
    focusWorkspaceActive ? 'workspace-focus-mode' : '',
    panel ? 'panel-overlay-open' : '',
  ].filter(Boolean).join(' ');
  const shellStyle = {
    '--asset-panel-width': `${assetPanelWidth}px`,
    '--theme-revision': themeRevision,
  } as CSSProperties;
  const visiblePanel = panel === 'filter' && !dashboardOwnsPayload ? null : panel;
  const historyVisible = visiblePanel === 'agentAsk' && agentHistoryOpen;
  const sideSheetAccessibleLabel = historyVisible ? 'AI 操作记录' : visiblePanel ? PANEL_TITLES[visiblePanel] : '';
  const sideSheetTitle = historyVisible ? (
        <div className="agent-sheet-title">
          <Button
            className="agent-sheet-back-button"
            type="tertiary"
            theme="borderless"
            icon={<IconArrowLeft />}
            aria-label="返回 AI 分析助手"
            title="返回 AI 分析助手"
            onClick={() => setAgentHistoryOpen(false)}
          />
          <span>AI 操作记录</span>
        </div>
      ) : sideSheetAccessibleLabel;
  useEffect(() => {
    if (!sideSheetAccessibleLabel) return undefined;
    let frame = 0;
    const labelMountedSideSheet = () => {
      const dialog = document.querySelector('.semi-sidesheet-inner[role="dialog"]');
      if (!dialog) {
        frame = window.requestAnimationFrame(labelMountedSideSheet);
        return;
      }
      dialog.setAttribute('aria-label', sideSheetAccessibleLabel);
      dialog.querySelector('.semi-sidesheet-close')?.setAttribute('aria-label', `关闭${sideSheetAccessibleLabel}`);
    };
    frame = window.requestAnimationFrame(labelMountedSideSheet);
    return () => window.cancelAnimationFrame(frame);
  }, [visiblePanel, sideSheetAccessibleLabel]);
  useEffect(() => {
    if (payload) cacheThemeBootstrap(activeTheme);
  }, [activeTheme, payload]);
  useEffect(() => {
    if (!payload) return;
    applyThemePalette(previewTheme ?? activeTheme);
    refreshThemeRendering();
  }, [activeTheme, payload, previewTheme, refreshThemeRendering]);
  useEffect(() => {
    writeStoredPreference('biAssetPanelWidth', assetPanelWidth);
  }, [assetPanelWidth]);
  useEffect(() => {
    writeStoredPreference('biAssetPanelCollapsed', assetPanelCollapsed);
  }, [assetPanelCollapsed]);
  useEffect(() => {
    setFocusAssetPanelExpanded(false);
  }, [area, effectiveEditMode]);
  const reconnectWorkspace = useCallback(async () => (await loadWorkspaceBootstrap(true)) === true, [loadWorkspaceBootstrap]);
  const {
    state: serviceConnectionState,
    retryDelayMs: serviceRetryDelayMs,
    retry: retryServiceConnection,
  } = useServiceConnection({
    enabled: Boolean(payload),
    suspended: agentRequestBusy,
    refreshData: reconnectWorkspace,
  });
  useEffect(() => {
    if (panel !== 'tableImport' && importRetryPreset) setImportRetryPreset(null);
  }, [importRetryPreset, panel]);
  useEffect(() => {
    if (panel !== 'tableImport') setTableImportExitBlocked(false);
  }, [panel]);
  function openImportRetry(preset: ImportRetryPreset) {
    if (!canSwitchPanel()) return;
    setImportRetryPreset(preset);
    openPanel('tableImport');
  }
  function canSwitchPanel() {
    // Another tableImport history entry can reset the pending job's target and mode.
    if (panel !== 'tableImport' || !tableImportExitBlocked) return true;
    Toast.warning('导入仍在处理或结果尚未确认，请先停止并完成核对。');
    return false;
  }
  function openPanel(kind: Exclude<PanelKind, null>) {
    if (!canSwitchPanel()) return;
    if (isViewer && VIEWER_BLOCKED_PANELS.has(kind)) {
      Toast.info('查看者只能使用只读分析功能');
      return;
    }
    preloadAppPanelBody();
    if (!panel) {
      const trigger = document.activeElement;
      panelTriggerRef.current = trigger instanceof HTMLElement
        ? trigger.closest('details')?.querySelector('summary') ?? trigger : null;
    }
    setPanel(kind);
  }
  function closePanel() {
    if (!canSwitchPanel()) return;
    setPanel(null);
    setImportRetryPreset(null);
  }
  function handleSideSheetVisibleChange(visible: boolean) {
    if (!visible) panelTriggerRef.current?.focus();
  }
  function loadDashboardFromPayload(nextPayload: DashboardDataPayload, dashboardKey: string) {
    const dashboards = nextPayload.config.dashboards;
    const nextKey = dashboards?.find((dashboard) => dashboard.key === dashboardKey)?.key ?? dashboards?.[0]?.key ?? '';
    setPayload(nextPayload);
    setDashboardRecommendationTableKey('');
    applyDashboardState(nextPayload, nextKey, nextKey === activeDashboardKey);
  }
  async function persistDashboardDraft(showToast = true): Promise<DashboardDataPayload | null> {
    const submitted = dashboardDraft;
    const lease = beginDashboardWrite(submitted.scope);
    if (!lease) return null;
    const { dashboardKey: submittedKey, widgets, layout, filters, canvasWidthMode } = submitted;
    try {
      const currentLayout = layout.length
        ? layout
        : appendDashboardLayoutItems([], widgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, index)));
      const response = await saveDashboardModules({
        dashboardKey: submittedKey,
        expectedDashboardRevision: activeDashboard?.templateRevision ?? '',
        dashboardName: activeDashboard?.name,
        widgets,
        layout: currentLayout.map((item) => ({ ...item })),
        filters,
        canvasWidthMode,
      }, lease.options);
      if (!canPublishDashboardAction(lease)) return null;
      const disposition = classifyDashboardSaveResponse(submitted);
      if (!disposition) return null;
      if (disposition === 'replace-draft') {
        loadDashboardFromPayload(response, submittedKey);
        if (showToast) Toast.success(`已保存 ${response.savedDashboardModules ?? widgets.length} 个组件和 ${response.savedDashboardFilters ?? filters.length} 条筛选`);
        return response;
      }
      setPayload(response);
      if (disposition === 'ignore-response') {
        Toast.warning('保存请求已完成，但当前已切换到其他仪表盘；未覆盖当前草稿');
      } else {
        acknowledgeDashboardSave(submittedKey, response);
        Toast.warning(showToast ? '提交时的版本已保存；保存期间的新改动仍待保存' : '自动保存期间检测到新改动，已暂停切换；请保存后重试');
      }
      return null;
    } catch (error) {
      if (!canPublishDashboardAction(lease) || !classifyDashboardSaveResponse(submitted)) return null;
      if (error instanceof ApiResponseError && error.code === 'DASHBOARD_EDIT_CONFLICT' && error.committed === false
        && submittedKey === latestDashboard.current[0]) {
        const title = activeDashboard?.name || submittedKey;
        setDashboardDialog({ mode: 'recover', scope: submitted.scope, name: title + ' · 本页副本', copyKey: createOperationKey('dashboard'),
          draft: { key: submittedKey, title, reason: error.message } });
        return null;
      }
      Toast.error(error instanceof Error ? error.message : '保存失败');
      return null;
    } finally {
      finishDashboardActionRequest(lease);
    }
  }
  function requestDiscardDashboardChanges(actionLabel: string, action: (nextPayload?: DashboardDataPayload) => void, replacementScope?: WorkspaceRequestScope) {
    if (replacementScope && !matchesDashboardPayloadScope(replacementScope)) return;
    if (!dashboardDirty) {
      action();
      return;
    }
    if (!replacementScope && userPreferences.autoSaveDashboardOnSwitch) {
      void (async () => {
        const savedPayload = await persistDashboardDraft(false);
        if (!savedPayload) return;
        Toast.success(`已自动保存当前仪表盘，继续${actionLabel}`);
        action(savedPayload);
      })();
      return;
    }
    setDashboardDiscardDialog({ actionLabel, onDiscard: action, scope: replacementScope ?? payloadScope, replacingWorkspace: Boolean(replacementScope) });
  }
  function confirmDiscardDashboardDraft() {
    if (!dashboardDiscardDialog) return;
    const { onDiscard, scope, replacingWorkspace, canDiscard } = dashboardDiscardDialog;
    setDashboardDiscardDialog(null);
    if (scope && !matchesDashboardPayloadScope(scope)) return;
    if (canDiscard && !canDiscard()) return;
    const currentPayload = viewNavigationPayloadRef.current;
    if (!replacingWorkspace && currentPayload) applyDashboardState(currentPayload, activeDashboardKey, true);
    onDiscard(currentPayload ?? undefined);
  }
  function changeArea(nextArea: Area) {
    if (nextArea === area) return;
    const action = () => setArea(nextArea);
    if (area === 'dashboards') {
      requestDiscardDashboardChanges('切换模块', action);
      return;
    }
    action();
  }
  function openAsset(area: 'views' | 'connectors' | 'dashboards', key: string, widgetKey?: string) {
    if (area === 'dashboards' && widgetKey) return openDashboardWidget({ dashboardKey: key, moduleKey: widgetKey }, true);
    if (area === 'dashboards') return selectDashboard(key);
    if (area === 'views') {
      const view = payload?.config.tableViews.find(item => item.viewKey === key);
      if (view) selectView(view);
      return;
    }
    setFocusRelation(key);
    changeArea('connectors');
  }
  function selectDashboard(dashboardKey: string) {
    if (!payload) return;
    if (dashboardKey === activeDashboardKey) {
      setArea('dashboards');
      setEditMode(false);
      return;
    }
    requestDiscardDashboardChanges('切换仪表盘', (nextPayload) => {
      const sourcePayload = nextPayload ?? payload;
      setArea('dashboards');
      setEditMode(false);
      loadDashboardFromPayload(sourcePayload, dashboardKey);
    });
  }
  function openDashboardWidget({ dashboardKey, moduleKey }: Pick<RelationshipEdgeUsageItem, 'dashboardKey' | 'moduleKey'>, inspect = false) {
    if (!payload) return;
    requestDiscardDashboardChanges('定位看板组件', next => {
      const data = next ?? payload;
      const target = data.config.dashboardModules.find(m => (m.dashboardKey ?? 'default') === dashboardKey && m.moduleKey === moduleKey);
      if (!target || !data.config.dashboards.some(d => d.key === dashboardKey)) {
        Toast.warning('看板或组件已变更，请刷新后重新选择');
        return;
      }
      setArea('dashboards');
      loadDashboardFromPayload(data, dashboardKey);
      setSelectedWidgetId(moduleKey);
      if (inspect) setEditMode(!isViewer);
      Toast.success(`已定位到“${target.title}”`);
    });
  }
  function selectView({ viewKey }: TableViewConfig) {
    const scope = getWorkspaceRequestScope(payload?.workspace);
    const action = (nextPayload?: DashboardDataPayload) => {
      const sourcePayload = nextPayload ?? viewNavigationPayloadRef.current;
      if (!sourcePayload || !scope.userWorkspaceKey || !scope.workspaceKey || !isCurrentWorkspaceRequestScope(scope)) return;
      const workspace = sourcePayload.workspace;
      if (workspace && (workspace.userWorkspaceKey !== scope.userWorkspaceKey || workspace.key !== scope.workspaceKey)) return;
      const view = sourcePayload.config.tableViews.find((item) => item.viewKey === viewKey);
      if (!view) {
        Toast.warning('找不到该视图');
        return;
      }
      setArea('views');
      applyViewSelection(view, sourcePayload);
    };
    if (area === 'dashboards') {
      requestDiscardDashboardChanges('打开视图', action);
      return;
    }
    action();
  }
  function createAsset(nextArea: Area) {
    if (nextArea === 'dashboards') {
      createDashboard();
      return;
    }
    if (nextArea === 'sources' || nextArea === 'jobs') {
      const action = () => {
        setArea(nextArea);
        openPanel('tableImport');
      };
      if (area === 'dashboards') {
        requestDiscardDashboardChanges('导入数据源', action);
        return;
      }
      action();
      return;
    }
    if (nextArea === 'views') {
      const hasDataSource = Boolean(payload?.config.navigation.some(isWorkspaceTableModule));
      const action = hasDataSource
        ? createViewFromContext
        : () => {
            setArea('sources');
            openPanel('tableImport');
          };
      if (area === 'dashboards') {
        requestDiscardDashboardChanges(hasDataSource ? '新建视图' : '导入数据源', action);
        return;
      }
      action();
      return;
    }
    if (nextArea === 'connectors') {
      const action = () => {
        setArea('connectors');
      };
      if (area === 'dashboards') {
        requestDiscardDashboardChanges('打开关联', action);
        return;
      }
      action();
    }
  }
  function createDashboard(preset: DashboardCreatePreset = {}) {
    requestDiscardDashboardChanges('新建仪表盘', () => {
      const defaultName = preset.name?.trim() || `新建仪表盘 ${((payload?.config.dashboards?.length ?? 0) + 1).toString().padStart(2, '0')}`;
      setDashboardDialog({
        mode: 'create',
        scope: getPayloadRequestScope(payload),
        name: defaultName,
        createdBy: preset.createdBy,
        agentManaged: preset.agentManaged,
        onCreated: preset.onCreated,
      });
    });
  }
  function createBusinessDashboard(tableKey: string) {
    if (!payload || !templateTarget.current || businessDashboardBusy) return;
    setBusinessDashboardDraft({
      payload, tableKey, dashboardKey: activeDashboardKey, signature: draftSignature,
      userKey: activeUserWorkspace?.key ?? getActiveUserWorkspaceKey(),
      workspaceKey: payload.workspace?.key ?? getActiveWorkspaceKey(),
    });
  }
  function isTemplateCurrent(checkDraft = true) {
    const target = businessDashboardDraft;
    return !!target && templateTarget.current === target.payload && latestDashboard.current[0] === target.dashboardKey
      && (!checkDraft || latestDashboard.current[1] === target.signature)
      && !!target.userKey && target.userKey === getActiveUserWorkspaceKey()
      && !!target.workspaceKey && target.workspaceKey === getActiveWorkspaceKey();
  }
  async function runBusinessDashboardAction(mode: BusinessDashboardAction, draft: BusinessDashboardPreview) {
    const target = businessDashboardDraft;
    if (!target || businessDashboardBusy || !draft.widgets.length || draft.missing.length) return;
    if (!isTemplateCurrent()) return Toast.warning('请重新预览');
    const previous = mode === 'overwrite' ? target.payload.config.dashboards.find(item => item.key === target.dashboardKey) : undefined;
    if (mode === 'overwrite' && !previous?.templateRevision?.trim()) return Toast.warning('缺少看板版本，请刷新后重试');
    const dashboardName = previous?.name ?? draft.name;
    const actionLabel = `${previous ? '覆盖' : '新建'}“${dashboardName}”`;
    const action = async () => {
      if (!isTemplateCurrent()) return;
      const lease = beginDashboardWrite(getPayloadRequestScope(target.payload), 'business');
      if (!lease) return;
      try {
        const dashboardKey = previous?.key ?? createOperationKey('dashboard');
        const savedPayload = await saveDashboardModules({
          dashboardKey, dashboardName, widgets: draft.widgets,
          canvasWidthMode: previous?.canvasWidthMode === 'center' ? 'center' : 'stretch',
          templateIntent: {
            mode, userWorkspaceKey: target.userKey, workspaceKey: target.workspaceKey,
            revision: previous?.templateRevision ?? '', sources: draft.sources,
          },
          layout: draft.layout.map((item) => ({ ...item })), filters: draft.filters ?? [],
        }, lease.options);
        if (!canPublishDashboardAction(lease) || !isTemplateCurrent(false)) return;
        if (savedPayload.savedDashboardKey !== dashboardKey || !savedPayload.config.dashboards.some(d => d.key === dashboardKey)) {
          throw new Error('看板保存回执不符，请刷新核对');
        }
        loadDashboardFromPayload(savedPayload, dashboardKey);
        Toast.success(`已${actionLabel}，生成 ${draft.widgets.length} 个组件`);
      } catch (error) {
        if (!canPublishDashboardAction(lease)) return null;
        Toast.error(error instanceof Error ? error.message : mode === 'create' ? '新建经营分析看板失败' : '覆盖经营分析看板失败');
      } finally {
        if (isCurrentDashboardActionRequest(lease)) setBusinessDashboardDraft(null);
        finishDashboardActionRequest(lease);
      }
    };
    if (dashboardDirty) {
      setDashboardDiscardDialog({
        actionLabel,
        scope: payloadScope,
        canDiscard: isTemplateCurrent,
        onDiscard: () => { void action(); },
      });
      return;
    }
    await action();
  }
  if (loading) {
    return (
      <div className="loading-screen">
        <span>正在载入数据</span>
      </div>
    );
  }
  if (!payload) {
    if (workspaceAuthRequired) {
      return (
        <Suspense fallback={<div className="loading-screen"><span>正在加载工作区验证</span></div>}>
          <LazyWorkspaceAccessRecovery
            userWorkspaces={userWorkspaces}
            activeUserWorkspaceKey={getActiveUserWorkspaceKey()}
            message={loadError}
            onRetry={async () => { await loadWorkspaceBootstrap(); }}
          />
        </Suspense>
      );
    }
    return (
      <div className="loading-screen loading-error-screen">
        <Empty title="数据加载失败" description={loadError || '请确认本地 BI 服务正在 8765 端口运行'} />
        <Button icon={<IconRefresh />} theme="solid" onClick={() => void loadWorkspaceBootstrap()}>重新加载</Button>
      </div>
    );
  }
  const loadedPayload = payload;
  const tableModules = loadedPayload.config.navigation.filter(isWorkspaceTableModule);
  const widgetDeleteSourceName = widgetDeleteDialog
    ? (
        widgetDeleteDialog.widget.dataMode === 'relationship'
          ? widgetDeleteDialog.widget.subtitle
          : getWidgetView(loadedPayload, widgetDeleteDialog.widget)?.name
            ?? findTableModule(loadedPayload, widgetDeleteDialog.widget.tableKey ?? '')?.name
            ?? widgetDeleteDialog.widget.subtitle
            ?? widgetDeleteDialog.widget.tableKey
      ) ?? ''
    : '';
  function createDashboardWidget(
    type: DashboardWidget['type'],
    preset: WidgetPreset = {},
    idSuffix: string | number = Date.now(),
  ): DashboardWidget {
    const isTextWidget = type === 'text';
    const preferredTableKey = isTextWidget ? undefined : preset.tableKey;
    const firstTable = isTextWidget ? undefined : tableModules.find((module) => module.tableKey === preferredTableKey);
    const rows = firstTable ? loadedPayload.tableData[firstTable.tableKey] ?? [] : [];
    const columns = firstTable ? loadedPayload.tableColumns[firstTable.tableKey] ?? [] : [];
    const numericColumns = inferMeasureColumns(rows, columns);
    const defaultDimension = isTextWidget ? undefined : pickWidgetDimension(type, columns);
    const capability = getChartCapability(loadedPayload, type);
    const needsSecondDimension = type === 'stacked-bar' || type === 'heatmap';
    const dimensionCandidates = columns.filter((column) => column !== defaultDimension);
    const rowCountPreset = preset.aggregation === 'count' && !preset.measure;
    const defaultMeasure = type === 'slicer' || isTextWidget || rowCountPreset ? undefined : numericColumns[0];
    return {
      id: `${type}-${idSuffix}`,
      type,
      title: WIDGET_NAME[type],
      subtitle: isTextWidget ? '经营分析说明' : firstTable?.name,
      textContent: isTextWidget ? '' : undefined,
      tableKey: firstTable?.tableKey,
      dimension: type === 'metric' || type === 'histogram' || isTextWidget ? undefined : defaultDimension,
      secondaryDimension: needsSecondDimension ? dimensionCandidates[0] : undefined,
      timeGrain: type === 'line' && defaultDimension && isDateLikeColumn(defaultDimension) ? 'month' : undefined,
      measure: defaultMeasure,
      secondaryMeasure: type === 'scatter' ? numericColumns[1] : undefined,
      secondaryAggregation: type === 'scatter' ? 'sum' : undefined,
      histogramBins: type === 'histogram' ? capabilityDefault(capability, 'bins', 12) : undefined,
      aggregation: type === 'slicer' || isTextWidget ? 'count' : type === 'metric' ? (numericColumns[0] ? 'sum' : 'count') : numericColumns[0] ? 'sum' : 'count',
      sortBy: 'metric',
      sortDirection: type === 'line' ? 'asc' : 'desc',
      topN: capabilityDefault(capability, 'topN', type === 'slicer' ? 8 : 12),
      valueFormat: type === 'metric' && !numericColumns[0] ? 'plain' : 'auto',
      decimalPlaces: numericColumns[0] ? 2 : 0,
      tableColumnLimit: 6,
      slicerDisplay: 'list',
      slicerMultiSelect: false,
      slicerSearchable: true,
      showLegend: capabilityDefault(capability, 'showLegend', true),
      showAxis: capabilityDefault(capability, 'showAxis', true),
      rankingMode: 'standard',
      xAxisTitle: '',
      yAxisTitle: '',
      legendTitle: '',
      colorPalette: 'default',
      barOrientation: capabilityDefault<'vertical' | 'horizontal'>(capability, 'orientation', 'vertical'),
      lineSmooth: true,
      areaFill: false,
      pieShape: capabilityDefault<'donut' | 'pie'>(capability, 'shape', 'donut'),
      crossFilter: !isTextWidget && capabilityBoolean(capability, 'supportsCrossFilter', false),
      drillDown: !isTextWidget && capabilityBoolean(capability, 'supportsDrillDown', false),
      globalFilterTarget: false,
      ...preset,
    };
  }
  async function runAgentAction(action: AgentCommandAction): Promise<AgentActionExecutionResult | null> {
    if (!payload) throw new Error('仪表盘数据尚未加载');
    const { executeAgentAction } = await import('./agentActionExecutor');
    return executeAgentAction(action, {
      payload,
      activeDashboardKey: dashboardOwnsPayload ? activeDashboardKey : '',
      area,
      dashboardDirty,
      scopeMatches: matchesDashboardPayloadScope,
      createDashboardWidget,
      openPanel,
      closePanel,
      requestDiscardDashboardChanges,
      loadDashboardFromPayload,
      setPayload,
      setActiveModuleKey,
      setActiveViewKey,
      setActiveTableContextKey,
      setDashboardRecommendationTableKey,
      setArea,
      setSelectedWidgetId,
      setAgentHighlightedWidgetId,
      setEditMode: setDashboardEditMode,
      readOnly: isViewer,
      dashboardRequest: {
        begin: beginDashboardActionRequest,
        isCurrent: isCurrentDashboardActionRequest,
        finish: finishDashboardActionRequest,
      },
      sourceViewRequest: {
        begin: beginSourceViewActionRequest,
        isCurrent: isCurrentSourceViewActionRequest,
        finish: finishSourceViewActionRequest,
      },
      configRequest: {
        begin: beginConfigActionRequest,
        isCurrent: isCurrentConfigActionRequest,
        finish: finishConfigActionRequest,
      },
    });
  }
  function appendNewDashboardWidgets(nextWidgets: DashboardWidget[]) {
    setWidgets((current) => [...current, ...nextWidgets]);
    setLayout((current) => appendDashboardLayoutItems(
      current,
      nextWidgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, current.length + index)),
    ));
    setSelectedWidgetId(nextWidgets[0]?.id ?? '');
  }

  function addWidget(type: DashboardWidget['type'], preset: WidgetPreset = {}) {
    if (type !== 'text' && (!preset.tableKey || !loadedPayload.tableColumns[preset.tableKey])) {
      Toast.warning('请先为组件选择数据源');
      return;
    }
    const nextWidget = createDashboardWidget(type, preset);
    appendNewDashboardWidgets([nextWidget]);
    Toast.success(`已添加${WIDGET_NAME[type]}`);
  }
  function canAddToDashboard() {
    if (activeDashboardKey && loadedPayload.config.dashboards.some(d => d.key === activeDashboardKey)) return true;
    Toast.warning('请先在仪表盘页面新建或选择一个仪表盘，再加入组件');
    return false;
  }
  function addViewToDashboard(view: TableViewConfig, widgetType: 'table' | 'pivot', columnCount: number) {
    if (!canAddToDashboard()) return;
    const isPivot = widgetType === 'pivot';
    if (!isPivot && !columnCount) {
      Toast.warning('当前视图没有可用于仪表盘的字段');
      return;
    }
    const nextWidget = createDashboardWidget(widgetType, {
      title: isPivot ? view.name : `${view.name} 明细`,
      subtitle: `视图：${view.name}`,
      dataMode: 'view',
      viewKey: view.viewKey,
      tableKey: view.tableKey,
      topN: isPivot ? 1000 : 100,
      tableColumnLimit: Math.max(1, Math.min(20, columnCount)),
      aggregation: 'count',
      drillDown: true,
    }, `view-${view.viewKey}-${Date.now()}`);
    appendNewDashboardWidgets([nextWidget]);
    setActiveTableContextKey(view.tableKey);
    setDashboardEditMode(true);
    setArea('dashboards');
    Toast.success(`已把视图“${view.name}”加入当前仪表盘草稿，请保存改动`);
  }
  function addWidgetsFromRecommendations(recommendations: WidgetRecommendation[]): number {
    if (!recommendations.length) {
      Toast.warning('当前数据源暂无可用推荐组件');
      return 0;
    }
    const existingKeys = new Set(widgets.map((widget) => getRecommendationDuplicateKey(widget)));
    const selectedRecommendations = recommendations.filter((recommendation) => {
      const key = getRecommendationDuplicateKey({
        type: recommendation.type,
        title: recommendation.preset.title ?? recommendation.title,
        tableKey: recommendation.preset.tableKey,
        viewKey: recommendation.preset.viewKey,
        dataMode: recommendation.preset.dataMode,
      });
      return !existingKeys.has(key);
    });
    const duplicateCount = recommendations.length - selectedRecommendations.length;
    if (!selectedRecommendations.length) {
      Toast.info('这些推荐组件已经在当前仪表盘草稿里');
      return 0;
    }
    const timestamp = Date.now();
    const nextWidgets = selectedRecommendations.map((recommendation, index) => (
      createDashboardWidget(recommendation.type, recommendation.preset, `${timestamp}-${index}`)
    ));
    appendNewDashboardWidgets(nextWidgets);
    Toast.success(
      duplicateCount > 0
        ? `已添加 ${nextWidgets.length} 个推荐组件，跳过 ${duplicateCount} 个已存在组件，请保存改动`
        : `已添加 ${nextWidgets.length} 个推荐组件，请保存改动`,
    );
    return nextWidgets.length;
  }
  function addAnalysisWidget(widget: DashboardWidget) {
    if (!canAddToDashboard()) return;
    appendNewDashboardWidgets([widget]);
    setArea('dashboards');
    Toast.success('已加入仪表盘草稿，请保存改动');
  }
  function getWidgetLocalFilterCount(target: DashboardWidget): number {
    if (!Array.isArray(target.filters)) return 0;
    return target.filters.filter((filter) => filter.enabled !== false && filter.field).length;
  }
  function commitDuplicateWidget(target: DashboardWidget, options: { keepFilters: boolean } = { keepFilters: true }) {
    const copiedWidget: DashboardWidget = {
      ...target,
      id: `${target.type}-${Date.now()}`,
      title: `${target.title} - 副本`,
      filters: options.keepFilters ? target.filters : [],
    };
    const nextWidget = target.analysisDefinition
      ? invalidateWidgetAnalysisReceipt(copiedWidget, '组件副本需要在新资产上重新验证分析口径')
      : copiedWidget;
    setWidgets((current) => [...current, nextWidget]);
    setLayout((current) => appendCopiedDashboardWidgetLayout(
      current,
      target.id,
      getDefaultLayoutForType(target.type, nextWidget.id, current.length),
    ));
    setSelectedWidgetId(nextWidget.id);
    setWidgetDuplicateDialog(null);
    Toast.success(options.keepFilters ? '已复制组件' : '已复制组件并清空局部筛选');
  }
  function duplicateWidget(target: DashboardWidget) {
    const filterCount = getWidgetLocalFilterCount(target);
    if (filterCount > 0) {
      setWidgetDuplicateDialog({ widget: target, filterCount });
      return;
    }
    commitDuplicateWidget(target, { keepFilters: true });
  }
  function updateWidget(nextWidget: DashboardWidget) {
    setWidgets((current) => current.map((widget) => {
      if (widget.id !== nextWidget.id) return widget;
      if (!widget.analysisDefinition || getWidgetSemanticKey(widget) === getWidgetSemanticKey(nextWidget)) return nextWidget;
      return invalidateWidgetAnalysisReceipt({
        ...nextWidget,
        analysisDefinition: widget.analysisDefinition,
        analysisDefinitionDigest: widget.analysisDefinitionDigest,
        analysisReceiptKey: widget.analysisReceiptKey,
        analysisSemanticKey: widget.analysisSemanticKey || getWidgetSemanticKey(widget),
      });
    }));
  }
  function removeWidget(target: DashboardWidget) {
    setWidgetDeleteDialog({ widget: target });
  }
  function confirmRemoveWidget() {
    const target = widgetDeleteDialog?.widget;
    if (!target) return;
    setWidgets((current) => {
      const next = current.filter((widget) => widget.id !== target.id);
      if (selectedWidgetId === target.id) setSelectedWidgetId(next[0]?.id ?? '');
      return next;
    });
    setLayout((current) => current.filter((item) => item.i !== target.id));
    setWidgetDeleteDialog(null);
    Toast.success('已删除组件');
  }
  function saveDashboard() {
    return persistDashboardDraft(true);
  }
  return (
    <InterfaceProvider dirty={dashboardDirty}>
    <div className={shellClassName} style={shellStyle}>
      <AppNavigationRail
        area={area}
        onSelectArea={changeArea}
        preloadWorkflowWorkspace={preloadWorkflowWorkspace}
        preloadDashboardEditor={preloadDashboardEditor}
        preloadSourceWorkspace={preloadSourceWorkspace}
        preloadViewWorkspace={preloadViewWorkspace}
        preloadRelationshipWorkspace={preloadRelationshipWorkspace}
        preloadJobsWorkspace={preloadJobsWorkspace}
      >
        <Suspense fallback={<div className="workspace-switcher-loading" aria-hidden="true" />}>
          <LazyWorkspaceSwitcher
            userWorkspaces={userWorkspaces}
            activeUserWorkspaceKey={activeUserWorkspace?.key ?? getActiveUserWorkspaceKey()}
            workspaces={workspaces}
            sandboxContext={{ activeKey: activeWorkspace?.key ?? getActiveWorkspaceKey(), requestScope: payloadScope, scopeIsCurrent: matchesDashboardPayloadScope }}
            currentMember={workspaceSession}
            setUserWorkspaces={setUserWorkspaces}
            setWorkspaces={setWorkspaces}
            requestDiscardDashboardChanges={requestDiscardDashboardChanges}
            onRecover={() => openPanel('workspaceRecovery')}
            disabled={tableImportExitBlocked}
          />
        </Suspense>
      </AppNavigationRail>
      {!effectiveAssetPanelCollapsed && (
        <AssetPanel
          area={area}
          payload={payload}
          activeModule={activeModule}
          key={JSON.stringify([payload.workspace?.userWorkspaceKey, payload.workspace?.key, workspaceSession.memberKey, area])}
          activeDashboardKey={activeDashboardKey}
          dashboardModuleCounts={dashboardModuleCounts}
          onSelectDashboard={selectDashboard}
          onCreateDashboard={createDashboard}
          onRenameDashboard={renameDashboard}
          onDuplicateDashboard={duplicateDashboard}
          onDeleteDashboard={deleteDashboard}
          onSelectSource={(module) => {
            const action = () => {
              setArea('sources');
              setActiveModuleKey(module.moduleKey);
              setActiveTableContextKey(module.tableKey);
            };
            if (area === 'dashboards') {
              requestDiscardDashboardChanges('打开数据源', action);
              return;
            }
            action();
          }}
          onRenameSource={renameSource}
          onDeleteSource={deleteSource}
          viewDrafts={viewDrafts}
          activeViewKey={activeView?.viewKey ?? ''}
          onSelectView={selectView}
          onRenameView={renameView}
          onDuplicateView={duplicateView}
          onDeleteView={deleteView}
          onCreateAsset={createAsset}
          onSelectArea={changeArea}
          openPanel={openPanel}
          dashboardReadOnly={area === 'dashboards' && !effectiveEditMode}
          memberRole={workspaceSession.role}
          relationshipNavigatorHostRef={setRelationshipNavigatorHost}
        />
      )}
      <button
        type="button"
        className="panel-edge-toggle asset-panel-toggle"
        aria-label={effectiveAssetPanelCollapsed ? '展开左侧栏' : '收起左侧栏'}
        title={effectiveAssetPanelCollapsed ? '展开左侧栏' : '单击收起左侧栏，长按拖拽调整宽度'}
        onMouseDown={handleAssetPanelToggleMouseDown}
        onKeyDown={() => { assetPanelToggleResizeActivatedRef.current = false; }}
        onClick={handleAssetPanelToggleClick}
      >
        <span className="panel-toggle-glyph" aria-hidden="true" />
      </button>
      {!effectiveAssetPanelCollapsed && (
        <div
          className="panel-resize-handle asset-panel-resize-handle"
          role="separator"
          tabIndex={0}
          aria-label="调整左侧栏宽度"
          aria-orientation="vertical"
          aria-valuemin={ASSET_PANEL_WIDTH_MIN}
          aria-valuemax={ASSET_PANEL_WIDTH_MAX}
          aria-valuenow={assetPanelWidth}
          aria-valuetext={`${assetPanelWidth} 像素`}
          title="拖拽调整左侧栏宽度；方向键微调，Home/End 跳到最小或最大宽度"
          onMouseDown={beginAssetPanelResize}
          onKeyDown={handleAssetPanelResizeKeyDown}
        />
      )}
      <main className="bi-main">
        <AppTopbar
          area={area}
          workspaceName={activeWorkspace?.name ?? '当前工作区'}
          generatedAt={payload.generatedAt}
          serviceConnectionState={serviceConnectionState}
          serviceRetryDelayMs={serviceRetryDelayMs}
          talentPluginEnabled={userPreferences.talentPluginEnabled}
          memberRole={workspaceSession.role}
          onOpenPanel={openPanel}
          onRetryServiceConnection={retryServiceConnection}
        />
        {area === 'workflow' && (
          <WorkspaceLoadBoundary label="工作流" resetKey="workflow">
            <Suspense fallback={<WorkspaceLoading label="工作流" />}>
              <LazyWorkflowWorkspace
                openAsset={openAsset}
                payload={payload}
                lastReport={lastReport} onReport={setLastReport}
                readOnly={isViewer}
                onNavigate={changeArea}
                openPanel={openPanel}
                onOpenTable={openImportFollowUpTable}
                onOpenRelationshipsForTable={openImportFollowUpRelationships}
                onOpenDashboardRecommendations={openImportFollowUpRecommendations}
                onAskImportFollowUp={askImportFollowUp}
              />
            </Suspense>
          </WorkspaceLoadBoundary>
        )}
        {area === 'dashboards' && payload.config.dashboards.length > 0 && (
          dashboardOwnsPayload ? <Suspense fallback={<WorkspaceLoading label="仪表盘" />}><LazyDashboardEditor
            payload={payload}
            widgets={widgets}
            selectedWidgetId={selectedWidgetId}
            setSelectedWidgetId={setSelectedWidgetId}
            agentHighlightedWidgetId={agentHighlightedWidgetId}
            editMode={effectiveEditMode}
            readOnly={isViewer}
            setEditMode={setDashboardEditMode}
            canvasWidthMode={canvasWidthMode}
            setCanvasWidthMode={setCanvasWidthMode}
            activeDashboardKey={activeDashboardKey}
            activeDashboard={activeDashboard}
            initialRecommendationTableKey={dashboardRecommendationTableKey}
            themeRevision={themeRevision}
            filters={resolvedFilters}
            setFilters={setFilters}
            layout={layout}
            setLayout={setLayout}
            addWidget={addWidget}
            addWidgetsFromRecommendations={addWidgetsFromRecommendations}
            onCreateBusinessDashboard={createBusinessDashboard}
            businessDashboardBusy={businessDashboardBusy}
            duplicateWidget={duplicateWidget}
            updateWidget={updateWidget}
            updateWidgets={setWidgets}
            removeWidget={removeWidget}
            saveDashboard={saveDashboard}
            dashboardDirty={dashboardDirty}
            refreshingDashboard={refreshingDashboard}
            refreshRevision={refreshRevision}
            refreshDashboard={refreshDashboard}
            onSaveDrilldownView={saveDrilldownView}
            openPanel={openPanel}
            onOpenView={selectView}
            onVersionRestored={(nextPayload) => loadDashboardFromPayload(nextPayload, activeDashboardKey)}
          /></Suspense> : <WorkspaceEmpty title={payloadScope ? '仪表盘草稿属于原工作区' : '当前工作区暂不可用'}
            description="请重新打开工作区后继续。" actionLabel={payloadScope ? '打开当前工作区仪表盘' : undefined}
            onAction={() => payloadScope && requestDiscardDashboardChanges(`打开“${payload.workspace?.name ?? '当前工作区'}”的仪表盘`, () => loadDashboardFromPayload(viewNavigationPayloadRef.current ?? payload, activeDashboardKey), payloadScope)} />
        )}
        {area === 'dashboards' && payload.config.dashboards.length === 0 && (
          <WorkspaceEmpty
            title="暂无仪表盘"
            description="当前工作区还没有可查看的仪表盘。"
            actionLabel={isViewer ? undefined : '新建仪表盘'}
            onAction={isViewer ? undefined : () => createDashboard()}
          />
        )}
        {area === 'sources' && activeModule?.type === 'table' && activeModule.tableKey && (
          <WorkspaceLoadBoundary label="数据源" resetKey={activeModule.moduleKey}>
            <Suspense fallback={<WorkspaceLoading label="数据源" />}>
              <LazySourceWorkspace templateSources={workspaceSession.role === 'owner' ? workspaces : undefined} refresh={refreshDashboardDataOnly} memberKey={workspaceSession.memberKey} openAsset={openAsset} key={`${getPayloadRequestScopeKey(payload)}:${activeModule.tableKey}`} payload={payload} module={activeModule} readOnly={isViewer} openPanel={openPanel} onRename={renameSource} onDelete={deleteSource} onSaveView={saveSourceView} onCreatePivot={createPivotViewFromSource} onProfilesAnalyzed={(scope, tableKey, profiles) => setPayload((current) => {
                if (!current || !hasSameScope(scope, getPayloadRequestScope(current))) return current;
                return { ...current, fieldProfiles: { ...current.fieldProfiles, [tableKey]: profiles } };
              })} />
            </Suspense>
          </WorkspaceLoadBoundary>
        )}
        {area === 'sources' && !(activeModule?.type === 'table' && activeModule.tableKey) && (
          <WorkspaceEmpty
            title="暂无数据源"
            description="导入 CSV 或 Excel 工作簿后，即可检查字段质量、补充语义并开始分析。"
            actionLabel={isViewer ? undefined : '导入数据源'}
            onAction={isViewer ? undefined : () => openPanel('tableImport')}
          />
        )}
        {area === 'views' && activeView && (
          <WorkspaceLoadBoundary label="视图" resetKey={activeView.viewKey}>
            <Suspense fallback={<WorkspaceLoading label="视图" />}>
              <LazyViewWorkspace
                key={JSON.stringify([payload.workspace?.userWorkspaceKey, payload.workspace?.key, viewDrafts?.scope,
                  activeView.id, activeView.viewKey, activeView.viewRevision])}
                viewDrafts={viewDrafts}
                onInspectRelation={key => openAsset('connectors', key)}
                payload={payload}
                view={activeView}
                readOnly={isViewer}
                onRename={renameView}
                onDuplicate={duplicateView}
                onAddToDashboard={addViewToDashboard}
                onSaveConfig={saveViewConfig}
                onDelete={deleteView}
                onSaveDrilldownView={saveDrilldownView}
              />
            </Suspense>
          </WorkspaceLoadBoundary>
        )}
        {area === 'views' && !activeView && (
          <WorkspaceEmpty
            title="暂无分析视图"
            description={tableModules.length ? '视图只保存字段、筛选、排序和搜索状态，不影响源数据，可以随时重新创建。' : '先导入数据源，再保存常用的字段、筛选、排序和搜索状态。'}
            actionLabel={isViewer ? undefined : tableModules.length ? '新建分析视图' : '导入数据源'}
            onAction={isViewer ? undefined : () => createAsset('views')}
          />
        )}
        {area === 'connectors' && (
          <WorkspaceLoadBoundary label="关联" resetKey="relationships">
            <Suspense fallback={<WorkspaceLoading label="关联" />}>
              <LazyRelationshipWorkspace
                focusRelation={focusRelation} onFocused={setFocusRelation}
                payload={payload}
                readOnly={isViewer}
                relationshipNavigatorHost={relationshipNavigatorHost}
                onImport={() => openPanel('tableImport')}
                onSave={saveRelationship}
                onDelete={deleteRelationship}
                onAddAnalysisWidget={addAnalysisWidget}
                onOpenRelationshipUsage={openDashboardWidget}
                onRecommendations={(scope, recommendations) => setPayload((current) => {
                  if (!current || !hasSameScope(scope, getPayloadRequestScope(current))) return current;
                  return {
                    ...current,
                    summary: { ...current.summary, relationshipRecommendations: recommendations.length },
                    config: { ...current.config, relationshipRecommendations: recommendations },
                  };
                })}
              />
            </Suspense>
          </WorkspaceLoadBoundary>
        )}
        {area === 'jobs' && (
          <WorkspaceLoadBoundary label="导入任务" resetKey="jobs">
            <Suspense fallback={<WorkspaceLoading label="导入任务" />}>
              <LazyJobsWorkspace
                payload={payload}
                readOnly={isViewer}
                openPanel={openPanel}
                onRetryImport={openImportRetry}
                onDeleteJob={deleteImportJob}
                onOpenTable={openImportFollowUpTable}
                onOpenDashboardRecommendations={openImportFollowUpRecommendations}
                onAskImportFollowUp={askImportFollowUp}
                onRefresh={refreshDashboardDataOnly}
              />
            </Suspense>
          </WorkspaceLoadBoundary>
        )}
      </main>
      <SideSheet
        className={panel === 'talent' ? 'talent-sidesheet' : panel === 'workspaceRecovery' ? 'workspace-recovery-sidesheet' : undefined}
        title={sideSheetTitle}
        aria-label={sideSheetAccessibleLabel || undefined}
        closeIcon={(
          <span aria-label={`关闭${sideSheetTitle || '操作面板'}`} title={`关闭${sideSheetTitle || '操作面板'}`}>
            <IconClose aria-hidden="true" />
          </span>
        )}
        visible={Boolean(visiblePanel)}
        closeOnEsc={!tableImportExitBlocked}
        width={panel === 'talent' ? 'min(980px, calc(var(--bi-viewport-width) - 16px))' : panel === 'tableImport' || panel === 'configCode' || panel === 'tableFields' || panel === 'systemStatus' || panel === 'agentAsk' || panel === 'settings' || panel === 'extensionFields' || panel === 'workspaceRecovery' ? 'min(860px, calc(var(--bi-viewport-width) - 16px))' : 'min(460px, calc(var(--bi-viewport-width) - 16px))'}
        onCancel={closePanel}
        afterVisibleChange={handleSideSheetVisibleChange}
        footer={panel === 'tableImport' || panel === 'configCode' || panel === 'talent' || panel === 'systemStatus' || panel === 'agentAsk' || panel === 'settings' || panel === 'extensionFields' || panel === 'workspaceRecovery' ? null : <Button theme="solid" onClick={closePanel}>完成</Button>}
      >
        <WorkspaceLoadBoundary
          label="操作面板"
          resetKey={`${activeUserWorkspace?.key ?? ''}:${activeWorkspace?.key ?? ''}:${panel ?? ''}`}
        >
          <Suspense fallback={<div className="sheet-stack loading-feedback"><span>正在加载操作面板</span></div>}>
            <LazyAppPanelBody
            kind={visiblePanel}
            payload={payload}
            memberRole={workspaceSession.role}
            activeModule={activeModule}
            contextTableKey={activeTableContextKey}
            widgets={widgets}
            filters={resolvedFilters}
            setFilters={setFilters}
            importActions={{
              onImportComplete: handleImportComplete, importPreset: importRetryPreset,
              navigation: { openImportFollowUpTable, openImportFollowUpRelationships, createPivotViewFromSource, selectView, selectDashboard },
            }}
            connector={{ onSave: saveConnector, onDelete: deleteConnector, onSync: syncConnector }}
            onConfigApplied={handleConfigApplied}
             onRefreshDashboardData={refreshDashboardDataOnly}
            setPayload={setPayload}
             onPreviewTheme={setThemePreviewKey}
             onCreateDashboard={createDashboard}
            onAgentAction={runAgentAction}
            onClose={closePanel}
            aiAssistantPreset={aiAssistantPreset}
            agentHistoryOpen={agentHistoryOpen}
            setAgentHistoryOpen={setAgentHistoryOpen}
            onAgentBusyChange={setAgentRequestBusy}
            onImportExitBlockedChange={setTableImportExitBlocked}
            workspaceRecovery={{ requestScope: payloadScope, scopeIsCurrent: matchesDashboardPayloadScope, currentWorkspaceName: activeWorkspace?.name ?? '当前工作区', workspaces, setWorkspaces, requestDiscardDashboardChanges }}
            />
          </Suspense>
        </WorkspaceLoadBoundary>
      </SideSheet>
      {dialogLayerOpen && (
        <Suspense fallback={null}>
          <LazyAppDialogLayer
            dashboardDiscard={{ state: dashboardDiscardDialog, onClose: () => setDashboardDiscardDialog(null), onConfirm: confirmDiscardDashboardDraft }}
            businessDashboard={{ open: Boolean(businessDashboardDraft) && !dashboardDiscardDialog, context: businessDashboardDraft, stale: !businessDashboardBusy && !isTemplateCurrent(), busy: businessDashboardBusy, onClose: () => setBusinessDashboardDraft(null), onChoose: runBusinessDashboardAction }}
            widgetDelete={{ state: widgetDeleteDialog, sourceName: widgetDeleteSourceName, onClose: () => setWidgetDeleteDialog(null), onConfirm: confirmRemoveWidget }}
            widgetDuplicate={{ state: widgetDuplicateDialog, onClose: () => setWidgetDuplicateDialog(null), onDuplicate: ({ keepFilters }) => { if (widgetDuplicateDialog) commitDuplicateWidget(widgetDuplicateDialog.widget, { keepFilters }); } }}
            viewForm={{ state: viewDialog, busy: viewDialogBusy, sourceModules: tableModules, tableColumns: payload.tableColumns, onChange: (patch) => setViewDialog((current) => (current ? { ...current, ...patch } : current)), onClose: () => { if (!viewDialogBusy) setViewDialog(null); }, onSubmit: submitViewDialog }}
            viewDelete={{ state: viewDeleteDialog, busy: viewDeleteBusy, onClose: () => { if (!viewDeleteBusy) setViewDeleteDialog(null); }, onConfirm: confirmDeleteView }}
            sourceRename={{ state: sourceRenameDialog, busy: sourceRenameBusy, onChange: (name) => setSourceRenameDialog((current) => (current ? { ...current, name } : current)), onClose: () => { if (!sourceRenameBusy) setSourceRenameDialog(null); }, onSubmit: submitSourceRename }}
            sourceDelete={{ state: sourceDeleteDialog, rowCount: sourceDeleteDialog ? payload.summary.tableCounts[sourceDeleteDialog.module.tableKey] ?? 0 : 0, columnCount: sourceDeleteDialog ? payload.tableColumns[sourceDeleteDialog.module.tableKey]?.length ?? 0 : 0, requireNameConfirmation: userPreferences.requireDeleteNameConfirmation, busy: sourceDeleteBusy, onChange: (confirmName) => setSourceDeleteDialog((current) => (current ? { ...current, confirmName } : current)), onClose: () => { if (!sourceDeleteBusy) setSourceDeleteDialog(null); }, onConfirm: confirmDeleteSource }}
            dashboardForm={dashboardForm}
            dashboardDelete={dashboardDelete}
            connectorAction={{ state: connectorActionDialog, requireNameConfirmation: userPreferences.requireDeleteNameConfirmation, busy: connectorActionBusy, onChange: (confirmName) => setConnectorActionDialog((current) => (current ? { ...current, confirmName } : current)), onClose: () => { if (!connectorActionBusy) setConnectorActionDialog(null); }, onConfirm: confirmConnectorAction }}
            relationshipDelete={{ state: relationshipDeleteDialog, requireNameConfirmation: userPreferences.requireDeleteNameConfirmation, busy: relationshipDeleteBusy, onChange: (confirmName) => setRelationshipDeleteDialog((current) => (current ? { ...current, confirmName } : current)), onClose: () => { if (!relationshipDeleteBusy) setRelationshipDeleteDialog(null); }, onConfirm: confirmDeleteRelationship }}
            importJobDelete={{ state: importJobDeleteDialog, busy: importJobDeleteBusy, onClose: () => { if (!importJobDeleteBusy) setImportJobDeleteDialog(null); }, onConfirm: confirmDeleteImportJob }}
          />
        </Suspense>
      )}
    </div>
    </InterfaceProvider>
  );
}
