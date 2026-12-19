import { getDashboardWidgetSourceSummary, type DashboardWidgetSourceSummary } from './dashboardModel';
import { getWidgetView } from './dashboardWidgetModel';
import { getPivotAllFields, getPivotFieldOptions, getViewAnalysisType, normalizePivotDefinition, pivotFieldIssue } from './pivotModel';
import type { DashboardDataPayload, DashboardWidget, TableViewConfig } from './types';
import { getViewFilters, getViewSearchScope, searchFieldIssue } from './viewModel';

export function savedPivotIssue(payload: DashboardDataPayload, view?: TableViewConfig) {
  if (!view || getViewAnalysisType(view) !== 'pivot') return '请绑定有效的透视视图';
  const fields = getPivotAllFields(payload, view.tableKey);
  const { dimensionFields, measureFields } = getPivotFieldOptions(payload, view.tableKey, fields);
  return (searchFieldIssue(fields, getViewSearchScope(view).searchColumns)
    ?? pivotFieldIssue(normalizePivotDefinition(view, payload), getViewFilters(view, fields, true),
      fields, dimensionFields, measureFields))?.message;
}

// Exporting detail bypasses the matrix query. Validate the saved pivot before even requesting a row count.
export function dashboardExportSource(payload: DashboardDataPayload, widget?: DashboardWidget): DashboardWidgetSourceSummary {
  const source = getDashboardWidgetSourceSummary(payload, widget);
  if (widget?.type !== 'pivot' || !source.exportTableKey) return source;
  const reason = savedPivotIssue(payload, getWidgetView(payload, widget));
  if (!reason) return source;
  return { kind: 'invalid', label: source.label, tableKeys: source.tableKeys, exportActionLabel: '透视配置待修复，无法导出',
    exportUnavailableReason: reason, repairViewKey: widget.viewKey };
}
