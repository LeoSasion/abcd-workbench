import { useDeferredValue, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  IconClose,
  IconCopyStroked,
  IconDeleteStroked,
  IconDownload,
  IconEdit,
  IconHandle,
  IconMoreStroked,
  IconPlus,
  IconSaveStroked,
} from '@douyinfe/semi-icons';
import { AssetOriginBadge } from './AssetOriginBadge';
import { findTableModule, formatCompactNumber, inferDimensionColumns } from './dashboardModel';
import {
  fieldProfileTypeLabel,
  getFieldProfilesForTable,
  getFieldSemanticsForTable,
  getFieldValueProfile,
  relationshipFieldSemantic,
} from './fieldSemantics';
import { exportDetailCsv } from './detailCsvExport';
import { DisclosureMenu } from './DisclosureMenu';
import {
  getCalculatedFieldsForTable,
  getFieldConfigMap,
  getFieldLabel,
  uniqueFieldNames,
} from './tableFieldModel';
import { TablePaginationControls } from './TablePaginationControls';
import { ExportOperationFeedback, QueryOperationFeedback } from './OperationFeedback';
import { isActiveOperationStatus } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { useViewDraftReceipt } from './useViewDraftReceipt';
import { getPayloadRequestScopeKey } from './workspaceClient';
import type {
  DashboardDataPayload,
  TableQueryRequest,
  TableViewConfig,
} from './types';
import { TABLE_QUERY_EXPORT_LIMIT, usePaginatedTableQuery } from './useTableQueryResult';
import { getViewColumns, getViewFilters, getViewSearch, getViewSort } from './viewModel';
import { renderTabList } from './renderTabList';
import { getViewAnalysisType } from './pivotModel';
import { PivotViewWorkspace } from './PivotViewWorkspace';
import type { PivotViewWorkspaceProps } from './PivotViewWorkspace';
import { getVirtualViewport } from './viewportFloor';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
import { ViewDraftFilterEditor } from './ViewDraftFilterEditor';

const VIEW_FIELD_TYPE_ORDER = ['时间字段', '标识字段', '数值字段', '分类字段', '文本字段'] as const;
const VIEW_FIELD_ORIGIN_PRIORITY = {
  relationship: 0,
  external: 1,
  calculated: 2,
  owned: 3,
} as const;
type ViewFieldOriginKind = keyof typeof VIEW_FIELD_ORIGIN_PRIORITY;
const VIEW_DEFAULT_COLUMN_WIDTH = 48;
let previewTextContext: CanvasRenderingContext2D | null = null;

function measurePreviewText(value: unknown, weight = 500): number {
  const text = String(value ?? '');
  if (!previewTextContext && typeof document !== 'undefined') previewTextContext = document.createElement('canvas').getContext('2d');
  if (!previewTextContext) return text.length * 13;
  previewTextContext.font = `${weight} 12.5px Inter, "Segoe UI", "Microsoft YaHei", Arial, sans-serif`;
  return Math.ceil(previewTextContext.measureText(text).width);
}

type ViewFieldOriginTone = 'owned' | 'external';

interface ViewFieldOrigin {
  tone: ViewFieldOriginTone;
  sources: string[];
  typeLabel?: string;
}

