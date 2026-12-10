import { normalizeFilterOperator, normalizeFilterRuleArray } from './filterOperators';
import type { DashboardFilterOperator, DashboardFilterRule, TableQueryRequest, TableViewConfig } from './types';

function asViewConfigArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map((item) => String(item)).filter(Boolean) : [];
}

export function getViewColumns(view: TableViewConfig, allColumns: string[]): string[] {
  if (!Array.isArray(view.config.columns)) return allColumns;
  const configured = asViewConfigArray(view.config.columns).filter((column) => allColumns.includes(column));
  return configured;
}

export function getViewSearch(view: TableViewConfig): string {
  return typeof view.config.search === 'string' ? view.config.search : '';
}

export function getViewSort(view: TableViewConfig, allColumns: string[]): TableQueryRequest['sort'] {
  const rawSort = view.config.sort;
  if (!rawSort || typeof rawSort !== 'object') return [];
  const item = rawSort as Record<string, unknown>;
  const field = String(item.field ?? item.key ?? '').trim();
  const direction = String(item.direction ?? item.dir ?? 'asc').toLowerCase() === 'desc' ? 'desc' : 'asc';
  return field && allColumns.includes(field) ? [{ field, direction }] : [];
}

export function getViewFilters(view: TableViewConfig, allColumns: string[]): DashboardFilterRule[] {
  const rawFilters = view.config.filters;
  if (Array.isArray(rawFilters)) {
    return normalizeFilterRuleArray(rawFilters, allColumns, 'contains', (field) => `view-filter-${field}`);
  }
  if (!rawFilters || typeof rawFilters !== 'object') return [];
  return Object.entries(rawFilters as Record<string, unknown>)
    .map(([field, rawValue]) => {
      if (!allColumns.includes(field)) return null;
      if (rawValue && typeof rawValue === 'object') {
        const config = rawValue as Record<string, unknown>;
        return {
          id: `view-filter-${field}`,
          field,
          operator: normalizeFilterOperator(config.operator, 'contains'),
          value: String(config.value ?? ''),
          enabled: config.enabled !== false,
        };
      }
      const value = String(rawValue ?? '').trim();
      return value ? {
        id: `view-filter-${field}`,
        field,
        operator: 'contains' as DashboardFilterOperator,
        value,
        enabled: true,
      } : null;
    })
    .filter((item): item is DashboardFilterRule => Boolean(item));
}
