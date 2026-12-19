import { isWorkspaceTableModule } from './workspaceNavigation';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget, DashboardWidgetLayout, DashboardWidgetRelationshipQuery, DataRelationshipConfig, DataRelationshipQueryField, DataRelationshipQueryResult, NavigationModule, TableQueryTimeGrain } from './types';
import { capabilityBoolean, capabilityDefault, capabilityNumber, getChartCapability } from './chartCapabilities';
import { appendDashboardLayoutItems } from './dashboardLayout';
import { normalizeFilterOperator } from './filterOperators';
import { getDetailColumns, getMetricColumns } from './tableFieldModel';
const WIDGET_TYPE_MAP: Record<string, DashboardWidget['type']> = {
  metric: 'metric',
  bar: 'bar',
  line: 'line',
  pie: 'pie',
  table: 'table',
  pivot: 'pivot',
  text: 'text',
  slicer: 'slicer',
  filter: 'slicer',
  kpi: 'metric',
  trend: 'line',
  donut: 'pie',
  'horizontal-bar': 'bar',
  'stacked-bar': 'stacked-bar',
  scatter: 'scatter',
  heatmap: 'heatmap',
  waterfall: 'waterfall',
  treemap: 'treemap',
  histogram: 'histogram',
};
const RELATIONSHIP_AGGREGATION_LABELS: Record<string, string> = {
  count: '记录数',
  'count-distinct': '去重数',
  sum: '合计',
  avg: '平均值',
  min: '最小值',
  max: '最大值',
  'match-rate': '匹配率',
};
const RELATIONSHIP_AGGREGATIONS = new Set(Object.keys(RELATIONSHIP_AGGREGATION_LABELS));
const RELATIONSHIP_MEASURE_AGGREGATIONS = new Set(['count-distinct', 'sum', 'avg', 'min', 'max']);

