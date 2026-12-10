import { useCallback, useMemo } from "react";
import Empty from "@douyinfe/semi-ui/lib/es/empty";
import { QueryOperationFeedback } from './OperationFeedback';
import { buildChartOption, Chart, type ChartDatum } from "./charting";
import { capabilityNumber, getChartCapability, validateWidgetCapability, WIDGET_NAME } from './chartCapabilities';
import {
  aggregateRows,
  calculateMetricValue,
  clampInteger,
  findTableModule,
  formatCompactNumber,
  formatWidgetValue,
  getAggregationLabel,
  getEffectiveWidgetSortBy,
  getEffectiveWidgetSortDirection,
  inferDimensionColumns,
  inferMeasureColumns,
  toNumber,
} from "./dashboardModel";
import {
  applyLocalViewRows,
  buildWidgetGroupField,
  formatDimensionLabel,
  getDashboardApplicableFilters,
  getDashboardFieldControlFilter,
  getCustomMetricFormulaName,
  getFormulaMetrics,
  getTableMetricName,
  getWidgetGroupOutputName,
  getWidgetView,
  hasCustomMetricFormula,
  mergeFiltersForColumns,
  normalizeWidgetFilters,
} from "./dashboardWidgetModel";
import { WIDGET_ICON, type WidgetSelectionHandler } from './dashboardWidgetPresentation';
import { DashboardRelationshipWidgetCard } from './DashboardRelationshipWidgetCard';
import { DashboardPivotWidgetCard } from './DashboardPivotWidgetCard';
import { DashboardSlicerControls } from './DashboardSlicerControls';
import {
  getWidgetCardClassName,
  WidgetCardActions,
  WidgetCardHead,
} from './DashboardWidgetCardChrome';
import { WidgetMiniTable } from './DashboardWidgetMiniTable';
import { getWidgetCardInteractionProps } from './dashboardWidgetPresentation';
import {
  getCalculatedFieldsForTable,
  getDefaultVisibleColumns,
  getFieldConfigMap,
  getMetricColumns,
  uniqueFieldNames,
} from "./tableFieldModel";
import { encodeRangeFilterValue, getDefaultFilterOperatorForField, isFilterFieldDateLike } from "./tableFilterModel";
import { useTableQueryResult } from "./useTableQueryResult";
import { useNearViewport } from './useNearViewport';
import { getViewColumns, getViewFilters, getViewSearch, getViewSort } from "./viewModel";
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  TableFieldConfig,
  TableQueryRequest,
} from "./types";

export type WidgetCardProps = {
  widget: DashboardWidget;
  payload: DashboardDataPayload;
  themeRevision: number;
  selected: boolean;
  editMode: boolean;
  filters: DashboardFilterRule[];
  onSelect: WidgetSelectionHandler;
  onDuplicate: (widget: DashboardWidget) => void;
  onRemove: (widget: DashboardWidget) => void;
  onCrossFilter: (widget: DashboardWidget, field: string, value: string) => void;
  onSetFieldFilter: (widget: DashboardWidget, field: string, operator: DashboardFilterOperator, value: string, message?: string, activeFilterId?: string) => void;
  onClearFilter: (widget: DashboardWidget, field: string, activeFilterId?: string) => void;
  onDrillDown: (widget: DashboardWidget, pointFilters?: DashboardFilterRule[]) => void;
};

export function WidgetCard(props: WidgetCardProps) {
  const { widget } = props;
  const { ref, ready } = useNearViewport(props.editMode || widget.type === 'text');
  if (!ready) return (
    <article ref={ref} className={getWidgetCardClassName(widget, props)} data-deferred>
      <WidgetCardHead {...props} subtitle={widget.subtitle ?? ''} />
    </article>
  );
  if (widget.dataMode === 'relationship') {
    return <DashboardRelationshipWidgetCard {...props} />;
  }
  if (widget.type === 'pivot') {
    return <DashboardPivotWidgetCard {...props} />;
  }
  return <TableWidgetCard {...props} />;
}

