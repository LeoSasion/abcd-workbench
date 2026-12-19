import { useStudio } from './InterfaceMode';
import { dashboardDataRevision } from './dashboardMetricValue';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import type { CSSProperties } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import {
  IconAlertCircle,
  IconArrowRight,
  IconBranch,
  IconDeleteStroked,
  IconEyeOpened,
  IconFlowChartStroked,
  IconGridView,
  IconInfoCircle,
  IconPlus,
  IconShrinkScreenStroked,
  IconTickCircle,
} from '@douyinfe/semi-icons';
import { formatCompactNumber } from './dashboardModel';
import { formatLocalTimestamp } from './displayFormat';
import { resizeHorizontalPanelWithKeyboard, useHorizontalPanelResize } from './useHorizontalPanelResize';
import {
  fieldSemanticRoleLabel,
  getFieldValueProfile,
  inferRelationshipCardinality,
  relationshipFieldProfilePurpose,
  relationshipFieldSemantic,
  relationshipProfileCountLabel,
  semanticHasUsageFlag,
  type FieldValueProfile,
} from './fieldSemantics';
import type { RelationshipEdgeUsageItem, RelationshipGraphEdge } from './metadataImpact';
import { RelationshipOverviewCanvas } from './RelationshipOverviewCanvas';
import { RelationshipEffectButton } from './RelationshipEffectButton';
import { RelationshipValidationHistory } from './RelationshipValidationHistory';
import { buildRelationshipTableViews, type RelationshipTableView } from './relationshipCanvasModel';
import {
  enrichmentSubject,
  formatRelationshipPercent,
  relationshipAggregationLabel,
  relationshipFilterOperatorLabel,
  relationshipJoinTypeDescription,
  relationshipJoinTypeLabel,
  relationshipModelAdvice,
  relationshipQualityClass,
  relationshipQualityLabel,
  relationshipRecommendationSummary,
} from './relationshipModel';
import type { DashboardDataPayload, DataRelationshipConfig, FieldSemanticConfig, NavigationModule, ReferenceSourceConfig } from './types';

const StudioMatch = lazy(() => import('./studio/StudioMatch'));
const RelationshipModelCanvas = lazy(() => import('./RelationshipModelCanvas').then((module) => ({ default: module.RelationshipModelCanvas })));
type RelationshipViewMode = 'overview' | 'model';
type RelationshipDisplayStatus = 'validated' | 'pending' | 'stale' | 'candidate' | 'system-reference';
export type RelationshipEdgeFilter = 'priority' | 'all' | 'saved' | 'pending' | 'used';

export function relationshipDisplayStatus(edge: RelationshipGraphEdge, systemReference: boolean): RelationshipDisplayStatus {
  if (systemReference) return 'system-reference';
  if (!edge.saved) return 'candidate';
  if (edge.validationState === 'validated' || edge.validationState === 'stale') return edge.validationState;
  return 'pending';
}

export function filterRelationshipEdges(edges: RelationshipGraphEdge[], filter: RelationshipEdgeFilter, referenceEdgeKeys: Set<string>, name: (key: string) => string, search: string) {
  return edges.filter((edge) => {
    const systemReference = referenceEdgeKeys.has(edge.key);
    const status = relationshipDisplayStatus(edge, systemReference);
    if (filter === 'saved' && (!edge.saved || systemReference)) return false;
    if (filter === 'pending' && status !== 'pending' && status !== 'stale') return false;
    if (filter === 'used' && !edge.usedWidgets.length) return false;
    if (filter === 'priority' && !systemReference && !edge.saved && !edge.usedWidgets.length && relationshipQualityClass(edge) !== 'strong') return false;
    if (!search) return true;
    return [name(edge.leftTableKey), name(edge.rightTableKey), ...edge.fieldMappings.flatMap((mapping) => [mapping.leftField, mapping.rightField]), systemReference ? '系统引用' : relationshipQualityLabel(edge), ...edge.reasons, edge.relationship?.name, ...(edge.relationship?.preAggregation?.measures ?? []).flatMap((item) => [item.field, item.outputField])]
      .join(' ').toLocaleLowerCase('zh-CN').includes(search);
  });
}

function RelationshipStatusLabel({ status }: { status: RelationshipDisplayStatus }) {
  const icon = status === 'validated' ? <IconTickCircle aria-hidden="true" />
    : status === 'system-reference' ? <IconInfoCircle aria-hidden="true" />
    : status === 'candidate' ? <IconBranch aria-hidden="true" />
    : <IconAlertCircle aria-hidden="true" />;
  return <span className={`relationship-status-label ${status === 'stale' ? 'pending' : status}`}>{icon}<span>{RELATIONSHIP_STATUS_LABELS[status]}</span></span>;
}

