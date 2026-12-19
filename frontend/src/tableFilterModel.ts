import { inferNumericColumns, isDateLikeColumn, isIdentifierColumn, parseFilterValues } from './dashboardModel';
import type { CalculatedFieldConfig, DashboardFilterOperator, DashboardFilterRule } from './types';

export const QUICK_DATE_FILTER_OPTIONS = [
  { label: '近 7 天', value: 'last7' },
  { label: '近 30 天', value: 'last30' },
  { label: '本月', value: 'thisMonth' },
  { label: '上月', value: 'lastMonth' },
  { label: '今年', value: 'thisYear' },
] as const;

function formatDateForFilter(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function addDays(date: Date, days: number): Date {
  const next = new Date(date);
  next.setDate(next.getDate() + days);
  return next;
}

export function getQuickDateRange(
  value: (typeof QUICK_DATE_FILTER_OPTIONS)[number]['value'],
): [string, string] {
  const today = new Date();
  const currentDay = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  if (value === 'last7') return [formatDateForFilter(addDays(currentDay, -6)), formatDateForFilter(currentDay)];
  if (value === 'last30') return [formatDateForFilter(addDays(currentDay, -29)), formatDateForFilter(currentDay)];
  if (value === 'thisMonth') {
    return [formatDateForFilter(new Date(currentDay.getFullYear(), currentDay.getMonth(), 1)), formatDateForFilter(currentDay)];
  }
  if (value === 'lastMonth') {
    const start = new Date(currentDay.getFullYear(), currentDay.getMonth() - 1, 1);
    const end = new Date(currentDay.getFullYear(), currentDay.getMonth(), 0);
    return [formatDateForFilter(start), formatDateForFilter(end)];
  }
  return [formatDateForFilter(new Date(currentDay.getFullYear(), 0, 1)), formatDateForFilter(currentDay)];
}

export function normalizeCalculatedValueType(valueType: unknown): 'number' | 'text' | 'date' | 'boolean' {
  const type = String(valueType ?? 'number').toLowerCase();
  if (type === 'text' || type === 'date' || type === 'boolean') return type;
  return 'number';
}

export function getCalculatedFieldValueType(
  calculatedFieldConfigs: CalculatedFieldConfig[],
  field: string | undefined,
): 'number' | 'text' | 'date' | 'boolean' | undefined {
  if (!field) return undefined;
  const config = calculatedFieldConfigs.find((item) => item.name === field && item.enabled !== false);
  return config ? normalizeCalculatedValueType(config.valueType) : undefined;
}

export function getFieldKindLabel(
  field: string | undefined,
  rows: Array<Record<string, unknown>>,
  columns: string[],
  calculatedFieldConfigs: CalculatedFieldConfig[] = [],
  numericColumns?: ReadonlySet<string>,
): string {
  if (!field) return '字段';
  const calculatedValueType = getCalculatedFieldValueType(calculatedFieldConfigs, field);
  if (calculatedValueType) return { number: '数值', text: '文本', date: '时间', boolean: '布尔' }[calculatedValueType];
  if (isDateLikeColumn(field)) return '时间';
  if (isIdentifierColumn(field)) return '编号';
  return (numericColumns ? numericColumns.has(field) : columns.includes(field) && inferNumericColumns(rows, [field]).length > 0) ? '数值' : '文本';
}

export function createFilterRule(field = ''): DashboardFilterRule {
  return {
    id: `filter-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    field,
    operator: 'contains',
    value: '',
    enabled: true,
  };
}

export function encodeListFilterValue(values: string[]): string {
  return JSON.stringify([...new Set(values.filter(Boolean))]);
}

export function encodeRangeFilterValue(start: string, end: string): string {
  return JSON.stringify([start, end]);
}

export function getDateInputValue(value: string): string {
  const matched = value.match(/\d{4}[-/]\d{1,2}[-/]\d{1,2}/);
  if (!matched) return value;
  const [year, month, day] = matched[0].replace(/\//g, '-').split('-');
  return `${year}-${month.padStart(2, '0')}-${day.padStart(2, '0')}`;
}

export function getDefaultFilterOperatorForField(
  field: string,
  rows: Array<Record<string, unknown>>,
  columns: string[],
  calculatedFieldConfigs: CalculatedFieldConfig[] = [],
): DashboardFilterOperator {
  if (!field) return 'contains';
  const calculatedValueType = getCalculatedFieldValueType(calculatedFieldConfigs, field);
  if (calculatedValueType) return calculatedValueType === 'date' || calculatedValueType === 'number' ? 'between' : 'contains';
  if (isDateLikeColumn(field)) return 'between';
  if (isIdentifierColumn(field)) return 'contains';
  return columns.includes(field) && inferNumericColumns(rows, [field]).length ? 'between' : 'contains';
}

export function isFilterFieldDateLike(
  field: string,
  calculatedFieldConfigs: CalculatedFieldConfig[] = [],
): boolean {
  const type = getCalculatedFieldValueType(calculatedFieldConfigs, field);
  return type ? type === 'date' : isDateLikeColumn(field);
}

export function getEmptyValueForOperator(operator: DashboardFilterOperator): string {
  if (operator === 'between') return encodeRangeFilterValue('', '');
  if (operator === 'in') return '[]';
  return '';
}

export function transitionFilterValueForOperator(
  filter: DashboardFilterRule,
  operator: DashboardFilterOperator,
): string {
  let value = filter.value;
  if (operator === 'empty' || operator === 'notEmpty') value = '';
  if (operator === 'in' && filter.operator !== 'in') value = filter.value ? encodeListFilterValue([filter.value]) : '[]';
  if (operator === 'between' && filter.operator !== 'between') value = encodeRangeFilterValue('', '');
  if (filter.operator === 'in' && operator !== 'in') value = parseFilterValues(filter.value)[0] ?? '';
  if (filter.operator === 'between' && operator !== 'between') value = '';
  return value;
}
