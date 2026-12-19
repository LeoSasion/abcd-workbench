import { useMemo } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';

import { queryRelationship } from './relationshipApi';
import { blankCategoryLabel, categoryLabel, readMetricNumber } from './dashboardMetricValue';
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
} from './dashboardModel';
import { getDashboardApplicableFilters, getDashboardFilterSourceTableKey, getRelationshipApplicableFilters } from './dashboardWidgetModel';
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
  const relationship = widget.relationship;
  const relationshipFilters = getRelationshipApplicableFilters(
    relationship,
    payload,
    [
      ...getDashboardApplicableFilters(payload, widget, filters),
      ...(widget.filters ?? []),
    ],
  );
  const effectiveSortBy = getEffectiveWidgetSortBy(widget);
  const effectiveSortDirection = getEffectiveWidgetSortDirection(widget);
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
  const { result, hasPreviousResult, error: relationshipError, loading: relationshipLoading } = relationshipQuery;
  const initialQueryPending = !result && !relationshipError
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

  const resultColumns = result?.columns ?? [];
  const resultRows = result?.rows ?? [];
  const filterCount = result?.filters?.length ?? relationshipFilters.length;
  const metricName = result?.metricName ?? '';
  const groupName = result?.groups[0]?.outputName ?? resultColumns[0] ?? '';
  const configuredGroup = relationship?.groupFields?.[0];
  const link = !hasPreviousResult && relationshipQuery.status === 'succeeded'
    && widget.crossFilter !== false && configuredGroup && getDashboardFilterSourceTableKey(payload, widget);
  const configuredMeasure = relationship?.measure;
  const aggregation = relationship?.aggregation ?? 'count';
  const groupLabel = configuredGroup
    ? relationshipFieldLabel(payload, relationship!, configuredGroup.side, configuredGroup.field)
    : groupName;
  const rate = aggregation === 'match-rate';
  const scope = result?.sqlShape?.rightFilterAfterJoin ? '左表行（关联后筛选右表）' : filterCount ? '筛选后左表行' : '全部左表行';
  const metricLabel = rate
    ? `匹配行 / ${scope}${relationship?.minimumGroupCount ? ` · 至少 ${relationship.minimumGroupCount} 条` : ''}`
    : configuredMeasure?.field
      ? `${getAggregationLabel(aggregation)} · ${relationshipFieldLabel(payload, relationship!, configuredMeasure.side, configuredMeasure.field)}`
      : '记录数';
  const blank = useMemo(() => blankCategoryLabel(result?.rows, groupName), [result?.rows, groupName]);
  const chartRows = useMemo(() => metricName
    ? (result?.rows ?? []).flatMap(row => {
      const value = readMetricNumber(row[metricName]);
      return value === null ? [] : [{ name: categoryLabel(row[groupName], blank), value, row }];
    })
    : [], [blank, groupName, metricName, result?.rows]);
  const option = useMemo(() => {
    const chart = buildChartOption(widget, chartRows, rate ? '匹配率' : metricLabel);
    if (rate && chart.tooltip && !Array.isArray(chart.tooltip)) {
      chart.tooltip.valueFormatter = (v, i) => {
        const row = chartRows[i]?.row;
        return `${formatWidgetValue(Number(v), widget)}（${row?.匹配行数} / ${row?.分母行数}）`;
      };
    }
    return chart;
  }, [chartRows, metricLabel, rate, themeRevision, widget]);
  const relationSubtitle = widget.subtitle ?? (
    relationship
      ? `${relationshipTableName(payload, relationship, 'left')} -> ${relationshipTableName(payload, relationship, 'right')}`
      : '跨表关系'
  );
  const queryWarning = relationshipError ? '查询失败' : relationshipLoading ? '查询中' : filterCount ? '当前筛选待核验' : '';
  const cardHead = <WidgetCardHead widget={widget} queryWarning={queryWarning} subtitle={hasPreviousResult ? '上次结果 · ' + relationSubtitle : relationSubtitle} editMode={editMode} selected={selected} onSelect={onSelect} onDuplicate={onDuplicate} onRemove={onRemove} />;
  const resultUnavailable = !result && (initialQueryPending || Boolean(relationshipError));
  const resultError = relationshipError ? <span className="relationship-widget-error">{relationshipError}</span> : null;
  const queryFeedback = (
    <OperationFeedback
      compact
      delayMs={2000}
      status={relationshipQuery.status}
      receipt={relationshipQuery.operation}
      elapsedMs={relationshipQuery.elapsedMs}
      error={relationshipError}
      hasPreviousResult={hasPreviousResult}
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

  function renderResult() {
    if (widget.type === 'metric') {
      const value = readMetricNumber(resultRows[0]?.[metricName]);
      return <>
        {resultUnavailable ? resultError : <strong>{value === null ? '暂无数据' : formatWidgetValue(value, widget)}</strong>}
        <div className="metric-foot">
          <span>跨表 · {metricLabel}{filterCount ? ` · 筛选 ${filterCount}` : ''}</span>
          {result && <em>{rate && resultRows.length ? `${resultRows[0].匹配行数} / ${resultRows[0].分母行数}` : `${formatCompactNumber(resultRows.length)} 组`}</em>}
        </div>
      </>;
    }
    if (widget.type === 'table') {
      return resultUnavailable ? resultError : (
        <WidgetMiniTable caption={rate ? metricLabel : undefined} columns={resultColumns} rows={resultRows.slice(0, clampInteger(widget.topN, 8, 1, 500))} />
      );
    }
    return <>
      <div className="chart-mapping-row">
        <span>跨表维度：{groupLabel || '未配置'}</span>
        <span>指标：{metricLabel}</span>
        {filterCount > 0 && <span>筛选：{filterCount} 条</span>}
        {link && <span className="linkage-chip">双击联动</span>}
      </div>
      {resultUnavailable ? resultError : chartRows.length
        ? (
          <Chart
            option={option}
            ariaLabel={widget.title}
            interactive={!!link}
            onPointClick={link
              ? (value) => onCrossFilter(widget, configuredGroup.field, value === blank ? '' : value)
              : undefined}
          />
        )
        : <Empty title="跨表组件暂无数据" description="请检查关系字段和分析配置" />}
    </>;
  }

  return (
    <article className={widgetClassName} aria-invalid={relationshipError ? 'true' : undefined} {...widgetInteractionProps}>
      {cardHead}
      {queryFeedback}
      {renderResult()}
    </article>
  );
}
