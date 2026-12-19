import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const appPanelBodyPath = path.join(projectRoot, 'frontend/src/AppPanelBody.tsx');
const appTopbarPath = path.join(projectRoot, 'frontend/src/AppTopbar.tsx');
const settingsPanelPath = path.join(projectRoot, 'frontend/src/SettingsPanel.tsx');
const assetPanelPath = path.join(projectRoot, 'frontend/src/AssetPanel.tsx');
const talentPanelPath = path.join(projectRoot, 'frontend/src/TalentManagementPanel.tsx');
const talentImportApiPath = path.join(projectRoot, 'frontend/src/talentImportApi.ts');
const talentImportDialogPath = path.join(projectRoot, 'frontend/src/TalentImportDialog.tsx');
const talentCleanupDialogPath = path.join(projectRoot, 'frontend/src/TalentSourceCleanupDialog.tsx');
const talentRelationshipPath = path.join(projectRoot, 'frontend/src/TalentRelationshipSection.tsx');
const relationshipWorkspacePath = path.join(projectRoot, 'frontend/src/RelationshipWorkspace.tsx');
const talentTablePath = path.join(projectRoot, 'frontend/src/TalentMapTable.tsx');
const talentConflictDialogPath = path.join(projectRoot, 'frontend/src/TalentSyncConflictDialog.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const serverPath = path.join(projectRoot, 'dashboard_server.py');
const douyinBridgePath = path.join(projectRoot, 'scripts/douyin_auth_bridge.mjs');
const exportPath = path.join(projectRoot, 'export_dashboard_data.py');
const appText = fs.readFileSync(appPath, 'utf8');
const appPanelBodyText = fs.readFileSync(appPanelBodyPath, 'utf8');
const appTopbarText = fs.readFileSync(appTopbarPath, 'utf8');
const settingsPanelText = fs.readFileSync(settingsPanelPath, 'utf8');
const assetPanelText = fs.readFileSync(assetPanelPath, 'utf8');
const talentPanelText = fs.readFileSync(talentPanelPath, 'utf8');
const talentImportApiText = fs.readFileSync(talentImportApiPath, 'utf8');
const talentImportDialogText = fs.readFileSync(talentImportDialogPath, 'utf8');
const talentCleanupDialogText = fs.readFileSync(talentCleanupDialogPath, 'utf8');
const talentRelationshipText = fs.readFileSync(talentRelationshipPath, 'utf8');
const relationshipWorkspaceText = fs.readFileSync(relationshipWorkspacePath, 'utf8');
const talentTableText = fs.readFileSync(talentTablePath, 'utf8');
const talentConflictDialogText = fs.readFileSync(talentConflictDialogPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const serverText = fs.readFileSync(serverPath, 'utf8');
const talentSyncServiceText = fs.readFileSync(path.join(projectRoot, 'talent_sync_service.py'), 'utf8');
const bridgeClientText = fs.readFileSync(path.join(projectRoot, 'douyin_bridge.py'), 'utf8');
const douyinBridgeText = fs.readFileSync(douyinBridgePath, 'utf8');
const exportText = fs.readFileSync(exportPath, 'utf8');

const findings = [];

function addFinding(rule, detail) {
  findings.push({ rule, detail });
}
const requirePattern = createPatternRequirement(findings);

function functionSection(text, functionName) {
  const start = text.search(new RegExp(`export (?:async )?function ${functionName}\\(`));
  if (start < 0) return '';
  return text.slice(start).split('\nexport ', 1)[0];
}

function pythonMethodSection(text, methodName) {
  const start = text.indexOf(`    def ${methodName}(`);
  if (start < 0) return '';
  const next = text.indexOf('\n    def ', start + 1);
  return text.slice(start, next < 0 ? undefined : next);
}

const scopedTalentWrites = new Set(['saveTalentMap', 'syncTableTalentMap', 'resolveTalentSyncConflicts']);
const signalApiFunctions = [
  'fetchTalentMap',
  'saveTalentMap',
  'syncDouyinTalentMap',
  'syncTableTalentMap',
  'resolveTalentSyncConflicts',
  'fetchDouyinAuth',
  'saveDouyinAuth',
  'clearDouyinAuth',
  'startDouyinQrAuth',
  'submitDouyinPhoneAuth',
  'submitDouyinSmsAuth',
  'startDouyinRiskSmsAuth',
  'resendDouyinRiskSmsAuth',
  'showDouyinQrAuth',
  'toggleDouyinBrowserAuth',
  'fetchDouyinQrStatus',
  'finalizeDouyinAuth',
  'stopDouyinQrAuth',
];

for (const functionName of signalApiFunctions) {
  const section = functionSection(apiText, functionName);
  if (!section) {
    addFinding(`${functionName}-missing`, `${functionName} should be exported from frontend/src/api.ts.`);
    continue;
  }
  requirePattern(
    section,
    scopedTalentWrites.has(functionName) ? /options:\s*ScopedTalentWriteOptions,/
      : /options:\s*(?:\{\s*signal\?:\s*AbortSignal\s*\}|RequestOptions|Pick<ScopedRequestOptions,\s*['"]signal['"]\s*\|\s*['"]requestScope['"]>)\s*=\s*\{\}/,
    `${functionName}-missing-signal-options`,
    `${functionName} should accept an optional AbortSignal.`,
  );
  requirePattern(
    section,
    /signal:\s*options\.signal/,
    `${functionName}-missing-request-signal`,
    `${functionName} should pass options.signal to request().`,
  );
}

const panelBodySection = `${talentPanelText}\n${talentRelationshipText}`;

requirePattern(
  appPanelBodyText,
  /import\('\.\/TalentManagementPanel'\)[\s\S]*?if \(kind === 'talent'\)[\s\S]*?talentPluginEnabled === false[\s\S]*?referenceSources[\s\S]*?source\) => source\.exists[\s\S]*?return null;[\s\S]*?<LazyTalentManagementPanel[\s\S]*?key=\{scopeKey\}[\s\S]*?onRefreshDashboardData=\{onRefreshDashboardData\}/,
  'talent-panel-boundary-missing',
  'PanelBody should load the talent plugin as its own chunk when enabled, while preserving access to an existing protected reference table.',
);
if (/onSaveRelationship|TalentRelationshipSection|relationOpen|>添加关联</.test(talentPanelText)) {
  addFinding('talent-panel-still-owns-relationship-modeling', 'TalentManagementPanel must only maintain and synchronize mapping values; relationship creation belongs to RelationshipWorkspace.');
}
requirePattern(
  relationshipWorkspaceText,
  /import \{ TalentRelationshipSection \} from '\.\/TalentRelationshipSection';[\s\S]*?<TalentRelationshipSection[\s\S]*?onDeleteRelationship=\{onDelete\}[\s\S]*?onSaveRelationship=\{onSave\}/,
  'talent-relationship-workspace-owner-missing',
  'RelationshipWorkspace should own creation, editing, deletion, and saving of talent relationships.',
);
requirePattern(
  relationshipWorkspaceText,
  /relationshipRecommendations: \(payload\.config\.relationshipRecommendations \?\? \[\]\)\.filter[\s\S]*?recommendation\.leftTableKey !== '达人映射' && recommendation\.rightTableKey !== '达人映射'/,
  'talent-recommendation-generic-model-isolation-missing',
  'Talent reference recommendations must stay out of the generic candidate flow even though saved talent edges remain visible.',
);
requirePattern(
  appTopbarText,
  /talentPluginEnabled[\s\S]*?(?:达人ID管理[\s\S]*?onOpenPanel\('talent'\)|onOpenPanel\('talent'\)[\s\S]*?达人ID管理)/,
  'talent-entry-setting-gate-missing',
  'The talent plugin entry should be hidden when the global plugin setting is disabled.',
);
requirePattern(
  settingsPanelText,
  /key: 'talentPluginEnabled'[\s\S]*?globalOnly: true/,
  'talent-global-setting-missing',
  'Talent plugin loading must be controlled only from global settings.',
);
if (/talentMap|TALENT_MAP_TABLE|达人映射/.test(exportText)) {
  addFinding('talent-base-payload-leak', 'The base dashboard payload must not load talent plugin data before the plugin is opened.');
}

requirePattern(
  assetPanelText,
  /filteredReferenceSources\.map[\s\S]*?system-reference-asset[\s\S]*?openPanel\('talent'\)[\s\S]*?system-reference-badge[\s\S]*?系统引用表 · 受保护/,
  'talent-reference-source-asset-missing',
  'The data-source list should expose the talent map as a protected system reference with a lock label and route it to talent management.',
);
const referenceAssetStart = assetPanelText.indexOf('{filteredReferenceSources.map');
const referenceAssetEnd = referenceAssetStart < 0 ? -1 : assetPanelText.indexOf('))}', referenceAssetStart);
const referenceAssetSection = referenceAssetStart < 0
  ? ''
  : assetPanelText.slice(referenceAssetStart, referenceAssetEnd < 0 ? referenceAssetStart + 1800 : referenceAssetEnd + 3);
if (/onRenameSource|onDeleteSource|IconDeleteStroked|IconEdit/.test(referenceAssetSection)) {
  addFinding('talent-reference-source-destructive-actions-visible', 'A protected system reference must not expose ordinary rename or delete actions in the source list.');
}

requirePattern(
  talentImportApiText,
  /function uploadForm\([\s\S]*?new FormData\(\)[\s\S]*?form\.append\(['"]file['"],\s*file\)[\s\S]*?form\.append\(['"]fieldMapping['"],\s*JSON\.stringify\(fieldMapping\)\)[\s\S]*?Object\.entries\(extra\)/,
  'talent-import-multipart-builder-missing',
  'Talent imports should rebuild a multipart body containing the selected file, field mapping, and request-specific fields.',
);
requirePattern(
  talentImportApiText,
  /async function postTalentImport[\s\S]*?headers\.set\(['"]X-BI-Operation-Key['"],\s*options\.operationKey\)[\s\S]*?method:\s*['"]POST['"][\s\S]*?body:\s*uploadForm\(file,\s*fieldMapping[\s\S]*?signal:\s*options\.signal[\s\S]*?scope:\s*options\.requestScope/,
  'talent-import-scoped-multipart-contract-missing',
  'The shared multipart transport must forward the operation key, cancellation signal and explicit request scope.',
);
for (const [functionName, endpoint] of [
  ['previewTalentImport', '/api/talent-map/import-preview'],
  ['executeTalentImport', '/api/talent-map/import'],
]) {
  const start = talentImportApiText.indexOf(`export function ${functionName}`);
  const section = start === -1 ? '' : talentImportApiText.slice(start).split('\nexport ', 1)[0];
  requirePattern(
    section,
    new RegExp(`postTalentImport\\(['"]${endpoint}['"],\\s*file,\\s*fieldMapping,\\s*options`),
    `${functionName}-endpoint-missing`,
    `${functionName} should pass its file, mapping and request options through the shared multipart transport for ${endpoint}.`,
  );
}
requirePattern(
  talentImportDialogText,
  /requestScope\s*=\s*getPayloadRequestScope\(payload\)[\s\S]*?request\.run\(requestScope,\s*\(options\)\s*=>\s*previewTalentImport\([^)]*options\)[\s\S]*?request\.run\(requestScope,\s*\(options\)\s*=>\s*executeTalentImport\([^)]*options\)/,
  'talent-import-displayed-scope-missing',
  'Both multipart actions must use the displayed payload scope and forward scoped channel options.',
);
requirePattern(
  talentImportApiText,
  /export (?:async )?function cleanupTalentSource[\s\S]*?postJson\(['"]\/api\/talent-map\/cleanup-source['"][\s\S]*?moduleKey:\s*candidate\.moduleKey[\s\S]*?planDigest:\s*candidate\.planDigest[\s\S]*?options/,
  'talent-source-cleanup-api-missing',
  'Source cleanup must use its dedicated digest-guarded API instead of ordinary navigation deletion.',
);
if (/updateNavigationModule\([\s\S]*?action:\s*['"]delete['"]/.test(talentPanelText)) {
  addFinding('talent-cleanup-uses-generic-source-delete', 'Talent source cleanup must not bypass its dedicated server-side blocker and plan-digest contract.');
}
requirePattern(
  `${talentPanelText}\n${talentImportDialogText}`,
  /导入达人映射[\s\S]*?(?:从 )?Excel ?\/ ?CSV 导入|(?:从 )?Excel ?\/ ?CSV 导入[\s\S]*?导入达人映射/,
  'talent-import-entry-copy-missing',
  'Talent management should expose a direct Excel/CSV import flow.',
);
requirePattern(
  talentImportDialogText,
  /默认保留已有值并补齐空值[\s\S]*?显式选择[^<]*覆盖[\s\S]*?sourceRows[\s\S]*?newTalentIds[\s\S]*?fillEmptyValues[\s\S]*?conflicts[\s\S]*?fileDuplicateRows[\s\S]*?invalidRows/,
  'talent-import-preview-summary-incomplete',
  'The import preview should state the safe default and show source, invalid, new, fill-empty, conflict, and duplicate counts.',
);
requirePattern(
  talentImportDialogText,
  /useState<Decision>\(['"]keep['"]\)[\s\S]*?previewTalentImport\([\s\S]*?executeTalentImport\(file,\s*preview\.previewToken,\s*mapping,\s*decision[\s\S]*?\[['"]keep['"][\s\S]*?['"]overwrite['"]/,
  'talent-import-preview-token-flow-missing',
  'Import execution should replay the selected file through a scoped preview token and an explicit keep/overwrite decision.',
);
requirePattern(
  talentCleanupDialogText,
  /同步已完成，建议删除来源表[\s\S]*?candidate\.blockers[\s\S]*?<Button[\s\S]*?disabled=\{Boolean\(busyKey\) \|\| !allowed\}[\s\S]*?确认删除来源表/,
  'talent-source-cleanup-dialog-missing',
  'A completed sync should offer digest-guarded cleanup and disable confirmation while real blockers remain.',
);
requirePattern(
  talentCleanupDialogText,
  /beginMutation\([\s\S]*?'talent-source-cleanup'[\s\S]*?candidate\.moduleKey[\s\S]*?candidate\.planDigest[\s\S]*?operationKey:\s*lease\.operationKey[\s\S]*?recoverySnapshot\?\.status === 'ready'[\s\S]*?finishMutation\(lease, outcome\)/,
  'talent-source-cleanup-stable-recovery-contract-missing',
  'Talent source cleanup must reuse its intent-bound operation key after an unknown outcome and report only a ready recovery point.',
);
requirePattern(
  serverText,
  /cleanup_talent_source[\s\S]*?snapshot_request_key = derived_snapshot_request_key\(request_key, "before-talent-source-cleanup"\)[\s\S]*?recovery_snapshot_key=[\s\S]*?find_ready_workspace_snapshot_for_request\([\s\S]*?cleanup_receipt[\s\S]*?recoverySnapshotKey[\s\S]*?recoverySnapshotDigest[\s\S]*?result\["recoverySnapshot"\]/,
  'talent-source-cleanup-replay-receipt-missing',
  'Talent source cleanup must recover the same automatic snapshot receipt on an idempotent replay.',
);
requirePattern(
  `${talentPanelText}\n${talentCleanupDialogText}`,
  /finishTalentSync[\s\S]*?setCleanupCandidates\(\[\]\)[\s\S]*?setPendingTalentConflicts[\s\S]*?setCleanupCandidates\(response\.sourceCleanupCandidates \?\? \[\]\)[\s\S]*?resolveTalentConflicts[\s\S]*?setCleanupCandidates\(response\.sourceCleanupCandidates \?\? \[\]\)[\s\S]*?TalentSourceCleanupDialog[\s\S]*?cleanupTalentSource/,
  'talent-cleanup-state-machine-missing',
  'Cleanup candidates should remain subordinate to conflict resolution and execute only through the dedicated cleanup action.',
);

requirePattern(
  panelBodySection,
  /const \{ run: loadTalentMap, cancel: cancelTalentMap \} = useMetadataActionChannel\(setTalentLoading\)[\s\S]*?const talentActionRequest = useLatestRequest\(\)[\s\S]*?const douyinStatusRequest = useLatestRequest\(\)/,
  'talent-request-channels-missing',
  'TalentManagementPanel should use shared request channels for talent/Douyin requests.',
);
requirePattern(
  panelBodySection,
  /function beginTalentActionRequest\(action: TalentAction \| null = null\)[\s\S]*?setActiveTalentAction\(action\)[\s\S]*?setDouyinAuthBusy\(false\)[\s\S]*?return talentActionRequest\.begin\(\)/,
  'talent-begin-request-missing-abort-reset',
  'Talent actions should abort the previous action and clear stale busy states before starting a new request.',
);
requirePattern(
  panelBodySection,
  /async function runDouyinBridgeAction\([\s\S]*?talentActionRequest\.isCurrent\(lease\)[\s\S]*?talentActionRequest\.finish\(lease\)/,
  'talent-current-request-guard-missing',
  'Talent actions should verify request id, controller identity, and abort state before writing UI state.',
);
requirePattern(
  panelBodySection,
  /const requestScope = getPayloadRequestScope\(payload\)[\s\S]*?loadTalentMap\(requestScope,\s*fetchTalentMap,[\s\S]*?return cancelTalentMap;[\s\S]*?userWorkspaceKey, workspaceKey/,
  'talent-lazy-data-request-missing',
  'Opening the talent plugin should read its map in the displayed sandbox and abort the read on scope change or close.',
);
requirePattern(
  functionSection(apiText, 'fetchTalentMap'),
  /request\('\/api\/talent-map',\s*\{ signal: options\.signal \},\s*undefined,\s*\{ scope: options\.requestScope \}\)/,
  'talent-map-missing-request-scope',
  'The talent map read must carry both scoped options and its AbortSignal to the HTTP request.',
);
requirePattern(
  panelBodySection,
  /function publishTalentRows\(rows: TalentRow\[\]\) \{\s*replaceTalentRows\(rows\);\s*cancelTalentMap\(\);[\s\S]*?onRefreshDashboardData\(\)[\s\S]*?function acceptTalentMapReceipt[\s\S]*?publishTalentRows\(response\.talentMap \?\? \[\]\)[\s\S]*?onImported=\{acceptTalentMapReceipt\}[\s\S]*?onCleaned=\{acceptTalentMapReceipt\}/,
  'talent-write-receipt-does-not-supersede-initial-read',
  'A saved talent-map receipt must retire a pending initial read before refreshing the dashboard.',
);
requirePattern(
  talentRelationshipText,
  /const saved = await onSaveRelationship\(current \? \{[\s\S]*?: \{[\s\S]*?leftTableKey: selectedTable\.tableKey[\s\S]*?rightTableKey: '达人映射'[\s\S]*?fieldMappings: \[\{ leftField: field, rightField: '达人ID' \}\][\s\S]*?joinType: 'lookup'/,
  'talent-manual-relationship-builder-missing',
  'Relationship modeling should save the selected source table and identifier through the shared lookup relationship protocol.',
);
requirePattern(
  talentRelationshipText,
  /current \? \{[\s\S]*?relationKey: current\.relationKey[\s\S]*?fieldMappings: nextMappings[\s\S]*?relationFilters: current\.relationFilters[\s\S]*?preAggregation: mappingChanged \? null : current\.preAggregation[\s\S]*?validation: mappingChanged \? \{ status: 'draft' \} : current\.validation[\s\S]*?talentSync[\s\S]*?joinType: current\.joinType[\s\S]*?enabled: current\.enabled/,
  'talent-relationship-update-drops-existing-scope',
  'Updating a talent relationship should preserve compatible scope while invalidating stale validation when the identifier mapping changes.',
);
requirePattern(
  talentRelationshipText,
  /editingRelationKey[\s\S]*?relationships\.find\(\(relationship\) => relationship\.relationKey === editingRelationKey\)[\s\S]*?disabled=\{Boolean\(current\)\}[\s\S]*?onRequestOpen\(relationship\.relationKey\)/,
  'talent-relationship-exact-edit-missing',
  'Editing must target the selected relationKey exactly and keep its source endpoint locked.',
);
requirePattern(
  talentRelationshipText,
  /\{open && relationships\.length > 0 && \(/,
  'talent-relationship-list-visible-outside-management',
  'Saved talent relationships should stay out of the default modeling workspace and appear only while talent relationship management is open.',
);
if (/relationships\.slice\(/.test(talentRelationshipText)) {
  addFinding('talent-relationship-list-truncated', 'Every saved talent relationship must remain editable or deletable.');
}
requirePattern(
  talentRelationshipText,
  /const saved = await onSaveRelationship\([\s\S]*?if \(saved\) onClose\(\);/,
  'talent-relationship-editor-closes-on-save-error',
  'The talent relationship editor should close only after the save handler confirms success.',
);
requirePattern(
  talentRelationshipText,
  /aria-label="配置达人ID关联"[\s\S]*?>数据表<[\s\S]*?>达人ID字段<[\s\S]*?>达人昵称字段（可选）<[\s\S]*?>视频账号字段（可选）<[\s\S]*?达人映射\.达人ID/,
  'talent-manual-relationship-ui-missing',
  'Relationship modeling should expose the source table, identifier, optional enrichment fields, and fixed reference target before saving.',
);
requirePattern(
  panelBodySection,
  /const talentMutationBlocked = talentActionBusy \|\| changedCount > 0 \|\| Boolean\(pendingTalentConflicts\)[\s\S]*?disabled=\{!talentRelationships\.length \|\| talentMutationBlocked\}[\s\S]*?>从关联表同步</,
  'talent-relation-driven-sync-missing',
  'Talent ID synchronization should require an explicit saved relationship.',
);
requirePattern(
  talentPanelText,
  /changedCount > 0[\s\S]*?关联表同步完成：无新增或可补齐数据/,
  'talent-table-sync-noop-feedback-missing',
  'A relationship-table sync with no inserts or enrichments should report an explicit no-op instead of implying data changed.',
);
requirePattern(
  talentRelationshipText,
  /targetField: '视频账号'[\s\S]*?sourceField: videoAccountField[\s\S]*?fieldMappings: \[\{ leftField: field, rightField: '达人ID' \}\]/,
  'talent-video-account-binding-missing',
  'Video accounts should be saved as sync enrichment while the relationship keeps only talent ID as its join key.',
);
requirePattern(
  talentTableText,
  /<th>达人ID<\/th><th>视频账号<\/th><th>抖音昵称<\/th><th>达人昵称<\/th>[\s\S]*?onChange\(talentId, '视频账号', value\)/,
  'talent-video-account-editor-missing',
  'Talent management should expose an editable video-account column.',
);
requirePattern(
  talentPanelText,
  /const talentMapWriteRows[\s\S]*?'达人昵称': row\['达人昵称'\][\s\S]*?'视频账号': row\['视频账号'\][\s\S]*?saveTalentMap\(talentMapWriteRows\(talentDraft\), options\)/,
  'talent-video-account-save-missing',
  'Saving the talent map should persist the video-account field.',
);
requirePattern(
  talentConflictDialogText,
  />保留已有<\/Button>[\s\S]*?>覆盖已有<\/Button>/,
  'talent-conflict-choice-dialog-missing',
  'Sync conflicts should present exactly the keep-existing and overwrite-existing decisions.',
);
const douyinSyncSection = pythonMethodSection(serverText, 'sync_douyin_talent_map');
const douyinSaveSection = talentSyncServiceText.match(/^def persist_douyin_nickname\([\s\S]*?(?=^def |^class )/m)?.[0];
const conflictResolveSection = pythonMethodSection(serverText, 'resolve_talent_sync_conflicts');
if (!douyinSyncSection || !douyinSaveSection || /视频账号/.test(douyinSyncSection + douyinSaveSection)) {
  addFinding('douyin-sync-touches-video-account', 'Douyin RPA synchronization must not read or write the video-account field.');
}
if (!conflictResolveSection || /fetch_douyin_nickname|sync_douyin_talent_map\(/.test(conflictResolveSection + talentSyncServiceText)) {
  addFinding('talent-conflict-resolution-reruns-rpa', 'Conflict resolution must apply the captured values without running Douyin RPA again.');
}
requirePattern(
  bridgeClientText,
  /X-ABCD-Workspace-Scope[\s\S]*?X-ABCD-Bridge-Token[\s\S]*?require_douyin_bridge_scope\(status, scope_key\)[\s\S]*?DOUYIN_BRIDGE_PROFILE": str\(profile_dir\)[\s\S]*?DOUYIN_BRIDGE_WORKSPACE_SCOPE": expected_scope[\s\S]*?DOUYIN_BRIDGE_INSTANCE_TOKEN": douyin_bridge_instance_token\(expected_scope\)/,
  'douyin-bridge-workspace-scope-missing',
  'Douyin bridge requests and browser profiles must be bound to the active user/sandbox workspace pair.',
);
requirePattern(
  serverText,
  /def persist_bridge_cookie_if_authenticated[\s\S]*?require_douyin_bridge_scope\(status, active_douyin_bridge_scope\(\)\)[\s\S]*?with open_connection\(\) as connection/,
  'douyin-cookie-scope-guard-missing',
  'A bridge cookie must be scope-checked before the active workspace database is opened.',
);
requirePattern(
  douyinBridgeText,
  /DOUYIN_BRIDGE_WORKSPACE_SCOPE[\s\S]*?DOUYIN_BRIDGE_INSTANCE_TOKEN[\s\S]*?x-abcd-workspace-scope[\s\S]*?x-abcd-bridge-token[\s\S]*?requestScope !== workspaceScope[\s\S]*?requestToken !== bridgeToken[\s\S]*?url\.pathname === '\/shutdown'/,
  'douyin-bridge-server-scope-guard-missing',
  'The local bridge must reject another workspace before executing browser actions and support scoped shutdown.',
);
if (/isUnscopedStatusProbe|url\.pathname === '\/status'\s*&&\s*!requestScope/.test(douyinBridgeText)) {
  addFinding('douyin-status-allows-unscoped-probe', 'Every bridge endpoint, including status, must require both workspace scope and the instance token.');
}
if (/def fetch_douyin_nickname\([^\n]*cookie/.test(serverText)) {
  addFinding('douyin-fetch-accepts-unused-cookie', 'Douyin nickname sync must use only the workspace-bound browser profile, not accept an ignored database cookie.');
}
requirePattern(
  panelBodySection,
  /if \(!authOpen \|\| !canAuth\) return;[\s\S]*?douyinStatusRequest\.begin\(\)[\s\S]*?fetchDouyinQrStatus\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)[\s\S]*?douyinStatusRequest\.isCurrent\(lease\)[\s\S]*?window\.clearInterval\(timer\)[\s\S]*?douyinStatusRequest\.cancel\(\)/,
  'douyin-status-poll-missing-abort',
  'Owner-only Douyin QR status polling should abort overlapping and closing-panel requests.',
);
requirePattern(
  functionSection(apiText, 'fetchDouyinQrStatus'),
  /request\('\/api\/douyin-auth\/qr-status',\s*\{\s*signal:\s*options\.signal\s*\}\)/,
  'douyin-qr-status-get-must-stay-read-only',
  'QR status polling must remain a pure GET and must not finalize credentials implicitly.',
);
requirePattern(
  functionSection(apiText, 'finalizeDouyinAuth'),
  /request\('\/api\/douyin-auth\/finalize',\s*\{[\s\S]*?method:\s*'POST'[\s\S]*?body:\s*JSON\.stringify\(\{\}\)[\s\S]*?signal:\s*options\.signal/,
  'douyin-finalize-owner-post-contract-missing',
  'Persisting an authenticated Douyin bridge credential must use the explicit owner-only finalize POST.',
);
requirePattern(
  panelBodySection,
  /const canAuth = memberRole === 'owner';[\s\S]*?if \(!authOpen \|\| !canAuth\) return;[\s\S]*?response\.bridge\.authenticated && !response\.bridge\.douyinAuth\?\.enabled[\s\S]*?finalizeDouyinAuth\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)[\s\S]*?douyinStatusRequest\.isCurrent\(lease\)/,
  'douyin-finalize-owner-polling-contract-missing',
  'Only an owner polling an authenticated bridge may invoke the explicit credential finalize action.',
);
const openingMapRead = panelBodySection.match(/useEffect\(\(\) => \{[\s\S]*?return cancelTalentMap;[\s\S]*?\]\);/)?.[0] ?? '';
if (openingMapRead.includes('fetchDouyinAuth')) {
  addFinding('talent-map-load-reads-douyin-credentials', 'The map load must not depend on local Douyin credential status.');
}
requirePattern(
  panelBodySection,
  /async function syncDouyinNicknames[\s\S]*?if \(canAuth\) \{[\s\S]*?fetchDouyinAuth\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)[\s\S]*?setActiveTalentAction\('douyin'\);[\s\S]*?syncDouyinTalentMap\(talentIds/,
  'douyin-editor-execution-owner-status-decoupling-missing',
  'Editor talent synchronization must remain executable without reading owner-only credential state.',
);
requirePattern(
  panelBodySection,
  /const talentActionRequest = useLatestRequest\(\)[\s\S]*?const douyinStatusRequest = useLatestRequest\(\)/,
  'talent-unmount-cleanup-missing',
  'TalentManagementPanel unmount should abort talent actions and Douyin status polling.',
);

requirePattern(
  talentPanelText,
  /async function runTalentWrite[\s\S]*?if \(!requestScope \|\| !isCurrentWorkspaceRequestScope\(requestScope\)\) return;[\s\S]*?canPublish = \(\) => talentActionRequest\.isCurrent\(lease\) && isCurrentWorkspaceRequestScope\(requestScope\)[\s\S]*?send\(\{ signal: lease\.controller\.signal, requestScope \}\)[\s\S]*?if \(canPublish\(\)\) apply\(response\)[\s\S]*?if \(canPublish\(\)\) onError\(error\)[\s\S]*?talentActionRequest\.finish\(lease\)/,
  'talent-write-scope-missing',
  'Talent writes must send, reconcile, and report failures only with the scope from the displayed panel.',
);
for (const [operation, expression] of [
  ['save', /runTalentWrite\('save',[\s\S]*?\(options\) => saveTalentMap\(talentMapWriteRows\(talentDraft\), options\)/],
  ['sync', /runTalentWrite\('table',[\s\S]*?syncTableTalentMap\(talentMapWriteRows\(talentDraft\), options\)/],
  ['resolve', /runTalentWrite\('resolve',[\s\S]*?\(options\) => resolveTalentSyncConflicts\(pendingTalentConflicts\.token, decision, options\)/],
]) {
  requirePattern(talentPanelText, expression, `talent-${operation}-scope-missing`, 'Use the displayed talent-write owner and its signal.');
}
requirePattern(
  talentCleanupDialogText,
  /if \(!candidate\.allowed \|\| !candidate\.disposable \|\| !requestScope \|\| !isCurrentWorkspaceRequestScope\(requestScope\)\) return;[\s\S]*?beginMutation\([\s\S]*?candidate\.planDigest\}`, requestScope[\s\S]*?cleanupTalentSource\(candidate, \{ signal: lease\.controller\.signal, operationKey: lease\.operationKey, requestScope \}\)[\s\S]*?if \(!isCurrentWorkspaceRequestScope\(requestScope\)\) return;[\s\S]*?onCleaned\(response\)/,
  'talent-cleanup-scope-missing',
  'Bind confirmed source deletion, idempotency, and UI publication to the displayed sandbox and parent workspace.',
);

const requiredActionCalls = [
  /fetchDouyinAuth\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)/,
  /syncDouyinTalentMap\(talentIds,\s*\{\s*signal:\s*lease\.controller\.signal,\s*operationKey:\s*lease\.operationKey\s*\}\)/,
  /startDouyinQrAuth\(sampleId,\s*\{\s*signal\s*\}\)/,
  /toggleDouyinBrowserAuth\(\{\s*signal\s*\}\)/,
  /submitDouyinPhoneAuth\(phone,\s*\{\s*signal\s*\}\)/,
  /submitDouyinSmsAuth\(code,\s*\{\s*signal\s*\}\)/,
  /startDouyinRiskSmsAuth\(\{\s*signal\s*\}\)/,
  /resendDouyinRiskSmsAuth\(\{\s*signal\s*\}\)/,
  /fetchDouyinQrStatus\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)/,
  /finalizeDouyinAuth\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)/,
  /stopDouyinQrAuth\(\{\s*signal\s*\}\)/,
  /clearDouyinAuth\(\{\s*signal:\s*lease\.controller\.signal\s*\}\)/,
];

requiredActionCalls.forEach((pattern, index) => {
  requirePattern(
    panelBodySection,
    pattern,
    `talent-action-call-${index + 1}-missing-signal`,
    'Talent/Douyin action requests should pass the current AbortSignal.',
  );
});

async function assertScopedTalentTransport() {
  const frontend = path.join(projectRoot, 'frontend');
  const ts = createRequire(path.join(frontend, 'package.json'))('typescript');
  const load = (name, imports = {}, globals = {}) => compileTypeScriptFixture(
    ts, fs.readFileSync(path.join(frontend, 'src', name), 'utf8'), name,
  )(imports, globals);
  const apiErrors = load('apiErrors.ts');
  const apiResponse = load('apiResponse.ts', { './apiErrors': apiErrors, './operationStatus': load('operationStatus.ts') });
  const workspaceClient = load('workspaceClient.ts', {}, { window: {
    localStorage: { getItem: () => 'ambient-replacement' },
    sessionStorage: { getItem: () => null },
  } });
  const requests = [];
  const apiClient = load('apiClient.ts', {
    './apiErrors': apiErrors, './apiResponse': apiResponse, './workspaceClient': workspaceClient,
    './tableQueryBatch': { batchTableQuery: () => assert.fail('Unexpected talent mutation batching') },
  }, {
    fetch: async (url, init) => {
      requests.push({ url, ...init });
      return Response.json({ talentMap: [] });
    },
  });
  const barrelStubs = Object.fromEntries(['dashboardApi', 'formulaApi', 'importApi', 'relationshipApi', 'sourceApi', 'systemApi', 'workspaceApi'].map((name) => [`./${name}`, {}]));
  const api = load('api.ts', { ...barrelStubs, './apiClient': apiClient });
  const { cleanupTalentSource } = load('talentImportApi.ts', { './apiClient': apiClient });
  const requestScope = { userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' };
  const { signal } = new AbortController();
  const options = { requestScope, signal };
  const talentMap = [{ 达人ID: 'fixture-a', 达人昵称: '合成达人', 视频账号: 'fixture-account' }];
  const candidate = { moduleKey: 'source-a', planDigest: 'fixture-digest' };
  await api.saveTalentMap(talentMap, options);
  await api.syncTableTalentMap(talentMap, options);
  await api.resolveTalentSyncConflicts('fixture-conflict', 'overwrite', options);
  await cleanupTalentSource(candidate, { ...options, operationKey: 'fixture-cleanup-key' });
  assert.deepEqual(requests.map(({ url, method, body }) => [url, method, JSON.parse(body)]), [
    ['/api/talent-map', 'POST', { talentMap }],
    ['/api/talent-map/sync-table', 'POST', { talentMap }],
    ['/api/talent-map/resolve-conflicts', 'POST', { conflictToken: 'fixture-conflict', decision: 'overwrite' }],
    ['/api/talent-map/cleanup-source', 'POST', candidate],
  ]);
  for (const request of requests) {
    assert.equal(request.signal, signal);
    assert.equal(request.headers.get('X-BI-User-Workspace-Key'), requestScope.userWorkspaceKey);
    assert.equal(request.headers.get('X-BI-Workspace-Key'), requestScope.workspaceKey);
  }
  assert.deepEqual(requests.map(({ headers }) => headers.get('X-BI-Operation-Key')), [null, null, null, 'fixture-cleanup-key']);
}

try {
  await assertScopedTalentTransport();
} catch (error) {
  addFinding('talent-scoped-transport', String(error));
}

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    app: 'frontend/src/App.tsx',
    appPanelBody: 'frontend/src/AppPanelBody.tsx',
    appTopbar: 'frontend/src/AppTopbar.tsx',
    settingsPanel: 'frontend/src/SettingsPanel.tsx',
    assetPanel: 'frontend/src/AssetPanel.tsx',
    talentPanel: 'frontend/src/TalentManagementPanel.tsx',
    talentImportApi: 'frontend/src/talentImportApi.ts',
    talentImportDialog: 'frontend/src/TalentImportDialog.tsx',
    talentCleanupDialog: 'frontend/src/TalentSourceCleanupDialog.tsx',
    talentRelationship: 'frontend/src/TalentRelationshipSection.tsx',
    relationshipWorkspace: 'frontend/src/RelationshipWorkspace.tsx',
    talentTable: 'frontend/src/TalentMapTable.tsx',
    talentConflictDialog: 'frontend/src/TalentSyncConflictDialog.tsx',
    server: 'dashboard_server.py',
    talentSyncService: 'talent_sync_service.py',
    douyinBridge: 'scripts/douyin_auth_bridge.mjs',
    basePayload: 'export_dashboard_data.py',
  },
  signalApiFunctions,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