export type DashboardWidgetConfigurationIssue = {
  code: 'relationship-widget-invalid';
  title: string;
  description: string;
  guidance: string;
};
export type DashboardWidgetSourceSummary = {
  kind: 'none' | 'text' | 'table' | 'view' | 'relationship' | 'invalid';
  label: string;
  tableKeys: string[];
  exportTableKey?: string;
  metricKey?: string;
  exportName?: string;
  exportActionLabel: string;
  exportUnavailableReason?: string;
  repairViewKey?: string;
};
export function getEffectiveWidgetSortBy(
  widget: Pick<DashboardWidget, 'type' | 'rankingMode' | 'sortBy'>,
): NonNullable<DashboardWidget['sortBy']> {
  return widget.type === 'bar' && widget.rankingMode === 'ranked'
    ? 'metric'
    : widget.sortBy ?? 'metric';
}
export function getEffectiveWidgetSortDirection(
  widget: Pick<DashboardWidget, 'type' | 'rankingMode' | 'sortDirection'>,
): NonNullable<DashboardWidget['sortDirection']> {
  return widget.type === 'bar' && widget.rankingMode === 'ranked'
    ? 'desc'
    : widget.sortDirection ?? 'desc';
}
export function toNumber(value: unknown): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0;
  const parsed = Number(String(value ?? '').replace(/,/g, ''));
  return Number.isFinite(parsed) ? parsed : 0;
}
const numberFormats = new Map<string, Intl.NumberFormat>();
function numberFormatter(decimalPlaces: number, notation: 'standard' | 'compact' = 'standard', fixed = true): Intl.NumberFormat {
  const key = `${decimalPlaces}/${notation}/${fixed}`;
  let formatter = numberFormats.get(key);
  if (!formatter) {
    formatter = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: fixed ? decimalPlaces : 0, maximumFractionDigits: decimalPlaces, notation });
    if (numberFormats.size >= 8) numberFormats.clear();
    numberFormats.set(key, formatter);
  }
  return formatter;
}
export function formatCompactNumber(value: number): string {
  return numberFormatter(value >= 10000 ? 1 : 0, value >= 1000000 ? 'compact' : 'standard', false).format(value);
}
export function getWidgetSemanticKey(widget: Partial<DashboardWidget>): string {
  const metricFormulaText = String(widget.metricFormulaText ?? '').replace(/\s+/g, '');
  const aggregation = widget.aggregation ?? 'count';
  const filters = (widget.filters ?? [])
    .map((filter) => ({
      field: String(filter.field ?? '').trim(),
      operator: String(filter.operator ?? 'equals').trim(),
      value: String(filter.value ?? '').trim(),
    }))
    .filter((filter) => filter.field)
    .sort((left, right) => `${left.field}|${left.operator}|${left.value}`.localeCompare(`${right.field}|${right.operator}|${right.value}`, 'zh-CN'));
  return JSON.stringify({
    type: widget.type ?? '',
    source: widget.tableKey ?? '',
    dataMode: widget.dataMode ?? 'table',
    viewKey: widget.viewKey ?? '',
    dimension: widget.dimension ?? '',
    secondaryDimension: widget.secondaryDimension ?? '',
    timeGrain: widget.timeGrain ?? '',
    measure: metricFormulaText || aggregation === 'count' ? '' : widget.measure ?? '',
    secondaryMeasure: widget.secondaryMeasure ?? '',
    secondaryAggregation: widget.secondaryAggregation ?? '',
    metricKey: widget.metricKey ?? '',
    metricFormulaText,
    aggregation,
    histogramBins: widget.histogramBins ?? null,
    topN: widget.topN ?? null,
    filters,
    relationship: widget.relationship ?? {},
    textContent: widget.type === 'text' ? String(widget.textContent ?? '').trim() : '',
  });
}
export function invalidateWidgetAnalysisReceipt(
  widget: DashboardWidget,
  reason = '组件字段、公式、筛选或关系已修改，需要重新验证分析口径',
): DashboardWidget {
  if (!widget.analysisDefinition) return widget;
  const receiptKey = widget.analysisReceiptKey
    || widget.analysisReceipt?.receiptKey
    || `receipt_stale_${String(widget.analysisDefinitionDigest || widget.analysisDefinition.definitionDigest).replace(/^sha256:/, '').slice(0, 16)}`;
  const checks = (widget.analysisReceipt?.checks ?? []).filter((check) => check.name !== 'definition-current');
  return {
    ...widget,
    analysisReceiptKey: receiptKey,
    analysisReceipt: {
      schema: 'abcd-analysis-receipt/v1',
      receiptKey,
      definitionDigest: widget.analysisDefinitionDigest || widget.analysisDefinition.definitionDigest,
      status: 'stale',
      verificationLevel: 'definition-validated',
      queryShape: widget.analysisReceipt?.queryShape,
      checks: [...checks, { name: 'definition-current', status: 'failed', detail: reason }],
      rowCounts: {},
      reconciliation: { status: 'not-run', difference: null },
      assets: [],
      error: reason,
    },
  };
}
export function getRecommendationDuplicateKey(input: {
  type?: DashboardWidget['type'];
  title?: string;
  tableKey?: string;
  viewKey?: string;
  dataMode?: DashboardWidget['dataMode'];
}): string {
  return [input.type ?? '', input.title ?? '', input.dataMode ?? 'table', input.tableKey ?? '', input.viewKey ?? ''].join('|');
}
export function clampInteger(value: unknown, fallback: number, min: number, max: number): number {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.max(min, Math.min(max, Math.round(parsed)));
}
function numericReducer(aggregation: DashboardWidget['aggregation']) {
  return aggregation === 'max' ? Math.max : aggregation === 'min' ? Math.min : (sum = 0, value = 0) => sum + value;
}
export function calculateMetricValue(rows: Array<Record<string, unknown>>, widget: DashboardWidget): number {
  const aggregation = widget.aggregation ?? (widget.measure ? 'sum' : 'count');
  const measure = widget.measure;
  if (aggregation === 'count' || !measure) return rows.length;
  if (aggregation === 'count-distinct') {
    return rows.reduce((values, row) => {
      const value = row[measure];
      if (value !== null && value !== undefined && value !== '') values.add(value);
      return values;
    }, new Set<unknown>()).size;
  }
  let count = 0;
  const combine = numericReducer(aggregation);
  const value = rows.reduce((total, row) => { count++; return combine(total, toNumber(row[measure])); }, combine());
  return count ? aggregation === 'avg' ? value / count : value : 0;
}
export function getAggregationLabel(value: DashboardWidget['aggregation'] | DashboardWidgetRelationshipQuery['aggregation']): string {
  return RELATIONSHIP_AGGREGATION_LABELS[value ?? ''] ?? '汇总';
}
export function formatPlainNumber(value: number, decimalPlaces: number): string {
  return numberFormatter(decimalPlaces).format(value);
}
export function formatWidgetValue(value: number, widget: DashboardWidget): string {
  const aggregation = widget.aggregation ?? (widget.measure ? 'sum' : 'count');
  const isCount = !widget.metricKey && !widget.metricFormulaText?.trim() && (aggregation === 'count' || aggregation === 'count-distinct');
  const decimalPlaces = isCount
    ? 0
    : clampInteger(widget.decimalPlaces, 2, 0, 4);
  const format = widget.valueFormat ?? 'auto';
  let suffix = '';
  if (format === 'compact') {
    const divisor = Math.abs(value) >= 1e8 ? 1e8 : Math.abs(value) >= 1e4 ? 1e4 : 1;
    value /= divisor;
    suffix = divisor === 1e8 ? '亿' : divisor === 1e4 ? '万' : '';
  } else if (format === 'percent') {
    value *= 100;
    suffix = '%';
  }
  return `${format === 'currency' ? '¥' : ''}${formatPlainNumber(value, decimalPlaces)}${suffix}`;
}
export function inferNumericColumns(rows: Array<Record<string, unknown>>, columns: string[]): string[] {
  return columns.filter((column) => {
    let sampled = 0;
    let numeric = 0;
    for (const row of rows.slice(0, 60)) {
      const value = row[column];
      if (value === '' || value === null || value === undefined) continue;
      sampled += 1;
      if (toNumber(value) || String(value).trim() === '0') numeric += 1;
    }
    return sampled > 0 && numeric / sampled >= 0.75;
  });
}
const COMPACT_IDENTIFIER_PREFIXES = new Set([
  'account', 'buyer', 'child', 'client', 'creator', 'customer', 'dashboard', 'dataset', 'employee',
  'field', 'goods', 'item', 'member', 'merchant', 'module', 'order', 'organization', 'parent',
  'payment', 'product', 'record', 'refund', 'relation', 'relationship', 'row', 'seller', 'shop',
  'source', 'staff', 'store', 'table', 'talent', 'target', 'tenant', 'transaction', 'user', 'video',
  'view', 'widget', 'workspace',
]);
export function isIdentifierColumn(column: string): boolean {
  const raw = column.trim();
  const normalized = raw.toLowerCase();
  if (!normalized) return false;
  const identifierBase = raw.replace(/(?:[\s_\-./·]*(?:[（(](?:原始|原值|旧版|新版|历史|来源|旧|raw|legacy|v\d+)[）)]|(?:原始|原值|旧版|新版|历史|来源|旧|raw|legacy|v\d+)))+$/i, '');
  const normalizedIdentifierBase = identifierBase.toLowerCase();
  const chineseIdentifierSuffixes = [
    '编号',
    '编码',
    '号码',
    '单号',
    '流水号',
    '序列号',
    '账号',
    '账户号',
    '货号',
    '款号',
    '票号',
    '税号',
  ];
  if (normalizedIdentifierBase.endsWith('号') || chineseIdentifierSuffixes.some((keyword) => normalizedIdentifierBase.endsWith(keyword))) return true;
  const tokenized = identifierBase
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase();
  const tokens = tokenized.split(/[^a-z0-9]+/).filter(Boolean);
  const lastToken = tokens[tokens.length - 1] ?? '';
  if (['id', 'uuid', 'guid', 'sku', 'spu', 'sn', 'imei', 'code', 'number', 'no'].includes(lastToken)) return true;
  if (lastToken.endsWith('id') && COMPACT_IDENTIFIER_PREFIXES.has(lastToken.slice(0, -2))) return true;
  return /[\u3400-\u9fff](?:id|sku|spu)$/i.test(identifierBase);
}
export function inferMeasureColumns(rows: Array<Record<string, unknown>>, columns: string[], numericColumns = inferNumericColumns(rows, columns)): string[] {
  const preferred = ['金额', '费用', '收入', '营收', '成交', '销售', '支付', '退款', '佣金', '成本', '利润', '数量', '订单量', '人数', '件数', '次数'];
  return numericColumns
    .filter((column) => !isIdentifierColumn(column))
    .sort((left, right) => {
      const leftScore = preferred.findIndex((keyword) => left.includes(keyword));
      const rightScore = preferred.findIndex((keyword) => right.includes(keyword));
      const safeLeft = leftScore === -1 ? preferred.length : leftScore;
      const safeRight = rightScore === -1 ? preferred.length : rightScore;
      return safeLeft - safeRight;
    });
}
export function inferDimensionColumns(columns: string[]): string[] {
  const preferred = ['月份', '日期', '时间', '流量', '体裁', '达人', '商品', '场景', '状态', '类型'];
  return columns.filter((column) => preferred.some((key) => column.includes(key)));
}
export function isDateLikeColumn(column: string): boolean {
  const normalized = column.trim().toLowerCase();
  return ['日期', '时间', '月份', 'date', 'time', 'created', 'updated', 'modified'].some((keyword) => normalized.includes(keyword));
}
function formatDateGroupValue(value: unknown, timeGrain?: TableQueryTimeGrain): string {
  const text = String(value ?? '').trim();
  if (!text || !timeGrain) return text;
  const normalized = text.replace(/\//g, '-');
  if (timeGrain === 'day') return normalized.slice(0, 10);
  if (timeGrain === 'month') return normalized.slice(0, 7);
  if (timeGrain === 'year') return normalized.slice(0, 4);
  const month = Number(normalized.slice(5, 7));
  const year = normalized.slice(0, 4);
  if (!year || !Number.isFinite(month) || month < 1 || month > 12) return normalized;
  return `${year}-Q${Math.floor((month + 2) / 3)}`;
}
export function aggregateRows(
  rows: Array<Record<string, unknown>>,
  dimension: string,
  measure: string | undefined,
  aggregation: DashboardWidget['aggregation'] = 'sum',
  options: { sortBy?: DashboardWidget['sortBy']; sortDirection?: DashboardWidget['sortDirection']; topN?: number; timeGrain?: TableQueryTimeGrain; blank?: string } = {},
): Array<{ name: string; value: number }> {
  const groups = new Map<string, { count: number; distinct?: Set<unknown>; value: number }>();
  const combine = numericReducer(aggregation);
  const initial = combine();
  for (const row of rows) {
    const rawName = row[dimension];
    const groupedName = options.timeGrain ? formatDateGroupValue(rawName, options.timeGrain) : String(rawName ?? '');
    const name = groupedName.trim() ? groupedName : options.blank ?? '未填写';
    const current = groups.get(name) ?? { count: 0, value: initial, distinct: aggregation === 'count-distinct' ? new Set<unknown>() : undefined };
    current.count += 1;
    if (aggregation === 'count') current.value = current.count;
    else if (current.distinct) {
      const value = measure ? row[measure] : undefined;
      if (value !== null && value !== undefined && value !== '') current.distinct.add(value);
    } else current.value = combine(current.value, measure ? toNumber(row[measure]) : 1);
    groups.set(name, current);
  }
  const sortDirection = options.sortDirection ?? 'desc';
  const topN = options.topN ?? 12;
  return [...groups.entries()]
    .map(([name, stats]) => ({ name, value: stats.distinct?.size ?? (aggregation === 'avg' ? stats.value / stats.count : stats.value) }))
    .sort((left, right) => {
      const order = options.timeGrain ? left.name.localeCompare(right.name)
        : options.sortBy === 'dimension' ? left.name.localeCompare(right.name, 'zh-Hans-CN') : left.value - right.value;
      return sortDirection === 'asc' ? order : -order;
    })
    .slice(0, Math.max(1, Math.min(500, topN)));
}
export function buildStarterWidgets(payload: DashboardDataPayload): DashboardWidget[] {
  const firstTable = payload.config.navigation.find(isWorkspaceTableModule);
  if (!firstTable) return [];
  const rows = payload.tableData[firstTable.tableKey] ?? [];
  const columns = payload.tableColumns[firstTable.tableKey] ?? [];
  const numericColumns = inferMeasureColumns(rows, columns);
  const dimensionColumns = inferDimensionColumns(columns);
  const dimension = dimensionColumns[0] ?? columns.find((column) => column !== 'id') ?? '';
  const measure = numericColumns[0];
  const defaults = {
    subtitle: firstTable.name,
    tableKey: firstTable.tableKey,
    sortDirection: 'desc',
    topN: 12,
    valueFormat: 'auto',
    decimalPlaces: 2,
    tableColumnLimit: 6,
    slicerDisplay: 'list',
    slicerMultiSelect: false,
    slicerSearchable: true,
    showLegend: true,
    showAxis: true,
    colorPalette: 'default',
    barOrientation: 'vertical',
    lineSmooth: true,
    areaFill: false,
    pieShape: 'donut',
    crossFilter: true,
    drillDown: true,
  } satisfies Partial<DashboardWidget>;
  return [
    {
      ...defaults,
      id: 'records',
      type: 'metric',
      title: '记录数',
      aggregation: 'count',
      valueFormat: 'plain',
      decimalPlaces: 0,
    },
    {
      ...defaults,
      id: 'primary-sum',
      type: 'metric',
      title: measure ? `${measure} 汇总` : '数值汇总',
      measure,
      aggregation: 'sum',
    },
    {
      ...defaults,
      id: 'bar-preview',
      type: 'bar',
      title: dimension && measure ? `${dimension} 分布` : '维度分布',
      dimension,
      measure,
      aggregation: measure ? 'sum' : 'count',
    },
    {
      ...defaults,
      id: 'detail-preview',
      type: 'table',
      title: '明细表',
    },
  ];
}
export function applyDashboardFilters(
  rows: Array<Record<string, unknown>>,
  columns: string[],
  filters: DashboardFilterRule[],
): Array<Record<string, unknown>> {
  if (!rows.length || !filters.length) return rows;
  const columnSet = new Set(columns);
  const tests = filters.filter((filter) => filter.enabled && filter.field && columnSet.has(filter.field))
    .map((filter) => ({ field: filter.field, matches: compileFilterTest(filter) }));
  return tests.length ? rows.filter((row) => tests.every(({ field, matches }) => matches(String(row[field] ?? '')))) : rows;
}
function compileFilterTest({ operator, value }: DashboardFilterRule): (text: string) => boolean {
  const filterValue = value.trim();
  if (operator === 'empty') return (text) => text.trim() === '';
  if (operator === 'notEmpty') return (text) => text.trim() !== '';
  if (operator === 'equals') return (text) => text === filterValue;
  if (operator === 'notEquals') return (text) => text !== filterValue;
  if (operator === 'in') {
    const values = new Set(parseFilterValues(filterValue));
    return (text) => !values.size || values.has(text);
  }
  if (operator === 'between') {
    const [start, end] = parseRangeValues(filterValue);
    if (!start && !end) return () => true;
    const startValue = toComparableValue(start), endValue = toComparableValue(end);
    return (textValue) => {
      const comparableValue = toComparableValue(textValue);
      return comparableValue !== null && (startValue === null || comparableValue >= startValue) && (endValue === null || comparableValue <= endValue);
    };
  }
  const right = toNumber(filterValue);
  if (operator === 'gt') return (text) => toNumber(text) > right;
  if (operator === 'gte') return (text) => toNumber(text) >= right;
  if (operator === 'lt') return (text) => toNumber(text) < right;
  if (operator === 'lte') return (text) => toNumber(text) <= right;
  return (text) => text.includes(filterValue);
}
export function parseFilterValues(value: string): string[] {
  const trimmed = value.trim();
  if (!trimmed) return [];
  try {
    const parsed = JSON.parse(trimmed);
    if (Array.isArray(parsed)) return parsed.map((item) => String(item)).filter(Boolean);
  } catch {
  }
  return trimmed.split(/[\n,，]/).map((item) => item.trim()).filter(Boolean);
}
export function parseRangeValues(value: string): [string, string] {
  const trimmed = value.trim();
  if (!trimmed) return ['', ''];
  try {
    const parsed = JSON.parse(trimmed);
    if (Array.isArray(parsed)) return [String(parsed[0] ?? ''), String(parsed[1] ?? '')];
  } catch {
  }
  const parts = trimmed.split(/[,，]/);
  return [parts[0]?.trim() ?? '', parts[1]?.trim() ?? ''];
}
function toComparableValue(value: string): number | null {
  const text = value.trim();
  if (!text) return null;
  const normalizedDate = text.replace(/\//g, '-');
  const dateValue = Date.parse(normalizedDate);
  if (Number.isFinite(dateValue) && /[-:年月日T]/.test(text)) return dateValue;
  const numberValue = toNumber(text);
  if (Number.isFinite(numberValue) && (numberValue !== 0 || text === '0')) return numberValue;
  if (Number.isFinite(dateValue)) return dateValue;
  return null;
}
function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}
function asBoolean(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback;
}
function asNumber(value: unknown, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}
function restoreFilterRules(value: unknown, columns: string[] = []): DashboardFilterRule[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((filter): filter is Record<string, unknown> => Boolean(filter) && typeof filter === 'object')
    .map((filter) => {
      const field = asString(filter.field);
      const operator = normalizeFilterOperator(filter.operator, 'contains');
      return {
        id: asString(filter.id) || `filter-${Date.now()}-${Math.random().toString(16).slice(2)}`,
        field,
        operator,
        value: Array.isArray(filter.value) ? JSON.stringify(filter.value) : String(filter.value ?? ''),
        rollingDays: operator === 'between' && (filter.rollingDays === 1 || filter.rollingDays === 7 || filter.rollingDays === 30)
          ? filter.rollingDays as 1 | 7 | 30 : undefined,
        enabled: filter.enabled !== false,
        sourceTableKey: asString(filter.sourceTableKey) || undefined,
        sourceWidgetId: asString(filter.sourceWidgetId) || undefined,
        origin: filter.origin === 'interactive-filter' ? 'interactive-filter' as const : filter.origin === 'filter-center' ? 'filter-center' as const : undefined,
        targetMode: filter.targetMode === 'selected' ? 'selected' as const : filter.targetMode === 'compatible' ? 'compatible' as const : undefined,
        targetWidgetIds: Array.isArray(filter.targetWidgetIds)
          ? filter.targetWidgetIds.map((item) => asString(item)).filter(Boolean)
          : undefined,
      };
    })
    .filter((filter) => filter.field && (!columns.length || columns.includes(filter.field)));
}

function dashboardTableHasFilterField(payload: DashboardDataPayload, tableKey: string, field: string): boolean {
  return getMetricColumns(payload, tableKey).includes(field);
}

function widgetFilterTableKeys(payload: DashboardDataPayload, widget: DashboardWidget): string[] {
  if (widget.type === 'text') return [];
  if (widget.dataMode === 'relationship' && widget.relationship) {
    return [widget.relationship.leftTableKey, widget.relationship.rightTableKey].filter(Boolean);
  }
  const viewTableKey = widget.viewKey
    ? payload.config.tableViews.find((view) => view.viewKey === widget.viewKey)?.tableKey
    : '';
  const tableKey = widget.tableKey || viewTableKey || '';
  return tableKey ? [tableKey] : [];
}

function restoreDashboardFilterScopes(
  payload: DashboardDataPayload,
  filters: DashboardFilterRule[],
  widgets: DashboardWidget[],
): DashboardFilterRule[] {
  const widgetIds = new Set(widgets.filter((widget) => widget.type !== 'text').map((widget) => widget.id));
  return filters.map((filter) => {
    let sourceTableKey = filter.sourceTableKey ?? '';
    if (!sourceTableKey) {
      const candidates = new Set<string>();
      widgets.forEach((widget) => {
        widgetFilterTableKeys(payload, widget).forEach((tableKey) => {
          if (dashboardTableHasFilterField(payload, tableKey, filter.field)) candidates.add(tableKey);
        });
      });
      if (candidates.size === 1) sourceTableKey = [...candidates][0];
    }
    const targetWidgetIds = (filter.targetWidgetIds ?? []).filter((widgetId) => widgetIds.has(widgetId));
    return {
      ...filter,
      sourceTableKey: sourceTableKey || undefined,
      sourceWidgetId: filter.sourceWidgetId && widgetIds.has(filter.sourceWidgetId) ? filter.sourceWidgetId : undefined,
      origin: filter.origin ?? 'filter-center',
      targetMode: filter.targetMode === 'selected' ? 'selected' : 'compatible',
      targetWidgetIds: filter.targetMode === 'selected' ? targetWidgetIds : undefined,
    };
  });
}
function restoreLayout(value: unknown, type: DashboardWidget['type'], widgetId: string, index: number): DashboardWidgetLayout {
  const fallback = getDefaultLayoutForType(type, widgetId, index);
  if (!value || typeof value !== 'object') return fallback;
  const item = value as Record<string, unknown>;
  return {
    ...fallback,
    i: widgetId,
    x: asNumber(item.x, fallback.x),
    y: asNumber(item.y, fallback.y),
    w: asNumber(item.w, fallback.w),
    h: asNumber(item.h, fallback.h),
    minW: asNumber(item.minW, fallback.minW ?? 2),
    minH: asNumber(item.minH, fallback.minH ?? 3),
  };
}
export function getDefaultLayoutForType(type: DashboardWidget['type'], widgetId: string, index: number): DashboardWidgetLayout {
  const fallbackY = Math.floor(index / 2) * 6;
  if (type === 'metric') return { i: widgetId, x: (index * 3) % 12, y: fallbackY, w: 3, h: 4, minW: 2, minH: 4 };
  if (type === 'slicer') return { i: widgetId, x: (index * 4) % 12, y: fallbackY, w: 4, h: 5, minW: 3, minH: 4 };
  if (type === 'table') return { i: widgetId, x: 0, y: fallbackY + 3, w: 8, h: 8, minW: 5, minH: 6 };
  if (type === 'pivot') return { i: widgetId, x: 0, y: fallbackY + 3, w: 12, h: 9, minW: 6, minH: 7 };
  if (type === 'text') return { i: widgetId, x: (index * 4) % 12, y: fallbackY, w: 4, h: 4, minW: 3, minH: 3 };
  return { i: widgetId, x: (index * 6) % 12, y: fallbackY, w: 6, h: 7, minW: 4, minH: 5 };
}
export function restoreDashboardState(payload: DashboardDataPayload, dashboardKey = '', includeStarters = true): {
  widgets: DashboardWidget[];
  layout: DashboardWidgetLayout[];
  filters: DashboardFilterRule[];
  canvasWidthMode: 'stretch' | 'center';
} {
  const dashboardPage = payload.config.dashboards?.find((item) => item.key === dashboardKey);
  const dashboardState = dashboardPage ?? payload.config.dashboardState ?? {};
  const restoredFilters = restoreFilterRules(dashboardState.filters);
  const canvasWidthMode = asString(dashboardState.canvasWidthMode) === 'center' ? 'center' : 'stretch';
  const savedModules = payload.config.dashboardModules
    .filter((module) => (module.dashboardKey ?? 'default') === dashboardKey)
    .filter((module) => Number(module.config?.schemaVersion) === 1)
    .sort((left, right) => left.sort - right.sort);
  if (!savedModules.length) {
    if (!includeStarters || !dashboardPage || dashboardKey !== 'default') {
      return {
        widgets: [],
        layout: [],
        filters: restoreDashboardFilterScopes(payload, restoredFilters, []),
        canvasWidthMode,
      };
    }
    const widgets = buildStarterWidgets(payload);
    return {
      widgets,
      layout: [...appendDashboardLayoutItems([], widgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, index)))],
      filters: restoreDashboardFilterScopes(payload, restoredFilters, widgets),
      canvasWidthMode,
    };
  }
  const widgets: DashboardWidget[] = [];
  const layout: DashboardWidgetLayout[] = [];
  for (const module of savedModules) {
    const rawChartType = asString(module.chartType);
    const mappedType = WIDGET_TYPE_MAP[rawChartType];
    const type = mappedType ?? 'bar';
    const capability = getChartCapability(payload, type);
    const capabilityWarning = mappedType
      ? undefined
      : `原图表类型“${rawChartType || '未填写'}”未在当前能力矩阵注册，已临时降级为条形图`;
    const config = module.config ?? {};
    const configuredViewKey = asString(config.viewKey);
    const savedView = configuredViewKey
      ? payload.config.tableViews.find((view) => view.viewKey === configuredViewKey && (!module.sourceKey || view.tableKey === module.sourceKey))
      : undefined;
    const isTextWidget = type === 'text';
    const metricKey = isTextWidget || asString(config.metricFormulaText).trim() ? undefined : asString(config.metricKey).trim() || undefined;
    // Keep broken bindings visible. Rebinding a missing source to the first table changes the result.
    const tableKey = isTextWidget ? undefined : module.sourceKey || savedView?.tableKey;
    const rows = tableKey ? payload.tableData[tableKey] ?? [] : [];
    const columns = tableKey ? payload.tableColumns[tableKey] ?? [] : [];
    const numericColumns = inferMeasureColumns(rows, columns);
    const dimensionColumns = inferDimensionColumns(columns);
    const configuredAggregation = type === 'histogram'
      ? 'count'
      : (asString(config.aggregation) as DashboardWidget['aggregation']) || (numericColumns[0] ? 'sum' : 'count');
    // Identifier heuristics guide recommendations. A saved measure is an explicit choice.
    const measure = asString(config.measure) || (configuredAggregation === 'count' ? '' : numericColumns[0]);
    const dimension = isTextWidget || type === 'metric' || type === 'histogram'
      ? undefined
      : asString(config.dimension) || asString(config.groupBy) || dimensionColumns[0] || columns[0];
    const configuredSecondaryDimension = asString(config.secondaryDimension);
    const secondaryDimension = ['stacked-bar', 'heatmap', 'treemap'].includes(type)
      ? configuredSecondaryDimension && configuredSecondaryDimension !== dimension
        ? configuredSecondaryDimension
        : type === 'treemap'
          ? undefined
          : dimensionColumns.find((field) => field !== dimension) ?? columns.find((field) => field !== dimension)
      : undefined;
    const configuredSecondaryMeasure = asString(config.secondaryMeasure);
    const secondaryMeasure = type === 'scatter'
      ? configuredSecondaryMeasure && configuredSecondaryMeasure !== measure
        ? configuredSecondaryMeasure
        : numericColumns.find((field) => field !== measure)
      : undefined;
    const defaultSort = capabilityDefault(capability, 'sort', type === 'line' || type === 'waterfall' ? 'dimension-asc' : 'metric-desc');
    const [defaultSortBy, defaultSortDirection] = String(defaultSort).split('-');
    const dataMode = isTextWidget ? 'table' : asString(config.dataMode) === 'relationship' ? 'relationship' : savedView ? 'view' : 'table';
    const relationship = !isTextWidget && config.relationship && typeof config.relationship === 'object'
      ? config.relationship as DashboardWidget['relationship']
      : undefined;
    let title = module.title;
    if (dataMode === 'relationship' && isMachineRelationshipTitle(title)) {
      title = buildRelationshipWidgetTitle(payload, relationship, title);
    }
    const widget: DashboardWidget = {
      id: module.moduleKey,
      type,
      title,
      subtitle: asString(config.subtitle) || (isTextWidget ? '经营分析说明' : savedView?.name || findTableModule(payload, tableKey)?.name),
      textContent: asString(config.textContent),
      tableKey,
      viewKey: isTextWidget ? undefined : configuredViewKey || undefined,
      dataMode,
      relationship,
      dimension,
      secondaryDimension,
      timeGrain: ['day', 'month', 'quarter', 'year'].includes(asString(config.timeGrain))
        ? asString(config.timeGrain) as DashboardWidget['timeGrain']
        : undefined,
      measure: isTextWidget ? undefined : measure,
      secondaryMeasure,
      secondaryAggregation: type === 'scatter'
        ? (asString(config.secondaryAggregation) as DashboardWidget['secondaryAggregation']) || 'sum'
        : undefined,
      histogramBins: type === 'histogram'
        ? Math.max(2, Math.min(capabilityNumber(capability, 'maxBins', 50), asNumber(config.histogramBins, capabilityDefault(capability, 'bins', 12))))
        : undefined,
      metricKey,
      metricName: metricKey ? asString(config.metricName) : undefined,
      metricFormulaText: isTextWidget ? undefined : asString(config.metricFormulaText),
      metricFormulaName: isTextWidget ? undefined : asString(config.metricFormulaName),
      metricFormulaDraftPrompt: isTextWidget ? undefined : asString(config.metricFormulaDraftPrompt),
      aggregation: isTextWidget ? 'count' : configuredAggregation,
      sortBy: asString(config.sortBy) === 'dimension' || (!asString(config.sortBy) && defaultSortBy === 'dimension') ? 'dimension' : 'metric',
      sortDirection: (asString(config.sortDirection) as DashboardWidget['sortDirection']) || (defaultSortDirection === 'asc' ? 'asc' : 'desc'),
      topN: Math.max(1, Math.min(1000, asNumber(config.topN, capabilityDefault(capability, 'topN', 12)))),
      valueFormat: asString(config.valueFormat) as DashboardWidget['valueFormat'] || 'auto',
      decimalPlaces: Math.max(0, Math.min(4, asNumber(config.decimalPlaces, 2))),
      tableColumnLimit: Math.max(1, Math.min(20, asNumber(config.tableColumnLimit, 6))),
      slicerDisplay: ['list', 'dropdown', 'range'].includes(asString(config.slicerDisplay))
        ? asString(config.slicerDisplay) as DashboardWidget['slicerDisplay']
        : capabilityDefault(capability, 'display', 'list'),
      slicerMultiSelect: asBoolean(config.slicerMultiSelect, false),
      slicerSearchable: asBoolean(config.slicerSearchable, true),
      // Preserve saved conditions for validation and repair, including calculated fields.
      filters: isTextWidget ? [] : restoreFilterRules(config.filters, dataMode === 'relationship' ? columns : []),
      showLegend: asBoolean(config.showLegend, capabilityDefault(capability, 'showLegend', true)),
      showAxis: asBoolean(config.showAxis, capabilityDefault(capability, 'showAxis', true)),
      showDataLabel: asBoolean(config.showDataLabel, false),
      rankingMode: asString(config.rankingMode) === 'ranked' ? 'ranked' : 'standard',
      xAxisTitle: asString(config.xAxisTitle),
      yAxisTitle: asString(config.yAxisTitle),
      legendTitle: asString(config.legendTitle),
      colorPalette: ['default', 'fresh', 'warm', 'contrast', 'mono'].includes(asString(config.colorPalette))
        ? asString(config.colorPalette) as DashboardWidget['colorPalette']
        : 'default',
      barOrientation: asString(config.barOrientation) === 'horizontal' || (!asString(config.barOrientation) && capabilityDefault<'vertical' | 'horizontal'>(capability, 'orientation', 'vertical') === 'horizontal') ? 'horizontal' : 'vertical',
      lineSmooth: asBoolean(config.lineSmooth, true),
      areaFill: asBoolean(config.areaFill, false),
      pieShape: asString(config.pieShape) === 'pie' || (!asString(config.pieShape) && capabilityDefault<'donut' | 'pie'>(capability, 'shape', 'donut') === 'pie') ? 'pie' : 'donut',
      crossFilter: isTextWidget ? false : asBoolean(config.crossFilter, capabilityBoolean(capability, 'supportsCrossFilter', false)),
      drillDown: isTextWidget ? false : asBoolean(config.drillDown, capabilityBoolean(capability, 'supportsDrillDown', false)),
      globalFilterTarget: isTextWidget ? false : asBoolean(config.globalFilterTarget, false),
      capabilityWarning,
      analysisDefinition: config.analysisDefinition && typeof config.analysisDefinition === 'object'
        ? config.analysisDefinition as DashboardWidget['analysisDefinition']
        : undefined,
      analysisDefinitionDigest: asString(config.analysisDefinitionDigest) || undefined,
      analysisReceipt: config.analysisReceipt && typeof config.analysisReceipt === 'object'
        ? config.analysisReceipt as DashboardWidget['analysisReceipt']
        : undefined,
      analysisReceiptKey: asString(config.analysisReceiptKey) || undefined,
      analysisSemanticKey: asString(config.analysisSemanticKey) || undefined,
      domainEnhancementSource: module.domainEnhancementSource,
    };
    widgets.push(widget);
    layout.push(restoreLayout(config.layout, type, widget.id, widgets.length - 1));
  }
  return { widgets, layout, filters: restoreDashboardFilterScopes(payload, restoredFilters, widgets), canvasWidthMode };
}
export function findTableModule(payload: DashboardDataPayload, tableKey: string | undefined): NavigationModule | undefined {
  if (!tableKey) return undefined;
  return payload.config.navigation.find((module) => module.tableKey === tableKey);
}
export function dashboardTableName(payload: DashboardDataPayload, tableKey: string | undefined): string {
  if (!tableKey) return '未绑定数据源';
  return findTableModule(payload, tableKey)?.name
    || payload.config.referenceSources?.find((source) => source.tableKey === tableKey)?.name
    || tableKey;
}
export function relationshipTableName(payload: DashboardDataPayload, relationship: DashboardWidgetRelationshipQuery, side: 'left' | 'right'): string {
  const tableKey = side === 'left' ? relationship.leftTableKey : relationship.rightTableKey;
  return dashboardTableName(payload, tableKey) || (side === 'left' ? '左表' : '右表');
}
export function relationshipFieldLabel(payload: DashboardDataPayload, relationship: DashboardWidgetRelationshipQuery, side: 'left' | 'right', field: string): string {
  return field ? `${relationshipTableName(payload, relationship, side)}.${field}` : relationshipTableName(payload, relationship, side);
}
function missingFilterFields(filters: unknown, columns: string[], includeDisabled = false): string[] {
  const missing = new Set<string>();
  if (Array.isArray(filters)) {
    for (const item of filters) {
      const field = asString(item?.field).trim();
      if (field && (includeDisabled || item.enabled !== false) && !columns.includes(field)) missing.add(field);
    }
  } else if (filters && typeof filters === 'object') {
    // Older saved views also store filters as a map from column to condition.
    for (const [field, rule] of Object.entries(filters)) {
      const active = rule && typeof rule === 'object' ? rule.enabled !== false : Boolean(String(rule ?? '').trim());
      if (active && !columns.includes(field)) missing.add(field);
    }
  }
  return [...missing];
}

