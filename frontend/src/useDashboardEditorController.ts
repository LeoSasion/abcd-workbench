import { useEffect, useState, type Dispatch, type DragEvent, type SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import type { Layout } from 'react-grid-layout';
import { WIDGET_NAME } from './chartCapabilities';
import { appendDashboardLayoutItems, createAutoSizedDashboardLayout, createCompactDashboardLayout } from './dashboardLayout';
import { dashboardExportSource } from './pivotViewSource';
import { dateRangeForTimeGrain } from './pivotModel';
import { getDefaultLayoutForType } from './dashboardModel';
import {
  clearDashboardFieldControlFilter,
  getDashboardApplicableFilters,
  getDashboardFilterSourceTableKey,
  getWidgetView,
  mergeFiltersForColumns,
  normalizeWidgetFilters,
  replaceChartFilters,
  upsertDashboardFieldControlFilter,
} from './dashboardWidgetModel';
import type { WidgetPreset } from './dashboardRecommendations';
import type { DashboardDrilldownState } from './DashboardDrilldownPanel';
import { detailExportRange, exportDetailCsv } from './detailCsvExport';
import { createFilterRule, encodeRangeFilterValue } from './tableFilterModel';
import { getDetailColumns, getMetricColumns } from './tableFieldModel';
import { useTableQueryResult } from './useTableQueryResult';
import { isStoppedQuery } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { useCsvDelivery } from './CsvHandoff';
import { getViewColumns, getViewFilters, getViewSearch, getViewSearchScope, getViewSort } from './viewModel';
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  TableQueryRequest,
  TableQueryResult,
} from './types';

