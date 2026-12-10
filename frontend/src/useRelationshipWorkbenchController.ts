import { isWorkspaceTableModule } from './workspaceNavigation';
import { useCallback, useEffect, useMemo, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { createRelationshipAnalysisWidget, inferDimensionColumns, inferMeasureColumns } from './dashboardModel';
import {
  relationshipPreAggregationFieldCapabilities,
  type RelationshipPreAggregationFieldCapability,
} from './fieldSemantics';
import {
  buildRelationshipWidgetMigrationPlan,
  findSavedRelationshipForQuery,
  getRelationshipValidationState,
  relationshipDefinitionSignature,
  relationshipUsageDashboardNames,
  type RelationshipGraphEdge,
  type RelationshipUsageReader,
} from './metadataImpact';
import { previewRelationship, queryRelationship } from './relationshipApi';
import { createRelationshipValidation, getRelationshipValidationIssues } from './relationshipValidation';
import type {
  DashboardDataPayload,
  DashboardWidget,
  DataRelationshipConfig,
  DataRelationshipFieldMapping,
  DataRelationshipFilterRule,
  DataRelationshipJoinType,
  DataRelationshipPreAggregationMeasure,
  DataRelationshipPreview,
  DataRelationshipQueryResult,
  RelationshipAggregation,
} from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope } from './workspaceClient';
import type { ScopedRequestOptions } from './types';

export type RelationshipSaveDraft = {
  relationKey?: string;
  name: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters: DataRelationshipFilterRule[];
  preAggregation?: DataRelationshipConfig['preAggregation'];
  validation?: DataRelationshipConfig['validation'];
  talentSync?: DataRelationshipConfig['talentSync'];
  joinType: DataRelationshipJoinType;
  enabled: boolean;
  force?: boolean;
  migrateWidgets?: boolean;
};

type DraftState = {
  editingKey: string;
  name: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters: DataRelationshipFilterRule[];
  preAggregationEnabled: boolean;
  preAggregationMeasures: DataRelationshipPreAggregationMeasure[];
  joinType: DataRelationshipJoinType;
  enabled: boolean;
  touched: boolean;
};

type AnalysisState = {
  dimensionSide: 'left' | 'right';
  dimensionField: string;
  measureSide: 'left' | 'right';
  measureField: string;
  aggregation: RelationshipAggregation;
};

type RequestKind = 'preview' | 'analysis' | 'widget';

function normalizePreAggregationMeasureForField(
  capabilities: Record<string, RelationshipPreAggregationFieldCapability>,
  measure: DataRelationshipPreAggregationMeasure,
): DataRelationshipPreAggregationMeasure {
  return capabilities[measure.field]?.numeric || measure.aggregation === 'none'
    ? measure
    : { ...measure, aggregation: 'none' };
}

function createEmptyDraft(payload: DashboardDataPayload): DraftState {
  const tables = payload.config.navigation.filter(isWorkspaceTableModule);
  const leftTableKey = tables[0]?.tableKey ?? '';
  const rightTableKey = (tables[1] ?? tables[0])?.tableKey ?? '';
  return {
    editingKey: '',
    name: '',
    leftTableKey,
    rightTableKey,
    fieldMappings: [preferredRelationshipMapping(payload, leftTableKey, rightTableKey)],
    relationFilters: [],
    preAggregationEnabled: false,
    preAggregationMeasures: [],
    joinType: 'left',
    enabled: true,
    touched: false,
  };
}

function preferredRelationshipMapping(
  payload: DashboardDataPayload,
  leftTableKey: string,
  rightTableKey: string,
): DataRelationshipFieldMapping {
  const leftColumns = payload.tableColumns[leftTableKey] ?? [];
  const rightColumns = payload.tableColumns[rightTableKey] ?? [];
  const rightByExactName = new Set(rightColumns);
  const sharedField = leftColumns.find((field) => field !== 'id' && rightByExactName.has(field));
  return {
    leftField: sharedField ?? leftColumns.find((field) => field !== 'id') ?? '',
    rightField: sharedField ?? rightColumns.find((field) => field !== 'id') ?? '',
  };
}

