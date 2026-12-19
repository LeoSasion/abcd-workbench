import { relationSide, relationshipOutputs } from './dashboardModel';
import type { RelationshipPreAggregationFieldCapability } from './fieldSemantics';
import type { DashboardDataPayload, DashboardWidgetRelationshipQuery, DataRelationshipConfig, DataRelationshipJoinType, NavigationModule, ReferenceSourceConfig, RelationshipRecommendation } from './types';
export function getSourceAssets(payload: DashboardDataPayload, module: NavigationModule) {
  const config = payload.config;
  const tableKey = module.tableKey;
  const viewTableByKey = new Map(config.tableViews.map((view) => [view.viewKey, view.tableKey]));
  const widgets = config.dashboardModules.filter((widget) => {
    if (widget.sourceKey === tableKey) return true;
    const viewKey = String(widget.config?.viewKey ?? '');
    if (viewKey && viewTableByKey.get(viewKey) === tableKey) return true;
    const relationship = widget.config?.relationship as DashboardWidgetRelationshipQuery | undefined;
    return String(widget.config?.dataMode ?? '') === 'relationship'
      && Boolean(relationship)
      && (relationship?.leftTableKey === tableKey || relationship?.rightTableKey === tableKey);
  });
  return {
    views: config.tableViews.filter((view) => view.tableKey === tableKey || view.moduleKey === module.moduleKey),
    relationships: config.relationships.filter((item) => item.leftTableKey === tableKey || item.rightTableKey === tableKey),
    widgets,
  };
}
export function buildSourceDeleteImpact(payload: DashboardDataPayload, module: NavigationModule) {
  const { config } = payload;
  const { tableKey } = module;
  const { views, relationships, widgets } = getSourceAssets(payload, module);
  return {
    fieldConfigs: config.tableFields.filter((item) => item.tableKey === tableKey).length,
    importPolicies: config.tableImportPolicies.filter((item) => item.tableKey === tableKey).length,
    views: views.length,
    relationships: relationships.length,
    widgets: widgets.length,
  };
}
export type RelationshipEdgeUsageItem = { dashboardKey: string; dashboardName: string; moduleKey: string; title: string; chartType: string };
export type RelationshipMigrationPlanItem = RelationshipEdgeUsageItem & { compatible: boolean; issues: string[] };
export type RelationshipValidationState = 'draft' | 'validated' | 'stale';
export type RelationshipGraphEdge = { key: string; leftTableKey: string; rightTableKey: string; leftField: string; rightField: string; fieldMappings: DataRelationshipConfig['fieldMappings']; joinType: DataRelationshipJoinType; saved: boolean; enabled: boolean; confidence?: number; overlapRatio?: number; score?: number; reasons: string[]; usedDashboardNames: string[]; usedWidgets: RelationshipEdgeUsageItem[]; relationship?: DataRelationshipConfig; recommendation?: RelationshipRecommendation; validationState?: RelationshipValidationState };
export function getRelationshipValidationState(payload: DashboardDataPayload, relationship: DataRelationshipConfig): RelationshipValidationState {
  if (relationship.validation?.status !== 'validated' || !relationship.validation.validatedAt) return 'draft';
  const validatedAt = Date.parse(relationship.validation.validatedAt);
  if (!Number.isFinite(validatedAt)) return 'draft';
  const refreshedAfterValidation = (payload.config.importJobs ?? []).some((job) => {
    if (job.tableKey !== relationship.leftTableKey && job.tableKey !== relationship.rightTableKey) return false;
    const committedAt = Date.parse(job.committedAt ?? '');
    if (Number.isFinite(committedAt)) return committedAt > validatedAt;
    if (['staging', 'planning', 'preview-ready'].includes(job.status)) return false;
    // A successful post-import check may predate the job's final metadata update.
    const receipts = job.result?.relationshipValidationReceipts;
    if (Array.isArray(receipts) && receipts.some((item) =>
      item?.relationKey === relationship.relationKey && item.status === 'validated')) return false;
    const importedAt = Date.parse(job.createdAt ?? '');
    return Number.isFinite(importedAt) && importedAt > validatedAt;
  });
  return refreshedAfterValidation ? 'stale' : 'validated';
}
export function normalizeRelationshipJoinType(value: DataRelationshipJoinType | string | undefined) {
  return value === 'inner' || value === 'lookup' ? value : 'left';
}
export function relationshipCompositeSignature(leftTableKey: string, rightTableKey: string, fieldMappings: Array<{ leftField: string; rightField: string }>, joinType: DataRelationshipJoinType | string | undefined) {
  return JSON.stringify([
    leftTableKey,
    rightTableKey,
    normalizeRelationshipJoinType(joinType),
    fieldMappings.map(({ leftField, rightField }) => [leftField, rightField]),
  ]);
}
export function relationshipDefinitionSignature(
  leftTableKey: string,
  rightTableKey: string,
  fieldMappings: Array<{ leftField: string; rightField: string }>,
  joinType: DataRelationshipJoinType | string | undefined,
  relationFilters: DataRelationshipConfig['relationFilters'] | undefined = [],
  preAggregation: DataRelationshipConfig['preAggregation'] | undefined = null,
) {
  return `${relationshipCompositeSignature(leftTableKey, rightTableKey, fieldMappings, joinType)}::${JSON.stringify({
    relationFilters: relationFilters ?? [],
    preAggregation: preAggregation ?? null,
  })}`;
}
export function querySignature(relationship: Pick<DashboardWidgetRelationshipQuery, 'leftTableKey' | 'rightTableKey' | 'fieldMappings' | 'joinType' | 'relationFilters' | 'preAggregation'>) {
  return relationshipDefinitionSignature(
    relationship.leftTableKey,
    relationship.rightTableKey,
    relationship.fieldMappings ?? [],
    relationship.joinType,
    relationship.relationFilters,
    relationship.preAggregation,
  );
}
export function confirmedRelationshipWidgets(payload: DashboardDataPayload, items: RelationshipEdgeUsageItem[]) {
  const revisions = new Map(payload.config.dashboards.map(d => [d.key, d.templateRevision]));
  return items.map(({ dashboardKey, moduleKey }) => ({ dashboardKey, moduleKey, revision: revisions.get(dashboardKey) }));
}
export function relationshipUsageDashboardNames(items: RelationshipEdgeUsageItem[]) {
  return Array.from(new Set(items.map((item) => item.dashboardName)));
}
export type RelationshipUsageReader = ReturnType<typeof relationshipUsageLookup>;

