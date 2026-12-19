import { parseFilterValues, parseRangeValues } from './dashboardModel';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import type { DashboardFilterRule } from './types';

export function formatFilterRuleValue(filter: DashboardFilterRule): string {
  if (filter.operator === 'empty' || filter.operator === 'notEmpty') return '';
  if (filter.operator === 'in') {
    const values = parseFilterValues(filter.value);
    if (!values.length) return '...';
    if (values.length === 1) return values[0];
    return `${values.length} 项`;
  }
  if (filter.operator === 'between') {
    const [start, end] = parseRangeValues(filter.value);
    if (!start && !end) return '...';
    return (filter.rollingDays ? '每日滚动 · ' : '') + `${start || '最小'} 至 ${end || '最大'}`;
  }
  return filter.value || '...';
}

export function formatFilterRuleSummary(filter: DashboardFilterRule): string {
  const operatorLabel = FILTER_OPERATOR_OPTIONS.find((option) => option.value === filter.operator)?.label ?? '包含';
  const valueLabel = formatFilterRuleValue(filter);
  return [filter.field, operatorLabel, valueLabel].filter(Boolean).join(' ');
}

export function formatFilterRuleSummaryList(filters: DashboardFilterRule[], limit = 3): string {
  const activeFilters = filters.filter((filter) => filter.enabled && filter.field);
  if (!activeFilters.length) return '';
  const summaries = activeFilters.slice(0, limit).map(formatFilterRuleSummary);
  const restCount = activeFilters.length - summaries.length;
  return restCount > 0 ? `${summaries.join('；')}；另有 ${restCount} 条` : summaries.join('；');
}
