import { useEffect, useMemo, useState, type Dispatch, type DragEvent, type SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import type { Layout } from 'react-grid-layout';
import { WIDGET_NAME } from './chartCapabilities';
import { appendDashboardLayoutItems, createAutoSizedDashboardLayout, createCompactDashboardLayout } from './dashboardLayout';
import { getDashboardWidgetSourceSummary, getDefaultLayoutForType, isDateLikeColumn } from './dashboardModel';
import {
  applyLocalViewRows,
  clearDashboardFieldControlFilter,
  getDashboardApplicableFilters,
  getDashboardFilterSourceTableKey,
  getWidgetView,
  mergeFiltersForColumns,
  normalizeWidgetFilters,
  upsertDashboardFieldControlFilter,
} from './dashboardWidgetModel';
import type { WidgetPreset } from './dashboardRecommendations';
import type { DashboardDrilldownState } from './DashboardDrilldownPanel';
import { exportDetailCsv } from './detailCsvExport';
import { encodeRangeFilterValue } from './tableFilterModel';
import { getMetricColumns } from './tableFieldModel';
import { useTableQueryResult } from './useTableQueryResult';
import { useOperationRequest } from './useOperationRequest';
import { getViewColumns, getViewFilters, getViewSearch, getViewSort } from './viewModel';
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  TableQueryRequest,
  TableQueryTimeGrain,
} from './types';

function dateRangeForTimeGrain(value: string, grain: TableQueryTimeGrain | undefined): [string, string] | null {
  const text = value.trim();
  if (!text || !grain) return null;
  if (grain === 'year' && /^\d{4}$/.test(text)) return [`${text}-01-01`, `${text}-12-31`];
  if (grain === 'month' && /^\d{4}-\d{2}$/.test(text)) {
    const lastDay = new Date(Number(text.slice(0, 4)), Number(text.slice(5, 7)), 0).getDate();
    return [`${text}-01`, `${text}-${String(lastDay).padStart(2, '0')}`];
  }
  if (grain === 'quarter') {
    const match = text.match(/^(\d{4})-Q([1-4])$/);
    if (!match) return null;
    const year = Number(match[1]);
    const startMonth = (Number(match[2]) - 1) * 3 + 1;
    const endMonth = startMonth + 2;
    return [
      `${year}-${String(startMonth).padStart(2, '0')}-01`,
      `${year}-${String(endMonth).padStart(2, '0')}-${String(new Date(year, endMonth, 0).getDate()).padStart(2, '0')}`,
    ];
  }
  return grain === 'day' && /^\d{4}-\d{2}-\d{2}$/.test(text) ? [text, text] : null;
}

