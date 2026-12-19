import type { TableQueryRequest, TableQueryResult } from '../types';

// Transient state lives in the source workspace, which is keyed by both workspace
// keys and table. Switching the interface must not throw away an unsubmitted search.
export type SourcePreview = {
  tab: 'rows' | 'fields' | 'impact' | 'records';
  selected: string;
  input: string;
  search: string;
  gap: string;
  page: number;
  sort?: { field: string; direction: 'asc' | 'desc' };
};

export const emptyPreview: SourcePreview = {
  tab: 'fields', selected: '', input: '', search: '', gap: '', page: 0,
};
export const pageSize = 30;

export function sourcePreviewRequest(tableKey: string, columns: string[], state: SourcePreview): TableQueryRequest | null {
  const { tab, search, page, gap, sort } = state;
  if (tab !== 'rows' || !columns.length || (gap && !columns.includes(gap)) || (sort && !columns.includes(sort.field))) return null;
  return {
    mode: 'detail', tableKey, columns, search, offset: page * pageSize, limit: pageSize,
    sort: sort ? [sort] : [],
    filters: gap ? [{ id: 'missing-field', enabled: true, operator: 'empty', field: gap, value: '' }] : [],
  };
}

export function sourcePreviewView(request: TableQueryRequest, result: TableQueryResult) {
  const { columns = [], filters = [], search = '' } = request;
  const sort = request.sort?.[0];
  const name = [
    filters[0] && filters[0].field + '为空',
    search && '搜索「' + search + '」',
    sort && sort.field + (sort.direction === 'asc' ? '升序' : '降序'),
  ].filter(Boolean).join(' · ');
  return {
    config: { columns, filters, sort: sort ?? {}, search, rowHeight: 'standard' },
    summary: [columns.length + ' 个原始字段', name || '全部记录', '当前匹配 ' + result.filteredRows.toLocaleString() + ' 行']
      .join(' · '),
  };
}
