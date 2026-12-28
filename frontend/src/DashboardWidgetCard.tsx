import { useCallback, useMemo } from "react";
import Empty from "@douyinfe/semi-ui/lib/es/empty";
import { QueryOperationFeedback } from './OperationFeedback';
import { buildChartOption, Chart, type ChartDatum } from "./charting";
import { capabilityNumber, getChartCapability, validateWidgetCapability, WIDGET_NAME } from './chartCapabilities';
import {
  aggregateRows,
  clampInteger,
  findTableModule,
  formatCompactNumber,
  formatWidgetValue,
  getAggregationLabel,
  getDashboardWidgetSourceSummary,
  getEffectiveWidgetSortBy,
  getEffectiveWidgetSortDirection,
  inferDimensionColumns,
  inferMeasureColumns,
  toNumber,
} from "./dashboardModel";
import { blankCategoryLabel, categoryLabel, readMetricNumber } from './dashboardMetricValue';
import {
  applyLocalViewRows,
  buildWidgetGroupField,
  formatDimensionLabel,
  getDashboardApplicableFilters,
  getDashboardFieldControlFilter,
  getCustomMetricFormulaName,
  getTableMetricName,
  getWidgetGroupOutputName,
  getWidgetView,
  hasCustomMetricFormula,
  histogramFilters,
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
  getDetailColumns,
  getFieldConfigMap,
  getMetricColumns,
  uniqueFieldNames,
} from "./tableFieldModel";
import { createFilterRule, getDefaultFilterOperatorForField, isFilterFieldDateLike } from "./tableFilterModel";
import { useTableQueryResult, type ReportPreview } from "./useTableQueryResult";
import { useNearViewport } from './useNearViewport';
import { useSourceConflict, type DashboardSources } from './dashboardSourceVersions';
import { getViewColumns, getViewFilters, getViewSearch, getViewSearchScope, getViewSort } from "./viewModel";
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  TableFieldConfig,
  TableQueryRequest,
  TableViewConfig,
} from "./types";

export type WidgetCardProps = {
  sourceGuard?: DashboardSources;
  widget: DashboardWidget;
  payload: DashboardDataPayload;
  themeRevision: number;
  selected: boolean;
  editMode: boolean;
  filters: DashboardFilterRule[];
  onSelect: WidgetSelectionHandler;
  onDuplicate: (widget: DashboardWidget) => void;
  onRemove: (widget: DashboardWidget) => void;
  onCrossFilter: (widget: DashboardWidget, field: string, value: string, bounds?: DashboardFilterRule[], sourceVersion?: string) => void;
  onSetFieldFilter: (widget: DashboardWidget, field: string, operator: DashboardFilterOperator, value: string, message?: string, activeFilterId?: string) => void;
  onClearFilter: (widget: DashboardWidget, field: string, activeFilterId?: string) => void;
  onOpenView?: (view: TableViewConfig) => void;
  onPreview?: ReportPreview;
  onDrillDown: (widget: DashboardWidget, pointFilters?: DashboardFilterRule[], sourceVersion?: string) => void;
};

export function WidgetCard(props: WidgetCardProps) {
  const { widget } = props;
  const { ref, ready } = useNearViewport(props.editMode || widget.type === 'text' || !!props.onPreview);
  if (!ready) return (
    <article ref={ref} className={getWidgetCardClassName(widget, props)} data-deferred>
      <WidgetCardHead {...props} subtitle={widget.subtitle ?? ''} />
    </article>
  );
  if (widget.dataMode === 'relationship') {
    return <DashboardRelationshipWidgetCard {...props} />;
  }
  if (widget.type === 'pivot' && getDashboardWidgetSourceSummary(props.payload, widget).kind !== 'invalid') {
    return <DashboardPivotWidgetCard {...props} />;
  }
  return <TableWidgetCard {...props} />;
}

