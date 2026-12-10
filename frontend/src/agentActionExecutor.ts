import type { Layout } from 'react-grid-layout';
import { deleteCalculatedFormula, saveCalculatedFormula } from './formulaApi';
import { createRecommendedIndex, createTableView } from './sourceApi';
import { isAgentWriteAction, normalizeAgentActionForReadOnly, normalizeAgentRelationshipDefinition, type AgentActionExecutionResult, type AgentCommandAction } from './agentActionModel';
import { executeAgentDashboardAction } from './agentDashboardActionExecutor';
import type { WidgetPreset } from './dashboardRecommendations';
import type { DashboardCanvasWidthMode } from './dashboardLayout';
import { findTableModule } from './dashboardModel';
import { getRelationshipValidationIssues } from './relationshipValidation';
import { previewRelationship, saveRelationship as saveRelationshipConfig } from './relationshipApi';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget, DomainEnhancementSource } from './types';
import type { LatestRequestLease } from './useLatestRequest';
import { getPayloadRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type { Area, PanelKind } from './workspaceNavigation';
type RequestLifecycle = {
  begin: () => LatestRequestLease;
  isCurrent: (lease: LatestRequestLease) => boolean;
  finish: (lease: LatestRequestLease) => void;
};
type AgentMutationOptions = { signal: AbortSignal; requestScope: WorkspaceRequestScope; operationKey: string };
export type RunAgentMutation = <T>(
  request: RequestLifecycle,
  submit: (options: AgentMutationOptions, isCurrent: () => boolean) => Promise<T | null>,
  publish: (receipt: T) => void,
) => Promise<T | null>;
function resolveAgentTable(payload: DashboardDataPayload, reference: unknown) {
  const rawTableKey = String(reference ?? '').trim();
  const module = payload.config.navigation.find(({ tableKey, moduleKey, name }) => (
    tableKey === rawTableKey || moduleKey === rawTableKey || name === rawTableKey
  ));
  return { module, tableKey: module?.tableKey || rawTableKey };
}
export type AgentActionExecutorContext = {
  payload: DashboardDataPayload;
  activeDashboardKey: string;
  area: Area;
  widgets: DashboardWidget[];
  layout: Layout;
  filters: DashboardFilterRule[];
  scopeMatches: (scope: WorkspaceRequestScope) => boolean;
  canvasWidthMode: DashboardCanvasWidthMode;
  createDashboardWidget: (type: DashboardWidget['type'], preset?: WidgetPreset, idSuffix?: string | number) => DashboardWidget;
  openPanel: (kind: Exclude<PanelKind, null>) => void;
  closePanel: () => void;
  requestDiscardDashboardChanges: (actionLabel: string, action: (nextPayload?: DashboardDataPayload) => void) => void;
  loadDashboardFromPayload: (payload: DashboardDataPayload, dashboardKey: string) => void;
  setPayload: (payload: DashboardDataPayload) => void;
  setActiveModuleKey: (moduleKey: string) => void;
  setActiveViewKey: (viewKey: string) => void;
  setActiveTableContextKey: (tableKey: string) => void;
  setDashboardRecommendationTableKey: (tableKey: string) => void;
  setArea: (area: Area) => void;
  setSelectedWidgetId: (widgetId: string) => void;
  setAgentHighlightedWidgetId: (widgetId: string) => void;
  setEditMode: (editMode: boolean) => void;
  readOnly: boolean;
  dashboardRequest: RequestLifecycle;
  sourceViewRequest: RequestLifecycle;
  configRequest: RequestLifecycle;
};
export async function executeAgentAction(
  action: AgentCommandAction,
  context: AgentActionExecutorContext,
): Promise<AgentActionExecutionResult | null> {
  if (context.readOnly) {
    action = normalizeAgentActionForReadOnly(action);
    if (isAgentWriteAction(action)) throw new Error('查看者不能执行写入或编辑动作');
  }
  const {
    payload,
    area,
    openPanel,
    closePanel,
    requestDiscardDashboardChanges,
    setPayload,
    setActiveModuleKey,
    setActiveViewKey,
    setActiveTableContextKey,
    setArea,
    sourceViewRequest,
    configRequest,
  } = context;
  const requestScope = getPayloadRequestScope(payload);
  if (!requestScope || !context.scopeMatches(requestScope)) throw new Error('工作区已切换，未执行操作');
  const scopeIsCurrent = () => context.scopeMatches(requestScope);
  const kind = String(action.kind ?? '');
  const operationKey = String(action.operationKey ?? action.id ?? '');
  const runMutation: RunAgentMutation = async (request, submit, publish) => {
    const lease = request.begin();
    const isCurrent = () => request.isCurrent(lease);
    try {
      const receipt = await submit({ signal: lease.controller.signal, requestScope, operationKey }, isCurrent);
      if (receipt === null || !isCurrent()) return null;
      if (scopeIsCurrent()) publish(receipt);
      return receipt;
    } finally {
      request.finish(lease);
    }
  };
  const domainEnhancementSource = action.domainEnhancementSource && typeof action.domainEnhancementSource === 'object'
    ? action.domainEnhancementSource as DomainEnhancementSource
    : undefined;
  const navTableKey = String(action.tableKey ?? '').trim();
  const tableModule = navTableKey
    ? payload.config.navigation.find((module) => module.tableKey === navTableKey || module.moduleKey === navTableKey)
    : undefined;
  if (kind === 'open-calculated-field') {
    if (!tableModule) throw new Error(`未找到目标数据源：${navTableKey || '未指定'}`);
    setActiveModuleKey(tableModule.moduleKey);
    openPanel('extensionFields');
    return {
      title: '已打开口径管理',
      detail: `正在查看“${tableModule.name}”的附加字段。`,
      tableKey: tableModule.tableKey,
      tone: 'muted',
    };
  }
  const areaByAction: Record<string, Area> = {
    'open-source': 'sources',
    'open-sources': 'sources',
    'open-views': 'views',
    'open-jobs': 'jobs',
    'open-connectors': 'connectors',
  };
  if (areaByAction[kind]) {
    if (kind === 'open-source' && !tableModule) throw new Error(`未找到目标数据源：${navTableKey || '未指定'}`);
    const effect = () => {
      if (!scopeIsCurrent()) return;
      if (tableModule) {
        setActiveModuleKey(tableModule.moduleKey);
        const nextView = kind === 'open-views' ? payload.config.tableViews.find((view) => view.tableKey === tableModule.tableKey) : undefined;
        if (nextView) setActiveViewKey(nextView.viewKey);
      }
      setArea(areaByAction[kind]);
      closePanel();
    };
    if (area === 'dashboards') requestDiscardDashboardChanges('切换页面', effect);
    else effect();
    return {
      title: '已打开目标页面',
      detail: tableModule ? `已切换到“${tableModule.name}”。` : '已切换到对应功能页。',
      tone: 'muted',
    };
  }
  if (kind === 'open-system-status') {
    openPanel('systemStatus');
    return { title: '已打开系统体检', detail: '可以查看当前配置、服务和数据健康状态。', tone: 'muted' };
  }
  const dashboardResult = await executeAgentDashboardAction(action, { ...context, runMutation });
  if (dashboardResult !== undefined) return dashboardResult;
  if (!scopeIsCurrent()) throw new Error('工作区已切换，未执行操作');
  if (kind === 'open-config-code') {
    openPanel('configCode');
    return {
      title: '已打开配置代码',
      detail: '配置覆盖仍需要在面板内粘贴 JSON 并输入 APPLY，AI 草案不会直接覆盖配置。',
      tone: 'warning',
    };
  }
  if (kind === 'copy-view') {
    const sourceViewRef = String(action.sourceViewKey ?? '').trim();
    const sourceView = payload.config.tableViews.find((view) => view.viewKey === sourceViewRef)
      ?? payload.config.tableViews.find((view) => view.name === sourceViewRef);
    if (!sourceView) throw new Error(`未找到源视图：${sourceViewRef || '未指定'}`);
    const sourceModule = payload.config.navigation.find((module) => module.moduleKey === sourceView.moduleKey || module.tableKey === sourceView.tableKey);
    const name = String(action.name ?? '').trim() || `${sourceView.name} - AI副本`;
    const tagName = String(action.tagName ?? '').trim() || sourceView.tagName || 'AI 生成视图';
    const receipt = await runMutation(sourceViewRequest, (options) => createTableView({
      moduleKey: sourceView.moduleKey,
      tableKey: sourceView.tableKey,
      name,
      tagName,
      config: { ...sourceView.config },
      createdBy: String(action.createdBy ?? 'agent') === 'manual' ? 'manual' : 'agent',
      agentManaged: action.agentManaged !== false,
      domainEnhancementSource,
    }, options), (nextPayload) => {
      setPayload(nextPayload);
      const createdViewKey = nextPayload.createdViewKey
        ?? nextPayload.config.tableViews.find((view) => view.tableKey === sourceView.tableKey && view.name === name)?.viewKey
        ?? '';
      setActiveViewKey(createdViewKey || sourceView.viewKey);
      setActiveModuleKey(sourceModule?.moduleKey ?? sourceView.moduleKey);
      setActiveTableContextKey(sourceView.tableKey);
      setArea('views');
    });
    return receipt && {
      title: `已创建视图：${name}`,
      detail: `已复制“${sourceView.name}”的字段、筛选、排序和搜索配置。`,
      tone: 'success',
    };
  }
  if (kind === 'save-relationship') {
    const { leftTableKey, rightTableKey, fieldMappings, relationFilters, preAggregation, joinType } = normalizeAgentRelationshipDefinition(action);
    const enabled = action.enabled !== false;
    if (!leftTableKey || !rightTableKey || !fieldMappings.length) throw new Error('关系草案缺少左右表或字段映射');
    const leftName = findTableModule(payload, leftTableKey)?.name ?? leftTableKey;
    const rightName = findTableModule(payload, rightTableKey)?.name ?? rightTableKey;
    const name = String(action.name ?? '').trim() || `${leftName}-${rightName}关系`;
    const receipt = await runMutation(configRequest, async (options, isCurrent) => {
      const { signal, requestScope } = options;
      const previewResponse = await previewRelationship({
        name,
        leftTableKey,
        rightTableKey,
        fieldMappings,
        relationFilters,
        preAggregation,
        joinType,
        enabled,
        limit: 20,
      }, { signal, requestScope });
      if (!isCurrent()) return null;
      if (!scopeIsCurrent()) throw new Error('工作区已切换，未执行操作');
      const previewIssues = getRelationshipValidationIssues(previewResponse.relationshipPreview.metrics);
      if (previewIssues.length) throw new Error(`关系预览未通过复用验证：${previewIssues.join('；')}`);
      return saveRelationshipConfig({
        relationKey: String(action.relationKey ?? '').trim() || undefined,
        name,
        leftTableKey,
        rightTableKey,
        fieldMappings,
        relationFilters,
        preAggregation,
        validation: { status: 'validated', validatedAt: new Date().toISOString(), metrics: previewResponse.relationshipPreview.metrics },
        joinType,
        enabled,
        createdBy: 'agent',
        domainEnhancementSource,
      }, options);
    }, (nextPayload) => {
      setPayload(nextPayload);
      setArea('connectors');
    });
    return receipt && {
        title: `已保存关系：${name}`,
        detail: `字段映射：${fieldMappings.map((item) => `${item.leftField}=${item.rightField}`).join('、')}`,
        tone: 'success',
    };
  }
  if (kind === 'create-index') {
    const { module, tableKey } = resolveAgentTable(payload, action.tableKey);
    const field = String(action.field ?? '').trim();
    if (!tableKey || !field) throw new Error('索引草案缺少数据表或字段');
    if (!payload.tableColumns[tableKey]?.includes(field)) throw new Error(`字段不存在：${tableKey}.${field}`);
    const receipt = await runMutation(configRequest,
      (options) => createRecommendedIndex({ tableKey, field }, options),
      (nextPayload) => {
        setPayload(nextPayload);
        openPanel('systemStatus');
      });
    return receipt && {
        title: '已创建索引',
        detail: `已为 ${module?.name ?? tableKey}.${field} 创建索引 ${receipt.createdIndex?.indexName ?? ''}。`,
        tone: 'success',
    };
  }
  if (kind === 'save-calculated-field') {
    const { tableKey } = resolveAgentTable(payload, action.tableKey);
    const name = String(action.name ?? '').trim();
    const formulaText = String(action.formulaText ?? '').trim();
    if (!tableKey || !payload.tableColumns[tableKey]) throw new Error(`目标数据表不存在或未加载：${tableKey || '未指定'}`);
    if (!name || !formulaText) throw new Error('附加字段草案缺少名称或公式');
    const previousField = (payload.config.calculatedFields ?? []).find((field) => (
      field.tableKey === tableKey
      && (String(action.fieldKey ?? '').trim() ? field.fieldKey === String(action.fieldKey) : field.name === name)
    ));
    const format = action.format && typeof action.format === 'object' ? action.format as Record<string, unknown> : {};
    const receipt = await runMutation(configRequest, (options) => saveCalculatedFormula(tableKey, {
      fieldKey: String(action.fieldKey ?? previousField?.fieldKey ?? '').trim() || undefined,
      name,
      label: String(action.label ?? name).trim() || name,
      formulaType: 'expression',
      formulaText,
      valueType: String(action.valueType ?? 'number'),
      format,
      enabled: action.enabled !== false,
      createdBy: String(action.createdBy ?? 'agent') === 'manual' ? 'manual' : 'agent',
      agentManaged: action.agentManaged !== false,
      dependencies: {},
      domainEnhancementSource,
    }, options), setPayload);
    return receipt && {
        title: `已保存附加字段：${name}`,
        detail: `${formulaText}；按${String(format.type ?? '自动')}格式显示，原始明细未修改。`,
        tableKey,
        tone: 'success',
    };
  }
  if (kind === 'delete-calculated-field') {
    const tableKey = String(action.tableKey ?? '').trim();
    const fieldKey = String(action.fieldKey ?? '').trim();
    if (!tableKey || !fieldKey) throw new Error('撤销附加字段缺少数据表或字段键');
    const receipt = await runMutation(configRequest, (options) => deleteCalculatedFormula(tableKey, fieldKey, options), setPayload);
    return receipt && {
        title: `已撤销附加字段：${String(action.name ?? fieldKey)}`,
        detail: '只删除附加字段元数据，原始明细没有变化。',
        tableKey,
        tone: 'warning',
    };
  }
  throw new Error('这个草案暂不支持网页内直接执行');
}
