import { useEffect, useMemo, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconFilter, IconPlus } from '@douyinfe/semi-icons';

import { findTableModule, inferDimensionColumns } from './dashboardModel';
import { getDashboardFilterImpactedWidgets, getDashboardWidgetTableKeys } from './dashboardWidgetModel';
import { dashboardDataRevision } from './dashboardMetricValue';
import { detailExportRange, exportDetailCsv } from './detailCsvExport';
import { DashboardFilterRuleEditor } from './DashboardFilterRuleEditor';
import { createRollingFilter, rollingRange, supportsDayRange, type RollingDays } from './dashboardRollingDates';
import { ExportOperationFeedback, QueryOperationFeedback } from './OperationFeedback';
import { getCalculatedFieldsForTable, getTableFieldConfigs, uniqueFieldNames } from './tableFieldModel';
import {
  createFilterRule,
  encodeRangeFilterValue,
  getDefaultFilterOperatorForField,
  getEmptyValueForOperator,
  getQuickDateRange,
  isFilterFieldDateLike,
  QUICK_DATE_FILTER_OPTIONS,
  transitionFilterValueForOperator,
} from './tableFilterModel';
import type {
  DashboardDataPayload,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
  TableQueryRequest,
} from './types';
import { useOperationRequest } from './useOperationRequest';
import { useCsvDelivery } from './CsvHandoff';
import { usePaginatedTableQuery } from './useTableQueryResult';
import { TablePaginationControls } from './TablePaginationControls';

const SOURCE_PREVIEW_COLUMN_LIMIT = 12;

function getFilterTableContext(payload: DashboardDataPayload, tableKey: string) {
  const rawColumns = tableKey ? payload.tableColumns[tableKey] ?? [] : [];
  const configuredFilterColumns = tableKey
    ? getTableFieldConfigs(payload, tableKey).filter((field) => field.filterable).map((field) => field.name)
    : [];
  const calculatedFieldConfigs = tableKey ? getCalculatedFieldsForTable(payload, tableKey, false) : [];
  const calculatedColumnNames = calculatedFieldConfigs.map((field) => field.name);
  const columns = uniqueFieldNames([...configuredFilterColumns, ...calculatedColumnNames]);
  return {
    tableKey,
    rawColumns,
    calculatedFieldConfigs,
    calculatedColumnNames,
    columns,
    rows: tableKey ? (payload.tableData[tableKey] ?? []).slice(0, 500) : [],
  };
}

function getFilterFieldDefaults(
  context: ReturnType<typeof getFilterTableContext>,
  field = inferDimensionColumns(context.columns)[0] ?? context.columns[0] ?? '',
) {
  const operator = getDefaultFilterOperatorForField(field, context.rows, context.columns, context.calculatedFieldConfigs);
  return {
    field,
    operator,
    value: getEmptyValueForOperator(operator),
    origin: 'filter-center',
    targetMode: 'compatible',
  } as const;
}

