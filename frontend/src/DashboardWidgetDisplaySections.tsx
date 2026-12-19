import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';

import { capabilityBoolean, capabilityDefault, capabilityNumber, getChartCapability, getRegisteredWidgetTypes, WIDGET_NAME } from './chartCapabilities';
import { clampInteger, isIdentifierColumn } from './dashboardModel';
import { getDashboardFilterSourceTableKey, getWidgetView } from './dashboardWidgetModel';
import { WIDGET_ICON } from './dashboardWidgetPresentation';
import { getCalculatedFieldsForTable, uniqueFieldNames } from './tableFieldModel';
import { getDefaultFilterOperatorForField } from './tableFilterModel';
import type {
  DashboardBarOrientation,
  DashboardDataPayload,
  DashboardPieShape,
  DashboardSlicerDisplay,
  DashboardValueFormat,
  DashboardWidget,
  TableQueryTimeGrain,
} from './types';

const VALUE_FORMAT_OPTIONS: Array<{ label: string; value: DashboardValueFormat }> = [
  { label: '自动（完整数字）', value: 'auto' }, { label: '原始数字', value: 'plain' },
  { label: '中文单位（万/亿）', value: 'compact' }, { label: '人民币', value: 'currency' }, { label: '百分比', value: 'percent' },
];
const SLICER_DISPLAY_OPTIONS: Array<{ label: string; value: DashboardSlicerDisplay }> = [
  { label: '快捷选项', value: 'list' }, { label: '下拉选项', value: 'dropdown' }, { label: '日期/数值范围', value: 'range' },
];
const BAR_ORIENTATION_OPTIONS: Array<{ label: string; value: DashboardBarOrientation }> = [
  { label: '竖向柱状', value: 'vertical' }, { label: '横向条形', value: 'horizontal' },
];
const TIME_GRAIN_OPTIONS: Array<{ label: string; value: '' | TableQueryTimeGrain }> = [
  { label: '原始值', value: '' }, { label: '按日', value: 'day' }, { label: '按月', value: 'month' },
  { label: '按季', value: 'quarter' }, { label: '按年', value: 'year' },
];
const PIE_SHAPE_OPTIONS: Array<{ label: string; value: DashboardPieShape }> = [
  { label: '环形图', value: 'donut' }, { label: '饼图', value: 'pie' },
];
const SORT_BY_OPTIONS: Array<{ label: string; value: NonNullable<DashboardWidget['sortBy']> }> = [
  { label: '按指标值', value: 'metric' }, { label: '按维度名', value: 'dimension' },
];
const RANKING_MODE_OPTIONS: Array<{ label: string; value: NonNullable<DashboardWidget['rankingMode']> }> = [
  { label: '普通图', value: 'standard' }, { label: '排行榜', value: 'ranked' },
];
export function DashboardWidgetDisplaySections({
  payload,
  selectedWidget,
  updateWidget,
}: {
  payload: DashboardDataPayload;
  selectedWidget: DashboardWidget;
  updateWidget: (widget: DashboardWidget) => void;
}) {
  const update = (patch: Partial<DashboardWidget>) => updateWidget({ ...selectedWidget, ...patch });
  const isRankedBar = selectedWidget.type === 'bar' && selectedWidget.rankingMode === 'ranked';
  const capability = getChartCapability(payload, selectedWidget.type);
  const visualTypes: DashboardWidget['type'][] = ['bar', 'line', 'pie', 'stacked-bar', 'scatter', 'heatmap', 'waterfall', 'treemap', 'histogram'];
  const axisTypes: DashboardWidget['type'][] = ['bar', 'line', 'stacked-bar', 'scatter', 'heatmap', 'waterfall', 'histogram'];
  const registeredWidgetTypes = getRegisteredWidgetTypes(payload).filter((type) => (
    type !== 'pivot'
    && (selectedWidget.dataMode !== 'relationship'
      || capabilityBoolean(getChartCapability(payload, type), 'supportsRelationship', false))
  ));
  const supportsCrossFilter = capabilityBoolean(capability, 'supportsCrossFilter', false)
    && (selectedWidget.dataMode !== 'relationship' || !!getDashboardFilterSourceTableKey(payload, selectedWidget));
  const supportsDrillDown = capabilityBoolean(capability, 'supportsDrillDown', false);
  const slicerTableKey = getWidgetView(payload, selectedWidget)?.tableKey ?? selectedWidget.tableKey ?? '';
  const slicerCalculatedFields = getCalculatedFieldsForTable(payload, slicerTableKey, false);
  const slicerColumns = uniqueFieldNames([
    ...(payload.tableColumns[slicerTableKey] ?? []),
    ...slicerCalculatedFields.map((field) => field.name),
  ]);
  const slicerRangeSupported = Boolean(
    selectedWidget.dimension
    && getDefaultFilterOperatorForField(
      selectedWidget.dimension,
      (payload.tableData[slicerTableKey] ?? []).slice(0, 500),
      slicerColumns,
      slicerCalculatedFields,
    ) === 'between'
  );
  const limitTypes: DashboardWidget['type'][] = ['bar', 'line', 'pie', 'table', 'slicer', 'stacked-bar', 'scatter', 'heatmap', 'waterfall', 'treemap'];
  const sortTypes: DashboardWidget['type'][] = ['bar', 'line', 'pie', 'slicer', 'stacked-bar', 'scatter', 'heatmap', 'waterfall', 'treemap'];
  const maximumItems = capabilityNumber(
    capability,
    selectedWidget.type === 'scatter' ? 'maxPoints' : selectedWidget.type === 'heatmap' ? 'maxCells' : 'maxCategories',
    selectedWidget.type === 'scatter' ? 1000 : 500,
  );
  function changeWidgetType(type: DashboardWidget['type']) {
    if (type === 'text') {
      updateWidget({
        ...selectedWidget,
        type,
        subtitle: selectedWidget.subtitle || '经营分析说明',
        tableKey: undefined,
        viewKey: undefined,
        dataMode: 'table',
        dimension: undefined,
        secondaryDimension: undefined,
        measure: undefined,
        secondaryMeasure: undefined,
        metricKey: undefined,
        metricName: undefined,
        metricFormulaText: undefined,
        metricFormulaName: undefined,
        metricFormulaDraftPrompt: undefined,
        aggregation: 'count',
        filters: [],
        crossFilter: false,
        drillDown: false,
        globalFilterTarget: false,
        capabilityWarning: undefined,
      });
      return;
    }
    const nextCapability = getChartCapability(payload, type);
    const keepsSecondaryDimension = ['stacked-bar', 'heatmap', 'treemap'].includes(type);
    const keepsSecondaryMeasure = type === 'scatter';
    const fieldOnlyMetric = type === 'scatter' || type === 'histogram';
    updateWidget({
      ...selectedWidget,
      type,
      dimension: type === 'histogram' || type === 'metric' ? undefined : selectedWidget.dimension,
      secondaryDimension: keepsSecondaryDimension ? selectedWidget.secondaryDimension : undefined,
      secondaryMeasure: keepsSecondaryMeasure ? selectedWidget.secondaryMeasure : undefined,
      secondaryAggregation: keepsSecondaryMeasure ? selectedWidget.secondaryAggregation ?? 'sum' : undefined,
      histogramBins: type === 'histogram'
        ? selectedWidget.histogramBins ?? capabilityDefault(nextCapability, 'bins', 12)
        : undefined,
      metricKey: fieldOnlyMetric ? undefined : selectedWidget.metricKey,
      metricName: fieldOnlyMetric ? undefined : selectedWidget.metricName,
      metricFormulaText: fieldOnlyMetric ? undefined : selectedWidget.metricFormulaText,
      metricFormulaName: fieldOnlyMetric ? undefined : selectedWidget.metricFormulaName,
      metricFormulaDraftPrompt: fieldOnlyMetric ? undefined : selectedWidget.metricFormulaDraftPrompt,
      aggregation: type === 'histogram' ? 'count' : selectedWidget.aggregation,
      topN: capabilityDefault(nextCapability, 'topN', selectedWidget.topN ?? 12),
      showLegend: capabilityDefault(nextCapability, 'showLegend', selectedWidget.showLegend ?? true),
      showAxis: capabilityDefault(nextCapability, 'showAxis', selectedWidget.showAxis ?? true),
      crossFilter: capabilityBoolean(nextCapability, 'supportsCrossFilter', false) ? selectedWidget.crossFilter ?? true : false,
      drillDown: capabilityBoolean(nextCapability, 'supportsDrillDown', false) ? selectedWidget.drillDown ?? true : false,
      globalFilterTarget: type === 'slicer' ? false : selectedWidget.globalFilterTarget,
      capabilityWarning: undefined,
    });
  }
  return (
    <>
      <div className="inspector-section">
        <span className="inspector-label">展示方式</span>
        <div className="option-grid">
          {registeredWidgetTypes.map((type) => (
            <button
              key={type}
              type="button"
              className={selectedWidget.type === type ? 'active' : ''}
              onClick={() => changeWidgetType(type)}
              title={WIDGET_NAME[type]}
            >
              {WIDGET_ICON[type]}<span>{WIDGET_NAME[type]}</span>
            </button>
          ))}
        </div>
      </div>
      {sortTypes.includes(selectedWidget.type) && (
        <div className="inspector-section">
          <span className="inspector-label">排序与限制</span>
          {!isRankedBar && sortTypes.includes(selectedWidget.type) && (
            <div className="config-row">
              <span>排序依据</span>
              <Select
                value={selectedWidget.sortBy ?? 'metric'}
                size="small"
                className="ui-control-compact"
                optionList={SORT_BY_OPTIONS}
                onChange={(sortBy) => update({ sortBy: sortBy as DashboardWidget['sortBy'] })}
              />
            </div>
          )}
          {!isRankedBar && (
            <div className="config-row">
              <span>排序</span>
              <Select
                value={selectedWidget.sortDirection ?? 'desc'}
                size="small"
                className="ui-control-compact"
                optionList={[{ label: '降序', value: 'desc' }, { label: '升序', value: 'asc' }]}
                onChange={(sortDirection) => update({ sortDirection: sortDirection as DashboardWidget['sortDirection'] })}
              />
            </div>
          )}
          {selectedWidget.type === 'bar' && (
            <div className="config-row">
              <span>展示模式</span>
              <Select
                value={selectedWidget.rankingMode ?? 'standard'}
                size="small"
                className="ui-control-compact"
                optionList={RANKING_MODE_OPTIONS}
                onChange={(rankingMode) => {
                  const nextRankingMode = rankingMode as DashboardWidget['rankingMode'];
                  update({
                    rankingMode: nextRankingMode,
                    sortBy: nextRankingMode === 'ranked' ? 'metric' : selectedWidget.sortBy,
                    sortDirection: nextRankingMode === 'ranked' ? 'desc' : selectedWidget.sortDirection,
                  });
                }}
              />
            </div>
          )}
          {isRankedBar && (
            <div className="inspector-notice">
              <span>排行榜固定按指标值从高到低排列，名次从上到下依次为 1、2、3…</span>
            </div>
          )}
          {limitTypes.includes(selectedWidget.type) && (
            <div className="config-row">
              <span>{selectedWidget.type === 'table' ? '预览行数' : selectedWidget.type === 'slicer' ? '选项数量' : 'Top N'}</span>
              <Input
                size="small"
                value={String(selectedWidget.topN ?? capabilityDefault(capability, 'topN', 12))}
                className="ui-control-compact"
                onChange={(value) => {
                  const parsed = Number(value);
                  update({ topN: Number.isFinite(parsed) ? Math.max(1, Math.min(maximumItems, parsed)) : capabilityDefault(capability, 'topN', 12) });
                }}
              />
            </div>
          )}
        </div>
      )}
      {selectedWidget.type === 'slicer' && (
        <div className="inspector-section">
          <span className="inspector-label">交互筛选器</span>
          <div className="slicer-mode-grid">
            {SLICER_DISPLAY_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                className={(selectedWidget.slicerDisplay ?? 'list') === option.value ? 'active' : ''}
                disabled={option.value === 'range' && !slicerRangeSupported}
                aria-pressed={(selectedWidget.slicerDisplay ?? 'list') === option.value}
                title={option.value === 'range' && !slicerRangeSupported ? '范围模式仅支持日期、时间或数值字段' : option.label}
                onClick={() => update({
                  slicerDisplay: option.value,
                  slicerMultiSelect: option.value === 'range' ? false : selectedWidget.slicerMultiSelect,
                })}
              >
                {option.label}
              </button>
            ))}
          </div>
          {selectedWidget.dimension && isIdentifierColumn(selectedWidget.dimension) && (
            <div className="inspector-notice warning">
              <span>这个字段可能是编号，取值很多。交互筛选器更适合状态、类别、日期等可重用选项。</span>
            </div>
          )}
          <div className="toggle-list">
            <label>
              <input
                type="checkbox"
                checked={selectedWidget.slicerMultiSelect === true}
                disabled={(selectedWidget.slicerDisplay ?? 'list') === 'range'}
                onChange={(event) => update({ slicerMultiSelect: event.target.checked })}
              />
              允许多选
            </label>
            <label>
              <input
                type="checkbox"
                checked={selectedWidget.slicerSearchable !== false}
                disabled={(selectedWidget.slicerDisplay ?? 'list') === 'range'}
                onChange={(event) => update({ slicerSearchable: event.target.checked })}
              />
              显示搜索框
            </label>
          </div>
        </div>
      )}
      {!['text', 'slicer', 'table'].includes(selectedWidget.type) && (
        <div className="inspector-section">
          <span className="inspector-label">数值显示</span>
          <div className="config-row">
            <span>格式</span>
            <Select
              value={selectedWidget.valueFormat ?? 'auto'}
              size="small"
              className="ui-control-compact"
              optionList={VALUE_FORMAT_OPTIONS}
              onChange={(valueFormat) => update({ valueFormat: valueFormat as DashboardValueFormat })}
            />
          </div>
          <div className="config-row">
            <span>小数位</span>
            <Input
              size="small"
              value={String(selectedWidget.decimalPlaces ?? 2)}
              className="ui-control-compact"
              onChange={(value) => update({ decimalPlaces: clampInteger(value, 2, 0, 4) })}
            />
          </div>
        </div>
      )}
      {selectedWidget.type === 'table' && (
        <div className="inspector-section">
          <span className="inspector-label">明细表</span>
          <div className="config-row">
            <span>预览列数</span>
            <Input
              size="small"
              value={String(selectedWidget.tableColumnLimit ?? 6)}
              className="ui-control-compact"
              onChange={(value) => update({ tableColumnLimit: clampInteger(value, 6, 1, 20) })}
            />
          </div>
        </div>
      )}
      {visualTypes.includes(selectedWidget.type) && (
        <div className="inspector-section">
          <span className="inspector-label">样式</span>
          {visualTypes.includes(selectedWidget.type) && (
            <>
              {['bar', 'stacked-bar'].includes(selectedWidget.type) && (
                <div className="config-row">
                  <span>方向</span>
                  <Select
                    value={selectedWidget.barOrientation ?? 'vertical'}
                    size="small"
                    className="ui-control-compact"
                    optionList={BAR_ORIENTATION_OPTIONS}
                    onChange={(barOrientation) => update({ barOrientation: barOrientation as DashboardBarOrientation })}
                  />
                </div>
              )}
              {selectedWidget.type === 'line' && (
                <>
                  {selectedWidget.dataMode !== 'relationship' && <div className="config-row">
                    <span>时间粒度</span>
                    <Select
                      value={selectedWidget.timeGrain ?? ''}
                      size="small"
                      className="ui-control-compact"
                      optionList={TIME_GRAIN_OPTIONS}
                      onChange={(timeGrain) => update({
                        timeGrain: timeGrain ? timeGrain as TableQueryTimeGrain : undefined,
                        sortDirection: timeGrain ? 'asc' : selectedWidget.sortDirection,
                      })}
                    />
                  </div>}
                  <div className="toggle-list compact">
                    <label><input type="checkbox" checked={selectedWidget.lineSmooth !== false} onChange={(event) => update({ lineSmooth: event.target.checked })} /> 平滑折线</label>
                    <label><input type="checkbox" checked={selectedWidget.areaFill === true} onChange={(event) => update({ areaFill: event.target.checked })} /> 面积填充</label>
                  </div>
                </>
              )}
              {selectedWidget.type === 'pie' && (
                <div className="config-row">
                  <span>形态</span>
                  <Select
                    value={selectedWidget.pieShape ?? 'donut'}
                    size="small"
                    className="ui-control-compact"
                    optionList={PIE_SHAPE_OPTIONS}
                    onChange={(pieShape) => update({ pieShape: pieShape as DashboardPieShape })}
                  />
                </div>
              )}
              {axisTypes.includes(selectedWidget.type) && (
                <div className="axis-title-grid">
                  <label>
                    <span>X 轴标题</span>
                    <Input size="small" placeholder="自动" value={selectedWidget.xAxisTitle ?? ''} onChange={(xAxisTitle) => update({ xAxisTitle })} />
                  </label>
                  <label>
                    <span>Y 轴标题</span>
                    <Input size="small" placeholder="自动" value={selectedWidget.yAxisTitle ?? ''} onChange={(yAxisTitle) => update({ yAxisTitle })} />
                  </label>
                </div>
              )}
              <div className="config-row">
                <span>图例名称</span>
                <Input
                  size="small"
                  placeholder="自动"
                  value={selectedWidget.legendTitle ?? ''}
                  className="ui-control-compact"
                  onChange={(legendTitle) => update({ legendTitle })}
                />
              </div>
            </>
          )}
          <div className="toggle-list">
            <label><input type="checkbox" checked readOnly /> 显示标题</label>
            <label><input type="checkbox" checked={selectedWidget.showLegend !== false} onChange={(event) => update({ showLegend: event.target.checked })} /> 显示图例</label>
            {axisTypes.includes(selectedWidget.type) && <label><input type="checkbox" checked={selectedWidget.showAxis !== false} onChange={(event) => update({ showAxis: event.target.checked })} /> 显示坐标轴</label>}
            {selectedWidget.type !== 'scatter' && <label><input type="checkbox" checked={selectedWidget.showDataLabel === true} onChange={(event) => update({ showDataLabel: event.target.checked })} /> 显示数据标签</label>}
          </div>
        </div>
      )}
      {selectedWidget.type !== 'text' && (
        <div className="inspector-section">
          <span className="inspector-label">交互</span>
          <div className="toggle-list">
            {supportsCrossFilter && <label><input type="checkbox" checked={selectedWidget.crossFilter !== false} onChange={(event) => update({ crossFilter: event.target.checked })} /> 双击图表联动筛选</label>}
            {supportsDrillDown && <label><input type="checkbox" checked={selectedWidget.drillDown !== false} onChange={(event) => update({ drillDown: event.target.checked })} /> 允许查看明细下钻</label>}
          </div>
        </div>
      )}
    </>
  );
}