export function getWidgetFilterEditor(widget: DashboardWidget | undefined, columns: string[], choices: string[]) {
  // Retain broken filters in the inspector without turning their fields into valid choices.
  const filters = widget?.filters ?? [];
  return {
    filters,
    missing: missingFilterFields(filters, columns, true),
    editable: Boolean(widget && widget.type !== 'text' && widget.dataMode !== 'relationship' && (choices.length || filters.length)),
  };
}

export function getDashboardWidgetSourceSummary(payload: DashboardDataPayload, widget?: DashboardWidget): DashboardWidgetSourceSummary {
  if (!widget) return { kind: 'none', label: '未选择组件', tableKeys: [], exportActionLabel: '请选择数据组件后导出', exportUnavailableReason: '请先选择一个数据组件' };
  if (widget.type === 'text') return { kind: 'text', label: '不读取数据源', tableKeys: [], exportActionLabel: '文本组件没有数据可导出', exportUnavailableReason: '请改选读取数据的组件' };
  if (widget.dataMode === 'relationship' && !widget.relationship) return { kind: 'invalid', label: '关联配置已失效', tableKeys: [], exportActionLabel: '当前跨表组件无法导出', exportUnavailableReason: '请先替换已失效的跨表组件' };
  if (widget.dataMode === 'relationship' && widget.relationship) {
    const relationship = widget.relationship;
    const saved = relationship.relationKey
      ? payload.config.relationships.find((item) => item.relationKey === relationship.relationKey)
      : payload.config.relationships.find((item) => item.leftTableKey === relationship.leftTableKey && item.rightTableKey === relationship.rightTableKey);
    const relationName = saved?.name || widget.subtitle?.trim() || relationship.relationKey || '未命名关系';
    return {
      kind: 'relationship',
      label: `关系“${relationName}” · ${relationshipTableName(payload, relationship, 'left')} ↔ ${relationshipTableName(payload, relationship, 'right')}`,
      tableKeys: [relationship.leftTableKey, relationship.rightTableKey].filter(Boolean),
      exportActionLabel: '跨表结果暂不支持直接导出',
      exportUnavailableReason: '请改选普通数据组件导出筛选明细',
    };
  }
  const tableKey = widget.tableKey ?? '';
  const tableExists = Boolean(tableKey && payload.tableColumns[tableKey]);
  const tableName = dashboardTableName(payload, tableKey);
  if (!tableExists) return { kind: 'invalid', label: tableKey ? `已失效数据源“${tableName}”` : '未绑定数据源', tableKeys: tableKey ? [tableKey] : [], exportActionLabel: '当前数据源无法导出', exportUnavailableReason: '请先为组件替换有效数据源' };
  const metricKey = widget.metricFormulaText?.trim() || ['slicer', 'scatter', 'histogram', 'pivot'].includes(widget.type)
    ? undefined : widget.metricKey;
  if (metricKey && !payload.config.metricDefinitions?.some((metric) => metric.metricKey === metricKey && metric.tableKey === tableKey && metric.enabled !== false)) {
    return { kind: 'invalid', label: '已保存指标不可用', tableKeys: [tableKey], exportActionLabel: '当前指标无法导出', exportUnavailableReason: '请重新选择属于当前数据源的可用指标' };
  }
  const detail = widget.type === 'table' && widget.viewKey;
  const columns = detail ? getDetailColumns(payload, tableKey) : getMetricColumns(payload, tableKey);
  const invalidField = (label: string, field: string, guidance: string, repairViewKey?: string): DashboardWidgetSourceSummary => ({
    kind: 'invalid', label: `${label}“${field}”已失效`, tableKeys: [tableKey],
    exportActionLabel: '字段失效，无法导出', exportUnavailableReason: guidance, repairViewKey,
  });
  const [missingFilter] = missingFilterFields(widget.filters, columns);
  if (missingFilter) return invalidField('组件筛选字段', missingFilter, '请在属性中替换、停用或删除此筛选条件');
  if (widget.dimension && !['table', 'metric', 'histogram', 'pivot'].includes(widget.type) && !columns.includes(widget.dimension)) {
    return invalidField('维度', widget.dimension, '请在属性中重新选择维度');
  }
  if (widget.measure && !['table', 'slicer', 'pivot'].includes(widget.type) && !metricKey && !widget.metricFormulaText?.trim()
    && (widget.aggregation !== 'count' || widget.type === 'histogram') && !columns.includes(widget.measure)) {
    return invalidField('指标字段', widget.measure, '请在属性中重新选择指标字段');
  }
  if (['stacked-bar', 'heatmap', 'treemap'].includes(widget.type) && widget.secondaryDimension && !columns.includes(widget.secondaryDimension)) {
    return invalidField('第二维度', widget.secondaryDimension, '请在属性中重新选择第二维度');
  }
  if (widget.type === 'scatter' && widget.secondaryMeasure && !columns.includes(widget.secondaryMeasure)) {
    return invalidField('散点图 Y 轴指标', widget.secondaryMeasure, '请在属性中重新选择 Y 轴指标');
  }
  if (widget.viewKey) {
    const view = payload.config.tableViews.find((item) => item.viewKey === widget.viewKey && item.tableKey === tableKey);
    if (!view) return { kind: 'invalid', label: `已失效视图“${widget.viewKey}” · 源表“${tableName}”`, tableKeys: [tableKey], exportActionLabel: '当前视图无法导出', exportUnavailableReason: '请先为组件替换有效视图' };
    const search = view.config?.searchColumns;
    const missingScope = Array.isArray(search) && search.find(field => !columns.includes(field));
    if (missingScope) return invalidField('视图搜索字段', missingScope, '请在原视图中核对搜索范围', view.viewKey);
    if (detail) {
      const display = view.config?.columns;
      const missing = Array.isArray(display) && display.find(field => !columns.includes(field));
      if (missing) return invalidField('明细显示字段', missing, '请检查来源关系或在原视图中重新选择字段', view.viewKey);
      const sort = view.config?.sort as { field?: string; key?: string } | undefined;
      const field = sort?.field || sort?.key;
      if (field && !columns.includes(field)) return invalidField('明细排序字段', field, '请在原视图中重新选择排序字段', view.viewKey);
    }
    const [missingViewFilter] = missingFilterFields(view.config?.filters, columns);
    if (missingViewFilter && !detail && payload.detailFieldSources?.[tableKey]?.[missingViewFilter]) {
      return invalidField('汇总筛选字段', missingViewFilter, '此补入字段仅用于明细，请选择明细表或使用跨表组件');
    }
    if (missingViewFilter) return invalidField('视图筛选字段', missingViewFilter, `请修复视图“${view.name}”的筛选条件或替换数据源`, view.viewKey);
    return { kind: 'view', metricKey, label: `视图“${view.name}” · 源表“${tableName}”`, tableKeys: [tableKey], exportTableKey: tableKey, exportName: view.name, exportActionLabel: `导出“${view.name}”筛选明细` };
  }
  return { kind: 'table', metricKey, label: `数据表“${tableName}”`, tableKeys: [tableKey], exportTableKey: tableKey, exportName: tableName, exportActionLabel: `导出“${tableName}”筛选明细` };
}
export function relationshipSourceColumns(payload: DashboardDataPayload, tableKey: string): string[] {
  const ordinaryColumns = payload.tableColumns[tableKey];
  if (ordinaryColumns) return ordinaryColumns;
  return payload.config.referenceSources?.find((source) => source.tableKey === tableKey && source.exists)?.columns ?? [];
}
function relationshipDefinitionChanged(
  relationship: DashboardWidgetRelationshipQuery,
  savedRelationship: DataRelationshipConfig,
): boolean {
  const mappingSignature = (mappings: Array<{ leftField: string; rightField: string }>) => mappings
    .map((mapping) => `${mapping.leftField}=${mapping.rightField}`)
    .sort((left, right) => left.localeCompare(right, 'zh-CN'))
    .join('|');
  return relationship.leftTableKey !== savedRelationship.leftTableKey
    || relationship.rightTableKey !== savedRelationship.rightTableKey
    || relationship.joinType !== savedRelationship.joinType
    || mappingSignature(relationship.fieldMappings ?? []) !== mappingSignature(savedRelationship.fieldMappings ?? [])
    || JSON.stringify(relationship.relationFilters ?? []) !== JSON.stringify(savedRelationship.relationFilters ?? [])
    || JSON.stringify(relationship.preAggregation ?? null) !== JSON.stringify(savedRelationship.preAggregation ?? null);
}
export function relationSide({ tableColumns }: DashboardDataPayload, relation: Pick<DataRelationshipConfig, 'leftTableKey' | 'rightTableKey' | 'preAggregation'>,
  { field, sourceTableKey, side }: Pick<DashboardFilterRule, 'field' | 'sourceTableKey' | 'side'>, link = false) {
  const has = (key: string) => (!sourceTableKey || sourceTableKey === key) && tableColumns[key]?.includes(field);
  if (side !== 'right' && has(relation.leftTableKey)) return 'left';
  if (side === 'left' || !has(relation.rightTableKey)) return;
  // 联动只发送原值，别名不能接收同名原列的筛选。
  const pre = relation.preAggregation;
  if (!pre?.enabled || pre.groupFields.includes(field)) return 'right';
  const output = pre.measures.find(m => m.outputField === field);
  if (output ? output.field === field && (!link || output.aggregation === 'none')
    : !link && pre.measures.filter(m => m.field === field).length === 1) return 'right';
}