function TableWidgetCard({
  widget,
  payload,
  themeRevision,
  selected,
  editMode,
  filters,
  onSelect,
  onDuplicate,
  onRemove,
  onCrossFilter,
  onSetFieldFilter,
  onClearFilter,
  onDrillDown,
}: WidgetCardProps) {
  const widgetView = getWidgetView(payload, widget);
  const widgetTableKey = widgetView?.tableKey ?? widget.tableKey;
  const { columns, calculatedFieldConfigs, calculatedMeasureFields, formulaMetrics, metricColumns, sourceRows,
    fieldConfigMap, viewColumns, ordinaryTableColumns, viewFilters, viewSort } = useMemo(() => {
    const calculatedFieldConfigs = getCalculatedFieldsForTable(payload, widgetTableKey, false);
    const columns = uniqueFieldNames(getMetricColumns(payload, widgetTableKey));
    const viewColumns = widgetView ? getViewColumns(widgetView, columns) : columns;
    return {
      columns,
      calculatedFieldConfigs,
      calculatedMeasureFields: calculatedFieldConfigs.filter((field) => String(field.valueType ?? 'number').toLowerCase() === 'number').map((field) => field.name),
      formulaMetrics: getFormulaMetrics(payload, widgetTableKey),
      metricColumns: columns,
      sourceRows: widgetTableKey ? payload.tableData[widgetTableKey] ?? [] : [],
      fieldConfigMap: widgetTableKey ? getFieldConfigMap(payload, widgetTableKey) : new Map<string, TableFieldConfig>(),
      viewColumns,
      ordinaryTableColumns: widgetTableKey && !widgetView ? getDefaultVisibleColumns(payload, widgetTableKey) : viewColumns,
      viewFilters: widgetView ? getViewFilters(widgetView, columns) : [],
      viewSort: widgetView ? getViewSort(widgetView, columns) : [],
    };
  }, [payload, widgetTableKey, widgetView]);
  const selectedFormulaMetric = formulaMetrics.find((metric) => metric.metricKey === widget.metricKey);
  const customMetricFormulaActive = hasCustomMetricFormula(widget);
  const customMetricFormulaName = getCustomMetricFormulaName(widget);
  const widgetFilters = useMemo(
    () => normalizeWidgetFilters(widget.filters, columns),
    [columns, widget.filters],
  );
  const dashboardFilters = useMemo(
    () => getDashboardApplicableFilters(payload, widget, filters),
    [filters, payload, widget],
  );
  const viewSearch = widgetView ? getViewSearch(widgetView) : '';
  const effectiveFilters = useMemo(
    () => mergeFiltersForColumns(columns, viewFilters, dashboardFilters, widgetFilters),
    [columns, dashboardFilters, viewFilters, widgetFilters],
  );
  const rows = useMemo(
    () => applyLocalViewRows(sourceRows, columns, effectiveFilters, viewSearch, viewSort),
    [columns, effectiveFilters, sourceRows, viewSearch, viewSort],
  );
  const tableColumnLimit = clampInteger(widget.tableColumnLimit, 6, 1, 20);
  const tableRowLimit = clampInteger(widget.topN, 8, 1, 500);
  const visibleColumns = useMemo(() => (widget.type === 'table' ? ordinaryTableColumns : viewColumns).slice(0, tableColumnLimit), [widget.type, ordinaryTableColumns, viewColumns, tableColumnLimit]);
  const inferredDimension = widget.dimension || inferDimensionColumns(viewColumns)[0] || viewColumns[0] || '';
  const slicerDimension = widget.type === 'slicer' ? inferredDimension : '';
  const slicerFilters = useMemo(
    () => slicerDimension ? mergeFiltersForColumns(columns, viewFilters, dashboardFilters.filter((filter) => !(
      filter.sourceTableKey === widgetTableKey && filter.field === slicerDimension
    )), widgetFilters) : [],
    [columns, dashboardFilters, slicerDimension, viewFilters, widgetFilters, widgetTableKey],
  );
  const slicerActiveFilter = widget.type === 'slicer'
    ? getDashboardFieldControlFilter(payload, widget, filters, slicerDimension)
    : undefined;
  const slicerRangeSupported = Boolean(
    slicerDimension
    && getDefaultFilterOperatorForField(
      slicerDimension,
      sourceRows.slice(0, 500),
      columns,
      calculatedFieldConfigs,
    ) === 'between'
  );
  const slicerRangeValueType = isFilterFieldDateLike(slicerDimension, calculatedFieldConfigs) ? 'date' : 'number';
  const inferredMeasure = widget.metricKey || customMetricFormulaActive
    ? ''
    : widget.measure || (widget.aggregation === 'count' ? '' : calculatedMeasureFields[0] || inferMeasureColumns(rows, metricColumns)[0] || '');
  const inferredSecondaryDimension = widget.secondaryDimension
    || inferDimensionColumns(viewColumns).find((field) => field !== inferredDimension)
    || viewColumns.find((field) => field !== inferredDimension)
    || '';
  const inferredSecondaryMeasure = widget.type === 'scatter'
    ? widget.secondaryMeasure || calculatedMeasureFields.find((field) => field !== inferredMeasure)
      || inferMeasureColumns(rows, metricColumns).find((field) => field !== inferredMeasure) || ''
    : '';
  const chartCapability = getChartCapability(payload, widget.type);
  const tableQueryRequest = useMemo<TableQueryRequest | null>(() => {
    if (!widgetTableKey || !columns.length || widget.dataMode === 'relationship' || widget.type === 'text') return null;
    const queryBase = { mode: 'aggregate' as const, tableKey: widgetTableKey, filters: effectiveFilters, search: viewSearch };
    if (widget.type === 'metric') {
      const measure = widget.measure || '';
      return {
        ...queryBase,
        ...(customMetricFormulaActive ? {
          metricFormulaText: widget.metricFormulaText?.trim(), metricFormulaName: customMetricFormulaName,
        } : widget.metricKey ? { metricKey: widget.metricKey } : {
          measure, aggregation: measure ? (widget.aggregation ?? 'sum') : 'count',
        }),
        limit: 1,
      };
    }
    if (widget.type === 'table') {
      return {
        ...queryBase,
        mode: 'detail',
        columns: visibleColumns,
        sort: viewSort,
        limit: tableRowLimit,
        offset: 0,
      };
    }
    if (widget.type === 'histogram') {
      const field = widget.measure || inferredMeasure;
      if (!field) return null;
      return {
        ...queryBase,
        histogram: {
          field,
          bins: clampInteger(
            widget.histogramBins,
            Number(chartCapability?.defaults?.bins ?? 12),
            2,
            capabilityNumber(chartCapability, 'maxBins', 50),
          ),
        },
        limit: capabilityNumber(chartCapability, 'maxBins', 50),
      };
    }
    const dimension = inferredDimension;
    if (widget.type === 'slicer') {
      if (!dimension) return null;
      return {
        ...queryBase,
        groupFields: [dimension],
        aggregation: 'count',
        filters: slicerFilters,
        sort: [{
          field: getEffectiveWidgetSortBy(widget) === 'dimension' ? dimension : '记录数',
          direction: getEffectiveWidgetSortDirection(widget),
        }],
        limit: widget.slicerSearchable !== false ? 500 : tableRowLimit,
      };
    }
    if (widget.type === 'scatter') {
      const primaryMeasure = widget.measure || inferredMeasure;
      const secondaryMeasure = widget.secondaryMeasure || inferredSecondaryMeasure;
      if (!primaryMeasure || !secondaryMeasure || primaryMeasure === secondaryMeasure) return null;
      const primaryAggregation = widget.aggregation ?? 'sum';
      const secondaryAggregation = widget.secondaryAggregation ?? 'sum';
      const primaryName = getTableMetricName(primaryAggregation, primaryMeasure);
      const secondaryName = getTableMetricName(secondaryAggregation, secondaryMeasure);
      return {
        ...queryBase,
        groupFields: dimension ? [buildWidgetGroupField(widget, dimension)] : [],
        measures: [
          { field: primaryMeasure, aggregation: primaryAggregation, alias: primaryName },
          { field: secondaryMeasure, aggregation: secondaryAggregation, alias: secondaryName },
        ],
        sort: [{ field: primaryName, direction: widget.sortDirection ?? 'desc' }],
        limit: Math.min(
          clampInteger(widget.topN, Number(chartCapability?.defaults?.topN ?? 200), 1, 1000),
          capabilityNumber(chartCapability, 'maxPoints', 1000),
        ),
      };
    }
    if (!dimension) return null;
    const measure = widget.metricKey || customMetricFormulaActive ? '' : widget.measure || inferredMeasure;
    const aggregation = measure ? (widget.aggregation ?? 'sum') : 'count';
    const groupField = buildWidgetGroupField(widget, dimension);
    const groupOutputName = getWidgetGroupOutputName(widget, dimension);
    const needsSecondaryDimension = widget.type === 'stacked-bar' || widget.type === 'heatmap';
    const supportsSecondaryDimension = needsSecondaryDimension || widget.type === 'treemap';
    const secondaryDimension = supportsSecondaryDimension
      ? widget.secondaryDimension || (needsSecondaryDimension ? inferredSecondaryDimension : '')
      : '';
    if (needsSecondaryDimension && (!secondaryDimension || secondaryDimension === dimension)) return null;
    const groupFields: TableQueryRequest['groupFields'] = [groupField];
    if (secondaryDimension && secondaryDimension !== dimension) groupFields.push(secondaryDimension);
    return {
      ...queryBase,
      groupFields,
      measure,
      aggregation,
      metricKey: widget.metricKey,
      metricFormulaText: customMetricFormulaActive ? widget.metricFormulaText?.trim() : undefined,
      metricFormulaName: customMetricFormulaActive ? customMetricFormulaName : undefined,
      sort: [{
        field: widget.type === 'line' && widget.timeGrain
          ? groupOutputName
          : (getEffectiveWidgetSortBy(widget) === 'dimension' ? groupOutputName : (selectedFormulaMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(aggregation, measure)))),
        direction: widget.type === 'line' && widget.timeGrain ? 'asc' : getEffectiveWidgetSortDirection(widget),
      }],
      limit: Math.min(
        clampInteger(widget.topN, Number(chartCapability?.defaults?.topN ?? 12), 1, 500),
        capabilityNumber(chartCapability, widget.type === 'heatmap' ? 'maxCells' : 'maxCategories', 500),
      ),
    };
  }, [chartCapability, columns, customMetricFormulaActive, customMetricFormulaName, effectiveFilters, inferredDimension, inferredMeasure, inferredSecondaryDimension, inferredSecondaryMeasure, selectedFormulaMetric?.name, slicerFilters, tableRowLimit, viewColumns, viewSearch, viewSort, visibleColumns, widget, widgetTableKey]);
  const tableQuery = useTableQueryResult(payload, tableQueryRequest);
  const initialQueryPending = Boolean(tableQueryRequest) && !tableQuery.result && !tableQuery.error
    && (tableQuery.status === 'idle' || tableQuery.loading);
  const slicerRangeCountRequest = useMemo<TableQueryRequest | null>(() => {
    if (
      widget.type !== 'slicer'
      || widget.slicerDisplay !== 'range'
      || !widgetTableKey
      || !slicerRangeSupported
      || slicerActiveFilter?.operator !== 'between'
    ) return null;
    return {
      mode: 'aggregate',
      tableKey: widgetTableKey,
      aggregation: 'count',
      filters: mergeFiltersForColumns(
        columns,
        viewFilters,
        dashboardFilters.filter((filter) => !(
          filter.sourceTableKey === widgetTableKey && filter.field === slicerDimension
        )),
        [slicerActiveFilter],
        widgetFilters,
      ),
      search: viewSearch,
      limit: 1,
    };
  }, [columns, dashboardFilters, slicerActiveFilter, slicerDimension, slicerRangeSupported, viewFilters, viewSearch, widget.slicerDisplay, widget.type, widgetFilters, widgetTableKey]);
  const slicerRangeCountQuery = useTableQueryResult(payload, slicerRangeCountRequest);
  const sqlAggregateResult = tableQuery.result?.mode === 'aggregate' ? tableQuery.result : null;
  const sqlDetailResult = tableQuery.result?.mode === 'detail' ? tableQuery.result : null;
  const hasSqlAggregateResult = Boolean(sqlAggregateResult);
  const hasSqlDetailResult = Boolean(sqlDetailResult);
  const useSampleAggregationFallback = Boolean(tableQuery.error) && !hasSqlAggregateResult;
  const useSampleDetailFallback = Boolean(tableQuery.error) && !hasSqlDetailResult;
  const sampleAggregationFallbackMessage = useSampleAggregationFallback ? `数据查询失败，当前仅显示样本兜底结果：${tableQuery.error}` : '';
  const sampleDetailFallbackMessage = useSampleDetailFallback ? `后端查询失败，当前仅显示前端样本明细：${tableQuery.error}` : '';
  const tableModule = findTableModule(payload, widgetTableKey);
  const isSourceBackedWidget = widget.type !== 'text' && widget.dataMode !== 'relationship';
  const tableSourceExists = Boolean(
    widgetTableKey && (tableModule || payload.tableColumns[widgetTableKey]),
  );
  const missingSavedView = isSourceBackedWidget && Boolean(widget.viewKey) && !widgetView;
  const missingTableSource = isSourceBackedWidget && (!widgetTableKey || !tableSourceExists);
  const sourceLabel = widgetView ? `视图：${widgetView.name}` : tableModule?.name ?? '未选择数据源';
  const widgetClassName = getWidgetCardClassName(widget, {
    selected,
    editMode,
    missingSource: missingSavedView || missingTableSource,
  });
  const widgetInteractionProps = {
    ...getWidgetCardInteractionProps(widget, editMode, selected, onSelect),
    'aria-busy': initialQueryPending || tableQuery.loading,
  };
  const aggregation = widget.aggregation ?? (widget.measure ? 'sum' : 'count');
  const aggregationLabel = getAggregationLabel(aggregation);
  const dataMappingLabel = selectedFormulaMetric
    ? `公式计算 · ${selectedFormulaMetric.name}`
    : customMetricFormulaActive
      ? `自定义公式 · ${customMetricFormulaName}`
      : widget.measure ? `${aggregationLabel} · ${widget.measure}` : aggregationLabel;
  const cardHeadProps = { widget, editMode, selected, onSelect, onDuplicate, onRemove };
  const drilldownWidgetActionLabel = `明细下钻：${widget.title}`;
  const queryFeedback = (
    <QueryOperationFeedback query={tableQuery} compact delayMs={2000} />
  );
  const dimension = inferredDimension;
  const numeric = inferredMeasure;
  const secondaryDimension = widget.secondaryDimension
    || (widget.type === 'stacked-bar' || widget.type === 'heatmap' ? inferredSecondaryDimension : '');
  const secondaryNumeric = inferredSecondaryMeasure;
  const chartAggregation = numeric ? (widget.aggregation ?? 'sum') : 'count';
  const chartAggregationLabel = getAggregationLabel(chartAggregation);
  const queryGroupName = tableQuery.result?.groups?.[0]?.outputName ?? dimension;
  const querySecondaryGroupName = tableQuery.result?.groups?.[1]?.outputName ?? secondaryDimension;
  const queryMetricName = tableQuery.result?.metricName ?? selectedFormulaMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(chartAggregation, numeric));
  const queryMetricNames = useMemo(() => tableQuery.result?.metricNames ?? [queryMetricName], [queryMetricName, tableQuery.result?.metricNames]);
  const chartRows = useMemo<ChartDatum[]>(() => {
    if (['metric', 'text', 'table', 'slicer'].includes(widget.type)) return [];
    if (sqlAggregateResult) {
      if (widget.type === 'histogram') {
        return sqlAggregateResult.rows.map((row) => ({
          name: String(row['区间'] ?? '未分箱'),
          value: toNumber(row['记录数']),
          rangeStart: toNumber(row['区间起点']),
          rangeEnd: toNumber(row['区间终点']),
        }));
      }
      if (widget.type === 'scatter') {
        return sqlAggregateResult.rows.map((row, index) => {
          const pointName = queryGroupName ? String(row[queryGroupName] ?? `数据点 ${index + 1}`) : `数据点 ${index + 1}`;
          return {
            name: pointName,
            filterName: pointName,
            x: toNumber(row[queryMetricNames[0]]),
            y: toNumber(row[queryMetricNames[1]]),
            value: toNumber(row[queryMetricNames[1]]),
          };
        });
      }
      if (widget.type === 'stacked-bar' || widget.type === 'heatmap') {
        return sqlAggregateResult.rows.map((row) => ({
          name: String(row[queryGroupName] ?? '未分类'),
          filterName: String(row[queryGroupName] ?? '未分类'),
          series: String(row[querySecondaryGroupName] ?? '未分类'),
          value: toNumber(row[queryMetricName]),
        }));
      }
      if (widget.type === 'treemap' && tableQuery.result?.groups?.[1]) {
        return sqlAggregateResult.rows.map((row) => ({
          name: String(row[querySecondaryGroupName] ?? '未分类'),
          parent: String(row[queryGroupName] ?? '未分类'),
          filterName: String(row[queryGroupName] ?? '未分类'),
          value: toNumber(row[queryMetricName]),
        }));
      }
      return sqlAggregateResult.rows.map((row) => ({
        name: String(row[queryGroupName] ?? '未分类'),
        value: toNumber(row[queryMetricName]),
      }));
    }
    if (useSampleAggregationFallback && dimension && ['bar', 'line', 'pie', 'waterfall'].includes(widget.type)) {
      return aggregateRows(rows, dimension, numeric, numeric ? widget.aggregation : 'count', {
        sortBy: getEffectiveWidgetSortBy(widget),
        sortDirection: widget.type === 'line' && widget.timeGrain ? 'asc' : getEffectiveWidgetSortDirection(widget),
        topN: widget.topN,
        timeGrain: widget.type === 'line' ? widget.timeGrain : undefined,
      });
    }
    return [];
  }, [
    dimension,
    hasSqlAggregateResult,
    numeric,
    queryGroupName,
    queryMetricName,
    queryMetricNames,
    querySecondaryGroupName,
    rows,
    sqlAggregateResult?.rows,
    tableQuery.result?.groups,
    useSampleAggregationFallback,
    widget,
  ]);
  const capabilityWidget = useMemo<DashboardWidget>(() => ({
    ...widget,
    dimension: widget.type === 'histogram' ? undefined : dimension || undefined,
    secondaryDimension: ['stacked-bar', 'heatmap', 'treemap'].includes(widget.type) ? secondaryDimension || undefined : undefined,
    measure: numeric || undefined,
    secondaryMeasure: widget.type === 'scatter' ? secondaryNumeric || undefined : undefined,
  }), [dimension, numeric, secondaryDimension, secondaryNumeric, widget]);
  const capabilityError = useMemo(
    () => widget.capabilityWarning || validateWidgetCapability(payload, capabilityWidget),
    [capabilityWidget, payload, widget.capabilityWarning],
  );
  const option = useMemo(
    () => chartRows.length ? buildChartOption(
      widget,
      chartRows,
      selectedFormulaMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : numeric) ?? '记录数',
    ) : {},
    [chartRows, customMetricFormulaActive, customMetricFormulaName, numeric, selectedFormulaMetric?.name, themeRevision, widget],
  );
  const chartInteractiveField = widget.type === 'histogram' ? numeric : dimension;
  const handleChartPointClick = useCallback((value: string) => {
    if (widget.type === 'histogram') {
      const bin = chartRows.find((item) => item.name === value);
      if (!numeric || bin?.rangeStart === undefined || bin.rangeEnd === undefined) return;
      onSetFieldFilter(
        widget,
        numeric,
        'between',
        encodeRangeFilterValue(String(bin.rangeStart), String(bin.rangeEnd)),
        `已按 ${numeric} 区间 ${value} 筛选`,
      );
      return;
    }
    if (dimension) onCrossFilter(widget, dimension, value);
  }, [chartRows, dimension, numeric, onCrossFilter, onSetFieldFilter, widget]);
  const chartInteractive = (widget.crossFilter !== false || widget.drillDown !== false) && Boolean(chartInteractiveField);
  const chartPointClick = (widget.crossFilter === false && widget.drillDown === false) || !chartInteractiveField
    ? undefined
    : handleChartPointClick;
  const chartContent = chartRows.length ? (
    <Chart option={option} ariaLabel={widget.title} interactive={chartInteractive} onPointClick={chartPointClick} />
  ) : <Empty title="缺少可绘制字段" description="请配置维度和指标" />;
  if (missingSavedView || missingTableSource) {
    const missingTitle = missingSavedView ? '保存视图已删除' : widgetTableKey ? '数据源已删除' : '未选择数据源';
    const missingDescription = missingSavedView
      ? `组件引用的视图 ${widget.viewKey ?? ''} 已不存在。`
      : widgetTableKey
        ? `组件引用的表 ${widgetTableKey} 已不存在。`
        : '这个组件还没有绑定数据源。';
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={widget.subtitle ?? sourceLabel} />
        <div className="missing-source-state">
          <strong>{missingTitle}</strong>
          <span>{missingDescription}</span>
          <em>点击组件后，可在右侧“属性”的数据源里重新选择；不再需要时可直接删除组件。</em>
        </div>
      </article>
    );
  }
  if (widget.type === 'metric') {
    const metricMeasure = widget.measure || '';
    const metricAggregation = metricMeasure ? (widget.aggregation ?? 'sum') : 'count';
    const metricName = tableQuery.result?.metricName ?? selectedFormulaMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(metricAggregation, metricMeasure));
    const hasMetricValue = hasSqlAggregateResult || useSampleAggregationFallback;
    const value = hasSqlAggregateResult
      ? toNumber(sqlAggregateResult?.rows[0]?.[metricName])
      : useSampleAggregationFallback
        ? calculateMetricValue(rows, widget)
        : 0;
    const rowCount = hasSqlAggregateResult
      ? sqlAggregateResult?.filteredRows ?? 0
      : useSampleAggregationFallback
        ? rows.length
        : 0;
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={widget.subtitle ?? sourceLabel} />
        {queryFeedback}
        {initialQueryPending ? null : hasMetricValue ? <strong>{formatWidgetValue(value, widget)}</strong> : <Empty title="等待统计结果" description="请检查数据源和指标配置" />}
        {sampleAggregationFallbackMessage && <span className="relationship-widget-error">{sampleAggregationFallbackMessage}</span>}
        <div className="metric-foot">
          <span>{dataMappingLabel}</span>
          {!initialQueryPending && (widget.drillDown !== false ? (
            <button
              type="button"
              className="metric-drilldown-button"
              aria-label={drilldownWidgetActionLabel}
              title={drilldownWidgetActionLabel}
              onClick={(event) => {
                event.stopPropagation();
                onDrillDown(widget);
              }}
            >
              {formatCompactNumber(rowCount)} 行
            </button>
          ) : (
            <em>{formatCompactNumber(rowCount)} 行</em>
          ))}
        </div>
      </article>
    );
  }
  if (widget.type === 'table') {
    const tableRows = hasSqlDetailResult ? sqlDetailResult?.rows ?? [] : useSampleDetailFallback ? rows.slice(0, tableRowLimit) : [];
    const tableColumns = hasSqlDetailResult ? sqlDetailResult?.columns ?? visibleColumns : visibleColumns;
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={widget.subtitle ?? sourceLabel} />
        {queryFeedback}
        {sampleDetailFallbackMessage && <span className="relationship-widget-error">{sampleDetailFallbackMessage}</span>}
        <WidgetMiniTable columns={tableColumns} rows={tableRows} fieldConfigs={fieldConfigMap} />
      </article>
    );
  }
  if (widget.type === 'text') {
    const textContent = widget.textContent?.trim() || '用于放置月度经营结论、异常解释或复盘备注。';
    const textTitle = widget.title?.trim() ?? '';
    const textSubtitle = widget.subtitle?.trim() ?? '';
    const hasTextTitle = Boolean(textTitle);
    const hasTextSubtitle = Boolean(textSubtitle);
    const hasTextMeta = hasTextTitle || hasTextSubtitle;
    const canInlineTextMeta = hasTextTitle && hasTextSubtitle && (textTitle.length + textSubtitle.length <= 22);
    return (
      <article className={`${widgetClassName} ${hasTextMeta ? 'has-text-meta' : 'empty-text-meta'}`} {...widgetInteractionProps}>
        <div className={`widget-head text-widget-head ${canInlineTextMeta ? 'compact' : 'stacked'} ${hasTextMeta ? 'has-meta' : 'empty-meta'}`}>
          <div className="text-widget-title-wrap">
            <span className="widget-type-chip">{WIDGET_ICON[widget.type]}{WIDGET_NAME[widget.type]}</span>
            {hasTextMeta && (
              <div className="text-widget-title-line">
                {hasTextTitle && <h3>{textTitle}</h3>}
                {hasTextSubtitle && <p>{textSubtitle}</p>}
              </div>
            )}
          </div>
          <WidgetCardActions widget={widget} editMode={editMode} selected={selected} onSelect={onSelect} onDuplicate={onDuplicate} onRemove={onRemove} />
        </div>
        <div className="text-block">
          <strong>结论区</strong>
          <span>{textContent}</span>
        </div>
      </article>
    );
  }
  if (widget.type === 'slicer') {
    const dimension = inferredDimension;
    const searchable = widget.slicerSearchable !== false && widget.slicerDisplay !== 'range';
    const slicerRows = dimension
      ? applyLocalViewRows(sourceRows, columns, slicerFilters, viewSearch, viewSort)
      : [];
    const slicerGroupName = tableQuery.result?.groups?.[0]?.outputName ?? dimension;
    const slicerMetricName = tableQuery.result?.metricName ?? '记录数';
    const allSlicerItems = hasSqlAggregateResult
      ? sqlAggregateResult?.rows.map((row) => ({
        name: String(row[slicerGroupName] ?? '未填写'),
        value: toNumber(row[slicerMetricName]),
      })) ?? []
      : useSampleAggregationFallback && dimension
        ? aggregateRows(slicerRows, dimension, undefined, 'count', { sortBy: widget.sortBy, sortDirection: widget.sortDirection, topN: searchable ? 500 : widget.topN ?? 12 })
        : [];
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={dimension ? `字段：${dimension}` : sourceLabel} />
        {queryFeedback}
        <DashboardSlicerControls
          widget={widget}
          dimension={dimension}
          items={allSlicerItems}
          activeFilter={slicerActiveFilter}
          rangeSupported={slicerRangeSupported}
          rangeValueType={slicerRangeValueType}
          rangeCountLoading={slicerRangeCountQuery.loading}
          rangeCountRows={slicerRangeCountQuery.result?.filteredRows ?? 0}
          queryLoading={initialQueryPending}
          fallbackMessage={sampleAggregationFallbackMessage}
          onSetFilter={(field, operator, value, message) => onSetFieldFilter(widget, field, operator, value, message, slicerActiveFilter?.id)}
          onClearFilter={(field) => onClearFilter(widget, field, slicerActiveFilter?.id)}
        />
      </article>
    );
  }
  return (
    <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={widget.subtitle ?? sourceLabel} />
      {queryFeedback}
      <div className="chart-mapping-row">
        {widget.type === 'histogram'
          ? <span>分箱字段：{numeric || '未配置'}</span>
          : <span>维度：{formatDimensionLabel(widget, dimension)}</span>}
        {['stacked-bar', 'heatmap', 'treemap'].includes(widget.type) && secondaryDimension && <span>系列：{secondaryDimension}</span>}
        {widget.type === 'scatter'
          ? <><span>X：{numeric || '未配置'}</span><span>Y：{secondaryNumeric || '未配置'}</span></>
          : widget.type !== 'histogram' && <span>指标：{selectedFormulaMetric ? `公式计算 · ${selectedFormulaMetric.name}` : customMetricFormulaActive ? `自定义公式 · ${customMetricFormulaName}` : numeric ? `${chartAggregationLabel} · ${numeric}` : '记录计数'}</span>}
        {widget.type === 'histogram' && <span>分箱：{chartRows.length || widget.histogramBins || 12}</span>}
        {widget.crossFilter !== false && chartInteractiveField && <span className="linkage-chip">双击联动</span>}
        {widget.drillDown !== false && <span className="drilldown-chip">明细下钻</span>}
      </div>
      {capabilityError ? (
        <Empty title="图表配置不完整" description={`${capabilityError}，请在右侧属性中调整字段。`} />
      ) : initialQueryPending ? null : tableQuery.error && !hasSqlAggregateResult ? (
        <>
          <span className="relationship-widget-error">{sampleAggregationFallbackMessage}</span>
          {chartContent}
        </>
      ) : chartContent}
    </article>
  );
}