function buildViewFieldOrigins(
  payload: DashboardDataPayload,
  tableKey: string,
  nativeFields: Set<string>,
): Map<string, ViewFieldOrigin> {
  const origins = new Map<string, ViewFieldOrigin>();
  const tableName = (key: string) => findTableModule(payload, key)?.name ?? key;
  const addOrigin = (field: string, tone: ViewFieldOriginTone, source: string, typeLabel?: ViewFieldOrigin['typeLabel']) => {
    if (!field || (tone === 'owned' ? !nativeFields.has(field) : nativeFields.has(field))) return;
    const current = origins.get(field);
    origins.set(field, {
      tone: current?.tone === 'owned' ? 'owned' : tone,
      sources: current?.sources.includes(source) ? current.sources : [...(current?.sources ?? []), source],
      typeLabel: current?.typeLabel ?? typeLabel,
    });
  };

  payload.config.relationships.filter((relationship) => relationship.enabled).forEach((relationship) => {
    relationship.fieldMappings.forEach((mapping) => {
      const source = `关联字段：${relationship.name}；${tableName(relationship.leftTableKey)}.${mapping.leftField} = ${tableName(relationship.rightTableKey)}.${mapping.rightField}`;
      if (relationship.leftTableKey === tableKey) addOrigin(mapping.leftField, 'owned', source);
      if (relationship.rightTableKey === tableKey) addOrigin(mapping.rightField, 'owned', source);
    });
    if (relationship.leftTableKey !== tableKey || !relationship.preAggregation?.enabled) return;
    relationship.preAggregation.measures.forEach((measure) => {
      const rightFieldProfile = getFieldProfilesForTable(payload, relationship.rightTableKey).get(measure.field);
      const rightFieldSemantic = relationshipFieldSemantic(payload, relationship.rightTableKey, measure.field);
      const passthroughType = rightFieldProfile
        ? fieldProfileTypeLabel(rightFieldProfile, rightFieldSemantic)
        : '文本字段';
      const expression = measure.aggregation === 'none'
        ? `原值：${tableName(relationship.rightTableKey)}.${measure.field}`
        : `${measure.aggregation}(${tableName(relationship.rightTableKey)}.${measure.field})`;
      addOrigin(
        measure.outputField,
        'external',
        `外部字段：${relationship.name}；${expression} -> ${tableName(relationship.leftTableKey)}.${measure.outputField}`,
        measure.aggregation === 'none' ? passthroughType : '数值字段',
      );
    });
  });
  return origins;
}


function getDetailConfig(view: TableViewConfig, columns: string[]) {
  return {
    columns: getViewColumns(view, columns),
    filters: getViewFilters(view, columns),
    sort: getViewSort(view, columns),
    search: getViewSearch(view),
  };
}

function nextSortDirection(current: TableQueryRequest['sort'], field: string): 'asc' | 'desc' {
  const active = current?.[0];
  if (active?.field !== field) return 'asc';
  return active.direction === 'asc' ? 'desc' : 'asc';
}

function SortableHeaderCell({
  column,
  label,
  sortable = true,
  sort,
  onSort,
}: {
  column: string;
  label?: string;
  sortable?: boolean;
  sort: TableQueryRequest['sort'];
  onSort: (field: string) => void;
}) {
  const active = sort?.[0]?.field === column;
  const direction = active ? sort?.[0]?.direction ?? 'asc' : undefined;
  const title = label || column;
  return (
    <th aria-sort={active ? (direction === 'asc' ? 'ascending' : 'descending') : 'none'}>
      <button
        type="button"
        className={active ? 'table-sort-header active' : 'table-sort-header'}
        disabled={!sortable}
        onClick={() => onSort(column)}
        title={sortable ? `按 ${title} ${active && direction === 'asc' ? '降序' : '升序'}排序` : `${title} 不参与排序`}
      >
        <span>{title}</span>
        {active && <em>{direction === 'asc' ? '↑' : '↓'}</em>}
      </button>
    </th>
  );
}

type ViewWorkspaceProps = PivotViewWorkspaceProps;

export function ViewWorkspace(props: ViewWorkspaceProps) {
  if (getViewAnalysisType(props.view) === 'pivot') {
    return <PivotViewWorkspace key={getPayloadRequestScopeKey(props.payload)} {...props} />;
  }
  return <DetailViewWorkspace {...props} />;
}

