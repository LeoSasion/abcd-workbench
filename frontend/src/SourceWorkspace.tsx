import { useMemo, useState } from 'react';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import {
  IconDeleteStroked,
  IconEdit,
  IconFilter,
  IconGridView,
  IconMoreStroked,
  IconRefresh,
  IconSaveStroked,
  IconSearch,
  IconSetting,
  IconUpload,
} from '@douyinfe/semi-icons';
import { AssetOriginBadge } from './AssetOriginBadge';
import { formatCompactNumber } from './dashboardModel';
import { DisclosureMenu } from './DisclosureMenu';
import {
  getFieldProfilesForTable,
  getFieldSemanticsForTable,
} from './fieldSemantics';
import { analyzeFieldProfiles } from './sourceApi';
import { SourceDuplicateCheckDialog } from './SourceDuplicateCheckDialog';
import { isActiveOperationStatus } from './operationStatus';
import { runSourceHealthOperation } from './sourceHealthOperations';
import { useOperationRequest } from './useOperationRequest';
import { getPayloadRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import {
  SourceQualityWorkbench,
  type SourceFieldProfileItem,
  type SourcePanelKind,
} from './SourceQualityWorkbench';
import {
  getCalculatedFieldsForTable,
  getDefaultVisibleColumns,
  getFieldConfigMap,
  uniqueFieldNames,
} from './tableFieldModel';
import type { DashboardDataPayload, FieldProfileConfig, NavigationModule } from './types';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';

export function SourceWorkspace({
  payload,
  module,
  readOnly = false,
  openPanel,
  onRename,
  onDelete,
  onSaveView,
  onCreatePivot,
  onProfilesAnalyzed,
}: {
  payload: DashboardDataPayload;
  module: NavigationModule;
  readOnly?: boolean;
  openPanel: (kind: SourcePanelKind) => void;
  onRename: (module: NavigationModule) => void;
  onDelete: (module: NavigationModule) => void;
  onSaveView: (module: NavigationModule, config: Record<string, unknown>) => void;
  onCreatePivot: (module: NavigationModule) => void;
  onProfilesAnalyzed: (scope: WorkspaceRequestScope, tableKey: string, profiles: FieldProfileConfig[]) => void;
}) {
  const [duplicateCheckOpen, setDuplicateCheckOpen] = useState(false);
  const [analyzedFields, setAnalyzedFields] = useState(new Set<string>());
  const [analysisMessage, setAnalysisMessage] = useState('');
  const analysisRequest = useOperationRequest('field-profile-analysis');
  const analysisBusy = isActiveOperationStatus(analysisRequest.status);
  const requestScope = getPayloadRequestScope(payload);
  const sampleRows = payload.tableData[module.tableKey] ?? [];
  const rawColumns = payload.tableColumns[module.tableKey] ?? [];
  const duplicateCheckColumns = useMemo(() => rawColumns.filter((column) => column !== 'id'), [rawColumns]);
  const [calculatedColumnNames, columns, visibleColumns, fieldConfigMap, backendFieldProfileMap] = useMemo(() => {
    const names = getCalculatedFieldsForTable(payload, module.tableKey, false).map((field) => field.name);
    return [names, uniqueFieldNames([...(payload.tableColumns[module.tableKey] ?? []), ...names]),
      uniqueFieldNames([...getDefaultVisibleColumns(payload, module.tableKey), ...names]),
      getFieldConfigMap(payload, module.tableKey), getFieldProfilesForTable(payload, module.tableKey)] as const;
  }, [module.tableKey, payload]);
  const fieldProfileItems = useMemo<SourceFieldProfileItem[]>(() => {
    const semantics = getFieldSemanticsForTable(payload, module.tableKey);
    const calculated = new Set(calculatedColumnNames);
    return columns.map((column) => ({
      column,
      profile: analyzedFields.has(column) ? backendFieldProfileMap.get(column) : undefined,
      cachedProfile: backendFieldProfileMap.get(column),
      semantic: semantics.get(column),
      fieldConfig: fieldConfigMap.get(column),
      calculated: calculated.has(column),
    }));
  }, [analyzedFields, backendFieldProfileMap, calculatedColumnNames, columns, fieldConfigMap, module.tableKey, payload]);
  const totalRows = payload.summary.tableCounts[module.tableKey] ?? sampleRows.length;

  function analyzeProfiles(fields?: string[]) {
    if (analysisBusy) return;
    return runSourceHealthOperation(
      analysisRequest, requestScope, (options) => analyzeFieldProfiles({ tableKey: module.tableKey, fields }, options),
      (result, scope) => {
        onProfilesAnalyzed(scope, module.tableKey, result.fieldProfiles);
        setAnalyzedFields((current) => new Set([...current, ...result.analyzedFields]));
        setAnalysisMessage(fields?.length === 1 ? `已完成字段“${fields[0]}”分析` : `已完成 ${result.analyzedFields.length} 个字段分析`);
      }, '字段分析失败',
    );
  }

  function saveDefaultFieldsAsView() {
    onSaveView(module, {
      columns: visibleColumns,
      filters: [],
      sort: {},
      search: '',
      rowHeight: 'standard',
    });
  }

  return (
    <section className="source-workspace">
      <div className="workspace-toolbar data-workspace-header source-page-header">
        <div className="toolbar-title">
          <span>数据源</span>
          <h1>{module.name}</h1>
        </div>
        <div className="toolbar-actions">
          {backendFieldProfileMap.size > 0 && <Button onClick={() => setAnalyzedFields(new Set(backendFieldProfileMap.keys()))}>查看上次结果</Button>}
          <Button icon={<IconSearch aria-hidden="true" />} disabled={!duplicateCheckColumns.length} onClick={() => setDuplicateCheckOpen(true)}>整表查重</Button>
          {!readOnly && <Button icon={<IconRefresh aria-hidden="true" />} loading={analysisBusy} disabled={analysisBusy || !columns.length} onClick={() => void analyzeProfiles()}>分析全部字段</Button>}
          {!readOnly && <Button icon={<IconSetting aria-hidden="true" />} theme="solid" onClick={() => openPanel('tableFields')}>字段设置</Button>}
          <Button icon={<IconFilter aria-hidden="true" />} onClick={() => openPanel('tableFilter')}>预览与导出</Button>
          {!readOnly && <Button icon={<IconUpload aria-hidden="true" />} onClick={() => openPanel('tableImport')}>导入数据源</Button>}
          {!readOnly && <DisclosureMenu className="topbar-more-menu workspace-more-menu" label="打开数据源更多操作" title="数据源更多操作" summary={<><IconMoreStroked aria-hidden="true" /><span>更多</span></>}>
              <button type="button" onClick={saveDefaultFieldsAsView}><IconSaveStroked aria-hidden="true" /><span>保存为视图</span></button>
              <button type="button" onClick={() => onCreatePivot(module)}><IconGridView aria-hidden="true" /><span>新建透视视图</span></button>
              <button type="button" onClick={() => onRename(module)}><IconEdit aria-hidden="true" /><span>重命名</span></button>
              <button type="button" className="danger" onClick={() => onDelete(module)}><IconDeleteStroked aria-hidden="true" /><span>删除数据源</span></button>
          </DisclosureMenu>}
        </div>
      </div>
      {analysisMessage && <div className="source-analysis-feedback" role="status">{analysisMessage}</div>}
      <WorkspaceContextStrip
        className="source-context-strip"
        ariaLabel="数据源摘要"
        summary={[
          { label: '记录', value: formatCompactNumber(totalRows) },
          { label: '字段', value: columns.length },
          { label: '原始', value: rawColumns.length },
          { label: '附加', value: calculatedColumnNames.length },
        ]}
      >
        <Tag className="bi-info-tag">原始表</Tag>
        <AssetOriginBadge createdBy={module.createdBy} />
        <span className="workspace-context-description">数据源质量与字段概况</span>
      </WorkspaceContextStrip>
      <SourceQualityWorkbench
        moduleKey={module.tableKey}
        columns={columns}
        fieldProfileItems={fieldProfileItems}
        fieldConfigMap={fieldConfigMap}
        sampleRows={sampleRows}
        totalRows={totalRows}
        openPanel={openPanel}
        onAnalyzeField={(field) => void analyzeProfiles([field])}
        onShowCachedField={(field) => setAnalyzedFields((current) => new Set([...current, field]))}
        analysisBusy={analysisBusy}
        readOnly={readOnly}
      />
      {duplicateCheckOpen && (
        <SourceDuplicateCheckDialog
          key={module.tableKey}
          requestScope={requestScope}
          tableKey={module.tableKey}
          tableName={module.name}
          columns={duplicateCheckColumns}
          onClose={() => setDuplicateCheckOpen(false)}
        />
      )}
    </section>
  );
}
