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
  confirmedRelationshipWidgets,
  querySignature,
  findSavedRelationshipForQuery,
  getRelationshipValidationState,
  relationshipDefinitionSignature,
  relationshipUsageDashboardNames,
  type RelationshipGraphEdge,
  type RelationshipUsageReader,
} from './metadataImpact';
import { enrichmentSubject } from './relationshipModel';
import { previewRelationship, queryRelationship } from './relationshipApi';
import { createRelationshipValidation, getRelationshipValidationIssues } from './relationshipValidation';
import type {
  DashboardDataPayload,
  DashboardWidget,
  DataRelationshipConfig,
  RelationshipSaveDraft,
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

export type FieldPair = DataRelationshipFieldMapping & { leftTableKey: string; rightTableKey: string };
type DraftState = {
  pendingPair?: FieldPair;
  autoMapping?: boolean;
  selectedMapping?: number;
  editingKey: string;
  baseRevision?: string;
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

function createEmptyDraft(): DraftState {
  return {
    editingKey: '',
    name: '',
    leftTableKey: '',
    rightTableKey: '',
    fieldMappings: [{ leftField: '', rightField: '' }],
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
  const [draft, setDraft] = useState<DraftState>(createEmptyDraft);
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
    draft.leftTableKey && draft.rightTableKey && draft.leftTableKey !== draft.rightTableKey && draft.fieldMappings.length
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
  const matches = hasActiveRelationshipDraft ? payload.config.relationships.filter(
    r => r.fieldMappings?.length && querySignature(r) === draftSignature,
  ) : [];
  const savedMatch = matches.find(r => r.relationKey === draft.editingKey) ?? matches[0];
  const draftUsageItems = hasActiveRelationshipDraft ? readUsage(draftSignature, savedMatch?.relationKey) : [];
  const originalEditingEdge = draft.editingKey
    ? relationshipGraphEdges.find((edge) => edge.relationship?.relationKey === draft.editingKey)
    : undefined;
  const originalEditingUsageItems = originalEditingEdge?.usedWidgets ?? [];
  const originalEditingUsageNames = relationshipUsageDashboardNames(originalEditingUsageItems);
  const relationshipSignatureChanged = Boolean(
    draft.editingKey && originalEditingEdge?.relationship && hasActiveRelationshipDraft
    && querySignature(originalEditingEdge.relationship) !== draftSignature,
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
      joinType: draft.joinType,
    },
    rightPreAggregationFieldCapabilities,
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
    relationshipRequest.cancel();
    setPreview(null);
    setAnalysisResult(null);
  }, [draft.leftTableKey, draft.rightTableKey, draft.fieldMappings, draft.relationFilters, draft.preAggregationEnabled, draft.preAggregationMeasures, draft.joinType, relationshipRequest.cancel]);
  useEffect(() => {
    if (!dimensionColumns.includes(analysis.dimensionField) && analysis.dimensionField !== (dimensionColumns[0] ?? '')) {
      setAnalysis((current) => ({ ...current, dimensionField: dimensionColumns[0] ?? '' }));
    }
  }, [analysis.dimensionSide, analysis.dimensionField, dimensionColumns]);
  useEffect(() => {
    if (analysis.aggregation !== 'count' && !measureColumns.includes(analysis.measureField) && analysis.measureField !== (measureColumns[0] ?? '')) {
      setAnalysis((current) => ({ ...current, measureField: measureColumns[0] ?? '' }));
    }
  }, [analysis.measureSide, analysis.aggregation, analysis.measureField, measureColumns]);
  useEffect(() => { relationshipRequest.cancel(); setAnalysisResult(null);
  }, [analysis.dimensionSide, analysis.dimensionField, analysis.measureSide, analysis.measureField, analysis.aggregation, relationshipRequest.cancel]);
  useEffect(() => {
    relationshipRequest.cancel(); setDraft(createEmptyDraft());
    setAnalysis({ dimensionSide: 'right', dimensionField: '', measureSide: 'left', measureField: '', aggregation: 'sum' });
    setPreview(null); setAnalysisResult(null);
  }, [workspaceScopeKey, relationshipRequest.cancel]);
  function updateFieldMapping(index: number, patch: Partial<DataRelationshipFieldMapping>) {
    patchDraft({ autoMapping: false, fieldMappings: draft.fieldMappings.map((mapping, itemIndex) => itemIndex === index ? { ...mapping, ...patch } : mapping) });
  }
  function addFieldMapping(field?: string) {
    patchDraft({ autoMapping: false, fieldMappings: [...draft.fieldMappings, { leftField: field ?? leftColumns[0] ?? '', rightField: field ?? rightColumns[0] ?? '' }] });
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
    const used = new Set(draft.preAggregationMeasures.map((measure) => measure.field));
    const field = rightColumns.find((column) => !mapped.has(column) && !used.has(column)) ?? '';
    if (field) patchDraft({ preAggregationMeasures: [...draft.preAggregationMeasures, { field, aggregation: 'none', outputField: field }] });

  }
  function updatePreAggregationMeasure(index: number, patch: Partial<DataRelationshipPreAggregationMeasure>) {
    patchDraft({
      preAggregationMeasures: draft.preAggregationMeasures.map((measure, itemIndex) => itemIndex === index
        ? normalizePreAggregationMeasureForField(rightPreAggregationFieldCapabilities, { ...measure, ...patch })
        : measure),
    });
  }
  function resetDraft() {
    setDraft(createEmptyDraft());
    setPreview(null);
    setAnalysisResult(null);
  }
  function editRelationship(relationship: DataRelationshipConfig, shouldOpen = true) {
    loadDraft({
      editingKey: relationship.relationKey,
      baseRevision: relationship.relationshipRevision,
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
      baseRevision: edge.relationship?.relationshipRevision,
      name: edge.relationship?.name ?? '',
      leftTableKey: edge.leftTableKey,
      rightTableKey: edge.rightTableKey,
      fieldMappings: edge.fieldMappings.map((mapping) => ({ ...mapping })),
      relationFilters: (edge.relationship?.relationFilters ?? []).map((filter) => ({ ...filter })),
      preAggregationEnabled: Boolean(edge.relationship?.preAggregation?.enabled),
      preAggregationMeasures: (edge.relationship?.preAggregation?.measures ?? []).map((measure) => ({ ...measure })),
      joinType: edge.joinType,
      enabled: edge.relationship?.enabled ?? true,
    });
    if (!edge.saved) Toast.info('已载入候选关系，请先预览后保存');
  }
  function createRelationshipDraftFromCanvas(pair: FieldPair, fresh = false) {
    if (fresh) {
      loadDraft({ ...createEmptyDraft(), pendingPair: pair });
      return;
    }
    const tables = [pair.leftTableKey, pair.rightTableKey];
    if ([draft.leftTableKey, draft.rightTableKey].some((key) => key && !tables.includes(key))) {
      Toast.warning('请先完成当前草案再连接其他表');
      openEditor();
      return;
    }
    if (!draft.leftTableKey && !draft.rightTableKey) {
      patchDraft({ pendingPair: pair });
    } else {
      const target = draft.leftTableKey || tables.find((key) => key !== draft.rightTableKey)!;
      const reverse = target !== pair.leftTableKey;
      const mapping = { leftField: reverse ? pair.rightField : pair.leftField, rightField: reverse ? pair.leftField : pair.rightField };
      const mappings = draft.autoMapping ? [] : draft.fieldMappings.filter((item) => item.leftField && item.rightField);
      const index = mappings.findIndex((item) => item.leftField === mapping.leftField && item.rightField === mapping.rightField);
      patchDraft({ autoMapping: false, leftTableKey: target, rightTableKey: tables.find((key) => key !== target)!, fieldMappings: index < 0 ? [...mappings, mapping] : mappings, selectedMapping: index < 0 ? mappings.length : index });
    }
    openEditor();
  }
  function chooseTable(side: 'left' | 'right', key: string) {
    const pair = draft.pendingPair;
    if (pair && key) {
      const reverse = side === 'left' ? key === pair.rightTableKey : key === pair.leftTableKey;
      patchDraft({ leftTableKey: reverse ? pair.rightTableKey : pair.leftTableKey, rightTableKey: reverse ? pair.leftTableKey : pair.rightTableKey,
        fieldMappings: [{ leftField: reverse ? pair.rightField : pair.leftField, rightField: reverse ? pair.leftField : pair.rightField }], pendingPair: undefined, selectedMapping: 0 });
      return;
    }
    const leftTableKey = side === 'left' ? key : draft.leftTableKey;
    const rightTableKey = side === 'right' ? key : draft.rightTableKey;
    patchDraft({ autoMapping: true, leftTableKey, rightTableKey, fieldMappings: [preferredRelationshipMapping(payload, leftTableKey, rightTableKey)],
      ...(side === 'right' ? { relationFilters: [], preAggregationMeasures: [] } : {}) });
  }
  function buildRelationshipDraft(): Omit<RelationshipSaveDraft, 'validation'> | null {
    if (!hasRelationshipDraft) {
      Toast.warning('请选定两表和匹配字段');
      return null;
    }
    return {
      relationKey: draft.editingKey || savedMatch?.relationKey || undefined,
      expectedRelationshipRevision: draft.editingKey ? draft.baseRevision : savedMatch?.relationshipRevision,
      name: draft.name.trim() || enrichmentSubject(tableName(draft.leftTableKey), draftPreAggregation?.measures),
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
    if (!draft.editingKey && matches.length > 1) {
      Toast.warning('已有多条相同条件的关系，请从列表选中要修改的关系');
      return false;
    }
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
      expectedRelationshipRevision: undefined,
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
      confirmedWidgets: confirmedRelationshipWidgets(payload, originalEditingUsageItems),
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
    const { relationKey: _key, expectedRelationshipRevision: _base, ...definition } = relationship;
    await runRequest('preview',
      (options) => previewRelationship({ ...definition, limit: 20 }, options),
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
      relationKey: relationship.relationKey,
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
    (key: string) => chooseTable('left', key),
    (key: string) => chooseTable('right', key),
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
