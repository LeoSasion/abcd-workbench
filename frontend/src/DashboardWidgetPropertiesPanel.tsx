import { isWorkspaceTableModule } from './workspaceNavigation';
import { lazy, Suspense, useCallback, useLayoutEffect, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDeleteStroked, IconPlus, IconSetting } from '@douyinfe/semi-icons';

import { previewFormula, suggestFormula } from './formulaApi';
import type { FormulaPreviewResult } from './formulaApi';
import { WIDGET_ICON } from './dashboardWidgetPresentation';
import { WIDGET_NAME } from './chartCapabilities';
import { DashboardWidgetAdvancedSettings } from './DashboardWidgetAdvancedSettings';
import { FieldPicker, FilterFieldPicker } from './FieldPicker';
import { FilterValueEditor } from './FilterValueEditor';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import {
  createFilterRule, getDefaultFilterOperatorForField, getEmptyValueForOperator, isFilterFieldDateLike,
} from './tableFilterModel';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope } from './workspaceClient';
import { getViewColumns } from './viewModel';
import {
  getCalculatedFieldNames, getCalculatedFieldsForTable, getDetailColumns, getMetricColumns, uniqueFieldNames,
} from './tableFieldModel';
import {
  findTableModule, getDashboardWidgetConfigurationIssue, getWidgetFilterEditor, inferMeasureColumns, isIdentifierColumn,
} from './dashboardModel';
import { WidgetConfigurationIssueNotice } from './DashboardWidgetCardChrome';
import {
  getCustomMetricFormulaName,
  getFormulaMetrics,
  getWidgetView,
  hasCustomMetricFormula,
  retargetWidgetToView,
  retargetWidgetToTable,
} from './dashboardWidgetModel';
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardValueFormat,
  DashboardWidget,
  MetricDefinitionConfig,
  TableViewConfig,
} from './types';

const RelationshipWidgetSettings = lazy(() => import('./RelationshipWidgetSettings'));
const AnalysisDefinitionPanel = lazy(() => import('./AnalysisDefinitionPanel'));

const AGGREGATION_OPTIONS = [
  { label: '记录计数', value: 'count' }, { label: '去重计数', value: 'count-distinct' }, { label: '求和', value: 'sum' }, { label: '平均值', value: 'avg' },
  { label: '最大值', value: 'max' }, { label: '最小值', value: 'min' },
];
function getMetricDisplayLabel(metric: MetricDefinitionConfig | undefined): string {
  if (!metric) return '';
  return metric.metricType === 'formula' ? `${metric.name}（公式）` : metric.name;
}

