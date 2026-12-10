import { lazy } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Input from '@douyinfe/semi-ui/lib/es/input';

import type { AiAssistantPreset } from './AiAssistantPanel';
import type { AgentActionExecutionResult, AgentCommandAction } from './agentActionModel';
import type { DashboardCreatePreset } from './dashboardCreateModel';
import type { ConnectorConfigActions } from './ConnectorConfigSection';
import type { ImportRetryPreset } from './importJobModel';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget, NavigationModule, WorkspaceMemberRole } from './types';
import type { WorkspaceRecoveryPanelProps } from './WorkspaceRecoveryPanel';
import { VIEWER_BLOCKED_PANELS, type PanelKind } from './workspaceNavigation';
import { getPayloadRequestScopeKey } from './workspaceClient';

const LazyAiAssistantPanel = lazy(async () => {
  const module = await import('./AiAssistantPanel');
  return { default: module.AiAssistantPanel };
});

function lazyAppUtilityPanel<Panel extends keyof typeof import('./AppUtilityPanels')>(name: Panel) {
  return lazy(async () => ({ default: (await import('./AppUtilityPanels'))[name] }));
}

const LazyConfigCodePanel = lazyAppUtilityPanel('ConfigCodePanel');
const LazySettingsPanel = lazyAppUtilityPanel('SettingsPanel');
const LazySystemStatusPanel = lazyAppUtilityPanel('SystemStatusPanel');
const LazyTableFieldsPanel = lazyAppUtilityPanel('TableFieldsPanel');

const LazyTalentManagementPanel = lazy(() => import('./TalentManagementPanel'));

const LazyDashboardFilterPanel = lazy(async () => {
  const module = await import('./DashboardFilterPanel');
  return { default: module.DashboardFilterPanel };
});

const LazyFormulaManagementPanel = lazy(() => import('./FormulaManagementPanel'));

const LazyTableImportPanel = lazy(async () => {
  const module = await import('./TableImportPanel');
  return { default: module.TableImportPanel };
});

const LazyWorkspaceRecoveryPanel = lazy(async () => {
  const module = await import('./WorkspaceRecoveryPanel');
  return { default: module.WorkspaceRecoveryPanel };
});

type PanelProps = {
  kind: PanelKind;
  payload: DashboardDataPayload;
  memberRole: WorkspaceMemberRole;
  activeModule?: NavigationModule;
  contextTableKey: string;
  widgets: DashboardWidget[];
  filters: DashboardFilterRule[];
  setFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
  onImported: (data: DashboardDataPayload | undefined, result?: { tableKey?: string; moduleKey?: string }) => void;
  connector: ConnectorConfigActions;
  onConfigApplied: (data: DashboardDataPayload) => void;
  onRefreshDashboardData: () => Promise<void>;
  setPayload: Dispatch<SetStateAction<DashboardDataPayload | null>>;
  onPreviewTheme: (themeKey: string) => void;
  onCreateDashboard: (preset?: DashboardCreatePreset) => void;
  onAgentAction: (action: AgentCommandAction) => Promise<AgentActionExecutionResult | null | void>;
  onClose: () => void;
  importPreset: ImportRetryPreset | null;
  aiAssistantPreset: AiAssistantPreset | null;
  agentHistoryOpen: boolean;
  setAgentHistoryOpen: Dispatch<SetStateAction<boolean>>;
  onAgentBusyChange: (busy: boolean) => void;
  onImportExitBlockedChange: (blocked: boolean) => void;
  workspaceRecovery: Omit<WorkspaceRecoveryPanelProps, 'memberRole' | 'onClose'>;
};

