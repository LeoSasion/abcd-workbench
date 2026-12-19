import { WIDGET_NAME } from './chartCapabilities';
import { normalizeFilterRuleArray } from './filterOperators';
import {
  applyDashboardFilters,
  inferDimensionColumns,
  inferMeasureColumns,
  isDateLikeColumn,
  parseFilterValues,
  parseRangeValues,
  relationSide,
  toNumber,
} from './dashboardModel';
import {
  getCalculatedMeasureFieldNames,
  getMetricColumns,
  uniqueFieldNames,
} from './tableFieldModel';
import { createFilterRule } from './tableFilterModel';
import { getViewColumns } from './viewModel';
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  MetricDefinitionConfig,
  NavigationModule,
  TableQueryGroupField,
  TableQueryRequest,
  TableQueryTimeGrain,
  TableViewConfig,
} from './types';

const TIME_GRAIN_LABELS: Record<TableQueryTimeGrain, string> = {
  day: '日',
  month: '月',
  quarter: '季',
  year: '年',
};

export function getTableMetricName(
  aggregation: DashboardWidget['aggregation'] | undefined,
  measure?: string,
): string {
  if (!aggregation || aggregation === 'count' || !measure) return '记录数';
  if (aggregation === 'count-distinct') return `去重计数_${measure}`;
  return `${aggregation}_${measure}`;
}

export function pickWidgetDimension(type: DashboardWidget['type'], columns: string[]): string {
  const dimensions = inferDimensionColumns(columns);
  const dateColumns = columns.filter(isDateLikeColumn);
  const nonDateDimensions = dimensions.filter((column) => !isDateLikeColumn(column));
  if (type === 'line') return dateColumns[0] ?? dimensions[0] ?? columns[0] ?? '';
  if (['bar', 'pie', 'slicer', 'stacked-bar', 'heatmap', 'waterfall', 'treemap'].includes(type)) {
    return nonDateDimensions[0] ?? dimensions[0] ?? columns[0] ?? '';
  }
  return dimensions[0] ?? columns[0] ?? '';
}

export function buildWidgetTitleForSource(
  widget: DashboardWidget,
  dimension?: string,
  measure?: string,
): string {
  const aggregation = widget.aggregation ?? (measure ? 'sum' : 'count');
  if (widget.type === 'metric') {
    if (aggregation === 'count' || !measure) return '记录数';
    return aggregation === 'count-distinct' ? `${measure} 去重数` : `${measure} 汇总`;
  }
  if (widget.type === 'line') return dimension ? `${dimension} ${measure ? `${measure}趋势` : '记录趋势'}` : WIDGET_NAME.line;
  if (widget.type === 'bar') return dimension ? `${dimension} ${measure ? `${measure}排行` : '分布'}` : WIDGET_NAME.bar;
  if (widget.type === 'pie') return dimension ? `${dimension} ${measure ? `${measure}构成` : '构成'}` : WIDGET_NAME.pie;
  if (widget.type === 'table') return WIDGET_NAME.table;
  if (widget.type === 'slicer') return dimension ? `${dimension} 筛选器` : WIDGET_NAME.slicer;
  return widget.title;
}

