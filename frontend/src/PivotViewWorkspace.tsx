import { useViewDraftReceipt, type SaveViewConfig } from './useViewDraftReceipt';
import { useStudio } from './InterfaceMode';
import { useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Switch from '@douyinfe/semi-ui/lib/es/switch';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  IconArrowDown,
  IconArrowUp,
  IconClose,
  IconCopyStroked,
  IconDeleteStroked,
  IconDownload,
  IconEdit,
  IconMoreStroked,
  IconPlus,
  IconSaveStroked,
} from '@douyinfe/semi-icons';
import { AssetOriginBadge } from './AssetOriginBadge';
import { DashboardDrilldownPanel } from './DashboardDrilldownPanel';
import type { DashboardDrilldownState } from './DashboardDrilldownPanel';
import { DisclosureMenu } from './DisclosureMenu';
import { useCsvDelivery } from './CsvHandoff';
import { useOperationRequest } from './useOperationRequest';
import { findTableModule, formatCompactNumber } from './dashboardModel';
import { ExportOperationFeedback, QueryOperationFeedback } from './OperationFeedback';
import {
  buildPivotCellFilters,
  getPivotFieldOptions,
  getPivotFieldPresentation,
  getPivotValueLabel,
  isPivotTimeField,
  normalizePivotDefinition,
  pivotAggregationNeedsNumericField,
  pivotFieldIssue,
  pivotValueBasis,
  updatePivotValue,
  PIVOT_AGGREGATION_OPTIONS,
  PIVOT_MAX_ROW_FIELDS,
  PIVOT_MAX_VALUES,
  PIVOT_TIME_GRAIN_OPTIONS,
  PIVOT_VALUE_FORMAT_OPTIONS,
} from './pivotModel';
import { PivotTable } from './PivotTable';
import { getCalculatedFieldsForTable } from './tableFieldModel';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  NavigationModule,
  PivotValueAggregation,
  PivotViewDefinition,
  PivotViewValue,
  TableQueryGroupField,
  TableViewConfig,
} from './types';
import { dashboardDataRevision } from './dashboardMetricValue';
import { exportPivotCsv } from './pivotCsvExport';
import { usePivotTableData } from './usePivotTableData';
import { RepairSearchColumns, ViewSearchConditions } from './ViewSearchConditions';
import type { ViewDrafts } from './viewDrafts';
import { getViewColumns, getViewFilters, getViewSearch, getViewSearchScope, searchFieldIssue, type SearchScope } from './viewModel';
import { renderTabList } from './renderTabList';
import { getVirtualViewport } from './viewportFloor';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
import { ViewDraftFilterEditor } from './ViewDraftFilterEditor';

type PivotConfigTab = 'rows' | 'columns' | 'values' | 'filters' | 'display';

export type PivotViewWorkspaceProps = {
  viewDrafts?: ViewDrafts;
  onInspectRelation?: (key: string) => void;
  payload: DashboardDataPayload;
  view: TableViewConfig;
  readOnly?: boolean;
  onRename: (view: TableViewConfig) => void;
  onDuplicate: (view: TableViewConfig) => void;
  onAddToDashboard: (view: TableViewConfig, widgetType: 'table' | 'pivot', columnCount: number) => void;
  onSaveConfig: SaveViewConfig;
  onDelete: (view: TableViewConfig) => void;
  onSaveDrilldownView: (module: NavigationModule, config: Record<string, unknown>, name: string) => void;
};

export function viewActionsMenu(
  view: TableViewConfig,
  onRename: PivotViewWorkspaceProps['onRename'],
  onDuplicate: PivotViewWorkspaceProps['onDuplicate'],
  onDelete: PivotViewWorkspaceProps['onDelete'],
) {
  return <DisclosureMenu className="topbar-more-menu workspace-more-menu" label="打开视图更多操作" title="视图更多操作" summary={<><IconMoreStroked /><span>更多</span></>}>
    <button type="button" onClick={() => onRename(view)}><IconEdit /><span>重命名</span></button>
    <button type="button" onClick={() => onDuplicate(view)}><IconCopyStroked /><span>复制视图</span></button>
    <button type="button" className="danger" onClick={() => onDelete(view)}><IconDeleteStroked /><span>删除视图</span></button>
  </DisclosureMenu>;
}

