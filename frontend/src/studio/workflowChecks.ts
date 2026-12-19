import { getDashboardWidgetConfigurationIssue, getDashboardWidgetSourceSummary, restoreDashboardState } from '../dashboardModel';
import { getRelationshipValidationState } from '../metadataImpact';
import { getViewAnalysisType } from '../pivotModel';
import { savedPivotIssue } from '../pivotViewSource';
import { getDetailColumns } from '../tableFieldModel';
import type { DashboardDataPayload, TableViewConfig } from '../types';
import { detailViewIssue, getViewColumns, getViewFilters, getViewSearchScope, getViewSort } from '../viewModel';

export type CheckGroup = '视图' | '组件' | '关系';
export type AssetCheck = {
  group: CheckGroup;
  key: string;
  widget?: string;
  title: string;
  source: string;
  reason: string;
  affected?: { board: string; name: string; widget: string; title: string }[];
};

function viewIssue(payload: DashboardDataPayload, view: TableViewConfig) {
  const table = view.tableKey;
  if (!payload.tableColumns[table]) return '来源表不可用';
  if (getViewAnalysisType(view) === 'pivot') return savedPivotIssue(payload, view);
  const columns = getDetailColumns(payload, table);
  return detailViewIssue(columns, getViewColumns(view, columns, true), getViewFilters(view, columns, true),
    getViewSort(view, columns, true)?.[0]?.field ?? '', getViewSearchScope(view).searchColumns)?.message;
}

// Match the editor's own checks, with no table queries or synthetic starter cards.
export function workflowChecks(payload: DashboardDataPayload): AssetCheck[] {
  const { navigation, dashboards, tableViews, relationships } = payload.config;
  const names = new Map(navigation.map(m => [m.tableKey, m.name]));
  const views = new Map(tableViews.map(view => [view.viewKey, view]));
  const broken = new Map<string, AssetCheck>();
  for (const view of tableViews) {
    const reason = viewIssue(payload, view);
    if (reason) broken.set(view.viewKey, { group: '视图', key: view.viewKey, title: view.name,
      source: names.get(view.tableKey) || view.tableKey, reason, affected: [] });
  }

  const items = [...broken.values()];
  for (const board of dashboards) {
    const { widgets } = restoreDashboardState(payload, board.key, false);
    for (const widget of widgets) {
      if (widget.type === 'text') continue;
      const view = widget.viewKey ? views.get(widget.viewKey) : undefined;
      const source = getDashboardWidgetSourceSummary(payload, widget);
      const issue = getDashboardWidgetConfigurationIssue(payload, widget);
      const pivot = widget.type === 'pivot';
      const reason = issue?.description || (source.kind === 'invalid' ? source.label
        : pivot && getViewAnalysisType(view) !== 'pivot' ? '需要绑定有效的透视视图' : '');
      const linked = view && view.tableKey === widget.tableKey && broken.get(view.viewKey);
      // A missing display column blocks a detail table, but need not block a chart.
      if (linked && (source.repairViewKey === linked.key || (pivot && source.kind === 'view'))) {
        linked.affected?.push({ board: board.key, name: board.name, widget: widget.id, title: widget.title });
      } else if (reason) {
        items.push({ group: '组件', key: board.key, widget: widget.id, title: widget.title, source: board.name, reason });
      }
    }
  }
  const drafts: AssetCheck[] = [];
  for (const rule of relationships) {
    if (rule.enabled === false) continue;
    const state = getRelationshipValidationState(payload, rule);
    if (state === 'validated') continue;
    const target = names.get(rule.leftTableKey) || rule.leftTableKey;
    const source = names.get(rule.rightTableKey) || rule.rightTableKey;
    (state === 'stale' ? items : drafts).push({ group: '关系', key: rule.relationKey, title: rule.name || rule.relationKey,
      source: target + ' ← ' + source, reason: state === 'stale' ? '数据已更新，需重新验证' : '已保存草案，尚未验证' });
  }
  items.sort((a, b) => (b.affected?.length ?? 0) - (a.affected?.length ?? 0));
  return items.concat(drafts);
}