export function PanelBody({
  kind, payload, memberRole, activeModule, contextTableKey, widgets, filters, setFilters,
  onImported, connector, onConfigApplied,
  onRefreshDashboardData, setPayload, onPreviewTheme, onCreateDashboard, onAgentAction,
  onClose, importPreset, aiAssistantPreset, agentHistoryOpen, setAgentHistoryOpen, onAgentBusyChange,
  onImportExitBlockedChange,
  workspaceRecovery,
}: PanelProps) {
  if (!kind) return null;
  if (memberRole === 'viewer' && VIEWER_BLOCKED_PANELS.has(kind)) {
    return <div className="sheet-banner">查看者只能使用只读查询、预览和 AI 分析计划，不能打开写入型管理面板。</div>;
  }
  if (memberRole !== 'owner' && (kind === 'settings' || kind === 'configCode')) return <div className="sheet-banner">仅所有者可改系统配置</div>;
  const scopeKey = getPayloadRequestScopeKey(payload);
  if (kind === 'workspaceRecovery') return <LazyWorkspaceRecoveryPanel key={scopeKey} {...workspaceRecovery} memberRole={memberRole} onClose={onClose} />;
  if (kind === 'agentAsk') {
    return (
      <LazyAiAssistantPanel
        key={scopeKey}
        payload={payload}
        askPreset={aiAssistantPreset}
        historyOpen={agentHistoryOpen}
        setHistoryOpen={setAgentHistoryOpen}
        onBusyChange={onAgentBusyChange}
        onCreateDashboard={onCreateDashboard}
        onRunAction={onAgentAction}
        memberRole={memberRole}
      />
    );
  }
  if (kind === 'settings') return (
    <LazySettingsPanel
      payload={payload}
      setPayload={setPayload}
      onPreviewTheme={onPreviewTheme}
    />
  );
  if (kind === 'extensionFields') {
    return (
      <LazyFormulaManagementPanel
        payload={payload}
        memberRole={memberRole}
        activeTableKey={activeModule?.tableKey}
        contextTableKey={contextTableKey}
        onCalculatedFieldsSaved={setPayload}
      />
    );
  }
  if (kind === 'configCode') return <LazyConfigCodePanel key={scopeKey} payload={payload} onApplied={onConfigApplied} onClose={onClose} />;
  if (kind === 'systemStatus') return <LazySystemStatusPanel key={scopeKey} payload={payload} memberRole={memberRole} onConfigApplied={onConfigApplied} />;
  if (kind === 'talent') {
    if (payload.config.preferences?.talentPluginEnabled === false && !(payload.config.referenceSources ?? []).some((source) => source.exists)) return null;
    return (
      <LazyTalentManagementPanel
        key={scopeKey}
        payload={payload}
        memberRole={memberRole}
        onRefreshDashboardData={onRefreshDashboardData}
      />
    );
  }
  if (kind === 'tableImport') {
    return (
      <LazyTableImportPanel
        payload={payload}
        activeTableKey={activeModule?.tableKey}
        contextTableKey={contextTableKey}
        onImportComplete={onImported}
        onRefreshDashboardData={onRefreshDashboardData}
        connectorActions={connector}
        memberRole={memberRole}
        onClose={onClose}
        onExitBlockedChange={onImportExitBlockedChange}
        importPreset={importPreset}
      />
    );
  }
  if (kind === 'tableFields') return <LazyTableFieldsPanel key={scopeKey} payload={payload} activeModule={activeModule} onSaved={setPayload} />;
  if (kind === 'filter' || kind === 'tableFilter') {
    return (
      <LazyDashboardFilterPanel
        key={kind === 'tableFilter' ? scopeKey : undefined}
        scope={kind === 'filter' ? 'dashboard' : 'table'}
        payload={payload}
        tableKey={kind === 'filter' ? '' : activeModule?.tableKey ?? contextTableKey}
        widgets={kind === 'filter' ? widgets : undefined}
        filters={filters}
        setFilters={setFilters}
      />
    );
  }
  return (
    <div className="sheet-stack">
      <div className="sheet-banner">视图会保存字段显隐、筛选、排序、分组和行高，用于复用分析口径。</div>
      <Input prefix="名称" placeholder="输入视图名称" />
      <Input prefix="副标题" placeholder="输入副标题" />
    </div>
  );
}
