import { useMemo } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import { QueryOperationFeedback } from './OperationFeedback';
import { PivotTable } from './PivotTable';
import {
  buildPivotCellFilters,
  getPivotFieldPresentation,
  getViewAnalysisType,
  normalizePivotDefinition,
} from './pivotModel';
import {
  getWidgetCardClassName,
  WidgetCardHead,
} from './DashboardWidgetCardChrome';
import { getWidgetCardInteractionProps, type WidgetSelectionHandler } from './dashboardWidgetPresentation';
import { getDashboardApplicableFilters, getWidgetView, mergeFiltersForColumns, normalizeWidgetFilters } from './dashboardWidgetModel';
import { getViewFilters, getViewSearch } from './viewModel';
import { usePivotTableData } from './usePivotTableData';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget } from './types';

type DashboardPivotWidgetCardProps = {
  widget: DashboardWidget;
  payload: DashboardDataPayload;
  selected: boolean;
  editMode: boolean;
  filters: DashboardFilterRule[];
  onSelect: WidgetSelectionHandler;
  onDuplicate: (widget: DashboardWidget) => void;
  onRemove: (widget: DashboardWidget) => void;
  onDrillDown: (widget: DashboardWidget, pointFilters?: DashboardFilterRule[]) => void;
};

export function DashboardPivotWidgetCard({
  widget,
  payload,
  selected,
  editMode,
  filters,
  onSelect,
  onDuplicate,
  onRemove,
  onDrillDown,
}: DashboardPivotWidgetCardProps) {
  const view = getWidgetView(payload, widget);
  const tableKey = view?.tableKey ?? widget.tableKey ?? '';
  const { allFields, fieldLabels } = useMemo(
    () => getPivotFieldPresentation(payload, tableKey),
    [payload, tableKey],
  );
  const definition = useMemo(
    () => view ? normalizePivotDefinition(view, payload) : null,
    [payload, view],
  );
  const viewFilters = useMemo(() => view ? getViewFilters(view, allFields) : [], [view, allFields]);
  const widgetFilters = useMemo(
    () => normalizeWidgetFilters(widget.filters, allFields),
    [allFields, widget.filters],
  );
  const dashboardFilters = useMemo(
    () => getDashboardApplicableFilters(payload, widget, filters),
    [filters, payload, widget],
  );
  const effectiveFilters = useMemo(
    () => mergeFiltersForColumns(allFields, viewFilters, dashboardFilters, widgetFilters),
    [allFields, dashboardFilters, viewFilters, widgetFilters],
  );
  const query = usePivotTableData(payload, tableKey, definition ?? {
    rows: [],
    columns: [],
    values: [],
    sortDirection: 'desc',
    showRowTotals: false,
    showColumnTotals: false,
  }, effectiveFilters, view ? getViewSearch(view) : '');
  const invalidView = !view || getViewAnalysisType(view) !== 'pivot';
  const missingTable = !tableKey || !payload.tableColumns[tableKey];
  const widgetClassName = getWidgetCardClassName(widget, {
    selected,
    editMode,
    missingSource: invalidView || missingTable,
  });
  const widgetInteractionProps = getWidgetCardInteractionProps(widget, editMode, selected, onSelect);
  const sourceLabel = view ? `透视视图：${view.name}` : widget.subtitle ?? '未选择透视视图';
  return (
    <article className={`${widgetClassName} dashboard-pivot-card`} {...widgetInteractionProps}>
      <WidgetCardHead
        widget={widget}
        subtitle={sourceLabel}
        editMode={editMode}
        selected={selected}
        onSelect={onSelect}
        onDuplicate={onDuplicate}
        onRemove={onRemove}
      />
      {invalidView || missingTable || !definition ? (
        <div className="missing-source-state">
          <strong>{!view ? '保存视图已删除' : invalidView ? '当前视图不是透视视图' : '数据源已删除'}</strong>
          <span>透视组件只读取已保存的透视视图，请重新创建组件或恢复对应视图。</span>
        </div>
      ) : (
        <>
          <QueryOperationFeedback query={query} compact delayMs={2000} />
          {query.error && !query.matrix.rows.length ? (
            <Empty title="透视查询失败" description="检查视图字段和筛选条件后重试。" />
          ) : (
            <PivotTable
              definition={definition}
              matrix={query.matrix}
              loading={query.loading || (query.status === 'idle' && !query.result
                && Boolean(definition.rows.length && definition.values.length))}
              compact
              dimensionLabels={fieldLabels}
              onCellClick={widget.drillDown === false ? undefined : (row, column) => {
                onDrillDown(widget, buildPivotCellFilters(definition, row.rawValues, column.rawValue));
              }}
            />
          )}
        </>
      )}
    </article>
  );
}
