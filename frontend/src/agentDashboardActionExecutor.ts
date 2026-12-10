import type { Layout } from 'react-grid-layout';
import { saveDashboardModules, updateDashboard as updateDashboardConfig } from './dashboardApi';
import { normalizeAgentActionFilters, normalizeAgentAggregation, normalizeAgentRelationshipDefinition, normalizeAgentRelationshipAggregation, normalizeAgentValueFormat, normalizeAgentWidgetType } from './agentActionModel';
import type { AgentActionExecutionResult, AgentCommandAction } from './agentActionModel';
import { findSavedAnalysisReceipt, normalizeAgentAnalysisMetadata, normalizeAgentChartMetadata } from './agentAnalysisMetadata';
import { appendDashboardLayoutItems } from './dashboardLayout';
import type { WidgetPreset } from './dashboardRecommendations';
import { findTableModule, getDefaultLayoutForType, getWidgetSemanticKey, restoreDashboardState } from './dashboardModel';
import { WIDGET_NAME } from './chartCapabilities';
import type { DashboardDataPayload, DashboardWidget, DashboardWidgetRelationshipQuery, DomainEnhancementSource } from './types';
import type { AgentActionExecutorContext, RunAgentMutation } from './agentActionExecutor';
type DashboardActionContext = AgentActionExecutorContext & { runMutation: RunAgentMutation };
type DashboardTarget = NonNullable<AgentActionExecutorContext['payload']['config']['dashboards']>[number];
function normalizeTimeGrain(value: unknown): WidgetPreset['timeGrain'] {
  return value === 'day' || value === 'month' || value === 'quarter' || value === 'year' ? value : undefined;
}
function normalizeColorPalette(value: unknown): NonNullable<WidgetPreset['colorPalette']> {
  return value === 'fresh' || value === 'warm' || value === 'contrast' || value === 'mono' ? value : 'default';
}
function agentWidgetType(action: AgentCommandAction, payload: DashboardDataPayload) {
  return normalizeAgentWidgetType(action.widgetType ?? action.type, payload.chartCapabilities?.capabilities
    .filter((item) => item.constraints?.savedViewOnly !== true).map((item) => item.type));
}
function agentWidgetPresentation(action: AgentCommandAction, type: DashboardWidget['type']) {
  const topN = Number(action.topN);
  const tableColumnLimit = Number(action.tableColumnLimit);
  return {
    textContent: String(action.textContent ?? ''),
    topN: Number.isFinite(topN) && topN > 0 ? Math.min(500, Math.floor(topN)) : 12,
    tableColumnLimit: Number.isFinite(tableColumnLimit) ? Math.min(50, Math.max(1, Math.floor(tableColumnLimit))) : 6,
    slicerDisplay: action.slicerDisplay === 'dropdown' ? 'dropdown' : 'list',
    slicerMultiSelect: action.slicerMultiSelect === true,
    slicerSearchable: action.slicerSearchable !== false,
    showLegend: action.showLegend !== false,
    showAxis: action.showAxis !== false,
    xAxisTitle: String(action.xAxisTitle ?? ''),
    yAxisTitle: String(action.yAxisTitle ?? ''),
    legendTitle: String(action.legendTitle ?? ''),
    colorPalette: normalizeColorPalette(action.colorPalette),
    lineSmooth: action.lineSmooth !== false,
    areaFill: action.areaFill === true,
    crossFilter: type !== 'text' && action.crossFilter !== false,
    drillDown: type !== 'text' && action.drillDown !== false,
    globalFilterTarget: type !== 'text' && action.globalFilterTarget === true,
  } satisfies WidgetPreset;
}
function actionDomainEnhancementSource(action: AgentCommandAction): DomainEnhancementSource | undefined {
  return action.domainEnhancementSource && typeof action.domainEnhancementSource === 'object'
    ? action.domainEnhancementSource as DomainEnhancementSource
    : undefined;
}
function createSourcedAgentWidget(
  context: DashboardActionContext,
  type: DashboardWidget['type'],
  preset: WidgetPreset,
  id: string,
  semanticKey: unknown,
  provenance: DomainEnhancementSource | undefined,
) {
  const created = context.createDashboardWidget(type, preset, id);
  const widget = provenance ? { ...created, domainEnhancementSource: provenance } : created;
  return preset.analysisDefinition
    ? { ...widget, analysisSemanticKey: String(semanticKey ?? '').trim() || getWidgetSemanticKey(widget) }
    : widget;
}
function requireDashboard(context: AgentActionExecutorContext, dashboardKey: string): DashboardTarget {
  const dashboard = context.payload.config.dashboards.find((item) => item.key === dashboardKey);
  if (!dashboard) throw new Error(`未找到目标仪表盘：${dashboardKey}`);
  return dashboard;
}
function resolveDashboardMutationState(
  context: AgentActionExecutorContext,
  dashboardKey: string,
) {
  const targetState = restoreDashboardState(context.payload, dashboardKey);
  const targetIsActive = dashboardKey === context.activeDashboardKey;
  const baseWidgets = targetIsActive ? context.widgets : targetState.widgets;
  const layout = targetIsActive ? context.layout : targetState.layout;
  const baseLayout = layout.length
    ? layout as Layout
    : appendDashboardLayoutItems([], baseWidgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, index)));
  const baseFilters = targetIsActive ? context.filters : targetState.filters;
  const canvasWidthMode = targetIsActive ? context.canvasWidthMode : targetState.canvasWidthMode;
  return {
    baseWidgets,
    baseLayout,
    baseFilters,
    canvasWidthMode,
  };
}
type DashboardMutationState = ReturnType<typeof resolveDashboardMutationState>;
function normalizeRelationshipAction(
  action: AgentCommandAction,
): DashboardWidgetRelationshipQuery | null {
  const raw = action.relationship && typeof action.relationship === 'object'
    ? action.relationship as Record<string, unknown>
    : null;
  const definition = normalizeAgentRelationshipDefinition(raw);
  const { fieldMappings } = definition;
  if (!raw || !fieldMappings.length) return null;
  return {
    ...definition,
    relationKey: String(raw.relationKey ?? '').trim() || undefined,
    groupFields: Array.isArray(raw.groupFields) ? raw.groupFields as DashboardWidgetRelationshipQuery['groupFields'] : [],
    measure: raw.measure && typeof raw.measure === 'object' ? raw.measure as DashboardWidgetRelationshipQuery['measure'] : null,
    aggregation: normalizeAgentRelationshipAggregation(raw.aggregation ?? action.aggregation),
    minimumGroupCount: Number.isFinite(Number(raw.minimumGroupCount)) ? Math.max(0, Math.floor(Number(raw.minimumGroupCount))) : undefined,
  };
}
async function persistDashboardAction(
  context: DashboardActionContext,
  dashboard: DashboardTarget,
  state: DashboardMutationState,
  newWidgets: DashboardWidget[],
): Promise<DashboardDataPayload | null> {
  const layout = appendDashboardLayoutItems(state.baseLayout,
    newWidgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, state.baseWidgets.length + index)));
  return context.runMutation(context.dashboardRequest, (options) => saveDashboardModules({
      dashboardKey: dashboard.key,
      dashboardName: dashboard.name,
      widgets: [...state.baseWidgets, ...newWidgets],
      layout: layout.map((item) => ({ ...item })),
      filters: state.baseFilters,
      canvasWidthMode: state.canvasWidthMode,
      changeSource: 'ai', actionLogKey: options.operationKey,
    }, options), (savedPayload) => {
      const focusWidgetId = newWidgets[0]?.id ?? '';
      context.loadDashboardFromPayload(savedPayload, dashboard.key);
      context.setSelectedWidgetId(focusWidgetId);
      context.setAgentHighlightedWidgetId(focusWidgetId);
      context.setArea('dashboards');
      context.setEditMode(true);
    });
}
async function insertRecommendedWidgets(
  action: AgentCommandAction,
  context: DashboardActionContext,
  dashboardKey: string,
  targetDashboard: DashboardTarget,
  state: DashboardMutationState,
): Promise<AgentActionExecutionResult | null> {
  const tableKey = String(action.tableKey ?? '').trim();
  if (!tableKey || !context.payload.tableColumns[tableKey]) throw new Error(`目标数据表不可用：${tableKey || '未指定'}`);
  const limit = Math.max(1, Math.min(12, Number(action.limit ?? 4) || 4));
  const frozen = Array.isArray(action.recommendedWidgets)
    ? action.recommendedWidgets.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
    : [];
  if (!String(action.recommendationSetDigest ?? '').startsWith('sha256:') || !frozen.length || frozen.length > limit) {
    throw new Error('批量推荐组件缺少服务端确认前冻结的完整集合。');
  }
  const seed = `agent-batch-${Date.now()}`;
  const provenance = actionDomainEnhancementSource(action);
  const nextWidgets = frozen.map((spec, index) => {
    const specTableKey = String(spec.tableKey ?? '').trim();
    if (specTableKey !== tableKey || !context.payload.tableColumns[specTableKey]) {
      throw new Error('冻结推荐集合包含其他数据源或失效数据源。');
    }
    const type = agentWidgetType(spec, context.payload);
    const tableName = findTableModule(context.payload, specTableKey)?.name || specTableKey;
    const relationship = normalizeRelationshipAction(spec);
    const analysis = normalizeAgentAnalysisMetadata(spec);
    const chartMetadata = normalizeAgentChartMetadata(spec);
    const preset = {
      ...(spec as WidgetPreset),
      title: String(spec.title ?? '').trim(),
      subtitle: String(spec.subtitle ?? '').trim() || tableName,
      tableKey: specTableKey,
      dataMode: relationship ? 'relationship' : 'table',
      viewKey: String(spec.viewKey ?? '').trim() || undefined,
      relationship: relationship ?? undefined,
      dimension: String(spec.dimension ?? '').trim() || undefined,
      timeGrain: normalizeTimeGrain(spec.timeGrain),
      measure: String(spec.metricFormulaText ?? '').trim() ? undefined : String(spec.measure ?? '').trim() || undefined,
      metricKey: String(spec.metricKey ?? '').trim() || undefined,
      metricName: String(spec.metricName ?? '').trim() || undefined,
      aggregation: relationship?.aggregation === 'match-rate' ? 'avg' : normalizeAgentAggregation(spec.aggregation),
      valueFormat: normalizeAgentValueFormat(spec.valueFormat),
      decimalPlaces: Number.isFinite(Number(spec.decimalPlaces)) ? Math.min(6, Math.max(0, Math.floor(Number(spec.decimalPlaces)))) : 2,
      filters: normalizeAgentActionFilters(spec.filters, context.payload.tableColumns[specTableKey] ?? []),
      ...agentWidgetPresentation(spec, type),
      sortBy: spec.sortBy === 'dimension' ? 'dimension' : 'metric',
      sortDirection: spec.sortDirection === 'asc' ? 'asc' : 'desc',
      showDataLabel: spec.showDataLabel === true,
      barOrientation: spec.barOrientation === 'horizontal' ? 'horizontal' : 'vertical',
      pieShape: spec.pieShape === 'pie' ? 'pie' : 'donut',
      ...chartMetadata,
      ...analysis,
      secondaryAggregation: spec.secondaryAggregation == null ? undefined : normalizeAgentAggregation(spec.secondaryAggregation),
      rankingMode: spec.rankingMode === 'ranked' ? 'ranked' : 'standard',
    } satisfies WidgetPreset;
    return createSourcedAgentWidget(context, type, preset, `${seed}-${index}`, spec.analysisSemanticKey, provenance);
  });
  const saved = await persistDashboardAction(context, targetDashboard, state, nextWidgets);
  if (!saved) return null;
  return {
    title: `已加入 ${nextWidgets.length} 个推荐组件`,
    detail: `已写入“${targetDashboard.name}”，并进入编辑模式定位第一个新组件。`,
    dashboardKey,
    widgetId: nextWidgets[0]?.id,
    tone: 'success',
  };
}

