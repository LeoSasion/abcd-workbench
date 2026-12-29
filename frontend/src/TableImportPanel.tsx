import { isWorkspaceTableModule } from './workspaceNavigation';
import { getSourceAssets } from './metadataImpact';
import { useStudio } from './InterfaceMode';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconLink, IconUpload } from '@douyinfe/semi-icons';

import type { ConnectorConfigActions } from './ConnectorConfigSection';
import type { BatchFolderSelection } from './BatchImportFlow';
import type { ResumeUpdate } from './MultiUpdatePanel';
import type { ImportNavigation } from './ImportAnalysis';
import { ImportUpdateChoices } from './ImportUpdateChoices';
import ImportReservation from './ImportReservation';
import { formatCompactNumber } from './dashboardModel';
import { jobActionLabel, type ImportEntry, type ImportRetryPreset } from './importJobModel';
import { IMPORT_CONFLICT_OPTIONS, IMPORT_MODE_OPTIONS } from './importOptions';
import { ImportTaskError, OperationFeedback } from './OperationFeedback';
import { handleTabListKeyDown } from './tabKeyboardNavigation';
import { usePersistentImportTask } from './usePersistentImportTask';
import { getPayloadRequestScope, getPayloadRequestScopeKey, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type {
  DashboardDataPayload,
  ImportConflictRule,
  ImportMode,
  OperationStatus,
  WorkspaceMemberRole,
} from './types';
import './styles-import.css';

const LazyImportAnalysis = lazy(() => import('./ImportAnalysis'));
const LazyImportMergePreview = lazy(() => import('./ImportMergePreview'));
const LazyImportSchemaChangeReport = lazy(() => import('./ImportTaskReceipt').then((module) => ({ default: module.ImportSchemaChangeReport })));
const LazyImportTaskReceipt = lazy(() => import('./ImportTaskReceipt').then((module) => ({ default: module.ImportTaskReceipt })));
const LazyBatchImportFlow = lazy(() => import('./BatchImportFlow').then((module) => ({ default: module.BatchImportFlow })));
const LazyMultiUpdatePanel = lazy(() => import('./MultiUpdatePanel'));
const LazyImportUpdateBatches = lazy(() => import('./ImportUpdateBatches'));

const LazyConnectorConfigSection = lazy(async () => {
  const module = await import('./ConnectorConfigSection');
  return { default: module.ConnectorConfigSection };
});

function importSpecSignature(
  mode: Exclude<ImportMode, 'created'>,
  tableKey: string,
  uniqueFields: string[],
  conflictRule: ImportConflictRule,
): string {
  return JSON.stringify({
    action: mode,
    tableKey: mode === 'create' ? '' : tableKey,
    uniqueFields: mode === 'merge' ? uniqueFields : [],
    conflictRule: mode === 'merge' ? conflictRule : '',
  });
}

export function TableImportPanel({
  payload,
  activeTableKey,
  contextTableKey,
  onImportComplete,
  onRefreshDashboardData,
  connectorActions,
  memberRole,
  onClose,
  navigation,
  onExitBlockedChange,
  importPreset: preset,
}: {
  payload: DashboardDataPayload;
  activeTableKey?: string;
  contextTableKey: string;
  onImportComplete: (data: DashboardDataPayload | undefined, result?: { tableKey?: string; moduleKey?: string }) => void;
  onRefreshDashboardData: (scope?: WorkspaceRequestScope) => Promise<void>;
  connectorActions: ConnectorConfigActions;
  memberRole: WorkspaceMemberRole;
  navigation: ImportNavigation;
  onClose: () => void;
  onExitBlockedChange: (blocked: boolean) => void;
  importPreset: ImportEntry | null;
}) {
  const studio = useStudio();
  const [importEntryMode, setImportEntryMode] = useState<'file' | 'connector'>('file');
  const [batchFlowOpen, setBatchFlowOpen] = useState(false);
  const [batchExitBlocked, setBatchExitBlocked] = useState(false);
  const [batchFolderSelection, setBatchFolderSelection] = useState<BatchFolderSelection | null>(null);
  const [updates, setUpdates] = useState<{ files: File[]; scope: WorkspaceRequestScope; resume?: ResumeUpdate } | null>(null);
  const [restored, setRestored] = useState<ImportRetryPreset | null>(null);
  const target = preset && 'member' in preset ? preset : undefined;
  const importPreset = preset && !('member' in preset) ? preset : restored;
  const [fileDraft, setImportFile] = useState<{ file: File; scope?: WorkspaceRequestScope } | null>(null);
  const [reviewRevision, setReviewRevision] = useState(0);
  const importFile = fileDraft?.file ?? null;
  const displayedScope = getPayloadRequestScope(payload);
  const [importMode, setImportMode] = useState<Exclude<ImportMode, 'created'>>('create');
  const [targetTableKey, setTargetTableKey] = useState(activeTableKey || contextTableKey);
  const [uniqueFields, setUniqueFields] = useState<string[]>([]);
  const [conflictRule, setConflictRule] = useState<ImportConflictRule>('overwrite');
  const importTask = usePersistentImportTask();
  const { envelope } = importTask;
  const outcomeUnknown = importTask.phase === 'outcome-unknown';
  const unresolvedTask = importTask.active || outcomeUnknown;
  const [refreshedJob, setRefreshedJob] = useState('');
  const preparedFromServer = Boolean(importPreset?.resumeSealedPreview && importTask.phase === 'preview-ready');
  const fileSelectionLocked = unresolvedTask || preparedFromServer || !!target;
  const importExitBlocked = unresolvedTask || batchExitBlocked;
  const lastGlobalError = useRef('');
  const resetImportTaskForFile = importTask.resetForFile;
  const resumeSealedPreview = importTask.resumeSealedPreview;
  useEffect(() => {
    onExitBlockedChange(importExitBlocked);
    return () => onExitBlockedChange(false);
  }, [importExitBlocked, onExitBlockedChange]);
  const systemReferenceTableKeys = new Set(
    (payload.config.referenceSources ?? [])
      .filter((source) => source.kind === 'system-reference')
      .map((source) => source.tableKey),
  );
  const tableModules = payload.config.navigation.filter(
    (module) => isWorkspaceTableModule(module) && !systemReferenceTableKeys.has(module.tableKey),
  );
  function renderAnalysis(tableKeys: string[]) {
    if (importExitBlocked || !tableKeys.length) return null;
    const keys = new Set(tableKeys);
    const tables = tableModules.filter((module) => keys.has(module.tableKey));
    if (!tables.length) return null;
    return <Suspense fallback={null}>
      <LazyImportAnalysis payload={payload} tables={tables} navigation={navigation} onClose={onClose}
        result={batchFlowOpen || updates ? undefined : importTask.envelope?.importResult} readOnly={memberRole === 'viewer'} />
    </Suspense>;
  }
  const defaultImportTableKey = activeTableKey || contextTableKey || tableModules[0]?.tableKey || '';
  useEffect(() => {
    if (importPreset) {
      setImportEntryMode('file');
      const tableKey = importPreset.tableKey || defaultImportTableKey;
      const policy = payload.config.tableImportPolicies.find((item) => item.tableKey === tableKey);
      const presetUniqueFields = importPreset.uniqueFields.length ? importPreset.uniqueFields : policy?.uniqueFields ?? [];
      const presetConflictRule = importPreset.conflictRule || policy?.conflictRule || 'overwrite';
      setTargetTableKey(tableKey);
      setImportMode(importPreset.mode);
      setUniqueFields(presetUniqueFields);
      setConflictRule(presetConflictRule);
      setImportFile(null);
      setReviewRevision(0);
      resetImportTaskForFile(null);
      if (importPreset.resumeSealedPreview && importPreset.jobKey && importPreset.planDigest) {
        const signature = importSpecSignature(importPreset.mode, tableKey, presetUniqueFields, presetConflictRule);
        void resumeSealedPreview(importPreset.jobKey, importPreset.planDigest, signature, importPreset.requestScope).then((envelope) => {
          if (envelope?.job.status === 'preview-ready') Toast.info('已恢复封存的导入计划，无需重新选择或解析文件。');
        });
      }
      return;
    }
    const policy = payload.config.tableImportPolicies.find((item) => item.tableKey === defaultImportTableKey);
    setTargetTableKey(defaultImportTableKey);
    setImportMode('create');
    setUniqueFields(policy?.uniqueFields ?? []);
    setConflictRule(policy?.conflictRule ?? 'overwrite');
  }, [defaultImportTableKey, importPreset, resetImportTaskForFile, resumeSealedPreview]);
  useEffect(() => {
    if (!importTask.error) {
      lastGlobalError.current = '';
      return;
    }
    const signature = `${importTask.phase}:${importTask.error}`;
    if (lastGlobalError.current === signature) return;
    lastGlobalError.current = signature;
    Toast.destroyAll();
    if (importTask.phase === 'outcome-unknown') {
      Toast.warning(`导入结果尚未确认：${importTask.error}`);
    } else {
      Toast.error(importTask.error);
    }
  }, [importTask.error, importTask.phase]);
  function applyTargetPolicy(tableKey: string) {
    setTargetTableKey(tableKey);
    const policy = payload.config.tableImportPolicies.find((item) => item.tableKey === tableKey);
    setUniqueFields(policy?.uniqueFields ?? []);
    setConflictRule(policy?.conflictRule ?? 'overwrite');
  }
  function resetFileSelection() {
    if (unresolvedTask) return;
    setImportFile(null);
    setReviewRevision(0);
    setImportMode('create');
    setUniqueFields([]);
    resetImportTaskForFile(null);
  }
  function handleImportFileChange(file: File) {
    if (fileSelectionLocked) {
      Toast.warning(outcomeUnknown
        ? '上一次导入结果尚未确认，请先保持当前文件和规则核对或重试。'
        : '当前导入任务仍在处理，请先等待完成或取消。');
      return;
    }
    setImportFile({ file, scope: importPreset?.requestScope ?? displayedScope });
    setReviewRevision(0);
    resetImportTaskForFile(file);
    if (!importPreset) {
      setImportMode('create');
      setTargetTableKey(defaultImportTableKey);
      setUniqueFields([]);
    }
  }
  function handleImportFolderSelection(files: File[]) {
    const sortedFiles = [...files].sort((left, right) => (
      String(left.webkitRelativePath || left.name).localeCompare(
        String(right.webkitRelativePath || right.name),
        'zh-CN',
        { numeric: true, sensitivity: 'base' },
      )
    ));
    const importFiles = sortedFiles.filter((file) => /\.(csv|xls|xlsx|xlsm|xlsb)$/i.test(file.name));
    if (!importFiles.length) {
      Toast.warning('所选文件夹中没有可导入的 CSV 或 Excel 工作簿。');
      return;
    }
    const rootNames = new Set(sortedFiles.map((file) => String(file.webkitRelativePath || '').split('/')[0]).filter(Boolean));
    if (rootNames.size !== 1) {
      Toast.error('无法确认唯一的根文件夹，请重新选择一个完整文件夹。');
      return;
    }
    const rootName = [...rootNames][0];
    setBatchFolderSelection({
      mode: 'folder',
      rootName,
      importFiles,
      allFiles: sortedFiles,
      requestScope: displayedScope,
    });
    setBatchFlowOpen(true);
  }
  function toggleUniqueField(field: string) {
    setUniqueFields((current) => (
      current.includes(field)
        ? current.filter((item) => item !== field)
        : [...current, field]
    ));
  }
  const importSpec = {
    action: importMode,
    tableKey: importMode === 'create' ? undefined : targetTableKey,
    uniqueFields: importMode === 'merge' ? uniqueFields : [],
    conflictRule: importMode === 'merge' ? conflictRule : undefined,
  };
  const currentSpecSignature = importSpecSignature(importMode, targetTableKey, uniqueFields, conflictRule)
    + (reviewRevision ? `#${reviewRevision}` : '');
  const previewMatchesCurrentSpec = importTask.phase === 'preview-ready'
    && importTask.previewSpecSignature === currentSpecSignature
    && envelope?.job.status === 'preview-ready' && Boolean(envelope.job.planDigest)
    && envelope.job.action === importMode && (importMode === 'create' || envelope.job.tableKey === targetTableKey);
  const mergeJob = previewMatchesCurrentSpec || (importTask.phase === 'failed' && envelope?.job.status === 'failed')
    ? envelope?.job : undefined;
  const importPreview = envelope?.preview ?? envelope?.job.preview ?? null;
  const replanJob = !importFile && importPreset?.resumeSealedPreview
    ? outcomeUnknown && importTask.intent === 'preview' ? envelope?.job
      : importPreview?.customRulePreview?.mergePlan?.review?.shopCheck?.blocked ? envelope?.job : undefined
    : undefined;
  const canAdoptKeys = !!(importFile || replanJob) && !!mergeJob && !unresolvedTask && memberRole !== 'viewer';
  const matchesUnknownSpec = outcomeUnknown && importTask.uncertainSpecSignature === currentSpecSignature;
  const preparedImport = Boolean(envelope?.job.planDigest) && (
    previewMatchesCurrentSpec || matchesUnknownSpec
  );
  const missingTarget = importMode !== 'create' && !targetTableKey;
  const missingUniqueFields = importMode === 'merge' && !uniqueFields.length;
  function validateImportRules(uniqueFieldMessage: string) {
    if (missingTarget) Toast.warning('请选择目标数据表');
    else if (missingUniqueFields) Toast.warning(uniqueFieldMessage);
    else return true;
    return false;
  }
  function validateImportScope(scope: WorkspaceRequestScope | undefined) {
    if (scope && hasSameScope(scope, displayedScope) && isCurrentWorkspaceRequestScope(scope)) return true;
    Toast.warning('工作区已切换，请重新打开导入面板');
    return false;
  }
  async function previewCurrentImportRule() {
    if (!importFile && !replanJob) {
      Toast.warning('请先选择导入文件');
      return;
    }
    if (!validateImportRules('请先选择唯一键')) return;
    const scope = fileDraft?.scope ?? replanJob;
    if (!outcomeUnknown && !validateImportScope(scope)) return;
    const envelope = await importTask.preview(importFile, importSpec, currentSpecSignature, scope);
    if (envelope?.job.status === 'preview-ready') {
      const preview = envelope.preview ?? envelope.job.preview;
      if (preview?.customRulePreview?.mergePlan?.review?.shopCheck?.blocked) {
        Toast.warning(envelope.job.message);
      } else if (preview?.schemaChange?.confirmationRequired) {
        Toast.warning('字段结构有变化；尚未覆盖，请核对报告。');
      } else {
        Toast.success('已按当前规则重新预估');
      }
    }
  }
  async function submitImport() {
    if (!canDirect) return;
    if (!importFile && !preparedImport) {
      Toast.warning('请先选择导入文件');
      return;
    }
    if (!validateImportRules('覆盖合并前需要设置唯一键')) return;
    const scope = preparedImport ? envelope?.job : fileDraft?.scope;
    if (!outcomeUnknown && !validateImportScope(scope)) return;
    const response = await importTask.direct(importFile, importSpec, currentSpecSignature, scope);
    if (!response || !isCurrentWorkspaceRequestScope(response.job)) return;
    if (response.job.status === 'preview-ready') {
      Toast.warning(response.job.message || '已暂停，请核对预演报告');
      return;
    }
    if (response.job.status !== 'succeeded' || !response.importResult) return;
    const result = response.importResult;
    const refreshed = response.dashboardData || await onRefreshDashboardData(response.job).then(() => true, () => false);
    if (!isCurrentWorkspaceRequestScope(response.job)) return;
    if (refreshed) {
      onImportComplete(response.dashboardData, result);
      setRefreshedJob(response.job.jobKey);
    }
    else Toast.warning('数据已经导入，但界面刷新未完成；请稍后手动刷新，勿重复导入。');
    const recoveryReceipt = response.recoverySnapshot?.status === 'ready'
      ? `；已创建恢复点“${response.recoverySnapshot.label}”`
      : '';
    Toast.success(`导入 ${result.importedRows} 行，新增 ${result.insertedRows ?? 0} 行，覆盖 ${result.overwrittenRows ?? 0} 行，跳过 ${result.skippedRows ?? 0} 行${recoveryReceipt}`);
    const postImport = result.postImportRecommendations;
    if (postImport) {
      Toast.info(
        `已刷新 ${postImport.semanticFields} 个字段语义、${postImport.metrics} 个指标；另有 ${postImport.calculatedFieldDrafts?.length ?? 0} 个口径草案、${postImport.indexRecommendations.length} 个索引建议。画像、关系候选可手动分析。`,
      );
    }
  }
    const previewMatches = Array.isArray(importPreview?.matches) ? importPreview.matches : [];
    const targetColumns = targetTableKey ? payload.tableColumns[targetTableKey] ?? [] : [];
    const selectedMatch = previewMatches.find((match) => match.tableKey === targetTableKey);
    const targetOptions = importMode !== 'replace' && previewMatches.length
      ? previewMatches.map((match) => ({ label: match.tableName, value: match.tableKey }))
      : tableModules.map((module) => ({ label: module.name, value: module.tableKey }));
    const schemaChange = importPreview?.schemaChange;
    const pendingSchemaChange = importMode === 'replace'
      && previewMatchesCurrentSpec
      && schemaChange?.confirmationRequired === true
      ? schemaChange
      : null;
    const destination = studio && importMode !== 'create' && tableModules.find(m => m.tableKey === targetTableKey);
    const impact = destination ? getSourceAssets(payload, destination) : null;
    const targetTableName = selectedMatch?.tableName
      || tableModules.find((module) => module.tableKey === targetTableKey)?.name
      || targetTableKey;
    const canSubmit = Boolean(
      (importFile || preparedImport || replanJob)
      && memberRole !== 'viewer'
      && !importTask.active
      && !missingTarget
      && !missingUniqueFields,
    );
    const uncertaintyMatchesCurrentSpec = !outcomeUnknown || matchesUnknownSpec;
    const canPreview = Boolean(importFile || replanJob) && canSubmit && !pendingSchemaChange && uncertaintyMatchesCurrentSpec
      && (!outcomeUnknown || importTask.intent === 'preview');
    const needsPreview = !outcomeUnknown && !previewMatchesCurrentSpec
      && (reviewRevision > 0 || importTask.intent === 'preview' || !!importTask.previewSpecSignature
        || importTask.phase === 'preview-stale' || envelope?.job.status === 'preview-ready');
    const canDirect = canSubmit && uncertaintyMatchesCurrentSpec
      && (!outcomeUnknown || importTask.intent !== 'preview') && !needsPreview
      && !(previewMatchesCurrentSpec && importMode === 'merge' && importPreview?.customRulePreview?.mergePlan?.willAbort);
    const { phase } = importTask;
    const taskOperationStatus: OperationStatus = importTask.active ? 'running'
      : phase === 'failed' || phase === 'preview-stale' ? 'failed'
      : phase === 'canceled' ? phase : phase === 'succeeded' || phase === 'preview-ready' ? 'succeeded' : 'idle';
    const operation = envelope?.operation;
    const taskOperationReceipt = operation
      ? {
        ...operation,
        stage: envelope.job.stage || operation.stage,
        progress: envelope.job.progress ?? operation.progress,
        message: envelope.job.message || operation.message,
      }
      : null;
    if (updates) return (
      <Suspense fallback={<div className="import-connector-loading">正在加载多文件更新预演</div>}>
        <LazyMultiUpdatePanel {...updates} payload={payload} tables={tableModules} memberRole={memberRole} renderAnalysis={renderAnalysis}
          onActivityChange={setBatchExitBlocked} onExit={() => setUpdates(null)}
          onRefreshDashboardData={onRefreshDashboardData} />
      </Suspense>
    );
    const idle = !batchFlowOpen && !importExitBlocked && !importPreset && !importFile && memberRole !== 'viewer';
    const batches = idle && displayedScope && <Suspense fallback={null}>
      <LazyImportUpdateBatches key={getPayloadRequestScopeKey(payload) + memberRole} isOwner={memberRole === 'owner'}
        payload={payload} scope={displayedScope} tables={tableModules} onResume={setRestored} target={target}
        onReplace={(file, resume) => setUpdates({ files: [file], scope: displayedScope, resume })}
        onRefresh={onRefreshDashboardData} />
    </Suspense>;
    if (target && !restored) return batches || <p role="alert">请返回复盘核对权限。</p>;
    return (
      <div className="sheet-stack import-flow">
        <div className="import-entry-tabs" role="tablist" aria-label="数据源导入方式" onKeyDown={handleTabListKeyDown}>
          <button
            id="import-entry-file-tab"
            type="button"
            role="tab"
            aria-selected={importEntryMode === 'file'}
            aria-controls="import-entry-file-panel"
            tabIndex={importEntryMode === 'file' ? 0 : -1}
            className={importEntryMode === 'file' ? 'active' : ''}
            onClick={() => setImportEntryMode('file')}
          >
            <IconUpload aria-hidden="true" /><span>上传文件</span><small>CSV / XLSX / XLSM</small>
          </button>
          <button
            id="import-entry-connector-tab"
            disabled={importExitBlocked || batchFlowOpen || !!target}
            type="button"
            role="tab"
            aria-selected={importEntryMode === 'connector'}
            aria-controls="import-entry-connector-panel"
            tabIndex={importEntryMode === 'connector' ? 0 : -1}
            className={importEntryMode === 'connector' ? 'active' : ''}
            onClick={() => setImportEntryMode('connector')}
          >
            <IconLink aria-hidden="true" /><span>连接器</span><small>{payload.config.connectors?.length ?? 0} 个已保存</small>
          </button>
        </div>
        {importEntryMode === 'file' ? (
          <div id="import-entry-file-panel" role="tabpanel" aria-labelledby="import-entry-file-tab">
        <div className="sheet-banner">选择文件只保留在本地，不会自动上传或扫描。可直接导入，也可主动预演检测且不写入数据。</div>
        {idle && <ImportReservation key={memberRole} />}
        {batches}
        {importPreset && (
          <div className="import-retry-banner">
            <strong>{importPreset.resumeSealedPreview ? '继续确认封存的导入计划' : '按历史任务重新导入'}</strong>
            <span>
              已带入 {importPreset.tableName || importPreset.tableKey || '目标表'} 的“{jobActionLabel(importPreset.mode)}”规则。
              {importPreset.resumeSealedPreview
                ? ` 正在复用已解析文件${importPreset.filename ? `：${importPreset.filename}` : ''}，无需重选。`
                : ` 请选择本地文件${importPreset.filename ? `：${importPreset.filename}` : ''}。`}
            </span>
            {envelope?.job.updateBatch && <span>属于 {envelope.job.updateBatch.tableKeys.length} 表更新批次 · {envelope.job.updateBatch.batchKey}。本次只确认当前表。</span>}
            {restored && <Button disabled={unresolvedTask} onClick={() => {
              if (unresolvedTask) return;
              resetFileSelection();
              setRestored(null);
            }}>返回多表更新</Button>}
          </div>
        )}
        <div className="import-upload-methods" role="group" aria-label="选择文件上传方式">
          <label
            className={fileSelectionLocked || batchFlowOpen ? 'upload-box disabled' : 'upload-box'}
          >
            <IconUpload aria-hidden="true" />
            <span>{importFile ? importFile.name : preparedFromServer ? importPreset?.filename || '已封存的导入文件' : '选择单个 CSV / Excel 工作簿'}</span>
            <small>{importFile
              ? `${formatCompactNumber(importFile.size)} 字节 · ${importTask.upload ? '已上传' : '尚未上传'}`
              : preparedFromServer
                ? replanJob ? '文件已暂存，可采用组合键重新预演' : '文件已暂存，确认时只提交同一封存计划'
                : '普通导入：新建、追加、合并或替换一个数据源'}</small>
            <input
              className="upload-file-input"
              type="file"
              accept=".csv,.xls,.xlsx,.xlsm,.xlsb"
              aria-label={importFile ? `重新选择导入文件，当前为 ${importFile.name}` : '选择单个 CSV 或 Excel 工作簿导入文件'}
              disabled={fileSelectionLocked || batchFlowOpen}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = '';
                if (file) handleImportFileChange(file);
              }}
            />
          </label>
          {tableModules.length && !importPreset && memberRole !== 'viewer' ? (
            <label className={fileSelectionLocked || batchFlowOpen ? 'upload-box disabled' : 'upload-box'}>
              <IconUpload aria-hidden="true" />
              <span>多文件更新预演</span>
              <small>为每份文件选择已有表和更新方式，统一预演后逐份确认</small>
              <input className="upload-file-input" type="file" multiple accept=".csv,.xls,.xlsx,.xlsm,.xlsb"
                aria-label="选择多个 CSV 或 Excel 文件更新已有表" disabled={fileSelectionLocked || batchFlowOpen}
                onChange={(event) => {
                  const files = Array.from(event.currentTarget.files ?? []);
                  event.currentTarget.value = '';
                  if (!files.length || fileSelectionLocked || batchFlowOpen || !validateImportScope(displayedScope) || !displayedScope) return;
                  if (files.length > 200) {
                    Toast.warning('一次最多预演 200 份文件，请分次选择。');
                    return;
                  }
                  if (files.some(file => !/\.(csv|xls|xlsx|xlsm|xlsb)$/i.test(file.name))) {
                    Toast.warning('请只选择 CSV 或 Excel 工作簿。');
                    return;
                  }
                  resetFileSelection();
                  setUpdates({ files, scope: displayedScope });
                }} />
            </label>
          ) : (
          <button
            type="button"
            className={`upload-box batch-upload-option${batchFlowOpen ? ' active' : ''}`}
            disabled={fileSelectionLocked || batchFlowOpen || Boolean(importPreset)}
            onClick={() => {
              setBatchFolderSelection(null);
              setBatchFlowOpen(true);
            }}
          >
            <IconUpload aria-hidden="true" />
            <span>选择多个 CSV / Excel 工作簿</span>
            <small>首次批量导入：同表头连续追加，不同表头分别新建</small>
          </button>
          )}
          <label className={fileSelectionLocked || batchFlowOpen || importPreset ? 'upload-box folder-upload-option disabled' : 'upload-box folder-upload-option'}>
            <IconUpload aria-hidden="true" />
            <span>选择文件夹</span>
            <small>读取完整目录结构；选择后再确认是否复制文件夹副本到项目内</small>
            <input
              className="upload-file-input"
              type="file"
              multiple
              aria-label="选择包含 CSV 或 Excel 工作簿的文件夹"
              disabled={fileSelectionLocked || batchFlowOpen || Boolean(importPreset)}
              ref={(input) => {
                if (!input) return;
                input.setAttribute('webkitdirectory', '');
                input.setAttribute('directory', '');
              }}
              onChange={(event) => {
                const files = Array.from(event.currentTarget.files ?? []);
                event.currentTarget.value = '';
                if (files.length) handleImportFolderSelection(files);
              }}
            />
          </label>
        </div>
        {batchFlowOpen ? (
          <Suspense fallback={<div className="import-connector-loading"><span>正在加载批量导入</span></div>}>
            <LazyBatchImportFlow
              renderAnalysis={renderAnalysis}
              existingTableCount={tableModules.length}
              displayedScope={displayedScope}
              initialSelection={batchFolderSelection}
              onActivated={resetFileSelection}
              onActivityChange={setBatchExitBlocked}
              onExit={() => {
                setBatchFlowOpen(false);
                setBatchFolderSelection(null);
              }}
              onRefreshDashboardData={onRefreshDashboardData}
            />
          </Suspense>
        ) : <>
          <ImportTaskError message={importTask.error} uncertain={outcomeUnknown} />
          {envelope?.job.status === 'succeeded' && envelope.importResult ? (
          <LazyImportTaskReceipt
              envelope={envelope}
              upload={importTask.upload}
              onImportAnother={resetFileSelection}
          >
            {refreshedJob === envelope.job.jobKey && renderAnalysis([envelope.importResult.tableKey])}
          </LazyImportTaskReceipt>
        ) : importFile || preparedImport || replanJob ? (
          <>
            {importPreview ? <>
              <div className="import-summary">
                <article>
                  <span>数据行</span>
                  <strong>{importPreview.rowCountExact && importPreview.rowCount !== null ? formatCompactNumber(importPreview.rowCount) : '导入时确认'}</strong>
                </article>
                <article><span>字段数</span><strong>{importPreview.fieldCount}</strong></article>
                <article><span>匹配表</span><strong>{previewMatches.length}</strong></article>
              </div>
              <div className="import-section">
                <div className="import-section-title">
                  <strong>字段结构匹配</strong>
                  <span>{previewMatches.length ? '发现同构表；当前动作仍以你的显式选择为准。' : '没有字段完全一致的已有表。'}</span>
                </div>
                {previewMatches.length ? (
                  <div className="import-match-list">
                    {previewMatches.map((match) => (
                      <button key={match.tableKey} type="button" disabled={fileSelectionLocked}
                        className={importMode !== 'create' && match.tableKey === targetTableKey ? 'active' : ''} onClick={() => {
                          applyTargetPolicy(match.tableKey);
                          if (importMode === 'create') Toast.info('当前仍将新建表。要更新此表，请在下方选择合并、追加或替换。');
                        }}>
                        <strong>{match.tableName}</strong>
                        <span>{match.matchType === 'exactOrder' ? '字段和顺序完全一致' : '字段完全一致，顺序不同'} · {match.fieldCount} 字段</span>
                      </button>
                    ))}
                  </div>
                ) : <div className="import-empty-match">预演未发现可直接合并的同构表。</div>}
              </div>
            </> : (
              <div className="import-local-file-note">
                <strong>文件已在本地待命</strong>
                <span>尚未上传、解析或读取行列。点击“直接导入”后开始处理；“预演检测”不会写入业务数据。</span>
              </div>
            )}
            {importFile && !importPreset && !importPreview && !fileSelectionLocked && !importTask.upload
              && importMode === 'create' && memberRole !== 'viewer' && (
              <ImportUpdateChoices payload={payload} tables={tableModules} filename={importFile.name}
                onChoose={(key, mode, history) => {
                  applyTargetPolicy(key);
                  setImportMode(mode);
                  if (history) setReviewRevision(current => current + 1);
                }} />
            )}
            <div className="import-section">
              <div className="import-section-title">
                <strong>导入动作</strong>
                <span>导入动作和唯一键共同决定新增、覆盖或跳过。</span>
              </div>
              <div className="import-mode-grid">
                {IMPORT_MODE_OPTIONS.map((option) => {
                  const disabled = fileSelectionLocked || (option.value !== 'create' && !tableModules.length);
                  return (
                    <button
                      key={option.value}
                      type="button"
                      className={importMode === option.value ? 'active' : ''}
                      disabled={disabled}
                      onClick={() => setImportMode(option.value)}
                    >
                      <strong>{option.label}</strong>
                      <span>{option.description}</span>
                    </button>
                  );
                })}
              </div>
            </div>
            {importMode !== 'create' && (
              <div className="import-section">
                <div className="import-section-title">
                  <strong>目标数据表</strong>
                  <span>{selectedMatch
                    ? `当前匹配：${selectedMatch.tableName}`
                    : importMode === 'replace'
                      ? '请选择要由本次文件整体替换的目标表。'
                      : '请选择字段结构一致的目标表。'}</span>
                </div>
                <Select
                  value={targetTableKey}
                  disabled={fileSelectionLocked}
                  className="ui-control-full-width"
                  optionList={targetOptions}
                  // Semi 的单选 onChange 等关闭动画结束才触发，下一次预演或导入可能已发出。
                  onSelect={(value) => { if (value !== targetTableKey) applyTargetPolicy(String(value)); }}
                />
              </div>
            )}
            {importMode === 'merge' && (
              <>
                <div className="import-section">
                  <div className="import-section-title">
                    <strong>唯一键</strong>
                    <span>可多选字段组成联合唯一键，用来识别同一记录。</span>
                  </div>
                  <div className="unique-field-grid">
                    {targetColumns.map((column) => (
                      <label key={column} className={uniqueFields.includes(column) ? 'active' : ''}>
                        <input
                          type="checkbox"
                          disabled={fileSelectionLocked}
                          checked={uniqueFields.includes(column)}
                          onChange={() => toggleUniqueField(column)}
                        />
                        <span>{column}</span>
                      </label>
                    ))}
                  </div>
                </div>
                {impact && <div className="su-impact">
                  <strong>{targetTableName} · {uniqueFields.length ? uniqueFields.join(' ＋ ') : '待选择唯一键'}</strong>
                  <span>冲突处理 · {IMPORT_CONFLICT_OPTIONS.find(option => option.value === conflictRule)?.label}　{previewMatchesCurrentSpec ? '已按当前条件预演' : '建议先预演当前条件'}</span>
                  <span>当前引用 · {impact.relationships.length} 条关系 / {impact.views.length} 个视图 / {impact.widgets.length} 个组件</span>
                </div>}
                {uniqueFields.length > 0 && (
                  <Suspense fallback={null}>
                    <LazyImportMergePreview selectedMatch={needsPreview ? undefined : selectedMatch}
                      currentRulePreview={previewMatchesCurrentSpec ? importPreview?.customRulePreview : undefined}
                      job={mergeJob} disabled={!canAdoptKeys}
                      onSelectKeys={fields => {
                        if (!canAdoptKeys) return;
                        setUniqueFields(fields);
                        setReviewRevision(current => current + 1);
                      }}
                      uniqueFields={uniqueFields} conflictRule={conflictRule} targetTableKey={targetTableKey} />
                  </Suspense>
                )}
                <div className="import-section">
                  <div className="import-section-title">
                    <strong>重复时处理</strong>
                    <span>这个规则会保存为目标表的默认导入策略，下次自动带出。</span>
                  </div>
                  <div className="conflict-rule-list">
                    {IMPORT_CONFLICT_OPTIONS.map((option) => (
                      <button
                        key={option.value}
                        type="button"
                        disabled={fileSelectionLocked}
                        className={conflictRule === option.value ? 'active' : ''}
                        onClick={() => setConflictRule(option.value)}
                      >
                        <strong>{option.label}</strong>
                        <span>{option.description}</span>
                      </button>
                    ))}
                  </div>
                </div>
              </>
            )}
            {importMode === 'append' && <div className="import-warning">直接追加不会判断重复数据，适合流水日志或明确不会重复的导入。</div>}
            {importMode === 'replace' && <div className="import-warning danger">替换整表会先创建恢复点，再清空目标表原始数据并写入本次文件。</div>}
            {pendingSchemaChange && (
              <LazyImportSchemaChangeReport change={pendingSchemaChange} targetName={targetTableName} />
            )}
            <OperationFeedback
              status={taskOperationStatus}
              receipt={taskOperationReceipt}
              elapsedMs={importTask.elapsedMs}
              error={importTask.error}
              hasPreviousResult={Boolean(importPreview)}
              onCancel={async () => {
                const envelope = await importTask.cancel();
                if (!envelope) return;
                if (envelope.job.status === 'canceled') {
                  Toast.info('导入任务已取消');
                } else if (envelope.job.status === 'succeeded') {
                  Toast.warning('任务已在取消前完成并提交，请勿重复导入。');
                } else if (envelope.job.status === 'preview-ready') {
                  Toast.info('预演已在取消前完成，可核对结果后继续。');
                }
              }}
              onRetry={canPreview ? previewCurrentImportRule : undefined}
            />
            {needsPreview && !importTask.active && <div className="import-warning" role="status">请按当前规则重新预演，核对结果后再导入。</div>}
            <div className="import-actions">
              <Button onClick={resetFileSelection} disabled={unresolvedTask}>重新选择</Button>
              <Button
                loading={importTask.active && importTask.intent === 'preview'}
                disabled={!canPreview}
                onClick={previewCurrentImportRule}
              >
                {outcomeUnknown && canPreview ? '按原请求重试预演' : '预演检测（不写入）'}
              </Button>
              <Button
                theme="solid"
                type={pendingSchemaChange ? 'danger' : 'primary'}
                loading={importTask.active && importTask.intent !== 'preview'}
                disabled={!canDirect}
                aria-describedby={pendingSchemaChange ? 'import-schema-change-impact' : undefined}
                onClick={submitImport}
              >
                {outcomeUnknown && canDirect
                  ? importTask.intent === 'commit' ? '核对原任务' : '核对或重试原导入'
                  : pendingSchemaChange ? '确认覆盖整表' : previewMatchesCurrentSpec ? '按预演结果导入' : '直接导入'}
                {!outcomeUnknown && (importMode === 'create'
                  ? ` · 用「${importFile?.name || importPreset?.filename || '已封存文件'}」新建表`
                  : ` · ${pendingSchemaChange ? '' : jobActionLabel(importMode)}「${targetTableName || '待选择目标'}」`)}
              </Button>
            </div>
          </>
          ) : null}
        </>}
          </div>
        ) : (
          <div id="import-entry-connector-panel" role="tabpanel" aria-labelledby="import-entry-connector-tab">
            <Suspense fallback={<div className="import-connector-loading"><span>正在加载连接器配置</span></div>}>
              <LazyConnectorConfigSection
                key={getPayloadRequestScopeKey(payload)}
                visible
                connectors={payload.config.connectors ?? []}
                tableModules={tableModules}
                memberRole={memberRole}
                onClose={() => setImportEntryMode('file')}
                {...connectorActions}
              />
            </Suspense>
          </div>
        )}
      </div>
    );
}
