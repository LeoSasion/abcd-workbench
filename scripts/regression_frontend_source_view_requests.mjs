import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const sourceViewActionsPath = path.join(projectRoot, 'frontend/src/useSourceViewActions.ts');
const metadataActionsPath = path.join(projectRoot, 'frontend/src/useMetadataActions.ts');
const tableFieldsPanelPath = path.join(projectRoot, 'frontend/src/TableFieldsPanel.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const sourceApiPath = path.join(projectRoot, 'frontend/src/sourceApi.ts');
const appText = fs.readFileSync(appPath, 'utf8');
const sourceViewActionsText = fs.readFileSync(sourceViewActionsPath, 'utf8');
const metadataActionsText = fs.readFileSync(metadataActionsPath, 'utf8');
const tableFieldsPanelText = fs.readFileSync(tableFieldsPanelPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const sourceApiText = fs.readFileSync(sourceApiPath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);

for (const functionName of ['updateNavigationModule', 'updateTableFields', 'createTableView', 'updateTableView']) {
  requirePattern(
    sourceApiText,
    new RegExp(`export\\s+(?:async\\s+)?function\\s+${functionName}\\([\\s\\S]*?options:\\s*(?:Scoped)?RequestOptions\\s*=\\s*\\{\\}[\\s\\S]*?postJson\\([\\s\\S]*?options[\\s\\S]*?\\n\\}`),
    `${functionName}-api-missing-abort-signal`,
    `${functionName} should accept an AbortSignal option and pass it to request().`,
  );
}

const tableFieldsPanel = tableFieldsPanelText.slice(tableFieldsPanelText.indexOf('export function TableFieldsPanel('));
const appComponent = appText.slice(
  appText.indexOf('export default function App()'),
  appText.indexOf('  if (loading) {'),
);
const sourceViewRefreshFlowText = `${appComponent}\n${metadataActionsText}`;

requirePattern(
  tableFieldsPanel,
  /const \{ cancel, run \} = useMetadataActionChannel\(setSaving\)/,
  'table-fields-request-channel-missing',
  'TableFieldsPanel should use the shared request channel for field config saves.',
);
requirePattern(
  tableFieldsPanel,
  /const \{ cancel, run \} = useMetadataActionChannel\(setSaving\);[\s\S]*?useEffect\(\(\) => \{\s*cancel\(\);\s*setDraftFields[\s\S]*?\[payload, cancel, tableKey\]/,
  'table-fields-change-cleanup-missing',
  'Changing table payload/key should abort pending field config saves and clear stale busy state.',
);
requirePattern(
  tableFieldsPanel,
  /function saveFields\(\) \{\s*return run\(\s*getPayloadRequestScope\(payload\),\s*\(options\) => updateTableFields\(tableKey,[\s\S]*?\}\)\), options\),\s*\(data\) => \{\s*onSaved\(data\);[\s\S]*?'保存字段配置失败',\s*setSaving,/,
  'table-fields-save-missing-stale-guard',
  'Saving field config should use AbortSignal and ignore stale success/error/finally work.',
);

requirePattern(appComponent, /cancelSourceViewActions[\s\S]*?useSourceViewActions\(\{/, 'source-view-hook-not-mounted', 'App should delegate source/view writes to the owned hook.');
requirePattern(sourceViewRefreshFlowText, /useMetadataActions\([\s\S]*?cancelSourceViewActions[\s\S]*?const beginDashboardDataRequest = useCallback\([\s\S]*?cancelSourceViewActions\(\)/, 'source-view-refresh-cancel-missing', 'Dashboard reloads should cancel source/view writes through useMetadataActions.');
requirePattern(sourceViewActionsText, /cancel: cancelSourceViewActions,[\s\S]*?run: runSourceViewAction,[\s\S]*?\} = useMetadataActionChannel\(resetBusyStates\)/, 'source-view-request-channel-missing', 'The source/view action hook should own a latest-request channel.');
requirePattern(sourceViewActionsText, /resetBusyStates[\s\S]*?setViewDialogBusy\(false\)[\s\S]*?setViewDeleteBusy\(false\)[\s\S]*?setSourceRenameBusy\(false\)[\s\S]*?setSourceDeleteBusy\(false\)/, 'source-view-busy-reset-missing', 'Source/view request cancellation should reset every owned busy state.');
requirePattern(sourceViewActionsText, /async function saveViewConfig[\s\S]*?runSourceViewAction\(\s*requestScope,\s*\(options\) => updateTableView\(view, \{ action: 'update', config \}, options\)[\s\S]*?setPayload\(nextPayload\)[\s\S]*?true,/, 'save-view-config-missing-stale-guard', 'Saving a view config should use the shared source/view lifecycle and preserve error propagation.');
requirePattern(sourceViewActionsText, /async function submitViewDialog[\s\S]*?runSourceViewAction\(\s*viewDialog\.requestScope,\s*\(options\) => updateTableView\(view, \{ action: 'update', name, tagName \}, options\)[\s\S]*?runSourceViewAction\(\s*viewDialog\.requestScope,\s*\(options\) => createTableView\(\{[\s\S]*?\}, options\)/, 'submit-view-dialog-missing-stale-guard', 'Creating, duplicating, or renaming views should use the shared source/view lifecycle.');
requirePattern(sourceViewActionsText, /async function confirmDeleteView[\s\S]*?runSourceViewAction\(\s*viewDeleteDialog\.requestScope,\s*\(options\) => updateTableView\(view, \{ action: 'delete' \}, options\)[\s\S]*?setViewDeleteDialog\(null\)/, 'delete-view-missing-stale-guard', 'Deleting a view should use the shared source/view lifecycle.');
requirePattern(sourceViewActionsText, /async function submitSourceRename[\s\S]*?runSourceViewAction\(\s*sourceRenameDialog\.requestScope,\s*\(options\) => updateNavigationModule\(module\.moduleKey, \{ action: 'update', name: nextName \}, options\)/, 'rename-source-missing-stale-guard', 'Renaming a source should use the shared source/view lifecycle.');
requirePattern(sourceViewActionsText, /async function confirmDeleteSource[\s\S]*?const scope = sourceDeleteDialog\?\.requestScope;[\s\S]*?runSourceViewAction\(\s*scope,\s*\(options\) => updateNavigationModule\(\s*module\.moduleKey,\s*\{ action: 'delete' \},\s*options,[\s\S]*?setSourceDeleteDialog\(null\)[\s\S]*?'source-delete',[\s\S]*?`module:\$\{module\.moduleKey\}`/, 'delete-source-missing-stale-guard', 'Deleting a source should use a stable operation key through the shared source/view lifecycle.');
requirePattern(sourceViewActionsText, /nextPayload\.recoverySnapshot\?\.status === 'ready'[\s\S]*?已创建恢复点/, 'delete-source-unverified-recovery-toast', 'Source deletion may report a recovery point only when its receipt is ready.');

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    sourceApi: 'frontend/src/sourceApi.ts',
    app: 'frontend/src/App.tsx',
    sourceViewActions: 'frontend/src/useSourceViewActions.ts',
    metadataActions: 'frontend/src/useMetadataActions.ts',
    appPanelBody: 'frontend/src/AppPanelBody.tsx',
    tableFieldsPanel: 'frontend/src/TableFieldsPanel.tsx',
  },
  signalApiFunctions: ['updateNavigationModule', 'updateTableFields', 'createTableView', 'updateTableView'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
