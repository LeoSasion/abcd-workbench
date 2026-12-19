import { isWorkspaceTableModule } from './workspaceNavigation';
import { DependentViews } from './DependentViews';
import { useStudio } from './InterfaceMode';
import { dashboardDataRevision } from './dashboardMetricValue';
import { PreviewComparison } from './studio/PreviewComparison';
import { lazy, Suspense, useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconArrowLeft, IconBranch, IconEyeOpened, IconPlus, IconRefresh, IconSaveStroked } from '@douyinfe/semi-icons';
import { formatCompactNumber } from './dashboardModel';
import { AppDialogFrame } from './AppDialogFrame';
import { buildWorkspaceRelationshipGraphs, getRelationshipValidationState, querySignature, type RelationshipEdgeUsageItem, type RelationshipGraphEdge } from './metadataImpact';
import { RelationshipAnalysisPanel, RelationshipPreviewPanel } from './RelationshipAnalysisPanels';
import { RelationshipGraphView, RelationshipNavigator, filterRelationshipEdges, type RelationshipEdgeFilter } from './RelationshipGraphView';
import { resolveCanvasReference } from './relationshipCanvasModel';
import { TalentRelationshipSection } from './TalentRelationshipSection';
import { enrichmentSubject, relationshipJoinTypeDescription, relationshipQualityClass } from './relationshipModel';
import { recommendRelationships } from './relationshipApi';
import type { DashboardDataPayload, DashboardWidget, DataRelationshipConfig, RelationshipSaveDraft, RelationshipRecommendation } from './types';
import { isActiveOperationStatus } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { useRelationshipWorkbenchController } from './useRelationshipWorkbenchController';
import { getPayloadRequestScope, getPayloadRequestScopeKey, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
const RelationshipDraftEditor = lazy(() => import('./RelationshipDraftEditor').then((m) => ({ default: m.RelationshipDraftEditor })));
const FieldEquivalence = lazy(() => import('./FieldEquivalence'));
export function RelationshipWorkspace({
  payload,
  focusRelation, onFocused,
  readOnly = false,
  onSave,
  onDelete,
  onImport,
  onAddAnalysisWidget,
  onOpenRelationshipUsage,
  onRecommendations,
  relationshipNavigatorHost,
}: {
  payload: DashboardDataPayload;
  focusRelation?: string; onFocused?: (key: string) => void;
  readOnly?: boolean;
  onSave: (relationship: RelationshipSaveDraft, onConflict?: (message: string) => void) => Promise<boolean>;
  onDelete: (relationship: DataRelationshipConfig) => void | Promise<void>;
  onImport: () => void;
  onAddAnalysisWidget: (widget: DashboardWidget) => void;
  onOpenRelationshipUsage: (usage: RelationshipEdgeUsageItem) => void;
  onRecommendations: (scope: WorkspaceRequestScope, recommendations: RelationshipRecommendation[]) => void;
  relationshipNavigatorHost: HTMLDivElement | null;
}) {
  const recommendationRequest = useOperationRequest('relationship-recommendation');
  const recommendationBusy = isActiveOperationStatus(recommendationRequest.status);
  const tableModules = useMemo(() => (
    payload.config.navigation.filter(isWorkspaceTableModule)
  ), [payload.config.navigation]);
  const referenceSources = useMemo(
    () => (payload.config.referenceSources ?? []).filter((source) => source.exists),
    [payload.config.referenceSources],
  );
  const [showRelationshipTrial, setShowRelationshipTrial] = useState(false);
  const [saveConflict, setSaveConflict] = useState('');
  const [viewImpact, setViewImpact] = useState<RelationshipSaveDraft>();
  const [showRelationshipCreateDialog, setShowRelationshipCreateDialog] = useState(false);
  const [relationshipCreateSaving, setRelationshipCreateSaving] = useState(false);
  const [equivalence, setEquivalence] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [selectedRelationshipEdgeKey, setSelectedRelationshipEdgeKey] = useState('');
  const [relationshipEdgeSearch, setRelationshipEdgeSearch] = useState('');
  const [relationshipEdgeFilter, setRelationshipEdgeFilter] = useState<RelationshipEdgeFilter>('priority');
  const deferredRelationshipEdgeSearch = useDeferredValue(relationshipEdgeSearch.trim().toLocaleLowerCase('zh-CN'));
  const relationshipSaveLockRef = useRef(false);
  const [showTalentRelationshipBuilder, setShowTalentRelationshipBuilder] = useState(false);
  const [talentEditingRelationKey, setTalentEditingRelationKey] = useState<string | null>(null);
  const [talentDraftConnection, setTalentDraftConnection] = useState<{ tableKey: string; sourceField: string } | null>(null);
  const [recommendationsGenerated, setRecommendationsGenerated] = useState(false);
  const studio = useStudio();
  const workspaceScopeKey = getPayloadRequestScopeKey(payload);
  const talentRelationships = (payload.config.relationships ?? []).filter((relationship) => (
    relationship.leftTableKey === '达人映射' || relationship.rightTableKey === '达人映射'
  ));
  const analyticalPayload = useMemo<DashboardDataPayload>(() => ({
    ...payload,
    config: {
      ...payload.config,
      relationships: (payload.config.relationships ?? []).filter((relationship) => (
        relationship.leftTableKey !== '达人映射' && relationship.rightTableKey !== '达人映射'
      )),
      relationshipRecommendations: (payload.config.relationshipRecommendations ?? []).filter((recommendation) => (
        recommendation.leftTableKey !== '达人映射' && recommendation.rightTableKey !== '达人映射'
      )),
    },
  }), [payload]);
  const { relationshipGraphEdges, referenceGraphEdges, readUsage } = useMemo(
    () => buildWorkspaceRelationshipGraphs(payload, analyticalPayload, referenceSources),
    [payload, analyticalPayload, referenceSources],
  );
  const canBuildAnalyticalRelationship = tableModules.length >= 2;
  const showRelationshipGraph = canBuildAnalyticalRelationship || referenceSources.length > 0;
  const canBuildTalentRelationship = tableModules.length >= 1 && payload.config.preferences?.talentPluginEnabled !== false;
  const showTalentRelationshipAssets = canBuildTalentRelationship || talentRelationships.length > 0;
  useEffect(() => {
    setEquivalence(false); setDrawing(false);
    setViewImpact(undefined);
    setShowRelationshipTrial(false);
    setShowRelationshipCreateDialog(false);
    setShowTalentRelationshipBuilder(false);
    setTalentEditingRelationKey(null);
    setTalentDraftConnection(null);
    setSelectedRelationshipEdgeKey('');
    setRelationshipEdgeSearch('');
    setRelationshipEdgeFilter('priority');
    setRecommendationsGenerated(false);
    recommendationRequest.abandon();
  }, [workspaceScopeKey, recommendationRequest.abandon]);
  function openRelationshipEditor() {
    setSaveConflict('');
    setDrawing(false); setEquivalence(false);
    setShowRelationshipTrial(false);
    setShowTalentRelationshipBuilder(false);
    setTalentDraftConnection(null);
    setShowRelationshipCreateDialog(true);
  }
  const [
    { pendingPair, selectedMapping, editingKey, name, leftTableKey, rightTableKey, fieldMappings, relationFilters, preAggregationEnabled, preAggregationMeasures, joinType, enabled, touched: relationshipDraftTouched },
    { dimensionSide: analysisDimensionSide, dimensionField: analysisDimensionField, measureSide: analysisMeasureSide, measureField: analysisMeasureField, aggregation: analysisAggregation },
    preview,
    analysisResult,
    previewLoading,
    analysisLoading,
    leftColumns,
    rightColumns,
    rightPreAggregationFieldCapabilities,
    dimensionColumns,
    measureColumns,
    validFieldMappings,
    previewValidationIssues,
    previewValidationPassed,
    hasActiveRelationshipDraft,
    matchingSavedRelationship,
    draftUsageItems,
    originalEditingUsageItems,
    originalEditingUsageNames,
    relationshipMigrationItems,
    relationshipMigrationCompatible,
    relationshipSaveBlocked,
    relationshipImpactTone,
    tableName,
    setName,
    setEnabled,
    setLeftTableKey,
    setRightTableKey,
    setPreAggregationEnabled,
    setJoinType,
    updateFieldMapping,
    addFieldMapping,
    removeFieldMapping,
    updateRelationFilter,
    addRelationFilter,
    removeRelationFilter,
    addPreAggregationMeasure,
    updatePreAggregationMeasure,
    removePreAggregationMeasure,
    setAnalysis,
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
  ] = useRelationshipWorkbenchController({
    payload: analyticalPayload, workspaceScopeKey,
    relationshipGraphEdges, readUsage,
    onSave: async value => {
      const saved = payload.config.relationships.find(r => r.relationKey === value.relationKey);
      if (saved?.dependentViews?.length && (saved.enabled !== value.enabled || querySignature(saved) !== querySignature(value))) {
        setViewImpact({ ...value, confirmedViews: saved.dependentViews });
        return false;
      }
      return onSave(value, setSaveConflict);
    },
    onAddAnalysisWidget,
    openEditor: openRelationshipEditor,
  });
  const relationshipAnalysisReady = enabled && matchingSavedRelationship?.enabled !== false
    && (previewValidationPassed || Boolean(matchingSavedRelationship
      && getRelationshipValidationState(analyticalPayload, matchingSavedRelationship) === 'validated'));
  const validationPreserveSource = matchingSavedRelationship
    && (!editingKey || matchingSavedRelationship.relationKey === editingKey) ? matchingSavedRelationship : undefined;
  const relationshipValidationWillBePreserved = !preview && Boolean(validationPreserveSource
    && getRelationshipValidationState(analyticalPayload, validationPreserveSource) === 'validated');
  const relationshipDialogTitle = editingKey ? '编辑关联' : relationshipDraftTouched ? '确认关联' : '新建关联';
  const referenceEdgeKeys = useMemo(() => new Set(referenceGraphEdges.map((edge) => edge.key)), [referenceGraphEdges]);
  const navigableRelationshipEdges = useMemo(() => Array.from(
    new Map([...relationshipGraphEdges, ...referenceGraphEdges].map((edge) => [edge.key, edge])).values(),
  ), [referenceGraphEdges, relationshipGraphEdges]);
  const relationshipTableName = useCallback((tableKey: string) => (
    tableModules.find((module) => module.tableKey === tableKey)?.name
      ?? referenceSources.find((source) => source.tableKey === tableKey)?.name
      ?? tableKey
  ), [referenceSources, tableModules]);
  function openCanvasRelationshipEdge(edge: RelationshipGraphEdge) {
    const referenceSource = referenceSources.find((source) => (
      source.tableKey === edge.leftTableKey || source.tableKey === edge.rightTableKey
    ));
    if (!referenceSource) {
      loadRelationshipEdge(edge);
      return;
    }
    if (referenceSource.tableKey !== '达人映射' || !edge.relationship?.relationKey) {
      Toast.warning('该系统引用需要使用对应的专用配置入口');
      return;
    }
    setShowRelationshipTrial(false);
    setShowRelationshipCreateDialog(false);
    setTalentDraftConnection(null);
    setTalentEditingRelationKey(edge.relationship.relationKey);
    setShowTalentRelationshipBuilder(true);
  }
  function openCanvasDraftConnection(connection: { leftTableKey: string; leftField: string; rightTableKey: string; rightField: string }) {
    const target = resolveCanvasReference(connection, referenceSources, referenceGraphEdges);
    if (!target) { createRelationshipDraftFromCanvas(connection, !drawing); return; }
    if ('existing' in target) { openCanvasRelationshipEdge(target.existing); return; }
    if ('error' in target) { Toast.warning(target.error); return; }
    setShowRelationshipTrial(false);
    setShowRelationshipCreateDialog(false);
    setTalentEditingRelationKey(null);
    setTalentDraftConnection(target);
    setShowTalentRelationshipBuilder(true);
  }
  const visibleRelationshipEdges = useMemo(() => filterRelationshipEdges(
    navigableRelationshipEdges, relationshipEdgeFilter, referenceEdgeKeys, relationshipTableName, deferredRelationshipEdgeSearch,
  ), [navigableRelationshipEdges, relationshipEdgeFilter, referenceEdgeKeys, relationshipTableName, deferredRelationshipEdgeSearch]);
  const activeRelationshipEdge = visibleRelationshipEdges.find((edge) => edge.key === selectedRelationshipEdgeKey) ?? visibleRelationshipEdges[0];
  const activeRelationshipEdgeKey = activeRelationshipEdge?.key ?? '';
  useEffect(() => {
    if (activeRelationshipEdgeKey !== selectedRelationshipEdgeKey) setSelectedRelationshipEdgeKey(activeRelationshipEdgeKey);
  }, [activeRelationshipEdgeKey, selectedRelationshipEdgeKey]);
  useEffect(() => {
    if (!focusRelation) return;
    const edge = navigableRelationshipEdges.find(item => item.relationship?.relationKey === focusRelation);
    if (edge) {
      setRelationshipEdgeFilter('all');
      setSelectedRelationshipEdgeKey(edge.key);
    }
    onFocused?.('');
  }, [focusRelation, navigableRelationshipEdges, onFocused]);
  function selectRelationshipEdge(edgeKey: string) {
    setSelectedRelationshipEdgeKey(edgeKey);
    setShowRelationshipTrial(false);
  }
  const relationshipNavigator = relationshipNavigatorHost ? createPortal(
    <><div className="relationship-page-tabs" role="group" aria-label="关联建模栏目">
      <button type="button" aria-pressed={!equivalence} onClick={() => setEquivalence(false)}>关系列表</button>
      <button type="button" aria-pressed={equivalence} onClick={() => setEquivalence(true)}>字段等价</button>
    </div>{!equivalence && <RelationshipNavigator
      edges={visibleRelationshipEdges}
      totalCount={navigableRelationshipEdges.length}
      referenceEdgeKeys={referenceEdgeKeys}
      selectedEdgeKey={activeRelationshipEdgeKey}
      search={relationshipEdgeSearch}
      filter={relationshipEdgeFilter}
      tableName={relationshipTableName}
      onSearchChange={setRelationshipEdgeSearch}
      onFilterChange={setRelationshipEdgeFilter}
      onSelectEdge={selectRelationshipEdge}
    />}</>,
    relationshipNavigatorHost,
  ) : null;
  const relationshipImpactItems = hasActiveRelationshipDraft ? [
    `涉及数据源：${tableName(leftTableKey)}、${tableName(rightTableKey)}`,
    `字段映射（全部同时满足）：${validFieldMappings.map((mapping) => `${mapping.leftField} = ${mapping.rightField}`).join('；')}`,
    editingKey
      ? `会更新现有关系：${name.trim() || editingKey}`
      : matchingSavedRelationship
        ? '会更新同一条已保存关系，不新增重复关系。'
        : '会新增一条模型关系，后续看板和跨表分析可复用。',
    originalEditingUsageItems.length
      ? `原关系正在被 ${originalEditingUsageNames.length} 个看板 / ${originalEditingUsageItems.length} 个组件使用。`
      : draftUsageItems.length
        ? `当前已有组件使用同一关系：${draftUsageItems.slice(0, 3).map((item) => `${item.dashboardName}.${item.title}`).join('、')}${draftUsageItems.length > 3 ? ' 等' : ''}`
        : '当前还没有看板组件使用这条关联。',
    relationshipSaveBlocked
      ? '已有组件使用此规则。修改匹配或取值时，可迁移组件或另存规则。'
      : originalEditingUsageItems.length
        ? '可更新名称或启用状态，已有组件将继续使用此规则。'
        : joinType === 'inner'
          ? '内连接查询会过滤未匹配行，保存前建议确认是否符合分析口径。'
          : relationshipJoinTypeDescription(joinType, tableName(leftTableKey), tableName(rightTableKey)),
  ] : ['先从上方候选线载入关系，或手动选择左右数据源和字段。'];
  function openRelationshipCreateDialog() {
    setSaveConflict(''); setEquivalence(false); setDrawing(false);
    resetDraft();
    setShowRelationshipTrial(false);
    setShowTalentRelationshipBuilder(false);
    setTalentDraftConnection(null);
    setShowRelationshipCreateDialog(true);
  }
  function closeRelationshipCreateDialog() { setShowRelationshipCreateDialog(false); resetDraft(); }
  async function runRelationshipSave(operation: () => Promise<boolean>) {
    if (relationshipSaveLockRef.current) return;
    relationshipSaveLockRef.current = true;
    setRelationshipCreateSaving(true);
    try {
      if (await operation()) {
        setShowRelationshipCreateDialog(false);
        resetDraft();
      }
    } finally {
      relationshipSaveLockRef.current = false;
      setRelationshipCreateSaving(false);
    }
  }
  const saveRelationshipEditorDraft = () => runRelationshipSave(submitRelationship);
  const saveRelationshipEditorAsNew = () => runRelationshipSave(saveRelationshipAsNew);
  const saveRelationshipEditorMigration = () => runRelationshipSave(migrateRelationshipWidgets);
  const relationshipEditor = (
    <RelationshipDraftEditor
      editingKey={editingKey} enabled={enabled} onEnabledChange={setEnabled}
      name={name} onNameChange={setName} namePlaceholder={leftTableKey ? enrichmentSubject(tableName(leftTableKey), preAggregationEnabled ? preAggregationMeasures : []) : '选择目标表'}
      pendingMatch={pendingPair && `${tableName(pendingPair.leftTableKey)}.${pendingPair.leftField} ↔ ${tableName(pendingPair.rightTableKey)}.${pendingPair.rightField}`} selectedMapping={selectedMapping}
      tableModules={pendingPair ? tableModules.filter((item) => [pendingPair.leftTableKey, pendingPair.rightTableKey].includes(item.tableKey)) : tableModules} leftTableKey={leftTableKey} rightTableKey={rightTableKey}
      onLeftTableChange={setLeftTableKey} onRightTableChange={setRightTableKey} onMatch={createRelationshipDraftFromCanvas}
      fieldMappings={fieldMappings} leftColumns={leftColumns} rightColumns={rightColumns}
      rightPreAggregationFieldCapabilities={rightPreAggregationFieldCapabilities}
      onAddFieldMapping={addFieldMapping} onUpdateFieldMapping={updateFieldMapping} onRemoveFieldMapping={removeFieldMapping}
      relationFilters={relationFilters} onAddRelationFilter={addRelationFilter} onUpdateRelationFilter={updateRelationFilter} onRemoveRelationFilter={removeRelationFilter}
      preAggregationEnabled={preAggregationEnabled} onPreAggregationEnabledChange={setPreAggregationEnabled}
      preAggregationMeasures={preAggregationMeasures} onAddPreAggregationMeasure={addPreAggregationMeasure}
      onUpdatePreAggregationMeasure={updatePreAggregationMeasure} onRemovePreAggregationMeasure={removePreAggregationMeasure}
      joinType={joinType} onJoinTypeChange={setJoinType} impactTone={relationshipImpactTone} saveBlocked={relationshipSaveBlocked && !saveConflict}
      editingUsageItems={originalEditingUsageItems} editingUsageDashboardCount={originalEditingUsageNames.length}
      migrationItems={relationshipMigrationItems} migrationReady={previewValidationPassed && relationshipMigrationCompatible}
      impactItems={relationshipImpactItems} onOpenUsage={onOpenRelationshipUsage}
      busy={previewLoading || relationshipCreateSaving}
      onSaveAsNew={() => void saveRelationshipEditorAsNew()} onMigrateWidgets={() => void saveRelationshipEditorMigration()}
    />
  );
  async function runRelationshipRecommendation() {
    const requestScope = getPayloadRequestScope(payload);
    if (recommendationBusy || !canBuildAnalyticalRelationship || !requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = recommendationRequest.begin(requestScope);
    try {
      const result = await recommendRelationships(
        { limit: 40 },
        { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope },
      );
      if (!recommendationRequest.canPublish(lease)) return;
      onRecommendations(requestScope, result.relationshipRecommendations);
      setRecommendationsGenerated(true);
      recommendationRequest.complete(lease, result.operation);
      const count = result.relationshipRecommendations.length;
      Toast.success(`${count ? `已生成 ${count} 条新候选` : '没有新的关系候选'}；已保存关系已排除`);
    } catch (error) {
      if (!recommendationRequest.canPublish(lease)) return;
      recommendationRequest.fail(lease, error, '关系候选推荐失败');
      Toast.error(error instanceof Error ? error.message : '关系候选推荐失败');
    }
  }
  const relationshipContextStrip = (
    <WorkspaceContextStrip
      className="relationship-context-strip"
      ariaLabel="关联建模概况"
      summary={[
        { label: '数据源', value: tableModules.length },
        { label: '已保存', value: analyticalPayload.config.relationships.length },
        { label: '待评估', value: recommendationsGenerated ? relationshipGraphEdges.filter((edge) => !edge.saved).length : '未运行' },
        { label: '优先确认', value: recommendationsGenerated ? relationshipGraphEdges.filter((edge) => !edge.saved && relationshipQualityClass(edge) === 'strong').length : '—' },
        { label: '下游使用', value: relationshipGraphEdges.reduce((sum, edge) => sum + edge.usedWidgets.length, 0) },
      ]}
    >
      <Tag className="bi-info-tag">业务关系</Tag>
      <span className="workspace-context-description">字段映射、验证状态与下游复用</span>
    </WorkspaceContextStrip>
  );
  function openRelationshipTrialWorkspace(relationship: DataRelationshipConfig) {
    if (!relationship.enabled) { editRelationship(relationship); return; }
    editRelationship(relationship, false);
    setShowRelationshipCreateDialog(false);
    setShowTalentRelationshipBuilder(false);
    setShowRelationshipTrial(true);
  }
  if (equivalence) return <>{relationshipNavigator}<Suspense fallback={<p>正在载入字段等价…</p>}><FieldEquivalence key={workspaceScopeKey} host={relationshipNavigatorHost} payload={analyticalPayload} readOnly={readOnly} onMatch={(pair) => createRelationshipDraftFromCanvas(pair, !drawing)} /></Suspense></>;
  if (!showRelationshipGraph && !canBuildTalentRelationship && !showTalentRelationshipAssets) {
    return (
      <>
        {relationshipNavigator}
        <section className="connector-workspace">
          <div className="workspace-toolbar data-workspace-header relationship-page-header">
            <div className="toolbar-title">
              <span>数据关系</span>
              <h1>关联建模</h1>
            </div>
          </div>
          {relationshipContextStrip}
          <div className="relationship-empty">
            <IconBranch aria-hidden="true" />
            <strong>还没有可关联的数据源</strong>
            <span>导入数据源后，可以在这里配置跨表关联和按需引用。</span>
            {!readOnly && <Button theme="solid" onClick={onImport}>导入数据源</Button>}
          </div>
        </section>
      </>
    );
  }
  return (
    <>
      {relationshipNavigator}
      <section className="connector-workspace">
      <div className="workspace-toolbar data-workspace-header relationship-page-header">
        <div className="toolbar-title">
          <span>数据关系</span>
          <h1>关联建模</h1>
        </div>
        <div className="toolbar-actions">
          {!readOnly && canBuildAnalyticalRelationship && (
            <Button icon={<IconRefresh aria-hidden="true" />} loading={recommendationBusy} disabled={recommendationBusy} onClick={() => void runRelationshipRecommendation()}>
              {recommendationsGenerated ? '重新推荐' : '推荐关系'}
            </Button>
          )}
          {canBuildTalentRelationship && !readOnly && (
            <Button
              className="relationship-talent-toggle"
              type="tertiary"
              icon={<IconBranch aria-hidden="true" />}
              onClick={() => {
                setShowRelationshipTrial(false);
                setShowRelationshipCreateDialog(false);
                setTalentEditingRelationKey(null);
                setTalentDraftConnection(null);
                setShowTalentRelationshipBuilder((current) => !current);
              }}
            >
              {showTalentRelationshipBuilder ? '收起达人关联' : '配置达人关联'}
            </Button>
          )}
          {!readOnly && <Button theme="solid" icon={<IconPlus aria-hidden="true" />} disabled={!canBuildAnalyticalRelationship} onClick={openRelationshipCreateDialog}>新建关联</Button>}
        </div>
      </div>
      {relationshipContextStrip}
      {showTalentRelationshipAssets && (
        <TalentRelationshipSection
          payload={payload}
          open={readOnly || (canBuildTalentRelationship && showTalentRelationshipBuilder)}
          editingRelationKey={talentEditingRelationKey ?? undefined}
          draftConnection={talentDraftConnection ?? undefined}
          onClose={() => {
            setShowTalentRelationshipBuilder(false);
            setTalentEditingRelationKey(null);
            setTalentDraftConnection(null);
          }}
          onRequestOpen={canBuildTalentRelationship ? (relationKey) => {
            setShowRelationshipTrial(false);
            setShowRelationshipCreateDialog(false);
            setTalentDraftConnection(null);
            setTalentEditingRelationKey(relationKey);
            setShowTalentRelationshipBuilder(true);
          } : undefined}
          onDeleteRelationship={onDelete}
          onSaveRelationship={onSave}
          readOnly={readOnly}
        />
      )}
      {drawing && <Button onClick={openRelationshipEditor}>返回当前草案</Button>}
      {!showRelationshipTrial && showRelationshipGraph && <RelationshipGraphView
        key={workspaceScopeKey}
        drawing={drawing}
        payload={analyticalPayload}
        tableModules={tableModules}
        tableName={relationshipTableName}
        visibleEdges={visibleRelationshipEdges}
        selectedEdge={activeRelationshipEdge}
        referenceSources={referenceSources}
        referenceEdgeKeys={referenceEdgeKeys}
        onSelectEdge={selectRelationshipEdge}
        onLoadEdge={openCanvasRelationshipEdge}
        onSaveEdge={openCanvasRelationshipEdge}
        onOpenUsage={onOpenRelationshipUsage}
        onAnalyze={openRelationshipTrialWorkspace}
        onDelete={onDelete}
        onCreateWidget={createRelationshipWidget}
        onCreateDraftConnection={openCanvasDraftConnection}
        readOnly={readOnly}
      />}
      {!showRelationshipTrial && !showRelationshipGraph && (
        <div className="relationship-empty">
          <IconBranch aria-hidden="true" />
          <strong>普通跨表关联还需要第二个数据源</strong>
          <span>当前仍可按需配置达人映射关联；导入第二个业务数据源后可使用完整关联图。</span>
        </div>
      )}
      {showRelationshipTrial && canBuildAnalyticalRelationship && (
        <div className="relationship-trial-workspace">
          <div className="relationship-trial-head">
            <div><span>关系试算</span><strong>{name.trim() || '已验证关系'}</strong></div>
            <div>
              <Tag color="green">已验证</Tag>
              <Button icon={<IconArrowLeft aria-hidden="true" />} onClick={() => setShowRelationshipTrial(false)}>返回关联概览</Button>
            </div>
          </div>
          <div className="data-summary-strip relationship-trial-summary" aria-label="当前试算关系">
            <div><span>关联数据源</span><strong>{tableName(leftTableKey)} → {tableName(rightTableKey)}</strong></div>
            <div><span>字段映射</span><strong>{validFieldMappings.map((mapping) => `${mapping.leftField} = ${mapping.rightField}`).join('；')}</strong></div>
            <div><span>下游使用</span><strong>{draftUsageItems.length} 个组件</strong></div>
          </div>
          <RelationshipAnalysisPanel
            leftTableName={tableName(leftTableKey)} rightTableName={tableName(rightTableKey)}
            dimensionSide={analysisDimensionSide} dimensionField={analysisDimensionField} dimensionColumns={dimensionColumns}
            measureSide={analysisMeasureSide} measureField={analysisMeasureField} measureColumns={measureColumns}
            aggregation={analysisAggregation} loading={analysisLoading} result={analysisResult} ready={relationshipAnalysisReady}
            onDimensionSideChange={(dimensionSide) => setAnalysis({ dimensionSide })} onDimensionFieldChange={(dimensionField) => setAnalysis({ dimensionField })}
            onMeasureSideChange={(measureSide) => setAnalysis({ measureSide })} onMeasureFieldChange={(measureField) => setAnalysis({ measureField })}
            onAggregationChange={(aggregation) => setAnalysis({ aggregation })} onRun={() => void runRelationshipAnalysis()} onAddToDashboard={addAnalysisToDashboard}
            readOnly={readOnly}
          />
        </div>
      )}
      {showRelationshipCreateDialog && (
        <AppDialogFrame
          ariaLabel={relationshipDialogTitle}
          eyebrow="关联建模"
          title={relationshipDialogTitle}
          modalClassName={`relationship-create-dialog${editingKey ? ' is-editing' : ''}${preview ? ' has-preview' : ''}`}
          actionsClassName="relationship-create-actions"
          busy={previewLoading || relationshipCreateSaving}
          onClose={closeRelationshipCreateDialog}
          actions={<>
            <span className={preview ? (previewValidationPassed ? 'validated' : 'warning') : relationshipValidationWillBePreserved ? 'validated' : ''} role="status" aria-live="polite">
              {preview
                ? (previewValidationPassed ? '预览验证通过，可以安全保存' : `未通过：${previewValidationIssues.join('；')}`)
                : relationshipValidationWillBePreserved
                  ? '关系结构未变，将保留现有验证'
                  : '保存草案不改写原始数据'}
            </span>
            <Button disabled={previewLoading || relationshipCreateSaving || !!pendingPair} onClick={() => { setDrawing(true); setShowRelationshipCreateDialog(false); }}>回画布继续连线</Button>
            <Button disabled={previewLoading || relationshipCreateSaving} onClick={closeRelationshipCreateDialog}>取消</Button>
            {saveConflict ? <Button theme="solid" disabled={!hasActiveRelationshipDraft || previewLoading || relationshipCreateSaving}
              onClick={() => void saveRelationshipEditorAsNew()}>另存为新关系</Button> : <Button
              icon={<IconSaveStroked aria-hidden="true" />}
              loading={relationshipCreateSaving}
              disabled={!hasActiveRelationshipDraft || previewLoading || relationshipSaveBlocked}
              title={relationshipSaveBlocked ? '关系已被看板组件使用，需另存为新关系或完成迁移' : undefined}
              onClick={() => void saveRelationshipEditorDraft()}
            >
              {previewValidationPassed
                ? (editingKey ? '更新已验证关系' : '保存已验证关系')
                : relationshipValidationWillBePreserved
                  ? '更新并保留验证'
                  : editingKey ? '更新为草案' : '保存草案'}
            </Button>}
            <Button theme="solid" icon={<IconEyeOpened aria-hidden="true" />} loading={previewLoading} disabled={!hasActiveRelationshipDraft || relationshipCreateSaving} onClick={() => void runPreview()}>{preview ? '重新预览' : '预览并验证'}</Button>
          </>}
        >
          {saveConflict && <div className="app-modal-warning" role="alert">
            <strong>本次修改未写入。</strong>{saveConflict} 另存会创建独立关系，原看板组件保持不变。
          </div>}
          <div className="relationship-create-steps" aria-label="关联编辑步骤">
            {['基本信息', '字段映射', '预览保存'].map((step, index) => <div key={step} className={(preview ? 2 : hasActiveRelationshipDraft ? 1 : 0) >= index ? 'active' : ''}><em>{index + 1}</em><span>{step}</span></div>)}
          </div>
          <Suspense fallback={<p>正在载入编辑器…</p>}>{relationshipEditor}</Suspense>
          <div className="relationship-create-note"><IconBranch aria-hidden="true" /><span>{preview ? `匹配率 ${Math.round(preview.metrics.matchRate * 100)}% · 未匹配 ${formatCompactNumber(preview.metrics.unmatchedLeftRows)} 行 · 行数膨胀 ${preview.metrics.rowInflationRate.toFixed(2)}×` : '先预览匹配率、未匹配行与行数膨胀；通过后才能关系试算。'}</span></div>
          {studio && <PreviewComparison key={JSON.stringify([leftTableKey, rightTableKey, dashboardDataRevision(payload)])} preview={preview} />}
          <RelationshipPreviewPanel
            preview={preview}
            leftTableName={tableName(leftTableKey)}
            rightTableName={tableName(rightTableKey)}
            validationIssues={previewValidationIssues}
          />
        </AppDialogFrame>
      )}
      {viewImpact && <AppDialogFrame title={viewImpact.name} ariaLabel="确认关系变更影响"
        eyebrow={viewImpact.enabled ? '修改关系' : '停用关系'} onClose={() => setViewImpact(undefined)}
        busy={relationshipCreateSaving} actions={<>
          <Button disabled={relationshipCreateSaving} onClick={() => setViewImpact(undefined)}>返回编辑</Button>
          <Button theme="solid" type="warning" loading={relationshipCreateSaving}
            onClick={() => void runRelationshipSave(async () => {
              const saved = await onSave(viewImpact, setSaveConflict);
              setViewImpact(undefined);
              return saved;
            })}>{viewImpact.migrateWidgets ? '确认变更并迁移组件' : viewImpact.enabled ? '确认修改关系' : '确认停用关系'}</Button>
        </>}>
        <DependentViews views={viewImpact.confirmedViews} />
      </AppDialogFrame>}
      </section>
    </>
  );
}