export function retargetWidgetFieldRoles(
  widget: DashboardWidget,
  columns: string[],
  metricColumns: string[],
  preferredMeasures: string[],
): Pick<DashboardWidget, 'dimension' | 'secondaryDimension' | 'measure' | 'secondaryMeasure' | 'secondaryAggregation' | 'aggregation'> {
  const availableMeasures = uniqueFieldNames([...preferredMeasures, ...metricColumns]);
  const dimension = ['metric', 'histogram'].includes(widget.type)
    ? undefined
    : columns.includes(widget.dimension ?? '')
      ? widget.dimension
      : pickWidgetDimension(widget.type, columns) || undefined;
  const needsSecondDimension = widget.type === 'stacked-bar' || widget.type === 'heatmap';
  const supportsSecondDimension = needsSecondDimension || widget.type === 'treemap';
  const secondaryDimension = supportsSecondDimension
    ? widget.secondaryDimension && columns.includes(widget.secondaryDimension) && widget.secondaryDimension !== dimension
      ? widget.secondaryDimension
      : needsSecondDimension
        ? columns.find((field) => field !== dimension)
        : undefined
    : undefined;
  const selectedMeasure = widget.measure && metricColumns.includes(widget.measure)
    ? widget.measure
    : availableMeasures[0] ?? '';
  const aggregation = widget.type === 'histogram'
    ? 'count'
    : widget.type === 'slicer'
      ? widget.aggregation ?? 'count'
      : widget.aggregation === 'count'
        ? 'count'
        : selectedMeasure
          ? widget.aggregation ?? 'sum'
          : 'count';
  const measure = widget.type === 'slicer' || (aggregation === 'count' && widget.type !== 'histogram')
    ? undefined
    : selectedMeasure || undefined;
  const secondaryMeasure = widget.type === 'scatter'
    ? widget.secondaryMeasure && metricColumns.includes(widget.secondaryMeasure) && widget.secondaryMeasure !== measure
      ? widget.secondaryMeasure
      : availableMeasures.find((field) => field !== measure)
    : undefined;
  return {
    dimension,
    secondaryDimension,
    measure,
    secondaryMeasure,
    secondaryAggregation: widget.type === 'scatter' ? widget.secondaryAggregation ?? 'sum' : undefined,
    aggregation,
  };
}

function retargetWidgetSource(
  payload: DashboardDataPayload,
  widget: DashboardWidget,
  { tableKey, subtitle, view }: { tableKey: string; subtitle: string; view?: TableViewConfig },
): DashboardWidget {
  const rawColumns = payload.tableColumns[tableKey] ?? [];
  const metricColumns = getMetricColumns(payload, tableKey, rawColumns);
  const allColumns = uniqueFieldNames(metricColumns);
  const columns = view ? getViewColumns(view, allColumns) : allColumns;
  const fieldRoles = retargetWidgetFieldRoles(widget, columns, metricColumns, uniqueFieldNames([
    ...getCalculatedMeasureFieldNames(payload, tableKey),
    ...inferMeasureColumns(payload.tableData[tableKey] ?? [], rawColumns),
  ]));
  return {
    ...widget,
    dataMode: view ? 'view' : 'table',
    viewKey: view?.viewKey,
    tableKey,
    metricKey: undefined,
    metricName: undefined,
    metricFormulaText: undefined,
    metricFormulaName: undefined,
    metricFormulaDraftPrompt: undefined,
    subtitle,
    ...fieldRoles,
    ...(view ? {} : {
      timeGrain: widget.type === 'line' && fieldRoles.dimension && isDateLikeColumn(fieldRoles.dimension)
        ? widget.timeGrain ?? 'month'
        : undefined,
    }),
    filters: normalizeWidgetFilters(widget.filters, columns),
    tableColumnLimit: widget.type === 'table'
      ? Math.max(1, Math.min(20, view ? columns.length : columns.length || widget.tableColumnLimit || 6))
      : widget.tableColumnLimit,
  };
}

export function retargetWidgetToView(payload: DashboardDataPayload, widget: DashboardWidget, view: TableViewConfig): DashboardWidget {
  return retargetWidgetSource(payload, widget, { tableKey: view.tableKey, subtitle: view.name, view });
}

export function retargetWidgetToTable(
  payload: DashboardDataPayload,
  tableModules: NavigationModule[],
  widget: DashboardWidget,
  tableKey: string,
  options: { retitle?: boolean } = {},
): DashboardWidget {
  const module = tableModules.find((item) => item.tableKey === tableKey);
  const nextWidget = retargetWidgetSource(payload, widget, { tableKey, subtitle: module?.name ?? '' });
  return options.retitle
    ? { ...nextWidget, title: buildWidgetTitleForSource(nextWidget, nextWidget.dimension, nextWidget.measure) }
    : nextWidget;
}