async function insertWidget(
  action: AgentCommandAction,
  context: DashboardActionContext,
  dashboardKey: string,
  targetDashboard: DashboardTarget,
  state: DashboardMutationState,
): Promise<AgentActionExecutionResult | null> {
  const type = agentWidgetType(action, context.payload);
  const relationship = normalizeRelationshipAction(action);
  const tableKey = type === 'text' ? undefined : String(relationship?.leftTableKey ?? action.tableKey ?? '').trim();
  if (type !== 'text' && (!tableKey || !context.payload.tableColumns[tableKey])) {
    throw new Error(`目标数据表不可用：${tableKey || '未指定'}`);
  }
  const tableName = findTableModule(context.payload, tableKey)?.name || tableKey || '';
  const actionFilters = normalizeAgentActionFilters(action.filters, tableKey ? context.payload.tableColumns[tableKey] ?? [] : []);
  const title = String(action.title ?? '').trim() || (type === 'metric' ? String(action.measure ?? '指标卡') : WIDGET_NAME[type]);
  const dimension = String(action.dimension ?? '').trim();
  const measure = String(action.measure ?? '').trim();
  const metricFormulaText = String(action.metricFormulaText ?? '').trim();
  const metricFormulaName = String(action.metricFormulaName ?? '').trim();
  const metricFormulaDraftPrompt = String(action.metricFormulaDraftPrompt ?? '').trim();
  const decimalPlaces = Number(action.decimalPlaces);
  const sortBy = String(action.sortBy ?? '').trim();
  const sortDirection = String(action.sortDirection ?? '').trim();
  const pieShape = String(action.pieShape ?? '').trim();
  const barOrientation = String(action.barOrientation ?? '').trim();
  const analysis = normalizeAgentAnalysisMetadata(action);
  const chartMetadata = normalizeAgentChartMetadata(action);
  const preset: WidgetPreset = {
    title,
    subtitle: String(action.subtitle ?? '').trim() || tableName,
    tableKey,
    viewKey: type === 'text' ? undefined : String(action.viewKey ?? '').trim() || undefined,
    dimension: dimension || undefined,
    measure: metricFormulaText ? undefined : measure || undefined,
    ...chartMetadata,
    secondaryAggregation: action.secondaryAggregation == null ? undefined : normalizeAgentAggregation(action.secondaryAggregation),
    timeGrain: type === 'text' ? undefined : normalizeTimeGrain(action.timeGrain),
    metricKey: type === 'text' ? undefined : String(action.metricKey ?? '').trim() || undefined,
    metricName: type === 'text' ? undefined : String(action.metricName ?? '').trim() || undefined,
    metricFormulaText: metricFormulaText || undefined,
    metricFormulaName: metricFormulaText ? metricFormulaName || title : undefined,
    metricFormulaDraftPrompt: metricFormulaText ? metricFormulaDraftPrompt || title : undefined,
    aggregation: relationship?.aggregation === 'match-rate' ? 'avg' : normalizeAgentAggregation(action.aggregation),
    valueFormat: normalizeAgentValueFormat(action.valueFormat),
    decimalPlaces: Number.isFinite(decimalPlaces) && decimalPlaces >= 0
      ? Math.min(6, Math.floor(decimalPlaces))
      : 2,
    dataMode: type === 'text' ? undefined : relationship ? 'relationship' : 'table',
    relationship: relationship ?? undefined,
    filters: actionFilters,
    ...agentWidgetPresentation(action, type),
    sortBy: sortBy === 'dimension' ? 'dimension' : 'metric',
    sortDirection: sortDirection === 'asc' ? 'asc' : 'desc',
    showDataLabel: action.showDataLabel === true ? true : undefined,
    pieShape: pieShape === 'pie' || pieShape === 'donut' ? pieShape : undefined,
    barOrientation: barOrientation === 'horizontal' || barOrientation === 'vertical' ? barOrientation : undefined,
    ...analysis,
  };
  const nextWidget = createSourcedAgentWidget(
    context, type, preset, `agent-${Date.now()}`, action.analysisSemanticKey, actionDomainEnhancementSource(action),
  );
  const duplicateWidget = state.baseWidgets.find((widget) => getWidgetSemanticKey(widget) === getWidgetSemanticKey(nextWidget));
  if (duplicateWidget && action.allowDuplicates !== true) {
    return {
      title: `看板中已有相同组件：${duplicateWidget.title}`,
      detail: `“${targetDashboard.name}”已有相同组件，请直接定位。`,
      dashboardKey,
      widgetId: duplicateWidget.id,
      tone: 'muted',
      analysisReceipt: duplicateWidget.analysisReceipt,
    };
  }
  const savedPayload = await persistDashboardAction(context, targetDashboard, state, [nextWidget]);
  if (!savedPayload) return null;
  const savedAnalysisReceipt = findSavedAnalysisReceipt(savedPayload, nextWidget.id);
  return {
    title: `已插入组件：${nextWidget.title}`,
    detail: `已写入“${targetDashboard.name}”，已定位新组件。`,
    dashboardKey,
    widgetId: nextWidget.id,
    tone: 'success',
    analysisReceipt: savedAnalysisReceipt,
  };
}

