import { useDeferredValue, useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Space from '@douyinfe/semi-ui/lib/es/space';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDownload, IconSaveStroked } from '@douyinfe/semi-icons';

import { formatFilterRuleValue } from './dashboardFilterPresentation';
import { dashboardExportSource } from './pivotViewSource';
import { findTableModule, formatCompactNumber, getDashboardWidgetSourceSummary } from './dashboardModel';
import { getDashboardApplicableFilters, getWidgetView, mergeFiltersForColumns, normalizeWidgetFilters } from './dashboardWidgetModel';
import { detailExportRange, exportDetailCsv } from './detailCsvExport';
import { TablePaginationControls } from './TablePaginationControls';
import { ExportOperationFeedback, QueryOperationFeedback } from './OperationFeedback';
import { isActiveOperationStatus } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { useCsvDelivery } from './CsvHandoff';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import {
  getDetailColumns,
  getDefaultVisibleColumns,
  getFieldConfigMap,
  getFieldLabel,
  getFieldWidth,
  getMetricColumns,
  getPayloadTableRowCount,
  getTablePixelWidth,
  uniqueFieldNames,
} from './tableFieldModel';
import { usePaginatedTableQuery } from './useTableQueryResult';
import { getViewColumns, getViewFilters, getViewSearch, getViewSearchScope, getViewSort, intersectSearch, type SearchScope } from './viewModel';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardWidget,
  NavigationModule,
  TableFieldConfig,
  TableQueryRequest,
} from './types';

type TableSortConfig = NonNullable<TableQueryRequest['sort']>;

export type DashboardDrilldownState = {
  widget: DashboardWidget;
  sourceVersion?: string;
  pointFilters?: DashboardFilterRule[];
  sourceSearch?: string;
  sourceSearchScope?: SearchScope;
  openedAt: number;
};

