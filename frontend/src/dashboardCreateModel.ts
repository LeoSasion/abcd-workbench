import { isWorkspaceTableModule } from './workspaceNavigation';
import type { Layout } from 'react-grid-layout';

import {
  buildBusinessAnalysisTemplates,
  createWidgetFromRecommendation,
  type WidgetRecommendation,
} from './dashboardRecommendations';
import { createSequentialBusinessLayout } from './dashboardLayout';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget } from './types';

export type DashboardCreatePreset = {
  name?: string;
  createdBy?: 'manual' | 'agent';
  agentManaged?: boolean;
  onCreated?: (dashboardKey: string) => void;
};

export function cloneDashboardStateForCopy(
  widgets: DashboardWidget[],
  layout: Layout,
  filters: DashboardFilterRule[],
): { widgets: DashboardWidget[]; layout: Layout; filters: DashboardFilterRule[] } {
  const copySeed = `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const idMap = new Map<string, string>();
  const copiedWidgets = widgets.map((widget, index) => {
    const nextId = `${widget.type}-copy-${copySeed}-${index + 1}`;
    idMap.set(widget.id, nextId);
    return {
      ...widget,
      id: nextId,
      filters: Array.isArray(widget.filters)
        ? widget.filters.map((filter, filterIndex) => ({
            ...filter,
            id: `filter-copy-${copySeed}-${index + 1}-${filterIndex + 1}`,
          }))
        : widget.filters,
    };
  });
  const copiedLayout = layout.map((item) => ({
    ...item,
    i: idMap.get(String(item.i)) ?? String(item.i),
  }));
  const copiedFilters = filters.map((filter, index) => ({
    ...filter,
    id: `filter-copy-${copySeed}-${index + 1}`,
    sourceWidgetId: filter.sourceWidgetId ? idMap.get(filter.sourceWidgetId) : undefined,
    targetWidgetIds: filter.targetWidgetIds?.flatMap((widgetId) => {
      const copiedWidgetId = idMap.get(widgetId);
      return copiedWidgetId ? [copiedWidgetId] : [];
    }),
  }));
  return { widgets: copiedWidgets, layout: copiedLayout, filters: copiedFilters };
}

export function buildBusinessDashboardDraft(payload: DashboardDataPayload): {
  recommendations: WidgetRecommendation[];
  widgets: DashboardWidget[];
  layout: Layout;
} {
  const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
  const templates = buildBusinessAnalysisTemplates(payload, tableModules);
  const textTemplates = templates.filter((template) => template.type === 'text');
  const dataTemplates = templates.filter((template) => template.type !== 'text');
  const orderedTemplates = [...textTemplates, ...dataTemplates];
  const seed = `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const widgets = orderedTemplates.map((template, index) => createWidgetFromRecommendation(template, index, seed));
  return {
    recommendations: orderedTemplates,
    widgets,
    layout: createSequentialBusinessLayout(widgets),
  };
}
