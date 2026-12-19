import { normalizeFilterOperator, normalizeFilterRuleArray } from './filterOperators';
import type { DashboardFilterOperator, DashboardFilterRule, TableQueryRequest, TableViewConfig } from './types';

export function searchFieldIssue(columns: string[], searchColumns?: string[]) {
  const missing = searchColumns?.filter(field => !columns.includes(field));
  return missing?.length ? { tab: 'search' as const, fields: missing, message: '搜索字段「' + missing.join('、') + '」不可用。' } : null;
}

export function detailViewIssue(
  columns: string[], fields: string[], filters: DashboardFilterRule[], sort: string, searchColumns?: string[],
) {
  const unavailable = (field: string) => !columns.includes(field);
  const broken = filters.find(item => item.enabled !== false && unavailable(item.field));
  if (broken) return { tab: 'filters' as const, fields: [broken.field], message: '筛选字段「' + broken.field + '」不可用。请改选字段或停用该条件。' };
  if (sort && unavailable(sort)) return { tab: 'sort' as const, fields: [sort], message: '排序字段「' + sort + '」不可用。请改选字段或取消排序。' };
  const scope = searchFieldIssue(columns, searchColumns);
  if (scope) return scope;
  const missing = fields.filter(unavailable);
  if (missing.length) return { tab: 'fields' as const, fields: missing,
    message: '显示字段「' + missing.slice(0, 3).join('、') + '」' + (missing.length > 3 ? '等 ' + missing.length + ' 列' : '') + '不可用。' };
  return null;
}

function asViewConfigArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map((item) => String(item)).filter(Boolean) : [];
}

export function getViewColumns(view: TableViewConfig, allColumns: string[], keepMissing = false): string[] {
  if (!Array.isArray(view.config.columns)) return allColumns;
  const configured = asViewConfigArray(view.config.columns).filter((column) => keepMissing || allColumns.includes(column));
  return configured;
}

export type SearchScope = Pick<TableQueryRequest, 'searchTerms' | 'searchColumns'>;

export function getViewSearchScope(view?: TableViewConfig): SearchScope {
  const terms = [...new Set(asViewConfigArray(view?.config.searchTerms).map(term => term.trim()).filter(Boolean))];
  const columns = asViewConfigArray(view?.config.searchColumns);
  return { searchTerms: terms.length ? terms : undefined, searchColumns: columns.length ? columns : undefined };
}

// Keep the newest keyword editable. Earlier searches constrain the same rows independently.
export function intersectSearch(prior: SearchScope, base: string, typed: string) {
  const terms = [...new Set([...(prior.searchTerms ?? []), base, typed].map(s => s.trim()).filter(Boolean))];
  const search = terms.pop() ?? '';
  return { search, searchTerms: terms.length ? terms : undefined };
}

export function getViewSearch(view: TableViewConfig): string {
  return typeof view.config.search === 'string' ? view.config.search : '';
}

export function getViewSort(view: TableViewConfig, allColumns: string[], keepMissing = false): TableQueryRequest['sort'] {
  const rawSort = view.config.sort;
  if (!rawSort || typeof rawSort !== 'object') return [];
  const item = rawSort as Record<string, unknown>;
  const field = String(item.field ?? item.key ?? '').trim();
  const direction = String(item.direction ?? item.dir ?? 'asc').toLowerCase() === 'desc' ? 'desc' : 'asc';
  return field && (keepMissing || allColumns.includes(field)) ? [{ field, direction }] : [];
}

function filterValue(value: unknown) {
  return Array.isArray(value) ? JSON.stringify(value) : String(value ?? '');
}

export function getViewFilters(view: TableViewConfig, allColumns: string[], keepMissing = false): DashboardFilterRule[] {
  const rawFilters = view.config.filters;
  if (Array.isArray(rawFilters)) {
    return normalizeFilterRuleArray(rawFilters, keepMissing ? null : allColumns, 'contains', (field) => `view-filter-${field}`);
  }
  if (!rawFilters || typeof rawFilters !== 'object') return [];
  return Object.entries(rawFilters as Record<string, unknown>)
    .map(([field, rawValue]) => {
      if (!field || (!keepMissing && !allColumns.includes(field))) return null;
      if (rawValue && typeof rawValue === 'object') {
        const config = rawValue as Record<string, unknown>;
        return {
          id: `view-filter-${field}`,
          field,
          operator: normalizeFilterOperator(config.operator, 'contains'),
          value: filterValue(config.value),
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