export function DashboardDrilldownPanel({
  drilldown, inline,
  dataRevision,
  payload,
  filters,
  onClose,
  onRefreshSource,
  onSaveDrilldownView,
  readOnly = false,
}: {
  drilldown: DashboardDrilldownState | null;
  inline?: boolean;
  dataRevision?: string;
  payload: DashboardDataPayload;
  filters: DashboardFilterRule[];
  onClose: () => void;
  onRefreshSource?: () => void;
  onSaveDrilldownView: (module: NavigationModule, config: Record<string, unknown>, name: string) => void;
  readOnly?: boolean;
}) {
  const [drilldownSearch, setDrilldownSearch] = useState('');
  const [drilldownSort, setDrilldownSort] = useState<TableSortConfig>([]);
  const exportRequest = useCsvDelivery(useOperationRequest('drilldown-export'));
  const exportingDrilldown = isActiveOperationStatus(exportRequest.status);
  const deferredDrilldownSearch = useDeferredValue(drilldownSearch);
  const drilldownView = drilldown?.widget ? getWidgetView(payload, drilldown.widget) : undefined;
  const source = drilldown?.widget.viewKey ? dashboardExportSource(payload, drilldown.widget)
    : getDashboardWidgetSourceSummary(payload, drilldown?.widget);
  const drilldownTableKey = source.exportTableKey ?? '';
  const tableView = drilldownView && drilldown?.widget.type === 'table';
  const analysisColumns = useMemo(() => tableView ? getDetailColumns(payload, drilldownTableKey)
    : getMetricColumns(payload, drilldownTableKey), [payload, drilldownTableKey, tableView]);
  const drilldownFieldConfigMap = useMemo(
    () => (drilldownTableKey ? getFieldConfigMap(payload, drilldownTableKey) : new Map<string, TableFieldConfig>()),
    [drilldownTableKey, payload],
  );
  const drilldownColumns = useMemo(() => {
    const available = drilldownView ? getViewColumns(drilldownView, analysisColumns)
      : drilldownTableKey ? getDefaultVisibleColumns(payload, drilldownTableKey) : analysisColumns;
    // A saved view keeps its explicit projection and order. Ordinary source drilldowns
    // bring the clicked metric and dimensions into view without dropping other fields.
    if (drilldownView || !drilldown) return available;
    const { measure, secondaryMeasure, dimension, secondaryDimension } = drilldown.widget;
    return uniqueFieldNames([measure, secondaryMeasure, dimension, secondaryDimension]
      .filter((field): field is string => Boolean(field && available.includes(field))).concat(available));
  }, [drilldown, drilldownView, drilldownTableKey, payload, analysisColumns]);
  const drilldownTableWidth = useMemo(
    () => getTablePixelWidth(drilldownFieldConfigMap, drilldownColumns),
    [drilldownColumns, drilldownFieldConfigMap],
  );
  const drilldownViewFilters = drilldownView ? getViewFilters(drilldownView, analysisColumns) : [];
  const drilldownViewSearch = drilldownView ? getViewSearch(drilldownView) : drilldown?.sourceSearch ?? '';
  const drilldownViewSort = drilldownView ? getViewSort(drilldownView, analysisColumns) : [];
  const drilldownWidgetFilters = drilldown?.widget ? normalizeWidgetFilters(drilldown.widget.filters, analysisColumns) : [];
  const drilldownPointFilters = mergeFiltersForColumns(
    analysisColumns,
    drilldown?.pointFilters ?? [],
  );
  const drilldownBaseFilters = mergeFiltersForColumns(
    analysisColumns,
    drilldownViewFilters,
    drilldown?.widget ? getDashboardApplicableFilters(payload, drilldown.widget, filters) : [],
    drilldownWidgetFilters,
  );
  const filtersForQuery = [...drilldownBaseFilters, ...drilldownPointFilters.filter(point =>
    !drilldownBaseFilters.some(base => base.field === point.field && base.operator === point.operator && base.value === point.value))];
  const sort = drilldownSort.length ? drilldownSort : drilldownViewSort;
  const drilldownSortField = sort?.[0]?.field ?? '';
  const drilldownSortDirection = sort?.[0]?.direction ?? 'asc';
  const drilldownSource = findTableModule(payload, drilldownTableKey);
  const searchScope = drilldownView ? getViewSearchScope(drilldownView) : drilldown?.sourceSearchScope ?? {};
  const { search: drilldownSearchText, searchTerms } = intersectSearch(searchScope, drilldownViewSearch, deferredDrilldownSearch);
  const searchColumns = drilldownSearchText ? searchScope.searchColumns
    ?? (drilldown?.widget.type === 'table' ? undefined : analysisColumns) : undefined;
  const detailRequest: TableQueryRequest | null = drilldown && drilldownTableKey && drilldownColumns.length ? {
    mode: 'detail',
    expectedSourceVersion: drilldown.sourceVersion,
    tableKey: drilldownTableKey,
    metricKey: source.metricKey,
    columns: drilldownColumns,
    filters: filtersForQuery,
    search: drilldownSearchText,
    searchTerms, searchColumns,
    sort,
  } : null;
  const {
    query: drilldownQuery, pageIndex: drilldownPageIndex, pageSize: drilldownPageSize,
    setPageIndex: setDrilldownPageIndex, setPageSize: setDrilldownPageSize,
  } = usePaginatedTableQuery(payload, detailRequest, [deferredDrilldownSearch, drilldown?.openedAt, drilldownSort], dataRevision);
  const confirmed = drilldownSearch === deferredDrilldownSearch && drilldownQuery.status === 'succeeded' && drilldownQuery.result && !drilldownQuery.hasPreviousResult;
  useEffect(() => exportRequest.abandon, [exportRequest.abandon, confirmed, drilldownQuery.result?.queryVersion, drilldown?.openedAt]);
  // A saved view has no metric binding. Store the exact effective filters returned by SQL.
  const drilldownSavedFilters = source.metricKey && confirmed
    ? normalizeWidgetFilters(drilldownQuery.result?.filters, analysisColumns) : filtersForQuery;
  const drilldownRows = drilldownQuery.result?.rows ?? [];
  const drilldownFilteredRows = drilldownQuery.result?.filteredRows ?? 0;
  const range = detailExportRange(confirmed ? drilldownFilteredRows : 0, '导出明细');
  const drilldownTotalRows = drilldownQuery.result?.totalRows ?? getPayloadTableRowCount(payload, drilldownTableKey);
  useEffect(() => {
    setDrilldownSearch('');
    setDrilldownSort([]);
  }, [drilldown?.openedAt]);
  function toggleDrilldownSort(column: string) {
    if (!column) return;
    setDrilldownSort((current) => {
      const active = current[0];
      if (active?.field !== column) return [{ field: column, direction: 'asc' }];
      if (active.direction === 'asc') return [{ field: column, direction: 'desc' }];
      return [];
    });
  }
  async function exportDrilldownRows() {
    if (!drilldown || !detailRequest || !confirmed || !drilldownQuery.result) return;
    const pointText = drilldownPointFilters.length ? `_${[...new Set(drilldownPointFilters.map((filter) => filter.field))].join('_')}` : '';
    const outcome = await exportDetailCsv(exportRequest, payload, {
      ...detailRequest, columns: drilldownColumns,
    }, {
      fileName: `${drilldown.widget.title}_明细${pointText}`,
      success: (count) => `已导出 ${count} 行明细`,
      failure: '导出明细失败',
    }, drilldownQuery.result);
    if (outcome === 'stale') refreshDetail();
  }
  function saveDrilldownAsView() {
    if (!drilldown || !detailRequest || !confirmed) {
      Toast.warning('当前下钻明细没有可保存的数据源');
      return;
    }
    const module = payload.config.navigation.find((item) => item.tableKey === drilldownTableKey);
    if (!module) {
      Toast.warning('当前下钻数据源已不存在');
      return;
    }
    const pointText = drilldownPointFilters.length ? ` · ${[...new Set(drilldownPointFilters.map((filter) => filter.field))].join(' / ')}` : '';
    onSaveDrilldownView(module, {
      columns: drilldownColumns,
      filters: drilldownSavedFilters,
      sort: sort?.[0] ?? {},
      search: drilldownSearchText, searchTerms, searchColumns,
      rowHeight: 'standard',
    }, `${drilldown.widget.title}${pointText} 明细`);
  }
  function closeDrilldown() {
    exportRequest.abandon();
    onClose();
  }
  function refreshDetail() {
    if (!onRefreshSource || !drilldown?.sourceVersion) return drilldownQuery.restart();
    closeDrilldown();
    onRefreshSource();
  }
  const actions = (
    <Space>
      <Button onClick={closeDrilldown}>关闭</Button>
      {!readOnly && <Button icon={<IconSaveStroked />} onClick={saveDrilldownAsView} disabled={!confirmed}>保存为视图</Button>}
      <Button icon={<IconDownload />} theme="solid" title={range.title} loading={exportingDrilldown} onClick={exportDrilldownRows} disabled={!confirmed || !drilldownFilteredRows || exportingDrilldown}>{range.label}</Button>
    </Space>
  );
  const content = drilldown ? (
    <div className="drilldown-sheet">
      {source.exportUnavailableReason && <div role="alert">{source.exportUnavailableReason}</div>}
      <div className="drilldown-summary">
        <article>
          <span>数据源</span>
          <strong>{drilldownSource?.name ?? '未选择'}</strong>
        </article>
        <article>
          <span>明细行数</span>
          <strong>{confirmed ? `${formatCompactNumber(drilldownRows.length)} / ${formatCompactNumber(drilldownFilteredRows)}` : '—'}</strong>
          <em>当前页 / 匹配结果</em>
        </article>
        <article>
          <span>原表行数</span>
          <strong>{formatCompactNumber(drilldownTotalRows)}</strong>
        </article>
      </div>
      <div className="drilldown-tools">
        <Input
          prefix="搜索"
          placeholder="在下钻明细内搜索"
          value={drilldownSearch}
          onChange={setDrilldownSearch}
          showClear
        />
        <span>
          {drilldownSortField
            ? `按 ${drilldownSortField} ${drilldownSortDirection === 'asc' ? '升序' : '降序'}`
            : '点击表头可排序'}
        </span>
        {confirmed && <TablePaginationControls
          pageIndex={drilldownPageIndex}
          pageSize={drilldownPageSize}
          filteredRows={drilldownFilteredRows}
          onPageIndexChange={setDrilldownPageIndex}
          onPageSizeChange={setDrilldownPageSize}
        />}
      </div>
      <div className="drilldown-filter-tags">
        {drilldownSavedFilters.map((filter) => (
          <Tag key={filter.id} className="bi-info-tag">{filter.field} {FILTER_OPERATOR_OPTIONS.find((option) => option.value === filter.operator)?.label ?? '包含'} {formatFilterRuleValue(filter)}</Tag>
        ))}
        {!drilldownSavedFilters.length && !drilldownSearchText && <Tag>无额外筛选</Tag>}
        {searchTerms?.map(term => <Tag key={term} className="bi-info-tag">同时包含「{term}」</Tag>)}
        {drilldownSearchText && <Tag className="bi-info-tag">搜索「{drilldownSearchText}」</Tag>}
      </div>
      <QueryOperationFeedback query={drilldownQuery.operation?.error?.code === 'QUERY_VERSION_CHANGED'
        ? { ...drilldownQuery, retry: refreshDetail } : drilldownQuery} />
      <ExportOperationFeedback request={exportRequest} onRetry={exportDrilldownRows} />
      <div className="drilldown-table-wrap">
        <table className="full-table" style={{ minWidth: drilldownTableWidth }}>
          <colgroup>
            {drilldownColumns.map((column) => (
              <col key={column} style={{ width: getFieldWidth(drilldownFieldConfigMap, column) }} />
            ))}
          </colgroup>
          <thead>
            <tr>{drilldownColumns.map((column) => (
              <th key={column}>
                <button
                  type="button"
                  className={drilldownSortField === column ? 'drilldown-sort-button active' : 'drilldown-sort-button'}
                  onClick={() => toggleDrilldownSort(column)}
                >
                  <span>{getFieldLabel(drilldownFieldConfigMap, column)}</span>
                  {drilldownSortField === column && <em>{drilldownSortDirection === 'asc' ? '↑' : '↓'}</em>}
                </button>
              </th>
            ))}</tr>
          </thead>
          <tbody>
            {!confirmed ? (
              <tr><td colSpan={Math.max(1, drilldownColumns.length)}>{drilldownQuery.loading ? '正在读取明细…' : '暂无已确认结果'}</td></tr>
            ) : drilldownRows.length ? (
              drilldownRows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {drilldownColumns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={Math.max(1, drilldownColumns.length)}>没有匹配明细</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  ) : null;
  const title = drilldown ? `${drilldown.widget.title} · 明细下钻` : '明细下钻';
  if (inline) return drilldown ? <section className="su-drill" aria-label={title} onKeyDown={e => {
    if (e.key === 'Escape') closeDrilldown();
  }}>
    <div className="su-actions"><strong>{title}</strong>{actions}</div>{content}
  </section> : null;
  return <SideSheet title={title} visible={Boolean(drilldown)} width="min(820px, calc(var(--bi-viewport-width) - 16px))"
    closeOnEsc onCancel={closeDrilldown} footer={actions}>{content}</SideSheet>;
}