function createRelationshipUsageReader(payload: DashboardDataPayload): RelationshipUsageReader {
  let lookup: RelationshipUsageReader | undefined;
  return (signature, relationKey) => (lookup ??= relationshipUsageLookup(payload))(signature, relationKey);
}

export function buildRelationshipDeleteReview(payload: DashboardDataPayload, relationKey: string) {
  const relationship = payload.config.relationships.find((item) => item.relationKey === relationKey);
  if (!relationship) return;
  const definition = querySignature(relationship);
  const affectedWidgets = relationshipUsageLookup(payload)(definition, relationKey);
  const confirmedWidgets = confirmedRelationshipWidgets(payload, affectedWidgets);
  const signature = JSON.stringify([
    relationship.name, relationship.enabled, definition, relationship.relationshipRevision,
    affectedWidgets, confirmedWidgets, relationship.dependentViews,
  ]);
  return { relationship, affectedWidgets, confirmedWidgets, signature };
}

function relationshipUsageLookup(payload: DashboardDataPayload) {
  const dashboardNames = new Map(payload.config.dashboards.map((item) => [item.key, item.name]));
  const savedKeys = new Set(payload.config.relationships.map(r => r.relationKey));
  const bySignature = new Map<string, number[]>();
  const items: RelationshipEdgeUsageItem[] = [];
  payload.config.dashboardModules.forEach((module) => {
    const relationship = module.config?.relationship as DashboardWidgetRelationshipQuery | undefined;
    const dataMode = String(module.config?.dataMode ?? '');
    if (!relationship || (dataMode && dataMode !== 'relationship')) return;
    const keys = relationship.relationKey && savedKeys.has(relationship.relationKey)
      ? [] : [`definition:${querySignature(relationship)}`];
    if (relationship.relationKey) keys.push(`key:${relationship.relationKey}`);
    for (const key of keys) {
      const indices = bySignature.get(key) ?? [];
      indices.push(items.length);
      bySignature.set(key, indices);
    }
    const dashboardKey = module.dashboardKey ?? 'default';
    items.push({
      dashboardKey,
      dashboardName: dashboardNames.get(dashboardKey) ?? dashboardKey,
      moduleKey: module.moduleKey,
      title: module.title || '未命名组件',
      chartType: module.chartType,
    });
  });
  return (signature: string, relationKey?: string) => {
    const byKey = relationKey ? bySignature.get(`key:${relationKey}`) ?? [] : [];
    // Existing identities take precedence. Only legacy and orphaned cards fall back to a definition.
    return [...new Set([...byKey, ...bySignature.get(`definition:${signature}`) ?? []])].sort((a, b) => a - b).map((index) => items[index]);
  };
}
export function buildRelationshipWidgetMigrationPlan(
  payload: DashboardDataPayload,
  usageItems: RelationshipEdgeUsageItem[],
  nextRelationship: Pick<DataRelationshipConfig, 'leftTableKey' | 'rightTableKey' | 'preAggregation' | 'joinType'>,
  capabilities: Record<string, RelationshipPreAggregationFieldCapability>,
): RelationshipMigrationPlanItem[] {
  const modules = new Map(payload.config.dashboardModules.map((module) => [module.moduleKey, module]));
  const leftColumns = new Set(payload.tableColumns[nextRelationship.leftTableKey] ?? []);
  const rightColumns = new Set(payload.tableColumns[nextRelationship.rightTableKey] ?? []);
  const preAggregation = nextRelationship.preAggregation?.enabled ? nextRelationship.preAggregation : null;
  const { rightGroupFields, rightMeasureFields } = relationshipOutputs(preAggregation);

  return usageItems.map((usage) => {
    const issues: string[] = [];
    const module = modules.get(usage.moduleKey);
    const relationship = module?.config?.relationship as DashboardWidgetRelationshipQuery | undefined;
    if (!module || !relationship) {
      issues.push('组件关系配置不存在');
      return { ...usage, compatible: false, issues };
    }
    if (relationship.aggregation === 'match-rate' && nextRelationship.joinType !== 'left') issues.push('匹配率只能使用左连接');

    const validateField = (
      item: { side: 'left' | 'right'; field: string },
      label: string,
      rightAllowed: Set<string> = rightGroupFields,
    ) => {
      const columns = item.side === 'left' ? leftColumns : preAggregation ? rightAllowed : rightColumns;
      if (!columns.has(item.field)) {
        issues.push(`${label}“${item.field}”不在新的${item.side === 'left' ? '左表' : preAggregation ? '右表预聚合输出' : '右表'}中`);
      }
    };

    (relationship.groupFields ?? []).forEach((field) => validateField(field, '维度字段'));
    const measure = relationship.measure;
    if (measure) validateField(measure, '指标字段', rightMeasureFields);
    if (preAggregation && measure?.side === 'right' && ['sum', 'avg', 'min', 'max'].includes(relationship.aggregation)) {
      const { measures } = preAggregation, { field } = measure;
      const source = measures.find(m => m.outputField === field) ?? measures.find(m => m.field === field);
      const cap = source?.aggregation === 'none' && capabilities[source.field];
      if (cap && !cap.numeric && !['未知字段', '空字段'].includes(cap.typeLabel)
        && payload.fieldProfiles?.[nextRelationship.rightTableKey]?.find(p => p.field === source?.field)?.nonEmptyCount !== 0)
        issues.push(`指标字段“${field}”不支持数值计算`);
    }
    const widgetFilters = Array.isArray(module.config.filters) ? module.config.filters : [];
    widgetFilters.forEach((filter) => {
      if (!filter || typeof filter !== 'object') return;
      const field = String((filter as { field?: unknown }).field ?? '').trim();
      if (!field) return;
      if (!relationSide(payload, nextRelationship, { ...filter, field })) issues.push(`组件筛选字段“${field}”在新关系中不可用`);
    });
    return { ...usage, compatible: issues.length === 0, issues };
  });
}
export function findSavedRelationshipForQuery(payload: DashboardDataPayload, relationship: DashboardWidgetRelationshipQuery): DataRelationshipConfig | undefined {
  if (!relationship.fieldMappings?.length) return undefined;
  const signature = querySignature(relationship);
  const matches = payload.config.relationships.filter(item => querySignature(item) === signature);
  return relationship.relationKey ? matches.find(r => r.relationKey === relationship.relationKey)
    : matches.length === 1 ? matches[0] : undefined;
}
export function buildRelationshipGraphEdges(payload: DashboardDataPayload) {
  return projectRelationshipGraphEdges(payload, createRelationshipUsageReader(payload));
}