export function useDashboardEditorController({
  payload,
  dataRevision,
  widgets,
  exportWidget,
  cardPreview,
  selectedConflict,
  refreshQueries,
  filters,
  setFilters,
  layout,
  setLayout,
  editMode,
  setEditMode,
  addWidget,
}: {
  payload: DashboardDataPayload;
  dataRevision: string;
  widgets: DashboardWidget[];
  exportWidget?: DashboardWidget;
  cardPreview?: TableQueryResult | null;
  selectedConflict?: boolean;
  refreshQueries: () => void;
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
  const detailWidget = drilldown && widgets.find(item => item.id === drilldown.widget.id
    && item.tableKey === drilldown.widget.tableKey && item.viewKey === drilldown.widget.viewKey);
  useEffect(() => {
    if (drilldown && !detailWidget) setDrilldown(null);
  }, [drilldown, detailWidget]);
  const exportRequest = useCsvDelivery(useOperationRequest('dashboard-export'));
  const exportSummary = dashboardExportSource(payload, exportWidget);
  const exportTableKey = exportSummary.exportTableKey ?? '';
  const exportSourceColumns = exportWidget?.viewKey && exportWidget.type === 'table'
    ? getDetailColumns(payload, exportTableKey) : getMetricColumns(payload, exportTableKey);
  const exportView = exportWidget && exportTableKey ? getWidgetView(payload, exportWidget) : undefined;
  const exportColumns = exportView ? getViewColumns(exportView, exportSourceColumns) : exportSourceColumns;
  const exportApplicableFilters = mergeFiltersForColumns(
    exportSourceColumns,
    exportView ? getViewFilters(exportView, exportSourceColumns) : [],
    exportWidget ? getDashboardApplicableFilters(payload, exportWidget, filters) : [],
    normalizeWidgetFilters(exportWidget?.filters, exportSourceColumns),
  );
  const exportSearch = exportView ? getViewSearch(exportView) : '';
  const scope = getViewSearchScope(exportView);
  const exportSort = exportView ? getViewSort(exportView, exportSourceColumns) : [];
  const exportScope: TableQueryRequest = {
    mode: 'detail',
    tableKey: exportTableKey,
    metricKey: exportSummary.metricKey,
    filters: exportApplicableFilters,
    search: exportSearch,
    searchTerms: scope.searchTerms,
    searchColumns: scope.searchColumns ?? ((exportSearch || scope.searchTerms) && exportWidget?.type !== 'table' ? exportSourceColumns : undefined),
    columns: exportColumns,
    sort: exportSort,
    offset: 0,
    ...(cardPreview?.sourceVersion && { expectedSourceVersion: cardPreview.sourceVersion }),
  };
  // Only tables already have a verified detail preview at the displayed version.
  const needsCount = !selectedConflict && (exportWidget?.type === 'slicer' || cardPreview?.mode === 'aggregate');
  const exportCountQuery = useTableQueryResult(payload, needsCount && exportTableKey && exportColumns.length ? {
    ...exportScope, previewColumns: exportColumns.slice(0, 1), limit: 1,
  } : null, dataRevision);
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

  const preview = selectedConflict ? null : cardPreview?.mode === 'detail' ? cardPreview
    : needsCount && exportCountQuery.status === 'succeeded' && !exportCountQuery.hasPreviousResult ? exportCountQuery.result : null;
  useEffect(() => exportRequest.abandon, [exportRequest.abandon, preview?.queryVersion, exportWidget?.id, dataRevision]);
  const range = detailExportRange(preview?.filteredRows);
  const retryCount = cardPreview === null || (needsCount && isStoppedQuery(exportCountQuery.status));
  async function exportFilteredRows() {
    if (selectedConflict) return;
    if (!exportTableKey || !exportColumns.length || exportSummary.exportUnavailableReason) {
      Toast.warning(exportSummary.exportUnavailableReason ?? '当前组件没有可导出的字段');
      return;
    }
    if (retryCount) {
      if (cardPreview === null || exportCountQuery.operation?.error?.code === 'QUERY_VERSION_CHANGED') refreshQueries();
      else exportCountQuery.retry();
      Toast.info('正在重新核对行数，完成后可导出');
      return;
    }
    if (!preview?.filteredRows) return;
    const name = exportSummary.exportName ?? '数据源';
    const outcome = await exportDetailCsv(exportRequest, payload, {
      ...exportScope, columns: exportColumns, sort: exportSort,
    }, {
      fileName: `${name}_筛选明细`,
      success: (count) => `已导出“${name}”${count} 行筛选明细`,
      failure: '导出失败',
    }, preview);
    if (outcome === 'stale') refreshQueries();
  }
  function setFieldFilter(
    widget: DashboardWidget, field: string, operator: DashboardFilterOperator,
    value: string, message?: string, activeFilterId?: string,
  ) {
    if (!field) return;
    if (!getDashboardFilterSourceTableKey(payload, widget, field)) {
      Toast.warning(`无法确定 ${field} 来自哪个数据源，请在筛选中心中明确选择`);
      return;
    }
    setFilters((current) => upsertDashboardFieldControlFilter(
      payload, widget, current, field, operator, value, activeFilterId,
    ));
    if (message) Toast.success(message);
  }
  function applyChartCrossFilter(widget: DashboardWidget, field: string, value: string, bounds?: DashboardFilterRule[], sourceVersion?: string) {
    const link = widget.crossFilter !== false;
    const drill = widget.drillDown !== false && widget.dataMode !== 'relationship';
    if (!field || (!link && !drill)) return;
    const range = widget.type === 'line' && widget.dataMode !== 'relationship'
      ? dateRangeForTimeGrain(value, widget.timeGrain) : null;
    const points: DashboardFilterRule[] = bounds ?? [{
      ...createFilterRule(field), operator: range ? 'between' : value === '' ? 'empty' : 'equals',
      value: range ? encodeRangeFilterValue(...range) : value,
    }];
    if (link) {
      const source = getDashboardFilterSourceTableKey(payload, widget, field);
      if (!source) { Toast.warning('请先确认字段的数据源'); return; }
      setFilters(current => replaceChartFilters(current, widget, points, source));
    }
    if (drill) openWidgetDrilldown(widget, points, sourceVersion);
    if (link) Toast.success('已按 ' + field + ' ' + (value || '为空') + ' 筛选' + (drill ? '并打开明细' : ''));
  }
  function clearFieldFilter(widget: DashboardWidget, field: string, activeFilterId?: string) {
    if (!field) return;
    setFilters((current) => clearDashboardFieldControlFilter(payload, widget, current, field, activeFilterId));
    Toast.success(`已清空 ${field} 筛选`);
  }
  function openWidgetDrilldown(widget: DashboardWidget, pointFilters?: DashboardFilterRule[], sourceVersion?: string) {
    if (!widget.tableKey) {
      Toast.warning('该组件未选择数据源');
      return;
    }
    setDrilldown({ widget, pointFilters, sourceVersion, openedAt: Date.now() });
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
    exportSummary: range.limited ? { ...exportSummary,
      exportActionLabel: range.label + ' · ' + exportSummary.exportName + '（匹配 ' + preview?.filteredRows + ' 行）',
    } : exportSummary,
    dropActive,
    zoom,
    setZoom,
    drilldown: drilldown && detailWidget ? { ...drilldown, widget: detailWidget } : null,
    setDrilldown,
    effectiveLayout,
    exportFilteredCount: preview?.filteredRows,
    retryCount,
    hasColumns: exportColumns.length > 0,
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
