import { lazy, Suspense } from 'react';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  IconBranch,
  IconDeleteStroked,
  IconDownload,
  IconEdit,
  IconEyeOpened,
  IconFilter,
  IconFullScreenStroked,
  IconMoreStroked,
  IconRefresh,
  IconSaveStroked,
  IconShrinkScreenStroked,
} from '@douyinfe/semi-icons';
import { DASHBOARD_GRID_COLUMNS, type DashboardCanvasWidthMode } from './dashboardLayout';
import type { WorkspaceRequestScope } from './workspaceClient';
import { AssetOriginBadge } from './AssetOriginBadge';
import { DisclosureMenu } from './DisclosureMenu';
import { formatFilterRuleValue } from './dashboardFilterPresentation';
import { formatCompactNumber } from './dashboardModel';
import { getDashboardFilterImpactedWidgets } from './dashboardWidgetModel';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardWidget,
} from './types';

const LazyDashboardVersionHistory = lazy(() => import('./DashboardVersionHistory'));

function ToolbarActionButton({
  label,
  ariaLabel = label,
  title = label,
  icon,
  className = 'toolbar-action-button',
  disabled,
  onClick,
}: {
  label: string;
  ariaLabel?: string;
  title?: string;
  icon: ReactNode;
  className?: string;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button type="button" className={className} aria-label={ariaLabel} title={title} disabled={disabled} onClick={onClick}>
      {icon}
      <span>{label}</span>
    </button>
  );
}

export function DashboardEditorToolbar({
  dashboardName,
  editMode,
  readOnly,
  canvasWidthMode,
  activeDashboardKey,
  dashboardDirty,
  refreshingDashboard,
  exportingDashboard,
  exportActionLabel,
  exportUnavailableReason,
  onChangeCanvasWidthMode,
  onOpenFilter,
  onRefresh,
  onExport,
  onChangeEditMode,
  onVersionRestored,
  requestScope,
  onSave,
}: {
  dashboardName: string;
  editMode: boolean;
  readOnly?: boolean;
  canvasWidthMode: DashboardCanvasWidthMode;
  activeDashboardKey: string;
  dashboardDirty: boolean;
  refreshingDashboard: boolean;
  exportingDashboard: boolean;
  exportActionLabel: string;
  exportUnavailableReason?: string;
  onChangeCanvasWidthMode: (mode: DashboardCanvasWidthMode) => void;
  onOpenFilter: () => void;
  onRefresh: () => void;
  onExport: () => void;
  onChangeEditMode: (value: boolean) => void;
  onVersionRestored: (payload: DashboardDataPayload) => void;
  requestScope?: WorkspaceRequestScope;
  onSave: () => void;
}) {
  const effectiveEditMode = editMode && !readOnly;
  const exportLabel = exportUnavailableReason ? `${exportActionLabel}，${exportUnavailableReason}` : exportActionLabel;
  return (
    <div className="workspace-toolbar">
      <div className="toolbar-title">
        <span>仪表盘</span>
        <h1>{dashboardName}</h1>
      </div>
      <div className="toolbar-actions">
        {effectiveEditMode && (
          <ToolbarActionButton label="筛选器" icon={<IconFilter />} onClick={onOpenFilter} />
        )}
        {!readOnly && (
          <ToolbarActionButton
            label={effectiveEditMode ? '预览' : '编辑'}
            icon={effectiveEditMode ? <IconEyeOpened /> : <IconEdit />}
            onClick={() => onChangeEditMode(!effectiveEditMode)}
          />
        )}
        {!readOnly && (
          <Suspense fallback={null}>
            <LazyDashboardVersionHistory
              key={JSON.stringify([requestScope?.userWorkspaceKey, requestScope?.workspaceKey, activeDashboardKey])}
              dashboardKey={activeDashboardKey}
              requestScope={requestScope}
              dashboardDirty={dashboardDirty}
              onRestored={onVersionRestored}
            />
          </Suspense>
        )}
        <DisclosureMenu
          className="topbar-more-menu workspace-more-menu dashboard-toolbar-more-menu"
          label="打开仪表盘更多操作"
          title="仪表盘更多操作"
          summary={<><IconMoreStroked /><span>更多</span></>}
        >
          {effectiveEditMode && (
            <button
              type="button"
              aria-label={canvasWidthMode === 'stretch' ? '切换为居中布局' : '切换为宽屏布局'}
              onClick={() => onChangeCanvasWidthMode(canvasWidthMode === 'stretch' ? 'center' : 'stretch')}
            >
              {canvasWidthMode === 'stretch' ? <IconShrinkScreenStroked /> : <IconFullScreenStroked />}
              <span>{canvasWidthMode === 'stretch' ? '切换为居中布局' : '切换为宽屏布局'}</span>
            </button>
          )}
          <button type="button" aria-label="刷新仪表盘数据" aria-busy={refreshingDashboard} disabled={refreshingDashboard} onClick={onRefresh}>
            <IconRefresh />
            <span>刷新数据</span>
          </button>
          <button
            type="button"
            aria-label={exportLabel}
            aria-busy={exportingDashboard}
            title={exportLabel}
            disabled={exportingDashboard || Boolean(exportUnavailableReason)}
            onClick={onExport}
          >
            <IconDownload />
            <span>{exportLabel}</span>
          </button>
        </DisclosureMenu>
        {effectiveEditMode && (
          <ToolbarActionButton
            className={dashboardDirty ? 'toolbar-action-button primary dirty' : 'toolbar-action-button saved'}
            label={dashboardDirty ? '保存改动' : '已保存'}
            ariaLabel={dashboardDirty ? '保存改动' : '当前已保存'}
            title={dashboardDirty ? '保存当前改动' : '当前已保存'}
            icon={<IconSaveStroked />}
            disabled={!dashboardDirty}
            onClick={onSave}
          />
        )}
      </div>
    </div>
  );
}