export function buildWorkspaceRelationshipGraphs(
  payload: DashboardDataPayload,
  analyticalPayload: DashboardDataPayload,
  referenceSources: readonly Pick<ReferenceSourceConfig, 'tableKey'>[],
) {
  const readUsage = createRelationshipUsageReader(payload);
  const relationshipGraphEdges = projectRelationshipGraphEdges(analyticalPayload, readUsage);
  const referenceTableKeys = new Set(referenceSources.map((source) => source.tableKey));
  const referenceGraphEdges = referenceTableKeys.size ? projectRelationshipGraphEdges(payload, readUsage).filter((edge) => (
    edge.saved && (referenceTableKeys.has(edge.leftTableKey) || referenceTableKeys.has(edge.rightTableKey))
  )) : [];
  return { relationshipGraphEdges, referenceGraphEdges, readUsage };
}

function projectRelationshipGraphEdges(payload: DashboardDataPayload, readUsage: RelationshipUsageReader) {
  const config = payload.config;
  const edgeMap = new Map<string, RelationshipGraphEdge>();
  const mappingKey = (leftTable: string, rightTable: string, leftField: string, rightField: string) => (
    [JSON.stringify([leftTable, leftField]), JSON.stringify([rightTable, rightField])].sort().join()
  );
  const savedMappings = new Set<string>();
  config.relationships.forEach((relationship) => {
    const mapping = relationship.fieldMappings?.[0];
    if (!mapping?.leftField || !mapping?.rightField) return;
    relationship.fieldMappings.forEach(({ leftField, rightField }) => {
      if (leftField && rightField) savedMappings.add(mappingKey(relationship.leftTableKey, relationship.rightTableKey, leftField, rightField));
    });
    const joinType = normalizeRelationshipJoinType(relationship.joinType);
    // Identical rules can have different names, histories and edit revisions.
    const key = JSON.stringify([relationship.relationKey, querySignature(relationship)]);
    const validationState = getRelationshipValidationState(payload, relationship);
    edgeMap.set(key, {
      key,
      leftTableKey: relationship.leftTableKey,
      rightTableKey: relationship.rightTableKey,
      leftField: mapping.leftField,
      rightField: mapping.rightField,
      fieldMappings: relationship.fieldMappings,
      joinType,
      saved: true,
      enabled: relationship.enabled,
      overlapRatio: relationship.validation?.metrics?.matchRate,
      reasons: [validationState === 'validated' ? '已完成关系预览并保存验证凭证' : validationState === 'stale' ? '数据源已刷新，需要重新验证关系' : '已保存为待验证关系草案'],
      usedDashboardNames: [],
      usedWidgets: [],
      relationship,
      validationState,
    });
  });
  (config.relationshipRecommendations ?? []).forEach((recommendation) => {
    const mapping = recommendation.fieldMappings?.[0];
    if (!mapping?.leftField || !mapping?.rightField) return;
    if (recommendation.fieldMappings.every(({ leftField, rightField }) => savedMappings.has(
      mappingKey(recommendation.leftTableKey, recommendation.rightTableKey, leftField, rightField),
    ))) return;
    const joinType = normalizeRelationshipJoinType(recommendation.joinType);
    const key = relationshipCompositeSignature(recommendation.leftTableKey, recommendation.rightTableKey, recommendation.fieldMappings, joinType);
    edgeMap.set(key, { ...recommendation, key, leftField: mapping.leftField, rightField: mapping.rightField, joinType, saved: false, enabled: true, reasons: recommendation.reasons ?? [], usedDashboardNames: [], usedWidgets: [], recommendation });
  });
  return Array.from(edgeMap.values())
    .map((edge) => {
      const signature = querySignature(edge.relationship ?? edge);
      const usedWidgets = readUsage(signature, edge.relationship?.relationKey);
      return { ...edge, usedWidgets, usedDashboardNames: relationshipUsageDashboardNames(usedWidgets) };
    })
    .sort((left, right) => {
      if (left.saved !== right.saved) return left.saved ? -1 : 1;
      if (left.usedWidgets.length !== right.usedWidgets.length) return right.usedWidgets.length - left.usedWidgets.length;
      return (right.confidence ?? 0) - (left.confidence ?? 0);
    });
}