function TableWidgetCard({
  sourceGuard,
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
  onPreview,
  onOpenView,
}: WidgetCardProps) {
  const widgetView = getWidgetView(payload, widget);
  const widgetTableKey = widgetView?.tableKey ?? widget.tableKey;
  const { columns, calculatedFieldConfigs, calculatedMeasureFields, metricColumns, sourceRows,
    fieldConfigMap, viewColumns, ordinaryTableColumns, viewFilters, viewSort } = useMemo(() => {
    const calculatedFieldConfigs = getCalculatedFieldsForTable(payload, widgetTableKey, false);
    const native = uniqueFieldNames(getMetricColumns(payload, widgetTableKey));
    const columns = widgetView && widget.type === 'table' ? getDetailColumns(payload, widgetTableKey, native) : native;
    const viewColumns = widgetView ? getViewColumns(widgetView, columns) : columns;
    return {
      columns,
      calculatedFieldConfigs,
      calculatedMeasureFields: calculatedFieldConfigs.filter((field) => String(field.valueType ?? 'number').toLowerCase() === 'number').map((field) => field.name),
      metricColumns: native,
      sourceRows: widgetTableKey ? payload.tableData[widgetTableKey] ?? [] : [],
      fieldConfigMap: widgetTableKey ? getFieldConfigMap(payload, widgetTableKey) : new Map<string, TableFieldConfig>(),
      viewColumns,
      ordinaryTableColumns: widgetTableKey && !widgetView ? getDefaultVisibleColumns(payload, widgetTableKey) : viewColumns,
      viewFilters: widgetView ? getViewFilters(widgetView, columns) : [],
      viewSort: widgetView ? getViewSort(widgetView, columns) : [],
    };
  }, [payload, widget.type, widgetTableKey, widgetView]);
  const source = getDashboardWidgetSourceSummary(payload, widget);
  const selectedMetric = source.metricKey ? payload.config.metricDefinitions?.find((metric) =>
    metric.metricKey === source.metricKey && metric.tableKey === widgetTableKey && metric.enabled !== false) : undefined;
  const selectedFormulaMetric = selectedMetric?.metricType === 'formula' ? selectedMetric : undefined;
  const selectedBasicMetric = selectedFormulaMetric ? undefined : selectedMetric;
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
  const searchScope = useMemo(() => getViewSearchScope(widgetView), [widgetView]);
  const viewSearch = widgetView ? getViewSearch(widgetView) : '';
  const inferredDimension = widget.dimension || inferDimensionColumns(viewColumns)[0] || viewColumns[0] || '';
  const slicerDimension = widget.type === 'slicer' ? inferredDimension : '';
  const slicerActiveFilter = widget.type === 'slicer'
    ? getDashboardFieldControlFilter(payload, widget, filters, slicerDimension)
    : undefined;
  // Only the options list needs to see alternatives to its own selection.
  const excludedRule = widget.slicerDisplay === 'range' ? undefined : slicerActiveFilter;
  const effectiveFilters = useMemo(
    () => mergeFiltersForColumns(columns, viewFilters, dashboardFilters.filter(rule => rule !== excludedRule), widgetFilters),
    [columns, dashboardFilters, excludedRule, viewFilters, widgetFilters],
  );
  const rows = useMemo(
    () => applyLocalViewRows(sourceRows, columns, effectiveFilters, viewSearch, viewSort, searchScope),
    [columns, effectiveFilters, sourceRows, viewSearch, viewSort, searchScope],
  );
  const tableColumnLimit = clampInteger(widget.tableColumnLimit, 6, 1, 20);
  const tableRowLimit = clampInteger(widget.topN, 8, 1, 500);
  const visibleColumns = useMemo(() => (widget.type === 'table' ? ordinaryTableColumns : viewColumns).slice(0, tableColumnLimit), [widget.type, ordinaryTableColumns, viewColumns, tableColumnLimit]);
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
    const queryBase = { mode: 'aggregate' as const, tableKey: widgetTableKey, filters: effectiveFilters, search: viewSearch, ...searchScope };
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
        ...(source.metricKey && { metricKey: source.metricKey }),
        columns: viewColumns,
        previewColumns: visibleColumns,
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
      if (widget.slicerDisplay === 'range') {
        return slicerRangeSupported && slicerActiveFilter?.operator === 'between'
          ? { ...queryBase, aggregation: 'count', limit: 1 } : null;
      }
      return {
        ...queryBase,
        groupFields: [dimension],
        aggregation: 'count',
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
          : (getEffectiveWidgetSortBy(widget) === 'dimension' ? groupOutputName : (selectedMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(aggregation, measure)))),
        direction: widget.type === 'line' && widget.timeGrain ? 'asc' : getEffectiveWidgetSortDirection(widget),
      }],
      limit: Math.min(
        clampInteger(widget.topN, Number(chartCapability?.defaults?.topN ?? 12), 1, 500),
        capabilityNumber(chartCapability, widget.type === 'heatmap' ? 'maxCells' : 'maxCategories', 500),
      ),
    };
  }, [chartCapability, columns, customMetricFormulaActive, customMetricFormulaName, effectiveFilters, inferredDimension, inferredMeasure, inferredSecondaryDimension, inferredSecondaryMeasure, selectedMetric?.name, slicerActiveFilter, slicerRangeSupported, source.metricKey, tableRowLimit, viewSearch, viewSort, searchScope, viewColumns, visibleColumns, widget, widgetTableKey]);
  const invalidSource = source.kind === 'invalid';
  const tableQuery = useTableQueryResult(payload, invalidSource ? null : tableQueryRequest, JSON.stringify([widget.type, widget.viewKey]), onPreview);
  const initialQueryPending = !invalidSource && Boolean(tableQueryRequest) && !tableQuery.result && !tableQuery.error
    && (tableQuery.status === 'idle' || tableQuery.loading);
  const sqlAggregateResult = tableQuery.result?.mode === 'aggregate' ? tableQuery.result : null;
  const sqlDetailResult = tableQuery.result?.mode === 'detail' ? tableQuery.result : null;
  const hasSqlAggregateResult = Boolean(sqlAggregateResult);
  const hasSqlDetailResult = Boolean(sqlDetailResult);
  const formulaMetric = Boolean(widget.metricKey || customMetricFormulaActive);
  const useSampleAggregationFallback = Boolean(tableQuery.error) && !hasSqlAggregateResult && !formulaMetric
    && ['slicer', 'bar', 'line', 'pie', 'waterfall'].includes(widget.type);
  const useSampleDetailFallback = Boolean(tableQuery.error) && !hasSqlDetailResult && !source.metricKey && columns === metricColumns;
  const sampleAggregationFallbackMessage = useSampleAggregationFallback ? `数据查询失败，当前仅显示样本兜底结果：${tableQuery.error}` : '';
  const sampleDetailFallbackMessage = useSampleDetailFallback ? `后端查询失败，当前仅显示前端样本明细：${tableQuery.error}` : '';
  const tableModule = findTableModule(payload, widgetTableKey);
  const sourceLabel = widgetView ? `视图：${widgetView.name}` : tableModule?.name ?? '未选择数据源';
  const widgetClassName = getWidgetCardClassName(widget, {
    selected,
    editMode,
    missingSource: invalidSource,
  });
  const widgetInteractionProps = {
    ...getWidgetCardInteractionProps(widget, editMode, selected, onSelect),
    'aria-busy': initialQueryPending || tableQuery.loading,
  };
  const aggregation = widget.aggregation ?? (widget.measure ? 'sum' : 'count');
  const aggregationLabel = getAggregationLabel(aggregation);
  const savedMetricLabel = selectedFormulaMetric
    ? `公式计算 · ${selectedFormulaMetric.name}`
    : selectedBasicMetric ? `基础指标 · ${selectedBasicMetric.name}` : undefined;
  const dataMappingLabel = savedMetricLabel ?? (customMetricFormulaActive
    ? `自定义公式 · ${customMetricFormulaName}`
    : widget.measure ? `${aggregationLabel} · ${widget.measure}` : aggregationLabel);
  const queryWarning = tableQuery.error || tableQuery.status === 'failed' ? '查询失败'
    : tableQuery.status !== 'succeeded' || tableQuery.hasPreviousResult ? '当前查询待核验'
    : dashboardFilters.length || viewFilters.length || viewSearch || searchScope.searchTerms ? '当前筛选待核验' : undefined;
  const cardHeadProps = { widget, editMode, selected, onSelect, onDuplicate, onRemove, queryWarning };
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
  const queryMetricName = tableQuery.result?.metricName ?? selectedMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(chartAggregation, numeric));
  const queryMetricNames = useMemo(() => tableQuery.result?.metricNames ?? [queryMetricName], [queryMetricName, tableQuery.result?.metricNames]);
  const blank = useMemo(() => blankCategoryLabel(sqlAggregateResult?.rows, queryGroupName), [sqlAggregateResult?.rows, queryGroupName]);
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
        return sqlAggregateResult.rows.flatMap((row, index) => {
          const x = readMetricNumber(row[queryMetricNames[0]]);
          const y = readMetricNumber(row[queryMetricNames[1]]);
          if (x === null || y === null) return [];
          const pointName = queryGroupName ? categoryLabel(row[queryGroupName], blank) : `数据点 ${index + 1}`;
          return [{ name: pointName, filterName: pointName, x, y, value: y }];
        });
      }
      const secondaryBlank = sqlAggregateResult.groups?.[1] && blankCategoryLabel(sqlAggregateResult.rows, querySecondaryGroupName);
      const points: ChartDatum[] = [];
      for (const row of sqlAggregateResult.rows) {
        const value = readMetricNumber(row[queryMetricName]);
        if (value === null) continue;
        const name = categoryLabel(row[queryGroupName], blank);
        if (!secondaryBlank) points.push({ name, value });
        else {
          const series = categoryLabel(row[querySecondaryGroupName], secondaryBlank);
          points.push(widget.type === 'treemap' ? { name: series, parent: name, filterName: name, value }
            : { name, series, filterName: name, value });
        }
      }
      return points;
    }
    if (useSampleAggregationFallback && dimension) {
      return aggregateRows(rows, dimension, numeric, numeric ? widget.aggregation : 'count', {
        sortBy: getEffectiveWidgetSortBy(widget),
        sortDirection: widget.type === 'line' && widget.timeGrain ? 'asc' : getEffectiveWidgetSortDirection(widget),
        topN: widget.topN,
        timeGrain: widget.type === 'line' ? widget.timeGrain : undefined,
      });
    }
    return [];
  }, [
    blank,
    dimension,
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
      selectedFormulaMetric?.name ?? selectedBasicMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : numeric) ?? '记录数',
    ) : {},
    [chartRows, customMetricFormulaActive, customMetricFormulaName, numeric, selectedBasicMetric?.name, selectedFormulaMetric?.name, themeRevision, widget],
  );
  const chartInteractiveField = widget.type === 'histogram' ? numeric : dimension;
  const handleChartPointClick = useCallback((value: string, series?: string) => {
    if (widget.type === 'histogram') {
      const bin = chartRows.find((item) => item.name === value);
      if (!numeric || bin?.rangeStart === undefined || bin.rangeEnd === undefined) return;
      onCrossFilter(widget, numeric, value,
        histogramFilters(numeric, bin.rangeStart, bin.rangeEnd, bin === chartRows[chartRows.length - 1]), sqlAggregateResult?.sourceVersion);
      return;
    }
    if (!dimension) return;
    const primary = value === blank ? '' : value;
    const rule = (field: string, value: string): DashboardFilterRule =>
      ({ ...createFilterRule(field), operator: value ? 'equals' : 'empty', value });
    onCrossFilter(widget, dimension, primary, series === undefined ? undefined : [
      rule(dimension, primary),
      rule(secondaryDimension, series === blankCategoryLabel(sqlAggregateResult?.rows, querySecondaryGroupName) ? '' : series),
    ], sqlAggregateResult?.sourceVersion);
  }, [blank, sqlAggregateResult, querySecondaryGroupName, chartRows, dimension, secondaryDimension, numeric, onCrossFilter, widget]);
  const chartInteractive = Boolean(chartInteractiveField && sqlAggregateResult && !tableQuery.hasPreviousResult
    && tableQuery.status === 'succeeded' && (widget.crossFilter !== false || widget.drillDown !== false));
  const chartPointClick = chartInteractive ? handleChartPointClick : undefined;
  const omittedValues = sqlAggregateResult ? sqlAggregateResult.rows.length - chartRows.length : 0;
  const chartContent = chartRows.length ? (
    <Chart option={option} ariaLabel={widget.title} interactive={chartInteractive} onPointClick={chartPointClick} />
  ) : sqlAggregateResult ? <Empty title={omittedValues ? '指标值为空，无法绘图' : '当前范围无数据'} />
    : <Empty title="缺少可绘制字段" description="请配置维度和指标" />;
  const conflict = useSourceConflict(sourceGuard, widget.id, tableQuery.result);
  if (conflict) return (
    <article className={widgetClassName} {...widgetInteractionProps}>
      <WidgetCardHead {...cardHeadProps} subtitle={sourceLabel} />
      {conflict}
    </article>
  );
  if (invalidSource) {
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} queryWarning="配置待修复" subtitle={widget.subtitle ?? sourceLabel} />
        <div className="missing-source-state">
          <strong>{source.label}</strong>
          <span>{source.exportUnavailableReason}</span>
          {onOpenView && widgetView && source.repairViewKey === widgetView.viewKey
            ? <button type="button" className="table-action-button" onClick={event => {
                event.stopPropagation();
                onOpenView(widgetView);
              }}>打开来源视图</button>
            : editMode && <em>选中组件后可在右侧“属性”中调整配置。</em>}
        </div>
      </article>
    );
  }
  if (widget.type === 'metric') {
    const metricMeasure = widget.measure || '';
    const metricAggregation = metricMeasure ? (widget.aggregation ?? 'sum') : 'count';
    const metricName = tableQuery.result?.metricName ?? selectedMetric?.name ?? (customMetricFormulaActive ? customMetricFormulaName : getTableMetricName(metricAggregation, metricMeasure));
    const rowCount = sqlAggregateResult?.filteredRows;
    const resultAggregation = sqlAggregateResult?.aggregation ?? (formulaMetric ? 'formula' : metricAggregation);
    const isCount = resultAggregation === 'count' || resultAggregation === 'count-distinct';
    const noData = !sqlAggregateResult?.rows.length || (rowCount === 0 && !isCount);
    const value = noData ? null : readMetricNumber(sqlAggregateResult?.rows[0]?.[metricName]);
    const missing = !sqlAggregateResult ? (tableQuery.error ? '查询失败，暂无统计结果' : '暂无统计结果')
      : noData ? '当前范围无数据' : '无法计算，指标值为空或无效';
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} queryWarning={queryWarning || (value === null ? '当前无数值' : undefined)} subtitle={widget.subtitle ?? sourceLabel} />
        {queryFeedback}
        {initialQueryPending ? null : value === null ? <span role="status">{missing}</span>
          : <strong>{formatWidgetValue(value, widget)}</strong>}
        <div className="metric-foot">
          <span>{tableQuery.hasPreviousResult && '上次结果 · '}{dataMappingLabel}</span>
          {rowCount !== undefined && (widget.drillDown !== false && !tableQuery.hasPreviousResult ? (
            <button
              type="button"
              className="metric-drilldown-button"
              aria-label={drilldownWidgetActionLabel}
              title={drilldownWidgetActionLabel}
              onClick={(event) => {
                event.stopPropagation();
                onDrillDown(widget, undefined, sqlAggregateResult?.sourceVersion);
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
        <WidgetCardHead {...cardHeadProps} subtitle={widgetView && viewColumns.length > tableColumnLimit
          ? '显示前 ' + tableColumnLimit + ' / ' + viewColumns.length + ' 列 · ' + sourceLabel : widget.subtitle ?? sourceLabel} />
        {queryFeedback}
        {tableQuery.hasPreviousResult && <span role="status">上次结果</span>}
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
    const slicerBlank = useSampleAggregationFallback ? blankCategoryLabel(rows, dimension) : blank;
    const allSlicerItems = widget.slicerDisplay === 'range' || tableQuery.hasPreviousResult ? [] : sqlAggregateResult
      ? sqlAggregateResult.rows.map(row => ({
        name: categoryLabel(row[queryGroupName], blank),
        value: toNumber(row[sqlAggregateResult.metricName ?? '记录数']),
      }))
      : useSampleAggregationFallback && dimension
        ? aggregateRows(rows, dimension, undefined, 'count', { blank: slicerBlank, sortBy: widget.sortBy, sortDirection: widget.sortDirection, topN: searchable ? 500 : widget.topN ?? 12 })
        : [];
    return (
      <article className={widgetClassName} {...widgetInteractionProps}>
        <WidgetCardHead {...cardHeadProps} subtitle={dimension ? `字段：${dimension}` : sourceLabel} />
        {queryFeedback}
        <DashboardSlicerControls
          key={JSON.stringify([widgetTableKey, dimension])}
          widget={widget}
          dimension={dimension}
          items={allSlicerItems}
          blank={slicerBlank}
          activeFilter={slicerActiveFilter}
          rangeSupported={slicerRangeSupported}
          rangeValueType={slicerRangeValueType}
          rangeCountLoading={tableQuery.status !== 'succeeded' || tableQuery.hasPreviousResult}
          rangeCountRows={sqlAggregateResult?.filteredRows ?? 0}
          queryLoading={initialQueryPending || tableQuery.hasPreviousResult}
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
          : widget.type !== 'histogram' && <span>指标：{savedMetricLabel ?? (customMetricFormulaActive ? `自定义公式 · ${customMetricFormulaName}` : numeric ? `${chartAggregationLabel} · ${numeric}` : '记录计数')}</span>}
        {widget.type === 'histogram' && <span>分箱：{chartRows.length || widget.histogramBins || 12}</span>}
        {tableQuery.hasPreviousResult && <span>上次结果</span>}
        {chartInteractive && widget.crossFilter !== false && <span className="linkage-chip">双击联动</span>}
        {chartInteractive && widget.drillDown !== false && <span className="drilldown-chip">明细下钻</span>}
      </div>
      {capabilityError ? (
        <Empty title="图表配置不完整" description={`${capabilityError}，请在右侧属性中调整字段。`} />
      ) : initialQueryPending || (tableQuery.error && !useSampleAggregationFallback && !hasSqlAggregateResult) ? null : (
        <>
          {sampleAggregationFallbackMessage && <span className="relationship-widget-error">{sampleAggregationFallbackMessage}</span>}
          {omittedValues > 0 && chartRows.length > 0 && <span role="status">已略过 {omittedValues} 个空值或无效值</span>}
          {chartContent}
        </>
      )}
    </article>
  );
}