export function DashboardCanvasHeader({
  dashboardName,
  editMode,
  dashboardDirty,
  widgetCount,
  sourceName,
  sourceCount,
  createdBy,
}: {
  dashboardName: string;
  editMode: boolean;
  dashboardDirty: boolean;
  widgetCount: number;
  sourceName?: string;
  sourceCount?: number;
  createdBy?: string;
}) {
  const resolvedSourceCount = sourceCount ?? (sourceName ? 1 : 0);
  const sourceDescription = resolvedSourceCount === 0
    ? '尚无读取数据的组件'
    : resolvedSourceCount === 1 && sourceName
      ? `单数据源：${sourceName}`
      : `${resolvedSourceCount} 张数据表参与当前看板`;
  return (
    <WorkspaceContextStrip
      className="dashboard-context-strip"
      ariaLabel={`${dashboardName}摘要`}
      summary={[
        { label: '组件', value: widgetCount },
        { label: '数据源', value: resolvedSourceCount },
        { label: '网格', value: `${DASHBOARD_GRID_COLUMNS} 列` },
        { label: '模式', value: editMode ? '编辑' : '预览' },
      ]}
    >
      <span className={dashboardDirty ? 'save-state-pill dirty' : 'save-state-pill'}>{dashboardDirty ? '未保存' : '已保存'}</span>
      <AssetOriginBadge createdBy={createdBy} />
      <span className="workspace-context-description">{sourceDescription}</span>
    </WorkspaceContextStrip>
  );
}

export function DashboardCanvasStatusBar({
  editMode,
  widgetCount,
  selectedWidgetTitle,
  selectedSourceName,
  filteredRowCount,
}: {
  editMode: boolean;
  widgetCount: number;
  selectedWidgetTitle?: string;
  selectedSourceName?: string;
  filteredRowCount?: number;
}) {
  return (
    <div className="canvas-statusbar">
      <span>{editMode ? '编辑模式' : '预览模式'}</span>
      <span>{widgetCount} 个组件</span>
      {editMode && <span>{selectedWidgetTitle ? `选中组件：${selectedWidgetTitle}` : '未选择组件'}</span>}
      {selectedSourceName && <span>{selectedSourceName === '不读取数据源' ? selectedSourceName : `数据源：${selectedSourceName}`}</span>}
      {typeof filteredRowCount === 'number' && <span>当前数据：{formatCompactNumber(filteredRowCount)} 行</span>}
      {editMode && <span>{DASHBOARD_GRID_COLUMNS} 列网格</span>}
    </div>
  );
}

function dashboardFilterLabel(filter: DashboardFilterRule, sourceName = '') {
  const operatorLabel = FILTER_OPERATOR_OPTIONS.find((item) => item.value === filter.operator)?.label ?? filter.operator;
  return `${sourceName ? `${sourceName} · ` : ''}${filter.field} ${operatorLabel} ${formatFilterRuleValue(filter)}`;
}

function DashboardFilterTag({
  filter,
  warning = false,
  sourceName,
  editMode,
  onOpen,
  onRemove,
}: {
  filter: DashboardFilterRule;
  warning?: boolean;
  sourceName?: string;
  editMode: boolean;
  onOpen: () => void;
  onRemove: (filter: DashboardFilterRule) => void;
}) {
  const label = dashboardFilterLabel(filter, sourceName);
  return (
    <Tag
      tagKey={filter.id}
      className={warning ? 'filter-pill warning' : 'filter-pill'}
      size="large"
      shape="square"
      prefixIcon={<IconFilter />}
      closable
      aria-label={`${warning ? '失效筛选条件' : '筛选条件'}：${label}；按删除键或关闭图标取消`}
      onClick={editMode ? onOpen : undefined}
      onClose={() => onRemove(filter)}
    >
      {label}
    </Tag>
  );
}

