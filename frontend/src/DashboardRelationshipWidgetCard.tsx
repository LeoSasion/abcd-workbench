import { useMemo } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';

import { queryRelationship } from './relationshipApi';
import { buildChartOption, Chart } from './charting';
import {
  clampInteger,
  formatCompactNumber,
  formatWidgetValue,
  getAggregationLabel,
  getDashboardWidgetConfigurationIssue,
  getEffectiveWidgetSortBy,
  getEffectiveWidgetSortDirection,
  relationshipFieldLabel,
  relationshipTableName,
  toNumber,
} from './dashboardModel';
import { getDashboardApplicableFilters, getRelationshipApplicableFilters } from './dashboardWidgetModel';
import {
  getWidgetCardClassName,
  WidgetCardHead,
  WidgetConfigurationIssueNotice,
} from './DashboardWidgetCardChrome';
import { WidgetMiniTable } from './DashboardWidgetMiniTable';
import { getWidgetCardInteractionProps, type WidgetSelectionHandler } from './dashboardWidgetPresentation';
import { OperationFeedback } from './OperationFeedback';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardWidget,
} from './types';
import { useWorkspaceQueryResult } from './useTableQueryResult';

export type DashboardRelationshipWidgetCardProps = {
  widget: DashboardWidget;
  payload: DashboardDataPayload;
  themeRevision: number;
  selected: boolean;
  editMode: boolean;
  filters: DashboardFilterRule[];
  onSelect: WidgetSelectionHandler;
  onDuplicate: (widget: DashboardWidget) => void;
  onRemove: (widget: DashboardWidget) => void;
  onCrossFilter: (widget: DashboardWidget, field: string, value: string) => void;
};

