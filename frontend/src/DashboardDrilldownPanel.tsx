import { useDeferredValue, useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Space from '@douyinfe/semi-ui/lib/es/space';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDownload, IconSaveStroked } from '@douyinfe/semi-icons';

import { formatFilterRuleValue } from './dashboardFilterPresentation';
import { findTableModule, formatCompactNumber } from './dashboardModel';
import { getDashboardApplicableFilters, getWidgetView, mergeFiltersForColumns, normalizeWidgetFilters } from './dashboardWidgetModel';
import { exportDetailCsv } from './detailCsvExport';
import { TablePaginationControls } from './TablePaginationControls';
import { ExportOperationFeedback, QueryOperationFeedback } from './OperationFeedback';
import { isActiveOperationStatus } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import {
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
import { getViewColumns, getViewFilters, getViewSearch, getViewSort } from './viewModel';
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
  pointFilter?: {
    field: string;
    value: string;
  };
  pointFilters?: DashboardFilterRule[];
  openedAt: number;
};

export function DashboardDrilldownPanel({
  drilldown,
  payload,
  filters,
  onClose,
  onSaveDrilldownView,
  readOnly = false,
}: {
  drilldown: DashboardDrilldownState | null;
  payload: DashboardDataPayload;
  filters: DashboardFilterRule[];
  onClose: () => void;
  onSaveDrilldownView: (module: NavigationModule, config: Record<string, unknown>, name: string) => void;
  readOnly?: boolean;
}) {
  const [drilldownSearch, setDrilldownSearch] = useState('');
  const [drilldownSort, setDrilldownSort] = useState<TableSortConfig>([]);
  const exportRequest = useOperationRequest('drilldown-export');
  const exportingDrilldown = isActiveOperationStatus(exportRequest.status);
  const deferredDrilldownSearch = useDeferredValue(drilldownSearch);
  const drilldownView = drilldown?.widget ? getWidgetView(payload, drilldown.widget) : undefined;
  const drilldownTableKey = drilldownView?.tableKey ?? drilldown?.widget.tableKey ?? '';
  const drilldownAnalysisColumns = useMemo(
    () => uniqueFieldNames(getMetricColumns(payload, drilldownTableKey)),
    [payload, drilldownTableKey],
  );
  const drilldownFieldConfigMap = useMemo(
    () => (drilldownTableKey ? getFieldConfigMap(payload, drilldownTableKey) : new Map<string, TableFieldConfig>()),
    [drilldownTableKey, payload],
  );
  const drilldownColumns = useMemo(() => {
    const available = drilldownView ? getViewColumns(drilldownView, drilldownAnalysisColumns)
      : drilldownTableKey ? getDefaultVisibleColumns(payload, drilldownTableKey) : drilldownAnalysisColumns;
    // A saved view keeps its explicit projection and order. Ordinary source drilldowns
    // bring the clicked metric and dimensions into view without dropping other fields.
    if (drilldownView || !drilldown) return available;
    const { measure, secondaryMeasure, dimension, secondaryDimension } = drilldown.widget;
    return uniqueFieldNames([measure, secondaryMeasure, dimension, secondaryDimension]
      .filter((field): field is string => Boolean(field && available.includes(field))).concat(available));
  }, [drilldown, drilldownView, drilldownTableKey, payload, drilldownAnalysisColumns]);
  const drilldownTableWidth = useMemo(
    () => getTablePixelWidth(drilldownFieldConfigMap, drilldownColumns),
    [drilldownColumns, drilldownFieldConfigMap],
  );
  const drilldownViewFilters = drilldownView ? getViewFilters(drilldownView, drilldownAnalysisColumns) : [];
  const drilldownViewSearch = drilldownView ? getViewSearch(drilldownView) : '';
  const drilldownViewSort = drilldownView ? getViewSort(drilldownView, drilldownAnalysisColumns) : [];
  const drilldownWidgetFilters = drilldown?.widget ? normalizeWidgetFilters(drilldown.widget.filters, drilldownAnalysisColumns) : [];
  const legacyPointFilters: DashboardFilterRule[] = drilldown?.pointFilter && drilldownAnalysisColumns.includes(drilldown.pointFilter.field)
    ? [{
        id: `drilldown-point-${drilldown.pointFilter.field}-${drilldown.pointFilter.value}`,
        field: drilldown.pointFilter.field,
        operator: 'equals',
        value: drilldown.pointFilter.value,
        enabled: true,
      }]
    : [];
  const drilldownPointFilters = mergeFiltersForColumns(
    drilldownAnalysisColumns,
    legacyPointFilters,
    drilldown?.pointFilters ?? [],
  );
  const drilldownBaseFilters = mergeFiltersForColumns(
    drilldownAnalysisColumns,
    drilldownViewFilters,
    drilldown?.widget ? getDashboardApplicableFilters(payload, drilldown.widget, filters) : [],
    drilldownWidgetFilters,
  );
  const drilldownSavedFilters = mergeFiltersForColumns(drilldownAnalysisColumns, drilldownBaseFilters, drilldownPointFilters);
  const drilldownSortField = drilldownSort[0]?.field ?? '';
  const drilldownSortDirection = drilldownSort[0]?.direction ?? 'asc';
  const drilldownSource = findTableModule(payload, drilldownTableKey);
  const drilldownSearchText = [drilldownViewSearch, deferredDrilldownSearch.trim()].filter(Boolean).join(' ');
  const {
    query: drilldownQuery, pageIndex: drilldownPageIndex, pageSize: drilldownPageSize,
    setPageIndex: setDrilldownPageIndex, setPageSize: setDrilldownPageSize,
  } = usePaginatedTableQuery(payload, useMemo<TableQueryRequest | null>(() => {
    if (!drilldown || !drilldownTableKey || !drilldownColumns.length) return null;
    return {
      mode: 'detail',
      tableKey: drilldownTableKey,
      columns: drilldownColumns,
      filters: drilldownSavedFilters,
      search: drilldownSearchText,
      sort: drilldownSort.length ? drilldownSort : drilldownViewSort,
    };
  }, [drilldown, drilldownColumns, drilldownSavedFilters, drilldownSearchText, drilldownSort, drilldownTableKey, drilldownViewSort]),
  [deferredDrilldownSearch, drilldown?.openedAt, drilldownSort]);
  const drilldownRows = drilldownQuery.result?.rows ?? [];
  const drilldownFilteredRows = drilldownQuery.result?.filteredRows ?? 0;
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
    if (!drilldown || !drilldownColumns.length) return;
    const pointText = drilldownPointFilters.length ? `_${[...new Set(drilldownPointFilters.map((filter) => filter.field))].join('_')}` : '';
    return exportDetailCsv(exportRequest, payload, {
      tableKey: drilldownTableKey,
      columns: drilldownColumns,
      filters: drilldownSavedFilters,
      search: drilldownSearchText,
      sort: drilldownSort.length ? drilldownSort : drilldownViewSort,
    }, {
      fileName: `${drilldown.widget.title}_明细${pointText}`,
      success: (count) => `已导出 ${count} 行明细`,
      failure: '导出明细失败',
    });
  }
  function saveDrilldownAsView() {
    if (!drilldown || !drilldownTableKey || !drilldownColumns.length) {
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
      sort: (drilldownSort.length ? drilldownSort : drilldownViewSort)?.[0] ?? {},
      search: drilldownSearchText,
      rowHeight: 'standard',
    }, `${drilldown.widget.title}${pointText} 明细`);
  }
  return (
      <SideSheet
        title={drilldown ? `${drilldown.widget.title} · 明细下钻` : '明细下钻'}
        visible={Boolean(drilldown)}
        width="min(820px, calc(var(--bi-viewport-width) - 16px))"
        onCancel={() => {
          exportRequest.abandon();
          onClose();
        }}
        footer={
          <Space>
            <Button onClick={() => onClose()}>关闭</Button>
            {!readOnly && <Button icon={<IconSaveStroked />} onClick={saveDrilldownAsView} disabled={!drilldown || !drilldownColumns.length}>保存为视图</Button>}
            <Button icon={<IconDownload />} theme="solid" loading={exportingDrilldown} onClick={exportDrilldownRows} disabled={!drilldownFilteredRows || exportingDrilldown}>导出明细</Button>
          </Space>
        }
      >
        {drilldown ? (
          <div className="drilldown-sheet">
            <div className="drilldown-summary">
              <article>
                <span>数据源</span>
                <strong>{drilldownSource?.name ?? '未选择'}</strong>
              </article>
              <article>
                <span>明细行数</span>
                <strong>{formatCompactNumber(drilldownRows.length)} / {formatCompactNumber(drilldownFilteredRows)}</strong>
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
              <TablePaginationControls
                pageIndex={drilldownPageIndex}
                pageSize={drilldownPageSize}
                filteredRows={drilldownFilteredRows}
                onPageIndexChange={setDrilldownPageIndex}
                onPageSizeChange={setDrilldownPageSize}
              />
            </div>
            <div className="drilldown-filter-tags">
              {drilldownSavedFilters.map((filter) => (
                <Tag key={filter.id} className="bi-info-tag">{filter.field} {FILTER_OPERATOR_OPTIONS.find((option) => option.value === filter.operator)?.label ?? '包含'} {formatFilterRuleValue(filter)}</Tag>
              ))}
              {!drilldownSavedFilters.length && <Tag>无额外筛选</Tag>}
              {drilldownSearchText && <Tag className="bi-info-tag">搜索：{drilldownSearchText}</Tag>}
            </div>
            <QueryOperationFeedback query={drilldownQuery} />
            <ExportOperationFeedback request={exportRequest} onRetry={() => void exportDrilldownRows()} />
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
                  {drilldownRows.length ? (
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
        ) : null}
      </SideSheet>
  );
}