export function getFormulaMetrics(
  payload: DashboardDataPayload,
  tableKey: string | undefined,
): MetricDefinitionConfig[] {
  return (payload.config.metricDefinitions ?? [])
    .filter((metric) => metric.metricType === 'formula' && metric.enabled !== false && (!tableKey || metric.tableKey === tableKey));
}

export function hasCustomMetricFormula(widget: DashboardWidget | undefined): boolean {
  return Boolean(widget?.metricFormulaText?.trim());
}

export function getCustomMetricFormulaName(widget: DashboardWidget | undefined): string {
  return widget?.metricFormulaName?.trim() || widget?.title?.trim() || '自定义公式';
}

function getTimeGroupAlias(grain: TableQueryTimeGrain | undefined): string {
  if (!grain) return '';
  if (grain === 'day') return '日期';
  if (grain === 'month') return '月份';
  if (grain === 'quarter') return '季度';
  return '年份';
}

export function buildWidgetGroupField(
  widget: DashboardWidget,
  dimension: string,
): string | TableQueryGroupField {
  if (!dimension) return dimension;
  if (widget.type === 'line' && widget.timeGrain) {
    return {
      field: dimension,
      timeGrain: widget.timeGrain,
      alias: getTimeGroupAlias(widget.timeGrain),
    };
  }
  return dimension;
}

export function getWidgetGroupOutputName(widget: DashboardWidget, dimension: string): string {
  return widget.type === 'line' && widget.timeGrain ? getTimeGroupAlias(widget.timeGrain) : dimension;
}

export function formatDimensionLabel(widget: DashboardWidget, dimension: string): string {
  if (!dimension) return '未配置';
  if (widget.type === 'line' && widget.timeGrain) {
    return `${dimension}（${TIME_GRAIN_LABELS[widget.timeGrain]}）`;
  }
  return dimension;
}

export function normalizeWidgetFilters(filters: unknown, allColumns: string[]): DashboardFilterRule[] {
  return normalizeFilterRuleArray(filters, allColumns, 'contains', (field) => `widget-filter-${field}`);
}

export function getWidgetView(
  payload: DashboardDataPayload,
  widget: DashboardWidget,
): TableViewConfig | undefined {
  if (!widget.viewKey) return undefined;
  const view = payload.config.tableViews.find((item) => item.viewKey === widget.viewKey);
  if (!view) return undefined;
  if (widget.tableKey && widget.tableKey !== view.tableKey) return undefined;
  return view;
}

export function mergeFiltersForColumns(
  columns: string[],
  ...filterGroups: DashboardFilterRule[][]
): DashboardFilterRule[] {
  return filterGroups
    .flat()
    .filter((filter) => filter.enabled !== false && filter.field && columns.includes(filter.field));
}

export function getDashboardWidgetTableKeys(payload: DashboardDataPayload, widget: DashboardWidget): string[] {
  if (widget.type === 'text') return [];
  const relation = widget.dataMode === 'relationship' ? widget.relationship : undefined;
  if (relation) return uniqueFieldNames([relation.leftTableKey, relation.rightTableKey].filter(Boolean));
  const tableKey = getWidgetView(payload, widget)?.tableKey ?? widget.tableKey ?? '';
  return tableKey ? [tableKey] : [];
}

export function getDashboardFilterSourceTableKey(payload: DashboardDataPayload, widget: DashboardWidget, field = widget.relationship?.groupFields?.[0]?.field) {
  if (!field) return '';
  const relation = widget.dataMode === 'relationship' ? widget.relationship : undefined;
  if (!relation) return getDashboardWidgetTableKeys(payload, widget)[0] ?? '';
  const group = relation.groupFields?.find(item => item.field === field);
  if (!group || !relationSide(payload, relation, group, true)) return '';
  return group.side === 'left' ? relation.leftTableKey : relation.rightTableKey;
}