export function DashboardFilterPanel({
  scope,
  payload,
  tableKey,
  widgets = [],
  filters,
  setFilters,
}: {
  scope: 'dashboard' | 'table';
  payload: DashboardDataPayload;
  tableKey: string;
  widgets?: DashboardWidget[];
  filters: DashboardFilterRule[];
  setFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
}) {
  const existing = scope === 'dashboard' && filters.find(f => f.enabled && f.rollingDays && f.targetMode !== 'selected');
  const [quickDateField, setQuickDateField] = useState(existing && existing.field || '');
  const [quickDateTableKey, setQuickDateTableKey] = useState(existing && existing.sourceTableKey || '');
  const [tableFilters, setTableFilters] = useState<DashboardFilterRule[]>([]);
  const activeFilters = scope === 'table' ? tableFilters : filters;
  const setActiveFilters = scope === 'table' ? setTableFilters : setFilters;
  const exportRequest = useCsvDelivery(useOperationRequest('source-export'));
  useEffect(() => {
    setTableFilters([]);
  }, [tableKey]);
  const dashboardTableKeys = useMemo(
    () => uniqueFieldNames(widgets.flatMap((widget) => getDashboardWidgetTableKeys(payload, widget))),
    [payload, widgets],
  );
  const scopeTableKeys = scope === 'dashboard'
    ? (dashboardTableKeys.length ? dashboardTableKeys : tableKey ? [tableKey] : [])
    : tableKey ? [tableKey] : [];
  const defaultFilterTableKey = scopeTableKeys[0] ?? '';
  const tableContext = getFilterTableContext(payload, tableKey);
  const filterSourceOptions = scopeTableKeys.map((key) => ({ label: findTableModule(payload, key)?.name ?? key, value: key }));
  const quickDateSourceOptions = filterSourceOptions.filter(({ value }) => {
    const context = getFilterTableContext(payload, value);
    return context.columns.some((column) => isFilterFieldDateLike(column, context.calculatedFieldConfigs));
  });
  const quickDateSourceKey = scope === 'dashboard'
    ? (quickDateSourceOptions.some((option) => option.value === quickDateTableKey)
        ? quickDateTableKey
        : quickDateSourceOptions[0]?.value ?? '')
    : tableKey;
  const quickDateContext = getFilterTableContext(payload, quickDateSourceKey);
  const { rawColumns, calculatedColumnNames, columns } = tableContext;
  const sourcePreviewColumns = uniqueFieldNames([...rawColumns, ...calculatedColumnNames]);
  const visibleSourcePreviewColumns = sourcePreviewColumns.slice(0, SOURCE_PREVIEW_COLUMN_LIMIT);
  const tableModule = findTableModule(payload, tableKey);
  const scopeTableNames = filterSourceOptions.map(({ label }) => label);
  const dateColumns = quickDateContext.columns.filter((column) => isFilterFieldDateLike(column, quickDateContext.calculatedFieldConfigs));
  const selectedQuickDateField = dateColumns.includes(quickDateField) ? quickDateField : dateColumns[0] ?? '';
  const samples = quickDateContext.rows.slice(0, 60).map(row => String(row[selectedQuickDateField] ?? '').trim()).filter(Boolean);
  const canRoll = scope === 'dashboard' && supportsDayRange(samples.length ? samples :
    payload.fieldProfiles?.[quickDateSourceKey]?.find(p => p.field === selectedQuickDateField)?.samples ?? []);
  const invalidReason = (filter: DashboardFilterRule): string => {
    if (scope !== 'dashboard') return columns.includes(filter.field) ? '' : '字段已移除或不可筛选';
    if (!filter.sourceTableKey) return '需要选择数据源';
    if (!scopeTableKeys.includes(filter.sourceTableKey)) return '数据源已不在当前看板中';
    const context = getFilterTableContext(payload, filter.sourceTableKey);
    if (!filter.field || !context.columns.includes(filter.field)) return '字段不在所选数据源中';
    if (filter.targetMode === 'selected') {
      const eligibleIds = new Set(getDashboardFilterImpactedWidgets(payload, widgets, { ...filter, targetMode: 'compatible' }).map((widget) => widget.id));
      const selectedIds = (filter.targetWidgetIds ?? []).filter((widgetId) => eligibleIds.has(widgetId));
      if (!selectedIds.length) return '至少选择一个作用组件';
    }
    return '';
  };
  const invalidVisibleFilters = activeFilters.filter(invalidReason);
  const blocked = invalidVisibleFilters.some(f => f.enabled);
  const request: TableQueryRequest | null = scope === 'table' && !blocked && tableKey && visibleSourcePreviewColumns.length ? {
    mode: 'detail', tableKey, columns: sourcePreviewColumns,
    filters: tableFilters.filter(f => f.enabled),
    sort: [], search: '',
  } : null;
  const revision = useMemo(() => scope === 'table' ? dashboardDataRevision(payload) : '', [scope, payload]);
  const { query: sourceQuery, pageIndex, pageSize, setPageIndex, setPageSize } = usePaginatedTableQuery(
    payload, request && { ...request, previewColumns: visibleSourcePreviewColumns }, [tableKey], revision);
  const preview = sourceQuery.status === 'succeeded' && !sourceQuery.hasPreviousResult ? sourceQuery.result : null;
  useEffect(() => exportRequest.abandon, [exportRequest.abandon, revision, tableKey, tableFilters, blocked, preview?.queryVersion]);
  const range = detailExportRange(preview?.filteredRows, '导出 CSV');

  const updateFilter = (id: string, patch: Partial<DashboardFilterRule>) => {
    if ('value' in patch) patch = { ...patch, rollingDays: undefined };
    setActiveFilters((current) => current.map((filter) => (filter.id === id ? { ...filter, ...patch } : filter)));
  };
  const updateFilterField = (filter: DashboardFilterRule, field: string) => {
    const context = getFilterTableContext(payload, scope === 'dashboard' ? filter.sourceTableKey ?? '' : tableKey);
    updateFilter(filter.id, {
      ...getFilterFieldDefaults(context, field),
      targetWidgetIds: undefined,
    });
  };
  const updateFilterSource = (filter: DashboardFilterRule, sourceTableKey: string) => {
    const context = getFilterTableContext(payload, sourceTableKey);
    updateFilter(filter.id, {
      sourceTableKey,
      ...getFilterFieldDefaults(context),
      targetWidgetIds: undefined,
    });
  };
  const updateFilterOperator = (filter: DashboardFilterRule, operator: DashboardFilterOperator) => {
    updateFilter(filter.id, { operator, value: transitionFilterValueForOperator(filter, operator) });
  };
  const applyQuickDateFilter = (value: (typeof QUICK_DATE_FILTER_OPTIONS)[number]['value'] | RollingDays) => {
    if (!selectedQuickDateField) {
      Toast.warning('当前数据源未识别到时间字段');
      return;
    }
    const rolling = typeof value === 'number';
    const [start, end] = rolling ? rollingRange(value) : getQuickDateRange(value);
    const label = rolling ? '每日滚动' : QUICK_DATE_FILTER_OPTIONS.find((option) => option.value === value)?.label ?? '时间范围';
    setActiveFilters((current) => {
      const next = current.filter((filter) => !(
        filter.sourceTableKey === quickDateSourceKey
        && filter.field === selectedQuickDateField
        && filter.operator === 'between'
        && filter.targetMode !== 'selected'
      ));
      if (rolling) return [...next, createRollingFilter(quickDateSourceKey, selectedQuickDateField, value)];
      return [
        ...next,
        {
          ...createFilterRule(selectedQuickDateField),
          operator: 'between',
          value: encodeRangeFilterValue(start, end),
          enabled: true,
          sourceTableKey: quickDateSourceKey,
          origin: 'filter-center',
          targetMode: 'compatible',
        },
      ];
    });
    const sourceName = findTableModule(payload, quickDateSourceKey)?.name ?? quickDateSourceKey;
    Toast.success(`已按 ${sourceName} · ${selectedQuickDateField} 应用${label}筛选`);
  };

  async function exportSourceRows() {
    if (!request || !preview?.filteredRows) return;
    const outcome = await exportDetailCsv(exportRequest, payload, {
      ...request, columns: sourcePreviewColumns,
    }, {
      fileName: `${tableModule?.name ?? tableKey}_数据`,
      success: (count) => `已导出 ${count} 行、${sourcePreviewColumns.length} 个字段`,
      failure: '导出数据源失败',
    }, preview);
    if (outcome === 'stale') sourceQuery.restart();
  }

  return (
    <div className="sheet-stack">
      <div className="sheet-banner">
        {scope === 'dashboard'
          ? `筛选中心管理当前看板的 ${scopeTableNames.length} 个数据源（${scopeTableNames.join('、') || '暂无'}）。每条规则都绑定数据源和字段，与画布中的交互筛选器共用同一套规则。`
          : `当前作用数据源：${tableModule?.name ?? '未选择'}。筛选只用于本次预览与导出，不写入源表，也不修改看板或视图。`}
      </div>
      {dateColumns.length > 0 && (
        <div className="quick-date-filter">
          <div>
            <strong>时间快捷筛选</strong>
            <span>{canRoll ? '滚动日期截至上海时间昨天，每天自动更新。其他选项填入固定日期。' : '选择后填入固定日期。'}</span>
          </div>
          {scope === 'dashboard' && (
            <Select
              value={quickDateSourceKey}
              aria-label="时间快捷筛选的数据源"
              className="ui-control-full-width"
              optionList={quickDateSourceOptions}
              onChange={(value) => {
                setQuickDateTableKey(String(value));
                setQuickDateField('');
              }}
            />
          )}
          <Select
            value={selectedQuickDateField}
            aria-label="时间快捷筛选的字段"
            className="ui-control-full-width"
            optionList={dateColumns.map((column) => ({ label: column, value: column }))}
            onChange={(value) => setQuickDateField(String(value))}
          />
          <div className="quick-date-buttons">
            {canRoll && ([1, 7, 30] as const).map(days => <button key={days} type="button" onClick={() => applyQuickDateFilter(days)}>
              <strong>滚动 · {days === 1 ? '昨天' : '近 ' + days + ' 天'}</strong><span>{rollingRange(days).join(' 至 ')}</span>
            </button>)}
            {QUICK_DATE_FILTER_OPTIONS.map((option) => {
              const [start, end] = getQuickDateRange(option.value);
              return (
                <button key={option.value} type="button" onClick={() => applyQuickDateFilter(option.value)} title={`${start} 至 ${end}`}>
                  <strong>{option.label}</strong>
                  <span>{start} 至 {end}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
      {scope === 'dashboard' && invalidVisibleFilters.length > 0 && (
        <div className="filter-invalid-banner">
          <div>
            <strong>{invalidVisibleFilters.length} 条筛选暂未生效</strong>
            <span>这些条件缺少数据源、有效字段或作用组件，修正前不会影响任何图表。</span>
          </div>
          <Button
            size="small"
            type="warning"
            onClick={() => setActiveFilters((current) => current.filter((filter) => !invalidVisibleFilters.some((invalid) => invalid.id === filter.id)))}
          >
            移除失效筛选
          </Button>
        </div>
      )}
      <div className="filter-rule-list">
        {activeFilters.length ? activeFilters.map((filter) => {
          const context = getFilterTableContext(payload, scope === 'dashboard' ? filter.sourceTableKey ?? '' : tableKey);
          const reason = invalidReason(filter);
          const compatibleWidgets = scope === 'dashboard'
            ? getDashboardFilterImpactedWidgets(payload, widgets, { ...filter, targetMode: 'compatible' })
            : [];
          return (
            <DashboardFilterRuleEditor
              key={filter.id}
              scope={scope}
              filter={filter}
              context={context}
              sourceOptions={filterSourceOptions}
              compatibleWidgets={compatibleWidgets}
              reason={reason}
              onPatch={(patch) => updateFilter(filter.id, patch)}
              onSourceChange={(sourceTableKey) => updateFilterSource(filter, sourceTableKey)}
              onFieldChange={(field) => updateFilterField(filter, field)}
              onOperatorChange={(operator) => updateFilterOperator(filter, operator)}
              onDelete={() => setActiveFilters((current) => current.filter((item) => item.id !== filter.id))}
            />
          );
        }) : (
          <div className="filter-empty">
            <IconFilter />
            <strong>暂无筛选规则</strong>
            <span>{scope === 'dashboard'
              ? '添加一条规则后，选择数据源、字段和作用范围。'
              : '添加一条规则后，预览与导出会按当前数据源字段过滤。'}</span>
          </div>
        )}
      </div>
      <div className="filter-actions">
        <Button
          icon={<IconPlus />}
          theme="solid"
          onClick={() => {
            const sourceTableKey = scope === 'dashboard' ? defaultFilterTableKey : tableKey;
            const context = getFilterTableContext(payload, sourceTableKey);
            const defaults = getFilterFieldDefaults(context);
            setActiveFilters((current) => [...current, {
              ...createFilterRule(defaults.field),
              sourceTableKey: sourceTableKey || undefined,
              ...defaults,
            }]);
          }}
          disabled={!defaultFilterTableKey && !columns.length}
        >
          添加条件
        </Button>
        {scope === 'dashboard' && (
          <Button
            onClick={() => setActiveFilters((current) => current.filter((filter) => !invalidVisibleFilters.some((invalid) => invalid.id === filter.id)))}
            disabled={!invalidVisibleFilters.length}
          >
            移除失效
          </Button>
        )}
        <Button onClick={() => setActiveFilters([])} disabled={!activeFilters.length}>清空筛选</Button>
      </div>
      {scope === 'table' && (
        <>
          <div className="table-preview-toolbar">
            <div>
              <strong>数据预览</strong>
              <span>
                每页 {pageSize} 行、前 {visibleSourcePreviewColumns.length} 个字段；
                导出包含全部 {sourcePreviewColumns.length} 个字段
              </span>
            </div>
            <div className="table-preview-actions">
              <Button
                theme="solid"
                loading={exportRequest.active}
                title={range.title}
                disabled={!preview?.filteredRows}
                onClick={() => void exportSourceRows()}
              >
                {range.label}
              </Button>
            </div>
          </div>
          <QueryOperationFeedback query={sourceQuery} compact />
          <ExportOperationFeedback request={exportRequest} onRetry={exportSourceRows} compact />
          {preview && preview.filteredRows > 0 && <TablePaginationControls pageIndex={pageIndex} pageSize={pageSize}
            filteredRows={preview.filteredRows} onPageIndexChange={setPageIndex} onPageSizeChange={setPageSize} />}
          {sourceQuery.loading && !sourceQuery.result ? (
            <div className="filter-empty loading-feedback"><strong>正在加载数据预览…</strong></div>
          ) : preview?.rows.length ? (
            <div className="relationship-preview-table">
              <table>
                <thead>
                  <tr>
                    {visibleSourcePreviewColumns.map((column) => <th key={column}>{column}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {visibleSourcePreviewColumns.map((column) => (
                        <td key={column}>{String(row[column] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : preview ? (
            <div className="filter-empty">
              <IconFilter />
              <strong>当前条件没有匹配记录</strong>
              <span>调整或清空筛选后，预览和导出会自动刷新。</span>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