function DetailViewWorkspace({
  payload,
  view,
  readOnly = false,
  onRename,
  onDuplicate,
  onAddToDashboard,
  onSaveConfig,
  onDelete,
}: ViewWorkspaceProps) {
  const rawColumns = useMemo(
    () => payload.tableColumns[view.tableKey] ?? [],
    [payload.tableColumns, view.tableKey],
  );
  const calculatedFieldConfigs = useMemo(
    () => getCalculatedFieldsForTable(payload, view.tableKey, false),
    [payload.config.calculatedFields, view.tableKey],
  );
  const fieldOrigins = useMemo(
    () => buildViewFieldOrigins(payload, view.tableKey, new Set(rawColumns)),
    [payload.config.navigation, payload.config.relationships, rawColumns, view.tableKey],
  );
  const columns = useMemo(
    () => uniqueFieldNames([
      ...rawColumns,
      ...fieldOrigins.keys(),
      ...calculatedFieldConfigs.map((field) => field.name),
    ]),
    [calculatedFieldConfigs, fieldOrigins, rawColumns],
  );
  const sampleRows = payload.tableData[view.tableKey] ?? [];
  const tableModule = findTableModule(payload, view.tableKey);
  const fieldConfigMap = useMemo(() => getFieldConfigMap(payload, view.tableKey), [payload, view.tableKey]);
  const savedConfig = useMemo(() => getDetailConfig(view, columns), [columns, view]);
  const savedConfigSignature = useMemo(() => JSON.stringify(savedConfig), [savedConfig]);
  const sourceSignature = useMemo(
    () => JSON.stringify([view.viewKey, view.tableKey, columns]),
    [columns, view.tableKey, view.viewKey],
  );
  const savedSort = savedConfig.sort?.[0];
  const [draftColumns, setDraftColumns] = useState(savedConfig.columns);
  const [draftFilters, setDraftFilters] = useState(savedConfig.filters);
  const [draftSortField, setDraftSortField] = useState(savedSort?.field ?? '');
  const [draftSortDirection, setDraftSortDirection] = useState(savedSort?.direction ?? 'asc');
  const [search, setSearch] = useState(savedConfig.search);
  const [fitHeader, setFitHeader] = useState(false);
  const [fitCells, setFitCells] = useState(false);
  const [forcedFitColumn, setForcedFitColumn] = useState('');
  const exportRequest = useOperationRequest('view-export');
  const exportingView = isActiveOperationStatus(exportRequest.status);
  const [configTab, setConfigTab] = useState<'fields' | 'filters' | 'sort'>('fields');
  const [draggedColumn, setDraggedColumn] = useState('');
  const [dragTargetColumn, setDragTargetColumn] = useState('');
  const columnPointerDrag = useRef<{
    column: string;
    pointerId: number;
    startX: number;
    startY: number;
    targetColumn: string;
    active: boolean;
  } | null>(null);
  const [configOpen, setConfigOpen] = useState(() => (
    !readOnly && (typeof window === 'undefined' || getVirtualViewport().virtualWidth >= 1280)
  ));
  const deferredSearch = useDeferredValue(search);
  const visibleColumns = useMemo(() => {
    return draftColumns.filter((column) => columns.includes(column));
  }, [columns, draftColumns]);
  const visibleColumnSet = useMemo(() => new Set(visibleColumns), [visibleColumns]);
  const relatedColumns = useMemo(() => {
    const calculatedNames = new Set(calculatedFieldConfigs.map((field) => field.name));
    return columns.filter((column) => fieldOrigins.has(column) || calculatedNames.has(column));
  }, [calculatedFieldConfigs, columns, fieldOrigins]);
  const fieldGroups = useMemo(() => {
    const profileMap = getFieldProfilesForTable(payload, view.tableKey);
    const semantics = getFieldSemanticsForTable(payload, view.tableKey);
    const calculatedNames = new Set(calculatedFieldConfigs.map((field) => field.name));
    const items = columns.map((column, sourceIndex) => {
      const calculated = calculatedNames.has(column);
      const origin = calculated ? undefined : fieldOrigins.get(column);
      const originKind: ViewFieldOriginKind = calculated
        ? 'calculated'
        : origin?.tone === 'owned'
          ? 'relationship'
          : origin?.tone === 'external'
            ? 'external'
            : 'owned';
      const semantic = semantics.get(column);
      const profile = profileMap.get(column);
      return {
        column,
        label: getFieldLabel(fieldConfigMap, column),
        typeLabel: origin?.tone === 'external' ? origin.typeLabel ?? '数值字段' : fieldProfileTypeLabel(profile, semantic, () => getFieldValueProfile(sampleRows, column, 15, 0).groupable),
        calculated,
        origin,
        originKind,
        sourceIndex,
      };
    });
    return VIEW_FIELD_TYPE_ORDER.map((typeLabel) => ({
      typeLabel,
      fields: items
        .filter((item) => item.typeLabel === typeLabel)
        .sort((left, right) => (
          VIEW_FIELD_ORIGIN_PRIORITY[left.originKind] - VIEW_FIELD_ORIGIN_PRIORITY[right.originKind]
          || left.sourceIndex - right.sourceIndex
        )),
    })).filter((group) => group.fields.length > 0);
  }, [calculatedFieldConfigs, columns, fieldConfigMap, fieldOrigins, payload, sampleRows, view.tableKey]);
  const hasStyledFields = fieldGroups.some((group) => group.fields.some((field) => field.origin || field.calculated));
  const hasExternalFields = [...fieldOrigins.values()].some((origin) => origin.tone === 'external');
  const viewFilters = useMemo(() => (
    draftFilters.filter((filter) => filter.field && columns.includes(filter.field))
  ), [columns, draftFilters]);
  const viewSort = useMemo<TableQueryRequest['sort']>(() => (
    draftSortField && columns.includes(draftSortField)
      ? [{ field: draftSortField, direction: draftSortDirection }]
      : []
  ), [columns, draftSortDirection, draftSortField]);
  const {
    query, pageIndex: viewPageIndex, pageSize: viewPageSize, setPageIndex: setViewPageIndex, setPageSize: setViewPageSize,
  } = usePaginatedTableQuery(payload, useMemo<TableQueryRequest | null>(() => (
    visibleColumns.length ? {
      mode: 'detail',
      tableKey: view.tableKey,
      columns: visibleColumns,
      filters: viewFilters,
      sort: viewSort,
      search: deferredSearch,
    } : null
  ), [deferredSearch, view.tableKey, viewFilters, viewSort, visibleColumns]),
  [deferredSearch, view.viewKey, viewFilters, viewSort, visibleColumns]);
  const totalRows = query.result?.totalRows ?? payload.summary.tableCounts[view.tableKey] ?? 0;
  const filteredRows = query.result?.filteredRows ?? 0;
  const previewRows = query.result?.rows ?? [];
  const previewColumnWidths = useMemo(() => new Map(visibleColumns.map((column) => {
    const fitColumnCells = fitCells || forcedFitColumn === column;
    let width = VIEW_DEFAULT_COLUMN_WIDTH;
    if (fitHeader || fitColumnCells) width = Math.max(width, measurePreviewText(getFieldLabel(fieldConfigMap, column), 700) + 42);
    if (fitColumnCells) previewRows.forEach((row) => { width = Math.max(width, measurePreviewText(row[column]) + 24); });
    return [column, width] as const;
  })), [fieldConfigMap, fitCells, fitHeader, forcedFitColumn, previewRows, visibleColumns]);
  const previewTableWidth = visibleColumns.reduce((total, column) => total + (previewColumnWidths.get(column) ?? VIEW_DEFAULT_COLUMN_WIDTH), 0);
  const draftConfigSignature = useMemo(() => JSON.stringify({
    columns: visibleColumns,
    filters: viewFilters,
    sort: viewSort,
    search: search.trim(),
  }), [search, viewFilters, viewSort, visibleColumns]);
  const hasDraftChanges = savedConfigSignature !== draftConfigSignature;
  const { savingConfig, save } = useViewDraftReceipt({
    view,
    onSaveConfig,
    savedSignature: savedConfigSignature,
    sourceSignature,
    workspaceScope: getPayloadRequestScopeKey(payload),
    views: payload.config.tableViews,
    draftSignature: draftConfigSignature,
    rawInput: search,
    reload: () => {
      resetDraftConfig();
      setViewPageIndex(0);
      setConfigTab('fields');
      setForcedFitColumn('');
      setDraggedColumn('');
      setDragTargetColumn('');
      columnPointerDrag.current = null;
    },
  });
  const activeFilterCount = viewFilters.filter((filter) => filter.enabled).length;
  function toggleDraftColumn(column: string) {
    setDraftColumns((current) => (
      current.includes(column) ? current.filter((item) => item !== column) : [...current, column]
    ));
  }
  function moveDraftColumn(column: string, targetColumn: string) {
    if (!column || !targetColumn || column === targetColumn) return;
    setDraftColumns((current) => {
      const fromIndex = current.indexOf(column);
      const targetIndex = current.indexOf(targetColumn);
      if (fromIndex < 0 || targetIndex < 0) return current;
      const next = [...current];
      const [moved] = next.splice(fromIndex, 1);
      next.splice(targetIndex, 0, moved);
      return next;
    });
  }
  function moveDraftColumnByOffset(column: string, offset: -1 | 1) {
    const currentIndex = visibleColumns.indexOf(column);
    const targetIndex = currentIndex + offset;
    if (currentIndex < 0 || targetIndex < 0 || targetIndex >= visibleColumns.length) return;
    moveDraftColumn(column, visibleColumns[targetIndex]);
  }
  function clearColumnPointerDrag() {
    columnPointerDrag.current = null;
    setDraggedColumn('');
    setDragTargetColumn('');
  }
  function handleColumnPointerDown(event: PointerEvent<HTMLButtonElement>, column: string) {
    if (event.button !== 0) return;
    event.currentTarget.focus();
    event.currentTarget.closest<HTMLOListElement>('.view-column-order-list')?.setPointerCapture(event.pointerId);
    columnPointerDrag.current = {
      column,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      targetColumn: '',
      active: false,
    };
  }
  function handleColumnPointerMove(event: PointerEvent<HTMLOListElement>) {
    const drag = columnPointerDrag.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const viewportScale = getVirtualViewport().scale;
    if (!drag.active && Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 6 * viewportScale) return;
    if (!drag.active) {
      drag.active = true;
      setDraggedColumn(drag.column);
    }
    event.preventDefault();
    const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>('[data-view-column-order]');
    const targetColumn = target?.dataset.viewColumnOrder ?? '';
    drag.targetColumn = targetColumn !== drag.column ? targetColumn : '';
    setDragTargetColumn(drag.targetColumn);
    const scrollContainer = event.currentTarget.closest<HTMLElement>('.view-config-body');
    if (scrollContainer) {
      const bounds = scrollContainer.getBoundingClientRect();
      if (event.clientY < bounds.top + 36 * viewportScale) scrollContainer.scrollTop -= 18;
      if (event.clientY > bounds.bottom - 36 * viewportScale) scrollContainer.scrollTop += 18;
    }
  }
  function handleColumnPointerUp(event: PointerEvent<HTMLOListElement>) {
    const drag = columnPointerDrag.current;
    if (drag?.active && drag.targetColumn) moveDraftColumn(drag.column, drag.targetColumn);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
    clearColumnPointerDrag();
  }
  function handleColumnOrderKeyDown(event: KeyboardEvent<HTMLButtonElement>, column: string) {
    const offset = event.key === 'ArrowLeft' || event.key === 'ArrowUp'
      ? -1
      : event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : 0;
    if (!offset) return;
    event.preventDefault();
    moveDraftColumnByOffset(column, offset);
  }
  function toggleViewPreviewSort(column: string) {
    if (fieldConfigMap.get(column)?.sortable === false) {
      Toast.info('该字段已在字段配置中关闭排序');
      return;
    }
    const currentSort = viewSort;
    setForcedFitColumn(column);
    setDraftSortField(column);
    setDraftSortDirection(nextSortDirection(currentSort, column));
  }
  async function exportViewRows() {
    if (!visibleColumns.length) {
      Toast.warning('当前视图没有可导出的字段');
      return;
    }
    return exportDetailCsv(exportRequest, payload, {
      tableKey: view.tableKey,
      columns: visibleColumns,
      filters: viewFilters,
      sort: viewSort,
      search: search.trim(),
    }, {
      fileName: `${view.name}_匹配明细`,
      success: (count) => `已导出 ${count} 行视图匹配数据`,
      failure: '导出视图失败',
    });
  }
  function resetDraftConfig() {
    setDraftColumns(savedConfig.columns);
    setDraftFilters(savedConfig.filters);
    setDraftSortField(savedSort?.field ?? '');
    setDraftSortDirection(savedSort?.direction ?? 'asc');
    setSearch(savedConfig.search);
  }
  function saveDraftConfig() {
    const config = {
      ...view.config,
      columns: visibleColumns,
      filters: viewFilters,
      sort: viewSort?.[0] ?? {},
      search: search.trim(),
      rowHeight: view.config.rowHeight ?? 'standard',
    };
    return save(config, JSON.stringify(getDetailConfig({ ...view, config }, columns)));
  }
  return (
    <section className="source-workspace view-workspace">
      <div className="workspace-toolbar">
        <div className="toolbar-title">
          <span>分析视图</span>
          <h1>{view.name}</h1>
        </div>
        <div className="toolbar-actions">
          {!readOnly && <Button
            className={configOpen ? 'view-config-toggle active' : 'view-config-toggle'}
            icon={<IconEdit />}
            aria-expanded={configOpen}
            aria-controls="view-config-inspector"
            onClick={() => setConfigOpen((value) => !value)}
          >
            视图配置
          </Button>}
          {!readOnly && <Button
            icon={<IconPlus />}
            onClick={() => onAddToDashboard(view)}
            disabled={hasDraftChanges}
            title={hasDraftChanges ? '请先保存当前视图配置，再加入仪表盘' : '把当前保存视图作为明细表组件加入仪表盘'}
          >
            加入仪表盘
          </Button>}
          {!readOnly && <Button icon={<IconSaveStroked />} theme="solid" loading={savingConfig} disabled={!hasDraftChanges} onClick={saveDraftConfig}>保存配置</Button>}
          {!readOnly && <DisclosureMenu className="topbar-more-menu workspace-more-menu" label="打开视图更多操作" title="视图更多操作" summary={<><IconMoreStroked /><span>更多</span></>}>
              <button type="button" onClick={() => onRename(view)}><IconEdit /><span>重命名</span></button>
              <button type="button" onClick={() => onDuplicate(view)}><IconCopyStroked /><span>复制视图</span></button>
              <button type="button" className="danger" onClick={() => onDelete(view)}><IconDeleteStroked /><span>删除视图</span></button>
          </DisclosureMenu>}
        </div>
      </div>
      <WorkspaceContextStrip
        className="view-context-strip"
        ariaLabel="视图摘要"
        summary={[
          { label: '源表', value: formatCompactNumber(totalRows) },
          { label: '匹配', value: formatCompactNumber(filteredRows) },
          { label: '字段', value: visibleColumns.length },
          { label: '筛选', value: activeFilterCount },
        ]}
      >
        <Tag className="bi-info-tag">{tableModule?.name ?? view.tableKey}</Tag>
        {view.tagName && <Tag className="bi-info-tag" color="green">{view.tagName}</Tag>}
        <AssetOriginBadge createdBy={view.createdBy} />
        <span className="workspace-context-description">保存视图口径</span>
      </WorkspaceContextStrip>
      <div className={`view-workbench ${configOpen ? 'config-open' : 'config-closed'}`}>
        <div className="view-data-pane">
          <div className="table-preview-toolbar view-preview-toolbar">
            <div className="view-preview-title">
              <strong>数据预览</strong>
              <span>
                {formatCompactNumber(filteredRows)} 行
                {viewSort?.[0] ? ` · ${viewSort[0].field} ${viewSort[0].direction === 'asc' ? '升序' : '降序'}` : ''}
              </span>
            </div>
            <div className="table-preview-actions">
              <div className="view-column-width-tools">
                <Button
                  size="small"
                  type="tertiary"
                  theme="light"
                  className="view-fit-toggle"
                  aria-pressed={fitHeader}
                  title={fitHeader ? '取消适应表头' : '启用适应表头'}
                  onClick={() => setFitHeader((value) => !value)}
                >适应表头</Button>
                <Button
                  size="small"
                  type="tertiary"
                  theme="light"
                  className="view-fit-toggle"
                  aria-pressed={fitCells}
                  title={fitCells ? '取消适应单元格' : '启用适应单元格'}
                  onClick={() => setFitCells((value) => !value)}
                >适应单元格</Button>
              </div>
              <Input placeholder="搜索当前视图" value={search} onChange={setSearch} showClear />
              <button
                type="button"
                className="table-action-button primary"
                aria-busy={exportingView}
                disabled={exportingView || !visibleColumns.length || !filteredRows}
                title={`导出全部匹配结果，最多 ${formatCompactNumber(TABLE_QUERY_EXPORT_LIMIT)} 行`}
                onClick={exportViewRows}
              >
                <IconDownload />
                <span>导出</span>
              </button>
            </div>
          </div>
          <QueryOperationFeedback query={query} />
          <ExportOperationFeedback request={exportRequest} onRetry={() => void exportViewRows()} />
          <div className="full-table-wrap">
            <table className="full-table" style={{ minWidth: previewTableWidth }}>
              <colgroup>
                {visibleColumns.map((column) => (
                  <col key={column} style={{ width: previewColumnWidths.get(column) }} />
                ))}
              </colgroup>
              <thead>
                <tr>{visibleColumns.map((column) => (
                  <SortableHeaderCell
                    key={column}
                    column={column}
                    label={getFieldLabel(fieldConfigMap, column)}
                    sortable={fieldConfigMap.get(column)?.sortable !== false}
                    sort={viewSort}
                    onSort={toggleViewPreviewSort}
                  />
                ))}</tr>
              </thead>
              <tbody>
                {previewRows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {visibleColumns.map((column) => {
                      const value = String(row[column] ?? '');
                      return <td key={column} title={value}>{value}</td>;
                    })}
                  </tr>
                ))}
                {!visibleColumns.length && (
                  <tr><td className="view-table-empty" colSpan={1}>请选择要显示的字段</td></tr>
                )}
                {visibleColumns.length > 0 && !query.loading && !query.error && !previewRows.length && (
                  <tr><td className="view-table-empty" colSpan={Math.max(1, visibleColumns.length)}>没有匹配的数据</td></tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="view-preview-footer">
            <span>{visibleColumns.length} 个字段</span>
            <TablePaginationControls
              pageIndex={viewPageIndex}
              pageSize={viewPageSize}
              filteredRows={filteredRows}
              onPageIndexChange={setViewPageIndex}
              onPageSizeChange={setViewPageSize}
            />
          </div>
        </div>
        {!readOnly && <aside id="view-config-inspector" className="view-config-panel" aria-label="视图配置">
          <div className="view-config-inspector-head">
            <div>
              <strong>视图配置</strong>
              <span>字段、筛选与排序</span>
            </div>
            <div className="view-config-head-actions">
              {hasDraftChanges && <Tag color="orange">未保存</Tag>}
              <Button
                theme="borderless"
                icon={<IconClose />}
                aria-label="关闭视图配置"
                title="关闭视图配置"
                onClick={() => setConfigOpen(false)}
              />
            </div>
          </div>
          {renderTabList('view-config', '配置类型', [
            ['fields', <>字段 <span>{visibleColumns.length}</span></>],
            ['filters', <>筛选 <span>{activeFilterCount}</span></>],
            ['sort', '排序'],
          ], configTab, setConfigTab, 'view-config-tabs')}
          <div className="view-config-body">
            {configTab === 'fields' && (
              <section id="view-config-panel-fields" className="view-config-section" role="tabpanel" aria-labelledby="view-config-tab-fields">
                <div className="view-config-section-head">
                  <strong>显示字段</strong>
                  <span>{visibleColumns.length} / {columns.length}</span>
                </div>
                <div className="view-field-actions">
                  <Button size="small" onClick={() => setDraftColumns(columns)} disabled={!columns.length}>全部</Button>
                  <Button size="small" onClick={() => setDraftColumns([])} disabled={!visibleColumns.length}>清空</Button>
                  <Button size="small" onClick={() => setDraftColumns(relatedColumns)} disabled={!relatedColumns.length} title="仅显示关联、外部和附加字段">关联</Button>
                </div>
                {hasStyledFields && (
                  <div className="view-field-origin-legend" aria-label="字段来源图例">
                    <span className="owned">本表字段</span>
                    {hasExternalFields && <span className="external">外部字段</span>}
                    {calculatedFieldConfigs.length > 0 && <span className="calculated">附加字段</span>}
                  </div>
                )}
                <div className="view-field-groups" aria-label="按字段类型调整显示字段">
                  {fieldGroups.map((group) => (
                    <section className="view-field-group" key={group.typeLabel}>
                      <div className="view-field-group-head">
                        <strong>{group.typeLabel}</strong>
                        <span>{group.fields.filter((field) => visibleColumnSet.has(field.column)).length} / {group.fields.length}</span>
                      </div>
                      <div className="view-field-grid">
                        {group.fields.map((field) => {
                          const active = visibleColumnSet.has(field.column);
                          const fieldTone = field.calculated ? 'calculated' : field.origin?.tone ?? 'owned';
                          const originClass = ` origin-${fieldTone}`;
                          const fieldTitle = [
                            `${field.label} · ${field.typeLabel}`,
                            field.calculated ? '附加字段：逐行计算后加入明细' : '',
                            ...(field.origin?.sources ?? []),
                          ].filter(Boolean).join('\n');
                          return (
                            <label key={field.column} className={`${active ? 'active' : ''}${originClass}`} title={fieldTitle}>
                              <input type="checkbox" checked={active} onChange={() => toggleDraftColumn(field.column)} />
                              <span>{field.label}</span>
                              {field.calculated && <em>附加</em>}
                              {!field.calculated && field.origin?.tone === 'owned' && <em>关联</em>}
                              {!field.calculated && field.origin?.tone === 'external' && <em>外部</em>}
                            </label>
                          );
                        })}
                      </div>
                    </section>
                  ))}
                </div>
              </section>
            )}
            {configTab === 'filters' && (
              <section id="view-config-panel-filters" className="view-config-section" role="tabpanel" aria-labelledby="view-config-tab-filters">
                <div className="view-config-section-head">
                  <strong>筛选规则</strong>
                  <span>{activeFilterCount} 启用 / {viewFilters.length} 条</span>
                </div>
                <ViewDraftFilterEditor
                  draftFilters={draftFilters}
                  setDraftFilters={setDraftFilters}
                  columns={columns}
                  sampleRows={sampleRows}
                  calculatedFieldConfigs={calculatedFieldConfigs}
                  getDefaultField={() => inferDimensionColumns(columns)[0] ?? columns[0] ?? ''}
                  deleteLabel="删除视图筛选条件"
                  emptyMessage="当前视图没有筛选条件"
                />
              </section>
            )}
            {configTab === 'sort' && (
              <section id="view-config-panel-sort" className="view-config-section view-sort-panel" role="tabpanel" aria-labelledby="view-config-tab-sort">
                <div className="view-sort-block">
                  <div className="view-sort-block-head">
                    <strong>纵向排序</strong>
                    <span>{draftSortField ? getFieldLabel(fieldConfigMap, draftSortField) : '不排序'}</span>
                  </div>
                  <label className="view-config-field">
                    <span>排序字段</span>
                    <Select
                      value={draftSortField}
                      className="ui-control-full-width"
                      optionList={[{ label: '不排序', value: '' }, ...columns.map((column) => ({ label: getFieldLabel(fieldConfigMap, column), value: column }))]}
                      onChange={(value) => setDraftSortField(String(value))}
                    />
                  </label>
                  <label className="view-config-field">
                    <span>排序方向</span>
                    <Select
                      className="view-sort-direction-control"
                      value={draftSortDirection}
                      optionList={[
                        { label: '升序', value: 'asc' },
                        { label: '降序', value: 'desc' },
                      ]}
                      onChange={(value) => setDraftSortDirection(value as 'asc' | 'desc')}
                      disabled={!draftSortField}
                    />
                  </label>
                </div>
                <div className="view-sort-block">
                  <div className="view-sort-block-head">
                    <strong>横向排序</strong>
                    <span>{visibleColumns.length} 个字段</span>
                  </div>
                  <ol
                    className="view-column-order-list"
                    aria-label="可见字段横向顺序"
                    onPointerMove={handleColumnPointerMove}
                    onPointerUp={handleColumnPointerUp}
                    onPointerCancel={clearColumnPointerDrag}
                  >
                    {visibleColumns.map((column, index) => {
                      const label = getFieldLabel(fieldConfigMap, column);
                      const dragging = draggedColumn === column;
                      return (
                        <li key={column} className={dragTargetColumn === column ? 'drop-target' : ''}>
                          <button
                            type="button"
                            className={dragging ? 'dragging' : ''}
                            data-view-column-order={column}
                            aria-label={`${label}，当前第 ${index + 1} 位`}
                            aria-roledescription="可拖动字段"
                            aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown"
                            title={`${label} · 第 ${index + 1} 位`}
                            onPointerDown={(event) => handleColumnPointerDown(event, column)}
                            onKeyDown={(event) => handleColumnOrderKeyDown(event, column)}
                          >
                            <IconHandle aria-hidden="true" />
                            <span>{index + 1}</span>
                            <strong>{label}</strong>
                          </button>
                        </li>
                      );
                    })}
                  </ol>
                </div>
              </section>
            )}
          </div>
          <div className="view-config-footer">
            <Button onClick={resetDraftConfig} disabled={!hasDraftChanges}>还原</Button>
            <Button icon={<IconSaveStroked />} theme="solid" loading={savingConfig} disabled={!hasDraftChanges} onClick={saveDraftConfig}>保存配置</Button>
          </div>
        </aside>}
      </div>
    </section>
  );
}
