import { useEffect, useMemo } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import { QueryOperationFeedback } from './OperationFeedback';
import { PivotTable } from './PivotTable';
import {
  buildPivotCellFilters,
  getPivotFieldPresentation,
  getPivotFieldOptions,
  pivotFieldIssue,
  getViewAnalysisType,
  normalizePivotDefinition,
} from './pivotModel';
import {
  getWidgetCardClassName,
  WidgetCardHead,
} from './DashboardWidgetCardChrome';
import { getWidgetCardInteractionProps } from './dashboardWidgetPresentation';
import { getDashboardApplicableFilters, getWidgetView, mergeFiltersForColumns, normalizeWidgetFilters } from './dashboardWidgetModel';
import { getViewFilters, getViewSearch, getViewSearchScope } from './viewModel';
import { dashboardDataRevision } from './dashboardMetricValue';
import { usePivotTableData } from './usePivotTableData';
import type { WidgetCardProps } from './DashboardWidgetCard';
import { useSourceConflict } from './dashboardSourceVersions';

type DashboardPivotWidgetCardProps = Pick<WidgetCardProps,
  'sourceGuard' | 'widget' | 'payload' | 'selected' | 'editMode' | 'filters' | 'onSelect' |
  'onDuplicate' | 'onRemove' | 'onOpenView' | 'onPreview' | 'onDrillDown'
>;

export function DashboardPivotWidgetCard({
  sourceGuard,
  widget,
  payload,
  selected,
  editMode,
  filters,
  onSelect,
  onDuplicate,
  onRemove,
  onDrillDown,
  onPreview,
  onOpenView,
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
  const viewFilters = useMemo(() => view ? getViewFilters(view, allFields, true) : [], [view, allFields]);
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
  const issue = useMemo(() => {
    if (!definition || !tableKey) return null;
    const options = getPivotFieldOptions(payload, tableKey);
    return pivotFieldIssue(definition, viewFilters, allFields, options.dimensionFields, options.measureFields);
  }, [definition, payload, tableKey, viewFilters, allFields]);
  const searchScope = useMemo(() => getViewSearchScope(view ?? undefined), [view]);
  const query = usePivotTableData(payload, issue || !view || getViewAnalysisType(view) !== 'pivot' ? '' : tableKey, definition ?? {
    rows: [],
    columns: [],
    values: [],
    sortDirection: 'desc',
    showRowTotals: false,
    showColumnTotals: false,
  }, effectiveFilters, view ? getViewSearch(view) : '', dashboardDataRevision(payload), searchScope);
  useEffect(() => {
    onPreview?.(query.loading ? undefined : query.result);
  }, [onPreview, query.loading, query.result]);
  const conflict = useSourceConflict(sourceGuard, widget.id, query.result);
  const invalidView = !view || getViewAnalysisType(view) !== 'pivot';
  const missingTable = !tableKey || !payload.tableColumns[tableKey];
  const widgetClassName = getWidgetCardClassName(widget, {
    selected,
    editMode,
    missingSource: invalidView || missingTable || Boolean(issue),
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
      {conflict ?? (invalidView || missingTable || !definition || issue ? (
        <div className="missing-source-state">
          <strong>{issue ? '透视字段待修复' : !view ? '保存视图已删除' : getViewAnalysisType(view) !== 'pivot' ? '当前视图不是透视视图' : '数据源已删除'}</strong>
          <span>{issue ? issue.message + ' 请打开来源视图修复。' : '透视组件只读取已保存的透视视图，请重新创建组件或恢复对应视图。'}</span>
          {issue && view && onOpenView && <button type="button" className="table-action-button" onClick={event => {
            event.stopPropagation();
            onOpenView(view);
          }}>打开来源视图</button>}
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
                if (query.result?.sourceVersion) onDrillDown(widget,
                  buildPivotCellFilters(definition, row.rawValues, column.rawValue), query.result.sourceVersion);
              }}
            />
          )}
        </>
      ))}
    </article>
  );
}
