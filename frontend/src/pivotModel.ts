import { clampInteger, inferDimensionColumns, inferMeasureColumns, isDateLikeColumn } from './dashboardModel';
import { getFieldProfilesForTable, getFieldSemanticsForTable, relationshipFieldSemantic } from './fieldSemantics';
import {
  getCalculatedMeasureFieldNames,
  getDefaultVisibleColumns,
  getFieldConfigMap,
  getFieldLabel,
  getMetricColumns,
  uniqueFieldNames,
} from './tableFieldModel';
import type {
  AnalysisViewType,
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardValueFormat,
  PivotValueAggregation,
  PivotViewDefinition,
  PivotViewValue,
  TableQueryGroupField,
  TableQueryRequest,
  TableQueryResult,
  TableQueryTimeGrain,
  TableViewConfig,
} from './types';

export const PIVOT_MAX_ROW_FIELDS = 3;
export const PIVOT_MAX_COLUMN_FIELDS = 1;
export const PIVOT_MAX_VALUES = 3;
export const PIVOT_QUERY_LIMIT = 1000;
export const PIVOT_MAX_DISPLAY_ROWS = 200;
export const PIVOT_MAX_DISPLAY_COLUMNS = 24;

const PIVOT_AGGREGATION_LABELS = new Map<PivotValueAggregation, string>([
  ['count', '计数'],
  ['count-distinct', '去重计数'],
  ['sum', '求和'],
  ['avg', '平均值'],
  ['min', '最小值'],
  ['max', '最大值'],
]);
export const PIVOT_AGGREGATION_OPTIONS = Array.from(
  PIVOT_AGGREGATION_LABELS,
  ([value, label]) => ({ value, label }),
);

export const PIVOT_TIME_GRAIN_OPTIONS: Array<{ value: TableQueryTimeGrain; label: string }> = [
  { value: 'day', label: '日' },
  { value: 'month', label: '月' },
  { value: 'quarter', label: '季度' },
  { value: 'year', label: '年' },
];

export const PIVOT_VALUE_FORMAT_OPTIONS: Array<{ value: DashboardValueFormat; label: string }> = [
  { value: 'auto', label: '自动' },
  { value: 'plain', label: '数字' },
  { value: 'compact', label: '紧凑数字' },
  { value: 'currency', label: '人民币' },
  { value: 'percent', label: '百分比' },
];

const VALID_TIME_GRAINS = new Set(PIVOT_TIME_GRAIN_OPTIONS.map((item) => item.value));
const VALID_VALUE_FORMATS = new Set(PIVOT_VALUE_FORMAT_OPTIONS.map((item) => item.value));

export type PivotQueryBundle = {
  main: TableQueryRequest | null;
  rowTotals: TableQueryRequest | null;
  columnTotals: TableQueryRequest | null;
  grandTotal: TableQueryRequest | null;
};

export type PivotMatrixColumn = {
  key: string;
  label: string;
  rawValue: unknown;
};

export type PivotMatrixRow = {
  key: string;
  labels: string[];
  rawValues: unknown[];
  cells: Record<string, Array<number | null>>;
  totals: Array<number | null>;
};

export type PivotMatrix = {
  rows: PivotMatrixRow[];
  columns: PivotMatrixColumn[];
  columnTotals: Record<string, Array<number | null>>;
  grandTotals: Array<number | null>;
  hasColumnDimension: boolean;
  truncatedRows: boolean;
  truncatedColumns: boolean;
  queryLimitReached: boolean;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function labelValue(value: unknown): string {
  if (value === null || value === undefined || String(value).trim() === '') return '（空）';
  return String(value);
}

function coordinateKey(values: unknown[]): string {
  return JSON.stringify(values);
}

function toFiniteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const numberValue = typeof value === 'number' ? value : Number(String(value).replace(/,/g, ''));
  return Number.isFinite(numberValue) ? numberValue : null;
}

export function getViewAnalysisType(view: Pick<TableViewConfig, 'config'> | null | undefined): AnalysisViewType {
  return view?.config?.analysisType === 'pivot' ? 'pivot' : 'detail';
}

function getPivotAllFields(payload: DashboardDataPayload, tableKey: string): string[] {
  return uniqueFieldNames(getMetricColumns(payload, tableKey));
}

