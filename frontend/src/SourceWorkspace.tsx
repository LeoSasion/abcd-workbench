import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import {
  IconDeleteStroked, IconEdit, IconFilter, IconGridView, IconMoreStroked,
  IconRefresh, IconSaveStroked, IconSearch, IconSetting, IconUpload,
} from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import { hasShopId } from './apparelModel';
import { AssetOriginBadge } from './AssetOriginBadge';
import Button from './Button';
import { DisclosureMenu } from './DisclosureMenu';
import { getFieldProfilesForTable, getFieldSemanticsForTable } from './fieldSemantics';
import { useStudio } from './InterfaceMode';
import { OperationFeedback } from './OperationFeedback';
import { analyzeFieldProfiles } from './sourceApi';
import { SourceDuplicateCheckDialog } from './SourceDuplicateCheckDialog';
import { isActiveOperationStatus } from './operationStatus';
import { runSourceHealthOperation } from './sourceHealthOperations';
import { SourceQualityWorkbench, type SourcePanelKind } from './SourceQualityWorkbench';
import { emptyPreview, type SourcePreview } from './studio/sourcePreview';
import { getCalculatedFieldsForTable, getDefaultVisibleColumns, getFieldConfigMap, uniqueFieldNames } from './tableFieldModel';
import type { DashboardDataPayload, FieldProfileConfig, NavigationModule, WorkspaceInfo } from './types';
import { useOperationRequest } from './useOperationRequest';
import { getPayloadRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
import type { OpenAsset } from './workspaceNavigation';
import './styles-source-quality.css';

const TradeReview = lazy(() => import('./TradeReview'));
const BusinessTemplateDialog = lazy(() => import('./BusinessTemplateDialog'));
const StudioSource = lazy(() => import('./studio/StudioSource'));

export function SourceWorkspace({
  templateSources, refresh, openAsset, memberKey, payload, module, readOnly = false, openPanel, onRename, onDelete, onSaveView, onCreatePivot, onProfilesAnalyzed,
}: {
  templateSources?: WorkspaceInfo[];
  refresh: () => Promise<void>;
  openAsset: OpenAsset;
  memberKey: string;
  payload: DashboardDataPayload;
  module: NavigationModule;
  readOnly?: boolean;
  openPanel: (kind: SourcePanelKind) => void;
  onRename: (module: NavigationModule) => void;
  onDelete: (module: NavigationModule) => void;
  onSaveView: (module: NavigationModule, config: Record<string, unknown>, summary?: string) => void;
  onCreatePivot: (module: NavigationModule) => void;
  onProfilesAnalyzed: (scope: WorkspaceRequestScope, tableKey: string, profiles: FieldProfileConfig[]) => void;
}) {
  const studio = useStudio();
  const [trade, showTrade] = useState(false);
  const [templates, showTemplates] = useState(false);
  const { tableKey } = module;
  const [preview, setPreview] = useState<SourcePreview>(emptyPreview);
  const [duplicateCheckOpen, setDuplicateCheckOpen] = useState(false);
  const [analysis, setAnalysis] = useState<string[]>([]);
  const analysisRequest = useOperationRequest('field-profile-analysis');
  const busy = isActiveOperationStatus(analysisRequest.status);
  const requestScope = getPayloadRequestScope(payload);
  const rawColumns = payload.tableColumns[tableKey] ?? [];
  const { fieldProfileItems, columns, fieldConfigMap, backendFieldProfileMap } = useMemo(() => {
    const added = getCalculatedFieldsForTable(payload, tableKey, false);
    const calculated = new Map(added.map(field => [field.name, field]));
    const columns = uniqueFieldNames([...rawColumns, ...calculated.keys()]);
    const semantics = getFieldSemanticsForTable(payload, tableKey);
    const fieldConfigMap = getFieldConfigMap(payload, tableKey);
    const backendFieldProfileMap = getFieldProfilesForTable(payload, tableKey);
    const fieldProfileItems = columns.map((column, index) => ({
      column, index, cachedProfile: backendFieldProfileMap.get(column),
      semantic: semantics.get(column), fieldConfig: fieldConfigMap.get(column),
      calculated: calculated.get(column),
    }));
    return { fieldProfileItems, columns, fieldConfigMap, backendFieldProfileMap };
  }, [tableKey, rawColumns, payload]);
  const totalRows = payload.summary.tableCounts[tableKey] ?? payload.tableData[tableKey]?.length ?? 0;
  useEffect(() => {
    if (!studio && preview.tab === 'rows') setPreview(current => ({ ...current, tab: 'fields' }));
  }, [studio, preview.tab]);

  function analyzeProfiles() {
    if (busy || !analysis.length || readOnly) return;
    return runSourceHealthOperation(
      analysisRequest, requestScope, (options) => analyzeFieldProfiles({ tableKey, fields: analysis, requestedOnly: true }, options),
      (result, scope) => {
        const merged = new Map(backendFieldProfileMap);
        for (const profile of result.fieldProfiles) merged.set(profile.field, profile);
        onProfilesAnalyzed(scope, tableKey, [...merged.values()]);
        setAnalysis([]);
        if (analysis.length > 1 || preview.tab !== 'fields') setPreview({ ...preview, tab: 'records' });
      }, '完整分析失败',
    );
  }

  function saveDefaultFieldsAsView() {
    onSaveView(module, {
      columns: uniqueFieldNames([...getDefaultVisibleColumns(payload, tableKey),
        ...fieldProfileItems.filter(item => item.calculated).map(item => item.column)]),
      filters: [], sort: {}, search: '', rowHeight: 'standard',
    });
  }
  function confirmAnalysis(fields: string[]) {
    if (readOnly || !fields.length || busy) return;
    analysisRequest.reset();
    setAnalysis(fields);
  }

  return (
    <section className="source-workspace">
      <div className="workspace-toolbar data-workspace-header source-page-header">
        {studio && <div className="src-heading-icon"><IconGridView aria-hidden="true" /></div>}
        <div className="toolbar-title">
          {!studio && <span>数据源</span>}
          <h1 title={module.name}>{module.name}</h1>
          {studio && <div className="src-subtitle">{totalRows.toLocaleString()} 行 · {rawColumns.length} 个原始字段
            {columns.length > rawColumns.length && ' · ' + (columns.length - rawColumns.length) + ' 个附加字段'} · <AssetOriginBadge createdBy={module.createdBy} />
          </div>}
        </div>
        <div className="toolbar-actions">
          {payload.workspace && (rawColumns.includes('店铺标记') || hasShopId(rawColumns)) &&
            <Button onClick={() => showTrade(true)}>经营核对</Button>}
          {templateSources && payload.workspace && !readOnly && <Button onClick={() => showTemplates(true)}>业务模板</Button>}
          <Button icon={<IconGridView aria-hidden="true" />} onClick={() => studio
            ? setPreview({ ...preview, tab: preview.tab === 'rows' ? 'fields' : 'rows' }) : openPanel('tableFilter')}>
            {studio && preview.tab === 'rows' ? '返回字段' : '抽查原表'}
          </Button>
          {!readOnly && <Button icon={<IconSetting aria-hidden="true" />} onClick={() => openPanel('tableFields')}>字段设置</Button>}
          {!readOnly && <Button theme="solid" icon={<IconUpload aria-hidden="true" />} onClick={() => openPanel('tableImport')}>导入数据源</Button>}
          <DisclosureMenu className="topbar-more-menu workspace-more-menu" label="打开数据源更多操作" title="数据源更多操作"
            summary={<><IconMoreStroked aria-hidden="true" /><span>更多</span></>}>
            {studio && <button type="button" onClick={() => openPanel('tableFilter')}><IconFilter aria-hidden="true" />高级筛选与导出</button>}
            <button type="button" disabled={!rawColumns.length} onClick={() => setDuplicateCheckOpen(true)}><IconSearch aria-hidden="true" />整表查重</button>
            {!readOnly && <>
              <button type="button" disabled={!columns.length} onClick={() => confirmAnalysis(columns)}><IconRefresh aria-hidden="true" />分析全部字段</button>
              <button type="button" onClick={saveDefaultFieldsAsView}><IconSaveStroked aria-hidden="true" />按默认字段保存视图</button>
              <button type="button" onClick={() => onCreatePivot(module)}><IconGridView aria-hidden="true" />新建透视视图</button>
              <button type="button" onClick={() => onRename(module)}><IconEdit aria-hidden="true" />重命名</button>
              <button type="button" className="danger" onClick={() => onDelete(module)}><IconDeleteStroked aria-hidden="true" />删除数据源</button>
            </>}
          </DisclosureMenu>
        </div>
      </div>
      {!studio && <WorkspaceContextStrip className="source-context-strip" ariaLabel="数据源摘要"
        summary={[{ label: '记录', value: totalRows.toLocaleString() }, { label: '原始字段', value: rawColumns.length },
          { label: '附加字段', value: columns.length - rawColumns.length }]}>
        <AssetOriginBadge createdBy={module.createdBy} />
      </WorkspaceContextStrip>}
      <SourceQualityWorkbench
        key={JSON.stringify([payload.generatedAt, memberKey])} memberKey={memberKey} payload={payload} module={module} openAsset={openAsset}
        fieldProfileItems={fieldProfileItems} fieldConfigMap={fieldConfigMap}
        totalRows={totalRows} preview={preview} setPreview={setPreview} readOnly={readOnly}
        onAnalyzeField={field => confirmAnalysis([field])}>
        {studio && preview.tab === 'rows' && <Suspense fallback={<p role="status">正在载入原表…</p>}>
          <StudioSource payload={payload} module={module} preview={preview} setPreview={setPreview}
            onSaveView={onSaveView} readOnly={readOnly} />
        </Suspense>}
      </SourceQualityWorkbench>
      {trade && payload.workspace && <Suspense fallback={<p>正在加载经营核对…</p>}>
        <TradeReview key={JSON.stringify([payload.workspace.userWorkspaceKey,payload.workspace.key])}
          payload={payload} workspace={payload.workspace} readOnly={readOnly} close={() => showTrade(false)} />
      </Suspense>}
      {templates && templateSources && payload.workspace && !readOnly && <Suspense fallback={<p>正在加载业务模板…</p>}>
        <BusinessTemplateDialog choices={templateSources} workspace={payload.workspace} refresh={refresh} close={() => showTemplates(false)} />
      </Suspense>}
      {duplicateCheckOpen && <SourceDuplicateCheckDialog requestScope={requestScope} tableKey={tableKey} tableName={module.name} columns={rawColumns}
        onClose={() => setDuplicateCheckOpen(false)} />}
      {analysis.length > 0 && <AppDialogFrame ariaLabel="确认完整分析" title="确认完整分析" eyebrow={module.name}
        busy={busy} onClose={() => setAnalysis([])} onSubmit={() => void analyzeProfiles()}
        actions={<><Button disabled={busy} onClick={() => setAnalysis([])}>返回</Button>
          <Button htmlType="submit" theme="solid" disabled={busy || readOnly} loading={busy}>开始完整分析</Button></>}>
        <div className="src-confirm-all">
          <strong>{analysis.length === 1 ? '字段「' + analysis[0] + '」' : '全部 ' + analysis.length + ' 个字段'} · 全表 {totalRows.toLocaleString()} 行</strong>
          <p>逐列做全表分组、去重和常见值统计，再用每列前 500 个以内的非空值分析分布。附加字段还需计算公式。</p>
          <p>会更新完整分析记录，可能耗时较长。只想核对几个问题时，可以返回按项检查。</p>
          <OperationFeedback {...analysisRequest} delayMs={0} onCancel={analysisRequest.cancel} />
        </div>
      </AppDialogFrame>}
    </section>
  );
}
