import type { CalculatedFieldConfig, DashboardDataPayload, TableFieldConfig } from './types';

export function getCalculatedFieldNames(payload: DashboardDataPayload, tableKey: string | undefined): string[] {
  if (!tableKey) return [];
  const fromPayload = payload.calculatedFields?.[tableKey] ?? [];
  const fromConfig = getCalculatedFieldsForTable(payload, tableKey, false).map((field) => field.name);
  return uniqueFieldNames([...fromPayload, ...fromConfig]);
}

export function getMetricColumns(payload: DashboardDataPayload, tableKey: string | undefined, rawColumns?: string[]): string[] {
  if (!tableKey) return rawColumns ?? [];
  const columns = rawColumns ?? payload.tableColumns[tableKey] ?? [];
  const calculated = getCalculatedFieldNames(payload, tableKey);
  return [...columns, ...calculated.filter((field) => !columns.includes(field))];
}

// Projected fields are valid for detail SQL only. They must not enter aggregate selectors.
export function getDetailColumns(payload: DashboardDataPayload, tableKey: string | undefined, native = getMetricColumns(payload, tableKey)) {
  const fields = tableKey && payload.detailFieldSources?.[tableKey];
  return fields ? [...native, ...Object.keys(fields)] : native;
}

export function getCalculatedFieldsForTable(
  payload: DashboardDataPayload,
  tableKey: string | undefined,
  includeDisabled = true,
): CalculatedFieldConfig[] {
  if (!tableKey) return [];
  return (payload.config.calculatedFields ?? [])
    .filter((field) => field.tableKey === tableKey && (includeDisabled || field.enabled !== false));
}

export function getCalculatedMeasureFieldNames(payload: DashboardDataPayload, tableKey: string | undefined): string[] {
  return getCalculatedFieldsForTable(payload, tableKey, false)
    .filter((field) => String(field.valueType ?? 'number').toLowerCase() === 'number')
    .map((field) => field.name);
}

export function getTableFieldConfigs(payload: DashboardDataPayload, tableKey: string): TableFieldConfig[] {
  const columns = payload.tableColumns[tableKey] ?? [];
  const existing = payload.config.tableFields.filter((field) => field.tableKey === tableKey);
  const byName = new Map(existing.map((field) => [field.name, field]));
  return columns.map((column, index) => {
    const config = byName.get(column);
    return {
      tableKey,
      name: column,
      label: config?.label || column,
      type: config?.type || 'text',
      filterable: config?.filterable !== false,
      sortable: config?.sortable !== false,
      defaultVisible: config?.defaultVisible !== false,
      width: config?.width ?? 160,
      sort: Number(config?.sort ?? (index + 1) * 10),
    };
  }).sort((left, right) => left.sort - right.sort);
}

export function getFieldConfigMap(payload: DashboardDataPayload, tableKey: string): Map<string, TableFieldConfig> {
  return new Map(getTableFieldConfigs(payload, tableKey).map((field) => [field.name, field]));
}

export function getDefaultVisibleColumns(payload: DashboardDataPayload, tableKey: string): string[] {
  const configs = getTableFieldConfigs(payload, tableKey);
  const visible = configs.filter((field) => field.defaultVisible).map((field) => field.name);
  return visible.length ? visible : (payload.tableColumns[tableKey] ?? []);
}

export function getFieldLabel(fieldConfigMap: Map<string, TableFieldConfig>, column: string): string {
  return fieldConfigMap.get(column)?.label || column;
}

export function getFieldWidth(fieldConfigMap: Map<string, TableFieldConfig>, column: string): number {
  const width = Number(fieldConfigMap.get(column)?.width ?? 160);
  return Math.min(520, Math.max(80, Number.isFinite(width) ? width : 160));
}

export function getPayloadTableRowCount(payload: DashboardDataPayload, tableKey: string | undefined): number {
  if (!tableKey) return 0;
  return payload.summary.tableCounts[tableKey] ?? payload.tableData[tableKey]?.length ?? 0;
}

export function getTablePixelWidth(fieldConfigMap: Map<string, TableFieldConfig>, columns: string[]): number {
  return columns.reduce((total, column) => total + getFieldWidth(fieldConfigMap, column), 0);
}

export function uniqueFieldNames(fields: string[]): string[] {
  return [...new Set(fields.filter(Boolean))];
}
