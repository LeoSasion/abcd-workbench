import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { getEventListeners } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { createPatternForbidder, createPatternRequirement } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const projectRoot = path.resolve(import.meta.dirname, '..');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const appPanelBodyPath = path.join(projectRoot, 'frontend', 'src', 'AppPanelBody.tsx');
const talentPanelPath = path.join(projectRoot, 'frontend', 'src', 'TalentManagementPanel.tsx');
const tableImportPanelPath = path.join(projectRoot, 'frontend', 'src', 'TableImportPanel.tsx');
const importApiPath = path.join(projectRoot, 'frontend', 'src', 'importApi.ts');
const importFolderApiPath = path.join(projectRoot, 'frontend', 'src', 'importFolderApi.ts');
const importJobModelPath = path.join(projectRoot, 'frontend', 'src', 'importJobModel.ts');
const persistentImportTaskPath = path.join(projectRoot, 'frontend', 'src', 'usePersistentImportTask.ts');
const batchImportModelPath = path.join(projectRoot, 'frontend', 'src', 'batchImportModel.ts');
const batchImportTaskPath = path.join(projectRoot, 'frontend', 'src', 'useBatchImportTask.ts');
const batchImportFlowPath = path.join(projectRoot, 'frontend', 'src', 'BatchImportFlow.tsx');
const importTaskReceiptPath = path.join(projectRoot, 'frontend', 'src', 'ImportTaskReceipt.tsx');
const operationFeedbackPath = path.join(projectRoot, 'frontend', 'src', 'OperationFeedback.tsx');
const jobsWorkspacePath = path.join(projectRoot, 'frontend', 'src', 'JobsWorkspace.tsx');
const workspaceSwitcherPath = path.join(projectRoot, 'frontend', 'src', 'WorkspaceSwitcher.tsx');
const formulaManagementPanelPath = path.join(projectRoot, 'frontend', 'src', 'FormulaManagementPanel.tsx');
const aiAssistantPanelPath = path.join(projectRoot, 'frontend', 'src', 'AiAssistantPanel.tsx');
const webAgentRunsPath = path.join(projectRoot, 'frontend', 'src', 'useWebAgentRuns.ts');
const webAgentApiPath = path.join(projectRoot, 'frontend', 'src', 'webAgentApi.ts');
const configPanelPath = path.join(projectRoot, 'frontend', 'src', 'ConfigCodePanel.tsx');
const inspectorPath = path.join(projectRoot, 'frontend', 'src', 'DashboardInspectorPanel.tsx');
const widgetPropertiesPath = path.join(projectRoot, 'frontend', 'src', 'DashboardWidgetPropertiesPanel.tsx');
const hookPath = path.join(projectRoot, 'frontend', 'src', 'useLatestRequest.ts');
const operationHookPath = path.join(projectRoot, 'frontend', 'src', 'useOperationRequest.ts');
const relationshipPath = path.join(projectRoot, 'frontend', 'src', 'RelationshipWorkspace.tsx');
const relationshipControllerPath = path.join(projectRoot, 'frontend', 'src', 'useRelationshipWorkbenchController.ts');
const widgetPath = path.join(projectRoot, 'frontend', 'src', 'DashboardWidgetCard.tsx');
const relationshipWidgetPath = path.join(projectRoot, 'frontend', 'src', 'DashboardRelationshipWidgetCard.tsx');
const tableQueryHookPath = path.join(projectRoot, 'frontend', 'src', 'useTableQueryResult.ts');
const tableFieldsPanelPath = path.join(projectRoot, 'frontend', 'src', 'TableFieldsPanel.tsx');
const systemStatusPanelPath = path.join(projectRoot, 'frontend', 'src', 'SystemStatusPanel.tsx');
const sourceViewActionsPath = path.join(projectRoot, 'frontend', 'src', 'useSourceViewActions.ts');
const metadataActionsPath = path.join(projectRoot, 'frontend', 'src', 'useMetadataActions.ts');
const app = fs.readFileSync(appPath, 'utf8');
const appPanelBody = fs.readFileSync(appPanelBodyPath, 'utf8');
const talentPanel = fs.readFileSync(talentPanelPath, 'utf8');
const tableImportPanel = fs.readFileSync(tableImportPanelPath, 'utf8');
const importApi = fs.readFileSync(importApiPath, 'utf8');
const importFolderApi = fs.readFileSync(importFolderApiPath, 'utf8');
const importJobModel = fs.readFileSync(importJobModelPath, 'utf8');
const persistentImportTask = fs.readFileSync(persistentImportTaskPath, 'utf8');
const batchImportModel = fs.readFileSync(batchImportModelPath, 'utf8');
const batchImportTask = fs.readFileSync(batchImportTaskPath, 'utf8');
const batchImportFlow = fs.readFileSync(batchImportFlowPath, 'utf8');
const batchImportContract = `${batchImportModel}\n${batchImportTask}`;
const importTaskReceipt = fs.readFileSync(importTaskReceiptPath, 'utf8');
const operationFeedback = fs.readFileSync(operationFeedbackPath, 'utf8');
const jobsWorkspace = fs.readFileSync(jobsWorkspacePath, 'utf8');
const importJobPolling = fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'useImportJobPolling.ts'), 'utf8');
const workspaceSwitcher = fs.readFileSync(workspaceSwitcherPath, 'utf8');
const formulaManagementPanel = fs.readFileSync(formulaManagementPanelPath, 'utf8');
const businessKnowledgePanel = fs.readFileSync(path.join(projectRoot, 'frontend/src/BusinessKnowledgePanel.tsx'), 'utf8');
const aiAssistantPanel = fs.readFileSync(aiAssistantPanelPath, 'utf8');
const webAgentRuns = fs.readFileSync(webAgentRunsPath, 'utf8');
const webAgentApi = fs.readFileSync(webAgentApiPath, 'utf8');
const configPanel = fs.readFileSync(configPanelPath, 'utf8');
const inspector = fs.readFileSync(inspectorPath, 'utf8');
const widgetProperties = fs.readFileSync(widgetPropertiesPath, 'utf8');
const hook = fs.readFileSync(hookPath, 'utf8');
const dashboardActionRequest = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardActionRequest.ts'), 'utf8');
const operationHook = fs.readFileSync(operationHookPath, 'utf8');
const relationship = fs.readFileSync(relationshipPath, 'utf8');
const relationshipController = fs.readFileSync(relationshipControllerPath, 'utf8');
const widget = fs.readFileSync(widgetPath, 'utf8');
const relationshipWidget = fs.readFileSync(relationshipWidgetPath, 'utf8');
const tableQueryHook = fs.readFileSync(tableQueryHookPath, 'utf8');
const tableFieldsPanel = fs.readFileSync(tableFieldsPanelPath, 'utf8');
const systemStatusPanel = fs.readFileSync(systemStatusPanelPath, 'utf8');
const sourceViewActions = fs.readFileSync(sourceViewActionsPath, 'utf8');
const metadataActions = fs.readFileSync(metadataActionsPath, 'utf8');
const findings = [];
const requirePattern = createPatternRequirement(findings);
const forbidPattern = createPatternForbidder(findings);

requirePattern(
  businessKnowledgePanel,
  /useMetadataActionChannel\(setReading\)[\s\S]*?const requestScope = getPayloadRequestScope\(payload\)[\s\S]*?void run\(requestScope, \(options\) => fetchBusinessKnowledge\([\s\S]*?\}, options\), setEntries,[\s\S]*?return cancel;/,
  'business-knowledge-list-channel-missing',
  'Business knowledge list refresh should run through one abortable channel bound to the displayed workspace scope.',
);
requirePattern(
  businessKnowledgePanel,
  /async function runMutation[\s\S]*?canPublish = \(\) => panel\.current && isCurrentWorkspaceRequestScope\(requestScope\)[\s\S]*?if \(!canPublish\(\)\) return;[\s\S]*?await writeBusinessKnowledge\(knowledgeKey, mutation, \{ requestScope \}\)[\s\S]*?if \(!canPublish\(\)\) return;[\s\S]*?refresh\(\)/,
  'business-knowledge-mutation-owner-missing',
  'Create, edit, and delete must use the displayed scope and keep refreshes and feedback within the current owner.',
);
requirePattern(
  businessKnowledgePanel,
  /<section ref=\{panel\}[^>]*aria-label=\{kindLabel\}/,
  'business-knowledge-mutation-mount-missing',
  'The knowledge panel DOM owner must release pending UI publication on unmount.',
);
requirePattern(
  formulaManagementPanel,
  /const BusinessKnowledgePanel = lazy\(\(\) => import\('\.\/BusinessKnowledgePanel'\)\)[\s\S]*?<BusinessKnowledgePanel\s+key=\{getPayloadRequestScopeKey\(payload\)\}/,
  'business-knowledge-list-owner-missing',
  'The business knowledge panel should remount when either displayed workspace key changes.',
);

requirePattern(
  talentPanel,
  /const \{ run: loadTalentMap, cancel: cancelTalentMap \} = useMetadataActionChannel\(setTalentLoading\)/,
  'talent-status-read-channel-missing',
  'The initial talent status read should use the shared scoped lifecycle.',
);

for (const channel of [
  'talentActionRequest',
  'douyinStatusRequest',
]) {
  requirePattern(
    talentPanel,
    new RegExp(`const\\s+${channel}\\s*=\\s*useLatestRequest\\(\\)`),
    `${channel}-missing`,
    `${channel} should use the shared latest-request lifecycle in TalentManagementPanel.`,
  );
}