export function DashboardGlobalFilterStrip({
  payload,
  widgets,
  filters,
  setFilters,
  editMode,
  zoom,
  setZoom,
  onOpenFilter,
}: {
  payload: DashboardDataPayload;
  widgets: DashboardWidget[];
  filters: DashboardFilterRule[];
  setFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
  editMode: boolean;
  zoom: number;
  setZoom: Dispatch<SetStateAction<number>>;
  onOpenFilter: () => void;
}) {
  const activeFilters = filters.filter((filter) => filter.enabled && filter.field);
  const targetWidgets = widgets.filter((widget) => widget.type !== 'text');
  const impactedWidgetSet = new Set<DashboardWidget>();
  const impactedFilterIds = new Set<string>();
  for (const filter of activeFilters) {
    const matched = getDashboardFilterImpactedWidgets(payload, targetWidgets, filter);
    if (matched.length) impactedFilterIds.add(filter.id);
    matched.forEach((widget) => impactedWidgetSet.add(widget));
  }
  const impactedWidgets = targetWidgets.filter((widget) => impactedWidgetSet.has(widget));
  const applicableFilters = activeFilters.filter((filter) => impactedFilterIds.has(filter.id));
  const staleFilters = activeFilters.filter((filter) => !impactedFilterIds.has(filter.id));
  const unaffectedWidgets = activeFilters.length ? targetWidgets.filter((widget) => !impactedWidgetSet.has(widget)) : [];
  const filterImpactSummary = activeFilters.length
    ? `当前 ${activeFilters.length} 条筛选会影响 ${impactedWidgets.length}/${targetWidgets.length} 个数据组件`
    : '当前没有筛选';
  const activeFilterCount = activeFilters.length;
  const activeFilterIds = new Set(activeFilters.map((filter) => filter.id));
  const filterImpactTitle = [
    filterImpactSummary,
    impactedWidgets.length ? `影响：${impactedWidgets.map((widget) => widget.title).filter(Boolean).join('、')}` : '',
    unaffectedWidgets.length ? `不影响：${unaffectedWidgets.map((widget) => widget.title).filter(Boolean).join('、')}` : '',
  ].filter(Boolean).join('\n');
  const filterSourceName = (filter: DashboardFilterRule) => (
    payload.config.navigation.find((item) => item.tableKey === filter.sourceTableKey)?.name ?? filter.sourceTableKey
  );
  const removeFilter = (filter: DashboardFilterRule) => {
    setFilters((current) => current.filter((item) => item.id !== filter.id));
    Toast.success(`已取消筛选：${dashboardFilterLabel(filter, filterSourceName(filter))}`);
  };
  const renderFilterTag = (filter: DashboardFilterRule, warning = false) => (
    <DashboardFilterTag
      key={filter.id}
      filter={filter}
      sourceName={filterSourceName(filter)}
      warning={warning}
      editMode={editMode}
      onOpen={onOpenFilter}
      onRemove={removeFilter}
    />
  );
  const clearFilters = () => {
    if (!activeFilterIds.size) return;
    setFilters((current) => current.filter((filter) => !activeFilterIds.has(filter.id)));
    Toast.success(`已清空 ${activeFilterIds.size} 条筛选`);
  };
  return (
      <div className="filter-strip">
        <strong>筛选</strong>
        <button type="button" onClick={onOpenFilter}>
          <IconFilter />
          <span>筛选中心</span>
        </button>
        {applicableFilters.map((filter) => renderFilterTag(filter))}
        {staleFilters.map((filter) => renderFilterTag(filter, true))}
        {activeFilterCount > 0 && (
          <button type="button" className="filter-clear-active-button" aria-label="清空全部筛选" title="清空全部筛选" onClick={clearFilters}>
            <IconDeleteStroked />
            <span>清空全部</span>
          </button>
        )}
        {activeFilterCount > 0 && (
          editMode ? (
            <button
              type="button"
              className={unaffectedWidgets.length ? 'filter-impact-pill warning' : 'filter-impact-pill'}
              onClick={onOpenFilter}
              title={filterImpactTitle}
            >
              <IconBranch />
              <span>影响 {impactedWidgets.length}/{targetWidgets.length} 个组件</span>
              {unaffectedWidgets.length > 0 && <em>{unaffectedWidgets.length} 个不受影响</em>}
            </button>
          ) : (
            <span
              className={unaffectedWidgets.length ? 'filter-static-pill filter-impact-pill warning' : 'filter-static-pill filter-impact-pill'}
              title={filterImpactTitle}
            >
              <IconBranch />
              <span>影响 {impactedWidgets.length}/{targetWidgets.length} 个组件</span>
              {unaffectedWidgets.length > 0 && <em>{unaffectedWidgets.length} 个不受影响</em>}
            </span>
          )
        )}
        {editMode && (
          <div className="canvas-tools">
            <button type="button" aria-label="缩小仪表盘画布" title="缩小画布" onClick={() => setZoom((value) => Math.max(80, value - 10))}>-</button>
            <span>{zoom}%</span>
            <button type="button" aria-label="放大仪表盘画布" title="放大画布" onClick={() => setZoom((value) => Math.min(120, value + 10))}>+</button>
          </div>
        )}
      </div>
  );
}
