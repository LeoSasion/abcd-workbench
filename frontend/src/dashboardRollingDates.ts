import type { DashboardFilterRule } from './types';

export type RollingDays = 1 | 7 | 30;
const day = 86400000;
const offset = 8 * 3600000;

export function supportsDayRange(samples: string[]) {
  return samples.length > 0 && samples.every(value => {
    const normalized = value.trim().replace(/\//g, '-');
    if (!/^\d{4}-\d{2}-\d{2}(?:$|[ T])/.test(normalized) || !Number.isFinite(Date.parse(normalized))) return false;
    const date = normalized.slice(0, 10);
    return new Date(date).toISOString().startsWith(date);
  });
}

// Shanghai civil days for the current clock only. The historical dates in a report
// are evaluated by the query engine, never converted through the browser timezone.
export function shanghaiDay(now = Date.now()) {
  return Math.floor((now + offset) / day);
}
export function rollingRange(days: RollingDays, today = shanghaiDay()): [string, string] {
  const date = (n: number) => new Date(n * day).toISOString().slice(0, 10);
  return [date(today - days), date(today - 1)];
}
export function createRollingFilter(tableKey: string, field: string, days: RollingDays): DashboardFilterRule {
  return {
    id: 'filter-' + Date.now() + '-' + Math.random().toString(16).slice(2),
    field, operator: 'between', enabled: true, sourceTableKey: tableKey,
    origin: 'filter-center', targetMode: 'compatible', rollingDays: days, value: JSON.stringify(rollingRange(days)),
  };
}
export function resolveRollingFilters(filters: DashboardFilterRule[], today: number) {
  return filters.map(filter =>
    filter.rollingDays && filter.operator === 'between'
      ? { ...filter, value: JSON.stringify(rollingRange(filter.rollingDays, today)) } : filter);
}