export function relationshipOutputs(pre: DataRelationshipConfig['preAggregation']) {
  const measures = pre?.measures ?? [];
  const outputs = measures.map(m => m.outputField);
  const rightGroupFields = new Set([...(pre?.groupFields ?? []), ...outputs]);
  const rightMeasureFields = new Set(outputs);
  // 旧组件可用无歧义的原字段名指定指标，分组仍用输出名。
  for (const {field} of measures) {
    if (!rightGroupFields.has(field) && measures.filter(m => m.field === field).length === 1) rightMeasureFields.add(field);
  }
  return { rightGroupFields, rightMeasureFields };
}

export function getDashboardWidgetConfigurationIssue(
  payload: DashboardDataPayload,
  widget: DashboardWidget,
): DashboardWidgetConfigurationIssue | null {
  if (widget.dataMode !== 'relationship') return null;
  const relationship = widget.relationship;
  if (!relationship) {
    return {
      code: 'relationship-widget-invalid',
      title: '关联分析配置已失效',
      description: '关联查询配置已经丢失，这个组件无法继续计算。',
      guidance: '请在“关联建模”中基于当前关系重新生成组件，确认新组件正确后再删除当前旧组件。',
    };
  }

  const problems: string[] = [];
  const savedRelationship = relationship.relationKey
    ? payload.config.relationships.find((item) => item.relationKey === relationship.relationKey)
    : payload.config.relationships.find((item) => (
      item.leftTableKey === relationship.leftTableKey
      && item.rightTableKey === relationship.rightTableKey
      && !relationshipDefinitionChanged(relationship, item)
    ));
  if (relationship.relationKey && !savedRelationship) problems.push('引用的关联模型已被删除');
  if (savedRelationship?.enabled === false) problems.push(`关联模型“${savedRelationship.name}”已停用`);
  if (savedRelationship && relationshipDefinitionChanged(relationship, savedRelationship)) problems.push('关联模型定义已经更新');

  const leftColumns = new Set(relationshipSourceColumns(payload, relationship.leftTableKey));
  const rightColumns = new Set(relationshipSourceColumns(payload, relationship.rightTableKey));
  if (!leftColumns.size) problems.push(`左侧数据源“${relationship.leftTableKey}”不存在`);
  if (!rightColumns.size) problems.push(`右侧数据源“${relationship.rightTableKey}”不存在`);
  if (!['left', 'inner', 'lookup'].includes(relationship.joinType)) problems.push('关联方式无效');
  if (!relationship.fieldMappings?.length) {
    problems.push('关联字段映射未配置');
  } else {
    relationship.fieldMappings.forEach((mapping) => {
      if (!leftColumns.has(mapping.leftField)) problems.push(`左侧关联字段“${mapping.leftField}”不存在`);
      if (!rightColumns.has(mapping.rightField)) problems.push(`右侧关联字段“${mapping.rightField}”不存在`);
    });
  }

  const aggregation = String(relationship.aggregation ?? '').trim();
  const groupedWidget = widget.type !== 'metric' && widget.type !== 'table';
  if (!RELATIONSHIP_AGGREGATIONS.has(aggregation)) problems.push('聚合方式未配置或已失效');
  if (aggregation === 'match-rate' && relationship.joinType !== 'left') problems.push('匹配率只能使用左连接');
  if (groupedWidget && !relationship.groupFields?.length) problems.push('图表缺少分组字段');
  if ((!aggregation || RELATIONSHIP_MEASURE_AGGREGATIONS.has(aggregation)) && !relationship.measure?.field) {
    problems.push('指标字段未配置');
  }

  const pre = relationship.preAggregation?.enabled ? relationship.preAggregation : null;
  const measures = pre?.measures ?? [];
  for (const { field } of measures) {
    if (!rightColumns.has(field)) problems.push(`右表预聚合字段“${field}”不存在`);
  }
  const { rightGroupFields, rightMeasureFields } = relationshipOutputs(pre);
  const validateAnalysisField = ({side, field}: DataRelationshipQueryField, label: string, allowed = rightGroupFields) => {
    const columns = side === 'left' ? leftColumns : pre ? allowed : rightColumns;
    if (!columns.has(field)) problems.push(`${label}“${field}”${side === 'right' && pre ? '不在右表预聚合输出中' : '不存在'}`);
  };
  relationship.groupFields?.forEach((field) => validateAnalysisField(field, '分组字段'));
  if (relationship.measure?.field) validateAnalysisField(relationship.measure, '指标字段', rightMeasureFields);
  relationship.relationFilters?.filter((filter) => filter.enabled !== false).forEach((filter) => {
    if (!rightColumns.has(filter.field)) problems.push(`关系筛选字段“${filter.field}”不存在`);
  });

  const uniqueProblems = Array.from(new Set(problems));
  if (!uniqueProblems.length) return null;
  const relationContext = savedRelationship
    ? `关联模型“${savedRelationship.name}”仍存在，但`
    : '';
  return {
    code: 'relationship-widget-invalid',
    title: '关联分析绑定已失效',
    description: `${relationContext}当前组件不能执行：${uniqueProblems.join('；')}。`,
    guidance: '请在组件属性中选择“修复分析口径”。关联模型或来源有变化时，先到关联建模核对。',
  };
}
export function isMachineRelationshipTitle(title: string): boolean {
  const normalized = title.trim();
  if (!normalized) return true;
  return /(^|[ /])(?:sum|avg|min|max|count|count-distinct|count_distinct)_/.test(normalized)
    || normalized.includes('左表.')
    || normalized.includes('右表.')
    || normalized.includes('left.')
    || normalized.includes('right.');
}
export function buildRelationshipWidgetTitle(
  payload: DashboardDataPayload,
  relationship?: DashboardWidgetRelationshipQuery,
  fallbackTitle = '',
): string {
  if (!relationship) return fallbackTitle || '跨表分析';
  const group = relationship.groupFields?.[0];
  const measure = relationship.measure ?? undefined;
  const aggregation = relationship.aggregation || 'count';
  const aggregationLabel = RELATIONSHIP_AGGREGATION_LABELS[aggregation] || aggregation;
  const groupLabel = group ? relationshipFieldLabel(payload, relationship, group.side, group.field) : '';
  const measureLabel = measure?.field
    ? relationshipFieldLabel(payload, relationship, measure.side, measure.field)
    : relationshipTableName(payload, relationship, 'left');
  if (groupLabel && aggregation === 'count') return `按${groupLabel}统计关联记录数`;
  if (groupLabel && aggregation === 'match-rate') return `按${groupLabel}统计匹配率`;
  if (groupLabel) return `按${groupLabel}看${measureLabel}${aggregationLabel}`;
  if (aggregation === 'count') return `${measureLabel}关联记录数`;
  return `${measureLabel}${aggregationLabel}`;
}