function moveItem<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length || from === to) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

export function PivotViewWorkspace({
  payload,
  view, viewDrafts,
  readOnly = false,
  onRename,
  onDuplicate,
  onAddToDashboard,
  onSaveConfig,
  onDelete,
  onSaveDrilldownView,
}: PivotViewWorkspaceProps) {
  const { allFields, fieldLabels } = useMemo(() => getPivotFieldPresentation(payload, view.tableKey), [payload, view.tableKey]);
  const { dimensionFields, measureFields, suggestedMeasure } = useMemo(() => getPivotFieldOptions(payload, view.tableKey), [payload, view.tableKey]);
  const calculatedFieldConfigs = useMemo(
    () => getCalculatedFieldsForTable(payload, view.tableKey, false),
    [payload, view.tableKey],
  );
  const sampleRows = payload.tableData[view.tableKey] ?? [];
  const studio = useStudio();
  const savedDefinition = useMemo(() => normalizePivotDefinition(view, payload), [payload, view]);
  const savedFilters = useMemo(() => getViewFilters(view, allFields, true), [allFields, view]);
  const savedSearch = useMemo(() => ({ search: getViewSearch(view), ...getViewSearchScope(view) }), [view]);
  const savedSignature = useMemo(
    () => JSON.stringify({ pivot: savedDefinition, filters: savedFilters, ...savedSearch }),
    [savedDefinition, savedFilters, savedSearch],
  );
  const [initial] = useState(() => viewDrafts?.initial(view) ?? view);
  const [draftDefinition, setDraftDefinition] = useState<PivotViewDefinition>(() => normalizePivotDefinition(initial, payload));
  const [draftFilters, setDraftFilters] = useState<DashboardFilterRule[]>(() => getViewFilters(initial, allFields, true));
  const [configTab, setConfigTab] = useState<PivotConfigTab>('rows');
  const [configOpen, setConfigOpen] = useState(() => !readOnly && (typeof window === 'undefined' || getVirtualViewport().virtualWidth >= 1280));
  const [drilldown, setDrilldown] = useState<DashboardDrilldownState | null>(null);
  const viewFilters = draftFilters;
  const [searchScope, setScope] = useState<SearchScope & { search?: string }>(() => ({
    search: getViewSearch(initial), ...getViewSearchScope(initial),
  }));
  const issue = searchFieldIssue(allFields, searchScope.searchColumns)
    ?? pivotFieldIssue(draftDefinition, viewFilters, allFields, dimensionFields, measureFields);
  const dataRevision = useMemo(() => dashboardDataRevision(payload), [payload]);
  const query = usePivotTableData(payload, issue ? '' : view.tableKey, draftDefinition, viewFilters, searchScope.search ?? '', dataRevision, searchScope);
  const draftSignature = useMemo(
    () => JSON.stringify({ pivot: draftDefinition, filters: viewFilters, ...searchScope }),
    [draftDefinition, viewFilters, searchScope],
  );
  const draftConfig = useMemo(() => ({
    ...view.config, analysisType: 'pivot', columns: getViewColumns(view, allFields), filters: viewFilters, sort: {},
    ...searchScope, rowHeight: view.config.rowHeight ?? 'standard', pivot: draftDefinition,
  }), [view, allFields, viewFilters, draftDefinition, searchScope]);
  const { savingConfig, save, hasDraftChanges } = useViewDraftReceipt({
    view, viewDrafts, draftConfig,
    onSaveConfig,
    savedSignature,
    sourceSignature: view.viewKey,
    views: payload.config.tableViews,
    draftSignature,
    reload: () => {
      resetDraftConfig();
      setConfigTab('rows');
      setDrilldown(null);
    },
  });
  useEffect(() => { setDrilldown(null); }, [draftSignature]);
  const exportRequest = useCsvDelivery(useOperationRequest('view-export'));
  const [packaged, setPackaged] = useState(false);
  useEffect(() => exportRequest.abandon, [exportRequest.abandon, draftSignature, query.result?.queryVersion, view.name]);
  const activeFilterCount = viewFilters.filter((filter) => filter.enabled).length;
  const totalRows = query.result?.totalRows ?? payload.summary.tableCounts[view.tableKey] ?? 0;
  const filteredRows = query.result?.filteredRows ?? 0;
  const tableModule = findTableModule(payload, view.tableKey);

  // 单选在选中时同步更新草稿。等菜单动画结束才更新会让快速保存沿用旧口径。
  function updateDefinition(patch: Partial<PivotViewDefinition>) {
    setDraftDefinition((current) => ({ ...current, ...patch }));
  }

  function availableDimension(excluded: string[]): string {
    return dimensionFields.find((field) => !excluded.includes(field)) ?? '';
  }

  function updateRowGroup(index: number, patch: Partial<TableQueryGroupField>) {
    setDraftDefinition((current) => ({
      ...current,
      rows: current.rows.map((group, groupIndex) => {
        if (groupIndex !== index) return group;
        const next = { ...group, ...patch };
        if (patch.field && !isPivotTimeField(payload, view.tableKey, patch.field)) delete next.timeGrain;
        return next;
      }),
    }));
  }

  function addRowGroup() {
    const used = [...draftDefinition.rows.map((group) => group.field), ...draftDefinition.columns.map((group) => group.field)];
    const field = availableDimension(used);
    if (!field) {
      Toast.warning('没有更多可用维度');
      return;
    }
    updateDefinition({ rows: [...draftDefinition.rows, { field }] });
  }

  function removeRowGroup(index: number) {
    if (draftDefinition.rows.length <= 1) {
      Toast.warning('透视表至少需要一个行维度');
      return;
    }
    updateDefinition({ rows: draftDefinition.rows.filter((_, groupIndex) => groupIndex !== index) });
  }

  function setColumnField(field: string) {
    if (!field) {
      updateDefinition({ columns: [] });
      return;
    }
    updateDefinition({ columns: [{ field }] });
  }

  function updateValue(index: number, patch: Partial<PivotViewValue>) {
    setDraftDefinition((current) => ({
      ...current,
      values: current.values.map((value, valueIndex) => valueIndex === index ? updatePivotValue(value, patch, fieldLabels) : value),
    }));
  }

  function updateValueAggregation(index: number, aggregation: PivotValueAggregation) {
    const current = draftDefinition.values[index];
    const needsNumericField = pivotAggregationNeedsNumericField(aggregation);
    const fieldOptions = needsNumericField ? measureFields : allFields;
    const field = aggregation === 'count' ? '' : fieldOptions.includes(current.field) ? current.field
      : needsNumericField ? suggestedMeasure : fieldOptions[0] ?? '';
    if (aggregation !== 'count' && !fieldOptions.length) {
      Toast.warning(needsNumericField ? '当前数据源没有可聚合的数值字段' : '当前数据源没有可用字段');
      return;
    }
    updateValue(index, {
      aggregation,
      field,
      decimalPlaces: aggregation.includes('count') ? 0 : current.decimalPlaces || 2,
    });
  }

  function addValue() {
    const aggregation: PivotValueAggregation = measureFields.length ? 'sum' : 'count';
    const nextIndex = draftDefinition.values.length + 1;
    updateDefinition({
      values: [...draftDefinition.values, {
        id: `pivot-value-${nextIndex}-${Date.now()}`,
        field: suggestedMeasure,
        aggregation,
        label: getPivotValueLabel(aggregation, fieldLabels[suggestedMeasure] ?? suggestedMeasure),
        labelMode: 'auto',
        valueFormat: aggregation === 'count' ? 'plain' : 'auto',
        decimalPlaces: aggregation === 'count' ? 0 : 2,
      }],
    });
  }

  function resetDraftConfig() {
    setScope(savedSearch);
    setDraftDefinition(savedDefinition);
    setDraftFilters(savedFilters);
  }

  function saveDraftConfig() {
    if (!query.result || issue) return;
    if (!draftDefinition.rows.length || !draftDefinition.values.length) {
      Toast.warning('至少配置一个行维度和一个值');
      return;
    }
    return save();
  }

  async function exportPivotResult(bundle = packaged) {
    if (!query.result || !query.mainRequest || !query.matrix.rows.length) {
      Toast.warning('当前没有可导出的透视结果');
      return;
    }
    setPackaged(bundle);
    const outcome = await exportPivotCsv(exportRequest, payload, query.mainRequest, query.result, draftDefinition,
      query.matrix, fieldLabels, view.name, query.operation?.finishedAt, bundle);
    if (outcome === 'stale') query.retry();
  }

  function openCellDrilldown(row?: Parameters<NonNullable<React.ComponentProps<typeof PivotTable>['onCellClick']>>[0], column?: Parameters<NonNullable<React.ComponentProps<typeof PivotTable>['onCellClick']>>[1]) {
    if (!query.result?.sourceVersion) return;
    setDrilldown({
      sourceVersion: query.result.sourceVersion,
      sourceSearch: searchScope.search,
      sourceSearchScope: searchScope,
      widget: {
        id: `pivot-view-${view.viewKey}`,
        type: 'pivot',
        title: view.name,
        tableKey: view.tableKey,
        dataMode: 'table',
        filters: viewFilters,
        aggregation: 'count',
        drillDown: true,
      },
      pointFilters: buildPivotCellFilters({
        ...draftDefinition, rows: row ? draftDefinition.rows : [], columns: column ? draftDefinition.columns : [],
      }, row?.rawValues ?? [], column?.rawValue),
      openedAt: Date.now(),
    });
  }

  const usedDimensionFields = [...draftDefinition.rows.map((group) => group.field), ...draftDefinition.columns.map((group) => group.field)];
  const saveButton = <Button icon={<IconSaveStroked />} theme="solid" loading={savingConfig} disabled={!hasDraftChanges || !query.result} onClick={saveDraftConfig}>保存配置</Button>;
  return (
    <section className="source-workspace view-workspace pivot-view-workspace" {...(savingConfig ? { inert: '', 'aria-busy': true } : {})}>
      <div className="workspace-toolbar">
        <div className="toolbar-title">
          <span>透视视图</span>
          <h1>{view.name}</h1>
        </div>
        <div className="toolbar-actions">
          {!readOnly && <Button
            className={configOpen ? 'view-config-toggle active' : 'view-config-toggle'}
            icon={<IconEdit />}
            aria-expanded={configOpen}
            aria-controls="pivot-config-inspector"
            onClick={() => setConfigOpen((value) => !value)}
          >
            透视配置
          </Button>}
          {!readOnly && <Button
            icon={<IconPlus />}
            onClick={() => onAddToDashboard(view, 'pivot', allFields.length)}
            disabled={hasDraftChanges || !query.result}
            title={hasDraftChanges ? '请先保存当前透视配置，再加入仪表盘' : '把当前透视视图加入仪表盘'}
          >
            加入仪表盘
          </Button>}
          {!readOnly && saveButton}
          {!readOnly && viewActionsMenu(view, onRename, onDuplicate, onDelete)}
        </div>
      </div>
      <WorkspaceContextStrip
        className="view-context-strip"
        ariaLabel="透视视图摘要"
        summary={[
          { label: '源表', value: formatCompactNumber(totalRows) },
          { label: '匹配', value: query.result ? formatCompactNumber(filteredRows) : '—' },
          { label: '行/列', value: `${draftDefinition.rows.length}/${draftDefinition.columns.length}` },
          { label: '值', value: draftDefinition.values.length },
          { label: '筛选', value: activeFilterCount },
        ]}
      >
        <Tag className="bi-info-tag">{tableModule?.name ?? view.tableKey}</Tag>
        <Tag className="bi-info-tag">透视表</Tag>
        {view.tagName && <Tag className="bi-info-tag" color="green">{view.tagName}</Tag>}
        <AssetOriginBadge createdBy={view.createdBy} />
        {hasDraftChanges && viewDrafts && <span className="workspace-context-description">草稿仅保留在当前标签页</span>}
      </WorkspaceContextStrip>
      <div className={`view-workbench pivot-workbench ${configOpen ? 'config-open' : 'config-closed'}`}>
        <div className="view-data-pane pivot-data-pane">
          <div className="table-preview-toolbar view-preview-toolbar">
            <div className="view-preview-title">
              <strong>透视结果</strong>
              <span>{query.result ? formatCompactNumber(filteredRows) + ' 条匹配记录 · ' + query.matrix.rows.length + ' 个行组合'
                  : issue ? '等待修复' : query.loading ? '正在核对分组与合计' : '未取得结果'}</span>
            </div>
            <div className="table-preview-actions">
              {studio && !readOnly && draftDefinition.rows.length === 1 && draftDefinition.columns.length === 1 &&
                <Button size="small" onClick={() => updateDefinition({ rows: draftDefinition.columns, columns: draftDefinition.rows })}>行列互换</Button>}
              <button
                type="button"
                className="table-action-button primary"
                disabled={exportRequest.active || !query.result || !query.matrix.rows.length}
                title="导出当前透视矩阵"
                onClick={() => void exportPivotResult(false)}
              >
                <IconDownload />
                <span>导出</span>
              </button>
              <button type="button" className="table-action-button"
                disabled={exportRequest.active || !query.result || !query.matrix.rows.length}
                title="下载当前矩阵、未按显示精度舍入的复算值和交接说明（ZIP）"
                onClick={() => void exportPivotResult(true)}>下载交接包</button>
            </div>
          </div>
          <ViewSearchConditions scope={searchScope} onChange={setScope} />
          {issue && <div className="view-field-issue" role="alert">
            <span>{issue.message} 已暂停计算。</span>
            {issue.tab === 'search' ? <RepairSearchColumns columns={allFields} scope={searchScope} onChange={setScope} />
              : !readOnly && <Button size="small" onClick={() => { setConfigTab(issue.tab); setConfigOpen(true); }}>检查配置</Button>}
          </div>}
          <QueryOperationFeedback query={query} />
          <ExportOperationFeedback request={exportRequest} onRetry={() => void exportPivotResult()} />
          {!issue && !query.error && <PivotTable
            definition={draftDefinition}
            matrix={query.matrix}
            loading={query.loading}
            dimensionLabels={fieldLabels}
            onCellClick={query.hasPreviousResult ? undefined : openCellDrilldown}
            onTotalClick={studio && !query.hasPreviousResult ? openCellDrilldown : undefined}
          />}
          <DashboardDrilldownPanel inline={studio} key={drilldown?.openedAt}
            dataRevision={dataRevision}
            drilldown={drilldown}
            payload={payload}
            filters={[]}
            onClose={() => setDrilldown(null)}
            onRefreshSource={query.retry}
            onSaveDrilldownView={onSaveDrilldownView}
            readOnly={readOnly}
          />
        </div>
        {!readOnly && <aside id="pivot-config-inspector" className="view-config-panel pivot-config-panel" aria-label="透视配置">
          <div className="view-config-inspector-head">
            <div>
              <strong>透视配置</strong>
              <span>行、列、值与筛选</span>
            </div>
            <div className="view-config-head-actions">
              {hasDraftChanges && <Tag color="orange">未保存</Tag>}
              <Button theme="borderless" icon={<IconClose />} aria-label="关闭透视配置" title="关闭透视配置" onClick={() => setConfigOpen(false)} />
            </div>
          </div>
          {renderTabList('pivot-config', '透视配置类型', [
            ['rows', <>行 <span>{draftDefinition.rows.length}</span></>],
            ['columns', <>列 <span>{draftDefinition.columns.length}</span></>],
            ['values', <>值 <span>{draftDefinition.values.length}</span></>],
            ['filters', <>筛选 <span>{activeFilterCount}</span></>],
            ['display', '显示'],
          ], configTab, setConfigTab, 'view-config-tabs pivot-config-tabs')}
          <div className="view-config-body pivot-config-body">
            {configTab === 'rows' && (
              <section id="pivot-config-panel-rows" className="view-config-section" role="tabpanel" aria-labelledby="pivot-config-tab-rows">
                <div className="view-config-section-head"><strong>行维度</strong><span>最多 {PIVOT_MAX_ROW_FIELDS} 个</span></div>
                <div className="pivot-config-list">
                  {draftDefinition.rows.map((group, index) => (
                    <div className="pivot-config-item" key={`${group.field}-${index}`}>
                      <div className="pivot-config-item-head"><span>第 {index + 1} 层</span><div>
                        <Button size="small" theme="borderless" icon={<IconArrowUp />} disabled={!index} aria-label="上移行维度" title="上移" onClick={() => updateDefinition({ rows: moveItem(draftDefinition.rows, index, index - 1) })} />
                        <Button size="small" theme="borderless" icon={<IconArrowDown />} disabled={index === draftDefinition.rows.length - 1} aria-label="下移行维度" title="下移" onClick={() => updateDefinition({ rows: moveItem(draftDefinition.rows, index, index + 1) })} />
                        <Button size="small" theme="borderless" type="danger" icon={<IconDeleteStroked />} aria-label="删除行维度" title="删除" onClick={() => removeRowGroup(index)} />
                      </div></div>
                      <Select
                        value={group.field}
                        className="ui-control-full-width"
                        optionList={dimensionFields.map((field) => ({ label: fieldLabels[field] ?? field, value: field, disabled: usedDimensionFields.includes(field) && field !== group.field }))}
                        onSelect={(value) => updateRowGroup(index, { field: String(value) })}
                      />
                      {isPivotTimeField(payload, view.tableKey, group.field) && (
                        <Select
                          value={group.timeGrain ?? ''}
                          className="ui-control-full-width"
                          optionList={[{ label: '原始值', value: '' }, ...PIVOT_TIME_GRAIN_OPTIONS]}
                          onSelect={(value) => updateRowGroup(index, { timeGrain: String(value) as TableQueryGroupField['timeGrain'] || undefined })}
                        />
                      )}
                    </div>
                  ))}
                </div>
                <Button size="small" icon={<IconPlus />} onClick={addRowGroup} disabled={draftDefinition.rows.length >= PIVOT_MAX_ROW_FIELDS}>添加行维度</Button>
              </section>
            )}
            {configTab === 'columns' && (
              <section id="pivot-config-panel-columns" className="view-config-section" role="tabpanel" aria-labelledby="pivot-config-tab-columns">
                <div className="view-config-section-head"><strong>列维度</strong><span>可选 1 个</span></div>
                <label className="view-config-field">
                  <span>字段</span>
                  <Select
                    value={draftDefinition.columns[0]?.field ?? ''}
                    className="ui-control-full-width"
                    optionList={[{ label: '不使用列维度', value: '' }, ...dimensionFields.map((field) => ({ label: fieldLabels[field] ?? field, value: field, disabled: draftDefinition.rows.some((group) => group.field === field) }))]}
                    onSelect={(value) => setColumnField(String(value))}
                  />
                </label>
                {draftDefinition.columns[0] && isPivotTimeField(payload, view.tableKey, draftDefinition.columns[0].field) && (
                  <label className="view-config-field">
                    <span>时间粒度</span>
                    <Select
                      value={draftDefinition.columns[0].timeGrain ?? ''}
                      className="ui-control-full-width"
                      optionList={[{ label: '原始值', value: '' }, ...PIVOT_TIME_GRAIN_OPTIONS]}
                      onSelect={(value) => updateDefinition({ columns: [{ ...draftDefinition.columns[0], timeGrain: String(value) as TableQueryGroupField['timeGrain'] || undefined }] })}
                    />
                  </label>
                )}
              </section>
            )}
            {configTab === 'values' && (
              <section id="pivot-config-panel-values" className="view-config-section" role="tabpanel" aria-labelledby="pivot-config-tab-values">
                <div className="view-config-section-head"><strong>值</strong><span>最多 {PIVOT_MAX_VALUES} 个</span></div>
                <div className="pivot-config-list">
                  {draftDefinition.values.map((value, index) => {
                    const selectableFields = pivotAggregationNeedsNumericField(value.aggregation) ? measureFields : allFields;
                    return (
                      <div className="pivot-config-item pivot-value-config-item" key={value.id}>
                        <div className="pivot-config-item-head"><span>值 {index + 1}</span>
                          <Button size="small" theme="borderless" type="danger" icon={<IconDeleteStroked />} disabled={draftDefinition.values.length <= 1} aria-label="删除值" title="删除" onClick={() => updateDefinition({ values: draftDefinition.values.filter((_, valueIndex) => valueIndex !== index) })} />
                        </div>
                        <div className="pivot-control-grid">
                          <label><span>汇总方式</span><Select value={value.aggregation} className="ui-control-full-width" optionList={PIVOT_AGGREGATION_OPTIONS.map((option) => ({ ...option, disabled: pivotAggregationNeedsNumericField(option.value) && !measureFields.length }))} onSelect={(next) => updateValueAggregation(index, next as PivotValueAggregation)} /></label>
                          <label><span>字段</span><Select placeholder="请选择字段" value={value.aggregation === 'count' ? '' : value.field || undefined} disabled={value.aggregation === 'count'} className="ui-control-full-width" optionList={value.aggregation === 'count' ? [{ label: '全部记录', value: '' }] : selectableFields.map((field) => ({ label: fieldLabels[field] ?? field, value: field }))} onSelect={(field) => updateValue(index, { field: String(field) })} /></label>
                        </div>
                        <label className="pivot-control-label"><span>名称</span><Input value={value.label}
                          onChange={(label) => updateValue(index, { label, labelMode: 'manual' })}
                          onBlur={() => { if (!value.label.trim()) updateValue(index, { labelMode: 'auto' }); }}
                        /></label>
                        <div className="pivot-value-basis">
                          <span>{pivotValueBasis(value)}</span>
                          {value.labelMode !== 'auto' && <Button size="small" theme="borderless" onClick={() => updateValue(index, { labelMode: 'auto' })}>恢复自动名称</Button>}
                        </div>
                        <div className="pivot-control-grid">
                          <label><span>格式</span><Select value={value.valueFormat} className="ui-control-full-width" optionList={PIVOT_VALUE_FORMAT_OPTIONS} onSelect={(format) => updateValue(index, { valueFormat: format as PivotViewValue['valueFormat'] })} /></label>
                          <label><span>小数位</span><Select value={value.decimalPlaces} className="ui-control-full-width" optionList={[0, 1, 2, 3, 4, 5, 6].map((places) => ({ label: String(places), value: places }))} onSelect={(places) => updateValue(index, { decimalPlaces: Number(places) })} /></label>
                        </div>
                      </div>
                    );
                  })}
                </div>
                <Button size="small" icon={<IconPlus />} onClick={addValue} disabled={draftDefinition.values.length >= PIVOT_MAX_VALUES}>添加值</Button>
              </section>
            )}
            {configTab === 'filters' && (
              <section id="pivot-config-panel-filters" className="view-config-section" role="tabpanel" aria-labelledby="pivot-config-tab-filters">
                <div className="view-config-section-head"><strong>筛选规则</strong><span>{activeFilterCount} 启用 / {viewFilters.length} 条</span></div>
                <ViewDraftFilterEditor
                  draftFilters={draftFilters}
                  setDraftFilters={setDraftFilters}
                  columns={allFields}
                  sampleRows={sampleRows}
                  calculatedFieldConfigs={calculatedFieldConfigs}
                  getDefaultField={() => dimensionFields[0] ?? allFields[0] ?? ''}
                  deleteLabel="删除透视筛选条件"
                  emptyMessage="当前透视视图没有筛选条件"
                />
              </section>
            )}
            {configTab === 'display' && (
              <section id="pivot-config-panel-display" className="view-config-section" role="tabpanel" aria-labelledby="pivot-config-tab-display">
                <div className="view-config-section-head"><strong>显示</strong><span>排序与总计</span></div>
                <label className="view-config-field"><span>按首个值排序</span><Select value={draftDefinition.sortDirection} className="ui-control-full-width" optionList={[{ label: '从高到低', value: 'desc' }, { label: '从低到高', value: 'asc' }]} onSelect={(direction) => updateDefinition({ sortDirection: direction as 'asc' | 'desc' })} /></label>
                <div className="pivot-switch-row"><span><strong>行总计</strong><em>列维度存在时，在右侧显示每行总计</em></span><Switch aria-label="显示行总计" checked={draftDefinition.showRowTotals} disabled={!draftDefinition.columns.length} onChange={(checked) => updateDefinition({ showRowTotals: checked })} /></div>
                <div className="pivot-switch-row"><span><strong>列总计</strong><em>在矩阵底部显示整体总计</em></span><Switch aria-label="显示列总计" checked={draftDefinition.showColumnTotals} onChange={(checked) => updateDefinition({ showColumnTotals: checked })} /></div>
              </section>
            )}
          </div>
          <div className="view-config-footer">
            <Button onClick={resetDraftConfig} disabled={!hasDraftChanges}>还原</Button>
            {saveButton}
          </div>
        </aside>}
      </div>
    </section>
  );
}
