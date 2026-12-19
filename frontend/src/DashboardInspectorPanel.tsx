import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import {
  IconApps,
  IconFilter,
  IconUpload,
} from '@douyinfe/semi-icons';
import { WIDGET_ICON } from './dashboardWidgetPresentation';
import type { PanelKind } from './workspaceNavigation';
import {
  getCalculatedFieldNames,
  getCalculatedFieldsForTable,
  getPayloadTableRowCount,
} from './tableFieldModel';
import {
  dashboardTableName,
  findTableModule,
  formatCompactNumber,
  getDashboardWidgetSourceSummary,
  inferDimensionColumns,
  inferMeasureColumns,
  isDateLikeColumn,
  isIdentifierColumn,
  type DashboardWidgetSourceSummary,
} from './dashboardModel';
import { getRegisteredWidgetTypes, WIDGET_NAME } from './chartCapabilities';
import {
  buildWidgetRecommendations,
  getRecommendationColumns,
} from './dashboardRecommendations';
import type { WidgetPreset, WidgetRecommendation } from './dashboardRecommendations';
import { renderTabList } from './renderTabList';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardWidget,
  NavigationModule,
  TableViewConfig,
} from './types';

export type InspectorTab = 'components' | 'properties' | 'layers' | 'data';

const INSPECTOR_TABS = [
  ['components', '添加'], ['properties', '属性'], ['layers', '图层'], ['data', '数据'],
] as const satisfies ReadonlyArray<readonly [InspectorTab, string]>;

const WIDGET_DESC: Record<DashboardWidget['type'], string> = {
  metric: '核心指标和汇总值',
  bar: '分类对比和排行',
  line: '时间趋势和波动',
  pie: '构成占比分析',
  table: '筛选后的明细数据',
  pivot: '保存视图的行列交叉汇总',
  slicer: '画布内筛选控件',
  text: '结论、说明和备注',
  'stacked-bar': '分类构成和分组对比',
  scatter: '双指标关系和异常点',
  heatmap: '双维度强弱分布',
  waterfall: '增减贡献和差额',
  treemap: '层级构成和占比',
  histogram: '数值区间频次分布',
};

const ALL_RECOMMENDATION_TABLES = '__all_tables__';
const RECOMMENDATION_AGGREGATION_LABEL: Record<string, string> = {
  count: '计数',
  sum: '求和',
  avg: '平均值',
  min: '最小值',
  max: '最大值',
  distinct: '去重计数',
};

const LazyDashboardWidgetPropertiesPanel = lazy(async () => {
  const module = await import('./DashboardWidgetPropertiesPanel');
  return { default: module.DashboardWidgetPropertiesPanel };
});

