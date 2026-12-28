import { useStudio } from './InterfaceMode';
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type Dispatch, type SetStateAction } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import {
  IconApps,
  IconBarChartVStroked,
  IconHistogram,
  IconPlus,
  IconSetting,
  IconUpload,
} from '@douyinfe/semi-icons';
import { GridLayout, type EventCallback, type Layout } from 'react-grid-layout';
import { noCompactor, transformStrategy } from 'react-grid-layout/core';
import { WidgetCard } from './DashboardWidgetCard';
import { dashboardDataRevision } from './dashboardMetricValue';
import { useDashboardSources } from './dashboardSourceVersions';
import { DashboardLayoutSelectionToolbar } from './DashboardLayoutSelectionToolbar';
import {
  DashboardCanvasHeader,
  DashboardCanvasStatusBar,
  DashboardEditorToolbar,
  DashboardGlobalFilterStrip,
} from './DashboardEditorChrome';
import { InspectorPanel, type InspectorTab } from './DashboardInspectorPanel';
import { ExportOperationFeedback } from './OperationFeedback';
import { useViewportFloor } from './viewportFloor';
import { getPayloadRequestScope } from './workspaceClient';

const LazyDashboardDrilldownPanel = lazy(async () => {
  const module = await import('./DashboardDrilldownPanel');
  return { default: module.DashboardDrilldownPanel };
});
import {
  buildWidgetRecommendations,
  type WidgetRecommendation,
} from './dashboardRecommendations';
import { dashboardTableName, getAggregationLabel, getDashboardWidgetSourceSummary } from './dashboardModel';
import { WIDGET_ICON } from './dashboardWidgetPresentation';
import { INSPECTOR_WIDTH_MAX, INSPECTOR_WIDTH_MIN, useDashboardCanvasLifecycle } from './useDashboardCanvasLifecycle';
import { useDashboardEditorController } from './useDashboardEditorController';
import { useDashboardLayoutSelection } from './useDashboardLayoutSelection';
import { useDashboardWidgetShortcuts } from './useDashboardWidgetShortcuts';
import type { DashboardWidgetEditorActions } from './useDashboardWidgetActions';
import { resizeHorizontalPanelWithKeyboard, useHorizontalPanelResize } from './useHorizontalPanelResize';
import { isWorkspaceTableModule, type PanelKind } from './workspaceNavigation';
import { DASHBOARD_GRID_COLUMNS, type DashboardCanvasWidthMode } from './dashboardLayout';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardPageConfig,
  DashboardWidget,
  NavigationModule,
  TableQueryResult,
  TableViewConfig,
} from './types';

const DRAG_THRESHOLD = 4;

function sameGridCell(a: Layout[number], b?: Layout[number]) {
  return b && a.i === b.i && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;
}

