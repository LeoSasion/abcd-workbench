import { isWorkspaceTableModule } from './workspaceNavigation';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconLink, IconUpload } from '@douyinfe/semi-icons';

import type { ConnectorConfigActions } from './ConnectorConfigSection';
import type { BatchFolderSelection } from './BatchImportFlow';
import { formatCompactNumber } from './dashboardModel';
import { jobActionLabel, type ImportRetryPreset } from './importJobModel';
import { IMPORT_CONFLICT_OPTIONS, IMPORT_MODE_OPTIONS } from './importOptions';
import { ImportTaskError, OperationFeedback } from './OperationFeedback';
import { handleTabListKeyDown } from './tabKeyboardNavigation';
import { usePersistentImportTask } from './usePersistentImportTask';
import { getPayloadRequestScope, getPayloadRequestScopeKey, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type {
  DashboardDataPayload,
  ImportConflictRule,
  ImportMode,
  ImportUniqueKeyProfile,
  OperationStatus,
  WorkspaceMemberRole,
} from './types';
import './styles-import.css';

const LazyImportSchemaChangeReport = lazy(() => import('./ImportTaskReceipt').then((module) => ({ default: module.ImportSchemaChangeReport })));
const LazyImportTaskReceipt = lazy(() => import('./ImportTaskReceipt').then((module) => ({ default: module.ImportTaskReceipt })));
const LazyBatchImportFlow = lazy(() => import('./BatchImportFlow').then((module) => ({ default: module.BatchImportFlow })));

const LazyConnectorConfigSection = lazy(async () => {
  const module = await import('./ConnectorConfigSection');
  return { default: module.ConnectorConfigSection };
});

function sameStringList(left: string[] = [], right: string[] = []) {
  return left.length === right.length && left.every((item, index) => item === right[index]);
}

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
  onExitBlockedChange,
  importPreset,
}: {
  payload: DashboardDataPayload;
  activeTableKey?: string;
  contextTableKey: string;
  onImportComplete: (data: DashboardDataPayload | undefined, result?: { tableKey?: string; moduleKey?: string }) => void;
  onRefreshDashboardData: (scope?: WorkspaceRequestScope) => Promise<void>;
  connectorActions: ConnectorConfigActions;
  memberRole: WorkspaceMemberRole;
  onClose: () => void;
  onExitBlockedChange: (blocked: boolean) => void;
  importPreset: ImportRetryPreset | null;
}) {
  const [importEntryMode, setImportEntryMode] = useState<'file' | 'connector'>('file');
  const [batchFlowOpen, setBatchFlowOpen] = useState(false);
  const [batchExitBlocked, setBatchExitBlocked] = useState(false);
  const [batchFolderSelection, setBatchFolderSelection] = useState<BatchFolderSelection | null>(null);
  const [fileDraft, setImportFile] = useState<{ file: File; scope?: WorkspaceRequestScope } | null>(null);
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
  const preparedFromServer = Boolean(importPreset?.resumeSealedPreview && importTask.phase === 'preview-ready');
  const fileSelectionLocked = unresolvedTask || preparedFromServer;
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
  function handleImportFileChange(file: File) {
    if (fileSelectionLocked) {
      Toast.warning(outcomeUnknown
        ? '上一次导入结果尚未确认，请先保持当前文件和规则核对或重试。'
        : '当前导入任务仍在处理，请先等待完成或取消。');
      return;
    }
    setImportFile({ file, scope: importPreset?.requestScope ?? displayedScope });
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
  const currentSpecSignature = importSpecSignature(importMode, targetTableKey, uniqueFields, conflictRule);
  const previewMatchesCurrentSpec = importTask.phase === 'preview-ready'
    && importTask.previewSpecSignature === currentSpecSignature;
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
    if (!importFile) {
      Toast.warning('请先选择导入文件');
      return;
    }
    if (!validateImportRules('请先选择唯一键')) return;
    const scope = fileDraft?.scope;
    if (!outcomeUnknown && !validateImportScope(scope)) return;
    const envelope = await importTask.preview(importFile, importSpec, currentSpecSignature, scope);
    if (envelope?.job.status === 'preview-ready') {
      const schemaChange = envelope.preview?.schemaChange ?? envelope.job.preview?.schemaChange;
      if (schemaChange?.confirmationRequired) {
        Toast.warning('字段结构有变化；尚未覆盖，请核对报告。');
      } else {
        Toast.success('已按当前规则重新预估');
      }
    }
  }
  async function submitImport() {
    if (!importFile && !preparedImport) {
      Toast.warning('请先选择导入文件');
      return;
    }
    if (!validateImportRules('覆盖合并前需要设置唯一键')) return;
    const scope = preparedImport ? envelope?.job : fileDraft?.scope;
    if (!outcomeUnknown && !validateImportScope(scope)) return;
    const response = await importTask.direct(importFile, importSpec, currentSpecSignature, scope);
    if (!response || !isCurrentWorkspaceRequestScope(response.job)) return;
    const schemaChange = response.preview?.schemaChange ?? response.job.preview?.schemaChange;
    if (response.job.status === 'preview-ready' && schemaChange?.confirmationRequired) {
      Toast.warning('字段变化，已暂停；请核对报告');
      return;
    }
    if (response.job.status !== 'succeeded' || !response.importResult) return;
    const result = response.importResult;
    const refreshed = response.dashboardData || await onRefreshDashboardData(response.job).then(() => true, () => false);
    if (!isCurrentWorkspaceRequestScope(response.job)) return;
    if (refreshed) onImportComplete(response.dashboardData, result);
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
    const importPreview = envelope?.preview ?? envelope?.job.preview ?? null;
    const previewMatches = Array.isArray(importPreview?.matches) ? importPreview.matches : [];
    const targetColumns = targetTableKey ? payload.tableColumns[targetTableKey] ?? [] : [];
    const selectedMatch = previewMatches.find((match) => match.tableKey === targetTableKey);
    const selectedPolicyFields = selectedMatch?.policy?.uniqueFields ?? [];
    const selectedPolicyRule = selectedMatch?.policy?.conflictRule ?? 'overwrite';
    const selectedPolicyQuality = selectedMatch?.policyQuality ?? null;
    const selectedPolicyMergePlan = selectedMatch?.policyMergePlan ?? null;
    const currentRulePreview = importPreview?.customRulePreview ?? null;
    const canUseCurrentRulePreview = Boolean(
      currentRulePreview
      && currentRulePreview.tableKey === targetTableKey
      && currentRulePreview.conflictRule === conflictRule
      && sameStringList(uniqueFields, currentRulePreview.uniqueFields),
    );
    const canUsePolicyQuality = Boolean(
      selectedPolicyQuality
      && uniqueFields.length > 0
      && sameStringList(uniqueFields, selectedPolicyFields),
    );
    const canUsePolicyMergePlan = canUsePolicyQuality && selectedPolicyRule === conflictRule;
    const uniqueKeyQuality = (
      canUseCurrentRulePreview
        ? currentRulePreview?.quality ?? null
        : canUsePolicyQuality ? selectedPolicyQuality as ImportUniqueKeyProfile : null
    );
    const mergePlan = (
      canUseCurrentRulePreview && currentRulePreview?.mergePlan?.canEstimate
        ? currentRulePreview.mergePlan
        : canUsePolicyMergePlan && selectedPolicyMergePlan?.canEstimate ? selectedPolicyMergePlan : null
    );
    const hasExactRulePreview = Boolean(canUseCurrentRulePreview || canUsePolicyMergePlan);
    const targetOptions = importMode !== 'replace' && previewMatches.length
      ? previewMatches.map((match) => ({ label: match.tableName, value: match.tableKey }))
      : tableModules.map((module) => ({ label: module.name, value: module.tableKey }));
    const schemaChange = importPreview?.schemaChange;
    const pendingSchemaChange = importMode === 'replace'
      && previewMatchesCurrentSpec
      && schemaChange?.confirmationRequired === true
      ? schemaChange
      : null;
    const targetTableName = selectedMatch?.tableName
      || tableModules.find((module) => module.tableKey === targetTableKey)?.name
      || targetTableKey;
    const canSubmit = Boolean(
      (importFile || preparedImport)
      && !importTask.active
      && !missingTarget
      && !missingUniqueFields,
    );
    const uncertaintyMatchesCurrentSpec = !outcomeUnknown || matchesUnknownSpec;
    const canPreview = Boolean(importFile) && canSubmit && !pendingSchemaChange && uncertaintyMatchesCurrentSpec
      && (!outcomeUnknown || importTask.intent === 'preview');
    const canDirect = canSubmit && uncertaintyMatchesCurrentSpec
      && (!outcomeUnknown || importTask.intent !== 'preview');
    const taskOperationStatus: OperationStatus = importTask.active
      ? 'running'
      : importTask.phase === 'failed' || importTask.phase === 'preview-stale'
        ? 'failed'
        : importTask.phase === 'canceled'
          ? 'canceled'
          : importTask.phase === 'succeeded' || importTask.phase === 'preview-ready'
            ? 'succeeded'
            : 'idle';
    const operation = envelope?.operation;
    const taskOperationReceipt = operation
      ? {
        ...operation,
        stage: envelope.job.stage || operation.stage,
        progress: envelope.job.progress ?? operation.progress,
        message: envelope.job.message || operation.message,
      }
      : null;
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
        {importPreset && (
          <div className="import-retry-banner">
            <strong>{importPreset.resumeSealedPreview ? '继续确认封存的导入计划' : '按历史任务重新导入'}</strong>
            <span>
              已带入 {importPreset.tableName || importPreset.tableKey || '目标表'} 的“{jobActionLabel(importPreset.mode)}”规则。
              {importPreset.resumeSealedPreview
                ? ` 正在复用已解析文件${importPreset.filename ? `：${importPreset.filename}` : ''}，无需重选。`
                : ` 请选择本地文件${importPreset.filename ? `：${importPreset.filename}` : ''}。`}
            </span>
          </div>
        )}
        <div className="import-upload-methods" role="group" aria-label="选择文件上传方式">
          <label
            className={fileSelectionLocked || batchFlowOpen ? 'upload-box disabled' : 'upload-box'}
          >
            <IconUpload aria-hidden="true" />
            <span>{importFile ? importFile.name : preparedFromServer ? importPreset?.filename || '已封存的导入文件' : '选择单个 CSV / Excel 工作簿'}</span>
            <small>{importFile
              ? `${formatCompactNumber(importFile.size)} 字节 · 尚未上传`
              : preparedFromServer
                ? '文件已上传并解析；确认时只提交同一封存计划'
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
          <button
            type="button"
            className={`upload-box batch-upload-option${batchFlowOpen ? ' active' : ''}`}
            disabled={fileSelectionLocked || Boolean(importPreset)}
            onClick={() => {
              setBatchFolderSelection(null);
              setBatchFlowOpen(true);
            }}
          >
            <IconUpload aria-hidden="true" />
            <span>选择多个 CSV / Excel 工作簿</span>
            <small>首次批量导入：同表头连续追加，不同表头分别新建</small>
          </button>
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
              existingTableCount={tableModules.length}
              displayedScope={displayedScope}
              initialSelection={batchFolderSelection}
              onActivated={() => {
                setImportFile(null);
                setImportMode('create');
                setUniqueFields([]);
                resetImportTaskForFile(null);
              }}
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
              onImportAnother={() => {
                setImportFile(null);
                setImportMode('create');
                setUniqueFields([]);
                resetImportTaskForFile(null);
              }}
          />
        ) : importFile || preparedImport ? (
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
                      <button key={match.tableKey} type="button" className={match.tableKey === targetTableKey ? 'active' : ''} onClick={() => applyTargetPolicy(match.tableKey)}>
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
            <div className="import-section">
              <div className="import-section-title">
                <strong>导入动作</strong>
                <span>导入动作和唯一键共同决定新增、覆盖或跳过。</span>
              </div>
              <div className="import-mode-grid">
                {IMPORT_MODE_OPTIONS.map((option) => {
                  const disabled = option.value !== 'create' && !tableModules.length;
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
                  className="ui-control-full-width"
                  optionList={targetOptions}
                  onChange={(value) => applyTargetPolicy(String(value))}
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
                          checked={uniqueFields.includes(column)}
                          onChange={() => toggleUniqueField(column)}
                        />
                        <span>{column}</span>
                      </label>
                    ))}
                  </div>
                </div>
                {uniqueFields.length > 0 && (
                  <div className="import-section">
                    <div className="import-section-title">
                      <strong>唯一键质量</strong>
                      <span>
                        {canUseCurrentRulePreview
                          ? '按当前唯一键和冲突规则预估。'
                          : canUsePolicyMergePlan
                            ? '按目标表已保存的导入策略预估。'
                            : canUsePolicyQuality
                              ? '冲突规则已变化，建议重新预估。'
                              : selectedPolicyQuality
                                ? '唯一键已变化，建议重新预估。'
                                : '目标表暂无唯一键质量数据。'}
                      </span>
                    </div>
                    <div className="import-rule-preview-actions">
                      <span>{hasExactRulePreview
                        ? '当前页面显示的新增、覆盖、跳过数量与这组规则一致。'
                        : '预演检测不会写入数据，只会按当前选择计算预计结果。'}</span>
                    </div>
                    {uniqueKeyQuality ? (
                      <>
                        <div className="import-key-quality">
                          <article>
                            <span>有效唯一键</span>
                            <strong>{formatCompactNumber(uniqueKeyQuality.validKeyRows)}</strong>
                            <em>/ {formatCompactNumber(uniqueKeyQuality.totalRows)} 行</em>
                          </article>
                          <article className={uniqueKeyQuality.duplicateRowsInFile ? 'warning' : ''}>
                            <span>文件内重复</span>
                            <strong>{formatCompactNumber(uniqueKeyQuality.duplicateRowsInFile)}</strong>
                            <em>{formatCompactNumber(uniqueKeyQuality.duplicateKeyCount)} 组重复键</em>
                          </article>
                          <article className={uniqueKeyQuality.emptyKeyRows ? 'danger' : ''}>
                            <span>整组为空</span>
                            <strong>{formatCompactNumber(uniqueKeyQuality.emptyKeyRows)}</strong>
                            <em>无法判断是否重复</em>
                          </article>
                          <article className={uniqueKeyQuality.partialEmptyKeyRows ? 'safe' : ''}>
                            <span>部分空字段</span>
                            <strong>{formatCompactNumber(uniqueKeyQuality.partialEmptyKeyRows)}</strong>
                            <em>仍按组合键匹配</em>
                          </article>
                        </div>
                        {uniqueKeyQuality.partialEmptyKeyRows > 0 && (
                          <div className="import-warning">
                            {formatCompactNumber(uniqueKeyQuality.partialEmptyKeyRows)} 行含部分空字段，仍参与组合键匹配；只有整组为空时无法判重。
                          </div>
                        )}
                        {uniqueKeyQuality.duplicateRowsInFile > 0 && (
                          <div className="import-warning danger">
                            文件内有重复唯一键；覆盖时保留最后一行。
                          </div>
                        )}
                        {uniqueKeyQuality.emptyKeyRows > 0 && (
                          <div className="import-warning danger">
                            {formatCompactNumber(uniqueKeyQuality.emptyKeyRows)} 行整组唯一键为空，无法判重，将作为新记录导入。
                          </div>
                        )}
                        {mergePlan && (
                          <div className={mergePlan.willAbort ? 'import-merge-plan danger' : 'import-merge-plan'}>
                            <article>
                              <span>预计新增</span>
                              <strong>{formatCompactNumber(mergePlan.insertedRows)}</strong>
                              <em>新记录</em>
                            </article>
                            <article>
                              <span>{mergePlan.conflictRule === 'fillEmpty' ? '预计补齐' : '预计覆盖'}</span>
                              <strong>{formatCompactNumber(mergePlan.conflictRule === 'fillEmpty' ? mergePlan.updatedRows : mergePlan.overwrittenRows)}</strong>
                              <em>{mergePlan.conflictRule === 'fillEmpty' ? '补空值行' : '已有记录'}</em>
                            </article>
                            <article>
                              <span>预计跳过</span>
                              <strong>{formatCompactNumber(mergePlan.skippedRows)}</strong>
                              <em>不写入</em>
                            </article>
                            <article>
                              <span>导入后行数</span>
                              <strong>{formatCompactNumber(mergePlan.afterRows)}</strong>
                              <em>当前 {formatCompactNumber(mergePlan.beforeRows)} 行</em>
                            </article>
                            {mergePlan.willAbort && (
                              <div className="import-warning danger">
                                当前规则遇重复即终止；预检已发现冲突，执行将取消。
                              </div>
                            )}
                            {mergePlan.conflictRule === 'overwrite'
                              && (mergePlan.existingConflictRows ?? 0) > mergePlan.overwrittenRows && (
                              <div className="import-warning">
                                {formatCompactNumber(mergePlan.existingConflictRows ?? 0)} 条历史重复记录将由本次 {formatCompactNumber(mergePlan.overwrittenRows)} 行覆盖清理，导入后总行数可能下降。
                              </div>
                            )}
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="import-warning">
                        当前选择的唯一键还没有预检摘要。可以继续导入，后端会按这组字段执行去重，并把检查结果写入导入任务日志。
                      </div>
                    )}
                  </div>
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
              onRetry={importTask.intent === 'preview' ? () => void previewCurrentImportRule() : () => void submitImport()}
            />
            <div className="import-actions">
              <Button onClick={() => {
                if (importTask.active) return;
                setImportFile(null);
                setImportMode('create');
                setUniqueFields([]);
                resetImportTaskForFile(null);
              }} disabled={importTask.active || importTask.phase === 'outcome-unknown'}>重新选择</Button>
              <Button
                loading={importTask.active && importTask.intent === 'preview'}
                disabled={!canPreview}
                onClick={previewCurrentImportRule}
              >
                预演检测（不写入）
              </Button>
              <Button
                theme="solid"
                type={pendingSchemaChange ? 'danger' : 'primary'}
                loading={importTask.active && importTask.intent !== 'preview'}
                disabled={!canDirect}
                aria-describedby={pendingSchemaChange ? 'import-schema-change-impact' : undefined}
                onClick={submitImport}
              >
                {pendingSchemaChange ? '确认覆盖整表' : previewMatchesCurrentSpec ? '按预演结果导入' : '直接导入'}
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