export async function executeAgentDashboardAction(
  action: AgentCommandAction,
  context: DashboardActionContext,
): Promise<AgentActionExecutionResult | null | undefined> {
  const kind = String(action.kind ?? '');
  if (kind === 'restore-dashboard-snapshot') throw new Error('本地撤销快照未获服务端授权，已拒绝执行');
  if (kind === 'open-dashboard') {
    const dashboardKey = String(action.dashboardKey ?? context.activeDashboardKey ?? '').trim();
    const targetDashboard = requireDashboard(context, dashboardKey);
    const widgetId = String(action.widgetId ?? '').trim();
    context.loadDashboardFromPayload(context.payload, dashboardKey);
    if (widgetId) {
      context.setSelectedWidgetId(widgetId);
      context.setAgentHighlightedWidgetId(widgetId);
    }
    context.setArea('dashboards');
    context.setEditMode(!context.readOnly && action.editMode === true);
    context.closePanel();
    const dashboardName = targetDashboard.name;
    const analysisReceipt = normalizeAgentAnalysisMetadata(action).analysisReceipt;
    return {
      title: widgetId ? '已定位到组件' : '已打开仪表盘',
      detail: widgetId ? `已切换到“${dashboardName}”，并选中目标组件。` : `已切换到“${dashboardName}”。`,
      dashboardKey,
      widgetId: widgetId || undefined,
      tone: 'muted',
      analysisReceipt,
    };
  }
  if (kind === 'show-recommendations') {
    const dashboardKey = String(action.dashboardKey ?? context.activeDashboardKey ?? '').trim();
    requireDashboard(context, dashboardKey);
    const tableKey = String(action.tableKey ?? '').trim();
    context.loadDashboardFromPayload(context.payload, dashboardKey);
    if (tableKey) context.setDashboardRecommendationTableKey(tableKey);
    context.setArea('dashboards');
    context.setEditMode(true);
    context.closePanel();
    return {
      title: '已打开推荐组件',
      detail: '右侧组件面板会按当前数据源展示可加入的图表建议。',
      dashboardKey,
      tone: 'muted',
    };
  }

  if (kind !== 'delete-dashboard' && kind !== 'insert-recommended-widgets' && kind !== 'insert-widget') return undefined;
  const dashboardKey = String(action.dashboardKey ?? context.activeDashboardKey ?? '').trim();
  const targetDashboard = requireDashboard(context, dashboardKey);
  if (kind === 'delete-dashboard') {
    const nextPayload = await context.runMutation(context.dashboardRequest,
      (options) => updateDashboardConfig(dashboardKey, { action: 'delete' }, options),
      (receipt) => {
        context.loadDashboardFromPayload(receipt, receipt.config.dashboards?.[0]?.key ?? '');
        context.setArea('dashboards');
        context.setEditMode(true);
      });
    return nextPayload && {
        title: `已删除仪表盘：${targetDashboard.name}`,
        detail: '已删除仪表盘页面和组件配置；源数据没有被删除。',
        dashboardKey: nextPayload.config.dashboards?.[0]?.key ?? '',
        tone: 'warning',
    };
  }

  const state = resolveDashboardMutationState(context, dashboardKey);
  if (kind === 'insert-recommended-widgets') return insertRecommendedWidgets(action, context, dashboardKey, targetDashboard, state);
  return insertWidget(action, context, dashboardKey, targetDashboard, state);
}