export function useRelationshipWorkbenchController({
  payload,
  workspaceScopeKey,
  relationshipGraphEdges,
  readUsage,
  onSave,
  onAddAnalysisWidget,
  openEditor,
}: {
  payload: DashboardDataPayload;
  workspaceScopeKey: string;
  relationshipGraphEdges: RelationshipGraphEdge[];
  readUsage: RelationshipUsageReader;
  onSave: (relationship: RelationshipSaveDraft) => Promise<boolean>;
  onAddAnalysisWidget: (widget: DashboardWidget) => void;
  openEditor: () => void;
}) {
  const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
  const [draft, setDraft] = useState<DraftState>(() => createEmptyDraft(payload));
  const [analysis, setAnalysis] = useState<AnalysisState>({
    dimensionSide: 'right',
    dimensionField: '',
    measureSide: 'left',
    measureField: '',
    aggregation: 'sum',
  });
  const [preview, setPreview] = useState<DataRelationshipPreview | null>(null);
  const [analysisResult, setAnalysisResult] = useState<DataRelationshipQueryResult | null>(null);
  const [activeRequest, setActiveRequest] = useState<RequestKind | null>(null);
  const resetActiveRequest = useCallback(() => setActiveRequest(null), []);
  const relationshipRequest = useMetadataActionChannel(resetActiveRequest);

  const leftColumns = payload.tableColumns[draft.leftTableKey] ?? [];
  const rightColumns = payload.tableColumns[draft.rightTableKey] ?? [];
  const rightPreAggregationFieldCapabilities = useMemo(
    () => draft.preAggregationEnabled ? relationshipPreAggregationFieldCapabilities(payload, draft.rightTableKey) : {},
    [payload, draft.rightTableKey, draft.preAggregationEnabled],
  );
  const leftRows = payload.tableData[draft.leftTableKey] ?? [];
  const rightRows = payload.tableData[draft.rightTableKey] ?? [];
  const dimensionColumns = analysis.dimensionSide === 'left' ? leftColumns : rightColumns;
  const measureColumnsSource = analysis.measureSide === 'left' ? leftColumns : rightColumns;
  const measureRowsSource = analysis.measureSide === 'left' ? leftRows : rightRows;
  const inferredMeasureColumns = inferMeasureColumns(measureRowsSource, measureColumnsSource);
  const measureColumns = inferredMeasureColumns.length ? inferredMeasureColumns : measureColumnsSource;
  const validFieldMappings = draft.fieldMappings.filter((mapping) => mapping.leftField && mapping.rightField);
  const draftPreAggregation: DataRelationshipConfig['preAggregation'] = draft.preAggregationEnabled ? {
    enabled: true,
    side: 'right',
    groupFields: Array.from(new Set(validFieldMappings.map((mapping) => mapping.rightField))),
    measures: draft.preAggregationMeasures.map((measure) => normalizePreAggregationMeasureForField(rightPreAggregationFieldCapabilities, measure)),
    fillUnmatchedWith: 0,
  } : null;
  const previewValidationIssues = preview ? getRelationshipValidationIssues(preview.metrics) : [];
  const previewValidationPassed = Boolean(preview && !previewValidationIssues.length);
  const hasRelationshipDraft = Boolean(
    draft.leftTableKey && draft.rightTableKey && draft.fieldMappings.length
    && validFieldMappings.length === draft.fieldMappings.length,
  );
  const hasActiveRelationshipDraft = hasRelationshipDraft;
  const draftSignature = hasActiveRelationshipDraft
    ? relationshipDefinitionSignature(
      draft.leftTableKey,
      draft.rightTableKey,
      validFieldMappings,
      draft.joinType,
      draft.relationFilters,
      draftPreAggregation,
    )
    : '';
  const savedMatch = hasActiveRelationshipDraft
    ? payload.config.relationships.find((relationship) => relationship.fieldMappings?.length
      && relationshipDefinitionSignature(
        relationship.leftTableKey,
        relationship.rightTableKey,
        relationship.fieldMappings,
        relationship.joinType,
        relationship.relationFilters,
        relationship.preAggregation,
      ) === draftSignature)
    : undefined;
  const draftUsageItems = hasActiveRelationshipDraft ? readUsage(relationshipDefinitionSignature(
    draft.leftTableKey,
    draft.rightTableKey,
    validFieldMappings,
    draft.joinType,
    savedMatch?.relationFilters,
    savedMatch?.preAggregation,
  ), savedMatch?.relationKey) : [];
  const originalEditingEdge = draft.editingKey
    ? relationshipGraphEdges.find((edge) => edge.relationship?.relationKey === draft.editingKey)
    : undefined;
  const originalEditingUsageItems = originalEditingEdge?.usedWidgets ?? [];
  const originalEditingUsageNames = relationshipUsageDashboardNames(originalEditingUsageItems);
  const relationshipSignatureChanged = Boolean(
    draft.editingKey && originalEditingEdge && hasActiveRelationshipDraft && originalEditingEdge.key !== draftSignature,
  );
  const preservedRelationship = draft.editingKey
    ? (!relationshipSignatureChanged ? originalEditingEdge?.relationship : undefined)
    : savedMatch;
  const preservedValidation = preservedRelationship
    && getRelationshipValidationState(payload, preservedRelationship) === 'validated'
    ? preservedRelationship.validation : undefined;
  const relationshipSaveBlocked = Boolean(originalEditingUsageItems.length && relationshipSignatureChanged);
  const relationshipMigrationItems = relationshipSaveBlocked ? buildRelationshipWidgetMigrationPlan(
    payload,
    originalEditingUsageItems,
    {
      leftTableKey: draft.leftTableKey,
      rightTableKey: draft.rightTableKey,
      preAggregation: draftPreAggregation,
    },
  ) : [];
  const relationshipMigrationCompatible = relationshipMigrationItems.length > 0
    && relationshipMigrationItems.every((item) => item.compatible);
  const relationshipImpactTone = relationshipSaveBlocked
    ? 'danger'
    : originalEditingUsageItems.length
      ? 'warning'
      : savedMatch || draft.editingKey ? 'active' : 'normal';

  const tableName = (tableKey: string) => tableModules.find((module) => module.tableKey === tableKey)?.name ?? tableKey;
  const patchDraft = (patch: Partial<DraftState>, touched = true) => {
    setDraft((current) => ({ ...current, ...patch, touched: touched ? true : current.touched }));
  };
  const loadDraft = (nextDraft: Omit<DraftState, 'touched'>, touched = true, shouldOpen = true) => {
    if (shouldOpen) openEditor();
    const capabilities = relationshipPreAggregationFieldCapabilities(payload, nextDraft.rightTableKey, nextDraft.preAggregationMeasures.map((measure) => measure.field));
    const normalizedMeasures = nextDraft.preAggregationMeasures.map((measure) => (
      normalizePreAggregationMeasureForField(capabilities, measure)
    ));
    const adjustedMeasureCount = normalizedMeasures.filter((measure, index) => (
      measure !== nextDraft.preAggregationMeasures[index]
    )).length;
    setDraft({ ...nextDraft, preAggregationMeasures: normalizedMeasures, touched });
    if (adjustedMeasureCount) {
      Toast.warning(`已将 ${adjustedMeasureCount} 个非数值字段切换为“不计算（唯一匹配）”，保存后生效`);
    }
    setPreview(null);
    setAnalysisResult(null);
  };
  useEffect(() => {
    if (!draft.fieldMappings.length || !draft.fieldMappings[0]?.leftField || !draft.fieldMappings[0]?.rightField) {
      patchDraft({ fieldMappings: [preferredRelationshipMapping(payload, draft.leftTableKey, draft.rightTableKey)] }, false);
    }
  }, [leftColumns, rightColumns, draft.fieldMappings]);
  useEffect(() => {
    relationshipRequest.cancel();
    setPreview(null);
    setAnalysisResult(null);
  }, [draft.leftTableKey, draft.rightTableKey, draft.fieldMappings, draft.relationFilters, draft.preAggregationEnabled, draft.preAggregationMeasures, draft.joinType, relationshipRequest.cancel]);
  useEffect(() => {
    if (!analysis.dimensionField || !dimensionColumns.includes(analysis.dimensionField)) {
      setAnalysis((current) => ({ ...current, dimensionField: dimensionColumns[0] ?? '' }));
    }
  }, [analysis.dimensionSide, analysis.dimensionField, dimensionColumns]);
  useEffect(() => {
    if (analysis.aggregation !== 'count' && (!analysis.measureField || !measureColumns.includes(analysis.measureField))) {
      setAnalysis((current) => ({ ...current, measureField: measureColumns[0] ?? '' }));
    }
  }, [analysis.measureSide, analysis.aggregation, analysis.measureField, measureColumns]);
  useEffect(() => { relationshipRequest.cancel(); setAnalysisResult(null);
  }, [analysis.dimensionSide, analysis.dimensionField, analysis.measureSide, analysis.measureField, analysis.aggregation, relationshipRequest.cancel]);
  useEffect(() => {
    relationshipRequest.cancel(); setDraft(createEmptyDraft(payload));
    setAnalysis({ dimensionSide: 'right', dimensionField: '', measureSide: 'left', measureField: '', aggregation: 'sum' });
    setPreview(null); setAnalysisResult(null);
  }, [workspaceScopeKey, relationshipRequest.cancel]);
  function updateFieldMapping(index: number, patch: Partial<DataRelationshipFieldMapping>) {
    patchDraft({ fieldMappings: draft.fieldMappings.map((mapping, itemIndex) => itemIndex === index ? { ...mapping, ...patch } : mapping) });
  }
  function addFieldMapping() {
    patchDraft({ fieldMappings: [...draft.fieldMappings, { leftField: leftColumns[0] ?? '', rightField: rightColumns[0] ?? '' }] });
  }
  function removeFieldMapping(index: number) {
    patchDraft({ fieldMappings: draft.fieldMappings.filter((_, itemIndex) => itemIndex !== index) });
  }
  function updateRelationFilter(index: number, patch: Partial<DataRelationshipFilterRule>) {
    patchDraft({ relationFilters: draft.relationFilters.map((filter, itemIndex) => itemIndex === index ? { ...filter, ...patch } : filter) });
  }
  function addRelationFilter() {
    patchDraft({ relationFilters: [...draft.relationFilters, { side: 'right', field: rightColumns[0] ?? '', operator: 'contains', value: '', enabled: true }] });
  }
  function addPreAggregationMeasure() {
    const mapped = new Set(draft.fieldMappings.map((mapping) => mapping.rightField));
    const availableFields = rightColumns.filter((column) => !mapped.has(column));
    const field = inferMeasureColumns(rightRows, rightColumns).find((column) => (
      !mapped.has(column) && rightPreAggregationFieldCapabilities[column]?.numeric
    ))
      ?? availableFields.find((column) => rightPreAggregationFieldCapabilities[column]?.numeric)
      ?? availableFields[0]
      ?? '';
    const aggregation = rightPreAggregationFieldCapabilities[field]?.numeric ? 'sum' : 'none';
    patchDraft({ preAggregationMeasures: [...draft.preAggregationMeasures, { field, aggregation, outputField: field }] });
  }
  function updatePreAggregationMeasure(index: number, patch: Partial<DataRelationshipPreAggregationMeasure>) {
    patchDraft({
      preAggregationMeasures: draft.preAggregationMeasures.map((measure, itemIndex) => itemIndex === index
        ? normalizePreAggregationMeasureForField(rightPreAggregationFieldCapabilities, { ...measure, ...patch })
        : measure),
    });
  }
  function resetDraft() {
    setDraft(createEmptyDraft(payload));
    setPreview(null);
    setAnalysisResult(null);
  }
  function editRelationship(relationship: DataRelationshipConfig, shouldOpen = true) {
    loadDraft({
      editingKey: relationship.relationKey,
      name: relationship.name,
      leftTableKey: relationship.leftTableKey,
      rightTableKey: relationship.rightTableKey,
      fieldMappings: relationship.fieldMappings.length ? relationship.fieldMappings.map((mapping) => ({ ...mapping })) : [{ leftField: '', rightField: '' }],
      relationFilters: (relationship.relationFilters ?? []).map((filter) => ({ ...filter })),
      preAggregationEnabled: Boolean(relationship.preAggregation?.enabled),
      preAggregationMeasures: (relationship.preAggregation?.measures ?? []).map((measure) => ({ ...measure })),
      joinType: relationship.joinType,
      enabled: relationship.enabled,
    }, true, shouldOpen);
  }
  function loadRelationshipEdge(edge: RelationshipGraphEdge) {
    loadDraft({
      editingKey: edge.relationship?.relationKey ?? '',
      name: edge.relationship?.name ?? `${tableName(edge.leftTableKey)}-${tableName(edge.rightTableKey)}关系`,
      leftTableKey: edge.leftTableKey,
      rightTableKey: edge.rightTableKey,
      fieldMappings: edge.fieldMappings.map((mapping) => ({ ...mapping })),
      relationFilters: (edge.relationship?.relationFilters ?? []).map((filter) => ({ ...filter })),
      preAggregationEnabled: Boolean(edge.relationship?.preAggregation?.enabled),
      preAggregationMeasures: (edge.relationship?.preAggregation?.measures ?? []).map((measure) => ({ ...measure })),
      joinType: edge.joinType,
      enabled: edge.relationship?.enabled ?? true,
    });
    Toast.info(edge.saved ? '已载入关系编辑弹窗' : '已载入候选关系，请先预览后保存');
  }
  function createRelationshipDraftFromCanvas(connection: { leftTableKey: string; leftField: string; rightTableKey: string; rightField: string }) {
    loadDraft({
      ...createEmptyDraft(payload),
      name: `${tableName(connection.leftTableKey)}-${tableName(connection.rightTableKey)}关系`,
      leftTableKey: connection.leftTableKey,
      rightTableKey: connection.rightTableKey,
      fieldMappings: [{ leftField: connection.leftField, rightField: connection.rightField }],
    });
    Toast.info('已从建模画布生成关系草案，请预览后保存');
  }
  function buildRelationshipDraft(): Omit<RelationshipSaveDraft, 'validation'> | null {
    if (!hasRelationshipDraft) {
      Toast.warning('请完整选择左右数据源和关联字段');
      return null;
    }
    return {
      relationKey: draft.editingKey || savedMatch?.relationKey || undefined,
      name: draft.name.trim() || `${tableName(draft.leftTableKey)} -> ${tableName(draft.rightTableKey)}`,
      leftTableKey: draft.leftTableKey,
      rightTableKey: draft.rightTableKey,
      fieldMappings: validFieldMappings,
      relationFilters: draft.relationFilters,
      preAggregation: draftPreAggregation,
      joinType: draft.joinType,
      enabled: draft.enabled,
    };
  }
  async function submitRelationship() {
    const relationship = buildRelationshipDraft();
    if (!relationship) return false;
    if (relationshipSaveBlocked) {
      Toast.warning('这条关联已被看板组件使用，不能直接修改字段映射或连接方式');
      return false;
    }
    if (draft.preAggregationEnabled && !draft.preAggregationMeasures.length) {
      Toast.warning('启用右表预聚合后，至少添加一个字段');
      return false;
    }
    const saved = await onSave({
      ...relationship,
      validation: preview ? createRelationshipValidation(preview) : preservedValidation ?? { status: 'draft' },
    });
    if (!saved) return false;
    if (previewValidationIssues.length) Toast.warning(`关系仅保存为草案：${previewValidationIssues.join('；')}`);
    return true;
  }
  async function saveRelationshipAsNew() {
    const relationship = buildRelationshipDraft();
    if (!relationship) return false;
    if (draft.preAggregationEnabled && !draft.preAggregationMeasures.length) {
      Toast.warning('启用右表预聚合后，至少添加一个字段');
      return false;
    }
    return onSave({
      ...relationship,
      relationKey: undefined,
      name: `${relationship.name}（新关系）`,
      validation: preview ? createRelationshipValidation(preview) : { status: 'draft' },
    });
  }
  async function migrateRelationshipWidgets() {
    const relationship = buildRelationshipDraft();
    if (!relationship || !relationshipSaveBlocked) return false;
    if (!preview || !previewValidationPassed) {
      Toast.warning('迁移前请先预览并通过行数膨胀与金额对账校验');
      return false;
    }
    if (!relationshipMigrationCompatible) {
      Toast.warning('存在不兼容组件，请先按提示调整组件字段，或另存为新关系');
      return false;
    }
    return onSave({
      ...relationship,
      force: true,
      migrateWidgets: true,
      validation: createRelationshipValidation(preview),
    });
  }

  function runRequest<T>(kind: RequestKind, execute: (options: ScopedRequestOptions) => Promise<T>, apply: (result: T) => void, fallback: string, success = '') {
    return relationshipRequest.run(getPayloadRequestScope(payload), execute, (result) => {
      apply(result);
      if (success) Toast.success(success);
    }, fallback, (busy) => setActiveRequest(busy ? kind : null));
  }

  async function runPreview() {
    const relationship = buildRelationshipDraft();
    if (!relationship) return;
    await runRequest('preview',
      (options) => previewRelationship({ ...relationship, limit: 20 }, options),
      (response) => setPreview(response.relationshipPreview),
      '预览关系失败',
      '已生成关联预览');
  }
  async function runRelationshipAnalysis() {
    const relationship = buildRelationshipDraft();
    if (!relationship) return;
    if (!draft.enabled || savedMatch?.enabled === false) { Toast.warning('关系已停用，请先启用'); return; }
    if (!analysis.dimensionField) {
      Toast.warning('请选择分组维度字段');
      return;
    }
    if (analysis.aggregation !== 'count' && !analysis.measureField) {
      Toast.warning('请选择指标字段');
      return;
    }
    await runRequest('analysis',
      (options) => queryRelationship({
        ...relationship,
        groupFields: [{ side: analysis.dimensionSide, field: analysis.dimensionField }],
        measure: analysis.aggregation === 'count' ? null : { side: analysis.measureSide, field: analysis.measureField },
        aggregation: analysis.aggregation,
        limit: 20,
      }, options),
      (response) => setAnalysisResult(response.relationshipQuery),
      '跨表分析失败',
      '已生成跨表分析');
  }
  async function createRelationshipWidget(model: DataRelationshipConfig) {
    if (!model.enabled || getRelationshipValidationState(payload, model) !== 'validated') {
      editRelationship(model);
      Toast.warning(model.enabled ? '请先完成关系预览验证' : '关系已停用，请先启用');
      return;
    }
    function pickField(side: 'left' | 'right', numeric = false) {
      const tableKey = model[`${side}TableKey`];
      const columns = payload.tableColumns[tableKey] ?? [];
      const candidates = numeric ? inferMeasureColumns(payload.tableData[tableKey] ?? [], columns) : inferDimensionColumns(columns);
      const mapped = new Set(model.fieldMappings.map((mapping) => mapping[`${side}Field`]));
      const field = candidates.find((column) => !mapped.has(column));
      return field ? { side, field } : null;
    }
    const dimension = pickField('right') ?? pickField('left');
    const groupFields = dimension ? [dimension] : [];
    const measure = pickField('left', true) ?? pickField('right', true);
    const aggregation: RelationshipAggregation = measure ? 'sum' : 'count';
    await runRequest('widget',
      (options) => queryRelationship({ ...model, groupFields, measure, aggregation, limit: 12 }, options),
      (response) => onAddAnalysisWidget(createRelationshipAnalysisWidget(payload, model, response.relationshipQuery, { type: groupFields.length ? 'bar' : 'metric' })),
      '生成跨表图表失败');
  }
  function addAnalysisToDashboard() {
    if (!analysisResult) {
      Toast.warning('请先运行一次跨表分析');
      return;
    }
    const relationship = buildRelationshipDraft();
    if (!relationship) return;
    const query = {
      leftTableKey: draft.leftTableKey,
      rightTableKey: draft.rightTableKey,
      fieldMappings: relationship.fieldMappings,
      relationFilters: relationship.relationFilters,
      preAggregation: relationship.preAggregation,
      joinType: draft.joinType,
      groupFields: analysisResult.groups.map((item) => ({ side: item.side, field: item.field })),
      measure: analysisResult.measure ? { side: analysisResult.measure.side, field: analysisResult.measure.field } : null,
      aggregation: analysisResult.aggregation,
    };
    const savedRelationship = findSavedRelationshipForQuery(payload, query);
    if (!savedRelationship || !savedRelationship.enabled || getRelationshipValidationState(payload, savedRelationship) !== 'validated') {
      Toast.warning('请先预览关系并保存验证结果，再加入仪表盘');
      return;
    }
    const widgetRelationship = {
      ...query,
      relationKey: savedRelationship.relationKey,
      relationName: savedRelationship.name,
    };
    onAddAnalysisWidget(createRelationshipAnalysisWidget(payload, widgetRelationship, analysisResult, {
      type: 'bar',
      title: `${analysisResult.groups[0]?.outputName || analysis.dimensionField} / ${analysisResult.metricName}`,
      subtitle: `${tableName(draft.leftTableKey)} -> ${tableName(draft.rightTableKey)}`,
    }));
  }

  return [
    draft,
    analysis,
    preview,
    analysisResult,
    activeRequest === 'preview',
    activeRequest === 'analysis' || activeRequest === 'widget',
    leftColumns,
    rightColumns,
    rightPreAggregationFieldCapabilities,
    dimensionColumns,
    measureColumns,
    validFieldMappings,
    previewValidationIssues,
    previewValidationPassed,
    hasActiveRelationshipDraft,
    savedMatch,
    draftUsageItems,
    originalEditingUsageItems,
    originalEditingUsageNames,
    relationshipMigrationItems,
    relationshipMigrationCompatible,
    relationshipSaveBlocked,
    relationshipImpactTone,
    tableName,
    (name: string) => patchDraft({ name }),
    (enabled: boolean) => patchDraft({ enabled }),
    (leftTableKey: string) => patchDraft({
      leftTableKey,
      fieldMappings: [preferredRelationshipMapping(payload, leftTableKey, draft.rightTableKey)],
    }),
    (rightTableKey: string) => patchDraft({
      rightTableKey,
      fieldMappings: [preferredRelationshipMapping(payload, draft.leftTableKey, rightTableKey)],
      relationFilters: [],
      preAggregationMeasures: [],
    }),
    (preAggregationEnabled: boolean) => patchDraft({ preAggregationEnabled }),
    (joinType: DataRelationshipJoinType) => patchDraft({ joinType }),
    updateFieldMapping,
    addFieldMapping,
    removeFieldMapping,
    updateRelationFilter,
    addRelationFilter,
    (index: number) => patchDraft({ relationFilters: draft.relationFilters.filter((_, itemIndex) => itemIndex !== index) }),
    addPreAggregationMeasure,
    updatePreAggregationMeasure,
    (index: number) => patchDraft({ preAggregationMeasures: draft.preAggregationMeasures.filter((_, itemIndex) => itemIndex !== index) }),
    (patch: Partial<AnalysisState>) => setAnalysis((current) => ({ ...current, ...patch })),
    resetDraft,
    editRelationship,
    loadRelationshipEdge,
    createRelationshipDraftFromCanvas,
    submitRelationship,
    saveRelationshipAsNew,
    migrateRelationshipWidgets,
    runPreview,
    runRelationshipAnalysis,
    createRelationshipWidget,
    addAnalysisToDashboard,
  ] as const;
}