export function getPivotFieldPresentation(
  payload: DashboardDataPayload,
  tableKey: string,
): { allFields: string[]; fieldLabels: Record<string, string> } {
  const allFields = getPivotAllFields(payload, tableKey);
  if (!allFields.length) return { allFields, fieldLabels: {} };
  const fieldConfigs = getFieldConfigMap(payload, tableKey);
  const fieldLabels = Object.fromEntries(allFields.map((field) => [field, getFieldLabel(fieldConfigs, field)]));
  return { allFields, fieldLabels };
}

export function getPivotFieldOptions(payload: DashboardDataPayload, tableKey: string, fields = getPivotAllFields(payload, tableKey)) {
  const profiles = getFieldProfilesForTable(payload, tableKey);
  const semantics = getFieldSemanticsForTable(payload, tableKey);
  const semanticMeasures: string[] = [];
  const semanticDimensions: string[] = [];
  const nonIdentifiers: string[] = [];
  for (const field of fields) {
    const role = semantics.get(field)?.role;
    const profile = profiles.get(field);
    if (role === 'measure' || (!role && (profile?.valueType === 'number' || (profile?.numericRatio ?? 0) >= 0.75))) semanticMeasures.push(field);
    if (['dimension', 'status', 'time'].includes(role ?? '') || (!role && profile?.groupable)) semanticDimensions.push(field);
    if (role !== 'identifier') nonIdentifiers.push(field);
  }
  const calculatedMeasures = getCalculatedMeasureFieldNames(payload, tableKey);
  const measureFields = uniqueFieldNames([...semanticMeasures, ...calculatedMeasures, ...inferMeasureColumns(payload.tableData[tableKey] ?? [], fields)]);
  const measureSet = new Set(measureFields);
  const inferred = inferDimensionColumns(fields);
  const fallbacks = nonIdentifiers.filter((field) => !measureSet.has(field));
  return { measureFields, dimensionFields: uniqueFieldNames([...semanticDimensions, ...inferred, ...fallbacks]) };
}

export function isPivotTimeField(payload: DashboardDataPayload, tableKey: string, field: string): boolean {
  return relationshipFieldSemantic(payload, tableKey, field)?.role === 'time' || isDateLikeColumn(field);
}

export function pivotAggregationNeedsNumericField(aggregation: PivotValueAggregation): boolean {
  return ['sum', 'avg', 'min', 'max'].includes(aggregation);
}

export function getPivotValueLabel(aggregation: PivotValueAggregation, fieldLabel: string): string {
  if (aggregation === 'count') return '记录数';
  const aggregationLabel = PIVOT_AGGREGATION_LABELS.get(aggregation) ?? aggregation;
  return `${aggregationLabel} · ${fieldLabel}`;
}

export function createDefaultPivotConfig(payload: DashboardDataPayload, tableKey: string): Record<string, unknown> {
  return {
    analysisType: 'pivot',
    columns: getDefaultVisibleColumns(payload, tableKey),
    filters: [],
    sort: {},
    search: '',
    rowHeight: 'standard',
    pivot: normalizePivotDefinition({ tableKey, config: {} }, payload),
  };
}

