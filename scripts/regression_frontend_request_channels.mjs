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
const groupedImportPanel = fs.readFileSync(path.join(projectRoot, 'frontend/src/GroupedImportPanel.tsx'), 'utf8');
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
  /cached\?\.signature !== signature \|\| !hasSameScope\(cached\.requestScope, request\.requestScope\)[\s\S]*?uploadImportFile\(file, request\)[\s\S]*?sealedJob = !knownJob && state\.phase === 'preview-ready' && previewEnvelope\?\.job\.status === 'preview-ready'[\s\S]*?if \(sealedJob && !isCurrentWorkspaceRequestScope\(sealedJob\)\) return null;[\s\S]*?commitImportJob\(sealedJob\.jobKey/,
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
  /const settle = async [\s\S]*?currentJobKeyRef\.current = initial\.job\.jobKey;[\s\S]*?await settleImportJob\(initial, signal, \(\{ job \}\) => patchItem\(index, \{\s*status,[\s\S]*?currentJobKeyRef\.current = '';/,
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
  /const matchesUnknownSpec = outcomeUnknown && importTask\.uncertainSpecSignature === currentSpecSignature[\s\S]*?const uncertaintyMatchesCurrentSpec = !outcomeUnknown \|\| matchesUnknownSpec[\s\S]*?const canPreview = Boolean\(importFile \|\| replanJob\) && canSubmit && !pendingSchemaChange && uncertaintyMatchesCurrentSpec\s*&& \(!outcomeUnknown \|\| importTask\.intent === 'preview'\)[\s\S]*?const canDirect = canSubmit && uncertaintyMatchesCurrentSpec\s*&& \(!outcomeUnknown \|\| importTask\.intent !== 'preview'\)/,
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
  /const replanJob = !importFile && importPreset\?\.resumeSealedPreview[\s\S]*?shopCheck\?\.blocked \? envelope\?\.job : undefined[\s\S]*?const canPreview = Boolean\(importFile \|\| replanJob\) && canSubmit/,
  'sealed-import-preview-requires-local-file',
  'Only a paused cross-shop merge can use its sealed upload for a new preview without the local file.',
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
  tableImportPanel,
  /outcomeUnknown && canPreview \? '按原请求重试预演'[\s\S]*?outcomeUnknown && canDirect\s*\? importTask.intent === 'commit' \? '核对原任务' : '核对或重试原导入'/,
  'import-unknown-outcome-action-ambiguous',
  'An unknown commit must offer a lookup, distinct from an idempotent retry of the original request.',
);
requirePattern(
  importTaskReceipt,
  /查看完整 JSON 回执[\s\S]*?复制回执[\s\S]*?继续导入/,
  'complete-import-receipt-missing',
  'Successful imports must retain a complete inspectable receipt.',
);
requirePattern(
  jobsWorkspace,
  /const \{ jobs, delayed \} = useImportJobPolling\(payload\.config\.importJobs, onRefresh\)[\s\S]*?jobImportResult\(job\)/,
  'durable-import-task-center-refresh-missing',
  'The task center must refresh active durable jobs and render their actual result.',
);
requirePattern(
  importJobPolling,
  /const scope = rows\?\.\[0\]\?\.requestScope[\s\S]*?options = \{ requestScope: scope, signal \}[\s\S]*?fetchImportJob\(jobKey, options\)[\s\S]*?if \(isCurrent\(\)\)[\s\S]*?hasSameScope\(entry\.value\.job, scope\)[\s\S]*?importJobStopsPolling\(job\.status\)[\s\S]*?setDurableUpdates[\s\S]*?onRefresh\(scope\)[\s\S]*?setTimeout\(poll, 1200\)[\s\S]*?controller\.abort\(\)/,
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
  /ariaLabel="批量首次导入警告"[\s\S]*?type="danger"[\s\S]*?确认规则并选择文件[\s\S]*?仅适用于新工作区首次批量导入[\s\S]*?按完整字段集合分组，忽略字段顺序。每组建一张表[\s\S]*?连续追加，不查重、不覆盖/,
  'batch-import-red-confirmation-missing',
  'Multi-file selection must remain behind an explicit warning that explains grouping, append and no-dedup semantics.',
);
requirePattern(
  batchImportFlow,
  /initialSelection[\s\S]*?确认文件夹首次批量导入[\s\S]*?confirmFolderSelection\(false\)[\s\S]*?仅链接，文件夹在原路径[\s\S]*?type="danger"[\s\S]*?confirmFolderSelection\(true\)[\s\S]*?导入文件夹副本到项目[\s\S]*?按完整字段集合分组[\s\S]*?连续追加，不查重、不覆盖[\s\S]*?失败整批回滚[\s\S]*?逐个导入，失败时保留已完成的数据源/,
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
  /result: appended\.importResult,[\s\S]*?await cleanupPreview\(analyzed\.job\.jobKey, index\)/,
  'batch-import-redundant-preview-cleanup-missing',
  'A redundant preview must be canceled immediately after its append converges so large folder imports keep bounded durable staging.',
);
requirePattern(
  batchImportTask,
  /businessMutationInFlightRef\.current = true[\s\S]*?createImportJob\([\s\S]*?phase: unknown \? 'outcome-unknown'[\s\S]*?使用原批次核对[\s\S]*?if \(businessMutationInFlightRef\.current\) cancelOutcomeUnknownRef\.current = true/,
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
  /const finishBatch = async [\s\S]*?completeFirstImportBatch\(batchKey[\s\S]*?reserveFirstImportBatch\([\s\S]*?selection\.reserved = true;[\s\S]*?createImportJob\(\{[\s\S]*?batchKey[\s\S]*?action: 'append'[\s\S]*?batchKey[\s\S]*?return await finishBatch\(\);\s*\} catch/,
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
  groupedImportPanel,
  /const locked = busy \|\| uncertain[\s\S]*?block\(locked\)[\s\S]*?submitFileGroups\(review\.intent, review\.seal, key, scope, uncertain\)[\s\S]*?uncertain \? '核对原批次'/,
  'grouped-import-uncertain-replay-missing',
  'An unknown outcome must keep the batch locked and only look up the previous commit.',
);
requirePattern(
  tableImportPanel,
  /id="import-entry-connector-tab"\s+disabled=\{importExitBlocked \|\| batchFlowOpen \|\| !!target\}/,
  'grouped-import-tab-switch-missing-guard',
  'Switching tabs must not unmount a running or unresolved grouped import or abandon a targeted batch.',
);
requirePattern(
  tableImportPanel,
  /key=\{match\.tableKey\} type="button" disabled=\{fileSelectionLocked\}[\s\S]*?const disabled = fileSelectionLocked \|\|[\s\S]*?value=\{targetTableKey\}\s+disabled=\{fileSelectionLocked\}[\s\S]*?type="checkbox"\s+disabled=\{fileSelectionLocked\}[\s\S]*?disabled=\{fileSelectionLocked\}\s+className=\{conflictRule === option\.value/,
  'sealed-import-rule-guard-missing',
  'A resumed plan has no local file. Its target, operation and merge rules must stay bound until the user starts over.',
);
requirePattern(
  batchImportTask,
  /const release = useCallback[\s\S]*?cancelFirstImportBatch\(batchKey[\s\S]*?folderCopy\.status !== 'ready'[\s\S]*?cancelImportFolderCopy[\s\S]*?beforeunload[\s\S]*?exitBlocked,/,
  'batch-import-explicit-release-and-unload-guard-missing',
  'Only explicit safe exit may release the reservation and unfinished copy; active or unknown batches must block browser unload.',
);
requirePattern(
  `${app}\n${appPanelBody}\n${tableImportPanel}\n${batchImportFlow}`,
  /onApplyRoute[\s\S]*?!canSwitchPanel\(\)\) return false;[\s\S]*?function canSwitchPanel\(\)[\s\S]*?panel !== 'tableImport' \|\| !tableImportExitBlocked\) return true;[\s\S]*?return false;[\s\S]*?function openPanel[\s\S]*?if \(!canSwitchPanel\(\)\) return;[\s\S]*?function closePanel\(\)[\s\S]*?if \(!canSwitchPanel\(\)\) return;[\s\S]*?closeOnEsc=\{!tableImportExitBlocked\}[\s\S]*?onImportExitBlockedChange[\s\S]*?onExitBlockedChange[\s\S]*?onActivityChange[\s\S]*?task\.exitBlocked/,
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
  /useWorkspaceQueryResult\(payload, request, 'table-query', queryTable, 'tableQuery', '后端查询失败', dataRevision\)[\s\S]*?const queryRequest = useOperationRequest\(kind\)/,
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
  /localCancelOnly = false[\s\S]*?const latest = useLatestRequest\(localCancelOnly\)[\s\S]*?const \{ operationKey, userWorkspaceKey, workspaceKey \} = lease;[\s\S]*?const local = localCancelOnly \|\| !operationKey \|\| !userWorkspaceKey \|\| !workspaceKey;[\s\S]*?receipt = !local\s*\? await cancelOperationAndWait\(operationKey, \{ userWorkspaceKey, workspaceKey \}\)[\s\S]*?'stopped-locally' : 'cancel-accepted'[\s\S]*?fetchOperationReceipt/,
  'operation-request-lifecycle-incomplete',
  'useOperationRequest should compose stale-request guards with server-confirmed cancellation and receipt polling.',
);
forbidPattern(
  [app, appPanelBody, tableImportPanel, formulaManagementPanel, aiAssistantPanel, configPanel, inspector, widgetProperties, relationship, relationshipController, widget, relationshipWidget, tableQueryHook, tableFieldsPanel, systemStatusPanel, metadataActions].join('\n'),
  /useRef<AbortController \| null>|\w+RequestRef\s*=\s*useRef\(0\)|new AbortController\(\)/,
  'manual-request-lifecycle-remains',
  'App.tsx should not reintroduce manual AbortController/request-id lifecycles outside useLatestRequest.',
);

const importJobStatusModule = compileTypeScriptFixture(
  createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript'),
  fs.readFileSync(path.join(projectRoot, 'frontend/src/importJobStatus.ts'), 'utf8'),
)({});

async function assertImportReceiptSettlement(modelSource) {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const loadApi = compileTypeScriptFixture(ts, importApi);
  const loadModel = compileTypeScriptFixture(ts, modelSource);
  const loadDelay = compileTypeScriptFixture(ts, fs.readFileSync(path.join(projectRoot, 'frontend/src/abortableDelay.ts'), 'utf8'));
  const jobKey = 'synthetic receipt/#';
  const scope = { userWorkspaceKey: 'synthetic-user', workspaceKey: 'synthetic-sandbox' };
  const fixture = (status, fields = {}, receiptScope = scope) => ({ job: { jobKey, status, updatedAt: '2026-01-02', ...receiptScope }, ...fields });

  const reviewOptions = { requestScope: scope, signal: new AbortController().signal };
  const planDigest = 'plan/#';
  const review = { jobKey, planDigest, ...scope, rows: [{ rowNumber: 1 }] };
  let reply = review;
  const reviewApi = loadApi({ './importJobStatus': importJobStatusModule, './apiClient': {
    request(url, { signal }, _, options) {
      assert.equal(url, '/api/import-jobs/' + encodeURIComponent(jobKey) + '?mergeReview=' + encodeURIComponent(planDigest));
      assert.equal(signal, reviewOptions.signal);
      assert.deepEqual(options.scope, scope);
      return reply;
    },
    parseJsonResponse: (response) => response,
  } });
  assert.deepEqual(await reviewApi.fetchMergeReview(jobKey, planDigest, reviewOptions), review.rows);
  for (const field of ['jobKey', 'planDigest', 'userWorkspaceKey', 'workspaceKey', 'rows']) {
    reply = { ...review, [field]: 'mismatched' };
    await assert.rejects(reviewApi.fetchMergeReview(jobKey, planDigest, reviewOptions), /差异与当前合并预演不一致/);
  }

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
    const api = loadApi({ './importJobStatus': importJobStatusModule, './apiClient': {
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
      './importJobStatus': importJobStatusModule,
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
    const getPhase = phase;
    resolveGet(fixture(getPhase));
    const receipt = await terminal.result;
    assert.equal(receipt, terminal.observed[0]);
    assert.equal(receipt.importResult, undefined, 'A stripped GET receipt must not inherit the old result');
    assert.deepEqual(terminal.trace, [['get'], ['publish', getPhase]], 'Read the stop-state receipt once before publishing');
  }

  // A detail GET may add the final result or advance a sealed preview, but must
  // never reopen a write, roll a worker back, or substitute a different outcome.
  for (const [previous, late] of [['committing', 'preview-ready'], ['succeeded', 'canceled'], ['failed', 'succeeded']]) {
    const stale = start(fixture(previous), [() => Promise.resolve(fixture(late))]);
    await Promise.all([assert.rejects(stale.result, /任务中心/), previous === 'committing' && stale.tick()]);
    assert.deepEqual(stale.observed.map(({ job }) => job.status), previous === 'committing' ? [previous] : []);
  }
  const lateDetail = start(fixture('preview-ready'), [
    () => Promise.resolve(fixture('preview-ready', {}, { ...scope, updatedAt: '2026-01-01' })),
  ]);
  await assert.rejects(lateDetail.result, /任务中心/);
  assert.deepEqual(lateDetail.observed, []);

  const resumed = start(fixture('preview-ready'), [
    () => Promise.resolve(fixture('committing')),
    () => Promise.resolve(fixture('succeeded')),
  ]);
  await new Promise(setImmediate);
  assert.deepEqual(resumed.trace, [['get'], ['publish', 'committing'], ['wait', 650]]);
  await resumed.tick();
  assert.equal((await resumed.result).job.status, 'succeeded', 'A preview may be committed while hydrating');

  for (const changed of [{ userWorkspaceKey: 'other' }, { workspaceKey: 'other' }, { jobKey: 'other' }, { status: 'unknown' }]) {
    const foreign = start(fixture('preview-ready'), [
      () => Promise.resolve(fixture('planning', {}, { ...scope, ...changed })),
    ]);
    await assert.rejects(foreign.result, /任务中心|原工作区/);
    assert.deepEqual(foreign.observed, [], 'Never display or follow a different task or unknown state');
  }
  const polling = start(fixture('staging'), [
    () => Promise.resolve(fixture('planning')),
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

function createWorkspaceFixture(load, window, origin) {
  // A document pins its scope on startup. Keep the imports used by pending callbacks
  // live while a different synthetic document takes over the visible workspace.
  let page;
  const select = (scope) => {
    window.history = { state: { biScope: [scope.userWorkspaceKey, scope.workspaceKey] } };
    page = load('workspaceClient.ts', {}, { window });
  };
  select(origin);
  const workspace = {
    ...page,
    getActiveWorkspaceKey: () => page.getActiveWorkspaceKey(),
    getActiveUserWorkspaceKey: () => page.getActiveUserWorkspaceKey(),
    getWorkspaceRequestScope: (workspace) => page.getWorkspaceRequestScope(workspace),
    isCurrentWorkspaceRequestScope: (scope) => page.isCurrentWorkspaceRequestScope(scope),
  };
  return { workspace, select };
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
  const receipt = { job: { jobKey: 'job-a', status: 'succeeded', updatedAt: '2026-01-06', ...origin }, importResult: { tableKey: 'table-a', moduleKey: 'module-a', importedRows: 1 } };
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
    const { workspace: workspaceClient, select } = createWorkspaceFixture(load, window, origin);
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
        return { job: { ...receipt.job, status: 'planning' } };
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
    };
    const importJobModel = load('importJobModel.ts', {
      './importJobStatus': { ...importJobStatusModule, importJobStopsPolling: () => true },
      './importApi': importApi, './importOptions': load('importOptions.ts'),
      './abortableDelay': load('abortableDelay.ts', {}, { window }),
    });
    const { usePersistentImportTask } = load('usePersistentImportTask.ts', {
      react, './apiErrors': errors, './importApi': importApi, './importJobModel': importJobModel, './operationApi': { createOperationKey },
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
      ...workspaceClient, importSpec: { action: 'create' }, currentSpecSignature: 'synthetic', preparedImport: false, canDirect: true,
      importSpecSignature: () => 'synthetic', importMode: 'create', targetTableKey: '', uniqueFields: [], conflictRule: 'overwrite',
      missingTarget: false, missingUniqueFields: false, displayedScope, fileDraft: { scope: fileScope }, outcomeUnknown: false,
      importFile: syntheticFile, importTask, replanJob: undefined,
      setRefreshedJob: (key) => notifications.push('refreshed:' + key),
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
          ...workspaceClient, payload, canSwitchPanel: () => true, setImportRetryPreset: (value) => { preset = value; }, openPanel: noop,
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
  {
    let poll;
    let respond;
    let refreshes = 0;
    const window = { setTimeout(fn) { poll = fn; return 1; }, clearTimeout() { poll = null; } };
    const { workspace } = createWorkspaceFixture(load, window, origin);
    const hooks = createHookFixture();
    const model = load('importJobModel.ts', {
      './importJobStatus': importJobStatusModule, './importApi': {}, './importOptions': {}, './abortableDelay': {},
    });
    const { useImportJobPolling, mergeImportProgress } = load('useImportJobPolling.ts', {
      react: hooks.react, './importJobStatus': importJobStatusModule,
      './importApi': { fetchImportJob: () => new Promise((resolve) => { respond = resolve; }) },
      './workspaceClient': workspace, './importJobModel': model,
    }, { window });
    const refresh = async () => { refreshes++; };
    const draw = (row) => hooks.render(() => useImportJobPolling([row], refresh));
    const active = { ...summary, updatedAt: '2026-01-02', status: 'planning', importedRows: 0 };
    const latest = { ...active, status: 'committing', updatedAt: '2026-01-05' };
    draw(active);
    respond({ job: latest });
    await tick();
    assert.equal(draw(active).jobs[0].status, 'committing');
    for (const older of [{ ...latest, updatedAt: '2026-01-04' }, sealed.job]) {
      void poll();
      respond({ job: older });
      await tick();
      const current = draw(active).jobs[0];
      assert.equal(current.updatedAt, latest.updatedAt, 'A second poll cannot replace a newer cached receipt');
      assert.equal(current.status, 'committing', 'A late preview must not stop a commit in progress');
      assert.ok(poll);
      assert.equal(refreshes, 0, 'A stale preview cannot trigger a completion refresh');
      assert.equal(draw(active).delayed, true);
    }
    void poll();
    respond(receipt);
    await tick();
    assert.equal(draw(active).jobs[0].status, 'succeeded');
    assert.equal(refreshes, 1);
    hooks.reset();
    refreshes = 0;
    assert.equal(draw(active).delayed, false);
    respond({ job: { ...sealed.job, workspaceKey: 'other' } });
    await tick();
    assert.equal(draw(active).delayed, true);
    assert.equal(refreshes, 0);
    void poll();
    respond(sealed);
    await tick();
    const preview = draw(active);
    assert.equal(preview.delayed, false);
    assert.equal(preview.jobs[0].status, 'preview-ready');
    assert.equal(refreshes, 1);
    assert.equal(poll, null);
    const committing = { ...active, status: 'committing' };
    assert.equal(draw(committing).jobs[0].status, 'committing', 'A cached preview must not mask an accepted commit');
    respond(receipt);
    await tick();
    const completed = draw(committing).jobs[0];
    assert.equal(completed.status, 'succeeded');
    assert.equal(completed.importedRows, 1, 'An initial zero count must not mask rows reported by the completed job');
    assert.equal(refreshes, 2);
    assert.equal(poll, null);
    assert.equal(mergeImportProgress(completed, sealed), completed);
    assert.equal(mergeImportProgress(active, { job: { ...sealed.job, jobKey: 'other' } }), active);
    assert.equal(mergeImportProgress(active, { job: { ...active, updatedAt: '2026-01-01' } }), active);
    assert.equal(mergeImportProgress(active, { job: { ...sealed.job, userWorkspaceKey: 'other' } }), active);
    for (const status of ['preview-ready', 'canceled', 'unknown', 'planning', 'failed']) {
      assert.notEqual(model.summarizeImportJobs([{ status }]).tone, 'success');
    }
    assert.equal(model.summarizeImportJobs([{ status: 'success' }, completed]).success, 2);
  }
  const jobs = setup();
  for (const status of ['staging', 'planning', 'committing', 'running', 'future-state']) {
    assert.equal(jobs.retryFromTaskCenter({ ...summary, status }, shownJobs), undefined, 'No duplicate import for ' + status);
  }
  for (const status of ['failed', 'succeeded', 'success', 'canceled', 'preview-stale']) {
    assert.equal(jobs.retryFromTaskCenter({ ...summary, status }, shownJobs).resumeSealedPreview, false);
  }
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
    assert.deepEqual(f.notifications, mode === 'refresh-failed' ? ['warning', 'success'] : ['refreshed:job-a', 'success']);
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
  const receipt = {
    copyKey: 'owned', status: 'ready', expectedFiles: 2, copiedFiles: 2,
    expectedBytes: 12, copiedBytes: 12, projectPath: 'synthetic/files',
  };
  let reply;
  const errors = load('apiErrors.ts');
  const response = load('apiResponse.ts', { './apiErrors': errors, './operationStatus': load('operationStatus.ts') });
  const client = load('apiClient.ts', {
    './workspaceClient': { getUserWorkspaceToken: () => '' }, './apiResponse': response, './apiErrors': errors, './tableQueryBatch': {},
  }, { fetch: async () => Response.json({ folderCopy: reply }) });
  const folder = load('importFolderApi.ts', {
    './apiClient': client,
    './importApi': load('importApi.ts', { './apiClient': client, './importJobStatus': importJobStatusModule }),
  });
  const options = { requestScope: origin, operationKey: 'copy-test' };
  for (const invalid of [{ status: 'copying' }, { status: 'canceled' }, { copyKey: 'wrong' }, { copiedFiles: 1 },
    { copiedBytes: 10 }, { expectedBytes: -1, copiedBytes: -1 }, { expectedFiles: 0, copiedFiles: 0 }, { projectPath: '' }, { expectedBytes: undefined, copiedBytes: undefined }]) {
    reply = { ...receipt, ...invalid };
    await assert.rejects(folder.completeImportFolderCopy('owned', options), /文件夹副本封存失败/);
  }
  reply = { ...receipt, copyKey: 'another', status: 'copying' };
  await assert.rejects(folder.copyImportUploadToFolder('owned', {}, options), /导入文件复制失败/);
  await assert.rejects(folder.uploadImportFolderCopyFile('owned', files[0], 'a.csv', options), /文件夹副本文件上传失败/);
  reply = { ...receipt, status: 'copying', copiedFiles: 1, copiedBytes: 6 };
  assert.equal((await folder.uploadImportFolderCopyFile('owned', files[0], 'a.csv', options)).folderCopy.status, 'copying');
  reply = receipt;
  assert.deepEqual((await folder.completeImportFolderCopy('owned', options)).folderCopy, receipt);
  function setup(reserveScope = origin) {
    const storage = new Map();
    const noop = () => undefined;
    const window = {
      localStorage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
      sessionStorage: { getItem: () => null }, setInterval: noop, clearInterval: noop, addEventListener: noop, removeEventListener: noop,
    };
    const { workspace, select } = createWorkspaceFixture(load, window, origin);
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
          return Response.json({ batch: { ...reserveScope, batchKey: 'owned-batch', status: 'reserved' } });
        }
        if (url === '/api/import-folder-copies') return Response.json({ folderCopy: { copyKey: 'owned', status: 'copying' } });
        if (url === '/api/import-uploads') {
          return Response.json({ error: 'synthetic upload failure', committed: false }, { status: uploads++ ? 409 : 500 });
        }
        if (url === '/api/import-batches/owned-batch/cancel') return Response.json({ batch: { ...origin, batchKey: 'owned-batch', status: 'canceled' } });
        if (url === '/api/import-folder-copies/owned/cancel') return Response.json({ folderCopy: { status: 'canceled' } });
        throw new Error('Unexpected fixture request: ' + url);
      },
    });
    const importApi = load('importApi.ts', { './apiClient': apiClient, './importJobStatus': importJobStatusModule });
    const operationApi = { createOperationKey: () => 'owned-batch' };
    const { react, render } = createHookFixture();
    const { useBatchImportTask } = load('useBatchImportTask.ts', {
      react, './apiErrors': errors, './workspaceClient': workspace, './importApi': importApi,
      './batchImportModel': load('batchImportModel.ts'),
      './importFolderApi': load('importFolderApi.ts', { './apiClient': apiClient, './importApi': importApi }),
      './importJobModel': load('importJobModel.ts', {
        './importJobStatus': importJobStatusModule,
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
    const foreign = setup(destination);
    const wrongScope = foreign.read().run();
    foreign.releaseReserve();
    await wrongScope;
    assert.equal(foreign.read().phase, 'outcome-unknown');
    assert.deepEqual(foreign.transport.map(({ url }) => url), ['/api/import-batches'], 'A mismatched reservation cannot start uploads.');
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
      '/api/import-uploads',
      '/api/import-batches/owned-batch/cancel', '/api/import-folder-copies/owned/cancel',
    ]);
    assert.deepEqual(started.transport.map(({ scope }) => scope), Array(6).fill(origin));
    assert.ok(started.transport.every(({ operationKey }) => operationKey.startsWith('owned-batch:')));
    assert.equal(started.transport[2].operationKey, started.transport[3].operationKey);
    assert.equal(started.transport[0].signal, started.transport[2].signal);
    assert.equal(started.transport[4].signal, undefined, 'Cleanup does not use an aborted dispatch signal.');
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
  const scopeIsCurrent = (scope) => workspaceClient.hasSameScope(scope, displayedScope) && workspaceClient.hasSameScope(scope, selectors);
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
    'react-dom': { flushSync: callback => callback() },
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
      scopeIsCurrent: (scope) => workspaceClient.hasSameScope(scope, displayed) && workspaceClient.hasSameScope(scope, selectors),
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
// Read-only members can stop waiting without making a forbidden server mutation.
async function testLocalCancellation() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const read = (name) => fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8');
  const status = compileTypeScriptFixture(ts, read('operationStatus.ts'))({});
  const scope = { workspaceKey: 'main', userWorkspaceKey: 'synthetic' };
  for (const viewer of [true, false]) {
    const calls = [];
    const { react, render } = createHookFixture();
    const modules = {
      react, './apiErrors': {}, './operationStatus': status,
      './operationApi': {
        createOperationKey: () => 'review',
        requestOperationCancel: async () => { calls.push('notify'); },
        cancelOperationAndWait: async () => { calls.push('wait'); return { status: 'canceled' }; },
      },
      './workspaceClient': { getWorkspaceRequestScope: () => scope },
    };
    modules['./useLatestRequest'] = compileTypeScriptFixture(ts, hook)(modules);
    const { useOperationRequest } = compileTypeScriptFixture(ts, operationHook)(modules, {
      window: { setInterval() {}, clearInterval() {}, setTimeout() {}, clearTimeout() {} },
    });
    const current = () => render(() => useOperationRequest('apparel-metrics', { localCancelOnly: viewer }));
    const first = current().begin();
    const receipt = await current().cancel();
    assert.equal(receipt?.status, viewer ? undefined : 'canceled');
    assert.equal(current().status, viewer ? 'stopped-locally' : 'canceled');
    assert.equal(first.controller.signal.aborted, true);
    assert.equal(current().isCurrent(first), false);
    current().begin();
    current().abandon();
    assert.deepEqual(calls, viewer ? [] : ['wait', 'notify']);
  }
}
await testLocalCancellation();

async function testBatchFailureStatus() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  let state, refs, cursor;
  const calls = [];
  function compile(source) {
    const exports = {};
    new Function('require', 'exports', ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    }).outputText)(name => modules[name], exports);
    return exports;
  }
  const batchKey = 'batch-test';
  const scope = { workspaceKey: 'main', userWorkspaceKey: 'synthetic' };
  const preview = jobKey => ({ job: { ...scope, jobKey, status: 'preview-ready', updatedAt: '2026-01-02', planDigest: 'digest', preview: { headers: ['sku'] } } });
  const success = jobKey => ({ job: { ...preview(jobKey).job, status: 'succeeded' },
    importResult: { tableKey: 'orders', tableName: 'orders', importedRows: 1 } });
  const api = {
    reserveFirstImportBatch: async () => {
      calls.push('reserve');
      return { batch: { ...scope, batchKey, status: 'reserved' } };
    },
    uploadImportFile: async file => {
      calls.push('upload');
      return { upload: { uploadToken: file.name } };
    },
    createImportJob: async spec => {
      calls.push(spec.action);
      return preview(spec.action === 'append' ? 'append' : spec.uploadToken);
    },
    commitImportJob: async key => { calls.push('commit'); return success(key); },
    cancelImportJob: async key => { calls.push('cleanup:' + key); return {}; },
    cancelFirstImportBatch: async key => {
      calls.push('cancel');
      return { batch: { ...scope, batchKey: key, status: 'canceled' } };
    },
  };
  const modules = {
    react: {
      useRef: current => refs[cursor++] ??= { current }, useEffect: () => {}, useCallback: f => f,
      useState: initial => [state ??= typeof initial === 'function' ? initial() : initial, change => { state = typeof change === 'function' ? change(state) : change; }],
    },
    './importApi': api,
    './operationApi': { createOperationKey: () => batchKey },
    './workspaceClient': compileTypeScriptFixture(ts, fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceClient.ts'), 'utf8'))(
      {}, { window: { history: { state: { biScope: [scope.userWorkspaceKey, scope.workspaceKey] } } } },
    ),
    './useLatestRequest': { stableMutationFailureOutcome: e => e.committed === false ? 'known-failure' : 'unknown',
      stableMutationErrorMessage: e => e.message },
  };
  modules['./batchImportModel'] = compile(batchImportModel);
  modules['./importJobStatus'] = { ...importJobStatusModule, importJobStopsPolling: () => true };
  modules['./importJobModel'] = compile(importJobModel);
  const { ApiResponseError } = modules['./apiErrors'] = compile(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'));
  const { useBatchImportTask } = compile(batchImportTask);
  const files = [{ name: 'a.csv' }, { name: 'b.csv' }];
  function reset() { state = undefined; refs = []; calls.length = 0; }
  function render(locked = false) {
    cursor = 0;
    const task = useBatchImportTask(scope, locked);
    if (task.requestScope) return task;
    task.replaceFiles(files, scope);
    cursor = 0;
    return useBatchImportTask(scope, locked);
  }
  reset();
  assert.equal(render(true).exitBlocked, true, 'a grouped import must also block unload');
  for (const status of ['failed', 'canceled', 'preview-stale', 'disconnected']) {
    reset();
    api.fetchImportJob = async jobKey => {
      if (status === 'disconnected') throw new Error('response lost');
      return { job: { ...scope, jobKey, status, updatedAt: '2026-01-03' } };
    };
    await render().run();
    const task = render();
    const unknown = status === 'disconnected';
    assert.equal(task.phase, unknown ? 'outcome-unknown' : 'failed', status);
    assert.equal(task.exitBlocked, true, 'closing the panel must not orphan a batch');
    assert.equal(task.canRelease, !unknown);
    if (!unknown) await task.run();
    assert.equal(await task.release(), !unknown);
    assert.deepEqual(calls, ['reserve', 'upload', 'create', ...unknown ? [] : ['cleanup:a.csv', 'cancel']]);
  }
  reset();
  const upload = api.uploadImportFile;
  api.uploadImportFile = async () => { throw new ApiResponseError('empty file', '', null, 400); };
  await render().run();
  assert.equal(render().phase, 'failed');
  assert.equal(await render().release(), true, 'a rejected upload has not written any rows');
  reset();
  api.uploadImportFile = async (_, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('stopped', 'AbortError')));
  });
  const running = render().run();
  await Promise.resolve();
  await render().cancel();
  await running;
  assert.equal(render().phase, 'canceled');
  assert.equal(render().exitBlocked, true);
  const release = api.cancelFirstImportBatch;
  api.cancelFirstImportBatch = async () => { throw new Error('reply lost'); };
  assert.equal(await render().release(), false);
  assert.equal(render().exitBlocked, true);
  api.cancelFirstImportBatch = async () => { throw new ApiResponseError('wrong route', '', null, 404, false); };
  assert.equal(await render().release(), false);
  api.cancelFirstImportBatch = async () => { throw new ApiResponseError('replaced', 'IMPORT_RUNTIME_NOT_FOUND', null, 404, false); };
  assert.equal(await render().release(), true, 'the original reservation was already replaced in another tab');
  api.cancelFirstImportBatch = release;
  api.uploadImportFile = upload;
  reset();
  const notifyCancel = api.cancelImportJob;
  let failCancel, failRead, resumeRead, retrySignal;
  let cancelCalls = 0;
  api.cancelImportJob = async () => {
    cancelCalls++;
    if (cancelCalls === 1) await new Promise((_, reject) => { failCancel = reject; });
  };
  api.fetchImportJob = async () => new Promise((_, reject) => { failRead = reject; });
  const original = render().run();
  await new Promise(setImmediate);
  const stopping = render().cancel();
  await render().cancel();
  failRead(new Error('original poll disconnected'));
  await original;
  assert.equal(render().phase, 'outcome-unknown');
  api.fetchImportJob = async (key, { signal }) => {
    retrySignal = signal;
    await new Promise(resolve => { resumeRead = resolve; });
    return { job: { ...scope, jobKey: key, status: 'canceled', updatedAt: '2026-01-03' } };
  };
  const reconciling = render().run();
  await new Promise(setImmediate);
  failCancel(new Error('old cancel response lost'));
  await stopping;
  assert.equal(retrySignal.aborted, false, 'A stale cancellation must not abort reconciliation of the same job.');
  assert.equal(cancelCalls, 1, 'A second stop click must not submit another cancellation.');
  api.cancelImportJob = notifyCancel;
  api.fetchImportJob = async key => ({ job: { ...scope, jobKey: key, status: 'canceled', updatedAt: '2026-01-03' } });
  resumeRead();
  await reconciling;
  assert.equal(render().phase, 'failed');
  assert.equal(await render().release(), true);
  reset();
  let dropAppend = true;
  api.fetchImportJob = async key => {
    if (key === 'append' && dropAppend) { dropAppend = false; throw new Error('append reply lost'); }
    return key === 'b.csv' || (!calls.includes('commit') && key !== 'append') ? preview(key) : success(key);
  };
  api.completeFirstImportBatch = async key => {
    const retry = calls.includes('complete');
    calls.push('complete');
    if (!retry) throw new Error('completion reply lost');
    return { batch: { ...scope, batchKey: key, status: 'completed' } };
  };
  await render().run();
  assert.equal(render().phase, 'outcome-unknown');
  assert.equal(await render().release(), false);
  await render().run();
  assert.equal(render().completing, true);
  assert.equal(await render().release(), false);
  await render().run();
  assert.equal(render().phase, 'succeeded');
  assert.equal(render().exitBlocked, false);
  assert.equal(render().groups[0].importedRows, 2);
  assert.deepEqual(calls, ['reserve', 'upload', 'create', 'commit', 'upload', 'create', 'append', 'cleanup:b.csv', 'complete', 'complete']);

  reset();
  const signal = new AbortController().signal;
  const uploadKeys = [];
  api.uploadImportFile = async (file, options) => {
    uploadKeys.push(options.operationKey);
    if (uploadKeys.length === 2) throw new Error('upload reply lost');
    return upload(file);
  };
  await render().groupUpload(0, signal);
  await render().groupUpload(0, signal);
  await assert.rejects(render().groupUpload(1, signal), /upload reply lost/);
  await render().run();
  assert.deepEqual(uploadKeys, [batchKey + ':upload:0', batchKey + ':upload:1', batchKey + ':upload:1'],
    'serial fallback reuses confirmed group uploads and replays a lost response with its original key');
  assert.equal(render().groups[0].importedRows, 2);

  const { usePersistentImportTask } = compile(persistentImportTask);
  function single() { cursor = 0; return usePersistentImportTask(); }
  reset();
  api.uploadImportFile = async () => { throw new ApiResponseError('empty file', '', null, 400); };
  await single().direct(files[0], { action: 'create' }, 'create');
  assert.equal(single().phase, 'failed', 'an upload refusal cannot have started a job');
  api.uploadImportFile = upload;
  reset();
  api.fetchImportJob = async key => preview(key);
  api.commitImportJob = async () => { calls.push('expired'); throw Object.assign(new Error('expired'), { committed: false }); };
  await single().preview(files[0], { action: 'create' }, 'create');
  await single().direct(files[0], { action: 'create' }, 'create');
  assert.equal(single().phase, 'failed');
  await single().direct(files[0], { action: 'create' }, 'create');
  assert.deepEqual(calls, ['upload', 'create', 'expired', 'create'], 'a failed plan must never be recommitted');
  reset();
  const createJob = api.createImportJob;
  const requests = [];
  api.createImportJob = async spec => { requests.push([spec.action, spec.execution]); return createJob(spec); };
  const replace = { action: 'replace', tableKey: 'orders' };
  const recheck = () => single().preview(files[0], replace, 'replace');
  const submit = () => single().direct(files[0], replace, 'replace');
  await recheck();
  await submit();
  assert.equal(single().intent, 'commit');
  assert.equal(single().phase, 'failed');
  const retry = new Function('importTask', 'canPreview', 'previewCurrentImportRule', 'submitImport',
    'return ' + tableImportPanel.match(/onRetry=\{([^}]+)\}/)[1]);
  assert.equal(retry(single(), false, recheck, submit), undefined, 'no file left to re-preview');
  await retry(single(), true, recheck, submit)();
  assert.deepEqual(requests, [['replace', 'preview'], ['replace', 'preview']],
    'retry after an expired plan must never issue direct replacement');
  api.createImportJob = createJob;
  for (const failure of [new Error('reply lost'), new ApiResponseError('conflict', '', null, 409)]) {
    reset();
    api.fetchImportJob = async key => preview(key);
    api.commitImportJob = async () => { calls.push('commit'); throw failure; };
    await single().preview(files[0], { action: 'create' }, 'create');
    await single().direct(files[0], { action: 'create' }, 'create');
    assert.equal(single().phase, 'outcome-unknown');
    api.fetchImportJob = async key => success(key);
    await single().direct(files[0], { action: 'create' }, 'create');
    assert.equal(single().phase, 'succeeded');
    assert.deepEqual(calls, ['upload', 'create', 'commit'], 'an uncertain commit must resolve its original job');
  }

  reset();
  const buttons = new Map();
  const jsx = (tag, props) => { if (tag === 'button') buttons.set(props.children, props.onClick); return props; };
  modules['react/jsx-runtime'] = { jsx, jsxs: jsx };
  modules['./Button'] = { __esModule: true, default: 'button' };
  const reservation = { batchKey, revision: 'v1', activeJobs: 1, succeededFiles: 2, createdAt: 'test' };
  let mount, updated = false;
  modules['./apiClient'] = {
    request: async (url, options) => {
      assert.ok(options.signal instanceof AbortSignal);
      calls.push(url);
      return { batch: { ...reservation } };
    },
    parseJsonResponse: value => value,
    postJson: async (url, payload) => {
      calls.push([url, payload]);
      if (!updated) { updated = true; reservation.revision = 'v2'; throw new Error('revision changed'); }
      return { batch: { batchKey, status: 'canceled' } };
    },
  };
  modules['./importApi'] = compile(importApi);
  modules['./useLatestRequest'] = compile(hook);
  modules.react.useEffect = effect => { mount = effect; };
  modules.react.useState = initial => {
    const ref = modules.react.useRef(initial);
    return [ref.current, value => { ref.current = value; }];
  };
  const notice = compile(fs.readFileSync(path.join(projectRoot, 'frontend/src/ImportReservation.tsx'), 'utf8')).default;
  function draw() { cursor = 0; buttons.clear(); return notice(); }
  async function click(label) {
    buttons.get(label)();
    await new Promise(resolve => setImmediate(resolve));
    draw();
  }
  assert.equal(draw(), null);
  mount();
  await new Promise(resolve => setImmediate(resolve));
  draw();
  assert.deepEqual([...buttons.keys()], ['刷新状态']);
  reservation.activeJobs = 0;
  await click('刷新状态');
  await click('释放上次导入预留');
  await click('取消');
  assert.deepEqual(calls, ['/api/import-batches', '/api/import-batches']);
  for (const revision of ['v1', 'v2']) {
    await click('释放上次导入预留');
    await click('确认释放此批次');
    assert.deepEqual(calls.findLast(Array.isArray), ['/api/import-batches/batch-test/cancel', { expectedRevision: revision }]);
    if (revision === 'v1') {
      assert.equal(calls.at(-1), '/api/import-batches');
      assert.equal(calls.filter(Array.isArray).length, 1, 'a failed release must only re-read, never auto-retry');
      assert.equal(buttons.has('确认释放此批次'), false);
    }
  }
  assert.equal(draw(), null);
}
await testBatchFailureStatus();

// Render the import follow-up with local synthetic metadata. Only the UI boundaries are replaced.
function testImportReuse() {
  const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
  const ts = require('typescript');
  const React = require('react');
  const { renderToStaticMarkup } = require('react-dom/server');
  const buttons = new Map();
  const modules = new Map();
  let tableSelector;
  let selectedTable = '';
  function load(name) {
    if (name === 'react') return { ...React, useState: () => [selectedTable, (key) => { selectedTable = key; }] };
    if (name === './importApi') return {};
    if (name === './Button') return { __esModule: true, default: ({ children, onClick }) => {
      buttons.set(React.Children.toArray(children).join(''), onClick);
      return children;
    } };
    if (name.endsWith('/select')) return { __esModule: true, default: (props) => { tableSelector = props; return null; } };
    if (!name.startsWith('.')) return require(name);
    if (modules.has(name)) return modules.get(name);
    const source = path.join(projectRoot, 'frontend/src', name);
    const file = fs.existsSync(source + '.ts') ? source + '.ts' : source + '.tsx';
    const module = { exports: {} };
    modules.set(name, module.exports);
    const js = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    }).outputText;
    new Function('require', 'module', 'exports', js)(load, module, module.exports);
    return module.exports;
  }
  modules.set('./apiClient', { postJson: (url, body, options) => ({ url, body, options }) });
  const { runGroupPreview, submitFileGroups } = load('./groupedImportApi');
  const requestScope = { userWorkspaceKey: 'owner-test', workspaceKey: 'sandbox' };
  const intent = { batchKey: 'grouped-test-001', files: [] };
  const seal = { token: 'test-seal', plan: [] };
  for (const lookup of [false, true]) {
    const operationKey = lookup ? 'lookup' : 'write';
    const { signal } = new AbortController();
    assert.deepEqual(runGroupPreview(intent, operationKey, requestScope, signal), {
      url: '/api/grouped-import/preview', body: { intent }, options: { operationKey, signal, requestScope },
    });
    const { body, options } = submitFileGroups(intent, seal, operationKey, requestScope, lookup, signal);
    assert.deepEqual(body, { intent, ...seal, confirm: !lookup, replayOnly: lookup, requestKey: 'grouped-test-001:commit' });
    assert.deepEqual(options, { operationKey, signal, requestScope, headers: { 'X-BI-Request-Key': body.requestKey } });
  }
  const { ImportUpdateChoices } = load('./ImportUpdateChoices');
  const { default: ImportAnalysis } = load('./ImportAnalysis');
  const { default: ImportMergePreview } = load('./ImportMergePreview');
  const render = (component, props) => {
    buttons.clear();
    return renderToStaticMarkup(React.createElement(component, props));
  };
  const sales = { tableKey: 'sales', moduleKey: 'order-table', name: '订单明细' };
  const returns = { tableKey: 'returns', moduleKey: 'refund-table', name: '售后明细' };
  const tables = [sales, returns];
  const policy = { tableKey: 'sales', uniqueFields: ['订单号', 'SKU'], conflictRule: 'fillEmpty' };
  const job = { ...sales, filename: '订单_2026-12-11.xlsx', action: 'merge', status: 'succeeded',
    createdAt: '2026-12-11T08:00:00', committedAt: '2026-12-11T08:45:00', updatedAt: '2026-12-11T09:00:00' };
  const view = { ...sales, viewKey: 'v', name: '日销售' };
  const relation = { relationKey: 'check', name: '核对退款', leftTableKey: 'other', rightTableKey: 'sales', enabled: true,
    validation: { status: 'validated', validatedAt: '2026-12-11T08:30:00' } };
  const payload = {
    summary: { tableCounts: { sales: 8 } },
    config: {
      navigation: tables, tableImportPolicies: [policy], importJobs: [job], relationships: [relation], tableViews: [view],
      dashboards: ['direct', 'via-view', 'via-relation', 'unrelated'].map((key) => ({ key, name: key })),
      dashboardModules: [
        { dashboardKey: 'direct', sourceKey: 'sales' },
        { dashboardKey: 'via-view', config: { viewKey: 'v' } },
        { dashboardKey: 'via-relation', config: { dataMode: 'relationship', relationship: relation } },
        { dashboardKey: 'unrelated', sourceKey: 'returns' },
      ],
    },
  };
  const calls = [];
  const choices = { payload, tables, filename: '订单_2026-12-12.csv', onChoose: (...args) => calls.push(args) };
  assert.match(render(ImportUpdateChoices, choices), /订单明细.*订单号 \+ SKU.*仅补齐空值/);
  assert.deepEqual(calls, [], 'suggestions cannot select a target or execute an import');
  buttons.get('设置合并')();
  assert.deepEqual(calls.pop(), ['sales', 'merge']);
  assert.equal(render(ImportUpdateChoices, { ...choices, tables: [returns] }), '');
  const scoped = { ...job, requestScope, ...policy };
  const reusable = { ...choices, payload: { ...payload, workspace: { key: requestScope.workspaceKey, userWorkspaceKey: requestScope.userWorkspaceKey },
    tableColumns: { sales: policy.uniqueFields }, config: { ...payload.config, importJobs: [scoped] } } };
  const { updateHistory } = load('./importHistory');
  const history = () => updateHistory(reusable.payload, tables, choices.filename);
  render(ImportUpdateChoices, reusable);
  buttons.get('套用上次覆盖合并规则 · 需重新预演')();
  assert.deepEqual(calls.pop(), ['sales', 'merge', true]);
  for (const patch of [{ committedAt: undefined }, { requestScope: undefined }, { uniqueFields: ['订单号'] },
    { status: 'failed' }, { action: 'create' }, { moduleKey: 'recreated' }, { conflictRule: 'abort' }]) {
    reusable.payload.config.importJobs = [{ ...scoped, ...patch }];
    assert.equal(history().rule, undefined);
  }
  reusable.payload.config.importJobs = [scoped, { ...scoped, action: 'replace' }];
  assert.equal(history().rule, undefined, 'Contradictory receipts at the same time require manual selection');
  const currentRulePreview = { ...policy, quality: { validKeyRows: 10, totalRows: 10 },
    mergePlan: { canEstimate: true, insertedRows: 3, updatedRows: 2, skippedRows: 5, ...policy } };
  const preview = { ...policy, targetTableKey: 'sales', currentRulePreview };
  assert.match(render(ImportMergePreview, preview), /预计新增.*预计补齐.*预计跳过/);
  assert.doesNotMatch(render(ImportMergePreview, { ...preview, uniqueFields: ['SKU'] }), /预计新增/);
  const shopCheck = { collisionRows: 1, remainingDuplicateRows: 2, shopField: '店铺标记',
    suggestedFields: ['店铺标记', ...policy.uniqueFields] };
  const review = { shopCheck, sampleRows: [2, 3] };
  const merge = { ...preview, onSelectKeys: (keys) => calls.push(keys),
    currentRulePreview: { ...currentRulePreview, mergePlan: { ...currentRulePreview.mergePlan, review } },
    job: { ...job, ...policy, status: 'preview-ready', jobKey: 'review', planDigest: 'digest' } };
  assert.match(render(ImportMergePreview, merge), /1 行匹配到其他店铺.*2 行同店重复.*店铺标记 ＋ 订单号 ＋ SKU.*重新预演.*查看记录差异/);
  const blocked = { ...merge, job: { ...merge.job, execution: 'direct' },
    currentRulePreview: { ...currentRulePreview, mergePlan: { ...currentRulePreview.mergePlan, willAbort: true,
      review: { ...review, shopCheck: { ...shopCheck, blocked: true, collisionGroups: 2, affectedFileRows: 4, affectedTargetRows: 1 } } } } };
  assert.match(render(ImportMergePreview, blocked), /目标表「sales」.*订单号 ＋ SKU.*补空.*跨店同号，已暂停合并.*写入 0 行.*2 组键冲突.*文件 4 行、目标表 1 行.*采用组合键.*查看记录差异/);
  assert.doesNotMatch(render(ImportMergePreview, blocked), /执行将取消|覆盖清理/);
  assert.deepEqual(calls, [], 'Recommendations must require a deliberate selection');
  buttons.get('采用组合键')();
  assert.deepEqual(calls.pop(), shopCheck.suggestedFields);
  const platform = render(ImportMergePreview, { ...merge, currentRulePreview: { ...currentRulePreview,
    mergePlan: { ...currentRulePreview.mergePlan, willAbort: true, review: { ...review, shopCheck: {
      ...blocked.currentRulePreview.mergePlan.review.shopCheck, platformOnly: true, shopField: '平台编号',
      identityFields: ['平台编号'], suggestedFields: ['平台编号', ...policy.uniqueFields], fileCollisionGroups: 1,
    } } } } });
  assert.match(platform, /平台编号待核，已暂停合并.*写入 0 行.*平台编号 ＋ 订单号 ＋ SKU/);
  assert.doesNotMatch(platform, /跨店|同店|其他店铺/);
  assert.doesNotMatch(render(ImportMergePreview, { ...merge, uniqueFields: ['SKU'] }), /采用组合键|查看记录差异/);
  const failed = { ...merge, currentRulePreview: null, job: { ...merge.job, status: 'failed',
    error: { details: { code: 'IMPORT_TARGET_KEY_AMBIGUOUS', shopCheck: { ...shopCheck, targetCollisionGroups: 1 } } } } };
  assert.match(render(ImportMergePreview, failed), /目标表有 1 组键跨店重复.*采用组合键.*重新预演/);
  assert.doesNotMatch(render(ImportMergePreview, { ...failed, targetTableKey: 'returns' }), /采用组合键/);
  assert.doesNotMatch(render(ImportMergePreview, { ...failed, conflictRule: 'overwrite' }), /采用组合键/);
  const { MergeSampleRows } = load('./ImportMergeReview');
  assert.match(render(MergeSampleRows, { rows: [
    { rowNumber: 1, action: 'overwrite', keys: [{ field: '订单号', value: '001' }],
      changes: [{ field: '金额', before: '120', after: '140' }], moreChanges: 2 },
    { rowNumber: 2, action: 'insert', keys: [], changes: [{ field: '备注', before: null, after: '<b>蓝</b>' }] },
  ] }), /覆盖.*订单号 001.*金额.*120.*→.*140.*另有 2 个字段变化.*新增.*无记录.*&lt;b&gt;蓝/);
  const navigation = Object.fromEntries(['openImportReview', 'selectView', 'selectDashboard', 'createPivotViewFromSource', 'openImportFollowUpTable',
    'openImportFollowUpRelationships'].map((key) => [key, (...args) => calls.push([key, ...args])]));
  const props = { payload, tables, navigation, onClose: () => calls.push('closed') };
  const html = render(ImportAnalysis, props);
  assert.match(html, /核对退款/);
  assert.match(html, /日销售.*direct.*via-view.*via-relation/);
  assert.doesNotMatch(html, /unrelated/);
  buttons.get('进入日常复盘')();
  assert.deepEqual(calls.splice(0), ['closed', ['openImportReview', ['sales', 'returns']]]);
  buttons.get('打开视图 · 日销售')();
  buttons.get('打开看板 · via-view')();
  assert.deepEqual(calls.splice(0), ['closed', ['selectView', view], 'closed', ['selectDashboard', 'via-view']]);
  assert.deepEqual(tableSelector.optionList.map(({ value }) => value), ['sales', 'returns']);
  tableSelector.onChange('returns');
  assert.doesNotMatch(render(ImportAnalysis, props), /日销售|核对退款/);
  buttons.get('新建透视视图')();
  buttons.get('检查字段')();
  buttons.get('查看关联')();
  assert.deepEqual(calls.splice(0), [
    'closed', ['createPivotViewFromSource', returns], 'closed', ['openImportFollowUpTable', returns, 'tableFields'],
    'closed', ['openImportFollowUpRelationships', returns],
  ]);
  assert.doesNotMatch(render(ImportAnalysis, { ...props, readOnly: true }), /新建透视视图|检查字段/);
  assert.equal(render(ImportAnalysis, { ...props, tables: [] }), '');
  relation.validation.validatedAt = '2026-12-11T08:50:00';
  job.result = { relationshipValidationReceipts: [{ relationKey: 'check', status: 'validated' }] };
  assert.doesNotMatch(render(ImportAnalysis, { ...props, tables: [sales] }), /核对退款/, 'a validated import receipt clears the pending check');
  delete job.committedAt;
  job.createdAt = '2026-12-11T08:55:00';
  assert.doesNotMatch(render(ImportAnalysis, { ...props, tables: [sales] }), /核对退款/, 'a matching validation receipt prevents a false alarm on legacy timing');
  job.createdAt = '2026-12-11T08:00:00';
  job.result = {};
  job.status = 'failed';
  assert.equal(render(ImportUpdateChoices, choices), '');
  const updated = render(ImportAnalysis, { ...props, tables: [sales], result: { beforeRows: 8, afterRows: 11 } });
  assert.doesNotMatch(updated, /核对退款/, 'failed attempts do not change the source');
  assert.match(updated, /净变化 \+3 行/);
}
try { testImportReuse(); } catch (error) {
  findings.push({ rule: 'import-reuse-rendering', detail: error.stack || String(error) });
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
    importAnalysis: 'frontend/src/ImportAnalysis.tsx',
    importUpdateChoices: 'frontend/src/ImportUpdateChoices.tsx',
    importMergePreview: 'frontend/src/ImportMergePreview.tsx',
    importMergeReview: 'frontend/src/ImportMergeReview.tsx',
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
