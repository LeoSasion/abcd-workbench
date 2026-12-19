import { useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { capabilityBoolean, capabilityDefault, getChartCapability, WIDGET_NAME } from './chartCapabilities';
import type { WidgetDeleteDialogState, WidgetDuplicateDialogState } from './DashboardDialogs';
import { appendCopiedDashboardWidgetLayout, appendDashboardLayoutItems } from './dashboardLayout';
import {
  findTableModule, getDefaultLayoutForType, getRecommendationDuplicateKey, getWidgetSemanticKey,
  inferMeasureColumns, invalidateWidgetAnalysisReceipt, isDateLikeColumn,
} from './dashboardModel';
import type { WidgetPreset, WidgetRecommendation } from './dashboardRecommendations';
import { getWidgetView, pickWidgetDimension } from './dashboardWidgetModel';
import type { DashboardDataPayload, DashboardWidget, TableViewConfig } from './types';
import type { useDashboardDraft } from './useDashboardDraft';
import { isWorkspaceTableModule } from './workspaceNavigation';

type Options = Pick<ReturnType<typeof useDashboardDraft>, 'setWidgets' | 'setLayout' | 'setSelectedWidgetId'> & {
  payload: DashboardDataPayload | null;
  activeDashboardKey: string;
  widgets: DashboardWidget[];
  onOpenDashboard: (view?: TableViewConfig) => void;
};

export function useDashboardWidgetActions({
  payload, activeDashboardKey, widgets, setWidgets, setLayout, setSelectedWidgetId, onOpenDashboard,
}: Options) {
  const [widgetDeleteDialog, setWidgetDeleteDialog] = useState<WidgetDeleteDialogState | null>(null);
  const [widgetDuplicateDialog, setWidgetDuplicateDialog] = useState<WidgetDuplicateDialogState | null>(null);

  function createDashboardWidget(
    type: DashboardWidget['type'],
    preset: WidgetPreset = {},
    idSuffix: string | number = Date.now(),
  ): DashboardWidget {
    if (!payload) throw new Error('仪表盘数据尚未加载');
    const isTextWidget = type === 'text';
    const firstTable = isTextWidget ? undefined : payload.config.navigation.find(
      (module) => isWorkspaceTableModule(module) && module.tableKey === preset.tableKey,
    );
    const rows = firstTable ? payload.tableData[firstTable.tableKey] ?? [] : [];
    const columns = firstTable ? payload.tableColumns[firstTable.tableKey] ?? [] : [];
    const numericColumns = inferMeasureColumns(rows, columns);
    const defaultDimension = isTextWidget ? undefined : pickWidgetDimension(type, columns);
    const capability = getChartCapability(payload, type);
    const needsSecondDimension = type === 'stacked-bar' || type === 'heatmap';
    const rowCountPreset = preset.aggregation === 'count' && !preset.measure;
    const defaultMeasure = type === 'slicer' || isTextWidget || rowCountPreset ? undefined : numericColumns[0];
    return {
      id: `${type}-${idSuffix}`,
      type,
      title: WIDGET_NAME[type],
      subtitle: isTextWidget ? '经营分析说明' : firstTable?.name,
      textContent: isTextWidget ? '' : undefined,
      tableKey: firstTable?.tableKey,
      dimension: type === 'metric' || type === 'histogram' || isTextWidget ? undefined : defaultDimension,
      secondaryDimension: needsSecondDimension ? columns.find((column) => column !== defaultDimension) : undefined,
      timeGrain: type === 'line' && defaultDimension && isDateLikeColumn(defaultDimension) ? 'month' : undefined,
      measure: defaultMeasure,
      secondaryMeasure: type === 'scatter' ? numericColumns[1] : undefined,
      secondaryAggregation: type === 'scatter' ? 'sum' : undefined,
      histogramBins: type === 'histogram' ? capabilityDefault(capability, 'bins', 12) : undefined,
      aggregation: type === 'slicer' || isTextWidget ? 'count' : numericColumns[0] ? 'sum' : 'count',
      sortBy: 'metric',
      sortDirection: type === 'line' ? 'asc' : 'desc',
      topN: capabilityDefault(capability, 'topN', type === 'slicer' ? 8 : 12),
      valueFormat: type === 'metric' && !numericColumns[0] ? 'plain' : 'auto',
      decimalPlaces: numericColumns[0] ? 2 : 0,
      tableColumnLimit: 6,
      slicerDisplay: 'list',
      slicerMultiSelect: false,
      slicerSearchable: true,
      showLegend: capabilityDefault(capability, 'showLegend', true),
      showAxis: capabilityDefault(capability, 'showAxis', true),
      rankingMode: 'standard',
      xAxisTitle: '',
      yAxisTitle: '',
      legendTitle: '',
      colorPalette: 'default',
      barOrientation: capabilityDefault<'vertical' | 'horizontal'>(capability, 'orientation', 'vertical'),
      lineSmooth: true,
      areaFill: false,
      pieShape: capabilityDefault<'donut' | 'pie'>(capability, 'shape', 'donut'),
      crossFilter: !isTextWidget && capabilityBoolean(capability, 'supportsCrossFilter', false),
      drillDown: !isTextWidget && capabilityBoolean(capability, 'supportsDrillDown', false),
      globalFilterTarget: false,
      ...preset,
    };
  }

  function appendNewDashboardWidgets(nextWidgets: DashboardWidget[]) {
    setWidgets((current) => [...current, ...nextWidgets]);
    setLayout((current) => appendDashboardLayoutItems(
      current,
      nextWidgets.map((widget, index) => getDefaultLayoutForType(widget.type, widget.id, current.length + index)),
    ));
    setSelectedWidgetId(nextWidgets[0]?.id ?? '');
  }

  function addWidget(type: DashboardWidget['type'], preset: WidgetPreset = {}) {
    if (type !== 'text' && (!preset.tableKey || !payload?.tableColumns[preset.tableKey])) {
      Toast.warning('请先为组件选择数据源');
      return;
    }
    const nextWidget = createDashboardWidget(type, preset);
    appendNewDashboardWidgets([nextWidget]);
    Toast.success(`已添加${WIDGET_NAME[type]}`);
  }
  function canAddToDashboard() {
    if (activeDashboardKey && payload?.config.dashboards.some(d => d.key === activeDashboardKey)) return true;
    Toast.warning('请先在仪表盘页面新建或选择一个仪表盘，再加入组件');
    return false;
  }
  function addViewToDashboard(view: TableViewConfig, widgetType: 'table' | 'pivot', columnCount: number) {
    if (!canAddToDashboard()) return;
    const isPivot = widgetType === 'pivot';
    if (!isPivot && !columnCount) {
      Toast.warning('当前视图没有可用于仪表盘的字段');
      return;
    }
    const nextWidget = createDashboardWidget(widgetType, {
      title: isPivot ? view.name : `${view.name} 明细`,
      subtitle: `视图：${view.name}`,
      dataMode: 'view',
      viewKey: view.viewKey,
      tableKey: view.tableKey,
      topN: isPivot ? 1000 : 100,
      tableColumnLimit: Math.max(1, Math.min(20, columnCount)),
      aggregation: 'count',
      drillDown: true,
    }, `view-${view.viewKey}-${Date.now()}`);
    appendNewDashboardWidgets([nextWidget]);
    onOpenDashboard(view);
    Toast.success(`已把视图“${view.name}”加入当前仪表盘草稿，请保存改动`);
  }
  function addWidgetsFromRecommendations(recommendations: WidgetRecommendation[]): number {
    if (!recommendations.length) {
      Toast.warning('当前数据源暂无可用推荐组件');
      return 0;
    }
    const existingKeys = new Set(widgets.map((widget) => getRecommendationDuplicateKey(widget)));
    const selectedRecommendations = recommendations.filter((recommendation) => {
      const key = getRecommendationDuplicateKey({
        type: recommendation.type,
        title: recommendation.preset.title ?? recommendation.title,
        tableKey: recommendation.preset.tableKey,
        viewKey: recommendation.preset.viewKey,
        dataMode: recommendation.preset.dataMode,
      });
      return !existingKeys.has(key);
    });
    const duplicateCount = recommendations.length - selectedRecommendations.length;
    if (!selectedRecommendations.length) {
      Toast.info('这些推荐组件已经在当前仪表盘草稿里');
      return 0;
    }
    const timestamp = Date.now();
    const nextWidgets = selectedRecommendations.map((recommendation, index) => (
      createDashboardWidget(recommendation.type, recommendation.preset, `${timestamp}-${index}`)
    ));
    appendNewDashboardWidgets(nextWidgets);
    Toast.success(
      duplicateCount > 0
        ? `已添加 ${nextWidgets.length} 个推荐组件，跳过 ${duplicateCount} 个已存在组件，请保存改动`
        : `已添加 ${nextWidgets.length} 个推荐组件，请保存改动`,
    );
    return nextWidgets.length;
  }
  function addAnalysisWidget(widget: DashboardWidget) {
    if (!canAddToDashboard()) return;
    appendNewDashboardWidgets([widget]);
    onOpenDashboard();
    Toast.success('已加入仪表盘草稿，请保存改动');
  }
  function getWidgetLocalFilterCount(target: DashboardWidget): number {
    if (!Array.isArray(target.filters)) return 0;
    return target.filters.filter((filter) => filter.enabled !== false && filter.field).length;
  }
  function appendWidgetCopy(target: DashboardWidget, nextWidget: DashboardWidget) {
    setWidgets((current) => [...current, nextWidget]);
    setLayout((current) => appendCopiedDashboardWidgetLayout(
      current,
      target.id,
      getDefaultLayoutForType(target.type, nextWidget.id, current.length),
    ));
    setSelectedWidgetId(nextWidget.id);
  }

  // 键盘粘贴沿用剪贴板快照。工具栏复制按用户的筛选选择生成待重新验证的副本。
  function pasteWidget(snapshot: DashboardWidget) {
    appendWidgetCopy(snapshot, {
      ...snapshot,
      id: `${snapshot.type}-${Date.now()}-${Math.random().toString(16).slice(2)}`,
      title: `${snapshot.title} - 副本`,
    });
    Toast.success('已粘贴组件');
  }

  function commitDuplicateWidget(target: DashboardWidget, keepFilters: boolean) {
    const copy = invalidateWidgetAnalysisReceipt({
      ...target,
      id: `${target.type}-${Date.now()}`,
      title: `${target.title} - 副本`,
      filters: keepFilters ? target.filters : [],
    }, '组件副本需要在新资产上重新验证分析口径');
    appendWidgetCopy(target, copy);
    setWidgetDuplicateDialog(null);
    Toast.success(keepFilters ? '已复制组件' : '已复制组件并清空局部筛选');
  }
  function duplicateWidget(target: DashboardWidget) {
    const filterCount = getWidgetLocalFilterCount(target);
    if (filterCount > 0) {
      setWidgetDuplicateDialog({ widget: target, filterCount });
      return;
    }
    commitDuplicateWidget(target, true);
  }
  function updateWidget(nextWidget: DashboardWidget) {
    setWidgets((current) => current.map((widget) => {
      if (widget.id !== nextWidget.id) return widget;
      if (!widget.analysisDefinition || getWidgetSemanticKey(widget) === getWidgetSemanticKey(nextWidget)) return nextWidget;
      return invalidateWidgetAnalysisReceipt({
        ...nextWidget,
        analysisDefinition: widget.analysisDefinition,
        analysisDefinitionDigest: widget.analysisDefinitionDigest,
        analysisReceiptKey: widget.analysisReceiptKey,
        analysisSemanticKey: widget.analysisSemanticKey || getWidgetSemanticKey(widget),
      });
    }));
  }
  function removeWidget(target: DashboardWidget) {
    setWidgetDeleteDialog({ widget: target });
  }
  function confirmRemoveWidget() {
    const target = widgetDeleteDialog?.widget;
    if (!target) return;
    setWidgets((current) => current.filter((widget) => widget.id !== target.id));
    setSelectedWidgetId((current) => current === target.id
      ? widgets.find((widget) => widget.id !== target.id)?.id ?? '' : current);
    setLayout((current) => current.filter((item) => item.i !== target.id));
    setWidgetDeleteDialog(null);
    Toast.success('已删除组件');
  }

  const deleting = widgetDeleteDialog?.widget;
  const sourceName = deleting && payload && deleting.dataMode !== 'relationship'
    ? getWidgetView(payload, deleting)?.name ?? findTableModule(payload, deleting.tableKey)?.name
      ?? deleting.subtitle ?? deleting.tableKey ?? ''
    : deleting?.subtitle ?? '';

  return {
    createDashboardWidget, addViewToDashboard, addAnalysisWidget,
    editorActions: { addWidget, addWidgetsFromRecommendations, duplicateWidget, pasteWidget, updateWidget, removeWidget },
    widgetDelete: {
      state: widgetDeleteDialog, sourceName, onClose: () => setWidgetDeleteDialog(null), onConfirm: confirmRemoveWidget,
    },
    widgetDuplicate: {
      state: widgetDuplicateDialog, onClose: () => setWidgetDuplicateDialog(null),
      onDuplicate: ({ keepFilters }: { keepFilters: boolean }) => {
        if (widgetDuplicateDialog) commitDuplicateWidget(widgetDuplicateDialog.widget, keepFilters);
      },
    },
  };
}

export type DashboardWidgetEditorActions = ReturnType<typeof useDashboardWidgetActions>['editorActions'];