const RELATIONSHIP_STATUS_LABELS = {
  validated: '已验证',
  pending: '待验证',
  stale: '需重新验证',
  candidate: '推荐候选',
  'system-reference': '系统引用',
} as const;

function RelationshipNavigatorItem({
  edge,
  active,
  systemReference,
  tableName,
  onSelect,
}: {
  edge: RelationshipGraphEdge;
  active: boolean;
  systemReference: boolean;
  tableName: (tableKey: string) => string;
  onSelect: () => void;
}) {
  const status = relationshipDisplayStatus(edge, systemReference);
  const mappings = edge.fieldMappings.map(({ leftField, rightField }) => `${leftField} = ${rightField}`);
  const model = edge.relationship;
  const measures = model?.preAggregation?.enabled ? model.preAggregation.measures : [];
  const filters = model?.relationFilters?.filter((rule) => rule.enabled !== false) ?? [];
  const subject = systemReference ? model?.name : edge.saved ? enrichmentSubject(tableName(edge.leftTableKey), measures) : '推荐匹配';
  return (
    <button
      type="button"
      className={`relationship-navigator-item${active ? ' active' : ''}`}
      aria-pressed={active}
      data-relationship-key={edge.key}
      onClick={onSelect}
    >
      <span className="relationship-navigator-item-head">
        <strong>{subject || tableName(edge.leftTableKey)}</strong>
        <RelationshipStatusLabel status={status} />
      </span>
      {!systemReference && model?.name && model.name !== subject && <span>备注　{model.name}</span>}
      <span>来源　{tableName(edge.rightTableKey)}{!edge.saved && ` ↔ ${tableName(edge.leftTableKey)}`}</span>
      {mappings.map((mapping, i) => <span key={i}>{i ? '且' : '匹配'}　{mapping}</span>)}
      {filters.map((rule, i) => <span key={i}>限定　{rule.field} {relationshipFilterOperatorLabel(rule.operator)} {rule.value}</span>)}
      <span>{systemReference ? `同步　${model?.talentSync?.fieldBindings?.map((b) => `${b.sourceField} → ${b.targetField}`).join('、') || '按系统引用配置'}` : !measures.length ? '补充　未指定固定字段' : `取值　${measures.every((item) => item.aggregation === 'none') ? '唯一匹配时取原值' : measures.map((item) => item.field + relationshipAggregationLabel(item.aggregation)).join('、')}`}</span>
    </button>
  );
}

const RELATIONSHIP_FILTER_OPTIONS = [
  { key: 'priority', label: '重点' },
  { key: 'all', label: '全部' },
  { key: 'saved', label: '已保存' },
  { key: 'pending', label: '待验证' },
  { key: 'used', label: '看板使用' },
] as const;

export function RelationshipNavigator({
  edges,
  totalCount,
  referenceEdgeKeys,
  selectedEdgeKey,
  search,
  filter,
  tableName,
  onSearchChange,
  onFilterChange,
  onSelectEdge,
}: {
  edges: RelationshipGraphEdge[];
  totalCount: number;
  referenceEdgeKeys: Set<string>;
  selectedEdgeKey: string;
  search: string;
  filter: RelationshipEdgeFilter;
  tableName: (tableKey: string) => string;
  onSearchChange: (search: string) => void;
  onFilterChange: (filter: RelationshipEdgeFilter) => void;
  onSelectEdge: (edgeKey: string) => void;
}) {
  const groups = [
    { key: 'saved', title: '已保存规则', edges: edges.filter((edge) => edge.saved && !referenceEdgeKeys.has(edge.key)) },
    { key: 'system-reference', title: '系统引用', edges: edges.filter((edge) => referenceEdgeKeys.has(edge.key)) },
    { key: 'candidate', title: '系统推荐', edges: edges.filter((edge) => !edge.saved && !referenceEdgeKeys.has(edge.key)) },
  ].filter((group) => group.edges.length > 0);
  return (
    <nav className="relationship-navigator" aria-label="关系列表">
      <div className="relationship-navigator-head">
        <div><span>关系列表</span><strong role="status">显示 {edges.length} / {totalCount}</strong></div>
        <Input size="small" value={search} aria-label="搜索关系列表" placeholder="搜索关系或字段" onChange={onSearchChange} />
        <div className="relationship-filter-segments" role="group" aria-label="关系列表筛选">
          {RELATIONSHIP_FILTER_OPTIONS.map((option) => (
            <button key={option.key} type="button" className={filter === option.key ? 'active' : ''} aria-pressed={filter === option.key} onClick={() => onFilterChange(option.key)}>{option.label}</button>
          ))}
        </div>
      </div>
      <div className="relationship-navigator-scroll">
        {groups.map((group) => (
          <section key={group.key} className="relationship-navigator-group" aria-labelledby={`relationship-group-${group.key}`}>
            <div className="relationship-navigator-group-title" id={`relationship-group-${group.key}`}><strong>{group.title}</strong><span>{group.edges.length}</span></div>
            {group.edges.map((edge) => (
              <RelationshipNavigatorItem key={edge.key} edge={edge} active={selectedEdgeKey === edge.key} systemReference={referenceEdgeKeys.has(edge.key)} tableName={tableName} onSelect={() => onSelectEdge(edge.key)} />
            ))}
          </section>
        ))}
        {!edges.length && <div className="relationship-navigator-empty"><strong>{totalCount ? '没有匹配的关系' : '暂无关系'}</strong><span>{totalCount ? '调整搜索词或筛选条件后重试。' : '新建关联或导入更多数据源后，这里会显示可用关系。'}</span></div>}
      </div>
      <button type="button" className="relationship-navigator-footer" onClick={() => { onFilterChange('all'); onSearchChange(''); }}>查看全部 {totalCount} 条关系</button>
    </nav>
  );
}

