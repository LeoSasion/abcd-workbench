import { isWorkspaceTableModule } from './workspaceNavigation';
import { useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconArrowLeft, IconBranch, IconEyeOpened, IconPlus, IconRefresh, IconSaveStroked } from '@douyinfe/semi-icons';
import { formatCompactNumber } from './dashboardModel';
import { AppDialogFrame } from './AppDialogFrame';
import { buildWorkspaceRelationshipGraphs, getRelationshipValidationState, type RelationshipEdgeUsageItem, type RelationshipGraphEdge } from './metadataImpact';
import { RelationshipAnalysisPanel, RelationshipPreviewPanel } from './RelationshipAnalysisPanels';
import { RelationshipDraftEditor } from './RelationshipDraftEditor';
import { RelationshipGraphView, RelationshipNavigator, relationshipDisplayStatus, type RelationshipEdgeFilter } from './RelationshipGraphView';
import { TalentRelationshipSection } from './TalentRelationshipSection';
import { relationshipJoinTypeDescription, relationshipQualityClass, relationshipQualityLabel } from './relationshipModel';
import { recommendRelationships } from './relationshipApi';
import type { DashboardDataPayload, DashboardWidget, DataRelationshipConfig, RelationshipRecommendation } from './types';
import { isActiveOperationStatus } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { useRelationshipWorkbenchController, type RelationshipSaveDraft } from './useRelationshipWorkbenchController';
import { getPayloadRequestScope, getPayloadRequestScopeKey, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
export function RelationshipWorkspace({
  payload,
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
  readOnly?: boolean;
  onSave: (relationship: RelationshipSaveDraft) => Promise<boolean>;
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
  const [showRelationshipCreateDialog, setShowRelationshipCreateDialog] = useState(false);
  const [relationshipCreateSaving, setRelationshipCreateSaving] = useState(false);
  const [selectedRelationshipEdgeKey, setSelectedRelationshipEdgeKey] = useState('');
  const [relationshipEdgeSearch, setRelationshipEdgeSearch] = useState('');
  const [relationshipEdgeFilter, setRelationshipEdgeFilter] = useState<RelationshipEdgeFilter>('priority');
  const deferredRelationshipEdgeSearch = useDeferredValue(relationshipEdgeSearch.trim().toLocaleLowerCase('zh-CN'));
  const relationshipSaveLockRef = useRef(false);
  const [showTalentRelationshipBuilder, setShowTalentRelationshipBuilder] = useState(false);
  const [talentEditingRelationKey, setTalentEditingRelationKey] = useState<string | null>(null);
  const [talentDraftConnection, setTalentDraftConnection] = useState<{ tableKey: string; sourceField: string } | null>(null);
  const [recommendationsGenerated, setRecommendationsGenerated] = useState(false);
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
    setShowRelationshipTrial(false);
    setShowTalentRelationshipBuilder(false);
    setTalentDraftConnection(null);
    setShowRelationshipCreateDialog(true);
  }
  const [
    { editingKey, name, leftTableKey, rightTableKey, fieldMappings, relationFilters, preAggregationEnabled, preAggregationMeasures, joinType, enabled, touched: relationshipDraftTouched },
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
    relationshipGraphEdges,
    readUsage,
    onSave,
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
    const leftReference = referenceSources.find((source) => source.tableKey === connection.leftTableKey);
    const rightReference = referenceSources.find((source) => source.tableKey === connection.rightTableKey);
    const referenceSource = leftReference ?? rightReference;
    if (!referenceSource) {
      createRelationshipDraftFromCanvas(connection);
      return;
    }
    const referenceField = leftReference ? connection.leftField : connection.rightField;
    if (
      (leftReference && rightReference)
      || referenceSource.tableKey !== '达人映射'
      || !referenceSource.relationshipKeyFields.includes(referenceField)
    ) {
      Toast.warning('达人映射仅允许通过达人ID建立关系');
      return;
    }
    setShowRelationshipTrial(false);
    setShowRelationshipCreateDialog(false);
    setTalentEditingRelationKey(null);
    setTalentDraftConnection({
      tableKey: leftReference ? connection.rightTableKey : connection.leftTableKey,
      sourceField: leftReference ? connection.rightField : connection.leftField,
    });
    setShowTalentRelationshipBuilder(true);
  }
  const visibleRelationshipEdges = useMemo(() => navigableRelationshipEdges.filter((edge) => {
    const systemReference = referenceEdgeKeys.has(edge.key);
    const status = relationshipDisplayStatus(edge, systemReference);
    if (relationshipEdgeFilter === 'saved' && (!edge.saved || systemReference)) return false;
    if (relationshipEdgeFilter === 'pending' && status !== 'pending') return false;
    if (relationshipEdgeFilter === 'used' && !edge.usedWidgets.length) return false;
    if (relationshipEdgeFilter === 'priority' && !systemReference && !edge.saved && !edge.usedWidgets.length && relationshipQualityClass(edge) !== 'strong') return false;
    if (!deferredRelationshipEdgeSearch) return true;
    return [relationshipTableName(edge.leftTableKey), relationshipTableName(edge.rightTableKey), ...edge.fieldMappings.flatMap((mapping) => [mapping.leftField, mapping.rightField]), systemReference ? '系统引用' : relationshipQualityLabel(edge), ...edge.reasons]
      .join(' ').toLocaleLowerCase('zh-CN').includes(deferredRelationshipEdgeSearch);
  }), [deferredRelationshipEdgeSearch, navigableRelationshipEdges, referenceEdgeKeys, relationshipEdgeFilter, relationshipTableName]);
  const activeRelationshipEdge = visibleRelationshipEdges.find((edge) => edge.key === selectedRelationshipEdgeKey) ?? visibleRelationshipEdges[0];
  const activeRelationshipEdgeKey = activeRelationshipEdge?.key ?? '';
  useEffect(() => {
    if (activeRelationshipEdgeKey !== selectedRelationshipEdgeKey) setSelectedRelationshipEdgeKey(activeRelationshipEdgeKey);
  }, [activeRelationshipEdgeKey, selectedRelationshipEdgeKey]);
  function selectRelationshipEdge(edgeKey: string) {
    setSelectedRelationshipEdgeKey(edgeKey);
    setShowRelationshipTrial(false);
  }
  const relationshipNavigator = relationshipNavigatorHost ? createPortal(
    <RelationshipNavigator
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
    />,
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
    '只保存元数据，不改写任何原始明细表。',
    originalEditingUsageItems.length
      ? `原关系正在被 ${originalEditingUsageNames.length} 个看板 / ${originalEditingUsageItems.length} 个组件使用。`
      : draftUsageItems.length
        ? `当前已有组件使用同一关系：${draftUsageItems.slice(0, 3).map((item) => `${item.dashboardName}.${item.title}`).join('、')}${draftUsageItems.length > 3 ? ' 等' : ''}`
        : '当前还没有看板组件使用这条关联。',
    relationshipSaveBlocked
      ? '这条关联已被组件复用，不能直接修改左右表、字段、过滤、预聚合或连接方式；请选择迁移组件，或另存为新关联。'
      : originalEditingUsageItems.length
        ? '字段映射保持不变时，可安全更新名称或启用状态；已使用组件会继续沿用这条关联。'
        : joinType === 'inner'
          ? '内连接查询会过滤未匹配行，保存前建议确认是否符合分析口径。'
          : relationshipJoinTypeDescription(joinType, tableName(leftTableKey), tableName(rightTableKey)),
  ] : ['先从上方候选线载入关系，或手动选择左右数据源和字段。'];
  function openRelationshipCreateDialog() {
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
      name={name} onNameChange={setName} namePlaceholder={`${tableName(leftTableKey)} -> ${tableName(rightTableKey)}`}
      tableModules={tableModules} leftTableKey={leftTableKey} rightTableKey={rightTableKey}
      onLeftTableChange={setLeftTableKey} onRightTableChange={setRightTableKey}
      fieldMappings={fieldMappings} leftColumns={leftColumns} rightColumns={rightColumns}
      rightPreAggregationFieldCapabilities={rightPreAggregationFieldCapabilities}
      onAddFieldMapping={addFieldMapping} onUpdateFieldMapping={updateFieldMapping} onRemoveFieldMapping={removeFieldMapping}
      relationFilters={relationFilters} onAddRelationFilter={addRelationFilter} onUpdateRelationFilter={updateRelationFilter} onRemoveRelationFilter={removeRelationFilter}
      preAggregationEnabled={preAggregationEnabled} onPreAggregationEnabledChange={setPreAggregationEnabled}
      preAggregationMeasures={preAggregationMeasures} onAddPreAggregationMeasure={addPreAggregationMeasure}
      onUpdatePreAggregationMeasure={updatePreAggregationMeasure} onRemovePreAggregationMeasure={removePreAggregationMeasure}
      joinType={joinType} onJoinTypeChange={setJoinType} impactTone={relationshipImpactTone} saveBlocked={relationshipSaveBlocked}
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
      {!showRelationshipTrial && showRelationshipGraph && <RelationshipGraphView
        key={workspaceScopeKey}
        payload={analyticalPayload}
        tableModules={tableModules}
        tableName={relationshipTableName}
        edges={relationshipGraphEdges}
        visibleEdges={visibleRelationshipEdges}
        selectedEdge={activeRelationshipEdge}
        referenceSources={referenceSources}
        referenceEdges={referenceGraphEdges}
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
            <Button disabled={previewLoading || relationshipCreateSaving} onClick={closeRelationshipCreateDialog}>取消</Button>
            <Button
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
            </Button>
            <Button theme="solid" icon={<IconEyeOpened aria-hidden="true" />} loading={previewLoading} disabled={!hasActiveRelationshipDraft || relationshipCreateSaving} onClick={() => void runPreview()}>{preview ? '重新预览' : '预览并验证'}</Button>
          </>}
        >
          <div className="relationship-create-steps" aria-label="关联编辑步骤">
            {['基本信息', '字段映射', '预览保存'].map((step, index) => <div key={step} className={(preview ? 2 : hasActiveRelationshipDraft ? 1 : 0) >= index ? 'active' : ''}><em>{index + 1}</em><span>{step}</span></div>)}
          </div>
          {relationshipEditor}
          <div className="relationship-create-note"><IconBranch aria-hidden="true" /><span>{preview ? `匹配率 ${Math.round(preview.metrics.matchRate * 100)}% · 未匹配 ${formatCompactNumber(preview.metrics.unmatchedLeftRows)} 行 · 行数膨胀 ${preview.metrics.rowInflationRate.toFixed(2)}×` : '先预览匹配率、未匹配行与行数膨胀；通过后才能关系试算。'}</span></div>
          <RelationshipPreviewPanel
            preview={preview}
            leftTableName={tableName(leftTableKey)}
            rightTableName={tableName(rightTableKey)}
            validationIssues={previewValidationIssues}
          />
        </AppDialogFrame>
      )}
      </section>
    </>
  );
}