export function DashboardRelationshipWidgetCard({
  widget,
  payload,
  themeRevision,
  selected,
  editMode,
  filters,
  onSelect,
  onDuplicate,
  onRemove,
  onCrossFilter,
}: DashboardRelationshipWidgetCardProps) {
  const configurationIssue = useMemo(
    () => getDashboardWidgetConfigurationIssue(payload, widget),
    [payload, widget],
  );
  const relationshipQueryBlocked = Boolean(configurationIssue);
  const relationshipFilters = getRelationshipApplicableFilters(
    widget.relationship,
    payload,
    [
      ...getDashboardApplicableFilters(payload, widget, filters),
      ...(widget.filters ?? []),
    ],
  );
  const effectiveSortBy = getEffectiveWidgetSortBy(widget);
  const effectiveSortDirection = getEffectiveWidgetSortDirection(widget);
  const relationship = widget.relationship;
  const relationshipQuery = useWorkspaceQueryResult(payload, relationshipQueryBlocked || !relationship ? null : {
      relationKey: relationship.relationKey,
      name: widget.title,
      leftTableKey: relationship.leftTableKey,
      rightTableKey: relationship.rightTableKey,
      fieldMappings: relationship.fieldMappings,
      relationFilters: relationship.relationFilters,
      preAggregation: relationship.preAggregation,
      joinType: relationship.joinType,
      enabled: true,
      groupFields: relationship.groupFields,
      measure: relationship.measure ?? null,
      aggregation: relationship.aggregation,
      minimumGroupCount: relationship.minimumGroupCount,
      sortBy: effectiveSortBy,
      sortDirection: effectiveSortDirection,
      filters: relationshipFilters,
      limit: clampInteger(widget.topN, 12, 1, 500),
  }, 'relationship-query', queryRelationship, 'relationshipQuery', '跨表组件加载失败');
  const { result: relationshipResult, error: relationshipError, loading: relationshipLoading } = relationshipQuery;
  const initialQueryPending = !relationshipResult && !relationshipError
    && (relationshipQuery.status === 'idle' || relationshipLoading);
  const widgetClassName = getWidgetCardClassName(widget, {
    selected,
    editMode,
    error: relationshipQueryBlocked || Boolean(relationshipError),
  });
  const widgetInteractionProps = {
    ...getWidgetCardInteractionProps(widget, editMode, selected, onSelect),
    'aria-busy': initialQueryPending || relationshipLoading,
  };

  const resultColumns = relationshipResult?.columns ?? [];
  const resultRows = relationshipResult?.rows ?? [];
  const relationshipFilterCount = relationshipResult?.filters?.length ?? relationshipFilters.length;
  const metricName = relationshipResult?.metricName ?? '';
  const groupName = relationshipResult?.groups[0]?.outputName ?? resultColumns[0] ?? '';
  const configuredGroup = widget.relationship?.groupFields?.[0];
  const configuredMeasure = widget.relationship?.measure ?? undefined;
  const relationshipAggregation = widget.relationship?.aggregation ?? 'count';
  const relationshipAggregationLabel = relationshipAggregation === 'match-rate'
    ? '匹配率'
    : relationshipAggregation === 'count-distinct'
      ? '去重数'
      : getAggregationLabel(
        relationshipAggregation === 'sum'
        || relationshipAggregation === 'avg'
        || relationshipAggregation === 'min'
        || relationshipAggregation === 'max'
          ? relationshipAggregation
          : 'count',
      );
  const groupLabel = configuredGroup
    ? relationshipFieldLabel(payload, relationship!, configuredGroup.side, configuredGroup.field)
    : relationshipResult?.groups[0]?.outputName ?? resultColumns[0] ?? '';
  const metricLabel = relationshipAggregation === 'match-rate'
    ? `已匹配左表记录数 / 全部左表记录数${widget.relationship?.minimumGroupCount ? ` · 至少 ${widget.relationship.minimumGroupCount} 条` : ''}`
    : configuredMeasure?.field
      ? `${relationshipAggregationLabel} · ${relationshipFieldLabel(payload, relationship!, configuredMeasure.side, configuredMeasure.field)}`
      : '记录数';
  const chartRows = useMemo(() => metricName
    ? (relationshipResult?.rows ?? []).map((row) => ({
      name: String(row[groupName] ?? '未分类'),
      value: toNumber(row[metricName]),
    }))
    : [], [groupName, metricName, relationshipResult?.rows]);
  const option = useMemo(() => buildChartOption(widget, chartRows, metricName || '记录数'), [chartRows, metricName, themeRevision, widget]);
  const relationSubtitle = widget.subtitle ?? (
    relationship
      ? `${relationshipTableName(payload, relationship, 'left')} -> ${relationshipTableName(payload, relationship, 'right')}`
      : '跨表关系'
  );
  const cardHead = <WidgetCardHead widget={widget} subtitle={relationSubtitle} editMode={editMode} selected={selected} onSelect={onSelect} onDuplicate={onDuplicate} onRemove={onRemove} />;
  const resultUnavailable = !relationshipResult && (initialQueryPending || Boolean(relationshipError));
  const resultError = relationshipError ? <span className="relationship-widget-error">{relationshipError}</span> : null;
  const queryFeedback = (
    <OperationFeedback
      compact
      delayMs={2000}
      status={relationshipQuery.status}
      receipt={relationshipQuery.operation}
      elapsedMs={relationshipQuery.elapsedMs}
      error={relationshipError}
      hasPreviousResult={Boolean(relationshipResult)}
      onCancel={relationshipQuery.cancel}
      onRetry={relationshipQuery.retry}
    />
  );

  if (configurationIssue) {
    return (
      <article className={widgetClassName} aria-invalid="true" {...widgetInteractionProps}>
        {cardHead}
        <WidgetConfigurationIssueNotice issue={configurationIssue} />
      </article>
    );
  }

  if (widget.type === 'metric') {
    const value = metricName ? toNumber(resultRows[0]?.[metricName]) : 0;
    return (
      <article className={widgetClassName} aria-invalid={relationshipError ? 'true' : undefined} {...widgetInteractionProps}>
        {cardHead}
        {queryFeedback}
        {resultUnavailable ? resultError : <strong>{formatWidgetValue(value, widget)}</strong>}
        <div className="metric-foot">
          <span>跨表 · {metricLabel}{relationshipFilterCount ? ` · 筛选 ${relationshipFilterCount}` : ''}</span>
          {!initialQueryPending && <em>{formatCompactNumber(resultRows.length)} 组</em>}
        </div>
      </article>
    );
  }

  if (widget.type === 'table') {
    return (
      <article className={widgetClassName} aria-invalid={relationshipError ? 'true' : undefined} {...widgetInteractionProps}>
        {cardHead}
        {queryFeedback}
        {resultUnavailable ? resultError : (
          <WidgetMiniTable columns={resultColumns} rows={resultRows.slice(0, clampInteger(widget.topN, 8, 1, 500))} />
        )}
      </article>
    );
  }

  return (
    <article className={widgetClassName} aria-invalid={relationshipError ? 'true' : undefined} {...widgetInteractionProps}>
      {cardHead}
      {queryFeedback}
      <div className="chart-mapping-row">
        <span>跨表维度：{groupLabel || '未配置'}</span>
        <span>指标：{metricLabel}</span>
        {relationshipFilterCount > 0 && <span>筛选：{relationshipFilterCount} 条</span>}
        {widget.crossFilter !== false && configuredGroup?.field && <span className="linkage-chip">双击联动</span>}
      </div>
      {resultUnavailable ? resultError : chartRows.length
        ? (
          <Chart
            option={option}
            ariaLabel={widget.title}
            interactive={widget.crossFilter !== false && Boolean(configuredGroup?.field)}
            onPointClick={widget.crossFilter !== false && configuredGroup?.field
              ? (value) => onCrossFilter(widget, configuredGroup.field, value)
              : undefined}
          />
        )
        : <Empty title="跨表组件暂无数据" description="请检查关系字段和分析配置" />}
    </article>
  );
}