export function DashboardWidgetPropertiesPanel({
  payload,
  filters,
  selectedWidget,
  updateWidget,
  saveDashboard,
  dashboardDirty,
  onOpenView,
}: {
  payload: DashboardDataPayload;
  filters: DashboardFilterRule[];
  selectedWidget?: DashboardWidget;
  updateWidget: (widget: DashboardWidget) => void;
  saveDashboard: () => void;
  dashboardDirty: boolean;
  onOpenView: (view: TableViewConfig) => void;
}) {
  const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
  const selectedView = selectedWidget ? getWidgetView(payload, selectedWidget) : undefined;
  const selectedTableKey = selectedView?.tableKey ?? selectedWidget?.tableKey ?? '';
  const selectedFormulaMetrics = getFormulaMetrics(payload, selectedTableKey);
  const selectedFormulaMetric = selectedFormulaMetrics.find((metric) => metric.metricKey === selectedWidget?.metricKey);
  const selectedHasCustomMetricFormula = hasCustomMetricFormula(selectedWidget);
  const selectedCustomMetricName = getCustomMetricFormulaName(selectedWidget);
  const [widgetFormulaPreview, setWidgetFormulaPreview] = useState<FormulaPreviewResult | null>(null);
  const [formulaAction, setFormulaAction] = useState<'preview' | 'suggest' | null>(null);
  const latestWidget = useRef(selectedWidget);
  const requestScope = getPayloadRequestScope(payload);
  const resetFormulaAction = useCallback(() => setFormulaAction(null), []);
  const { cancel: cancelWidgetFormulaRequest, run: runWidgetFormulaRequest } = useMetadataActionChannel(resetFormulaAction);
  useLayoutEffect(() => { latestWidget.current = selectedWidget; }, [selectedWidget]);
  useLayoutEffect(() => {
    setWidgetFormulaPreview(null);
    return cancelWidgetFormulaRequest;
  }, [selectedWidget?.id, selectedTableKey, selectedWidget?.metricFormulaText,
    requestScope?.userWorkspaceKey, requestScope?.workspaceKey, cancelWidgetFormulaRequest]);
  const sourceOptions = [
    ...tableModules.map((module) => ({ label: `表 · ${module.name}`, value: `table:${module.tableKey}` })),
    ...payload.config.tableViews.map((view) => {
      const tableName = findTableModule(payload, view.tableKey)?.name ?? view.tableKey;
      return { label: `视图 · ${view.name}（${tableName}）`, value: `view:${view.viewKey}` };
    }),
  ];
  const rows = selectedTableKey ? payload.tableData[selectedTableKey] ?? [] : [];
  const rawColumns = selectedTableKey ? payload.tableColumns[selectedTableKey] ?? [] : [];
  const detailColumns = selectedView && selectedWidget?.type === 'table' ? getDetailColumns(payload, selectedTableKey) : undefined;
  const columns = selectedView ? getViewColumns(selectedView, detailColumns ?? rawColumns) : rawColumns;
  const calculatedFields = getCalculatedFieldNames(payload, selectedTableKey);
  const calculatedFieldConfigs = getCalculatedFieldsForTable(payload, selectedTableKey, false);
  const metricColumns = getMetricColumns(payload, selectedTableKey, rawColumns);
  const filterColumns = uniqueFieldNames(selectedView ? [...columns, ...calculatedFields] : metricColumns);
  const formulaCandidateFields = uniqueFieldNames(metricColumns);
  const recommendedMeasureOptions = [
    ...calculatedFieldConfigs.filter((field) => String(field.valueType ?? 'number').toLowerCase() === 'number').map((field) => field.name),
    ...inferMeasureColumns(rows, columns).filter((field) => !calculatedFields.includes(field)),
  ];
  const selectedSource = findTableModule(payload, selectedTableKey);
  const selectedSourceLabel = selectedWidget?.type === 'text'
    ? '文本说明'
    : selectedView ? `视图：${selectedView.name}` : selectedSource?.name ?? '未选择数据源';
  const configurationIssue = selectedWidget
    ? getDashboardWidgetConfigurationIssue(payload, selectedWidget)
    : null;
  const selectedMeasureLooksLikeId = Boolean(
    selectedWidget?.measure
    && isIdentifierColumn(selectedWidget.measure)
    && selectedWidget.aggregation !== 'count'
    && selectedWidget.aggregation !== 'count-distinct'
    && recommendedMeasureOptions.length,
  );
  const { filters: selectedWidgetFilters, missing, editable } = getWidgetFilterEditor(selectedWidget, detailColumns ?? metricColumns, filterColumns);
  function applyWidgetSource(widget: DashboardWidget, value: string) {
    const [kind, key] = value.split(':');
    if (kind === 'view') {
      const view = payload.config.tableViews.find((item) => item.viewKey === key);
      if (!view) return;
      updateWidget(retargetWidgetToView(payload, widget, view));
      return;
    }
    updateWidget(retargetWidgetToTable(payload, tableModules, widget, key));
  }
  function updateWidgetFilter(filterId: string, patch: Partial<DashboardFilterRule>) {
    if (!selectedWidget) return;
    const nextFilters = selectedWidgetFilters.map((filter) => (filter.id === filterId ? { ...filter, ...patch } : filter));
    updateWidget({ ...selectedWidget, filters: nextFilters });
  }
  function updateWidgetFilterField(filter: DashboardFilterRule, field: string) {
    if (!filterColumns.includes(field)) return;
    const operator = getDefaultFilterOperatorForField(field, rows, filterColumns, calculatedFieldConfigs);
    updateWidgetFilter(filter.id, { field, operator, value: getEmptyValueForOperator(operator) });
  }
  function updateWidgetFilterOperator(filter: DashboardFilterRule, operator: DashboardFilterOperator) {
    updateWidgetFilter(filter.id, { operator, value: getEmptyValueForOperator(operator) });
  }
  function addWidgetFilter() {
    if (!selectedWidget || !filterColumns.length) return;
    const field = filterColumns[0];
    const operator = getDefaultFilterOperatorForField(field, rows, filterColumns, calculatedFieldConfigs);
    updateWidget({
      ...selectedWidget,
      filters: [...selectedWidgetFilters, { ...createFilterRule(field), operator, value: getEmptyValueForOperator(operator) }],
    });
  }
  function clearWidgetFilters() {
    if (!selectedWidget || !selectedWidgetFilters.length) return;
    updateWidget({ ...selectedWidget, filters: [] });
  }
  type WidgetFormulaPatch = Partial<Pick<DashboardWidget, 'metricFormulaText' | 'metricFormulaName' | 'metricFormulaDraftPrompt'>>;
  function applyWidgetCustomFormula(widget: DashboardWidget, patch: WidgetFormulaPatch) {
    setWidgetFormulaPreview(null);
    updateWidget({
      ...widget,
      ...patch,
      metricKey: undefined,
      metricName: undefined,
      measure: undefined,
      aggregation: 'count',
    });
  }
  function updateWidgetCustomFormula(patch: WidgetFormulaPatch) {
    if (!selectedWidget) return;
    cancelWidgetFormulaRequest();
    applyWidgetCustomFormula(selectedWidget, patch);
  }
  function insertWidgetFormulaField(field: string) {
    if (!selectedWidget) return;
    const current = selectedWidget.metricFormulaText ?? '';
    updateWidgetCustomFormula({ metricFormulaText: `${current}${current.trim() ? ' ' : ''}[${field}]` });
  }
  function previewWidgetCustomFormula() {
    if (!selectedWidget || !selectedTableKey) return;
    const formulaText = selectedWidget.metricFormulaText?.trim() ?? '';
    if (!formulaText) {
      Toast.warning('请先输入自定义公式');
      return;
    }
    void runWidgetFormulaRequest(requestScope, (options) => previewFormula({
      scope: 'metric',
      tableKey: selectedTableKey,
      metricName: selectedCustomMetricName,
      formulaText,
    }, options), ({ formulaPreview }) => {
      setWidgetFormulaPreview(formulaPreview);
      Toast.success('自定义公式预览通过，请保存看板后生效');
    }, '自定义公式预览失败', (busy) => setFormulaAction(busy ? 'preview' : null), true)
      .catch(() => setWidgetFormulaPreview(null));
  }
  function suggestWidgetCustomFormula() {
    if (!selectedWidget || !selectedTableKey) return;
    const originalPrompt = selectedWidget.metricFormulaDraftPrompt;
    const prompt = originalPrompt?.trim() || selectedWidget.title || selectedWidget.metricFormulaName || '';
    if (!prompt.trim()) {
      Toast.warning('请先描述计算规则，例如：净额等于收入减去成本');
      return;
    }
    void runWidgetFormulaRequest(requestScope, (options) => suggestFormula({
      scope: 'metric',
      tableKey: selectedTableKey,
      prompt,
      currentFormula: selectedWidget.metricFormulaText,
    }, options), ({ formulaSuggestion }) => {
      const current = latestWidget.current;
      if (!current || current.metricFormulaDraftPrompt !== originalPrompt) return;
      applyWidgetCustomFormula(current, {
        metricFormulaText: formulaSuggestion.formulaText,
        metricFormulaName: formulaSuggestion.metricName || current.metricFormulaName || current.title || '自定义公式',
        metricFormulaDraftPrompt: prompt,
      });
      Toast.success('AI 已生成公式草案，请预览后保存看板');
    }, 'AI 生成公式失败', (busy) => setFormulaAction(busy ? 'suggest' : null));
  }
  return (
        <div className="inspector-body">
          {selectedWidget ? (
            <>
              <div className="selected-widget-summary">
                <div className="selected-widget-icon">{WIDGET_ICON[selectedWidget.type]}</div>
                <div>
                  <span>{WIDGET_NAME[selectedWidget.type]}</span>
                  <strong>{selectedWidget.title}</strong>
                  <em>{selectedSourceLabel}</em>
                </div>
              </div>
              {configurationIssue && <WidgetConfigurationIssueNotice issue={configurationIssue} context="inspector" />}
              {selectedWidget.analysisDefinition && (
                <Suspense fallback={null}>
                  <AnalysisDefinitionPanel
                    compact
                    definition={selectedWidget.analysisDefinition}
                    receipt={selectedWidget.analysisReceipt}
                  />
                </Suspense>
              )}
              <div className="inspector-section">
                <span className="inspector-label">基础属性</span>
                <Input prefix="标题" value={selectedWidget.title} onChange={(title) => updateWidget({ ...selectedWidget, title })} />
                <Input prefix="副标题" value={selectedWidget.subtitle ?? ''} onChange={(subtitle) => updateWidget({ ...selectedWidget, subtitle })} />
                {selectedWidget.type === 'text' ? (
                  <div className="inspector-notice">
                    <span>文本组件不读取数据源，用来写看板结论、复盘备注或解释说明。</span>
                  </div>
                ) : (
                  <Select
                    prefix="数据源"
                    value={selectedWidget.viewKey ? `view:${selectedWidget.viewKey}` : `table:${selectedWidget.tableKey ?? ''}`}
                    disabled={selectedWidget.dataMode === 'relationship' || selectedWidget.type === 'pivot'}
                    className="ui-control-full-width"
                    optionList={sourceOptions}
                    onChange={(value) => applyWidgetSource(selectedWidget, String(value))}
                  />
                )}
                {selectedView && (
                  <div className="inspector-notice inspector-view-source">
                    <div>
                      <strong>{selectedWidget.type === 'pivot' ? '使用透视视图口径' : '使用保存视图口径'}</strong>
                      <span>{selectedWidget.type === 'pivot'
                        ? `当前组件读取“${selectedView.name}”的行、列、值、格式和总计设置；这些设置需要在透视视图中调整。`
                        : `当前组件读取“${selectedView.name}”视图，会自动应用该视图保存的字段、筛选、排序和搜索条件。`}</span>
                    </div>
                    <Button size="small" onClick={() => onOpenView(selectedView)}>打开视图</Button>
                  </div>
                )}
                {selectedWidget.dataMode === 'relationship' && selectedWidget.relationship &&
                  <Suspense fallback={<span>正在加载跨表设置…</span>}>
                    <RelationshipWidgetSettings key={selectedWidget.id} widget={selectedWidget} payload={payload}
                      filters={filters} onApply={updateWidget} invalid={!!configurationIssue} />
                  </Suspense>}
              </div>
              {selectedWidget.type === 'text' && (
                <div className="inspector-section">
                  <span className="inspector-label">正文</span>
                  <textarea
                    className="text-content-editor"
                    value={selectedWidget.textContent ?? ''}
                    placeholder="输入看板结论、异常说明、复盘备注或行动建议"
                    onChange={(event) => updateWidget({ ...selectedWidget, textContent: event.target.value })}
                  />
                </div>
              )}
              {selectedWidget.dataMode !== 'relationship' && selectedWidget.type !== 'metric' && selectedWidget.type !== 'text' && selectedWidget.type !== 'histogram' && selectedWidget.type !== 'pivot' && (
                <div className="inspector-section">
                  <span className="inspector-label">{selectedWidget.type === 'scatter' ? '分类维度（可选）' : '维度'}</span>
                  <FieldPicker
                    mode="dimension"
                    value={selectedWidget.dimension}
                    rows={rows}
                    columns={columns}
                    calculatedFieldConfigs={calculatedFieldConfigs}
                    onChange={(dimension) => updateWidget({ ...selectedWidget, dimension: String(dimension) })}
                  />
                </div>
              )}
              {selectedWidget.dataMode !== 'relationship' && ['stacked-bar', 'heatmap', 'treemap'].includes(selectedWidget.type) && (
                <div className="inspector-section">
                  <span className="inspector-label">{selectedWidget.type === 'treemap' ? '层级维度（可选）' : '系列维度'}</span>
                  <FieldPicker
                    mode="dimension"
                    value={selectedWidget.secondaryDimension}
                    rows={rows}
                    columns={columns.filter((field) => field !== selectedWidget.dimension)}
                    calculatedFieldConfigs={calculatedFieldConfigs}
                    onChange={(secondaryDimension) => updateWidget({ ...selectedWidget, secondaryDimension: String(secondaryDimension) })}
                  />
                  {selectedWidget.type === 'treemap' && selectedWidget.secondaryDimension && (
                    <Button size="small" onClick={() => updateWidget({ ...selectedWidget, secondaryDimension: undefined })}>清除层级维度</Button>
                  )}
                </div>
              )}
              {selectedWidget.dataMode !== 'relationship' && selectedWidget.type === 'histogram' && (
                <div className="inspector-section">
                  <span className="inspector-label">分布字段</span>
                  <FieldPicker
                    mode="measure"
                    value={selectedWidget.measure}
                    rows={rows}
                    columns={metricColumns}
                    calculatedFields={calculatedFields}
                    calculatedFieldConfigs={calculatedFieldConfigs}
                    onChange={(measure) => updateWidget({
                      ...selectedWidget,
                      measure: String(measure),
                      metricKey: undefined,
                      metricName: undefined,
                      metricFormulaText: undefined,
                      metricFormulaName: undefined,
                      metricFormulaDraftPrompt: undefined,
                      aggregation: 'count',
                    })}
                  />
                  <div className="config-row">
                    <span>分箱数量</span>
                    <Input
                      size="small"
                      value={String(selectedWidget.histogramBins ?? 12)}
                      className="ui-control-compact"
                      onChange={(value) => {
                        const parsed = Number(value);
                        updateWidget({ ...selectedWidget, histogramBins: Number.isFinite(parsed) ? Math.max(2, Math.min(50, Math.round(parsed))) : 12 });
                      }}
                    />
                  </div>
                </div>
              )}
              {selectedWidget.dataMode !== 'relationship' && selectedWidget.type === 'scatter' && (
                <div className="inspector-section">
                  <span className="inspector-label">X / Y 指标</span>
                  <FieldPicker
                    mode="measure"
                    value={selectedWidget.measure}
                    rows={rows}
                    columns={metricColumns}
                    calculatedFields={calculatedFields}
                    calculatedFieldConfigs={calculatedFieldConfigs}
                    onChange={(measure) => updateWidget({ ...selectedWidget, measure: String(measure), metricKey: undefined, metricFormulaText: undefined })}
                  />
                  <Select
                    prefix="X 聚合"
                    value={selectedWidget.aggregation ?? 'sum'}
                    className="ui-control-full-width"
                    optionList={AGGREGATION_OPTIONS.filter((option) => option.value !== 'count')}
                    onChange={(aggregation) => updateWidget({ ...selectedWidget, aggregation: aggregation as DashboardWidget['aggregation'] })}
                  />
                  <FieldPicker
                    mode="measure"
                    value={selectedWidget.secondaryMeasure}
                    rows={rows}
                    columns={metricColumns.filter((field) => field !== selectedWidget.measure)}
                    calculatedFields={calculatedFields}
                    calculatedFieldConfigs={calculatedFieldConfigs}
                    onChange={(secondaryMeasure) => updateWidget({ ...selectedWidget, secondaryMeasure: String(secondaryMeasure) })}
                  />
                  <Select
                    prefix="Y 聚合"
                    value={selectedWidget.secondaryAggregation ?? 'sum'}
                    className="ui-control-full-width"
                    optionList={AGGREGATION_OPTIONS.filter((option) => option.value !== 'count')}
                    onChange={(secondaryAggregation) => updateWidget({ ...selectedWidget, secondaryAggregation: secondaryAggregation as DashboardWidget['secondaryAggregation'] })}
                  />
                </div>
              )}
              {selectedWidget.dataMode !== 'relationship' && !['text', 'slicer', 'histogram', 'scatter', 'pivot'].includes(selectedWidget.type) && (
                <div className="inspector-section">
                  <span className="inspector-label">指标</span>
                  <Select
                    prefix="指标口径"
                    value={selectedHasCustomMetricFormula ? 'custom' : selectedWidget.metricKey ? `metric:${selectedWidget.metricKey}` : 'field'}
                    className="ui-control-full-width"
                    optionList={[
                      { label: '普通字段聚合', value: 'field' },
                      { label: '自定义公式', value: 'custom' },
                      ...selectedFormulaMetrics.map((metric) => ({ label: getMetricDisplayLabel(metric), value: `metric:${metric.metricKey}` })),
                    ]}
                    onChange={(value) => {
                      const text = String(value);
                      if (text === 'field') {
                        updateWidget({
                          ...selectedWidget,
                          metricKey: undefined,
                          metricName: undefined,
                          metricFormulaText: undefined,
                          metricFormulaName: undefined,
                          metricFormulaDraftPrompt: undefined,
                        });
                        return;
                      }
                      if (text === 'custom') {
                        const defaultMeasure = selectedWidget.measure || recommendedMeasureOptions[0] || metricColumns[0] || '';
                        updateWidget({
                          ...selectedWidget,
                          metricKey: undefined,
                          metricName: undefined,
                          metricFormulaText: selectedWidget.metricFormulaText || (defaultMeasure ? `SUM([${defaultMeasure}])` : ''),
                          metricFormulaName: selectedWidget.metricFormulaName || selectedWidget.title || '自定义公式',
                          metricFormulaDraftPrompt: selectedWidget.metricFormulaDraftPrompt || selectedWidget.title || '',
                          measure: undefined,
                          aggregation: 'count',
                        });
                        return;
                      }
                      const metric = selectedFormulaMetrics.find((item) => `metric:${item.metricKey}` === text);
                      if (metric) {
                        updateWidget({
                          ...selectedWidget,
                          metricKey: metric.metricKey,
                          metricName: metric.name,
                          metricFormulaText: undefined,
                          metricFormulaName: undefined,
                          metricFormulaDraftPrompt: undefined,
                          measure: undefined,
                          aggregation: 'count',
                          valueFormat: String(metric.format?.type ?? selectedWidget.valueFormat ?? 'auto') as DashboardValueFormat,
                        });
                      }
                    }}
                  />
                  {selectedFormulaMetric ? (
                    <div className="inspector-notice formula-metric-notice">
                      <span>{selectedWidget.type === 'table' ? '明细仅应用指标的筛选条件' : '当前使用公式计算：' + (selectedFormulaMetric.formulaText || selectedFormulaMetric.name)}</span>
                    </div>
                  ) : selectedHasCustomMetricFormula ? (
                    <div className="widget-custom-formula-editor">
                      <Input
                        value={selectedWidget.metricFormulaName ?? selectedWidget.title}
                        placeholder="公式显示名"
                        onChange={(metricFormulaName) => updateWidgetCustomFormula({ metricFormulaName })}
                      />
                      <textarea
                        className="widget-custom-formula-input"
                        value={selectedWidget.metricFormulaText ?? ''}
                        placeholder="例如：SUM([收入]) 或 SAFE_DIVIDE(SUM([费用]),SUM([收入]))"
                        onChange={(event) => updateWidgetCustomFormula({ metricFormulaText: event.currentTarget.value })}
                      />
                      <div className="formula-chip-list compact">
                        {formulaCandidateFields.slice(0, 24).map((field) => (
                          <button key={field} type="button" onClick={() => insertWidgetFormulaField(field)}>{field}</button>
                        ))}
                      </div>
                      <textarea
                        className="widget-custom-formula-prompt"
                        value={selectedWidget.metricFormulaDraftPrompt ?? ''}
                        placeholder="让 AI 生成公式：例如“净额等于收入减去成本”"
                        onChange={(event) => {
                          if (formulaAction === 'suggest') cancelWidgetFormulaRequest();
                          updateWidget({ ...selectedWidget, metricFormulaDraftPrompt: event.currentTarget.value });
                        }}
                      />
                      <div className="widget-custom-formula-actions">
                        <Button size="small" loading={formulaAction === 'suggest'} onClick={() => void suggestWidgetCustomFormula()}>AI写公式</Button>
                        <Button size="small" loading={formulaAction === 'preview'} onClick={() => void previewWidgetCustomFormula()}>预览公式</Button>
                      </div>
                      {widgetFormulaPreview ? (
                        <div className="inspector-notice formula-metric-notice">
                          <span>预览通过：{widgetFormulaPreview.rows[0] ? String(Object.values(widgetFormulaPreview.rows[0])[0] ?? '') : '暂无结果'}。保存看板后生效。</span>
                        </div>
                      ) : (
                        <div className="inspector-notice">
                          <span>这是组件内临时口径，不会出现在口径管理里。需要复用时，请到“口径管理”保存为正式公式。</span>
                        </div>
                      )}
                    </div>
                  ) : (
                    <>
                      <FieldPicker
                        mode="measure"
                        value={selectedWidget.measure}
                        rows={rows}
                        columns={metricColumns}
                        calculatedFields={calculatedFields}
                        calculatedFieldConfigs={calculatedFieldConfigs}
                        onChange={(measure) => updateWidget({
                          ...selectedWidget,
                          measure: String(measure),
                          metricKey: undefined,
                          metricName: undefined,
                          metricFormulaText: undefined,
                          metricFormulaName: undefined,
                          metricFormulaDraftPrompt: undefined,
                        })}
                      />
                      <Select
                        value={selectedWidget.aggregation ?? (selectedWidget.measure ? 'sum' : 'count')}
                        className="ui-control-full-width"
                        optionList={AGGREGATION_OPTIONS}
                        onChange={(aggregation) => updateWidget({
                          ...selectedWidget,
                          aggregation: aggregation as DashboardWidget['aggregation'],
                          metricKey: undefined,
                          metricName: undefined,
                          metricFormulaText: undefined,
                          metricFormulaName: undefined,
                          metricFormulaDraftPrompt: undefined,
                        })}
                      />
                    </>
                  )}
                  {!selectedFormulaMetric && !selectedHasCustomMetricFormula && selectedMeasureLooksLikeId && (
                    <div className="inspector-notice warning">
                      <span>当前指标像 ID / 编号字段，不建议求和或平均。</span>
                      <button type="button" onClick={() => updateWidget({
                        ...selectedWidget,
                        measure: recommendedMeasureOptions[0],
                        metricKey: undefined,
                        metricName: undefined,
                        metricFormulaText: undefined,
                        metricFormulaName: undefined,
                        metricFormulaDraftPrompt: undefined,
                        aggregation: 'sum',
                        valueFormat: 'auto',
                      })}
                      >
                        改用推荐指标
                      </button>
                    </div>
                  )}
                </div>
              )}
              {editable && (
                <div className="inspector-section">
                  <div className="inspector-section-head">
                    <span className="inspector-label">组件筛选</span>
                    <div className="inspector-section-actions">
                      <Button size="small" icon={<IconPlus />} onClick={addWidgetFilter} disabled={!filterColumns.length}>添加</Button>
                      <Button size="small" onClick={clearWidgetFilters} disabled={!selectedWidgetFilters.length}>清空</Button>
                    </div>
                  </div>
                  {missing.length > 0 && (
                    <div className="inspector-notice warning">筛选字段已失效（{missing.join('、')}），请替换、停用或删除。</div>
                  )}
                  <div className="widget-filter-list">
                    {selectedWidgetFilters.length ? selectedWidgetFilters.map((filter) => (
                      <div className="widget-filter-rule" key={filter.id}>
                        <label className="filter-toggle">
                          <input
                            type="checkbox"
                            checked={filter.enabled}
                            onChange={(event) => updateWidgetFilter(filter.id, { enabled: event.target.checked })}
                          />
                        </label>
                        <FilterFieldPicker
                          value={filter.field}
                          rows={rows}
                          columns={filterColumns}
                          calculatedFieldConfigs={calculatedFieldConfigs}
                          onChange={(field) => updateWidgetFilterField(filter, field)}
                        />
                        <Select
                          value={filter.operator}
                          className="ui-control-full-width"
                          optionList={FILTER_OPERATOR_OPTIONS}
                          onChange={(operator) => updateWidgetFilterOperator(filter, operator as DashboardFilterOperator)}
                        />
                        <FilterValueEditor
                          filter={filter}
                          fieldIsDateLike={isFilterFieldDateLike(filter.field, calculatedFieldConfigs)}
                          onChange={(value) => updateWidgetFilter(filter.id, { value })}
                        />
                        <Button
                          aria-label="删除组件筛选条件"
                          icon={<IconDeleteStroked />}
                          theme="borderless"
                          title="删除组件筛选条件"
                          type="danger"
                          onClick={() => updateWidget({ ...selectedWidget, filters: selectedWidgetFilters.filter((item) => item.id !== filter.id) })}
                        />
                      </div>
                    )) : (
                      <div className="widget-filter-empty">当前组件跟随全局筛选和视图筛选，没有额外局部条件。</div>
                    )}
                  </div>
                </div>
              )}
              <DashboardWidgetAdvancedSettings payload={payload} selectedWidget={selectedWidget} updateWidget={updateWidget} dashboardDirty={dashboardDirty} saveDashboard={saveDashboard} />
            </>
          ) : (
            <div className="inspector-empty">
              <IconSetting />
              <strong>未选择组件</strong>
              <span>点击画布中的指标卡或图表后，在这里调整属性。</span>
            </div>
          )}
        </div>
  );
}