requirePattern(
  tableImportPanel,
  /function handleImportFileChange\(file: File\) \{[\s\S]*?if \(fileSelectionLocked\)[\s\S]*?return;[\s\S]*?setImportFile\(\{ file, scope: importPreset\?\.requestScope \?\? displayedScope \}\);[\s\S]*?resetImportTaskForFile\(file\);[\s\S]*?setImportMode\('create'\);[\s\S]*?\n  \}/,
  'local-file-selection-contract-missing',
  'Selecting a file must only update local state, reset the durable-task client, and keep fresh imports on create.',
);
forbidPattern(
  tableImportPanel,
  /async function handleImportFileChange|onChange=\{async/,
  'file-selection-must-not-start-requests',
  'File selection must not start uploads, previews, or other requests.',
);
requirePattern(
  tableImportPanel,
  /useState<Exclude<ImportMode, 'created'>>\('create'\)/,
  'fresh-import-default-create-missing',
  'Fresh imports must default to creating a new table.',
);
requirePattern(
  tableImportPanel,
  /tableKey: importMode === 'create' \? undefined : targetTableKey,[\s\S]*?uniqueFields: importMode === 'merge' \? uniqueFields : \[\],[\s\S]*?conflictRule: importMode === 'merge' \? conflictRule : undefined/,
  'create-import-hidden-target-leak',
  'Create imports must not send a hidden existing-table target or inherit its merge policy.',
);
requirePattern(
  tableImportPanel,
  /async function previewCurrentImportRule\(\)[\s\S]*?!outcomeUnknown && !validateImportScope\(scope\)[\s\S]*?importTask\.preview\(importFile, importSpec, currentSpecSignature, scope\)/,
  'manual-import-preview-missing',
  'Manual preview must use the persistent import task without writing data.',
);
requirePattern(
  tableImportPanel,
  /async function submitImport\(\)[\s\S]*?!outcomeUnknown && !validateImportScope\(scope\)[\s\S]*?importTask\.direct\(importFile, importSpec, currentSpecSignature, scope\)[\s\S]*?!isCurrentWorkspaceRequestScope\(response\.job\)[\s\S]*?response\.dashboardData \|\| await onRefreshDashboardData\(response\.job\)[\s\S]*?!isCurrentWorkspaceRequestScope\(response\.job\)[\s\S]*?onImportComplete\(response\.dashboardData, result\)/,
  'direct-import-lifecycle-incomplete',
  'Direct import must use the durable task client and refresh safely when the terminal dashboard projection is unavailable.',
);
requirePattern(
  importApi,
  /function normalizeImportPreview\(value: unknown\)[\s\S]*?!Array\.isArray\(preview\.headers\)[\s\S]*?typeof preview\.fieldCount !== 'number'[\s\S]*?matches: Array\.isArray\(preview\.matches\) \? preview\.matches : \[\]/,
  'partial-import-preview-normalization-missing',
  'Early durable job envelopes must not publish an incomplete preview or an undefined matches collection.',
);
requirePattern(
  importApi,
  /type ImportSchemaChangePreview[\s\S]*?confirmationRequired: boolean[\s\S]*?addedFields: string\[\][\s\S]*?removedFields: string\[\][\s\S]*?retainedFields: string\[\][\s\S]*?relationships:[\s\S]*?views:[\s\S]*?widgets:[\s\S]*?calculatedFields:[\s\S]*?metrics:[\s\S]*?cleanupActions[\s\S]*?normalizeSchemaChange\(preview\.schemaChange\)/,
  'replace-schema-preview-contract-missing',
  'Replace-schema previews must normalize an explicit field-level confirmation report before rendering.',
);
requirePattern(
  importApi,
  /commitImportJob\([\s\S]*?confirmReplaceSchema\?: boolean/,
  'replace-schema-commit-confirmation-contract-missing',
  'The durable preview commit contract must carry an explicit replace-schema confirmation flag.',
);
requirePattern(
  tableImportPanel,
  /const previewMatches = Array\.isArray\(importPreview\?\.matches\) \? importPreview\.matches : \[\][\s\S]*?previewMatches\.find\([\s\S]*?previewMatches\.length[\s\S]*?previewMatches\.map\(/,
  'partial-import-preview-render-guard-missing',
  'The import panel must render early planning envelopes without dereferencing a partial preview.',
);
forbidPattern(
  tableImportPanel,
  /importPreview\??\.matches\.(?:find|map)|importPreview\??\.matches\.length/,
  'partial-import-preview-direct-dereference',
  'The import panel must use the normalized preview match collection rather than a direct nullable dereference.',
);
requirePattern(
  importJobModel,
  /sourceRow[\s\S]*?expectedColumns[\s\S]*?actualColumns[\s\S]*?第 \$\{sourceRow\} 行：期望 \$\{expectedColumns\} 列，实际 \$\{actualColumns\} 列；整批未导入/,
  'malformed-import-detail-feedback-missing',
  'Malformed CSV feedback must expose the source row and expected/actual column counts.',
);
for (const endpoint of [
  '/api/import-uploads',
  '/api/import-jobs',
  '/commit',
  '/cancel',
]) {
  requirePattern(
    importApi,
    new RegExp(endpoint.replaceAll('/', '\\/')),
    `durable-import-endpoint-${endpoint.replaceAll('/', '-')}-missing`,
    `Durable import API must include ${endpoint}.`,
  );
}
requirePattern(
  persistentImportTask,
  /cached\?\.signature !== signature \|\| !hasSameScope\(cached\.requestScope, request\.requestScope\)[\s\S]*?uploadImportFile\(file, request\)[\s\S]*?sealedJob = !knownJob && previewEnvelope\?\.job\.status === 'preview-ready'[\s\S]*?if \(sealedJob && !isCurrentWorkspaceRequestScope\(sealedJob\)\) return null;[\s\S]*?commitImportJob\(sealedJob\.jobKey/,
  'import-token-or-preview-commit-reuse-missing',
  'The selected file upload token and preview staging must be reused through commit.',
);
requirePattern(
  persistentImportTask,
  /commitImportJob\(sealedJob\.jobKey, \{\s*planDigest: sealedJob\.planDigest,\s*requestKey: request\.operationKey,\s*\.\.\.\(schemaChange\?\.confirmationRequired \? \{ confirmReplaceSchema: true \} : \{\}\),\s*\}, request\);\s*\} else \{[\s\S]*?return await settleRequest\(request, initial, 'direct'/,
  'replace-schema-sealed-job-reuse-missing',
  'Confirming a schema-changing replacement must commit the sealed job and preserve its specification instead of uploading or parsing again.',
);
requirePattern(
  persistentImportTask,
  /resumeSealedPreview = useCallback[\s\S]*?beginRequest\('import-preview-resume', specSignature, '', requestScope\)[\s\S]*?fetchImportJob\(jobKey, request\)[\s\S]*?initial\.job\.planDigest !== expectedPlanDigest[\s\S]*?return await settleRequest\(request, initial, 'resume'\)/,
  'sealed-import-preview-resume-missing',
  'A closed or refreshed schema confirmation must resume the exact sealed job and verify its digest without requiring the local file.',
);
requirePattern(
  jobsWorkspace,
  /const \{ requestScope \} = job;[\s\S]*?canResumeSealedPreview = job\.status === 'preview-ready'\s*&& Boolean\(job\.planDigest && requestScope\?\.userWorkspaceKey && requestScope\.workspaceKey\)[\s\S]*?requestScope,\s*resumeSealedPreview: canResumeSealedPreview[\s\S]*?planDigest: canResumeSealedPreview \? job\.planDigest[\s\S]*?继续确认/,
  'sealed-import-job-resume-action-missing',
  'The task center must identify the original durable scope before continuing a sealed preview, and keep new file selection for historical imports.',
);
requirePattern(
  persistentImportTask,
  /stableMutationFailureOutcome\(error\)[\s\S]*?phase: outcome === 'unknown' \? 'outcome-unknown' : 'failed'[\s\S]*?outcome !== 'unknown'[\s\S]*?stableMutationRef\.current = null/,
  'import-unknown-outcome-misclassified',
  'A network-unknown mutation must retain its request key and must not be labeled as a confirmed failure.',
);
requirePattern(
  persistentImportTask,
  /const settleRequest = useCallback[\s\S]*?await settleImportJob\(\s*initial,\s*request\.signal,\s*\(envelope\) => updateEnvelope\(request, envelope, previewSpecSignature\)/,
  'single-import-settlement-not-shared',
  'The single-file task must settle the receipt with its own observer and request signal.',
);
requirePattern(
  batchImportTask,
  /const settle = async [\s\S]*?currentJobKeyRef\.current = job\.job\.jobKey;[\s\S]*?await settleImportJob\(job, controller\.signal, \(envelope\) => patchItem\(index, \{\s*status,[\s\S]*?currentJobKeyRef\.current = '';/,
  'batch-import-settlement-owner-missing',
  'The shared batch settlement must keep the active job, per-item observer, and batch request signal.',
);
for (const [initial, phase] of [['created', 'analyzing'], ['committed', 'creating'], ['appendCreated', 'appending']]) {
  requirePattern(
    batchImportTask,
    new RegExp(`settle\\(${initial}, index, '${phase}'\\)`),
    `batch-import-${phase}-settlement-not-shared`,
    'Batch settlement must keep each item observer and the batch request signal.',
  );
}
requirePattern(
  persistentImportTask,
  /const cancel = useCallback[\s\S]*?beginRequest\('import-cancel', [^\n]+, '', job\)[\s\S]*?cancelImportJob\(job\.jobKey, request\)[\s\S]*?return await settleRequest\(request, response, 'cancel', ''\)/,
  'import-cancel-terminal-reconciliation-missing',
  'Accepted cancellation must keep polling the durable task until its actual terminal state is known.',
);
requirePattern(
  persistentImportTask,
  /request\.creating = true[\s\S]*?createImportJob[\s\S]*?finally\s*\{\s*request\.creating = false[\s\S]*?if \(!job\)[\s\S]*?stableMutationRef\.current\?\.creating[\s\S]*?phase: 'outcome-unknown'[\s\S]*?uncertainSpecSignature: activeSignature[\s\S]*?return null;[\s\S]*?stableMutationRef\.current = null[\s\S]*?phase: 'canceled'/,
  'import-cancel-inflight-create-unknown-contract-missing',
  'Canceling while createImportJob is in flight must preserve the stable mutation key and report an unknown outcome; only pre-job upload cancellation is locally terminal.',
);
requirePattern(
  persistentImportTask,
  /const activeSignature = requestRef\.current\?\.specSignature \?\? stableMutationRef\.current\?\.specSignature[\s\S]*?beginRequest\('import-cancel', state\.uncertainSpecSignature \|\| activeSignature \|\| state\.previewSpecSignature[\s\S]*?return fail\(request, error, [^\n]+, '取消导入'\)/,
  'import-cancel-unknown-spec-signature-missing',
  'An unknown cancel outcome must retain the active import specification so the same intent can be retried without changing files or rules.',
);
requirePattern(
  persistentImportTask,
  /const retryUnknown = state\.phase === 'outcome-unknown';[\s\S]*?const knownJob = retryUnknown \? currentJobRef\.current : null[\s\S]*?currentJobRef\.current = knownJob \?\? sealedJob \?\? null[\s\S]*?beginRequest\(knownJob \? 'import-reconcile' : 'import', specSignature, intent, currentJobRef\.current \?\? \(retryUnknown \? undefined : fileScope\), retryUnknown\)[\s\S]*?if \(knownJob\) \{(?:(?!startFileImport|commitImportJob)[\s\S])*?initial = await fetchImportJob\(knownJob\.jobKey, request\);\s*\} else if \(sealedJob\)[\s\S]*?startFileImport\(file!, spec, 'direct', request\)[\s\S]*?return await settleRequest\(request, initial, 'direct', \(knownJob && state\.previewSpecSignature\) \|\| specSignature\)/,
  'import-known-job-unknown-outcome-reconciliation-missing',
  'Retrying an unknown import with a known job key must reconcile that durable job before any new create or commit request is considered.',
);
requirePattern(
  persistentImportTask,
  /const settleRequest = useCallback\(async[\s\S]*?await settleImportJob\([\s\S]*?if \(!ownsRequest\(request\)\) return null;[\s\S]*?kind === 'direct' && envelope\.job\.status === 'succeeded' && !envelope\.importResult[\s\S]*?requestRef\.current = null;\s*if \(kind !== 'resume' && \(kind === 'preview' \|\| envelope\.job\.status !== 'preview-stale'\)\) \{\s*stableMutationRef\.current = null;\s*\}\s*return envelope;/,
  'direct-import-completion-scope-missing',
  'Direct import must settle the owned durable receipt before handing it to the panel.',
);
requirePattern(
  tableImportPanel,
  /const matchesUnknownSpec = outcomeUnknown && importTask\.uncertainSpecSignature === currentSpecSignature[\s\S]*?const uncertaintyMatchesCurrentSpec = !outcomeUnknown \|\| matchesUnknownSpec[\s\S]*?const canPreview = Boolean\(importFile\) && canSubmit && !pendingSchemaChange && uncertaintyMatchesCurrentSpec\s*&& \(!outcomeUnknown \|\| importTask\.intent === 'preview'\)[\s\S]*?const canDirect = canSubmit && uncertaintyMatchesCurrentSpec\s*&& \(!outcomeUnknown \|\| importTask\.intent !== 'preview'\)/,
  'import-unknown-outcome-intent-gate-missing',
  'While an outcome is unknown, only an idempotent retry of the exact same action and configuration may run.',
);
requirePattern(
  tableImportPanel,
  /previewMatchesCurrentSpec = importTask\.phase === 'preview-ready'\s*&& importTask\.previewSpecSignature === currentSpecSignature[\s\S]*?pendingSchemaChange = importMode === 'replace'\s*&& previewMatchesCurrentSpec[\s\S]*?ImportSchemaChangeReport[\s\S]*?确认覆盖整表/,
  'replace-schema-explicit-confirmation-ui-missing',
  'A schema-changing whole-table replacement must stop safely, show its report only for the current specification, and require an explicit confirmation.',
);
requirePattern(
  tableImportPanel,
  /importPreset\.resumeSealedPreview[\s\S]*?resumeSealedPreview\(importPreset\.jobKey, importPreset\.planDigest, signature, importPreset\.requestScope\)[\s\S]*?无需重新选择或解析文件/,
  'sealed-import-preview-panel-recovery-missing',
  'Opening a sealed preview from the task center must hydrate the existing job instead of asking for the file again.',
);
requirePattern(
  tableImportPanel,
  /const outcomeUnknown = importTask\.phase === 'outcome-unknown'[\s\S]*?const matchesUnknownSpec = outcomeUnknown && importTask\.uncertainSpecSignature === currentSpecSignature[\s\S]*?preparedImport = Boolean\(envelope\?\.job\.planDigest\) && \(\s*previewMatchesCurrentSpec \|\| matchesUnknownSpec[\s\S]*?async function submitImport\(\)[\s\S]*?if \(!importFile && !preparedImport\)/,
  'sealed-import-unknown-outcome-retry-blocked',
  'A resumed confirmation with an unknown network outcome must remain retryable without the local file and reuse its durable job.',
);
requirePattern(
  tableImportPanel,
  /const targetOptions = importMode !== 'replace' && previewMatches\.length[\s\S]*?: tableModules\.map/,
  'replace-schema-target-options-truncated',
  'Replace must retain every table as an explicit target even when the uploaded schema exactly matches a different table.',
);
requirePattern(
  tableImportPanel,
  /const canPreview = Boolean\(importFile\) && canSubmit/,
  'sealed-import-preview-requires-local-file',
  'A resumed sealed job without a local file must not expose a preview action that can only fail.',
);
requirePattern(
  importTaskReceipt,
  /替换整表将改变字段结构[\s\S]*?新表新增字段[\s\S]*?旧表将移除字段[\s\S]*?名称相同字段[\s\S]*?确认后将清理以下依赖[\s\S]*?关系、计算字段、指标和看板组件会被移除[\s\S]*?不会再次上传或重新读取文件/,
  'replace-schema-impact-report-missing',
  'The confirmation report must explain added, removed and retained fields plus the no-reupload commit behavior.',
);
requirePattern(
  tableImportPanel,
  /<OperationFeedback[\s\S]*?receipt=\{taskOperationReceipt\}/,
  'import-indeterminate-progress-ui-missing',
  'Import progress must communicate durable activity and stages without presenting coarse backend milestones as exact percentages.',
);
requirePattern(
  operationFeedback,
  /const staged = receipt\?\.kind === 'import'[\s\S]*?阶段进度不估算百分比[\s\S]*?<progress max=\{100\} value=\{staged \? undefined/,
  'operation-indeterminate-progress-semantics-missing',
  'Indeterminate progress must remain accessible and explain what the indicator represents.',
);
requirePattern(
  persistentImportTask,
  /setInterval\([\s\S]*?elapsedMs: Date\.now\(\) - current\.startedAt[\s\S]*?, 1000\)/,
  'import-progress-render-frequency-too-high',
  'Elapsed import time should update once per second instead of forcing four renders per second.',
);
forbidPattern(
  jobsWorkspace,
  /job\.progress[^\n]*%/,
  'durable-import-coarse-progress-presented-as-percent',
  'The task center must show the durable stage instead of presenting coarse milestones as an exact percentage.',
);
requirePattern(
  tableImportPanel,
  /const outcomeUnknown = importTask\.phase === 'outcome-unknown';\s*const unresolvedTask = importTask\.active \|\| outcomeUnknown;[\s\S]*?const fileSelectionLocked = unresolvedTask \|\| preparedFromServer[\s\S]*?if \(fileSelectionLocked\)[\s\S]*?resetImportTaskForFile\(file\)[\s\S]*?className=\{fileSelectionLocked \|\| batchFlowOpen \? 'upload-box disabled' : 'upload-box'\}[\s\S]*?type="file"[\s\S]*?disabled=\{fileSelectionLocked \|\| batchFlowOpen\}/,
  'import-unknown-outcome-file-lock-missing',
  'Active and unknown-outcome imports must retain the selected file and stable operation key instead of allowing the native input to reset them.',
);
forbidPattern(
  tableImportPanel,
  /已停止本地处理/,
  'import-cancel-false-terminal-feedback',
  'Cancel feedback must not claim local completion before the durable task reaches a real terminal state.',
);
requirePattern(
  persistentImportTask,
  /const detach = useCallback\([\s\S]*?const request = requestRef\.current;\s*requestRef\.current = null;\s*request\?\.controller\.abort\(\)[\s\S]*?useEffect\(\(\) => detach, \[detach\]\)/,
  'import-panel-detach-contract-missing',
  'Closing the panel must only stop local polling; the durable server task must continue.',
);
forbidPattern(
  persistentImportTask,
  /useEffect\(\(\) =>[\s\S]{0,120}cancelImportJob/,
  'import-panel-unmount-cancels-server-task',
  'Unmount cleanup must not cancel the durable server task.',
);
requirePattern(
  tableImportPanel,
  /预演检测（不写入）[\s\S]*?pendingSchemaChange \? '确认覆盖整表' : previewMatchesCurrentSpec \? '按预演结果导入' : '直接导入'/,
  'import-primary-secondary-actions-missing',
  'The panel must expose manual no-write preview and direct import as distinct actions.',
);
requirePattern(
  importTaskReceipt,
  /查看完整 JSON 回执[\s\S]*?复制回执[\s\S]*?继续导入/,
  'complete-import-receipt-missing',
  'Successful imports must retain a complete inspectable receipt.',
);
requirePattern(
  jobsWorkspace,
  /const jobs = useImportJobPolling\(payload\.config\.importJobs, onRefresh\)[\s\S]*?jobImportResult\(job\)/,
  'durable-import-task-center-refresh-missing',
  'The task center must refresh active durable jobs and render their actual result.',
);
requirePattern(
  importJobPolling,
  /const scope = rows\?\.\[0\]\?\.requestScope[\s\S]*?options = \{ requestScope: scope, signal \}[\s\S]*?fetchImportJob\(jobKey, options\)[\s\S]*?if \(isCurrent\(\)\)[\s\S]*?hasSameScope\(entry\.value\.job, scope\)[\s\S]*?importJobIsTerminal\(job\.status\)[\s\S]*?setDurableUpdates[\s\S]*?onRefresh\(scope\)[\s\S]*?setTimeout\(poll, 1200\)[\s\S]*?controller\.abort\(\)/,
  'durable-import-task-center-poll-scope-missing',
  'Active task-center polling and its terminal refresh must use the saved scope and discard stale receipts.',
);

requirePattern(
  formulaManagementPanel,
  /const\s+formulaRequest\s*=\s*useLatestRequest\(\)/,
  'formulaRequest-missing',
  'formulaRequest should use the shared latest-request lifecycle in FormulaManagementPanel.',
);

requirePattern(
  systemStatusPanel,
  /const\s+statusRequest\s*=\s*useLatestRequest\(\)/,
  'statusRequest-missing',
  'The system-status read should use the shared latest-request lifecycle.',
);
requirePattern(
  systemStatusPanel,
  /relationshipRequest = useMetadataActionChannel\([\s\S]*?relationshipRequest\.run\(\s*getPayloadRequestScope\(payload\),[\s\S]*?previewRelationship\(\{ \.\.\.proposed, limit: 20 \}, options\)[\s\S]*?options\.signal\.aborted \|\| !isCurrentWorkspaceRequestScope\(options\.requestScope\)[\s\S]*?return saveRelationship\([\s\S]*?\}, options\)/,
  'status-relationship-request-scope-missing',
  'The system-status relationship preview and save should reuse one scoped metadata request and stop if it becomes stale.',
);

requirePattern(
  tableFieldsPanel,
  /const \{ cancel, run \} = useMetadataActionChannel\(setSaving\)/,
  'saveRequest-missing',
  'saveRequest should use the shared latest-request lifecycle in TableFieldsPanel.',
);
requirePattern(
  tableFieldsPanel,
  /aria-label="搜索字段名或显示名"[\s\S]*?aria-label="按字段类型筛选"[\s\S]*?aria-label="按字段状态筛选"[\s\S]*?aria-label=\{`\$\{field\.name\} 显示名`\}[\s\S]*?aria-label=\{`\$\{field\.name\} 列宽`\}/,
  'field-config-control-labels-missing',
  'Repeated field configuration controls should have field-specific accessible names.',
);
requirePattern(
  tableImportPanel,
  /className="upload-file-input"[\s\S]*?type="file"[\s\S]*?accept="\.csv,\.xls,\.xlsx,\.xlsm,\.xlsb"[\s\S]*?aria-label=\{importFile \? `重新选择导入文件，当前为 \$\{importFile\.name\}` : '选择单个 CSV 或 Excel 工作簿导入文件'\}[\s\S]*?disabled=\{fileSelectionLocked \|\| batchFlowOpen\}/,
  'import-file-keyboard-control-missing',
  'The visible import drop zone should expose a keyboard-operable file chooser.',
);
requirePattern(
  tableImportPanel,
  /referenceSources \?\? \[\][\s\S]*?source\.kind === 'system-reference'[\s\S]*?!systemReferenceTableKeys\.has\(module\.tableKey\)[\s\S]*?选择多个 CSV \/ Excel 工作簿[\s\S]*?首次批量导入：同表头连续追加，不同表头分别新建[\s\S]*?<LazyBatchImportFlow[\s\S]*?existingTableCount=\{tableModules\.length\}/,
  'batch-first-import-entry-missing',
  'The upload panel must expose a second, explicitly first-workspace-only multi-file entry without counting protected system reference tables as user data sources.',
);
requirePattern(
  tableImportPanel,
  /选择文件夹[\s\S]*?选择后再确认是否复制文件夹副本到项目内[\s\S]*?setAttribute\('webkitdirectory', ''\)[\s\S]*?handleImportFolderSelection\(files\)[\s\S]*?initialSelection=\{batchFolderSelection\}/,
  'folder-first-import-entry-missing',
  'The upload panel must expose a genuine folder chooser and only open its confirmation flow after the browser returns the selected hierarchy.',
);
requirePattern(
  batchImportFlow,
  /ariaLabel="批量首次导入警告"[\s\S]*?确认规则并选择文件[\s\S]*?仅适用于新工作区首次批量导入[\s\S]*?不比较记录交集、不去重、不覆盖[\s\S]*?表头不同的文件不会混合/,
  'batch-import-red-confirmation-missing',
  'Multi-file selection must remain behind an explicit warning that explains grouping, append and no-dedup semantics.',
);
requirePattern(
  batchImportFlow,
  /initialSelection[\s\S]*?确认文件夹首次批量导入[\s\S]*?仅链接，文件夹在原路径[\s\S]*?导入文件夹副本到项目[\s\S]*?表头匹配的同格式月表[\s\S]*?不比较记录交集、不去重、不覆盖[\s\S]*?表头不同的文件不会混合，只合并同类表/,
  'folder-import-red-copy-confirmation-missing',
  'Folder import must remain paused after selection until the user explicitly chooses whether to create a full project copy and accepts the red grouping rules.',
);
requirePattern(
  batchImportFlow,
  /existingTableCount > 0[\s\S]*?disabled=\{existingTableCount > 0\}[\s\S]*?type="file"[\s\S]*?accept="\.csv,\.xls,\.xlsx,\.xlsm,\.xlsb"[\s\S]*?multiple[\s\S]*?handleFileSelection\(files\)/,
  'batch-import-first-workspace-gate-missing',
  'Batch import must fail closed in a workspace that already has data sources and must use a genuine multiple file input.',
);
requirePattern(
  batchImportModel,
  /batchHeaderSignature[\s\S]*?\.map\(\(header\) => header\.trim\(\)\)\.sort\(\)[\s\S]*?groupBatchImportItems[\s\S]*?groups\.get\(signature\)[\s\S]*?groups\.set\(signature/,
  'batch-import-header-grouping-missing',
  'Batch files must be grouped by their complete normalized header set while ignoring field order.',
);
requirePattern(
  batchImportContract,
  /createImportFolderCopy\([\s\S]*?uploadImportFile\(item\.file[\s\S]*?copyImportUploadToFolder\([\s\S]*?uploadToken: uploadResponse\.upload\.uploadToken[\s\S]*?uploadImportFolderCopyFile\([\s\S]*?completeImportFolderCopy\(/,
  'folder-copy-must-reuse-import-upload',
  'Importable files in a requested project copy must be copied from their durable upload rather than uploaded or parsed a second time; copy-only files complete the selected hierarchy before business writes.',
);
requirePattern(
  batchImportContract,
  /batchFileRelativePath[\s\S]*?batchGroupSourceName[\s\S]*?relativeParts\.slice\(0, -1\)\[0\][\s\S]*?group\.desiredName[\s\S]*?updateNavigationModule\(firstResult\.moduleKey[\s\S]*?name: group\.desiredName/,
  'folder-import-source-name-mapping-missing',
  'Folder imports should still group globally by complete headers while naming each unambiguous group from its shared business subfolder.',
);
requirePattern(
  importFolderApi,
  /\/api\/import-folder-copies[\s\S]*?\/from-upload[\s\S]*?X-BI-Relative-Path[\s\S]*?\/files[\s\S]*?\/complete[\s\S]*?\/cancel/,
  'folder-copy-api-contract-missing',
  'The frontend API contract must cover scoped creation, import-upload reuse, copy-only files, finalization and cancellation cleanup.',
);
requirePattern(
  batchImportTask,
  /for \(let index = 0; index < workingItems\.length; index \+= 1\)[\s\S]*?uploadImportFile\(item\.file[\s\S]*?execution: 'preview'[\s\S]*?action: 'create'[\s\S]*?batchHeaderSignature\(headers\)[\s\S]*?if \(!group\)[\s\S]*?commitImportJob\(analyzed\.job\.jobKey[\s\S]*?execution: 'direct'[\s\S]*?action: 'append'[\s\S]*?tableKey: group\.tableKey/,
  'batch-import-durable-staging-reuse-missing',
  'Each file must upload and stage once, then immediately create its first header group or append to the already-created group before the next file.',
);
forbidPattern(
  batchImportTask,
  /action:\s*'merge'|uniqueFields|conflictRule/,
  'batch-import-must-not-deduplicate',
  'First-time batch import must preserve row overlap and must not route through merge or unique-key rules.',
);
requirePattern(
  batchImportTask,
  /completed append and its inspection job share one staging table[\s\S]*?before the next large file is parsed[\s\S]*?cancelImportJob\(analyzed\.job\.jobKey/,
  'batch-import-redundant-preview-cleanup-missing',
  'A redundant preview must be canceled immediately after its append converges so large folder imports keep bounded durable staging.',
);
requirePattern(
  batchImportTask,
  /businessMutationInFlightRef\.current = true[\s\S]*?createImportJob\([\s\S]*?phase: 'outcome-unknown'[\s\S]*?使用原批次核对[\s\S]*?if \(businessMutationInFlightRef\.current\) cancelOutcomeUnknownRef\.current = true/,
  'batch-import-cancel-outcome-unknown-missing',
  'Canceling while a business mutation request is in flight must preserve the stable batch intent and reconcile instead of claiming a false cancellation.',
);
requirePattern(
  importApi,
  /reserveFirstImportBatch[\s\S]*?\/api\/import-batches[\s\S]*?completeFirstImportBatch[\s\S]*?\/complete[\s\S]*?cancelFirstImportBatch[\s\S]*?\/cancel/,
  'batch-import-server-reservation-api-missing',
  'First-workspace batch import must expose a durable reserve/complete/cancel API rather than trusting a stale frontend table count.',
);
requirePattern(
  batchImportTask,
  /reserveFirstImportBatch\([\s\S]*?batch\.reserved[\s\S]*?createImportJob\(\{[\s\S]*?batchKey[\s\S]*?action: 'append'[\s\S]*?batchKey[\s\S]*?completeFirstImportBatch\(batchKey/,
  'batch-import-server-reservation-wiring-missing',
  'The same stable batch key must reserve the workspace, bind every create/append job, and complete only after every group succeeds.',
);
const batchFailureSection = batchImportTask.slice(
  batchImportTask.indexOf('} catch (error) {'),
  batchImportTask.indexOf('const release = useCallback'),
);
if (/cancelImportFolderCopy|cleanupIncompleteFolderCopy/.test(batchFailureSection)) {
  findings.push({
    rule: 'batch-import-known-failure-destroys-retry-copy',
    detail: 'Known failure or cancellation must preserve the partial project copy so retry can continue the original batch.',
  });
}
requirePattern(
  batchImportTask,
  /const release = useCallback[\s\S]*?cancelFirstImportBatch\(batchKey[\s\S]*?folderCopy\.status !== 'ready'[\s\S]*?cancelImportFolderCopy[\s\S]*?beforeunload[\s\S]*?exitBlocked:/,
  'batch-import-explicit-release-and-unload-guard-missing',
  'Only explicit safe exit may release the reservation and unfinished copy; active or unknown batches must block browser unload.',
);
requirePattern(
  `${app}\n${appPanelBody}\n${tableImportPanel}\n${batchImportFlow}`,
  /tableImportExitBlocked[\s\S]*?onApplyRoute[\s\S]*?route\.panel !== 'tableImport'[\s\S]*?openPanel[\s\S]*?kind !== 'tableImport'[\s\S]*?closePanel\(\)[\s\S]*?tableImportExitBlocked[\s\S]*?closeOnEsc=\{!tableImportExitBlocked\}[\s\S]*?onImportExitBlockedChange[\s\S]*?onExitBlockedChange[\s\S]*?onActivityChange[\s\S]*?task\.exitBlocked/,
  'batch-import-panel-exit-guard-missing',
  'Panel switches, browser route changes, and the global SideSheet close path must refuse to discard an in-flight stable batch identity.',
);
requirePattern(
  `${app}\n${workspaceSwitcher}`,
  /<LazyWorkspaceSwitcher[\s\S]*?disabled=\{tableImportExitBlocked\}[\s\S]*?disabled\?: boolean[\s\S]*?title=\{disabled \? '导入处理中，暂不能切换工作区'[\s\S]*?disabled=\{disabled\}/,
  'batch-import-workspace-switch-guard-missing',
  'Workspace switching must be disabled while an active or unknown batch still owns a double-scoped reservation.',
);
requirePattern(
  batchImportFlow,
  /当前阶段没有可验证的精确百分比；状态会在上传、识别表头、新建和追加之间更新/,
  'batch-import-fake-progress-present',
  'Batch progress must show file and stage status without inventing a percentage.',
);
requirePattern(
  tableImportPanel,
  /lastGlobalError\.current = signature;[\s\S]*?Toast\.destroyAll\(\);[\s\S]*?Toast\.warning\([\s\S]*?Toast\.error\(importTask\.error\)/,
  'import-error-toast-replacement-missing',
  'A new import error should replace any stale success toast before publishing global feedback.',
);
requirePattern(
  tableImportPanel,
  /<IconUpload aria-hidden="true" \/>[\s\S]*?<span>上传文件<\/span>[\s\S]*?<IconLink aria-hidden="true" \/>/,
  'import-tab-decorative-icons-visible-to-accessibility-tree',
  'Decorative import-tab icons should not pollute their accessible names.',
);
requirePattern(
  jobsWorkspace,
  /icon=\{<IconRefresh aria-hidden="true" \/>\}[\s\S]*?>刷新<\/Button>[\s\S]*?icon=\{<IconUpload aria-hidden="true" \/>\}[\s\S]*?>导入数据源<\/Button>/,
  'jobs-toolbar-icons-visible-to-accessibility-tree',
  'Decorative job-toolbar icons should not pollute their visible action labels.',
);
requirePattern(
  app,
  /closeIcon=\{\([\s\S]*?aria-label=\{`关闭\$\{sideSheetTitle \|\| '操作面板'\}`\}[\s\S]*?<IconClose aria-hidden="true"/,
  'sidesheet-close-accessible-name-missing',
  'Every global side sheet should expose a contextual accessible close name.',
);
requirePattern(
  app,
  /const visiblePanel = [^;]+;[\s\S]*?const sideSheetAccessibleLabel = [^;]*?PANEL_TITLES\[visiblePanel\][\s\S]*?if \(!sideSheetAccessibleLabel\) return undefined;[\s\S]*?const labelMountedSideSheet = \(\) => \{[\s\S]*?semi-sidesheet-inner\[role="dialog"\][\s\S]*?requestAnimationFrame\(labelMountedSideSheet\)[\s\S]*?dialog\.setAttribute\('aria-label', sideSheetAccessibleLabel\)[\s\S]*?semi-sidesheet-close[\s\S]*?setAttribute\('aria-label', `关闭\$\{sideSheetAccessibleLabel\}`\)/,
  'sidesheet-dialog-accessible-name-missing',
  'The mounted SideSheet portal should receive its dialog and close-button labels even when it mounts after the first animation frame.',
);

requirePattern(
  app,
  /const dashboardDataRequest = useLatestRequest\(\)/,
  'dashboardDataRequest-missing',
  'Dashboard data should use the shared latest-request lifecycle.',
);
requirePattern(
  dashboardActionRequest,
  /export function useDashboardActionRequest\(getPayloadScope:[\s\S]*?= useLatestRequest\(\)/,
  'dashboardActionRequest-missing',
  'Dashboard writes should inherit lease and unmount cancellation from useLatestRequest.',
);

requirePattern(
  metadataActions,
  /useMetadataActionChannel\(resetMetadataBusyStates\)/,
  'configActionRequest-missing',
  'configActionRequest should be owned by useMetadataActions.',
);
requirePattern(
  metadataActions,
  /runConfigAction\(\s*connectorActionDialog\.requestScope,\s*\(options\) => action === 'sync'\s*\? syncConnectorConfig\(connector, options\)[\s\S]*?action === 'sync' \? 'connector-sync'/,
  'connector-sync-operation-receipt-missing',
  'Connector sync should propagate its operation key through the shared server-operation lifecycle.',
);
requirePattern(
  metadataActions,
  /任务回执[\s\S]*?没有新增或变更/,
  'connector-sync-noop-feedback-missing',
  'Connector sync should distinguish a successful no-op and retain a durable job receipt.',
);

requirePattern(
  sourceViewActions,
  /useMetadataActionChannel\(resetBusyStates\)/,
  'sourceViewActionRequest-missing',
  'sourceViewActionRequest should be owned by useSourceViewActions.',
);

requirePattern(
  aiAssistantPanel,
  /const\s+webAgentRuns\s*=\s*useWebAgentRuns\(requestScope\)/,
  'webAgentRuns-missing',
  'The AI assistant should use the persistent WebAgent run lifecycle.',
);
requirePattern(
  webAgentRuns,
  /const requestRef = useRef<WebAgentRequest \| null>\(null\)[\s\S]*?const stopPolling = useCallback[\s\S]*?if \(unmount && request\?\.durable\) return;[\s\S]*?\.abort\(\)[\s\S]*?useEffect\(\(\) => \(\) => stopPolling\(true\)[\s\S]*?const begin = useCallback[\s\S]*?stopPolling\(\)[\s\S]*?signal: controller\.signal, requestScope[\s\S]*?const start = useCallback[\s\S]*?createWebAgentRun\(payload, options\)/,
  'webAgentRuns-lifecycle-incomplete',
  'The WebAgent run hook should abort stale polling, cancel on unmount, and propagate AbortSignal when starting work.',
);
requirePattern(
  webAgentApi,
  /export type WebAgentRequestOptions = \{ signal\?: AbortSignal; requestScope: WorkspaceRequestScope \}[\s\S]*?export async function createWebAgentRun\([\s\S]*?postJson[\s\S]*?requestOptions[\s\S]*?export async function fetchWebAgentRun\([\s\S]*?request\([\s\S]*?\{ signal \}, undefined, \{ scope: requestScope \}/,
  'webAgent-api-signal-incomplete',
  'The WebAgent API should propagate AbortSignal for create and poll requests.',
);
requirePattern(
  webAgentApi,
  /export async function cancelWebAgentRun\([\s\S]*?postJson<[^>]+>\([\s\S]*?\/cancel`\s*,\s*\{\}\s*,\s*requestOptions\s*,/,
  'webAgent-cancel-signal-incomplete',
  'Cancel requests should send an empty payload and propagate requestOptions as the request lifecycle argument.',
);

requirePattern(configPanel, /const exportRequest = useLatestRequest\(\)/,
  'config-exportRequest-missing', 'Config export should use its own latest request lifecycle.');
requirePattern(configPanel, /const applyRequest = useMetadataActionChannel\(setBusy\)/,
  'config-applyRequest-missing', 'Config apply should use the scoped metadata mutation lifecycle.');

requirePattern(
  widgetProperties,
  /const \{ cancel: cancelWidgetFormulaRequest, run: runWidgetFormulaRequest \} = useMetadataActionChannel\(resetFormulaAction\)/,
  'widgetFormulaRequest-missing',
  'The dashboard inspector should use the scoped metadata request lifecycle for widget formulas.',
);

requirePattern(
  relationshipController,
  /const relationshipRequest = useMetadataActionChannel\(resetActiveRequest\)/,
  'relationshipRequest-missing',
  'Workbench reads should share the scoped metadata lifecycle.',
);
requirePattern(
  relationshipWidget,
  /useWorkspaceQueryResult\(payload,[\s\S]*?'relationship-query', queryRelationship, 'relationshipQuery'/,
  'relationshipQueryRequest-missing',
  'Relationship widgets should use the shared scoped server-query lifecycle.',
);
requirePattern(
  tableQueryHook,
  /useWorkspaceQueryResult\(payload, request, 'table-query', queryTable, 'tableQuery', '后端查询失败'\)[\s\S]*?const queryRequest = useOperationRequest\(kind\)/,
  'queryRequest-missing',
  'Table queries should delegate to the scoped server-query lifecycle.',
);

requirePattern(
  hook,
  /const cancel = useCallback[\s\S]*?leaseRef\.current = null[\s\S]*?lease\?\.controller\.abort\(\)[\s\S]*?const begin = useCallback[\s\S]*?const isCurrent = useCallback[\s\S]*?leaseRef\.current === lease[\s\S]*?const finish = useCallback[\s\S]*?useEffect\(\(\) => cancel/,
  'latest-request-lifecycle-incomplete',
  'useLatestRequest should cancel stale work, guard leases, release completed leases, and cancel on unmount.',
);
forbidPattern(
  hook,
  /\b(?:controllerRef|requestIdRef|leaseOrRequestId)\b/,
  'latest-request-duplicate-ownership',
  'The current lease should be the only owner of request identity and its abort controller.',
);
requirePattern(
  operationHook,
  /const latest = useLatestRequest\(\)[\s\S]*?await cancelOperationAndWait\(lease\.operationKey[\s\S]*?if \(!latest\.isCurrent\(lease\)\)[\s\S]*?fetchOperationReceipt/,
  'operation-request-lifecycle-incomplete',
  'useOperationRequest should compose stale-request guards with server-confirmed cancellation and receipt polling.',
);
forbidPattern(
  [app, appPanelBody, tableImportPanel, formulaManagementPanel, aiAssistantPanel, configPanel, inspector, widgetProperties, relationship, relationshipController, widget, relationshipWidget, tableQueryHook, tableFieldsPanel, systemStatusPanel, metadataActions].join('\n'),
  /useRef<AbortController \| null>|\w+RequestRef\s*=\s*useRef\(0\)|new AbortController\(\)/,
  'manual-request-lifecycle-remains',
  'App.tsx should not reintroduce manual AbortController/request-id lifecycles outside useLatestRequest.',
);

async function assertImportReceiptSettlement(modelSource) {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const loadApi = compileTypeScriptFixture(ts, importApi);
  const loadModel = compileTypeScriptFixture(ts, modelSource);
  const loadDelay = compileTypeScriptFixture(ts, fs.readFileSync(path.join(projectRoot, 'frontend/src/abortableDelay.ts'), 'utf8'));
  const jobKey = 'synthetic receipt/#';
  const scope = { userWorkspaceKey: 'synthetic-user', workspaceKey: 'synthetic-sandbox' };
  const fixture = (status, fields = {}, receiptScope = scope) => ({ job: { jobKey, status, ...receiptScope }, ...fields });

  function start(initial, replies, preAborted = false) {
    const controller = new AbortController();
    if (preAborted) controller.abort(new Error('prior cancellation'));
    const trace = [];
    const observed = [], abortListenerCounts = [];
    const timers = new Map();
    let timerId = 0;
    const window = {
      setTimeout(callback, milliseconds) {
        trace.push(['wait', milliseconds]);
        timers.set(++timerId, callback);
        return timerId;
      },
      clearTimeout(id) {
        trace.push(['clear', id]);
        timers.delete(id);
      },
    };
    const api = loadApi({ './apiClient': {
      request(url, { method = 'GET', signal }, _, { scope: requestScope }) {
        assert.equal(method, 'GET');
        assert.equal(url, '/api/import-jobs/' + encodeURIComponent(jobKey));
        assert.equal(signal, controller.signal);
        abortListenerCounts.push(getEventListeners(signal, 'abort').length);
        assert.deepEqual({
          userWorkspaceKey: requestScope.userWorkspaceKey,
          workspaceKey: requestScope.workspaceKey,
        }, scope, 'Import receipt GET must remain in the initial durable job scope');
        trace.push(['get']);
        assert.ok(replies.length, 'Unexpected additional import receipt GET');
        return replies.shift()(signal);
      },
      parseJsonResponse: (response) => response,
    } }, { window });
    const { settleImportJob } = loadModel({
      './importApi': api, './importOptions': {}, './abortableDelay': loadDelay({}, { window }),
    });
    const result = settleImportJob(initial, controller.signal, (envelope) => {
      trace.push(['publish', envelope.job.status]);
      observed.push(envelope);
    });
    return {
      result, controller, trace, observed, abortListenerCounts,
      async tick() {
        assert.equal(timers.size, 1);
        const [id, callback] = timers.entries().next().value;
        timers.delete(id);
        callback();
        await new Promise(setImmediate);
      },
    };
  }

  for (const phase of ['preview-ready', 'succeeded', 'failed', 'canceled', 'preview-stale']) {
    let resolveGet;
    const terminal = start(fixture(phase, { importResult: { tableKey: 'stale retained result' } }), [
      () => new Promise((resolve) => { resolveGet = resolve; }),
    ]);
    assert.deepEqual(terminal.trace, [['get']], 'Publish only after the terminal GET completes');
    const getPhase = phase === 'preview-ready' ? 'planning' : phase;
    resolveGet(fixture(getPhase));
    const receipt = await terminal.result;
    assert.equal(receipt, terminal.observed[0]);
    assert.equal(receipt.importResult, undefined, 'A stripped GET receipt must not inherit the old result');
    assert.deepEqual(terminal.trace, [['get'], ['publish', getPhase]], 'One terminal hydration GET even if status has changed');
  }

  const polling = start(fixture('staging'), [
    () => Promise.resolve(fixture('planning', {}, { userWorkspaceKey: 'other-user', workspaceKey: 'other-sandbox' })),
    () => Promise.resolve(fixture('succeeded', { importResult: { tableKey: 'fresh synthetic result' } })),
  ]);
  assert.deepEqual(polling.trace, [['publish', 'staging'], ['wait', 650]]);
  await polling.tick();
  await polling.tick();
  const polled = await polling.result;
  assert.equal(polled, polling.observed[2]);
  assert.equal(polled.importResult.tableKey, 'fresh synthetic result');
  assert.deepEqual(polling.abortListenerCounts, [0, 0], 'A completed import delay must detach its abort listener.');
  assert.deepEqual(polling.trace, [
    ['publish', 'staging'], ['wait', 650], ['get'], ['publish', 'planning'],
    ['wait', 650], ['get'], ['publish', 'succeeded'],
  ]);

  const canceledDelay = start(fixture('planning'), []);
  const delayedSignal = canceledDelay.controller.signal;
  assert.equal(getEventListeners(delayedSignal, 'abort').length, 1);
  canceledDelay.controller.abort();
  await assert.rejects(canceledDelay.result, { name: 'AbortError', message: '请求已取消' });
  assert.deepEqual(canceledDelay.trace, [['publish', 'planning'], ['wait', 650], ['clear', 1]]);
  assert.equal(getEventListeners(delayedSignal, 'abort').length, 0);

  const preAborted = start(fixture('planning'), [], true);
  await assert.rejects(preAborted.result, { name: 'AbortError', message: '请求已取消' });
  assert.deepEqual(preAborted.trace, [['publish', 'planning'], ['wait', 650], ['clear', 1]]);
  assert.equal(getEventListeners(preAborted.controller.signal, 'abort').length, 0);

  const canceledGet = start(fixture('succeeded'), [
    (signal) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true })),
  ]);
  canceledGet.controller.abort();
  await assert.rejects(canceledGet.result, { name: 'AbortError' });
  assert.deepEqual(canceledGet.trace, [['get']]);

  const error = new Error('synthetic import receipt failure');
  const failedGet = start(fixture('succeeded', { importResult: { tableKey: 'stale retained result' } }), [
    () => Promise.reject(error),
  ]);
  await assert.rejects(failedGet.result, (received) => received === error);
  assert.deepEqual(failedGet.trace, [['get']], 'A failed GET must not publish a cached success');
}

try {
  await assertImportReceiptSettlement(importJobModel);
} catch (error) {
  findings.push({ code: 'import-receipt-settlement-regressed', detail: String(error) });
}

async function assertScopedImportReceipt() {
  const frontend = path.join(projectRoot, 'frontend');
  const ts = createRequire(path.join(frontend, 'package.json'))('typescript');
  const source = (name) => fs.readFileSync(path.join(frontend, 'src', name), 'utf8');
  const compile = (text) => ts.transpileModule(text, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText;
  function load(file, imports = {}, globals = {}) {
    return compileTypeScriptFixture(ts, source(file))(imports, globals);
  }
  function bind(text, result, deps) {
    return new Function(...Object.keys(deps), compile(text) + '\nreturn ' + result + ';')(...Object.values(deps));
  }
  function body(file, owner) {
    const ast = ts.createSourceFile(file, source(file), ts.ScriptTarget.ES2020, true);
    return { ast, statements: ast.statements.find(
      (statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === owner,
    ).body.statements };
  }
  const noop = () => undefined;
  function createRuntime() {
    let slotIndex = 0;
    const slots = [];
    const stateWrites = [];
    const useRef = (value) => slots[slotIndex++] ?? (slots[slotIndex - 1] = { current: value });
    return {
      beginRender() { slotIndex = 0; },
      stateWrites,
      react: {
        useCallback: (callback) => callback, useEffect: noop, useRef,
        useState(value) {
          const slot = useRef(value);
          return [slot.current, (next) => {
            slot.current = typeof next === 'function' ? next(slot.current) : next;
            stateWrites.push(slot.current);
          }];
        },
      },
    };
  }
  const syntheticFile = { name: 'synthetic.csv', size: 3, lastModified: 42 };
  const origin = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  const originPayload = { workspace: { userWorkspaceKey: 'user-a', key: 'sandbox-a' } };
  const receipt = { job: { jobKey: 'job-a', status: 'succeeded', ...origin }, importResult: { tableKey: 'table-a', moduleKey: 'module-a', importedRows: 1 } };
  const { ast: modelFile, statements: model } = body('useMetadataActions.ts', 'useMetadataActions');
  const metadataFunctions = ['beginDashboardDataRequest', 'isCurrentDashboardDataRequest', 'finishDashboardDataRequest', 'refreshDashboardDataOnly'];
  const declarations = model.filter(ts.isVariableStatement).flatMap((statement) => Array.from(statement.declarationList.declarations));
  const handleComplete = model.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === 'handleImportComplete');
  const metadataSource = metadataFunctions.map((name) =>
    'const ' + declarations.find((declaration) => declaration.name.getText(modelFile) === name).getText(modelFile),
  ).concat(handleComplete.getText(modelFile)).join('\n');
  const { ast: panelFile, statements: panel } = body('TableImportPanel.tsx', 'TableImportPanel');
  const submitSource = ['validateImportRules', 'validateImportScope', 'previewCurrentImportRule', 'submitImport'].map((name) =>
    panel.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === name)?.getText(panelFile),
  ).filter(Boolean).join('\n');
  const { ast: appFile, statements: app } = body('App.tsx', 'App');
  const retryOpen = app.find((statement) =>
    ts.isFunctionDeclaration(statement) && statement.name?.text === 'openImportRetry',
  ).getText(appFile);
  const { ast: jobsFile, statements: jobsPanel } = body('JobsWorkspace.tsx', 'JobsWorkspace');
  const jobsRefreshSource = jobsPanel.filter((statement) => (
    (ts.isFunctionDeclaration(statement) && statement.name?.text === 'refreshNow')
    || (ts.isExpressionStatement(statement) && statement.getText(jobsFile).startsWith('useEffect('))
  )).map((statement) => statement.getText(jobsFile)).join('\n');
  const retryDeclarations = [];
  let retryCall;
  function readRetryAction(node) {
    if (ts.isVariableDeclaration(node) && ['retryMode', '{ requestScope }', 'canResumeSealedPreview', 'canRetry'].includes(node.name.getText(jobsFile))) {
      retryDeclarations.push('const ' + node.getText(jobsFile));
    }
    if (ts.isCallExpression(node) && node.expression.getText(jobsFile) === 'onRetryImport') {
      retryCall = node.getText(jobsFile);
    }
    ts.forEachChild(node, readRetryAction);
  }
  readRetryAction(jobsFile);
  assert.ok(retryDeclarations.length >= 3);
  assert.ok(retryCall);
  const taskRetrySource = retryDeclarations.join('\n') + '\nif (canRetry) ' + retryCall;
  const resumeCall = source('TableImportPanel.tsx').match(
    /resumeSealedPreview\(importPreset\.jobKey, importPreset\.planDigest, signature[^)]*\)/,
  )?.[0];
  assert.ok(resumeCall);

  function setup({ deferUpload = false, displayedScope = origin, fileScope = origin } = {}) {
    const localStorage = new Map();
    const requestLog = [];
    const api = [];
    const window = {
      localStorage: { getItem: (key) => localStorage.get(key) ?? null, setItem: (key, value) => localStorage.set(key, value) },
      sessionStorage: { getItem: () => 'synthetic-token' },
    };
    const workspaceClient = load('workspaceClient.ts', {}, { window });
    const select = (scope) => {
      workspaceClient.setActiveUserWorkspaceKey(scope.userWorkspaceKey);
      workspaceClient.setActiveWorkspaceKey(scope.workspaceKey);
    };
    select(origin);
    const errors = load('apiErrors.ts');
    const status = load('operationStatus.ts');
    const apiResponse = load('apiResponse.ts', { './apiErrors': errors, './operationStatus': status });
    const apiClient = load('apiClient.ts', {
      './apiErrors': errors, './apiResponse': apiResponse, './workspaceClient': workspaceClient, './tableQueryBatch': {},
    }, {
      fetch: (url, { headers }) => new Promise((resolve) => {
        assert.equal(url, '/api/dashboard-data');
        api.push(resolve);
        requestLog.push({
          userWorkspaceKey: headers.get('X-BI-User-Workspace-Key'),
          workspaceKey: headers.get('X-BI-Workspace-Key'),
        });
      }),
    });
    const { fetchDashboardData } = load('dashboardApi.ts', { './apiClient': apiClient });
    const { react, beginRender, stateWrites } = createRuntime();
    let operationCount = 0;
    const createOperationKey = (kind) => `${kind}-${++operationCount}`;
    const latest = load('useLatestRequest.ts', {
      react, './workspaceClient': workspaceClient, './apiErrors': errors,
      './operationApi': { createOperationKey }, './operationStatus': status,
    });
    const uploadSignals = [];
    const uploadScopes = [];
    const pendingUploads = [];
    const jobStarts = [];
    const jobCancels = [];
    const jobCommits = [];
    const pendingReceipts = [];
    const importApi = {
      uploadImportFile: async (_file, options) => {
        uploadSignals.push(options.signal);
        uploadScopes.push(options.requestScope);
        if (deferUpload) await new Promise((resolve) => pendingUploads.push(resolve));
        return { upload: { uploadToken: 'upload-a' } };
      },
      createImportJob: async (spec, options) => {
        jobStarts.push({ spec, options });
        return receipt;
      },
      fetchImportJob: (jobKey, options) => new Promise((resolve, reject) => {
        pendingReceipts.push({ resolve, reject, jobKey, signal: options.signal, requestScope: options.requestScope });
      }),
      cancelImportJob: async (jobKey, options) => {
        jobCancels.push({ jobKey, options });
        return { job: { ...receipt.job, status: 'canceled' } };
      },
      commitImportJob: async (jobKey, spec, options) => {
        jobCommits.push({ jobKey, spec, options });
        return receipt;
      },
      importJobIsTerminal: () => true,
    };
    const importJobModel = load('importJobModel.ts', {
      './importApi': importApi, './importOptions': load('importOptions.ts'),
      './abortableDelay': load('abortableDelay.ts', {}, { window }),
    });
    const { usePersistentImportTask } = load('usePersistentImportTask.ts', {
      react, './importApi': importApi, './importJobModel': importJobModel, './operationApi': { createOperationKey },
      './useLatestRequest': latest, './workspaceClient': workspaceClient,
    }, { window });
    beginRender();
    const dashboardDataRequest = latest.useLatestRequest();
    const importTask = usePersistentImportTask();
    const published = [];
    const notifications = [];
    const metadata = bind(metadataSource, '{ handleImportComplete, refreshDashboardDataOnly }', {
      ...workspaceClient, useCallback: (callback) => callback, fetchDashboardData, dashboardDataRequest,
      cancelDashboardActions: noop, cancelSourceViewActions: noop, cancelConfigActions: noop,
      setRefreshingDashboard: noop,
      setPayload: (payload) => published.push(['payload', payload.workspace]),
      setContextTableKey: (table) => published.push(['table', table]),
      setActiveModuleKey: (module) => published.push(['module', module]),
      setArea: (area) => published.push(['area', area]),
    });
    const panelActions = bind(submitSource, '{ previewCurrentImportRule, submitImport }', {
      ...workspaceClient, importSpec: { action: 'create' }, currentSpecSignature: 'synthetic', preparedImport: false,
      importSpecSignature: () => 'synthetic', importMode: 'create', targetTableKey: '', uniqueFields: [], conflictRule: 'overwrite',
      missingTarget: false, missingUniqueFields: false, displayedScope, fileDraft: { scope: fileScope }, outcomeUnknown: false,
      importFile: syntheticFile, importTask,
      onImportComplete: metadata.handleImportComplete, onRefreshDashboardData: metadata.refreshDashboardDataOnly,
      Toast: { warning: () => notifications.push('warning'), success: () => notifications.push('success'), info: noop },
    });
    return {
      select, published, notifications, requestLog, ...panelActions, uploadSignals, jobStarts, jobCancels, jobCommits, pendingReceipts, stateWrites,
      jobsRefresh(payload, mount = false) {
        return bind(jobsRefreshSource, 'refreshNow', {
          ...workspaceClient, payload, onRefresh: metadata.refreshDashboardDataOnly,
          useEffect: (effect) => { if (mount) effect(); },
        });
      },
      retryFromTaskCenter(job, payload) {
        let preset;
        const openRetry = bind(retryOpen, 'openImportRetry', {
          ...workspaceClient, payload, setImportRetryPreset: (value) => { preset = value; }, openPanel: noop,
        });
        bind('function retry() {\n' + taskRetrySource + '\n}', 'retry', {
          job, payload, ...importJobModel, onRetryImport: openRetry,
        })();
        return preset;
      },
      uploadScopes, finishUpload() { assert.equal(pendingUploads.length, 1); pendingUploads.shift()(); },
      finishReceipt(value) { assert.ok(pendingReceipts.length); pendingReceipts.shift().resolve(value); },
      failReceipt(error) { assert.ok(pendingReceipts.length); pendingReceipts.shift().reject(error); },
      finishRefresh(value) { assert.equal(api.length, 1); api.shift()(value); },
      readTask() { beginRender(); latest.useLatestRequest(); return usePersistentImportTask(); },
    };
  }
  const tick = () => new Promise(setImmediate);
  const sealed = { job: { ...receipt.job, status: 'preview-ready', planDigest: 'task-center-plan' } };
  const summary = { ...sealed.job, action: 'create', requestScope: origin };
  const shownJobs = { ...originPayload, config: {} };
  const jobs = setup();
  jobs.jobsRefresh(shownJobs, true);
  await tick();
  assert.deepEqual(jobs.requestLog, [origin], 'Initial list refresh uses the displayed pair.');
  jobs.finishRefresh(Response.json(originPayload));
  await tick();
  jobs.jobsRefresh({ config: { preferenceSettings: { context: origin } } })();
  await tick();
  assert.deepEqual(jobs.requestLog, [origin, origin], 'Manual refresh uses the displayed pair.');
  jobs.select({ ...origin, workspaceKey: 'next-sandbox' });
  jobs.finishRefresh(Response.json(originPayload));
  await tick();
  assert.deepEqual(jobs.published, [['payload', originPayload.workspace]], 'Late refresh cannot replace the active payload.');

  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const jobList = setup();
    const changed = { ...origin, [key]: 'changed-before-jobs-refresh' };
    jobList.select(changed);
    const refreshOldList = jobList.jobsRefresh(shownJobs, true);
    refreshOldList();
    await tick();
    assert.deepEqual(jobList.requestLog, [], 'Old mounts and manual refresh cannot dispatch with changed selectors.');
    jobList.select(origin);
    refreshOldList();
    jobList.select(changed);
    await tick();
    assert.deepEqual(jobList.requestLog, [], 'The deferred dispatch rechecks that the displayed scope is still active.');
  }
  const noScope = setup();
  noScope.jobsRefresh({ config: {} }, true)();
  await tick();
  assert.deepEqual(noScope.requestLog, [], 'A payload with no scope does not take the ambient selectors.');

  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const f = setup();
    const changed = { ...origin, [key]: 'changed-before-task-center-click' };
    f.select(changed);
    const payloadWithoutWorkspace = { config: { importJobs: [summary] } };
    const preset = f.retryFromTaskCenter(summary, payloadWithoutWorkspace);
    assert.deepEqual(preset.requestScope, origin, 'The old row still owns its scoped sealed receipt.');
    assert.equal(preset.resumeSealedPreview, true);
    assert.equal(preset.planDigest, sealed.job.planDigest);
    const mismatchedPage = { ...payloadWithoutWorkspace, workspace: {
      userWorkspaceKey: changed.userWorkspaceKey, key: changed.workspaceKey,
    } };
    assert.deepEqual(f.retryFromTaskCenter(summary, mismatchedPage).requestScope, origin);

    const signature = 'task-center';
    const resume = bind('const resume = () => ' + resumeCall, 'resume', {
      importPreset: preset, signature, resumeSealedPreview: f.readTask().resumeSealedPreview,
    })();
    await tick();
    assert.deepEqual(f.pendingReceipts[0].requestScope, origin);
    assert.equal(f.pendingReceipts[0].jobKey, sealed.job.jobKey);
    f.finishReceipt(sealed);
    await tick();
    f.finishReceipt(sealed);
    assert.equal(await resume, sealed);
    assert.equal(f.readTask().phase, 'preview-ready');
    assert.equal(await f.readTask().direct(null, { action: 'replace' }, signature), null);
    assert.equal(f.jobCommits.length, 0, 'Viewing an old receipt must not approve a new commit outside its scope.');
    f.select(origin);
    const commit = f.readTask().direct(null, { action: 'replace' }, signature);
    await tick();
    assert.equal(f.jobCommits.length, 1);
    assert.equal(f.jobCommits[0].spec.planDigest, sealed.job.planDigest);
    assert.deepEqual(f.pendingReceipts[0].requestScope, receipt.job);
    f.finishReceipt(receipt);
    assert.equal(await commit, receipt);
  }
  {
    const f = setup();
    for (const requestScope of [undefined, { userWorkspaceKey: origin.userWorkspaceKey }, { ...origin, workspaceKey: '' }]) {
      assert.equal(f.retryFromTaskCenter({ ...summary, requestScope }, {}), undefined, 'No selector fallback for an unscoped sealed receipt.');
    }
    const oldBusinessJob = { status: 'failed', jobKey: 'history-without-scope', action: 'created' };
    const preset = f.retryFromTaskCenter(oldBusinessJob, {});
    assert.equal(preset.jobKey, oldBusinessJob.jobKey);
    assert.equal(preset.resumeSealedPreview, false);
    assert.equal(preset.requestScope, undefined);
    assert.equal(preset.mode, 'create');
    assert.equal(f.retryFromTaskCenter({ ...oldBusinessJob, action: 'unsupported' }, {}), undefined);
    assert.deepEqual(f.uploadScopes, [], 'Ordinary history retry still requires a new explicit file selection.');
  }
  const expectedRoute = [['table', 'table-a'], ['module', 'module-a'], ['area', 'workflow']];
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const replacement = { ...origin, [key]: 'changed-before-import' };
    for (const displayedScope of [origin, replacement]) {
      const stale = setup({ displayedScope });
      stale.select(replacement);
      const attempts = [stale.previewCurrentImportRule(), stale.submitImport()];
      await tick();
      assert.deepEqual(stale.uploadScopes, [], 'An old file may not be uploaded under a new pair, even after the displayed data refreshes.');
      await Promise.all(attempts);
      assert.deepEqual(stale.notifications, ['warning', 'warning']);
    }
    const uploading = setup({ deferUpload: true });
    const original = uploading.readTask().direct(syntheticFile, { action: 'create' }, 'upload-then-create', origin);
    assert.deepEqual(uploading.uploadScopes, [origin]);
    uploading.select({ ...origin, [key]: 'changed-before-create' });
    uploading.finishUpload();
    await tick();
    const [created] = uploading.jobStarts;
    assert.deepEqual(created.options.requestScope, origin);
    assert.equal(created.spec.requestKey, created.options.operationKey);
    assert.ok(created.options.operationKey);
    assert.equal(created.spec.uploadToken, 'upload-a');
    const { requestScope } = uploading.pendingReceipts[0];
    assert.deepEqual({ userWorkspaceKey: requestScope.userWorkspaceKey, workspaceKey: requestScope.workspaceKey }, origin);
    uploading.finishReceipt(receipt);
    assert.equal(await original, receipt);

    for (const embedded of [true, false]) {
      const f = setup();
      const running = f.submitImport();
      await tick();
      f.select({ ...origin, [key]: 'changed' });
      f.finishReceipt(embedded ? { ...receipt, dashboardData: originPayload } : receipt);
      await running;
      assert.equal(f.readTask().phase, 'succeeded', 'Durable receipt settles even when UI is dropped.');
      assert.equal(f.readTask().envelope.importResult.importedRows, 1);
      assert.deepEqual(f.published, []);
      assert.deepEqual(f.notifications, []);
      assert.deepEqual(f.requestLog, [], 'No fallback is launched outside the original scope.');
    }
    for (const success of [true, false]) {
      const f = setup();
      const running = f.submitImport();
      await tick();
      f.finishReceipt(receipt);
      await tick();
      assert.deepEqual(f.requestLog, [origin], 'Fallback captures the original dual scope.');
      f.select({ ...origin, [key]: 'changed' });
      f.finishRefresh(success ? Response.json(originPayload) : Response.json({ error: 'synthetic read failure' }, { status: 500 }));
      await running;
      assert.deepEqual(f.published, []);
      assert.deepEqual(f.notifications, []);
      assert.equal(f.readTask().phase, 'succeeded');
    }
  }
  for (const mode of ['embedded', 'refreshed', 'refresh-failed']) {
    const f = setup();
    const running = f.submitImport();
    await tick();
    f.finishReceipt(mode === 'embedded' ? { ...receipt, dashboardData: originPayload } : receipt);
    if (mode !== 'embedded') {
      await tick();
      assert.deepEqual(f.requestLog, [origin]);
      f.finishRefresh(mode === 'refreshed' ? Response.json(originPayload) : Response.json({ error: 'synthetic read failure' }, { status: 500 }));
    }
    await running;
    assert.deepEqual(f.published, mode === 'refresh-failed' ? [] : [['payload', originPayload.workspace], ...expectedRoute]);
    assert.deepEqual(f.notifications, mode === 'refresh-failed' ? ['warning', 'success'] : ['success']);
    assert.equal(f.readTask().phase, 'succeeded');
  }
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const f = setup();
    const running = f.submitImport();
    await tick();
    f.finishReceipt({ ...receipt, job: { ...receipt.job, [key]: 'foreign' }, dashboardData: originPayload });
    await running;
    assert.deepEqual(f.published, []);
    assert.deepEqual(f.notifications, []);
    assert.equal(f.readTask().phase, 'succeeded');
  }

  {
    const f = setup();
    const older = f.submitImport();
    await tick();
    const newer = f.readTask().preview(syntheticFile, { action: 'create' }, 'new-preview', origin);
    await tick();
    assert.deepEqual(f.jobStarts.map(({ spec }) => spec.execution), ['direct', 'preview']);
    assert.equal(f.uploadSignals.length, 1);
    assert.ok(f.jobStarts.every(({ spec, options }) => spec.requestKey === options.operationKey));
    assert.equal(f.jobStarts[0].options.signal, f.uploadSignals[0]);
    assert.equal(f.jobStarts[0].options.signal, f.pendingReceipts[0].signal);
    assert.equal(f.jobStarts[1].options.signal, f.pendingReceipts[1].signal);
    assert.equal(f.pendingReceipts[0].signal.aborted, true);
    f.finishReceipt({ ...receipt, dashboardData: originPayload });
    await older;
    assert.equal(f.readTask().phase, 'planning');
    assert.deepEqual(f.published, []);
    assert.equal(f.pendingReceipts[0].signal.aborted, false);
    f.finishReceipt({ job: { ...receipt.job, status: 'preview-ready', planDigest: 'preview-digest' } });
    await newer;
    assert.equal(f.readTask().phase, 'preview-ready');
    assert.equal(f.readTask().previewSpecSignature, 'new-preview');
  }

  {
    const f = setup();
    const pendingImport = f.submitImport();
    await tick();
    f.failReceipt(new Error('synthetic unknown import result'));
    await pendingImport;
    assert.equal(f.readTask().phase, 'outcome-unknown');
    const reconciliation = f.readTask().direct(null, { action: 'replace' }, 'recovered-spec');
    await tick();
    assert.equal(f.pendingReceipts[0].jobKey, 'job-a');
    const sealed = {
      job: { ...receipt.job, status: 'preview-ready', planDigest: 'sealed-digest' },
      preview: { schemaChange: { confirmationRequired: true } },
    };
    f.finishReceipt(sealed);
    await tick();
    f.finishReceipt(sealed);
    assert.equal(await reconciliation, sealed);
    assert.equal(f.readTask().previewSpecSignature, 'recovered-spec');
    assert.equal(f.stateWrites.filter(({ envelope }) => envelope === sealed).length, 1);
    const committed = f.readTask().direct(null, { action: 'replace' }, 'recovered-spec');
    await tick();
    assert.equal(f.jobCommits.length, 1);
    const [{ jobKey, spec }] = f.jobCommits;
    assert.equal(jobKey, 'job-a');
    assert.equal(spec.planDigest, 'sealed-digest');
    assert.equal(spec.confirmReplaceSchema, true);
    assert.equal(f.uploadSignals.length, 1);
    assert.equal(f.jobStarts.length, 1);
    f.finishReceipt(receipt);
    await committed;
    assert.equal(f.readTask().phase, 'succeeded');
  }

  {
    const f = setup();
    const pendingImport = f.submitImport();
    await tick();
    const cancel = f.readTask().cancel();
    await tick();
    assert.equal(f.jobCancels.length, 1);
    assert.equal(f.jobCancels[0].jobKey, 'job-a');
    assert.equal(f.pendingReceipts[0].signal.aborted, true);
    f.finishReceipt({ ...receipt, dashboardData: originPayload });
    await pendingImport;
    const canceled = { job: { ...receipt.job, status: 'canceled' } };
    f.finishReceipt(canceled);
    assert.equal(await cancel, canceled);
    assert.equal(f.readTask().phase, 'canceled');
    assert.equal(f.stateWrites.filter(({ envelope }) => envelope === canceled).length, 1);
    assert.deepEqual(f.published, []);
  }
}

async function assertBatchRequestScope() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const origin = { userWorkspaceKey: 'batch-parent', workspaceKey: 'batch-sandbox' };
  const files = [new File(['col\n1\n'], 'a.csv'), new File(['col\n2\n'], 'b.csv')];
  const folderOptions = { rootName: 'synthetic', allFiles: files, copyToProject: true };
  const load = (name, dependencies = {}, globals = {}) => compileTypeScriptFixture(
    ts, fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8'), name,
  )(dependencies, globals);
  const tick = () => new Promise(setImmediate);
  function setup() {
    const storage = new Map();
    const noop = () => undefined;
    const window = {
      localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
      sessionStorage: { getItem: () => null }, setInterval: noop, clearInterval: noop, addEventListener: noop, removeEventListener: noop,
    };
    const workspace = load('workspaceClient.ts', {}, { window });
    const select = (scope) => {
      workspace.setActiveUserWorkspaceKey(scope.userWorkspaceKey);
      workspace.setActiveWorkspaceKey(scope.workspaceKey);
    };
    select(origin);
    const errors = load('apiErrors.ts');
    const status = load('operationStatus.ts');
    const apiResponse = load('apiResponse.ts', { './apiErrors': errors, './operationStatus': status });
    const transport = [];
    let release;
    let reserves = 0;
    let uploads = 0;
    const apiClient = load('apiClient.ts', {
      './workspaceClient': workspace, './apiResponse': apiResponse, './apiErrors': errors, './tableQueryBatch': {},
    }, {
      async fetch(url, options) {
        const { headers } = options;
        transport.push({
          url, signal: options.signal, operationKey: headers.get('X-BI-Operation-Key'),
          scope: { userWorkspaceKey: headers.get('X-BI-User-Workspace-Key'), workspaceKey: headers.get('X-BI-Workspace-Key') },
        });
        if (url === '/api/import-batches') {
          if (reserves++ === 0) await new Promise((resolve) => { release = resolve; });
          return Response.json({ batch: { status: 'reserved' } });
        }
        if (url === '/api/import-folder-copies') return Response.json({ folderCopy: { copyKey: 'owned', status: 'copying' } });
        if (url === '/api/import-uploads') {
          return Response.json({ error: 'synthetic upload failure', committed: false }, { status: uploads++ ? 409 : 500 });
        }
        if (url === '/api/import-batches/owned-batch/cancel') return Response.json({ batch: { status: 'canceled' } });
        if (url === '/api/import-folder-copies/owned/cancel') return Response.json({ folderCopy: { status: 'canceled' } });
        throw new Error('Unexpected fixture request: ' + url);
      },
    });
    const importApi = load('importApi.ts', { './apiClient': apiClient });
    const operationApi = { createOperationKey: () => 'owned-batch' };
    const { react, render } = createHookFixture();
    const { useBatchImportTask } = load('useBatchImportTask.ts', {
      react, './workspaceClient': workspace, './importApi': importApi,
      './batchImportModel': load('batchImportModel.ts'),
      './importFolderApi': load('importFolderApi.ts', { './apiClient': apiClient }),
      './importJobModel': load('importJobModel.ts', {
        './importApi': importApi, './importOptions': load('importOptions.ts'),
        './abortableDelay': load('abortableDelay.ts', {}, { window }),
      }),
      './sourceApi': {}, './operationApi': operationApi,
      './useLatestRequest': load('useLatestRequest.ts', {
        react, './workspaceClient': workspace, './apiErrors': errors, './operationStatus': status, './operationApi': operationApi,
      }),
    }, { window });
    const read = (scope = origin) => render(() => useBatchImportTask(scope));
    read().replaceFiles(files, origin, folderOptions);
    return { read, select, transport, releaseReserve: () => release() };
  }
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const destination = { ...origin, [key]: 'batch-replacement' };
    for (const displayed of [origin, destination]) {
      const stale = setup();
      stale.select(destination);
      const attempted = stale.read(displayed).run();
      await tick();
      assert.deepEqual(stale.transport, [], 'A stale selection cannot start a new reservation.');
      assert.equal(await attempted, null);
    }
    const started = setup();
    const attempt = started.read().run();
    await tick();
    assert.deepEqual(started.transport.map(({ scope }) => scope), [origin]);
    started.select(destination);
    started.releaseReserve();
    await attempt;
    assert.equal(started.read(destination).phase, 'outcome-unknown');

    await started.read(destination).run();
    assert.equal(started.read(destination).phase, 'failed');
    assert.equal(await started.read(destination).release(), true);
    assert.deepEqual(started.transport.map(({ url }) => url), [
      '/api/import-batches', '/api/import-folder-copies', '/api/import-uploads',
      '/api/import-batches', '/api/import-folder-copies', '/api/import-uploads',
      '/api/import-batches/owned-batch/cancel', '/api/import-folder-copies/owned/cancel',
    ]);
    assert.deepEqual(started.transport.map(({ scope }) => scope), Array(8).fill(origin));
    assert.ok(started.transport.every(({ operationKey }) => operationKey.startsWith('owned-batch:')));
    assert.equal(started.transport[0].operationKey, started.transport[3].operationKey);
    assert.equal(started.transport[0].signal, started.transport[2].signal);
    assert.equal(started.transport[6].signal, undefined, 'Cleanup does not use an aborted dispatch signal.');
  }
}

try {
  await assertBatchRequestScope();
} catch (error) {
  findings.push({ code: 'batch-import-workspace-lifecycle-regressed', detail: String(error) });
}

try {
  await assertScopedImportReceipt();
} catch (error) {
  findings.push({ code: 'import-receipt-publication-scope', detail: String(error) });
}

async function assertScopedBusinessKnowledgeRequests() {
  const frontend = path.join(projectRoot, 'frontend');
  const ts = createRequire(path.join(frontend, 'package.json'))('typescript');
  const load = (name, imports = {}, globals = {}) => compileTypeScriptFixture(
    ts, fs.readFileSync(path.join(frontend, 'src', name), 'utf8'),
  )(imports, globals);
  const apiErrors = load('apiErrors.ts');
  const response = load('apiResponse.ts', { './apiErrors': apiErrors, './operationStatus': load('operationStatus.ts') });
  const workspaceClient = load('workspaceClient.ts', {}, { window: {
    localStorage: { getItem: () => 'changed-selector' },
    sessionStorage: { getItem: () => null },
  } });
  const requests = [];
  const apiClient = load('apiClient.ts', {
    './apiErrors': apiErrors, './apiResponse': response, './workspaceClient': workspaceClient,
    './tableQueryBatch': { batchTableQuery: () => { throw new Error('Unexpected batching for knowledge list'); } },
  }, {
    fetch: async (url, options) => {
      requests.push({ url, ...options });
      if (options.method !== 'POST') return Response.json({ businessKnowledge: [{ knowledgeKey: 'rule-a' }] });
      const result = JSON.parse(options.body);
      if (url === '/api/business-knowledge') return Response.json({ businessKnowledgeEntry: { knowledgeKey: 'rule-a' } }, { status: 201 });
      return Response.json({
        businessKnowledgeEntry: result.action === 'delete' ? null : { knowledgeKey: 'rule-a' },
        deleted: result.action === 'delete',
      });
    },
  });
  const { fetchBusinessKnowledge, writeBusinessKnowledge } = load('businessKnowledgeApi.ts', { './apiClient': apiClient });
  const { signal } = new AbortController();
  const requestScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  assert.deepEqual(await fetchBusinessKnowledge({ kind: 'business-rule', search: '字 词', includeArchived: true }, {
    signal, requestScope,
  }), [{ knowledgeKey: 'rule-a' }]);
  assert.equal(requests.length, 1);
  const [request] = requests;
  const url = new URL(request.url, 'http://fixture.test');
  assert.equal(url.pathname, '/api/business-knowledge');
  assert.deepEqual(Object.fromEntries(url.searchParams), { kind: 'business-rule', search: '字 词', includeArchived: 'true' });
  assert.equal(request.signal, signal);
  assert.equal(request.headers.get('X-BI-User-Workspace-Key'), requestScope.userWorkspaceKey);
  assert.equal(request.headers.get('X-BI-Workspace-Key'), requestScope.workspaceKey);
  assert.equal(request.headers.has('X-BI-Operation-Key'), false);
  const change = { name: '修订规则', expectedVersion: 3 };
  const deletion = { action: 'delete', expectedVersion: 3 };
  await writeBusinessKnowledge(undefined, { kind: 'analysis-note', body: '备注' }, { signal, requestScope });
  await writeBusinessKnowledge('rule/a', change, { signal, requestScope });
  await writeBusinessKnowledge('rule/a', deletion, { signal, requestScope });
  assert.deepEqual(requests.slice(1).map(({ url, method, body }) => [url, method, JSON.parse(body)]), [
    ['/api/business-knowledge', 'POST', { kind: 'analysis-note', body: '备注' }],
    ['/api/business-knowledge/rule%2Fa', 'POST', change],
    ['/api/business-knowledge/rule%2Fa', 'POST', deletion],
  ]);
  for (const write of requests.slice(1)) {
    assert.equal(write.signal, signal);
    assert.equal(write.headers.get('X-BI-User-Workspace-Key'), requestScope.userWorkspaceKey);
    assert.equal(write.headers.get('X-BI-Workspace-Key'), requestScope.workspaceKey);
    assert.equal(write.headers.has('X-BI-Operation-Key'), false);
  }
}

try {
  await assertScopedBusinessKnowledgeRequests();
} catch (error) {
  findings.push({ code: 'business-knowledge-request-scope', detail: String(error) });
}

function recoveryPanelFixture() {
  const frontend = path.join(projectRoot, 'frontend');
  const ts = createRequire(path.join(frontend, 'package.json'))('typescript');
  const source = (name) => path.join(frontend, 'src', name);
  const load = (name, imports = {}, globals = {}) => compileTypeScriptFixture(
    ts, fs.readFileSync(source(name), 'utf8'), name,
  )(imports, globals);
  const { react, render } = createHookFixture();
  const workspaceKey = 'sandbox-fixture';
  const requestScope = { userWorkspaceKey: 'user-fixture', workspaceKey };
  let selectors = requestScope;
  let displayedScope = requestScope;
  const workspaceClient = load('workspaceClient.ts', {}, { window: {
    localStorage: { getItem: (key) => key === 'biActiveWorkspaceKey' ? selectors.workspaceKey : selectors.userWorkspaceKey },
  } });
  const scopeIsCurrent = (scope) => workspaceClient.hasSameScope(scope, displayedScope) && workspaceClient.isCurrentWorkspaceRequestScope(scope);
  const unexpected = () => { throw new Error('Unrelated recovery operation was called'); };
  const lists = [];
  const creations = [];
  const verifies = [];
  const restores = [];
  const successes = [];
  const failures = [];
  let confirmation;
  let operationCount = 0;
  const snapshotApi = {
    fetchWorkspaceSnapshots: (options) => new Promise((resolve) => lists.push({ resolve, ...options })),
    createWorkspaceSnapshot: (_payload, options) => {
      assert.deepEqual(options.requestScope, requestScope);
      return new Promise((resolve) => creations.push(resolve));
    },
    verifyWorkspaceSnapshot: (_key, _payload, options) => new Promise((resolve, reject) => verifies.push({ resolve, reject, ...options })),
    restoreWorkspaceSnapshot: (_key, payload, options) => new Promise((resolve, reject) => restores.push({ resolve, reject, payload, ...options })),
  };
  const dependencies = {
    react, './workspaceClient': workspaceClient, './workspaceSnapshotApi': snapshotApi,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: {
      success: (message) => successes.push(message), error: (message) => failures.push(message),
    } },
    './useLatestRequest': load('useLatestRequest.ts', {
      react, './workspaceClient': workspaceClient, './apiErrors': load('apiErrors.ts'),
      './operationStatus': load('operationStatus.ts'), './operationApi': {
        createOperationKey: () => 'synthetic-recovery-operation-' + ++operationCount, requestOperationCancel: unexpected,
      },
    }),
  };
  const jsx = (type, props) => ({ type, props });
  const listModule = 'useWorkspaceSnapshotList.ts';
  const { WorkspaceRecoveryPanel } = load('WorkspaceRecoveryPanel.tsx', {
    ...dependencies,
    './useMetadataActionChannel': load('useMetadataActionChannel.ts', dependencies),
    './useWorkspaceSnapshotList': fs.existsSync(source(listModule)) ? load(listModule, dependencies) : undefined,
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: Symbol('fragment') },
    './AppDialogFrame': { AppDialogFrame: 'fixture-dialog' },
    './displayFormat': { formatLocalTimestamp: (value) => value },
    './useDelayedLoading': { useDelayedLoading: () => false },
    './styles-workspace-recovery.css': {},
  });
  const panel = () => render(() => WorkspaceRecoveryPanel({
    requestScope, scopeIsCurrent, currentWorkspaceName: 'Fixture', memberRole: 'owner',
    workspaces: [{ key: workspaceKey, name: 'Fixture' }],
    setWorkspaces: unexpected, requestDiscardDashboardChanges: (_label, action) => { confirmation = action; }, onClose: unexpected,
  }));
  function elements(tree, type) {
    if (Array.isArray(tree)) return tree.flatMap((child) => elements(child, type));
    if (!tree?.props) return [];
    const children = elements(tree.props.children, type);
    return tree.type === type ? [tree, ...children] : children;
  }
  const snapshot = (label) => ({
    snapshotKey: label, label, sourceWorkspaceKey: workspaceKey, status: 'ready',
    createdBy: 'fixture', createdAt: '2026-01-01T12:00:00Z', sizeBytes: 1024, origin: 'manual', reason: 'manual',
  });
  return {
    lists, creations, verifies, restores, successes, failures, panel, snapshot, requestScope,
    select(scope) { selectors = scope; },
    display(scope) { displayedScope = scope; },
    submitRestore() { elements(panel(), 'fixture-dialog')[0].props.onSubmit(); },
    closeRestore() { elements(panel(), 'fixture-dialog')[0].props.onClose(); },
    confirmRestore() { confirmation(); },
    visibleLabels: () => elements(panel(), 'article').map((article) => elements(article, 'strong')[0].props.children),
    click(label) {
      const button = elements(panel(), 'button').find(({ props }) => props.children === label);
      assert.ok(button && !button.props.disabled, `Recovery button must be enabled: ${label}`);
      button.props.onClick();
    },
    async completeList(request, ...labels) {
      request.resolve(labels.map(snapshot));
      await new Promise(setImmediate);
    },
  };
}

try {
  const fixture = recoveryPanelFixture();
  fixture.panel();
  assert.equal(fixture.lists.length, 1);
  await fixture.completeList(fixture.lists.shift(), 'existing');
  fixture.click('刷新');
  fixture.click('刷新');
  assert.equal(fixture.lists.length, 2);
  const [older, latest] = fixture.lists;
  assert.deepEqual(latest.requestScope, fixture.requestScope);
  await fixture.completeList(latest, 'newest', 'existing');
  assert.deepEqual(fixture.visibleLabels(), ['newest', 'existing']);
  // Resolve after abort as well, so checking cancellation alone cannot pass this test.
  await fixture.completeList(older, 'existing');
  assert.deepEqual(fixture.visibleLabels(), ['newest', 'existing'], 'Late refresh cannot replace the latest list');
  assert.deepEqual(fixture.successes, ['恢复点列表已刷新']);
  assert.equal(older.signal?.aborted, true);
} catch (error) {
  findings.push({ code: 'workspace-recovery-refresh-order', detail: String(error) });
}

try {
  const fixture = recoveryPanelFixture();
  fixture.click('创建恢复点');
  assert.equal(fixture.lists.length, 1);
  assert.equal(fixture.creations.length, 1);
  fixture.creations[0](fixture.snapshot('created'));
  await new Promise(setImmediate);
  assert.deepEqual(fixture.successes, ['已创建并校验恢复点']);
  await fixture.completeList(fixture.lists[0], 'existing', 'found-by-initial-list');
  assert.deepEqual(fixture.visibleLabels(), ['created', 'existing', 'found-by-initial-list'],
    'A confirmed creation and every recovery point from the in-flight list must survive');
  assert.equal(fixture.lists.length, 1, 'Preserving both arrivals needs no additional list call');
} catch (error) {
  findings.push({ code: 'workspace-recovery-created-receipt-overwritten', detail: String(error) });
}

try {
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const fixture = recoveryPanelFixture();
    fixture.panel();
    await fixture.completeList(fixture.lists[0], 'existing');
    fixture.click('恢复为新沙盒');
    fixture.submitRestore();
    const replacement = { ...fixture.requestScope, [key]: 'replacement' };
    fixture.select(replacement);
    fixture.confirmRestore();
    fixture.click('刷新');
    fixture.click('创建恢复点');
    fixture.click('重新校验');
    assert.deepEqual([fixture.lists.length, fixture.creations.length, fixture.verifies.length, fixture.restores.length], [1, 0, 0, 0]);

    fixture.select(fixture.requestScope);
    fixture.display(replacement);
    fixture.confirmRestore();
    assert.equal(fixture.restores.length, 0, 'Returning the selectors does not authorize an old confirmation against a new displayed payload.');

    fixture.display(fixture.requestScope);
    fixture.closeRestore();
    fixture.click('重新校验');
    fixture.select(replacement);
    fixture.verifies[0].reject(new Error('stale verification failure'));
    await new Promise(setImmediate);
    assert.deepEqual(fixture.failures, []);
    assert.equal(fixture.lists.length, 1, 'A stale verification error must not reload another workspace.');
  }

  const fixture = recoveryPanelFixture();
  fixture.panel();
  await fixture.completeList(fixture.lists[0], 'existing');
  fixture.click('恢复为新沙盒');
  fixture.submitRestore();
  fixture.confirmRestore();
  const first = fixture.restores[0];
  assert.deepEqual(first.requestScope, fixture.requestScope);
  assert.equal(first.payload.requestKey, first.operationKey);
  assert.ok(first.signal instanceof AbortSignal);
  first.reject(new Error('synthetic unknown response'));
  await new Promise(setImmediate);
  assert.match(fixture.failures[0], /恢复工作区结果尚未确认/);
  fixture.closeRestore();
  fixture.click('重新校验');
  const verification = fixture.verifies[0];
  assert.deepEqual(verification.requestScope, fixture.requestScope);
  assert.ok(verification.signal instanceof AbortSignal);
  assert.equal(verification.operationKey, undefined);
  verification.reject(new Error('synthetic verification failure'));
  await new Promise(setImmediate);
  assert.equal(fixture.failures[1], 'synthetic verification failure');
  assert.equal(fixture.lists.length, 2, 'A current failed verification reloads the recovery list.');
  await fixture.completeList(fixture.lists[1], 'existing');
  fixture.click('恢复为新沙盒');
  fixture.submitRestore();
  fixture.confirmRestore();
  const retry = fixture.restores[1];
  assert.deepEqual(retry.payload, first.payload, 'An intervening verification must not reset the restore operation key.');
  fixture.select({ ...fixture.requestScope, userWorkspaceKey: 'replacement' });
  retry.resolve({ workspace: { key: 'old-parent-result' }, workspaces: [] });
  await new Promise(setImmediate);
  assert.deepEqual(fixture.successes, [], 'A delayed restore must not publish into the selected replacement scope.');
  assert.equal(fixture.failures.length, 2, 'Only current operations may publish errors.');
} catch (error) {
  findings.push({ code: 'workspace-recovery-action-scope', detail: String(error) });
}

try {
  const frontend = path.join(projectRoot, 'frontend');
  const ts = createRequire(path.join(frontend, 'package.json'))('typescript');
  const load = (name, imports = {}, globals = {}) => compileTypeScriptFixture(
    ts, fs.readFileSync(path.join(frontend, 'src', name), 'utf8'), name,
  )(imports, globals);
  const requestScope = { userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' };
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    const { react, render } = createHookFixture();
    const replacement = { ...requestScope, [key]: 'replacement' };
    let selectors = requestScope;
    let displayed = requestScope;
    let confirm;
    let operationCount = 0;
    const requests = [];
    const lifecycle = [];
    const publications = [];
    const workspaceClient = load('workspaceClient.ts', {}, { window: { localStorage: {
      getItem: (name) => name === 'biActiveUserWorkspaceKey' ? selectors.userWorkspaceKey : selectors.workspaceKey,
      setItem: (_name, value) => publications.push(value),
    } } });
    const apiErrors = load('apiErrors.ts');
    const { useWorkspaceActions } = load('useWorkspaceActions.ts', {
      react, './workspaceClient': workspaceClient, './apiClient': apiErrors,
      './workspaceApi': {
        createWorkspace: (body, options) => new Promise((resolve, reject) => requests.push({ body, options, resolve, reject })),
        updateWorkspaceLifecycleStatus: (workspace, action, options) => new Promise((resolve, reject) => lifecycle.push({ key: workspace.key, action, options, resolve, reject })),
      },
      './useLatestRequest': load('useLatestRequest.ts', {
        react, './workspaceClient': workspaceClient, './apiErrors': apiErrors,
        './operationStatus': load('operationStatus.ts'), './operationApi': { createOperationKey: () => `fixture-${++operationCount}` },
      }),
      '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: {
        error: (message) => publications.push(message), success: (message) => publications.push(message),
      } },
    }, { window: { location: { reload: () => publications.push('reload') } } });
    const actions = () => render(() => useWorkspaceActions({
      requestScope: displayed,
      scopeIsCurrent: (scope) => workspaceClient.hasSameScope(scope, displayed) && workspaceClient.isCurrentWorkspaceRequestScope(scope),
      setUserWorkspaces: () => assert.fail('Sandbox creation cannot update parent workspaces.'),
      setWorkspaces: (workspaces) => publications.push(workspaces),
      requestDiscardDashboardChanges: (_label, action) => { confirm = action; },
    }));
    const create = () => actions().createWorkspace('Synthetic', 'clone');
    selectors = replacement;
    create();
    assert.equal(confirm, undefined, 'A stale form must not ask to discard or save a dashboard draft.');
    selectors = requestScope;
    create();
    selectors = replacement;
    confirm();
    assert.deepEqual(requests, [], 'Changing either selector while confirmation was open blocks creation.');
    selectors = requestScope;
    create();
    confirm();
    assert.deepEqual(requests[0].body, { name: 'Synthetic', mode: 'clone', sourceWorkspaceKey: 'sandbox-a' });
    assert.deepEqual(requests[0].options.requestScope, requestScope);
    displayed = replacement;
    requests[0].resolve({ workspaces: [], workspace: { key: 'created' } });
    await new Promise(setImmediate);
    assert.deepEqual(publications, [], 'A late committed receipt cannot update a different displayed workspace.');
    assert.equal(actions().task, null);
    displayed = requestScope;
    create();
    confirm();
    selectors = replacement;
    requests[1].reject(new Error('old scope error'));
    await new Promise(setImmediate);
    assert.deepEqual(publications, [], 'Old errors must not publish in the selected workspace.');
    assert.equal(actions().task, null);
    selectors = requestScope;
    create();
    confirm();
    requests[2].reject(new Error('current failure'));
    await new Promise(setImmediate);
    assert.deepEqual(publications, ['current failure']);

    publications.length = 0;
    confirm = undefined;
    const target = { userWorkspaceKey: requestScope.userWorkspaceKey, key: 'target-sandbox', name: 'Exact sandbox name' };
    const archiveKey = 'archive-confirmation-attempt';
    let archiveClosed = 0;
    const archive = () => actions().updateWorkspaceLifecycle(target, 'archive', archiveKey, () => { archiveClosed += 1; });
    selectors = replacement;
    actions().switchWorkspace(target);
    archive();
    actions().updateWorkspaceLifecycle(target, 'restore');
    assert.equal(await actions().deleteNow(target, target.name), false);
    assert.equal(confirm, undefined);
    assert.deepEqual(lifecycle, [], 'Stale sandbox selections and lifecycle actions must not dispatch.');

    selectors = requestScope;
    actions().switchWorkspace(target);
    selectors = replacement;
    confirm();
    assert.deepEqual(publications, [], 'Navigation must recheck scope after a delayed draft confirmation.');

    selectors = requestScope;
    archive();
    assert.deepEqual(lifecycle[0].options.requestScope, requestScope);
    assert.equal(lifecycle[0].options.operationKey, archiveKey);
    displayed = replacement;
    lifecycle[0].resolve({ workspaces: ['old registry'] });
    await new Promise(setImmediate);
    assert.deepEqual(publications, [], 'A completed old archive must not replace the displayed registry.');
    assert.equal(archiveClosed, 0, 'A completed old archive must not dismiss the displayed form.');
    assert.equal(actions().task, null);

    displayed = requestScope;
    const first = actions().deleteNow(target, target.name);
    const original = lifecycle[1];
    assert.deepEqual(original.options.requestScope, requestScope);
    assert.ok(original.options.signal instanceof AbortSignal);
    assert.equal(original.options.confirmationName, target.name);
    original.reject(new Error('uncertain deletion'));
    assert.equal(await first, false);
    assert.match(publications.pop(), /彻底删除工作区结果尚未确认/);

    const retry = actions().deleteNow(target, target.name);
    const repeated = lifecycle[2];
    assert.equal(repeated.options.operationKey, original.options.operationKey);
    selectors = replacement;
    repeated.resolve({ workspaces: ['old deleted registry'] });
    assert.equal(await retry, false);
    assert.deepEqual(publications, [], 'A delayed delete must not publish or dismiss a replacement confirmation.');
    assert.equal(actions().task, null);

    selectors = requestScope;
    archive();
    const failedArchive = lifecycle.at(-1);
    failedArchive.reject(new apiErrors.ApiResponseError('archive needs repair', 'WORKSPACE_MUTATION_REPAIR_REQUIRED', null, 503));
    await new Promise(setImmediate);
    assert.equal(publications.pop(), 'archive needs repair');
    assert.equal(archiveClosed, 0, 'A repair response keeps the original confirmation available.');
    archive();
    const replayedArchive = lifecycle.at(-1);
    assert.deepEqual(replayedArchive.options, failedArchive.options, 'Retry must submit the same workspace and operation key.');
    replayedArchive.resolve({ workspaces: ['archived registry'] });
    await new Promise(setImmediate);
    assert.equal(archiveClosed, 1);
    assert.deepEqual(publications, [['archived registry'], '已归档：Exact sandbox name']);
  }
} catch (error) {
  findings.push({ code: 'workspace-sandbox-create-scope', detail: String(error) });
}

console.log(JSON.stringify({
  ok: findings.length === 0,
  checked: {
    app: 'frontend/src/App.tsx',
    appPanelBody: 'frontend/src/AppPanelBody.tsx',
    tableImportPanel: 'frontend/src/TableImportPanel.tsx',
    importApi: 'frontend/src/importApi.ts',
    importFolderApi: 'frontend/src/importFolderApi.ts',
    importJobModel: 'frontend/src/importJobModel.ts',
    persistentImportTask: 'frontend/src/usePersistentImportTask.ts',
    batchImportModel: 'frontend/src/batchImportModel.ts',
    batchImportTask: 'frontend/src/useBatchImportTask.ts',
    batchImportFlow: 'frontend/src/BatchImportFlow.tsx',
    importTaskReceipt: 'frontend/src/ImportTaskReceipt.tsx',
    jobsWorkspace: 'frontend/src/JobsWorkspace.tsx',
    formulaManagementPanel: 'frontend/src/FormulaManagementPanel.tsx',
    businessKnowledgePanel: 'frontend/src/BusinessKnowledgePanel.tsx',
    aiAssistantPanel: 'frontend/src/AiAssistantPanel.tsx',
    webAgentRuns: 'frontend/src/useWebAgentRuns.ts',
    webAgentApi: 'frontend/src/webAgentApi.ts',
    configPanel: 'frontend/src/ConfigCodePanel.tsx',
    inspector: 'frontend/src/DashboardInspectorPanel.tsx',
    widgetProperties: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
    relationship: 'frontend/src/RelationshipWorkspace.tsx',
    relationshipController: 'frontend/src/useRelationshipWorkbenchController.ts',
    widget: 'frontend/src/DashboardWidgetCard.tsx',
    relationshipWidget: 'frontend/src/DashboardRelationshipWidgetCard.tsx',
    tableQueryHook: 'frontend/src/useTableQueryResult.ts',
    tableFieldsPanel: 'frontend/src/TableFieldsPanel.tsx',
    systemStatusPanel: 'frontend/src/SystemStatusPanel.tsx',
    workspaceRecoveryPanel: 'frontend/src/WorkspaceRecoveryPanel.tsx',
    metadataActions: 'frontend/src/useMetadataActions.ts',
    hook: 'frontend/src/useLatestRequest.ts',
    operationHook: 'frontend/src/useOperationRequest.ts',
  },
  channelCount: 23,
  findings,
}, null, 2));
process.exit(findings.length ? 1 : 0);