export function normalizePivotDefinition(
  view: Pick<TableViewConfig, 'config' | 'tableKey'>,
  payload: DashboardDataPayload,
): PivotViewDefinition {
  const tableKey = view.tableKey;
  const rawPivot = asRecord(view.config.pivot);
  const allFields = getPivotAllFields(payload, tableKey);
  const { dimensionFields: dimensions, measureFields } = getPivotFieldOptions(payload, tableKey, allFields);
  const dimensionSet = new Set(dimensions);
  const allFieldSet = new Set(allFields);
  const usedDimensions = new Set<string>();
  const normalizeGroups = (value: unknown, maximum: number): TableQueryGroupField[] => {
    if (!Array.isArray(value)) return [];
    const groups: TableQueryGroupField[] = [];
    for (const rawGroup of value) {
      const group = asRecord(rawGroup);
      const field = String(group?.field ?? '').trim();
      if (!field || !dimensionSet.has(field) || usedDimensions.has(field)) continue;
      const rawGrain = String(group?.timeGrain ?? '') as TableQueryTimeGrain;
      const timeGrain = VALID_TIME_GRAINS.has(rawGrain) && isPivotTimeField(payload, tableKey, field)
        ? rawGrain
        : undefined;
      groups.push({ field, ...(timeGrain ? { timeGrain } : {}) });
      usedDimensions.add(field);
      if (groups.length >= maximum) break;
    }
    return groups;
  };
  let rows = normalizeGroups(rawPivot?.rows, PIVOT_MAX_ROW_FIELDS);
  if (!rows.length && dimensions[0]) {
    rows = [{ field: dimensions[0] }];
    usedDimensions.add(dimensions[0]);
  }
  const columns = normalizeGroups(rawPivot?.columns, PIVOT_MAX_COLUMN_FIELDS);
  const rawValues = Array.isArray(rawPivot?.values) ? rawPivot.values : [];
  const values: PivotViewValue[] = [];
  let fieldConfigMap: ReturnType<typeof getFieldConfigMap> | undefined;
  for (const [index, rawValue] of rawValues.entries()) {
    const item = asRecord(rawValue);
    const rawAggregation = String(item?.aggregation ?? 'count') as PivotValueAggregation;
    const aggregation = PIVOT_AGGREGATION_LABELS.has(rawAggregation) ? rawAggregation : 'count';
    const field = String(item?.field ?? '').trim();
    const requiresNumericField = pivotAggregationNeedsNumericField(aggregation);
    const validField = aggregation === 'count'
      ? ''
      : requiresNumericField
        ? measureFields.includes(field) ? field : measureFields[0] ?? ''
        : allFieldSet.has(field) ? field : dimensions[0] ?? measureFields[0] ?? '';
    if (aggregation !== 'count' && !validField) continue;
    const rawFormat = String(item?.valueFormat ?? 'auto') as DashboardValueFormat;
    values.push({
      id: String(item?.id ?? `pivot-value-${index + 1}`),
      field: validField,
      aggregation,
      label: String(item?.label ?? '').trim()
        || getPivotValueLabel(aggregation, getFieldLabel(fieldConfigMap ??= getFieldConfigMap(payload, tableKey), validField)),
      valueFormat: VALID_VALUE_FORMATS.has(rawFormat) ? rawFormat : 'auto',
      decimalPlaces: clampInteger(item?.decimalPlaces, aggregation.includes('count') ? 0 : 2, 0, 6),
    });
    if (values.length >= PIVOT_MAX_VALUES) break;
  }
  if (!values.length) {
    values.push({
      id: 'pivot-value-1',
      field: '',
      aggregation: 'count',
      label: '记录数',
      valueFormat: 'plain',
      decimalPlaces: 0,
    });
  }
  return {
    rows,
    columns,
    values,
    sortDirection: rawPivot?.sortDirection === 'asc' ? 'asc' : 'desc',
    showRowTotals: rawPivot?.showRowTotals !== false,
    showColumnTotals: rawPivot?.showColumnTotals !== false,
  };
}

function getPivotQueryGroups(groups: TableQueryGroupField[], axis: 'row' | 'column'): TableQueryGroupField[] {
  return groups.map(({ field, timeGrain }, index) => ({
    field, ...(timeGrain ? { timeGrain } : {}), alias: `__pivot_${axis}_${index}`,
  }));
}

function defaultMetricOutputName(value: PivotViewValue): string {
  if (value.aggregation === 'count') return '记录数';
  if (value.aggregation === 'count-distinct') return `去重计数_${value.field}`;
  return `${value.aggregation}_${value.field}`;
}

export function buildPivotAggregateRequest(
  tableKey: string,
  definition: PivotViewDefinition,
  filters: DashboardFilterRule[],
  groupFields: TableQueryGroupField[],
  search = '',
): TableQueryRequest {
  const firstValue = definition.values[0];
  const firstMetricName = definition.values.length === 1 ? defaultMetricOutputName(firstValue) : '__pivot_value_0';
  const request: TableQueryRequest = {
    mode: 'aggregate',
    tableKey,
    filters,
    search,
    groupFields,
    limit: PIVOT_QUERY_LIMIT,
    sort: groupFields.length ? [{ field: firstMetricName, direction: definition.sortDirection }] : [],
  };
  if (definition.values.length === 1) {
    request.measure = firstValue.field;
    request.aggregation = firstValue.aggregation;
  } else {
    request.measures = definition.values.map((value, index) => ({
      field: value.field,
      aggregation: value.aggregation,
      alias: `__pivot_value_${index}`,
    }));
  }
  return request;
}