export function useDashboardEditorController({
  payload,
  widgets,
  exportWidget,
  filters,
  setFilters,
  layout,
  setLayout,
  editMode,
  setEditMode,
  addWidget,
}: {
  payload: DashboardDataPayload;
  widgets: DashboardWidget[];
  exportWidget?: DashboardWidget;
  filters: DashboardFilterRule[];
  setFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
  layout: Layout;
  setLayout: Dispatch<SetStateAction<Layout>>;
  editMode: boolean;
  setEditMode: (value: boolean) => void;
  addWidget: (type: DashboardWidget['type'], preset?: WidgetPreset) => void;
}) {
  const [dropActive, setDropActive] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [drilldown, setDrilldown] = useState<DashboardDrilldownState | null>(null);
  const exportRequest = useOperationRequest('dashboard-export');
  const exportSummary = getDashboardWidgetSourceSummary(payload, exportWidget);
  const exportTableKey = exportSummary.exportTableKey ?? '';
  const exportSourceColumns = getMetricColumns(payload, exportTableKey);
  const exportView = exportWidget && exportTableKey ? getWidgetView(payload, exportWidget) : undefined;
  const exportColumns = exportView ? getViewColumns(exportView, exportSourceColumns) : exportSourceColumns;
  const exportApplicableFilters = mergeFiltersForColumns(
    exportSourceColumns,
    exportView ? getViewFilters(exportView, exportSourceColumns) : [],
    exportWidget ? getDashboardApplicableFilters(payload, exportWidget, filters) : [],
    normalizeWidgetFilters(exportWidget?.filters, exportSourceColumns),
  );
  const exportSearch = exportView ? getViewSearch(exportView) : '';
  const exportSort = exportView ? getViewSort(exportView, exportSourceColumns) : [];
  const exportRows = applyLocalViewRows(exportTableKey ? payload.tableData[exportTableKey] ?? [] : [], exportSourceColumns, exportApplicableFilters, exportSearch, exportSort);
  const exportCountQuery = useTableQueryResult(payload, useMemo<TableQueryRequest | null>(() => exportTableKey && exportColumns.length ? {
    mode: 'detail',
    tableKey: exportTableKey,
    columns: exportColumns.slice(0, 1),
    filters: exportApplicableFilters,
    search: exportSearch,
    limit: 1,
    offset: 0,
  } : null, [exportTableKey, exportColumns, exportApplicableFilters, exportSearch]));
  const effectiveLayout = appendDashboardLayoutItems(
    [], layout.length ? layout : widgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, index)),
  );

  useEffect(() => {
    setLayout((current) => {
      const widgetIdSet = new Set(widgets.map((widget) => widget.id));
      const retained = current.filter((item) => widgetIdSet.has(String(item.i)));
      const retainedIds = new Set(retained.map((item) => String(item.i)));
      const missing = widgets.flatMap((widget, index) => (
        retainedIds.has(widget.id) ? [] : [getDefaultLayoutForType(widget.type, widget.id, index)]
      ));
      return appendDashboardLayoutItems([], [...retained, ...missing]);
    });
  }, [setLayout, widgets]);

  async function exportFilteredRows() {
    if (!exportTableKey || !exportColumns.length || exportSummary.exportUnavailableReason) {
      Toast.warning(exportSummary.exportUnavailableReason ?? '当前组件没有可导出的字段');
      return;
    }
    const name = exportSummary.exportName ?? '数据源';
    return exportDetailCsv(exportRequest, payload, {
      tableKey: exportTableKey, columns: exportColumns,
      filters: exportApplicableFilters, search: exportSearch, sort: exportSort,
    }, {
      fileName: `${name}_筛选明细`,
      success: (count) => `已导出“${name}”${count} 行筛选明细`,
      failure: '导出失败',
    });
  }
  function upsertFieldFilter(
    widget: DashboardWidget, field: string, operator: DashboardFilterOperator,
    value: string, activeFilterId?: string,
  ) {
    if (!getDashboardFilterSourceTableKey(payload, widget, field)) {
      Toast.warning(`无法确定 ${field} 来自哪个数据源，请在筛选中心中明确选择`);
      return;
    }
    setFilters((current) => upsertDashboardFieldControlFilter(
      payload, widget, current, field, operator, value, activeFilterId,
    ));
  }
  function setFieldFilter(
    widget: DashboardWidget, field: string, operator: DashboardFilterOperator,
    value: string, message?: string, activeFilterId?: string,
  ) {
    if (!field) return;
    upsertFieldFilter(widget, field, operator, value, activeFilterId);
    if (message) Toast.success(message);
  }
  function applyChartCrossFilter(widget: DashboardWidget, field: string, value: string) {
    if (!field) return;
    if (widget.dataMode === 'relationship') {
      if (widget.crossFilter !== false) {
        upsertFieldFilter(widget, field, 'equals', value);
        Toast.success(`已按跨表字段 ${field} = ${value} 筛选，请保存改动`);
      }
      return;
    }
    if (widget.crossFilter !== false && widget.type === 'line' && widget.timeGrain && isDateLikeColumn(field)) {
      const range = dateRangeForTimeGrain(value, widget.timeGrain);
      if (range) {
        upsertFieldFilter(widget, field, 'between', encodeRangeFilterValue(range[0], range[1]));
        if (widget.drillDown !== false) setDrilldown({ widget, openedAt: Date.now() });
        Toast.success(`已按 ${field} ${range[0]} 至 ${range[1]} 筛选${widget.drillDown !== false ? '并打开明细' : ''}`);
        return;
      }
    }
    if (widget.crossFilter !== false) upsertFieldFilter(widget, field, 'equals', value);
    if (widget.drillDown !== false) setDrilldown({ widget, pointFilter: { field, value }, openedAt: Date.now() });
    if (widget.crossFilter !== false && widget.drillDown !== false) Toast.success(`已按 ${field} = ${value} 筛选并打开明细`);
    else if (widget.crossFilter !== false) Toast.success(`已按 ${field} = ${value} 筛选`);
  }
  function clearFieldFilter(widget: DashboardWidget, field: string, activeFilterId?: string) {
    if (!field) return;
    setFilters((current) => clearDashboardFieldControlFilter(payload, widget, current, field, activeFilterId));
    Toast.success(`已清空 ${field} 筛选`);
  }
  function openWidgetDrilldown(widget: DashboardWidget, pointFilters?: DashboardFilterRule[]) {
    if (!widget.tableKey) {
      Toast.warning('该组件未选择数据源');
      return;
    }
    setDrilldown({ widget, pointFilters, openedAt: Date.now() });
  }
  function applyAutomaticLayout(kind: 'size' | 'arrange') {
    const sizing = kind === 'size';
    if (!widgets.length) {
      Toast.info('无组件');
      return;
    }
    const transform = sizing ? createAutoSizedDashboardLayout : createCompactDashboardLayout;
    setLayout(transform(widgets, effectiveLayout));
    setEditMode(true);
    Toast.success(sizing ? '已恢复推荐尺寸，请保存' : '已自动排版，请保存');
  }
  function autoSizeLayout() { applyAutomaticLayout('size'); }
  function autoArrangeLayout() { applyAutomaticLayout('arrange'); }
  function onCanvasDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (editMode) setDropActive(true);
  }
  function onCanvasDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    if (!editMode) return;
    const type = event.dataTransfer.getData('application/x-widget-type') as DashboardWidget['type'];
    const tableKey = event.dataTransfer.getData('application/x-widget-source');
    setDropActive(false);
    if (type && WIDGET_NAME[type]) addWidget(type, type === 'text' ? {} : { tableKey });
  }

  return {
    exportSummary,
    dropActive,
    zoom,
    setZoom,
    drilldown,
    setDrilldown,
    effectiveLayout,
    exportFilteredCount: exportCountQuery.result?.filteredRows ?? exportRows.length,
    exportRequest,
    exportFilteredRows,
    setFieldFilter,
    applyChartCrossFilter,
    clearFieldFilter,
    openWidgetDrilldown,
    autoSizeLayout,
    autoArrangeLayout,
    onLayoutCommit: (nextLayout: Layout) => setLayout([...nextLayout]),
    onCanvasDragOver,
    onCanvasDragLeave: () => setDropActive(false),
    onCanvasDrop,
  };
}