export function DashboardEditor({
  payload,
  widgets,
  selectedWidgetId,
  setSelectedWidgetId,
  agentHighlightedWidgetId,
  editMode,
  readOnly = false,
  setEditMode,
  canvasWidthMode,
  setCanvasWidthMode,
  activeDashboardKey,
  activeDashboard,
  initialRecommendationTableKey,
  themeRevision,
  filters,
  setFilters,
  layout,
  setLayout,
  addWidget,
  addWidgetsFromRecommendations,
  onCreateBusinessDashboard,
  businessDashboardBusy,
  duplicateWidget,
  updateWidget,
  pasteWidget,
  removeWidget,
  saveDashboard,
  dashboardDirty,
  refreshingDashboard,
  refreshRevision,
  refreshDashboard,
  onSaveDrilldownView,
  openPanel,
  onOpenView,
  onVersionRestored,
}: DashboardWidgetEditorActions & {
  payload: DashboardDataPayload;
  widgets: DashboardWidget[];
  selectedWidgetId: string;
  setSelectedWidgetId: (id: string) => void;
  agentHighlightedWidgetId: string;
  editMode: boolean;
  readOnly?: boolean;
  setEditMode: (value: boolean) => void;
  canvasWidthMode: DashboardCanvasWidthMode;
  setCanvasWidthMode: (mode: DashboardCanvasWidthMode) => void;
  activeDashboardKey: string;
  activeDashboard?: DashboardPageConfig;
  initialRecommendationTableKey: string;
  themeRevision: number;
  filters: DashboardFilterRule[];
  setFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
  layout: Layout;
  setLayout: Dispatch<SetStateAction<Layout>>;
  onCreateBusinessDashboard: (tableKey: string) => void;
  businessDashboardBusy: boolean;
  saveDashboard: () => void;
  dashboardDirty: boolean;
  refreshingDashboard: boolean;
  refreshRevision: number;
  refreshDashboard: () => void;
  onSaveDrilldownView: (module: NavigationModule, config: Record<string, unknown>, name: string) => void;
  openPanel: (kind: Exclude<PanelKind, null>) => void;
  onOpenView: (view: TableViewConfig) => void;
  onVersionRestored: (payload: DashboardDataPayload) => void;
}) {
  const viewport = useViewportFloor();
  const studio = useStudio();
  const effectiveEditMode = editMode && !readOnly;
  const setEffectiveEditMode = useCallback((value: boolean) => setEditMode(readOnly ? false : value), [readOnly, setEditMode]);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>(studio && effectiveEditMode && selectedWidgetId ? 'properties' : 'components');
  const selectedWidget = widgets.find((widget) => widget.id === selectedWidgetId);
  // Requerying a stale preview must not discard unsaved dashboard edits.
  const [retry, setRetry] = useState(0);
  const refreshQueries = useCallback(() => setRetry(n => n + 1), []);
  const sourceGuard = useDashboardSources(refreshQueries);
  const selectedConflict = sourceGuard.blocked.has(selectedWidgetId);
  const dataRevision = useMemo(() => JSON.stringify([activeDashboardKey, dashboardDataRevision(payload, refreshRevision), retry]),
    [activeDashboardKey, payload, refreshRevision, retry]);
  const previewKey = JSON.stringify([dataRevision, selectedWidget, filters]);
  const [preview, setPreview] = useState<{ key: string; result?: TableQueryResult | null }>();
  const reportPreview = useCallback((result?: TableQueryResult | null) => {
    setPreview({ key: previewKey, result });
  }, [previewKey]);
  const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
  const tableModuleSignature = tableModules.map((module) => `${module.tableKey}:${module.name}`).join('|');
  const widgetSourceKeys = [...new Set(widgets.flatMap((widget) => getDashboardWidgetSourceSummary(payload, widget).tableKeys)
    .filter((key) => Boolean(payload.tableColumns[key] || payload.config.referenceSources?.some((source) => source.tableKey === key && source.exists))))];
  const dashboardSourceName = widgetSourceKeys.length === 1 ? dashboardTableName(payload, widgetSourceKeys[0]) : '';
  const [starterTableKey, setStarterTableKey] = useState(initialRecommendationTableKey);
  useEffect(() => {
    setStarterTableKey((current) => {
      if (initialRecommendationTableKey && tableModules.some((module) => module.tableKey === initialRecommendationTableKey)) {
        return initialRecommendationTableKey;
      }
      if (current && tableModules.some((module) => module.tableKey === current)) return current;
      return tableModules[0]?.tableKey ?? '';
    });
  }, [initialRecommendationTableKey, tableModuleSignature]);
  const {
    exportSummary: selectedSourceSummary, exportFilteredCount, exportRequest: dashboardExportRequest, exportFilteredRows,
    dropActive, zoom, setZoom, effectiveLayout, autoSizeLayout, autoArrangeLayout, onLayoutCommit: commitGridLayout, retryCount, hasColumns,
    onCanvasDragOver, onCanvasDragLeave, onCanvasDrop,
    drilldown, setDrilldown, openWidgetDrilldown, setFieldFilter, clearFieldFilter, applyChartCrossFilter,
  } = useDashboardEditorController({
    payload, dataRevision, widgets, exportWidget: selectedWidget, filters, setFilters, layout, setLayout, editMode: effectiveEditMode,
    cardPreview: preview?.key === previewKey ? preview.result : undefined, refreshQueries, selectedConflict,
    setEditMode: setEffectiveEditMode, addWidget,
  });
  const drillConflict = !!drilldown && sourceGuard.blocked.has(drilldown.widget.id);
  useEffect(() => { if (drillConflict) setDrilldown(null); }, [drillConflict, setDrilldown]);
  const gridPositionStrategy = useMemo(
    () => ({
      ...transformStrategy,
      // Keep RGL's parent-relative drag calculation. createScaledStrategy uses
      // viewport coordinates here, so an offset canvas jumps before click fires.
      scale: viewport.scale * (zoom / 100),
    }),
    [viewport.scale, zoom],
  );
  const { gridStageRef, gridWidth, inspectorCollapsed, inspectorWidth, setInspectorCollapsed, setInspectorWidth } = useDashboardCanvasLifecycle({
    activeDashboardKey, editMode: effectiveEditMode, selectedWidgetId,
  });
  const beginInspectorResize = useHorizontalPanelResize({
    width: inspectorWidth,
    setWidth: setInspectorWidth,
    minWidth: INSPECTOR_WIDTH_MIN,
    maxWidth: INSPECTOR_WIDTH_MAX,
    direction: 'left',
    disabled: inspectorCollapsed,
  });
  useDashboardWidgetShortcuts({
    editMode: effectiveEditMode,
    widgets,
    selectedWidgetId,
    setSelectedWidgetId,
    pasteWidget,
    removeWidget,
  });
  const {
    selectedWidgetIds,
    selectionCount,
    isWidgetSelected,
    selectWidget: selectLayoutWidget,
    clearSelection: clearLayoutSelection,
    selectAllWidgets,
    alignSelection,
    announcement: layoutAnnouncement,
  } = useDashboardLayoutSelection({
    activeDashboardKey,
    editMode: effectiveEditMode,
    widgets,
    layout: effectiveLayout,
    selectedWidgetId,
    setSelectedWidgetId,
    setLayout,
  });
  const effectiveLayoutByWidgetId = useMemo(
    () => new Map(effectiveLayout.map((item) => [String(item.i), item])),
    [effectiveLayout],
  );
  const [gridRevision, setGridRevision] = useState(0);
  const dragOrigin = useRef<{ x: number; y: number } | null>(null);
  const onLayoutCommit: EventCallback = (next, start, end, _, event) => {
    // At a grid edge RGL clips outward deltas, then counts the full return trip as a move.
    const origin = dragOrigin.current;
    dragOrigin.current = null;
    const point = event instanceof MouseEvent ? event
      : typeof TouchEvent !== 'undefined' && event instanceof TouchEvent ? event.changedTouches[0] : null;
    const returned = origin && point && Math.hypot(point.clientX - origin.x, point.clientY - origin.y) < DRAG_THRESHOLD;
    if (!returned && (!start || !end || !sameGridCell(start, end))) return commitGridLayout(next);
    // RGL keeps displaced neighbours even when the dragged card returns to its original cell.
    if (next.some(item => !sameGridCell(item, effectiveLayoutByWidgetId.get(item.i)))) {
      setGridRevision(value => value + 1);
    }
  };
  const catalogEntry = payload.config.dashboards.find(page => page.key === activeDashboardKey);
  const stale = activeDashboard?.templateRevision && activeDashboard.templateRevision !== catalogEntry?.templateRevision;
  const heading = (activeDashboard?.name ?? '仪表盘') + (stale ? catalogEntry ? ' · 已有更新' : ' · 原看板已删除' : '');
  const starterSource = tableModules.find((module) => module.tableKey === starterTableKey);
  const showStarterRecommendations = !widgets.length && !readOnly;
  const emptyCanvasRecommendations = useMemo(
    () => showStarterRecommendations ? buildWidgetRecommendations(
      payload,
      starterTableKey,
      starterSource?.name ?? starterTableKey,
      4,
    ) : [],
    [payload, showStarterRecommendations, starterSource?.name, starterTableKey],
  );
  const canvasClassName = [
    'canvas-frame',
    `canvas-width-${canvasWidthMode}`,
    effectiveEditMode ? 'edit-mode' : '',
    !effectiveEditMode ? 'preview-mode' : '',
    dropActive ? 'drop-active' : '',
  ].filter(Boolean).join(' ');
  const editorContentClassName = [
    'editor-content',
    !effectiveEditMode ? 'preview-content' : '',
    effectiveEditMode && inspectorCollapsed ? 'inspector-collapsed' : '',
  ].filter(Boolean).join(' ');
  const editorContentStyle = {
    '--inspector-panel-width': `clamp(240px, calc(100% - 344px), ${inspectorWidth}px)`,
  } as CSSProperties;
  function addStarterRecommendations(recommendations: WidgetRecommendation[]) {
    const addedCount = addWidgetsFromRecommendations(recommendations.slice(0, 4));
    if (!addedCount) return;
    setEffectiveEditMode(true);
    setInspectorTab('properties');
  }
  const countReason = !hasColumns ? '没有可导出的字段' : retryCount ? undefined
    : exportFilteredCount === undefined ? '正在核对明细行数'
    : !exportFilteredCount ? '当前条件没有匹配明细' : undefined;
  return (
    <section className="workspace-editor">
      <DashboardEditorToolbar
        dashboardName={heading}
        editMode={effectiveEditMode}
        readOnly={readOnly}
        canvasWidthMode={canvasWidthMode}
        activeDashboardKey={activeDashboardKey}
        dashboardDirty={dashboardDirty}
        refreshingDashboard={refreshingDashboard}
        exportingDashboard={dashboardExportRequest.active}
        exportActionLabel={retryCount && selectedSourceSummary.exportTableKey
          ? '未取得行数，重试核对“' + selectedSourceSummary.exportName + '”' : selectedSourceSummary.exportActionLabel}
        exportUnavailableReason={selectedConflict ? '同源数据版本不一致，请重新核对看板' : selectedSourceSummary.exportUnavailableReason ?? countReason}
        onChangeCanvasWidthMode={setCanvasWidthMode}
        onOpenFilter={() => openPanel('filter')}
        onRefresh={refreshDashboard}
        onExport={() => void exportFilteredRows()}
        onChangeEditMode={setEffectiveEditMode}
        onVersionRestored={onVersionRestored}
        requestScope={getPayloadRequestScope(payload)}
        onSave={saveDashboard}
      />
      <DashboardCanvasHeader
        dashboardName={heading}
        editMode={effectiveEditMode}
        dashboardDirty={dashboardDirty}
        widgetCount={widgets.length}
        sourceCount={widgetSourceKeys.length}
        sourceName={dashboardSourceName}
        createdBy={activeDashboard?.createdBy}
      />
      <div className="dashboard-operation-feedback">
        <ExportOperationFeedback request={dashboardExportRequest} onRetry={() => void exportFilteredRows()} />
      </div>
      <div className={editorContentClassName} style={editorContentStyle}>
        <div className="canvas-column">
          <div
            className={canvasClassName}
            role="region"
            aria-labelledby="dashboard-canvas-heading"
            onDragOver={onCanvasDragOver}
            onDragLeave={onCanvasDragLeave}
            onDrop={onCanvasDrop}
          >
            <h2 id="dashboard-canvas-heading" className="bi-visually-hidden">仪表盘画布</h2>
            <div className="bi-visually-hidden" role="status" aria-live="polite" aria-atomic="true">{layoutAnnouncement}</div>
            <DashboardGlobalFilterStrip
              payload={payload}
              widgets={widgets}
              filters={filters}
              setFilters={setFilters}
              editMode={effectiveEditMode}
              zoom={zoom}
              setZoom={setZoom}
              onOpenFilter={() => openPanel('filter')}
            />
            {effectiveEditMode && (
              <DashboardLayoutSelectionToolbar
                navigator={studio && widgets.length > 0 && <select className="su-jump" aria-label="定位画布组件" value="" onChange={event => {
                  const index = widgets.findIndex(widget => widget.id === event.target.value);
                  if (index < 0) return;
                  selectLayoutWidget(widgets[index], { additive: false, source: 'pointer' });
                  setInspectorTab('properties');
                  setInspectorCollapsed(false);
                  gridStageRef.current?.querySelectorAll('.layout-widget-shell')[index]?.scrollIntoView({ block: 'nearest' });
                }}>
                  <option value="" disabled>定位组件 · {widgets.length}</option>
                  {widgets.map((widget, i) => <option key={widget.id} value={widget.id}>{i + 1} · {widget.title}</option>)}
                </select>}
                selectedCount={selectionCount}
                primaryTitle={selectedWidget?.title}
                onAlign={alignSelection}
                onSelectAll={selectAllWidgets}
                onClearMultiSelection={clearLayoutSelection}
                onAutoSize={autoSizeLayout}
                onAutoArrange={autoArrangeLayout}
              />
            )}
            <div className="dashboard-grid-stage" ref={gridStageRef} onPointerDownCapture={event => {
              if (event.isPrimary) dragOrigin.current = event.target instanceof Element && event.target.closest('.widget-card')
                ? { x: event.clientX, y: event.clientY } : null;
            }}>
              {widgets.length ? (
                <GridLayout
                  key={gridRevision}
                  className="dashboard-grid"
                  width={gridWidth}
                  layout={effectiveLayout}
                  autoSize
                  compactor={noCompactor}
                  gridConfig={{ cols: DASHBOARD_GRID_COLUMNS, rowHeight: 36, margin: [12, 12], containerPadding: [0, 0], maxRows: Infinity }}
                  dragConfig={{ enabled: effectiveEditMode, bounded: true, handle: '.widget-card', cancel: '.semi-button, button, input, textarea, select', threshold: DRAG_THRESHOLD }}
                  resizeConfig={{ enabled: effectiveEditMode, handles: ['se'] }}
                  positionStrategy={gridPositionStrategy}
                  style={{ transform: `scale(${zoom / 100})`, transformOrigin: 'top left' }}
                  onDragStop={onLayoutCommit}
                  onResizeStop={onLayoutCommit}
                >
                  {widgets.map((widget) => {
                    const agentHighlighted = widget.id === agentHighlightedWidgetId;
                    const widgetLayout = effectiveLayoutByWidgetId.get(widget.id);
                    return (
                      <div
                        key={widget.id}
                        className={`layout-widget-shell${agentHighlighted ? ' agent-highlighted-widget' : ''}`}
                        data-widget-id={widget.id}
                        data-layout-x={widgetLayout?.x}
                        data-layout-y={widgetLayout?.y}
                        data-layout-w={widgetLayout?.w}
                        data-layout-h={widgetLayout?.h}
                      >
                        {agentHighlighted && <span className="agent-widget-badge">AI 新增</span>}
                        <WidgetCard
                          key={dataRevision}
                          widget={widget}
                          sourceGuard={sourceGuard}
                          onPreview={widget.id === selectedWidgetId ? reportPreview : undefined}
                          payload={payload}
                          themeRevision={themeRevision}
                          selected={effectiveEditMode && isWidgetSelected(widget.id)}
                          editMode={effectiveEditMode}
                          filters={filters}
                          onSelect={(target, intent) => {
                            if (!effectiveEditMode) return;
                            selectLayoutWidget(target, intent);
                            setInspectorTab('properties');
                            setInspectorCollapsed(false);
                          }}
                          onDuplicate={duplicateWidget}
                          onRemove={removeWidget}
                          onCrossFilter={applyChartCrossFilter}
                          onSetFieldFilter={setFieldFilter}
                          onClearFilter={clearFieldFilter}
                          onDrillDown={openWidgetDrilldown}
                          onOpenView={onOpenView}
                        />
                      </div>
                    );
                  })}
                </GridLayout>
              ) : (
                <div className="canvas-empty-state">
                  <IconHistogram />
                  <strong>空白仪表盘</strong>
                  <span>
                    从推荐组件中选择数据源并生成图表，再按需要调整字段、筛选和样式。
                  </span>
                  {!readOnly && <label className="canvas-empty-source-picker">
                    <span>组件数据源</span>
                    <Select
                      value={starterTableKey}
                      optionList={tableModules.map((module) => ({ label: module.name, value: module.tableKey }))}
                      className="ui-control-full-width"
                      placeholder="选择数据源"
                      onChange={(value) => setStarterTableKey(String(value))}
                    />
                  </label>}
                  {!readOnly && emptyCanvasRecommendations.length > 0 && (
                    <div className="canvas-empty-recommendations">
                      <small>推荐预览 · {starterSource?.name ?? starterTableKey}</small>
                      {emptyCanvasRecommendations.map((recommendation) => (
                        <button
                          key={recommendation.id}
                          type="button"
                          onClick={() => addStarterRecommendations([recommendation])}
                        >
                          <span>{WIDGET_ICON[recommendation.type]}</span>
                          <strong>{recommendation.title}</strong>
                          <em>{recommendation.reason}</em>
                          <small>
                            {[
                              recommendation.evidence.dimension ? `维度：${recommendation.evidence.dimension}` : '',
                              recommendation.evidence.measure ? `指标：${recommendation.evidence.measure}` : '指标：记录数',
                              `聚合：${recommendation.evidence.aggregation ? getAggregationLabel(recommendation.evidence.aggregation) : '不聚合'}`,
                              `置信度：${recommendation.evidence.confidence === 'high' ? '高' : '中'}`,
                            ].filter(Boolean).join(' · ')}
                          </small>
                        </button>
                      ))}
                    </div>
                  )}
                  {!readOnly && <div className="canvas-empty-actions">
                    {emptyCanvasRecommendations.length > 0 && (
                      <Button
                        icon={<IconPlus />}
                        theme="solid"
                        onClick={() => addStarterRecommendations(emptyCanvasRecommendations)}
                      >
                        一键生成基础看板
                      </Button>
                    )}
                    <Button
                      icon={<IconApps />}
                      onClick={() => {
                        setEffectiveEditMode(true);
                        setInspectorTab('components');
                      }}
                    >
                      查看推荐组件
                    </Button>
                    <Button
                      icon={<IconSetting />}
                      onClick={() => {
                        setEffectiveEditMode(true);
                        setInspectorTab('data');
                      }}
                    >
                      数据设置
                    </Button>
                    <Button icon={<IconUpload />} onClick={() => openPanel('tableImport')}>导入数据源</Button>
                  </div>}
                  {!readOnly && <div className="canvas-empty-quick-add">
                    <button
                      type="button"
                      onClick={() => {
                        addWidget('metric');
                        setInspectorTab('properties');
                      }}
                    >
                      <IconHistogram />
                      <span>指标卡</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        addWidget('bar');
                        setInspectorTab('properties');
                      }}
                    >
                      <IconBarChartVStroked />
                      <span>柱状图</span>
                    </button>
                  </div>}
                </div>
              )}
            </div>
            <DashboardCanvasStatusBar
              editMode={effectiveEditMode}
              widgetCount={widgets.length}
              selectedWidgetTitle={effectiveEditMode ? selectedWidget?.title : undefined}
              selectedSourceName={effectiveEditMode
                ? selectedWidget ? selectedSourceSummary.label : undefined
                : undefined}
              filteredRowCount={effectiveEditMode && selectedSourceSummary.exportTableKey ? exportFilteredCount : undefined}
            />
          </div>
        </div>
        {effectiveEditMode && (
          <button
            type="button"
            className="panel-edge-toggle inspector-panel-toggle"
            aria-label={inspectorCollapsed ? '展开右侧属性栏' : '收起右侧属性栏'}
            title={inspectorCollapsed ? '展开右侧属性栏' : '收起右侧属性栏'}
            onClick={() => setInspectorCollapsed((value) => !value)}
          >
            <span className="panel-toggle-glyph" aria-hidden="true" />
          </button>
        )}
        {effectiveEditMode && !inspectorCollapsed && (
          <div
            className="panel-resize-handle inspector-resize-handle"
            role="separator"
            aria-label="调整右侧属性栏宽度"
            aria-orientation="vertical"
            aria-valuemin={INSPECTOR_WIDTH_MIN}
            aria-valuemax={INSPECTOR_WIDTH_MAX}
            aria-valuenow={inspectorWidth}
            tabIndex={0}
            title="拖拽或使用左右方向键调整右侧属性栏宽度"
            onMouseDown={beginInspectorResize}
            onKeyDown={(event) => resizeHorizontalPanelWithKeyboard(event, {
              setWidth: setInspectorWidth,
              minWidth: INSPECTOR_WIDTH_MIN,
              maxWidth: INSPECTOR_WIDTH_MAX,
              direction: 'left',
            })}
          />
        )}
        {effectiveEditMode && !inspectorCollapsed && (
          <InspectorPanel
            tab={inspectorTab}
            setTab={setInspectorTab}
            payload={payload}
            filters={filters}
            tableModules={tableModules}
            tableModuleSignature={tableModuleSignature}
            widgets={widgets}
            selectedWidget={selectedWidget}
            selectedSourceSummary={selectedSourceSummary}
            selectedWidgetIds={selectedWidgetIds}
            selectWidget={(id, additive) => {
              const target = widgets.find((widget) => widget.id === id);
              if (target) selectLayoutWidget(target, { additive: Boolean(additive), source: 'pointer' });
            }}
            initialRecommendationTableKey={initialRecommendationTableKey}
            addWidget={addWidget}
            addWidgetsFromRecommendations={addWidgetsFromRecommendations}
            onCreateBusinessDashboard={onCreateBusinessDashboard}
            onAutoArrangeLayout={autoArrangeLayout}
            businessDashboardBusy={businessDashboardBusy}
            updateWidget={updateWidget}
            saveDashboard={saveDashboard}
            dashboardDirty={dashboardDirty}
            openPanel={openPanel}
            onOpenView={onOpenView}
          />
        )}
      </div>
      {drilldown && !drillConflict && (
        <Suspense fallback={null}>
          <LazyDashboardDrilldownPanel
            drilldown={drilldown}
            dataRevision={dataRevision}
            payload={payload}
            filters={filters}
            onClose={() => setDrilldown(null)}
            onRefreshSource={refreshQueries}
            onSaveDrilldownView={onSaveDrilldownView}
            readOnly={readOnly}
          />
        </Suspense>
      )}
    </section>
  );
}