export function buildPivotQueryBundle(
  tableKey: string,
  definition: PivotViewDefinition,
  filters: DashboardFilterRule[],
  search = '',
): PivotQueryBundle {
  const rowGroups = getPivotQueryGroups(definition.rows, 'row');
  const columnGroups = getPivotQueryGroups(definition.columns, 'column');
  if (!rowGroups.length || !definition.values.length) {
    return { main: null, rowTotals: null, columnTotals: null, grandTotal: null };
  }
  const hasColumns = columnGroups.length > 0;
  const needsGrandTotal = definition.showColumnTotals;
  return {
    main: buildPivotAggregateRequest(tableKey, definition, filters, [...rowGroups, ...columnGroups], search),
    rowTotals: hasColumns ? buildPivotAggregateRequest(tableKey, definition, filters, rowGroups, search) : null,
    columnTotals: hasColumns && definition.showColumnTotals
      ? buildPivotAggregateRequest(tableKey, definition, filters, columnGroups, search)
      : null,
    grandTotal: needsGrandTotal
      ? buildPivotAggregateRequest(tableKey, definition, filters, [], search)
      : null,
  };
}

const comparePivotLabels = new Intl.Collator('zh-Hans-CN').compare;

function createResultRowReader(result: TableQueryResult | null, definition: PivotViewDefinition) {
  let names: string[];
  return (row: Record<string, unknown> | undefined): Array<number | null> => {
    names ??= !result ? definition.values.map((value, index) => (
      definition.values.length === 1 ? defaultMetricOutputName(value) : `__pivot_value_${index}`
    )) : result.measures?.length ? result.measures.map((item) => item.outputName)
      : [result.metricName || defaultMetricOutputName(definition.values[0])];
    return definition.values.map((_, index) => toFiniteNumber(row?.[names[index]]));
  };
}

export function buildPivotMatrix(
  definition: PivotViewDefinition,
  main: TableQueryResult | null,
  rowTotals: TableQueryResult | null,
  columnTotals: TableQueryResult | null,
  grandTotal: TableQueryResult | null,
): PivotMatrix {
  const [readMain, readRowTotals, readColumnTotals, readGrandTotal] = [main, rowTotals, columnTotals, grandTotal]
    .map((result) => createResultRowReader(result, definition));
  const hasColumnDimension = definition.columns.length > 0;
  const rowMap = new Map<string, PivotMatrixRow>();
  const columnMap = new Map<string, PivotMatrixColumn>();
  const allColumnKey = '__pivot_all__';
  if (!hasColumnDimension) columnMap.set(allColumnKey, { key: allColumnKey, label: '', rawValue: undefined });
  for (const sourceRow of main?.rows ?? []) {
    const rawValues = definition.rows.map((_, index) => sourceRow[`__pivot_row_${index}`]);
    const rowKey = coordinateKey(rawValues);
    const columnRawValue = hasColumnDimension ? sourceRow.__pivot_column_0 : undefined;
    const columnKey = hasColumnDimension ? coordinateKey([columnRawValue]) : allColumnKey;
    if (!columnMap.has(columnKey)) {
      columnMap.set(columnKey, { key: columnKey, label: labelValue(columnRawValue), rawValue: columnRawValue });
    }
    const matrixRow = rowMap.get(rowKey) ?? {
      key: rowKey,
      labels: rawValues.map(labelValue),
      rawValues,
      cells: {},
      totals: definition.values.map(() => null),
    };
    matrixRow.cells[columnKey] = readMain(sourceRow);
    rowMap.set(rowKey, matrixRow);
  }

  for (const sourceRow of rowTotals?.rows ?? []) {
    const rawValues = definition.rows.map((_, index) => sourceRow[`__pivot_row_${index}`]);
    const rowKey = coordinateKey(rawValues);
    const matrixRow = rowMap.get(rowKey);
    if (matrixRow) matrixRow.totals = readRowTotals(sourceRow);
  }
  if (!hasColumnDimension) {
    for (const row of rowMap.values()) row.totals = row.cells[allColumnKey] ?? definition.values.map(() => null);
  }

  const rawColumnTotals: Record<string, Array<number | null>> = {};
  for (const sourceRow of columnTotals?.rows ?? []) {
    const columnKey = coordinateKey([sourceRow.__pivot_column_0]);
    rawColumnTotals[columnKey] = readColumnTotals(sourceRow);
  }
  const grandTotals = readGrandTotal(grandTotal?.rows?.[0]);
  const direction = definition.sortDirection === 'asc' ? 1 : -1;
  const allRows = [...rowMap.values()].sort((left, right) => {
    const leftValue = left.totals[0];
    const rightValue = right.totals[0];
    if (leftValue !== null && rightValue !== null && leftValue !== rightValue) return (leftValue - rightValue) * direction;
    return comparePivotLabels(left.labels.join(' / '), right.labels.join(' / '));
  });
  const allColumns = [...columnMap.values()].sort((left, right) => {
    const leftValue = rawColumnTotals[left.key]?.[0];
    const rightValue = rawColumnTotals[right.key]?.[0];
    if (leftValue !== undefined && rightValue !== undefined && leftValue !== null && rightValue !== null && leftValue !== rightValue) {
      return (leftValue - rightValue) * direction;
    }
    return comparePivotLabels(left.label, right.label);
  });
  const rows = allRows.slice(0, PIVOT_MAX_DISPLAY_ROWS);
  const columns = allColumns.slice(0, hasColumnDimension ? PIVOT_MAX_DISPLAY_COLUMNS : 1);
  const visibleColumnTotals = Object.fromEntries(columns.map((column) => [
    column.key,
    rawColumnTotals[column.key] ?? definition.values.map(() => null),
  ]));
  return {
    rows,
    columns,
    columnTotals: visibleColumnTotals,
    grandTotals,
    hasColumnDimension,
    truncatedRows: allRows.length > rows.length,
    truncatedColumns: allColumns.length > columns.length,
    queryLimitReached: Boolean(main && main.rows.length >= main.limit),
  };
}

