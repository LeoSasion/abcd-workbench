import { useEffect, useMemo, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconFilter, IconPlus } from '@douyinfe/semi-icons';

import { findTableModule, inferDimensionColumns } from './dashboardModel';
import { getDashboardFilterImpactedWidgets, getDashboardWidgetTableKeys } from './dashboardWidgetModel';
import { exportDetailCsv } from './detailCsvExport';
import { DashboardFilterRuleEditor } from './DashboardFilterRuleEditor';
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
import {
  DEFAULT_TABLE_QUERY_PAGE_SIZE,
  TABLE_QUERY_EXPORT_LIMIT,
  useTableQueryResult,
} from './useTableQueryResult';

const SOURCE_PREVIEW_COLUMN_LIMIT = 12;

function getFilterTableContext(payload: DashboardDataPayload, tableKey: string) {
  const rawColumns = tableKey ? payload.tableColumns[tableKey] ?? [] : [];
  const configuredFilterColumns = tableKey
    ? getTableFieldConfigs(payload, tableKey).filter((field) => field.filterable).map((field) => field.name)
    : [];
  const calculatedFieldConfigs = tableKey ? getCalculatedFieldsForTable(payload, tableKey, false) : [];
  const calculatedColumnNames = calculatedFieldConfigs.map((field) => field.name);
  const columns = uniqueFieldNames([
    ...(configuredFilterColumns.length ? configuredFilterColumns : rawColumns),
    ...calculatedColumnNames,
  ]);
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
  const [quickDateField, setQuickDateField] = useState('');
  const [quickDateTableKey, setQuickDateTableKey] = useState('');
  const [tableFilters, setTableFilters] = useState<DashboardFilterRule[]>([]);
  const activeFilters = scope === 'table' ? tableFilters : filters;
  const setActiveFilters = scope === 'table' ? setTableFilters : setFilters;
  const exportRequest = useOperationRequest('source-export');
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
  const visibleFilters = scope === 'dashboard'
    ? activeFilters
    : activeFilters.filter((filter) => columns.includes(filter.field));
  const invalidReason = (filter: DashboardFilterRule): string => {
    if (scope !== 'dashboard') return filter.field && !columns.includes(filter.field) ? '字段不在当前数据源中' : '';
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
  const invalidVisibleFilters = visibleFilters.filter((filter) => Boolean(invalidReason(filter)));
  const sourcePreviewFilters = useMemo(
    () => visibleFilters.filter((filter) => filter.enabled && filter.field && columns.includes(filter.field)),
    [columns, visibleFilters],
  );
  const sourceQuery = useTableQueryResult(payload, useMemo<TableQueryRequest | null>(() => (
    scope === 'table' && tableKey && visibleSourcePreviewColumns.length ? {
      mode: 'detail',
      tableKey,
      columns: visibleSourcePreviewColumns,
      filters: sourcePreviewFilters,
      sort: [],
      search: '',
      limit: DEFAULT_TABLE_QUERY_PAGE_SIZE,
      offset: 0,
    } : null
  ), [scope, sourcePreviewFilters, tableKey, visibleSourcePreviewColumns]));

  const updateFilter = (id: string, patch: Partial<DashboardFilterRule>) => {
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
  const applyQuickDateFilter = (value: (typeof QUICK_DATE_FILTER_OPTIONS)[number]['value']) => {
    if (!selectedQuickDateField) {
      Toast.warning('当前数据源未识别到时间字段');
      return;
    }
    const [start, end] = getQuickDateRange(value);
    const label = QUICK_DATE_FILTER_OPTIONS.find((option) => option.value === value)?.label ?? '时间范围';
    setActiveFilters((current) => {
      const next = current.filter((filter) => !(
        filter.sourceTableKey === quickDateSourceKey
        && filter.field === selectedQuickDateField
        && filter.operator === 'between'
        && filter.targetMode !== 'selected'
      ));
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
    if (!tableKey || !sourcePreviewColumns.length) {
      Toast.warning('当前数据源没有可导出的字段');
      return;
    }
    return exportDetailCsv(exportRequest, payload, {
      tableKey,
      columns: sourcePreviewColumns,
      filters: sourcePreviewFilters,
      sort: [],
      search: '',
    }, {
      fileName: `${tableModule?.name ?? tableKey}_数据`,
      success: (count) => `已导出 ${count} 行、${sourcePreviewColumns.length} 个字段`,
      failure: '导出数据源失败',
      truncated: `；结果超过 ${TABLE_QUERY_EXPORT_LIMIT} 行，仅导出前 ${TABLE_QUERY_EXPORT_LIMIT} 行`,
    });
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
            <span>快速生成“介于”日期范围，适合按月份、近 7 天或近 30 天查看看板。</span>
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
        {visibleFilters.length ? visibleFilters.map((filter) => {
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
                显示前 {DEFAULT_TABLE_QUERY_PAGE_SIZE} 行、前 {visibleSourcePreviewColumns.length} 个字段；
                导出包含全部 {sourcePreviewColumns.length} 个字段
              </span>
            </div>
            <div className="table-preview-actions">
              <Button
                theme="solid"
                loading={exportRequest.status === 'running' || exportRequest.status === 'canceling'}
                disabled={!sourcePreviewColumns.length}
                onClick={() => void exportSourceRows()}
              >
                导出 CSV
              </Button>
            </div>
          </div>
          <QueryOperationFeedback query={sourceQuery} compact />
          <ExportOperationFeedback request={exportRequest} onRetry={exportSourceRows} compact />
          {sourceQuery.loading && !sourceQuery.result ? (
            <div className="filter-empty loading-feedback"><strong>正在加载数据预览…</strong></div>
          ) : sourceQuery.result?.rows.length ? (
            <div className="relationship-preview-table">
              <table>
                <thead>
                  <tr>
                    {visibleSourcePreviewColumns.map((column) => <th key={column}>{column}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {sourceQuery.result.rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {visibleSourcePreviewColumns.map((column) => (
                        <td key={column}>{String(row[column] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : !sourceQuery.error ? (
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