function buildPreviewFields(
  table: RelationshipTableView | undefined,
  mappedFields: string[],
  keyLabel: string,
) {
  if (!table) return [];
  const orderedFields = [...new Set([...mappedFields, ...table.fields.map((field) => field.name)])].slice(0, 3);
  return orderedFields.map((field, index) => ({ field, label: index === 0 ? keyLabel : '' }));
}

function RelationshipMiniNode({
  table,
  fields,
}: {
  table: RelationshipTableView | undefined;
  fields: Array<{ field: string; label: string }>;
}) {
  return (
    <article className="relationship-mini-node">
      <strong>{table?.name ?? '未知数据源'}</strong>
      <span>{formatCompactNumber(table?.rowCount ?? 0)} 行 · {table?.fieldCount ?? 0} 字段</span>
      {fields.map((item) => <em key={item.field}>{item.field}{item.label ? `（${item.label}）` : ''}</em>)}
      {(table?.fieldCount ?? 0) > fields.length && <em>…</em>}
    </article>
  );
}

function RelationshipFieldProfileCard({
  tableName,
  field,
  semantic,
  profile,
}: {
  tableName: string;
  field: string;
  semantic: FieldSemanticConfig | undefined;
  profile: FieldValueProfile;
}) {
  const purpose = relationshipFieldProfilePurpose(field, semantic, profile);
  const usageTags = [
    semanticHasUsageFlag(semantic, 'joinable') ? '可关联' : '',
    semanticHasUsageFlag(semantic, 'groupable') || profile.groupable ? '可分组' : '',
    semanticHasUsageFlag(semantic, 'aggregatable') ? '可聚合' : '',
  ].filter(Boolean);
  return (
    <article className={`relationship-field-profile ${purpose.tone}`}>
      <span>{tableName}</span>
      <strong>{field}</strong>
      <em>{fieldSemanticRoleLabel(semantic?.role)} · {relationshipProfileCountLabel(profile)}</em>
      <b>{purpose.title}</b>
      <p>{purpose.body}</p>
      <div className="relationship-profile-tags">
        {usageTags.length ? usageTags.map((tag) => <small key={tag}>{tag}</small>) : <small>待人工确认</small>}
      </div>
      {profile.groupable && profile.values.length > 0 && (
        <div className="relationship-profile-values">
          {profile.values.slice(0, 4).map((option) => (
            <small key={`${option.value}-${option.count}`}>{option.value} {formatCompactNumber(option.count)}</small>
          ))}
        </div>
      )}
    </article>
  );
}