export function isDashboardFilterApplicableToWidget(payload: DashboardDataPayload, widget: DashboardWidget, filter: DashboardFilterRule): boolean {
  if (widget.type === 'text' || filter.enabled === false || !filter.field || !filter.sourceTableKey) return false;
  if (filter.targetMode === 'selected'
    && !(Array.isArray(filter.targetWidgetIds) && filter.targetWidgetIds.includes(widget.id))) return false;
  if (widget.dataMode === 'relationship') return !!widget.relationship && !!relationSide(payload, widget.relationship, filter);
  return getDashboardWidgetTableKeys(payload, widget).includes(filter.sourceTableKey)
    && getMetricColumns(payload, filter.sourceTableKey).includes(filter.field);
}

type FilterContext = [payload: DashboardDataPayload, widget: DashboardWidget, filters: DashboardFilterRule[]];
type FieldControlContext = [...FilterContext, field: string];

export function getDashboardApplicableFilters(...[payload, widget, filters]: FilterContext) {
  return filters.filter((filter) => isDashboardFilterApplicableToWidget(payload, widget, filter));
}

const CONTROL_OPERATORS = new Set<DashboardFilterOperator>(['equals', 'in', 'between', 'empty', 'notEmpty']);

function findControlRule(
  [payload, widget, filters, field]: FieldControlContext,
  activeId?: string,
  visible = false,
) {
  const source = getDashboardFilterSourceTableKey(payload, widget, field);
  const rules = getDashboardApplicableFilters(payload, widget, filters)
    .filter(filter => filter.sourceTableKey === source && filter.field === field && CONTROL_OPERATORS.has(filter.operator));
  if (activeId) return rules.find((filter) => filter.id === activeId);
  return rules.find((filter) => filter.origin === 'interactive-filter'
      && filter.sourceWidgetId === widget.id && (visible || filter.targetMode !== 'selected'))
    ?? (visible ? rules.find(filter => filter.origin === 'interactive-filter' && filter.targetMode !== 'selected') ?? rules[0] : undefined);
}

export function getDashboardFieldControlFilter(...args: FieldControlContext) {
  return findControlRule(args, undefined, true);
}

export function upsertDashboardFieldControlFilter(
  ...[payload, widget, filters, field, operator, value, activeId]: [
    ...FieldControlContext,
    operator: DashboardFilterOperator, value: string, activeId?: string,
  ]
) {
  const sourceKey = getDashboardFilterSourceTableKey(payload, widget, field);
  if (!sourceKey) return filters;
  const rule = findControlRule([payload, widget, filters, field], activeId);
  if (!value.trim() && operator !== 'empty' && operator !== 'notEmpty') return rule ? filters.filter((filter) => filter.id !== rule.id) : filters;
  const next: DashboardFilterRule = {
    ...(rule ?? createFilterRule(field)),
    ...(rule && rule.id === activeId ? {} : {
      sourceWidgetId: widget.id, origin: 'interactive-filter', targetMode: 'compatible', targetWidgetIds: undefined,
    }),
    operator, value, enabled: true, sourceTableKey: sourceKey, rollingDays: undefined,
  };
  return rule ? filters.map((filter) => filter.id === rule.id ? next : filter) : [...filters, next];
}

export function histogramFilters(field: string, start: number, end: number, last: boolean): DashboardFilterRule[] {
  return [
    { ...createFilterRule(field), operator: 'gte', value: String(start) },
    { ...createFilterRule(field), operator: last ? 'lte' : 'lt', value: String(end) },
  ];
}

// Replace this chart's point as a unit, preserving independent filters.
export function replaceChartFilters(
  filters: DashboardFilterRule[], widget: DashboardWidget, bounds: DashboardFilterRule[], sourceTableKey: string,
): DashboardFilterRule[] {
  const retained = filters.filter(rule => !(rule.origin === 'interactive-filter' && rule.sourceWidgetId === widget.id
    && rule.sourceTableKey === sourceTableKey && rule.targetMode !== 'selected'));
  return [...retained, ...bounds.map((rule): DashboardFilterRule => ({
    ...rule, origin: 'interactive-filter', sourceWidgetId: widget.id, targetMode: 'compatible', sourceTableKey,
  }))];
}