export function createPivotValueFormatter(definition: PivotViewValue): (value: number | null) => string {
  const { valueFormat, decimalPlaces, aggregation } = definition;
  const styled = valueFormat === 'currency' || valueFormat === 'percent';
  const fixedDecimals = styled || valueFormat === 'plain';
  let formatter: Intl.NumberFormat;
  return (value) => {
    if (value === null || !Number.isFinite(value)) return '—';
    formatter ??= new Intl.NumberFormat('zh-CN', {
      ...(styled ? { style: valueFormat, currency: 'CNY' } : valueFormat === 'compact' ? { notation: 'compact' } : {}),
      minimumFractionDigits: fixedDecimals ? decimalPlaces : 0,
      maximumFractionDigits: fixedDecimals || !aggregation.includes('count') ? decimalPlaces : 0,
    });
    return formatter.format(value);
  };
}

function nextDateBoundary(value: string, grain: TableQueryTimeGrain): { start: string; end: string } | null {
  const year = Number(value.slice(0, 4));
  if (!Number.isInteger(year)) return null;
  let month = 0;
  let day = 1;
  if (grain === 'day') {
    const match = value.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!match) return null;
    month = Number(match[2]) - 1;
    day = Number(match[3]);
  } else if (grain === 'month') {
    const match = value.match(/^(\d{4})-(\d{2})$/);
    if (!match) return null;
    month = Number(match[2]) - 1;
  } else if (grain === 'quarter') {
    const match = value.match(/^(\d{4})-Q([1-4])$/);
    if (!match) return null;
    month = (Number(match[2]) - 1) * 3;
  }
  const startDate = new Date(Date.UTC(year, month, day));
  const endDate = new Date(startDate);
  if (grain === 'day') endDate.setUTCDate(endDate.getUTCDate() + 1);
  else if (grain === 'month') endDate.setUTCMonth(endDate.getUTCMonth() + 1);
  else if (grain === 'quarter') endDate.setUTCMonth(endDate.getUTCMonth() + 3);
  else endDate.setUTCFullYear(endDate.getUTCFullYear() + 1);
  return { start: startDate.toISOString().slice(0, 10), end: endDate.toISOString().slice(0, 10) };
}

function groupFilters(group: TableQueryGroupField, rawValue: unknown, prefix: string): DashboardFilterRule[] {
  if (rawValue === null || rawValue === undefined || String(rawValue).trim() === '') {
    return [{ id: `${prefix}-empty`, field: group.field, operator: 'empty', value: '', enabled: true }];
  }
  const value = String(rawValue);
  if (group.timeGrain) {
    const boundary = nextDateBoundary(value, group.timeGrain);
    if (boundary) {
      return [
        { id: `${prefix}-start`, field: group.field, operator: 'gte', value: boundary.start, enabled: true },
        { id: `${prefix}-end`, field: group.field, operator: 'lt', value: boundary.end, enabled: true },
      ];
    }
  }
  return [{ id: `${prefix}-equals`, field: group.field, operator: 'equals', value, enabled: true }];
}

export function buildPivotCellFilters(
  definition: PivotViewDefinition,
  rowRawValues: unknown[],
  columnRawValue?: unknown,
): DashboardFilterRule[] {
  const rowFilters = definition.rows.flatMap((group, index) => groupFilters(group, rowRawValues[index], `pivot-row-${index}`));
  const columnFilters = definition.columns[0]
    ? groupFilters(definition.columns[0], columnRawValue, 'pivot-column-0')
    : [];
  return [...rowFilters, ...columnFilters];
}