export function RelationshipGraphView({
  payload,
  tableModules,
  tableName,
  visibleEdges,
  selectedEdge,
  referenceSources,
  referenceEdgeKeys,
  onSelectEdge,
  onLoadEdge,
  onSaveEdge,
  onOpenUsage,
  onAnalyze,
  onDelete,
  onCreateWidget,
  onCreateDraftConnection,
  readOnly = false,
  drawing = false,
}: {
  drawing?: boolean;
  payload: DashboardDataPayload;
  tableModules: NavigationModule[];
  tableName: (tableKey: string) => string;
  visibleEdges: RelationshipGraphEdge[];
  selectedEdge?: RelationshipGraphEdge;
  referenceSources: ReferenceSourceConfig[];
  referenceEdgeKeys: ReadonlySet<string>;
  onSelectEdge: (edgeKey: string) => void;
  onLoadEdge: (edge: RelationshipGraphEdge) => void;
  onSaveEdge: (edge: RelationshipGraphEdge) => void;
  onOpenUsage: (usage: RelationshipEdgeUsageItem) => void;
  onAnalyze: (relationship: DataRelationshipConfig) => void;
  onDelete: (relationship: DataRelationshipConfig) => void | Promise<void>;
  onCreateWidget: (relationship: DataRelationshipConfig) => void;
  onCreateDraftConnection: (connection: { leftTableKey: string; leftField: string; rightTableKey: string; rightField: string }) => void;
  readOnly?: boolean;
}) {
  const studio = useStudio();
  const [focus, setFocus] = useState(true);
  const [viewMode, setViewMode] = useState<RelationshipViewMode>('overview');
  useEffect(() => { if (drawing) setViewMode('model'); }, [drawing]);
  const [showFieldEvidence, setShowFieldEvidence] = useState(false);
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);
  const activeSelectedEdgeKey = selectedEdge?.key ?? '';
  const selectedIsReference = selectedEdge ? referenceEdgeKeys.has(selectedEdge.key) : false;
  useEffect(() => {
    setShowFieldEvidence(false);
    setShowTechnicalDetails(false);
  }, [selectedEdge?.key]);
  const tableViews = useMemo(
    () => buildRelationshipTableViews(payload, tableModules, visibleEdges, referenceSources),
    [payload, referenceSources, tableModules, visibleEdges],
  );
  const tableViewByKey = useMemo(() => new Map(tableViews.map((table) => [table.tableKey, table])), [tableViews]);
  const canCheck = studio && !selectedIsReference && selectedEdge?.saved && selectedEdge.relationship;
  const checking = canCheck && focus && viewMode === 'overview';
  const selectedClass = selectedEdge ? (selectedIsReference ? 'system-reference' : relationshipQualityClass(selectedEdge)) : 'weak';
  const selectedLeftSemantic = selectedEdge ? relationshipFieldSemantic(payload, selectedEdge.leftTableKey, selectedEdge.leftField) : undefined;
  const selectedRightSemantic = selectedEdge ? relationshipFieldSemantic(payload, selectedEdge.rightTableKey, selectedEdge.rightField) : undefined;
  const selectedCardinality = inferRelationshipCardinality(selectedLeftSemantic, selectedRightSemantic);
  const selectedAdvice = selectedEdge ? relationshipModelAdvice(selectedEdge) : [];
  const selectedUsageItems = selectedEdge?.usedWidgets ?? [];
  const selectedValidationMetrics = selectedEdge?.relationship?.validation?.metrics;
  const [inspectorWidth, setInspectorWidth] = useState(360);
  const resizeOptions = { width: inspectorWidth, setWidth: setInspectorWidth, minWidth: 320, maxWidth: 520, direction: 'left' as const };
  const startInspectorResize = useHorizontalPanelResize(resizeOptions);
  const missingMetricLabel = selectedEdge?.validationState === 'validated' ? '本次未记录' : selectedEdge?.validationState === 'stale' ? '需重新验证' : '待预览';
  const selectedFieldProfiles = useMemo(() => {
    if (!selectedEdge || !showFieldEvidence) return null;
    return {
      left: getFieldValueProfile(payload.tableData[selectedEdge.leftTableKey] ?? [], selectedEdge.leftField, 15, 4),
      right: getFieldValueProfile(payload.tableData[selectedEdge.rightTableKey] ?? [], selectedEdge.rightField, 15, 4),
    };
  }, [payload.tableData, selectedEdge, showFieldEvidence]);
  const selectedPreview = useMemo(() => {
    if (!selectedEdge) return null;
    const leftTable = tableViewByKey.get(selectedEdge.leftTableKey);
    const rightTable = tableViewByKey.get(selectedEdge.rightTableKey);
    const leftIsUnique = semanticHasUsageFlag(selectedLeftSemantic, 'uniqueKeyCandidate');
    const rightIsUnique = semanticHasUsageFlag(selectedRightSemantic, 'uniqueKeyCandidate');
    return {
      leftTable,
      rightTable,
      leftFields: buildPreviewFields(leftTable, selectedEdge.fieldMappings.map((mapping) => mapping.leftField), selectedIsReference ? '引用键' : leftIsUnique ? 'PK' : '关联键'),
      rightFields: buildPreviewFields(rightTable, selectedEdge.fieldMappings.map((mapping) => mapping.rightField), selectedIsReference ? '引用键' : rightIsUnique ? 'PK' : 'FK'),
    };
  }, [selectedEdge, selectedLeftSemantic, selectedRightSemantic, selectedIsReference, tableViewByKey]);
  return (
    <div className="relationship-map-card relationship-two-pane-workbench" data-testid="relationship-two-pane-workbench" style={{ '--relationship-inspector-width': `${inspectorWidth}px` } as CSSProperties}>
      <div role="separator" tabIndex={0} aria-orientation="vertical" aria-valuenow={inspectorWidth}
        aria-valuemin={resizeOptions.minWidth} aria-valuemax={resizeOptions.maxWidth} aria-valuetext={`${inspectorWidth} 像素`}
        className="relationship-inspector-resize" aria-label="调整关系详情宽度" title="拖动或用左右方向键调整详情宽度"
        onMouseDown={startInspectorResize} onKeyDown={(event) => resizeHorizontalPanelWithKeyboard(event, resizeOptions)} />
      <section className="relationship-canvas-pane" aria-label="关系画布">
        <div className="relationship-canvas-toolbar">
          <div>
            <span>关系画布</span>
            <strong>{checking ? '字段与匹配结果' : viewMode === 'overview' ? '业务关系概览' : '自由建模画布'}</strong>
          </div>
          <div className="relationship-canvas-controls">
            <div className="relationship-filter-segments relationship-view-mode" role="group" aria-label="关系画布模式">
              {canCheck && <button type="button" className={checking ? 'active' : ''} aria-pressed={!!checking} onClick={() => { setViewMode('overview'); setFocus(true); }}>匹配核对</button>}
              <button type="button" className={viewMode === 'overview' && !checking ? 'active' : ''} aria-pressed={viewMode === 'overview' && !checking} onClick={() => { setViewMode('overview'); setFocus(false); }}><IconGridView aria-hidden="true" />概览</button>
              <button type="button" className={viewMode === 'model' ? 'active' : ''} aria-pressed={viewMode === 'model'} onClick={() => setViewMode('model')}><IconFlowChartStroked aria-hidden="true" />建模</button>
            </div>
          </div>
        </div>
        <div className="relationship-canvas-stage">
          {checking && canCheck && selectedEdge ? <Suspense fallback={<p>正在加载关联…</p>}>
            <StudioMatch key={JSON.stringify([dashboardDataRevision(payload), canCheck])} relation={canCheck}
              target={tableName(selectedEdge.leftTableKey)} source={tableName(selectedEdge.rightTableKey)}
              leftFields={payload.tableColumns[selectedEdge.leftTableKey] ?? []}
              rightFields={payload.tableColumns[selectedEdge.rightTableKey] ?? []}
              onEdit={readOnly ? undefined : pair => onLoadEdge(pair
                ? { ...selectedEdge, fieldMappings: [...selectedEdge.fieldMappings, pair] } : selectedEdge)} />
          </Suspense> : viewMode === 'overview' ? (
            <RelationshipOverviewCanvas
              tableViews={tableViews}
              edges={visibleEdges}
              selectedEdgeKey={activeSelectedEdgeKey}
              onSelectEdge={onSelectEdge}
            />
          ) : (
            <Suspense fallback={<div className="relationship-model-canvas" aria-label="正在载入建模画布" />}>
              <RelationshipModelCanvas
                payload={payload}
                tableViews={tableViews}
                edges={visibleEdges}
                selectedEdgeKey={activeSelectedEdgeKey}
                onSelectEdge={onSelectEdge}
                onConnectFields={onCreateDraftConnection}
                readOnly={readOnly}
              />
            </Suspense>
          )}
          {!checking && <div className="relationship-canvas-legend" aria-label="关系状态图例">
            <RelationshipStatusLabel status="validated" />
            <RelationshipStatusLabel status="pending" />
            {referenceSources.length > 0 && <RelationshipStatusLabel status="system-reference" />}
          </div>}
        </div>
      </section>

      {selectedEdge && selectedPreview ? (
        <aside className={`relationship-edge-detail relationship-inspector ${selectedClass}`} data-testid="relationship-inspector" aria-label="关系详情">
          <div className="relationship-inspector-head">
            <div>
              <RelationshipStatusLabel status={relationshipDisplayStatus(selectedEdge, selectedIsReference)} />
              <strong>{selectedIsReference ? selectedEdge.relationship?.name : !selectedEdge.saved ? '推荐匹配' : enrichmentSubject(tableName(selectedEdge.leftTableKey), selectedEdge.relationship?.preAggregation?.enabled ? selectedEdge.relationship.preAggregation.measures : [])}</strong>
            </div>
            <span>{selectedIsReference ? '只读关系' : selectedEdge.saved ? '已保存模型' : '未保存'}</span>
          </div>

          {!selectedIsReference && selectedEdge.relationship && <RelationshipEffectButton key={selectedEdge.key}
            relation={selectedEdge.relationship} target={tableName(selectedEdge.leftTableKey)} source={tableName(selectedEdge.rightTableKey)} />}
          <section className="relationship-mini-preview" aria-label={`${tableName(selectedEdge.leftTableKey)} 到 ${tableName(selectedEdge.rightTableKey)}，${relationshipJoinTypeLabel(selectedEdge.joinType)}`}>
            <div className="relationship-inspector-section-head"><strong>关系图（简图）</strong><Button size="small" theme="borderless" onClick={() => setViewMode('model')}>查看完整关系图</Button></div>
            <div className="relationship-mini-preview-stage">
              <RelationshipMiniNode table={selectedPreview.leftTable} fields={selectedPreview.leftFields} />
              <div className="relationship-mini-connector"><IconArrowRight aria-hidden="true" /><span>{relationshipJoinTypeLabel(selectedEdge.joinType)}</span></div>
              <RelationshipMiniNode table={selectedPreview.rightTable} fields={selectedPreview.rightFields} />
            </div>
          </section>

          <section className="relationship-inspector-section relationship-composite-mappings">
            <div className="relationship-inspector-section-head"><strong>字段映射</strong><span>{selectedEdge.fieldMappings.length} 组字段</span></div>
            {selectedEdge.fieldMappings.map((mapping, index) => (
              <div className="relationship-mapping-row" key={`${mapping.leftField}-${mapping.rightField}-${index}`}>
                <span title={`${tableName(selectedEdge.leftTableKey)}.${mapping.leftField}`}>{mapping.leftField}</span><b>=</b><span title={`${tableName(selectedEdge.rightTableKey)}.${mapping.rightField}`}>{mapping.rightField}</span>
              </div>
            ))}
          </section>

          {selectedEdge.relationship?.relationFilters?.length ? (
            <section className="relationship-scope-summary">
              <strong>右表限定</strong>
              {selectedEdge.relationship.relationFilters.map((filter, index) => <span key={`${filter.field}-${index}`}>{tableName(selectedEdge.rightTableKey)}.{filter.field} {relationshipFilterOperatorLabel(filter.operator)} {filter.value}</span>)}
            </section>
          ) : null}
          {selectedEdge.relationship?.preAggregation?.enabled ? (
            <section className="relationship-scope-summary">
              <strong>关联前预聚合</strong>
              <span>按 {selectedEdge.relationship.preAggregation.groupFields.join(' + ')} 分组</span>
              <span>{selectedEdge.relationship.preAggregation.measures.map((measure) => `${relationshipAggregationLabel(measure.aggregation)}：${measure.field}`).join('、')}</span>
            </section>
          ) : null}

          <section className="relationship-inspector-section relationship-validation-evidence">
            <div className="relationship-inspector-section-head"><strong>{selectedIsReference ? '引用说明' : '验证证据'}</strong><span>{selectedIsReference ? '系统引用' : relationshipQualityLabel(selectedEdge)}</span></div>
            <p>{selectedIsReference ? '该关系由系统能力提供，仅用于关系理解与影响查看，不能在此编辑。' : relationshipRecommendationSummary(selectedEdge)}</p>
            {!selectedIsReference && selectedEdge.saved && <p>验证时间：{selectedEdge.relationship?.validation?.validatedAt ? formatLocalTimestamp(selectedEdge.relationship.validation.validatedAt) : '未记录'} · {selectedValidationMetrics ? `验证范围：左表 ${formatCompactNumber(selectedValidationMetrics.leftRows)} 行，右表 ${formatCompactNumber(selectedValidationMetrics.rightRows)} 行` : '验证范围未记录'}</p>}
            <div className="relationship-edge-stats">
              {[
                [selectedIsReference ? '引用方式' : selectedEdge.saved ? '验证匹配率' : '推荐置信度', selectedIsReference ? relationshipJoinTypeLabel(selectedEdge.joinType) : selectedEdge.saved ? typeof selectedValidationMetrics?.matchRate === 'number' ? formatRelationshipPercent(selectedValidationMetrics.matchRate) : missingMetricLabel : formatRelationshipPercent(selectedEdge.confidence)],
                [selectedIsReference ? '字段映射' : selectedEdge.saved ? '行数膨胀' : '左右覆盖率', selectedIsReference ? `${selectedEdge.fieldMappings.length} 组` : selectedEdge.saved ? (typeof selectedValidationMetrics?.rowInflationRate === 'number' ? `${selectedValidationMetrics.rowInflationRate.toFixed(2)}×` : missingMetricLabel) : selectedEdge.recommendation?.coverage?.map(formatRelationshipPercent).join(' / ') ?? '待核验'],
                ['字段语义推断', !selectedLeftSemantic || !selectedRightSemantic ? '信息不足' : selectedCardinality.label],
                ['看板使用', selectedUsageItems.length ? `${selectedUsageItems.length} 组件` : '未使用'],
              ].map(([label, value]) => <article key={label}><span>{label}</span><strong>{value}</strong></article>)}
            </div>
          </section>

          {selectedUsageItems.length > 0 && (
            <section className="relationship-edge-usage"><strong>下游依赖</strong>{selectedUsageItems.slice(0, 4).map((item) => <Button key={`${item.dashboardKey}-${item.moduleKey}`} size="small" theme="light" icon={<IconEyeOpened />} onClick={() => onOpenUsage(item)}>{item.dashboardName} · {item.title}</Button>)}{selectedUsageItems.length > 4 && <em>还有 {selectedUsageItems.length - 4} 个组件</em>}</section>
          )}

          {!selectedIsReference && !readOnly && (
            <>
              <div className="relationship-technical-disclosure">
                <div><strong>技术详情</strong><span>字段证据、连接口径与保存影响</span></div>
                <div className="relationship-inspector-technical-actions">
                  {selectedEdge.relationship && selectedEdge.saved && (
                    <RelationshipValidationHistory key={selectedEdge.relationship.relationKey} payload={payload} relationKey={selectedEdge.relationship.relationKey} relationName={selectedEdge.relationship.name} />
                  )}
                  <Button
                    size="small"
                    theme="borderless"
                    icon={showTechnicalDetails ? <IconShrinkScreenStroked /> : <IconEyeOpened />}
                    aria-expanded={showTechnicalDetails}
                    aria-controls="relationship-technical-detail"
                    onClick={() => setShowTechnicalDetails((current) => !current)}
                  >
                    {showTechnicalDetails ? '收起' : '查看'}
                  </Button>
                </div>
              </div>
              {showTechnicalDetails && (
                <div className="relationship-technical-detail" id="relationship-technical-detail">
                  <div className="relationship-field-pair">
                    <article><span>{tableName(selectedEdge.leftTableKey)}</span><strong>{selectedEdge.leftField}</strong><em>{fieldSemanticRoleLabel(selectedLeftSemantic?.role)}</em></article>
                    <div className="relationship-field-pair-arrow">=</div>
                    <article><span>{tableName(selectedEdge.rightTableKey)}</span><strong>{selectedEdge.rightField}</strong><em>{fieldSemanticRoleLabel(selectedRightSemantic?.role)}</em></article>
                  </div>
                  <div className="relationship-field-evidence-toggle">
                    <div><strong>字段证据</strong><span>空值、唯一值、取值分布和推荐用途</span></div>
                    <Button size="small" theme="borderless" icon={showFieldEvidence ? <IconShrinkScreenStroked /> : <IconEyeOpened />} aria-label={showFieldEvidence ? '收起字段证据' : '打开字段高级分析'} title={showFieldEvidence ? '收起字段证据' : '打开字段高级分析'} aria-expanded={showFieldEvidence} aria-controls="relationship-field-evidence" onClick={() => setShowFieldEvidence((current) => !current)}>{showFieldEvidence ? '收起详情' : '高级分析'}</Button>
                  </div>
                  {showFieldEvidence && selectedFieldProfiles && (
                    <div className="relationship-field-profile-grid" id="relationship-field-evidence">
                      <RelationshipFieldProfileCard tableName={tableName(selectedEdge.leftTableKey)} field={selectedEdge.leftField} semantic={selectedLeftSemantic} profile={selectedFieldProfiles.left} />
                      <RelationshipFieldProfileCard tableName={tableName(selectedEdge.rightTableKey)} field={selectedEdge.rightField} semantic={selectedRightSemantic} profile={selectedFieldProfiles.right} />
                    </div>
                  )}
                  <div className="relationship-model-properties">
                    <article><span>匹配关系</span><strong>{selectedCardinality.label}</strong><em>基于字段唯一性推断</em></article>
                    <article><span>连接口径</span><strong>{relationshipJoinTypeLabel(selectedEdge.joinType)}</strong><em>{relationshipJoinTypeDescription(selectedEdge.joinType, tableName(selectedEdge.leftTableKey), tableName(selectedEdge.rightTableKey))}</em></article>
                  </div>
                  <div className="relationship-edge-impact">
                    <strong>保存影响</strong>
                    <div className="relationship-impact-summary">
                      <article><span>源表</span><strong>2 张</strong><em>只读</em></article>
                      <article><span>正式模型</span><strong>{selectedEdge.saved ? '已保存' : '新增 1 条'}</strong><em>关系元数据</em></article>
                      <article><span>使用看板</span><strong>{selectedEdge.usedDashboardNames.length}</strong><em>实际依赖</em></article>
                      <article><span>依赖组件</span><strong>{selectedUsageItems.length}</strong><em>可定位</em></article>
                    </div>
                    <span>只保存关系元数据，不会修改 {tableName(selectedEdge.leftTableKey)} 或 {tableName(selectedEdge.rightTableKey)} 的原始明细。</span>
                    <span>{selectedUsageItems.length ? `当前被 ${selectedEdge.usedDashboardNames.length} 个看板、${selectedUsageItems.length} 个组件使用。` : selectedEdge.validationState === 'validated' ? '这条关联已完成验证，可被仪表盘复用。' : selectedEdge.validationState === 'stale' ? '数据源已刷新，需要重新预览后才能用于新组件。' : selectedEdge.saved ? '当前是待验证草案，完成预览后才能用于新组件。' : '预览并保存验证结果后，才能用于新组件。'}</span>
                  </div>
                  <div className="relationship-model-advice">{selectedAdvice.map((item) => <article key={`${item.title}-${item.body}`} className={item.tone}><strong>{item.title}</strong><span>{item.body}</span></article>)}</div>
                  <div className="relationship-edge-reasons">{(selectedEdge.reasons.length ? selectedEdge.reasons : ['暂无推荐理由']).slice(0, 4).map((reason) => <span key={reason}>{reason}</span>)}</div>
                </div>
              )}
            </>
          )}

          {!selectedIsReference && (
            <div className="relationship-edge-actions">
              {selectedEdge.relationship && selectedEdge.saved && (
                <Button size="small" theme="borderless" type="danger" icon={<IconDeleteStroked />} aria-label="删除关系" title="删除关系" onClick={() => selectedEdge.relationship && void onDelete(selectedEdge.relationship)} />
              )}
              {selectedEdge.relationship && (
                <Button size="small" theme="borderless" icon={<IconPlus />} aria-label="生成图表" title={!selectedEdge.enabled ? '关系已停用，请先启用并保存' : selectedEdge.validationState === 'validated' ? '使用已验证关系生成图表' : '请先预览并保存最新验证结果'} disabled={!selectedEdge.enabled || selectedEdge.validationState !== 'validated'} onClick={() => selectedEdge.relationship && onCreateWidget(selectedEdge.relationship)} />
              )}
              <Button size="small" onClick={() => onLoadEdge(selectedEdge)}>{selectedEdge.saved ? '编辑关系' : '配置候选'}</Button>
              {selectedEdge.relationship && selectedEdge.saved ? (
                <Button size="small" theme="solid" disabled={!selectedEdge.enabled || selectedEdge.validationState !== 'validated'} title={!selectedEdge.enabled ? '关系已停用，请先启用并保存' : selectedEdge.validationState === 'validated' ? '使用当前关系进行跨表试算' : '请先重新预览并验证'} onClick={() => selectedEdge.relationship && onAnalyze(selectedEdge.relationship)}>关系试算</Button>
              ) : (
                <Button size="small" theme="solid" onClick={() => onSaveEdge(selectedEdge)}>预览并保存</Button>
              )}
            </div>
          )}
          {!selectedIsReference && readOnly && selectedEdge.relationship && selectedEdge.saved && (
            <div className="relationship-edge-actions">
              <Button size="small" theme="solid" disabled={!selectedEdge.enabled || selectedEdge.validationState !== 'validated'} onClick={() => selectedEdge.relationship && onAnalyze(selectedEdge.relationship)}>关系试算</Button>
            </div>
          )}
        </aside>
      ) : (
        <aside className="relationship-edge-detail relationship-inspector empty" aria-label="关系详情为空"><strong>没有匹配的关系</strong><span>调整左侧搜索或筛选条件。</span></aside>
      )}
    </div>
  );
}