export function InspectorPanel({
  tab,
  setTab,
  payload,
  tableModules,
  tableModuleSignature,
  filters,
  widgets,
  selectedWidget,
  selectedSourceSummary,
  selectedWidgetIds = [],
  selectWidget,
  initialRecommendationTableKey,
  addWidget,
  addWidgetsFromRecommendations,
  onCreateBusinessDashboard,
  onAutoArrangeLayout,
  businessDashboardBusy,
  updateWidget,
  saveDashboard,
  dashboardDirty,
  openPanel,
  onOpenView,
}: {
  tab: InspectorTab;
  setTab: (tab: InspectorTab) => void;
  payload: DashboardDataPayload;
  tableModules: NavigationModule[];
  tableModuleSignature: string;
  filters: DashboardFilterRule[];
  widgets: DashboardWidget[];
  selectedWidget?: DashboardWidget;
  selectedSourceSummary: DashboardWidgetSourceSummary;
  selectedWidgetIds?: string[];
  selectWidget: (id: string, additive?: boolean) => void;
  initialRecommendationTableKey: string;
  addWidget: (type: DashboardWidget['type'], preset?: WidgetPreset) => void;
  addWidgetsFromRecommendations: (recommendations: WidgetRecommendation[]) => number;
  onCreateBusinessDashboard: (tableKey: string) => void;
  onAutoArrangeLayout: () => void;
  businessDashboardBusy: boolean;
  updateWidget: (widget: DashboardWidget) => void;
  saveDashboard: () => void;
  dashboardDirty: boolean;
  openPanel: (kind: Exclude<PanelKind, null>) => void;
  onOpenView: (view: TableViewConfig) => void;
}) {
  const selectedWidgetIdSet = new Set(selectedWidgetIds.length ? selectedWidgetIds : selectedWidget ? [selectedWidget.id] : []);
  const recommendationDefaultTableKey = useMemo(
    () => {
      const candidate = selectedWidget?.tableKey || initialRecommendationTableKey;
      return tableModules.some((module) => module.tableKey === candidate) ? candidate : tableModules[0]?.tableKey ?? '';
    },
    [initialRecommendationTableKey, selectedWidget?.tableKey, tableModuleSignature],
  );
  const [recommendationTableKey, setRecommendationTableKey] = useState('');
  const [componentTableKey, setComponentTableKey] = useState('');
  useEffect(() => {
    setRecommendationTableKey((current) => (
      current === ALL_RECOMMENDATION_TABLES || (current && tableModules.some((module) => module.tableKey === current))
        ? current
        : recommendationDefaultTableKey
    ));
  }, [recommendationDefaultTableKey, tableModuleSignature]);
  useEffect(() => {
    setComponentTableKey((current) => (
      current && tableModules.some((module) => module.tableKey === current)
        ? current
        : recommendationDefaultTableKey
    ));
  }, [recommendationDefaultTableKey, tableModuleSignature]);
  const selectedWidgetReadsSingleSource = Boolean(selectedWidget && selectedWidget.type !== 'text' && selectedWidget.dataMode !== 'relationship');
  const activeSourceTableKey = selectedWidgetReadsSingleSource && selectedWidget?.tableKey && payload.tableColumns[selectedWidget.tableKey]
    ? selectedWidget.tableKey
    : selectedWidget ? '' : recommendationDefaultTableKey;
  const activeSourceColumns = activeSourceTableKey ? payload.tableColumns[activeSourceTableKey] ?? [] : [];
  const activeSourceRows = activeSourceTableKey ? payload.tableData[activeSourceTableKey] ?? [] : [];
  const activeSourceCalculatedFields = getCalculatedFieldNames(payload, activeSourceTableKey);
  const activeSourceCalculatedFieldConfigs = getCalculatedFieldsForTable(payload, activeSourceTableKey, false);
  const activeNumericColumns = [
    ...activeSourceCalculatedFieldConfigs.filter((field) => String(field.valueType ?? 'number').toLowerCase() === 'number').map((field) => field.name),
    ...inferMeasureColumns(activeSourceRows, activeSourceColumns).filter((field) => !activeSourceCalculatedFields.includes(field)),
  ];
  const activeDateColumns = activeSourceColumns.filter(isDateLikeColumn);
  const activeIdentifierColumns = activeSourceColumns.filter(isIdentifierColumn);
  const activeDimensionColumns = inferDimensionColumns(activeSourceColumns);
  const activeSource = findTableModule(payload, activeSourceTableKey);
  const allRecommendationSources = recommendationTableKey === ALL_RECOMMENDATION_TABLES;
  const effectiveRecommendationTableKey = allRecommendationSources ? '' : recommendationTableKey || recommendationDefaultTableKey;
  const recommendationSourceColumns = effectiveRecommendationTableKey ? payload.tableColumns[effectiveRecommendationTableKey] ?? [] : [];
  const recommendationSourceRows = effectiveRecommendationTableKey ? payload.tableData[effectiveRecommendationTableKey] ?? [] : [];
  const recommendationSource = allRecommendationSources ? undefined : findTableModule(payload, effectiveRecommendationTableKey);
  const recommendationTotalColumns = useMemo(
    () => tableModules.reduce((total, module) => total + (payload.tableColumns[module.tableKey]?.length ?? 0), 0),
    [payload.tableColumns, tableModuleSignature],
  );
  const recommendationTotalRows = useMemo(
    () => tableModules.reduce((total, module) => total + getPayloadTableRowCount(payload, module.tableKey), 0),
    [payload, tableModuleSignature],
  );
  const widgetRecommendations = useMemo(() => {
    if (allRecommendationSources) {
      return tableModules.flatMap((module) => buildWidgetRecommendations(
        payload,
        module.tableKey,
        module.name,
        4,
      )).slice(0, 24);
    }
    return buildWidgetRecommendations(
      payload,
      effectiveRecommendationTableKey,
      recommendationSource?.name ?? effectiveRecommendationTableKey,
    );
  }, [
    allRecommendationSources,
    effectiveRecommendationTableKey,
    payload,
    recommendationSource?.name,
    tableModuleSignature,
  ]);
  const primaryRecommendations = widgetRecommendations.slice(0, 3);
  const remainingRecommendations = widgetRecommendations.slice(3);
  function addRecommendations(recommendations: WidgetRecommendation[]) {
    const addedCount = addWidgetsFromRecommendations(recommendations);
    if (addedCount) setTab('properties');
  }
  function renderRecommendationCard(recommendation: WidgetRecommendation) {
    return (
      <button
        key={recommendation.id}
        type="button"
        className={allRecommendationSources ? 'recommendation-card with-source' : 'recommendation-card'}
        onClick={() => addRecommendations([recommendation])}
      >
        <span>{WIDGET_ICON[recommendation.type]}</span>
        {allRecommendationSources && (
          <small className="recommendation-card-source">
            数据源 · {recommendation.evidence.sourceName || recommendation.preset.tableKey || '未命名'}
          </small>
        )}
        <strong>{recommendation.title}</strong>
        <em>{recommendation.reason}</em>
        <span className="recommendation-evidence" aria-label="推荐依据">
          <small>维度：{recommendation.evidence.dimension || '无'}</small>
          <small>指标：{recommendation.evidence.measure || (recommendation.evidence.aggregation === 'count' ? '记录数' : '无')}</small>
          <small>聚合：{RECOMMENDATION_AGGREGATION_LABEL[recommendation.evidence.aggregation ?? ''] ?? recommendation.evidence.aggregation ?? '无'}</small>
          <small>置信度：{recommendation.evidence.confidence === 'high' ? '高' : '中'}</small>
        </span>
      </button>
    );
  }
  return (
    <aside className="inspector-panel">
      {renderTabList('dashboard-inspector', '仪表盘编辑工具', INSPECTOR_TABS, tab, setTab, 'inspector-tabs')}
      <div
        id="dashboard-inspector-panel-components"
        className="inspector-body"
        role="tabpanel"
        aria-labelledby="dashboard-inspector-tab-components"
        hidden={tab !== 'components'}
      >
        {tab === 'components' && (
          <>
          <div className="inspector-section">
            <div className="inspector-section-head">
              <span className="inspector-label">推荐</span>
              <Button
                size="small"
                theme="solid"
                loading={businessDashboardBusy}
                disabled={!tableModules.some(({ tableKey }) => getRecommendationColumns(payload, tableKey)?.length)}
                onClick={() => onCreateBusinessDashboard(effectiveRecommendationTableKey)}
              >
                生成经营看板
              </Button>
            </div>
            <div className="analysis-template-hint">
              选择综合分析、销售趋势、商品排行或渠道对比模板。预览字段后可新建或覆盖看板。
            </div>
            <div className="recommendation-source">
              <span>推荐范围</span>
              <Select
                value={allRecommendationSources ? ALL_RECOMMENDATION_TABLES : effectiveRecommendationTableKey}
                className="ui-control-full-width"
                optionList={[
                  { label: '全部数据源', value: ALL_RECOMMENDATION_TABLES },
                  ...tableModules.map((module) => ({ label: module.name, value: module.tableKey })),
                ]}
                onChange={(value) => setRecommendationTableKey(String(value))}
              />
              <em>
                {allRecommendationSources
                  ? `全部数据源 · ${tableModules.length} 张表 · ${formatCompactNumber(recommendationTotalRows)} 行 · ${recommendationTotalColumns} 字段`
                  : (
                    <>
                      {recommendationSource?.name ?? '未选择'}
                      {recommendationSourceRows.length || recommendationSourceColumns.length
                        ? ` · ${formatCompactNumber(getPayloadTableRowCount(payload, effectiveRecommendationTableKey))} 行 · ${recommendationSourceColumns.length} 字段 · 按样本识别`
                        : ''}
                    </>
                  )}
              </em>
              <div className="recommendation-source-status">
                {allRecommendationSources ? (
                  <Tag className="bi-info-tag">跨全部数据源推荐</Tag>
                ) : (
                  <Tag className="bi-info-tag" color="green">
                    数据源：{recommendationSource?.name ?? '未选择'}
                  </Tag>
                )}
              </div>
              <div className="recommendation-source-actions">
                <Button
                  size="small"
                  disabled={!widgetRecommendations.length}
                  onClick={() => addRecommendations(widgetRecommendations)}
                >
                  加入全部推荐
                </Button>
              </div>
            </div>
            {widgetRecommendations.length ? (
              <>
                <div className="recommendation-list">
                  {primaryRecommendations.map(renderRecommendationCard)}
                </div>
                {remainingRecommendations.length > 0 && (
                  <details className="recommendation-more">
                    <summary>查看其余 {remainingRecommendations.length} 个推荐</summary>
                    <div className="recommendation-list">
                      {remainingRecommendations.map(renderRecommendationCard)}
                    </div>
                  </details>
                )}
              </>
            ) : (
                <div className="recommendation-empty">
                  <strong>暂无推荐</strong>
                  <span>请先导入数据源，或在下拉框选择具体数据表。</span>
                </div>
            )}
          </div>
          <div className="inspector-section">
            <span className="inspector-label">组件库</span>
            <label className="recommendation-source component-source-picker">
              <span>组件数据源</span>
              <Select
                value={componentTableKey}
                className="ui-control-full-width"
                optionList={tableModules.map((module) => ({ label: module.name, value: module.tableKey }))}
                placeholder="选择数据源"
                onChange={(value) => setComponentTableKey(String(value))}
              />
              <em>每个组件独立选择数据源，不会改变其他组件。</em>
            </label>
            <div className="component-palette">
              {getRegisteredWidgetTypes(payload).filter((type) => type !== 'pivot').map((type) => (
                <button
                  key={type}
                  type="button"
                  draggable
                  onClick={() => {
                    addWidget(type, type === 'text' ? {} : { tableKey: componentTableKey });
                    setTab('properties');
                  }}
                  onDragStart={(event) => {
                    event.dataTransfer.setData('application/x-widget-type', type);
                    event.dataTransfer.setData('application/x-widget-source', type === 'text' ? '' : componentTableKey);
                  }}
                >
                  {WIDGET_ICON[type]}
                  <span>{WIDGET_NAME[type]}</span>
                  <em>{WIDGET_DESC[type]}</em>
                </button>
              ))}
            </div>
          </div>
          </>
        )}
      </div>
      <div
        id="dashboard-inspector-panel-layers"
        className="inspector-body"
        role="tabpanel"
        aria-labelledby="dashboard-inspector-tab-layers"
        hidden={tab !== 'layers'}
      >
        {tab === 'layers' && (
          <div className="inspector-section">
            <div className="inspector-section-head">
              <span className="inspector-label">画布组件</span>
              <Button size="small" icon={<IconApps />} disabled={!widgets.length} onClick={onAutoArrangeLayout}>
                自动排版
              </Button>
            </div>
            <div className="layer-list">
              {widgets.length ? widgets.map((widget, index) => (
                <button
                  key={widget.id}
                  type="button"
                  aria-pressed={selectedWidgetIdSet.has(widget.id)}
                  className={selectedWidgetIdSet.has(widget.id) ? 'layer-item active' : 'layer-item'}
                  onClick={(event) => selectWidget(widget.id, event.ctrlKey || event.metaKey)}
                >
                  {WIDGET_ICON[widget.type]}
                  <span>
                    <strong>{widget.title}</strong>
                    <small>
                      第 {index + 1} 层 · {WIDGET_NAME[widget.type]} · {getDashboardWidgetSourceSummary(payload, widget).label}
                    </small>
                  </span>
                </button>
              )) : (
                <div className="recommendation-empty">
                  <strong>画布还没有组件</strong>
                  <span>前往“添加”选择推荐或组件类型。</span>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
      <div
        id="dashboard-inspector-panel-properties"
        className="inspector-tab-panel"
        role="tabpanel"
        aria-labelledby="dashboard-inspector-tab-properties"
        hidden={tab !== 'properties'}
      >
        {tab === 'properties' && (
          <Suspense fallback={<div className="inspector-body loading-feedback"><div className="inspector-empty">正在加载组件属性...</div></div>}>
            <LazyDashboardWidgetPropertiesPanel
              payload={payload}
              filters={filters}
              selectedWidget={selectedWidget}
              updateWidget={updateWidget}
              saveDashboard={saveDashboard}
              dashboardDirty={dashboardDirty}
              onOpenView={onOpenView}
            />
          </Suspense>
        )}
      </div>
      <div
        id="dashboard-inspector-panel-data"
        className="inspector-body"
        role="tabpanel"
        aria-labelledby="dashboard-inspector-tab-data"
        hidden={tab !== 'data'}
      >
        {tab === 'data' && (
          <>
          {selectedWidget?.type === 'text' ? (
            <div className="data-source-card inspector-data-empty">
              <span>选中组件</span>
              <strong>文本组件不读取数据源</strong>
              <p>它只用于记录看板结论、说明和备注。</p>
            </div>
          ) : selectedWidget?.dataMode === 'relationship' ? (
            <div className="data-source-card">
              <span>选中跨表组件</span>
              <strong>{selectedSourceSummary.label}</strong>
              <div>
                {selectedSourceSummary.tableKeys.map((tableKey) => (
                  <em key={tableKey}>{dashboardTableName(payload, tableKey)}：{formatCompactNumber(getPayloadTableRowCount(payload, tableKey))} 行</em>
                ))}
              </div>
              <p>该组件读取关系两侧数据；映射字段、聚合和筛选以当前关系配置为准。</p>
            </div>
          ) : (
            <>
              <div className="data-source-card">
                <span>{selectedWidget ? '选中组件数据源' : '当前数据集'}</span>
                <strong>{selectedWidget ? selectedSourceSummary.label : activeSource?.name ?? '未选择'}</strong>
                <div>
                  <em>{formatCompactNumber(getPayloadTableRowCount(payload, activeSourceTableKey))} 行</em>
                  <em>{activeSourceColumns.length} 字段</em>
                </div>
              </div>
              <div className="inspector-section">
                <span className="inspector-label">日期 / 时间字段</span>
                <div className="field-chip-list">
                  {activeDateColumns.slice(0, 24).map((column) => <span key={column}>{column}</span>)}
                  {!activeDateColumns.length && <span>未识别到日期或时间字段</span>}
                </div>
              </div>
              <div className="inspector-section">
                <span className="inspector-label">维度字段</span>
                <div className="field-chip-list">
                  {(activeDimensionColumns.length ? activeDimensionColumns : activeSourceColumns).slice(0, 24).map((column) => <span key={column}>{column}</span>)}
                </div>
              </div>
              <div className="inspector-section">
                <span className="inspector-label">数值字段</span>
                <div className="field-chip-list">
                  {activeNumericColumns.slice(0, 24).map((column) => <span key={column}>{column}</span>)}
                  {!activeNumericColumns.length && <span>未识别到明显数值字段</span>}
                </div>
              </div>
              <div className="inspector-section">
                <span className="inspector-label">编号字段</span>
                <div className="field-chip-list">
                  {activeIdentifierColumns.slice(0, 24).map((column) => <span key={column}>{column}</span>)}
                  {!activeIdentifierColumns.length && <span>未识别到 ID / 编号字段</span>}
                </div>
              </div>
            </>
          )}
            <div className="inspector-section">
              <Button block icon={<IconUpload />} onClick={() => openPanel('tableImport')}>导入数据源</Button>
              <Button block icon={<IconFilter />} onClick={() => openPanel('filter')}>打开筛选中心</Button>
            </div>
          </>
        )}
      </div>
    </aside>
  );
}