export function createRelationshipAnalysisWidget(payload: DashboardDataPayload, source: DataRelationshipConfig | DashboardWidgetRelationshipQuery,
  result: DataRelationshipQueryResult, options: { type?: DashboardWidget['type']; title?: string; subtitle?: string; topN?: number } = {}): DashboardWidget {
  const relationName = 'name' in source ? source.name : '';
  const relationship: DashboardWidgetRelationshipQuery = {
    leftTableKey: source.leftTableKey,
    rightTableKey: source.rightTableKey,
    relationKey: source.relationKey,
    fieldMappings: source.fieldMappings,
    relationFilters: source.relationFilters,
    preAggregation: source.preAggregation,
    joinType: source.joinType,
    groupFields: result.groups.map((item) => ({ side: item.side, field: item.field })),
    measure: result.measure ? { side: result.measure.side, field: result.measure.field } : null,
    aggregation: result.aggregation,
    minimumGroupCount: result.minimumGroupCount,
  };
  const type = options.type ?? (result.groups.length ? 'bar' : 'metric');
  return {
    id: `relation-${type}-${Date.now()}`, type,
    title: buildRelationshipWidgetTitle(payload, relationship, options.title), subtitle: options.subtitle ?? relationName,
    tableKey: source.leftTableKey, dataMode: 'relationship', relationship,
    dimension: result.groups[0]?.outputName || '',
    measure: result.metricName,
    aggregation: result.aggregation === 'match-rate' ? 'avg' : result.aggregation,
    sortDirection: 'desc', topN: options.topN ?? 12, valueFormat: 'auto', decimalPlaces: 2,
    showLegend: true, showAxis: true, colorPalette: 'default', barOrientation: 'vertical',
    lineSmooth: true, areaFill: false, pieShape: 'donut', crossFilter: true, drillDown: false,
  };
}