export function clearDashboardFieldControlFilter(
  ...[payload, widget, filters, field, activeId]: [...FieldControlContext, activeId?: string]
) {
  return upsertDashboardFieldControlFilter(payload, widget, filters, field, 'equals', '', activeId);
}

export function getDashboardFilterImpactedWidgets(
  payload: DashboardDataPayload,
  widgets: DashboardWidget[],
  filter: DashboardFilterRule,
): DashboardWidget[] {
  return widgets.filter((widget) => isDashboardFilterApplicableToWidget(payload, widget, filter));
}

function applySearchToRows(
  rows: Array<Record<string, unknown>>,
  columns: string[],
  search: string,
): Array<Record<string, unknown>> {
  const keyword = search.trim().toLowerCase();
  if (!keyword) return rows;
  return rows.filter((row) => columns.some((column) => String(row[column] ?? '').toLowerCase().includes(keyword)));
}

function applySortToRows(
  rows: Array<Record<string, unknown>>,
  sort: TableQueryRequest['sort'] = [],
): Array<Record<string, unknown>> {
  if (!sort?.length) return rows;
  const [{ field, direction }] = sort;
  if (!field) return rows;
  const multiplier = direction === 'asc' ? 1 : -1;
  return [...rows].sort((left, right) => {
    const leftRaw = left[field];
    const rightRaw = right[field];
    const leftNumber = toNumber(leftRaw);
    const rightNumber = toNumber(rightRaw);
    const leftText = String(leftRaw ?? '');
    const rightText = String(rightRaw ?? '');
    const bothNumeric = (leftNumber || leftText.trim() === '0') && (rightNumber || rightText.trim() === '0');
    if (bothNumeric && leftNumber !== rightNumber) return (leftNumber - rightNumber) * multiplier;
    return leftText.localeCompare(rightText, 'zh-CN') * multiplier;
  });
}

export function applyLocalViewRows(
  rows: Array<Record<string, unknown>>,
  columns: string[],
  filters: DashboardFilterRule[],
  search: string,
  sort: TableQueryRequest['sort'] = [],
  scope: Pick<TableQueryRequest, 'searchTerms' | 'searchColumns'> = {},
): Array<Record<string, unknown>> {
  const filtered = applyDashboardFilters(rows, columns, filters);
  const searched = [...(scope.searchTerms ?? []), search].reduce(
    (current, word) => applySearchToRows(current, scope.searchColumns ?? columns, word), filtered,
  );
  return applySortToRows(searched, sort);
}

export function getSlicerActiveValues(filter: DashboardFilterRule | undefined): string[] {
  if (!filter) return [];
  if (filter.operator === 'empty') return [''];
  if (filter.operator === 'in') return parseFilterValues(filter.value);
  if (filter.operator === 'equals') return filter.value ? [filter.value] : [];
  return [];
}

export function formatSlicerSummary(filter: DashboardFilterRule | undefined): string {
  if (!filter) return '未筛选';
  if (filter.operator === 'empty') return '当前：为空';
  if (filter.operator === 'notEmpty') return '当前：非空';
  if (filter.operator === 'between') {
    const [start, end] = parseRangeValues(filter.value);
    if (!start && !end) return '未筛选';
    return `当前：${start || '最小'} 至 ${end || '最大'}`;
  }
  const values = getSlicerActiveValues(filter);
  if (!values.length) return '未筛选';
  if (values.length === 1) return `当前：${values[0]}`;
  return `当前已选 ${values.length} 项`;
}

export function getRelationshipApplicableFilters(
  relationship: DashboardWidget['relationship'] | undefined,
  payload: DashboardDataPayload,
  filters: DashboardFilterRule[],
): DashboardFilterRule[] {
  if (!relationship) return [];
  return filters.flatMap((filter) => {
    const side = filter.enabled && filter.field && relationSide(payload, relationship, filter);
    return side ? [{ ...filter, side }] : [];
  });
}
