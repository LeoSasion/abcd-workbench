import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { createPatternRequirement } from './lib/regression_assertions.mjs';
import { projectRoot as root } from './lib/source_scan.mjs';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const ts = createRequire(path.join(root, 'frontend/package.json'))('typescript');
const jsx = (type, props, key) => ({ type, props, key });
const jsxRuntime = { jsx, jsxs: jsx, Fragment: 'fixture-fragment' };

function elements(tree) {
  if (!tree?.props) return [];
  return [tree, ...[tree.props.children].flat(Infinity).flatMap(elements)];
}

const apiText = read('frontend/src/api.ts');
const apiClientText = read('frontend/src/apiClient.ts');
const appText = read('frontend/src/App.tsx');
const systemStatusPanelText = read('frontend/src/SystemStatusPanel.tsx');
const switcherText = read('frontend/src/WorkspaceSwitcher.tsx');
const memberManagerText = read('frontend/src/WorkspaceMemberManager.tsx');
const recoveryText = read('frontend/src/WorkspaceAccessRecovery.tsx');
const selectionKeyboardText = read('frontend/src/tabKeyboardNavigation.ts');
const workspaceActionsText = read('frontend/src/useWorkspaceActions.ts');
const latestRequestText = read('frontend/src/useLatestRequest.ts');
const operationRequestText = read('frontend/src/useOperationRequest.ts');
const apiResponseText = read('frontend/src/apiResponse.ts');
const workspaceApiText = read('frontend/src/workspaceApi.ts');
const workspaceSnapshotApiText = read('frontend/src/workspaceSnapshotApi.ts');
const workspaceRecoveryPanelText = read('frontend/src/WorkspaceRecoveryPanel.tsx');
const metadataActionChannelText = read('frontend/src/useMetadataActionChannel.ts');
const importApiText = read('frontend/src/importApi.ts');
const tableImportPanelText = read('frontend/src/TableImportPanel.tsx');
const persistentImportTaskText = read('frontend/src/usePersistentImportTask.ts');
const sourceApiText = read('frontend/src/sourceApi.ts');
const sourceActionsText = read('frontend/src/useSourceViewActions.ts');
const sourceDialogsText = read('frontend/src/ViewSourceDialogs.tsx');
const configCodePanelText = read('frontend/src/ConfigCodePanel.tsx');
const metadataActionsText = read('frontend/src/useMetadataActions.ts');
const talentCleanupDialogText = read('frontend/src/TalentSourceCleanupDialog.tsx');
const talentManagementText = read('frontend/src/TalentManagementPanel.tsx');
const connectorConfigText = read('frontend/src/ConnectorConfigSection.tsx');
const panelBodyText = read('frontend/src/AppPanelBody.tsx');
const workspaceNavigationText = read('frontend/src/workspaceNavigation.ts');
const assetPanelText = read('frontend/src/AssetPanel.tsx');
const topbarText = read('frontend/src/AppTopbar.tsx');
const agentPanelText = read('frontend/src/AiAssistantPanel.tsx');
const agentControllerText = read('frontend/src/useAgentActionController.ts');
const agentActionModelText = read('frontend/src/agentActionModel.ts');
const agentActionExecutorText = read('frontend/src/agentActionExecutor.ts');
const agentDashboardActionExecutorText = read('frontend/src/agentDashboardActionExecutor.ts');
const dashboardEditorText = read('frontend/src/DashboardEditor.tsx');
const dashboardEditorChromeText = read('frontend/src/DashboardEditorChrome.tsx');
const storageText = read('frontend/src/workspaceClient.ts');
const aiAssistantStateText = read('frontend/src/aiAssistantState.ts');
const findings = [];
const requirePattern = createPatternRequirement(findings);

const workspaceKeyPattern = read('workspace_paths.py').match(/WORKSPACE_KEY_PATTERN\s*=\s*re\.compile\(r"(\^.*\$)"\)/)?.[1];
const storedSelectorPattern = storageText.match(/const WORKSPACE_KEY_PATTERN\s*=\s*\/(\^.*\$)\/([a-z]*)/);
const prepaintSelectorPattern = read('frontend/index.html').match(/var keyPattern\s*=\s*\/(\^.*\$)\/([a-z]*)/);
if (!workspaceKeyPattern
  || storedSelectorPattern?.[1] !== workspaceKeyPattern || storedSelectorPattern[2]
  || prepaintSelectorPattern?.[1] !== workspaceKeyPattern || prepaintSelectorPattern[2]) {
  findings.push({
    rule: 'workspace-key-grammar-mismatch',
    detail: 'Browser selectors and prepaint storage must match the server workspace key grammar.',
  });
}

requirePattern(apiClientText, /workspaceScope === ['"]full['"][\s\S]*?headers\.get\(['"]X-BI-Workspace-Key['"]\) \|\| \(scope\?\.workspaceKey \?\? getActiveWorkspaceKey\(\)\)[\s\S]*?headers\.has\(['"]X-BI-Workspace-Key['"]\)[\s\S]*?headers\.set\(['"]X-BI-Workspace-Key['"],\s*workspaceKey\)/,
  'missing-workspace-request-header', 'Every domain API request must carry the captured workspace key when supplied, or the active key.');
requirePattern(apiClientText, /workspaceScope !== ['"]none['"][\s\S]*?headers\.get\(['"]X-BI-User-Workspace-Key['"]\) \|\| \(scope\?\.userWorkspaceKey \?\? getActiveUserWorkspaceKey\(\)\)[\s\S]*?headers\.has\(['"]X-BI-User-Workspace-Key['"]\)[\s\S]*?headers\.set\(['"]X-BI-User-Workspace-Key['"],\s*requestUserWorkspaceKey\)/,
  'missing-user-workspace-request-header', 'Every domain API request must carry the captured or active parent user workspace key.');
requirePattern(apiClientText, /getUserWorkspaceToken\(requestUserWorkspaceKey\)[\s\S]*?X-BI-User-Workspace-Token/,
  'missing-user-workspace-session-token', 'Protected user workspaces must send their session-only verification token.');
requirePattern(apiClientText, /workspaceScope !== ['"]none['"][\s\S]*?if \(!requestUserWorkspaceKey\) throw new WorkspaceSelectorError[\s\S]*?workspaceScope === ['"]full['"][\s\S]*?if \(!workspaceKey\) throw new WorkspaceSelectorError/,
  'invalid-workspace-selector-not-fail-closed', 'Invalid browser selectors must stop scoped requests instead of impersonating the default workspace.');
requirePattern(apiClientText, /error instanceof WorkspaceSelectorError\) throw error/,
  'workspace-selector-error-masked-as-network-failure', 'Selector failures must reach the recovery flow as typed local errors.');
requirePattern(apiText, /import \{[^}]*\brequest\b[^}]*\} from ['"]\.\/apiClient['"]/,
  'api-client-not-used-by-barrel', 'The public API barrel must route requests through the scoped internal client.');
requirePattern(appText, /await fetchAppBootstrap\(\{ signal: lease\.controller\.signal, scope: lease\.scope \}\)[\s\S]*?const \{ userWorkspaceRegistry, workspaceRegistry, session, dashboardData: data \} = bootstrap/,
  'scoped-bootstrap-missing', 'App bootstrap must return parent registry, sandbox registry, and business payload under one validated request scope.');
requirePattern(workspaceActionsText, /reloadInWorkspace as activate[\s\S]*?function switchWorkspace\([\s\S]*?sandboxRequestScope\(workspace\)[\s\S]*?guardDashboardChanges\(['"]切换工作区['"][\s\S]*?if \(scopeIsCurrent\(requestScope\)\) activate\(workspace\.key\)/,
  'workspace-switch-missing-draft-guard', 'Workspace switching must reuse the unsaved dashboard guard and then reload request state.');
requirePattern(workspaceActionsText, /function createWorkspace\([\s\S]*?sandboxRequestScope\(\)[\s\S]*?guardDashboardChanges\(['"]创建并切换工作区['"][\s\S]*?createWorkspaceConfig\([\s\S]*?sourceWorkspaceKey: requestScope\.workspaceKey \}, \{ requestScope \}\)[\s\S]*?if \(!isCurrent\(\)\) return;[\s\S]*?activate\(response\.workspace\.key\)/,
  'workspace-create-missing-draft-guard', 'Sandbox creation must reuse the unsaved dashboard guard, keep the displayed source scope, and switch only for a current receipt.');
requirePattern(appText, /<LazyWorkspaceSwitcher[\s\S]*?setUserWorkspaces=\{setUserWorkspaces\}[\s\S]*?setWorkspaces=\{setWorkspaces\}[\s\S]*?requestDiscardDashboardChanges=\{requestDiscardDashboardChanges\}/,
  'workspace-switcher-not-mounted', 'The left rail must mount the shared workspace switcher with state setters and the unsaved-dashboard gate.');
requirePattern(switcherText, /import \{ useWorkspaceActions \} from ['"]\.\/useWorkspaceActions['"][\s\S]*?useWorkspaceActions\(\{[\s\S]*?requestDiscardDashboardChanges/,
  'workspace-actions-not-owned-by-switcher', 'The lazy workspace switcher must own its workspace action controller.');
requirePattern(switcherText, /const sandboxForm = view === 'create-sandbox'[\s\S]*?sandboxForm && \(!formScope \|\| !hasSameScope\(formScope, requestScope\)\)[\s\S]*?const resetForm[\s\S]*?setFormScope\(scope\)[\s\S]*?if \(requestScope\) resetForm\('create-sandbox', requestScope\)[\s\S]*?onCreate\(name\.trim\(\), mode\)/,
  'sandbox-create-form-scope-missing', 'The sandbox form must capture its displayed pair before the draft and submit only through that captured scope.');
requirePattern(memberManagerText, /const panel = useRef<HTMLDivElement>\(null\)[\s\S]*?await fetchUserWorkspaceMembers\(workspace\.key\)[\s\S]*?if \(panel\.current\) setMembers[\s\S]*?await saveUserWorkspaceMember\(workspace\.key, member\)[\s\S]*?if \(!panel\.current\) return;[\s\S]*?await load\(\);[\s\S]*?if \(panel\.current\) Toast\.error[\s\S]*?<div ref=\{panel\} className="workspace-member-panel"/,
  'workspace-member-stale-receipt-guard-missing', 'Removed or replaced member panels must suppress late list, save, and error feedback.');
requirePattern(systemStatusPanelText, /工作区：\{report\.workspace\?\.name/,
  'system-status-workspace-missing', 'System status must identify the workspace being inspected.');
requirePattern(switcherText, /aria-modal="true"[\s\S]*?passwordMode[\s\S]*?设置密码[\s\S]*?确认无密码/,
  'workspace-create-password-choice-missing', 'Creating a user workspace must require an explicit protected or unprotected choice.');
requirePattern(workspaceApiText, /passwordMode:\s*['"]set['"]\s*\|\s*['"]none['"]/,
  'workspace-api-password-choice-missing', 'The workspace API contract must carry the explicit password choice.');
requirePattern(workspaceApiText, /fetchUserWorkspaces[\s\S]*?workspaceScope:\s*['"]none['"][\s\S]*?verifyUserWorkspace[\s\S]*?workspaceScope:\s*['"]none['"]/,
  'workspace-recovery-discovery-still-selector-bound', 'Workspace discovery and verification must remain usable when a stored selector is invalid.');
requirePattern(appText, /error instanceof ApiResponseError[\s\S]*?error\.status === 401[\s\S]*?setUserWorkspaceToken\(activeUserKey,\s*['"]['"]\)[\s\S]*?fetchUserWorkspaces/,
  'workspace-auth-recovery-missing', 'A stale workspace token must enter scoped recovery instead of a generic reload dead end.');
requirePattern(appText, /error instanceof WorkspaceSelectorError[\s\S]*?SCOPE_\(\?:REQUIRED\|INVALID\)[\s\S]*?setWorkspaceAuthRequired\(true\)/,
  'invalid-workspace-recovery-missing', 'Invalid local or server workspace scopes must enter explicit selection recovery.');
requirePattern(recoveryText, /await verifyUserWorkspace\(target\.key[\s\S]*?setUserWorkspaceToken\(target\.key, verification\.token\)[\s\S]*?reloadInWorkspace\(target\.defaultWorkspaceKey, target\.key\)/,
  'workspace-auth-recovery-verification-missing', 'Recovery must verify the selected user workspace before persisting the session token and reloading.');
requirePattern(selectionKeyboardText, /function handleRadioGroupKeyDown[\s\S]*?handleRovingKey\(event, ['"]radio['"]\)/,
  'workspace-radio-keyboard-helper-missing', 'Workspace radio groups must share Arrow, Home, and End keyboard activation.');
requirePattern(switcherText, /role="radiogroup"[^>]*onKeyDown=\{handleRadioGroupKeyDown\}[\s\S]*?role="radio"[^>]*tabIndex=\{passwordMode === ['"]set['"][\s\S]*?role="radio"[^>]*tabIndex=\{passwordMode === ['"]none['"] \? 0 : -1\}/,
  'workspace-password-radio-roving-tabstop-missing', 'Workspace password choices must expose one roving radio tab stop.');
requirePattern(recoveryText, /role="radiogroup"[^>]*onKeyDown=\{handleRadioGroupKeyDown\}[\s\S]*?role="radio"[\s\S]*?aria-checked=\{workspace\.key === target\?\.key\}[\s\S]*?tabIndex=\{workspace\.key === target\?\.key \? 0 : -1\}/,
  'workspace-recovery-radio-roving-tabstop-missing', 'Workspace recovery choices must keep focus and checked state synchronized.');
requirePattern(agentPanelText, /memberRole === ['"]viewer['"][\s\S]*?isAgentCommandWriteForReadOnly/,
  'viewer-agent-command-lock-missing', 'Viewer sessions must disable WebAgent write commands before confirmation.');
requirePattern(agentControllerText, /!canExecuteWriteActions && isAgentCommandWriteForReadOnly\(command\)[\s\S]*?查看者不能确认或执行写入动作/,
  'viewer-agent-controller-guard-missing', 'The action controller must independently reject viewer write execution.');
requirePattern(agentActionModelText, /AGENT_WRITE_ACTION_KINDS[\s\S]*?['"]open-config-code['"]/,
  'viewer-config-code-command-lock-missing', 'Viewer sessions must reject the write-capable configuration-code command instead of returning a false success.');
requirePattern(agentActionModelText, /AGENT_WRITE_ACTION_KINDS[\s\S]*?['"]show-recommendations['"][\s\S]*?normalizeAgentActionForReadOnly[\s\S]*?kind[^\n]*open-dashboard[\s\S]*?editMode:\s*false/,
  'viewer-agent-edit-action-normalization-missing', 'Viewer authority must reject edit-only recommendations and normalize dashboard navigation to preview mode.');
requirePattern(agentActionModelText, /isAgentWriteAction[\s\S]*?kind === ['"]open-dashboard['"] && action\?\.editMode === true/,
  'viewer-open-dashboard-edit-classification-missing', 'An explicit editable dashboard open must be classified as requiring write/edit authority before read-only normalization.');
requirePattern(agentActionModelText, /isAgentCommandWriteForReadOnly[\s\S]*?normalizeAgentActionForReadOnly\(command\.action\)[\s\S]*?isAgentCommandWrite\(\{ \.\.\.command, action \}\)/,
  'viewer-agent-command-normalization-missing', 'Viewer command locks must classify the normalized preview action rather than the untrusted editable request.');
requirePattern(agentControllerText, /const authorizeAction = \(action: AgentCommandAction\) => canExecuteWriteActions \? action : normalizeAgentActionForReadOnly\(action\)/,
  'viewer-agent-controller-authorizer-missing', 'The action controller must normalize every untrusted command at its direct execution boundary for viewers.');
requirePattern(agentControllerText, /openActionResult[\s\S]*?onRunAction\(normalizeAgentActionForReadOnly\(openAction\)\)[\s\S]*?runCommandAction[\s\S]*?command\.action \? authorizeAction\(command\.action\)/,
  'viewer-agent-controller-normalization-missing', 'Both verified-result navigation and command execution must normalize viewer actions before dispatch.');
requirePattern(appText, /const effectiveEditMode = editMode && !isViewer[\s\S]*?setDashboardEditMode[\s\S]*?executeAgentAction\(action, \{[\s\S]*?readOnly:\s*isViewer[\s\S]*?editMode=\{effectiveEditMode\}[\s\S]*?setEditMode=\{setDashboardEditMode\}/,
  'viewer-effective-edit-mode-boundary-missing', 'App must derive effective editing from role and pass only the guarded mode/setter to dashboard surfaces and Agent execution.');
requirePattern(agentActionExecutorText, /if \(context\.readOnly\)[\s\S]*?normalizeAgentActionForReadOnly\(action\)[\s\S]*?isAgentWriteAction\(action\)[\s\S]*?executeAgentDashboardAction/,
  'viewer-agent-executor-boundary-missing', 'The shared Agent executor must independently normalize navigation and reject write/edit actions for viewer contexts.');
requirePattern(agentDashboardActionExecutorText, /setEditMode\(!context\.readOnly && action\.editMode === true\)/,
  'viewer-dashboard-agent-executor-boundary-missing', 'Dashboard navigation must force preview for viewer contexts.');
const directDashboardExecutorConsumers = fs.readdirSync(path.join(root, 'frontend/src'), { recursive: true })
  .filter((file) => /\.tsx?$/.test(file) && path.basename(file) !== 'agentDashboardActionExecutor.ts')
  .filter((file) => /\bexecuteAgentDashboardAction\b/.test(read(path.join('frontend/src', file))));
if (directDashboardExecutorConsumers.length !== 1 || directDashboardExecutorConsumers[0] !== 'agentActionExecutor.ts') {
  findings.push({ rule: 'dashboard-agent-executor-bypasses-role-boundary', detail: 'All dispatches must go through the shared role-gated executor.' });
}
requirePattern(dashboardEditorText, /const effectiveEditMode = editMode && !readOnly[\s\S]*?editMode:\s*effectiveEditMode[\s\S]*?dragConfig=\{\{ enabled: effectiveEditMode[\s\S]*?\{effectiveEditMode && !inspectorCollapsed && \(/,
  'viewer-dashboard-editor-invariant-missing', 'Dashboard rendering, drag/resize, shortcuts, and inspector visibility must all use effective edit mode.');
requirePattern(dashboardEditorChromeText, /const effectiveEditMode = editMode && !readOnly[\s\S]*?\{effectiveEditMode && \([\s\S]*?label=\{effectiveEditMode \? ['"]\u9884\u89c8['"] : ['"]\u7f16\u8f91['"]\}[\s\S]*?\{effectiveEditMode && \(/,
  'viewer-dashboard-toolbar-invariant-missing', 'The dashboard toolbar must not render edit-only controls when readOnly overrides a stale editMode value.');
for (const [text, label] of [[assetPanelText, 'asset panel'], [topbarText, 'topbar'], [panelBodyText, 'panel body']]) {
  requirePattern(text, /viewer|canWrite|readOnly/, 'viewer-ui-gate-missing', `${label} must expose an explicit viewer read-only gate.`);
}
requirePattern(switcherText, /mode === ['"]clone['"][\s\S]*?mode === ['"]blank['"]/, 'workspace-create-modes-missing',
  'Workspace creation must expose clone and blank modes.');
requirePattern(switcherText, /用户工作区[\s\S]*?沙盒工作区[\s\S]*?验证并切换/,
  'workspace-hierarchy-ui-missing', 'The switcher must distinguish parent user workspaces, child sandboxes, and protected switching.');
requirePattern(switcherText, /view === ['"]recycle-bin['"]/,
  'workspace-recycle-bin-missing', 'Archived workspaces must move to a recycle bin with name-confirmed permanent deletion.');
requirePattern(switcherText, /输入 \$\{deleteTarget\.workspace\.name\} 确认彻底删除/,
  'workspace-delete-confirmation-missing', 'Permanent workspace deletion must require the exact workspace name.');
requirePattern(switcherText, /onRecover[\s\S]*?requestAnimationFrame\(onRecover\)[\s\S]*?>恢复点</,
  'workspace-recovery-entry-missing', 'The sandbox heading must open the shared recovery-point side sheet.');
requirePattern(workspaceNavigationText, /['"]workspaceRecovery['"][\s\S]*?workspaceRecovery:\s*['"]工作区恢复点['"]/,
  'workspace-recovery-panel-contract-missing', 'Recovery points must be a first-class application panel with a stable title.');
requirePattern(appText, /onRecover=\{\(\) => openPanel\(['"]workspaceRecovery['"]\)\}[\s\S]*?panel === ['"]workspaceRecovery['"][\s\S]*?workspaceRecovery=\{\{ requestScope: payloadScope, scopeIsCurrent: matchesDashboardPayloadScope,[\s\S]*?setWorkspaces/,
  'workspace-recovery-panel-not-wired', 'App must connect the switcher entry, side sheet, current sandbox, and workspace state setter.');
requirePattern(panelBodyText, /LazyWorkspaceRecoveryPanel[\s\S]*?const scopeKey = getPayloadRequestScopeKey\(payload\);[\s\S]*?kind === ['"]workspaceRecovery['"][\s\S]*?<LazyWorkspaceRecoveryPanel key=\{scopeKey\} \{\.\.\.workspaceRecovery\}[\s\S]*?memberRole=\{memberRole\}/,
  'workspace-recovery-panel-body-missing', 'The lazy panel body must preserve role and unsaved-dashboard boundaries for recovery.');
requirePattern(panelBodyText, /memberRole !== ['"]owner['"] && \(kind === ['"]settings['"] \|\| kind === ['"]configCode['"]\)[\s\S]*?仅所有者可改系统配置/,
  'owner-configuration-ui-boundary-missing', 'Settings and bulk metadata apply controls must only be offered to owners.');
requirePattern(panelBodyText, /LazyTalentManagementPanel[\s\S]*?payload=\{payload\}[\s\S]*?memberRole=\{memberRole\}/,
  'talent-panel-role-boundary-missing', 'Talent synchronization must receive the current role so credential controls stay owner-only.');
requirePattern(talentManagementText, /const canAuth = memberRole === ['"]owner['"][\s\S]*?!canAuth[\s\S]*?所有者登录抖音[\s\S]*?open=\{canAuth && authOpen\}/,
  'douyin-credential-owner-ui-boundary-missing', 'Editors may run talent sync, but only owners may open or mutate the Douyin credential bridge.');
requirePattern(panelBodyText, /const scopeKey = getPayloadRequestScopeKey\(payload\);[\s\S]*?<LazyDashboardFilterPanel\s+key=\{kind === 'tableFilter' \? scopeKey : undefined\}/,
  'table-filter-draft-scope-owner-missing', 'Table-mode filter drafts for preview and CSV must belong to the displayed workspace pair.');
requirePattern(connectorConfigText, /const canManageConfig = memberRole === ['"]owner['"][\s\S]*?if \(!canManageConfig\) return[\s\S]*?只有所有者能管理连接器配置[\s\S]*?capabilities\.executable && memberRole !== ['"]viewer['"]/,
  'connector-role-ui-boundary-missing', 'Connector configuration belongs to owners while saved file synchronization remains available to editors.');
for (const endpoint of [
  /request\(['"]\/api\/workspace-snapshots['"]/,
  /postJson<unknown>\([\s\S]*?\/api\/workspace-snapshots['"]/,
  /workspace-snapshots\/\$\{encodeURIComponent\(snapshotKey\)\}\/verify/,
  /workspace-snapshots\/\$\{encodeURIComponent\(snapshotKey\)\}\/restore/,
]) {
  requirePattern(workspaceSnapshotApiText, endpoint, 'workspace-recovery-api-missing',
    'Recovery-point list, create, verify, and restore calls must use the scoped API client.');
}
requirePattern(workspaceSnapshotApiText, /sourceWorkspaceKey:\s*string[\s\S]*?expectedManifestSha256\?:\s*string[\s\S]*?operationKey:\s*payload\.requestKey/,
  'workspace-recovery-integrity-contract-missing', 'Restore must bind the historical source, expected manifest digest, and idempotent operation key.');
requirePattern(workspaceRecoveryPanelText, /const canManage = memberRole !== ['"]viewer['"][\s\S]*?const canRestore = memberRole === ['"]owner['"]/,
  'workspace-recovery-role-boundary-missing', 'Editors may create and verify recovery points, viewers stay read-only, and only owners may restore.');
requirePattern(workspaceRecoveryPanelText, /requestDiscardDashboardChanges\(['"]恢复到新沙盒['"][\s\S]*?performRestore\(target, name\)/,
  'workspace-recovery-draft-guard-missing', 'Restoring to a sibling sandbox must pass through the unsaved-dashboard guard before the server mutation.');
requirePattern(workspaceRecoveryPanelText, /restoreWorkspaceSnapshot\([\s\S]*?expectedManifestSha256:\s*snapshot\.manifestSha256[\s\S]*?setWorkspaces\(response\.workspaces\)[\s\S]*?reloadInWorkspace\(response\.workspace\.key\)/,
  'workspace-recovery-switch-receipt-missing', 'A successful restore must trust the verified receipt, update workspace state, switch, and reload scoped data.');
requirePattern(workspaceRecoveryPanelText, /恢复只会创建同一用户工作区下的新沙盒，不覆盖当前或原始沙盒[\s\S]*?历史来源 · 已删除/,
  'workspace-recovery-history-boundary-missing', 'The UI must retain deleted-source recovery points and explain non-overwrite restoration.');
requirePattern(workspaceRecoveryPanelText, /<AppDialogFrame[\s\S]*?title="恢复为新沙盒"[\s\S]*?新沙盒名称/,
  'workspace-recovery-dialog-missing', 'Restoring must use the shared dialog frame and require a distinct sibling-sandbox name.');
requirePattern(importApiText, /type ImportJobEnvelope[\s\S]*?recoverySnapshot\?:\s*WorkspaceSnapshotInfo/,
  'import-recovery-receipt-missing', 'Replace-import responses must expose the optional recovery-point receipt.');
requirePattern(tableImportPanelText, /importMode === ['"]replace['"][\s\S]*?会先创建恢复点/,
  'import-recovery-warning-missing', 'Replace import must disclose the automatic recovery point before mutation.');
requirePattern(tableImportPanelText, /response\.recoverySnapshot[\s\S]*?已创建恢复点/,
  'import-recovery-toast-missing', 'Replace import must only report a recovery point when the server returns its receipt.');
requirePattern(sourceApiText, /updateNavigationModule[\s\S]*?recoverySnapshot\?:\s*WorkspaceSnapshotInfo/,
  'source-delete-recovery-receipt-missing', 'Source deletion responses must expose the optional recovery-point receipt.');
requirePattern(sourceDialogsText, /删除数据源[\s\S]*?删除前创建恢复点[\s\S]*?新建同级沙盒[\s\S]*?不会覆盖当前工作区/,
  'source-delete-recovery-warning-missing', 'Source deletion must explain the pre-delete recovery point and non-overwrite restore boundary.');
requirePattern(sourceActionsText, /nextPayload\.recoverySnapshot[\s\S]*?已创建恢复点[\s\S]*?页面将自动刷新/,
  'source-delete-recovery-toast-missing', 'Source deletion must only include recovery-point success text when a receipt exists.');
requirePattern(configCodePanelText, /appliedConfig\?\.recoverySnapshot[\s\S]*?已创建恢复点[\s\S]*?写入前创建恢复点[\s\S]*?新建同级沙盒/,
  'config-apply-recovery-feedback-missing', 'Configuration apply must replace backup-path wording with conditional recovery-point feedback.');
requirePattern(switcherText, /deleteTarget\.kind === ['"]user['"][\s\S]*?deleteTarget\.workspace\.name[\s\S]*?删除前系统会创建恢复点[\s\S]*?新的同级沙盒/,
  'sandbox-delete-recovery-warning-missing', 'Permanent sandbox deletion must disclose its automatic recovery point.');
requirePattern(switcherText, /deleteTarget\.kind === ['"]user['"][\s\S]*?deleteTarget\.workspace\.name[\s\S]*?全部沙盒数据库[\s\S]*?无法恢复/,
  'user-workspace-delete-warning-weakened', 'Permanent user-workspace deletion must retain its no-recovery warning.');
requirePattern(latestRequestText, /stableMutationFailureOutcome[\s\S]*?ApiResponseError[\s\S]*?beginMutation[\s\S]*?stableMutationRef\.current\?\.intentKey === normalizedIntent[\s\S]*?finishMutation[\s\S]*?outcome !== 'unknown'/,
  'stable-dangerous-mutation-key-contract-missing', 'Dangerous mutations must retain the same operation key after an unknown network outcome and clear it only after success or an explicit HTTP failure.');
requirePattern(apiResponseText, /typeof errorPayload\.committed === ['"]boolean['"] \? errorPayload\.committed : null/,
  'mutation-commit-evidence-not-parsed', 'API failures must preserve explicit commit evidence so idempotency keys are only cleared after a trustworthy rejection.');
requirePattern(latestRequestText, /stableMutationFailureOutcome[\s\S]*?error\.status >= 500[\s\S]*?error\.committed === false[\s\S]*?isUnsuccessfulTerminalOperationStatus\(error\.operation\?\.status\)[\s\S]*?return ['"]unknown['"]/,
  'stable-mutation-failure-trust-boundary-missing', '5xx and failures without explicit uncommitted or terminal receipt evidence must remain unknown.');
requirePattern(workspaceRecoveryPanelText, /createRequest = useMetadataActionChannel\(undefined, owner\.scopeIsCurrent, reportError\)[\s\S]*?restoreRequest = useMetadataActionChannel\(undefined, owner\.scopeIsCurrent, reportError\)[\s\S]*?request\.run\(owner\.requestScope,[\s\S]*?operationKind, mutationIntent\)[\s\S]*?runSnapshotAction\(createRequest,[\s\S]*?['"]workspace-snapshot-manual['"], `label:\$\{normalizedLabel\}`[\s\S]*?runSnapshotAction\(restoreRequest,[\s\S]*?['"]workspace-snapshot-restore['"][\s\S]*?snapshot\.manifestSha256/,
  'workspace-recovery-stable-operation-key-missing', 'Manual snapshots and restores must keep an intent-bound operation key through unknown outcomes.');
requirePattern(metadataActionChannelText, /beginMutation\(kind, intent, requestScope\)[\s\S]*?mutationIntent\) finishMutation\(lease, outcome\)/,
  'scoped-metadata-stable-operation-key-missing', 'The shared metadata channel must preserve stable mutation lease settlement.');
requirePattern(persistentImportTaskText, /const previous = stableMutationRef\.current;\s*const matching = previous\?\.intent === intent \? previous : null;[\s\S]*?retryUnknown \? matching\?\.requestScope[\s\S]*?hasSameScope\(matching\.requestScope, requestScope\)[\s\S]*?matching\.operationKey[\s\S]*?if \(intent\) stableMutationRef\.current = request;[\s\S]*?const retryUnknown = state\.phase === 'outcome-unknown';[\s\S]*?const knownJob = retryUnknown \? currentJobRef\.current : null[\s\S]*?`direct:\$\{fileSignature\(file!\)\}:\$\{specSignature\}`[\s\S]*?if \(knownJob\) \{(?:(?!startFileImport|commitImportJob)[\s\S])*?initial = await fetchImportJob\(knownJob\.jobKey, request\);\s*\} else if \(sealedJob\)[\s\S]*?requestKey: request\.operationKey[\s\S]*?return await settleRequest\(request, initial, 'direct'/,
  'replace-import-unknown-outcome-reconciliation-missing', 'Replace imports must retain the original operation key and prevent a second mutation while its terminal receipt is being reconciled.');
requirePattern(tableImportPanelText, /const outcomeUnknown = importTask\.phase === 'outcome-unknown';\s*const unresolvedTask = importTask\.active \|\| outcomeUnknown;[\s\S]*?const fileSelectionLocked = unresolvedTask \|\| preparedFromServer[\s\S]*?if \(fileSelectionLocked\)[\s\S]*?className=\{fileSelectionLocked \|\| batchFlowOpen \? 'upload-box disabled' : 'upload-box'\}[\s\S]*?type="file"[\s\S]*?disabled=\{fileSelectionLocked \|\| batchFlowOpen\}/,
  'replace-import-unknown-file-switch-lock-missing', 'Unknown replace outcomes must keep the original file selected so the stable operation key cannot be bypassed through the native file input.');
requirePattern(operationRequestText, /outcomeUnknown[\s\S]*?recoveredAfterUnknown[\s\S]*?receipt\.status === ['"]succeeded['"] && state\.outcomeUnknown[\s\S]*?finishMutation\(lease, ['"]succeeded['"]\)[\s\S]*?missingReceiptPollsRef\.current >= 10[\s\S]*?finishMutation\(lease, ['"]unknown['"]\)/,
  'unknown-operation-terminal-reconciliation-missing', 'Unknown mutations must poll the original operation and retain their key when no trustworthy terminal receipt can be obtained.');
requirePattern(workspaceApiText, /updateWorkspaceStatus[\s\S]*?ScopedRequestOptions[\s\S]*?recoverySnapshot\?: WorkspaceSnapshotInfo[\s\S]*?return postJson\(`\/api\/workspaces\/\$\{encodeURIComponent\(workspaceKey\)\}`,[\s\S]*?\}, options, label\)/,
  'workspace-delete-operation-receipt-api-missing', 'Permanent sandbox deletion must send its operation key and expose the recovery receipt.');
requirePattern(apiClientText, /function postJson[\s\S]*?if \(options\.operationKey\) headers\.set\('X-BI-Operation-Key', options\.operationKey\)/,
  'json-mutation-operation-key-not-forwarded', 'The shared POST helper must send the supplied stable operation key.');
requirePattern(workspaceApiText, /updateUserWorkspaceStatus[\s\S]*?confirmationName\?: string[\s\S]*?action === 'delete'[\s\S]*?confirmationName: options\.confirmationName/,
  'user-workspace-delete-confirmation-not-sent', 'User-workspace deletion must send the exact typed confirmation name to the server.');
requirePattern(workspaceApiText, /updateUserWorkspaceStatus[\s\S]*?replayProof\?: string[\s\S]*?action === 'delete'[\s\S]*?replayProof: options\.replayProof/,
  'user-workspace-delete-replay-proof-not-sent', 'Protected user-workspace deletion must send an operation-scoped replay proof distinct from requestKey.');
requirePattern(workspaceApiText, /targetHeaders[\s\S]*?operationKey[\s\S]*?X-BI-Operation-Key[\s\S]*?updateUserWorkspaceStatus[\s\S]*?RequestOptions[\s\S]*?targetHeaders\(userWorkspaceKey, true, options\.operationKey\)/,
  'user-workspace-delete-operation-key-not-sent', 'User-workspace deletion must send the stable operation key through the scoped API headers.');
requirePattern(workspaceApiText, /updateWorkspaceStatus[\s\S]*?confirmationName\?: string[\s\S]*?action === 'delete'[\s\S]*?confirmationName: options\.confirmationName/,
  'workspace-delete-confirmation-not-sent', 'Sandbox deletion must send the exact typed confirmation name to the server.');
requirePattern(workspaceActionsText, /async function deleteNow\([\s\S]*?workspace: WorkspaceInfo \| UserWorkspaceInfo,[\s\S]*?name: string,[\s\S]*?\) \{[\s\S]*?'defaultWorkspaceKey' in workspace[\s\S]*?const scope = user \? 'user-workspace' : 'workspace'[\s\S]*?beginMutation\(`\$\{scope\}-delete`, `\$\{scope\}:\$\{workspace\.key\}`, requestScope\)[\s\S]*?updateWorkspaceLifecycleStatus\(workspace, 'delete',[\s\S]*?operationKey: lease\.operationKey[\s\S]*?confirmationName: name[\s\S]*?stableMutationFailureOutcome[\s\S]*?finishMutation\(lease, outcome\)/,
  'workspace-delete-stable-recovery-contract-missing', 'Permanent sandbox and user-workspace deletion must retain the same operation key through unknown outcomes.');
requirePattern(workspaceApiText, /function updateWorkspaceLifecycleStatus\([\s\S]*?['"]defaultWorkspaceKey['"] in workspace\s*\? updateUserWorkspaceStatus\(workspace\.key, action, options\)\s*: updateWorkspaceStatus\(workspace\.key, action, options\)/,
  'workspace-lifecycle-target-routing-missing', 'Lifecycle actions must retain their distinct parent and sandbox transport paths.');
requirePattern(workspaceActionsText, /newReplayProof[\s\S]*?crypto\.randomUUID\(\)[\s\S]*?crypto\.randomUUID\(\)[\s\S]*?replayProofRef[\s\S]*?operationKey === lease\.operationKey[\s\S]*?replayProof/,
  'user-workspace-delete-replay-proof-not-stable', 'Protected user-workspace deletion must reuse one cryptographically random replay proof only for the same unknown operation.');
requirePattern(switcherText, /deleteNow,\s*\} = useWorkspaceActions\([\s\S]*?confirmation !== deleteTarget\.workspace\.name[\s\S]*?const deleted = await deleteNow\(deleteTarget\.workspace, confirmation,\s*needsTargetVerification \? \{ memberKey: memberKey\.trim\(\), password \} : undefined\);\s*if \(deleted\) resetForm\('recycle-bin'\)/,
  'workspace-delete-dialog-confirmation-not-forwarded', 'Both delete dialogs must forward the exact name and any needed credentials, and close only after success.');
requirePattern(workspaceActionsText, /user && workspace\.passwordRequired && !getUserWorkspaceToken\(workspace\.key\)[\s\S]*?verifyUserWorkspace\(workspace\.key, password, memberKey,[\s\S]*?signal: lease\.controller\.signal[\s\S]*?setUserWorkspaceToken\(workspace\.key, verification\.token\)[\s\S]*?updateWorkspaceLifecycleStatus\(workspace, 'delete',/,
  'protected-user-workspace-delete-verification-missing', 'Deleting a protected archived user workspace without a target token must verify that target before issuing the stable delete request.');
requirePattern(workspaceActionsText, /user && error instanceof ApiResponseError && \[401, 403\]\.includes\(error\.status\)[\s\S]*?setUserWorkspaceToken\(workspace\.key, ''\)/,
  'protected-user-workspace-delete-stale-token-recovery-missing', 'A rejected target token must be cleared so the delete dialog can offer target verification on retry.');
requirePattern(switcherText, /deleteTarget\?\.kind === ['"]user['"][\s\S]*?deleteTarget\.workspace\.passwordRequired[\s\S]*?!getUserWorkspaceToken\(deleteTarget\.workspace\.key\)[\s\S]*?目标用户工作区成员键[\s\S]*?目标用户工作区成员密码[\s\S]*?memberKey: memberKey\.trim\(\), password/,
  'protected-user-workspace-delete-credentials-ui-missing', 'The archived-user delete confirmation must collect target-scoped credentials only when its session token is absent.');
if (/(?:deleteConfirmName|confirmation)\.trim\(\)/.test(switcherText)) {
  findings.push({
    rule: 'workspace-delete-confirmation-whitespace-bypass',
    detail: 'Neither a leading-space nor trailing-space confirmation may be normalized into an exact workspace-name match.',
  });
}
requirePattern(metadataActionsText, /runConfigAction\(\s*connectorActionDialog\.requestScope,\s*\(options\) => action === 'sync'\s*\? syncConnectorConfig\(connector, options\)[\s\S]*?recoverySnapshot\?\.status === 'ready'[\s\S]*?'connector-sync'[\s\S]*?`connector:\$\{connector\.connectorKey\}:sync`/,
  'connector-replace-stable-recovery-contract-missing', 'File connector replace must keep a stable sync operation key and only announce a ready recovery point.');
requirePattern(talentCleanupDialogText, /beginMutation\([\s\S]*?'talent-source-cleanup'[\s\S]*?recoverySnapshot\?\.status === 'ready'/,
  'talent-cleanup-ready-recovery-contract-missing', 'Talent source cleanup must only announce a verified ready recovery point.');
requirePattern(storageText, /const userWorkspaceKey = getActiveUserWorkspaceKey\(\);[\s\S]*?const workspaceKey = getActiveWorkspaceKey\(\);[\s\S]*?return `\$\{baseKey\}:\$\{userWorkspaceKey\}:\$\{workspaceKey\}`/,
  'workspace-storage-dual-namespace-missing', 'Workspace-local browser state must always be isolated by both userWorkspaceKey and workspaceKey.');
requirePattern(storageText, /const rawValue = window\.localStorage\.getItem\(storageKey\);[\s\S]*?rawValue === null\) return defaultKey;[\s\S]*?WORKSPACE_KEY_PATTERN\.test\(key\) \? key : ['"]['"][\s\S]*?catch \{[\s\S]*?return ['"]['"]/,
  'workspace-selector-invalid-default-fallback', 'Only a genuinely absent selector may initialize to the default; invalid or unreadable state must fail closed.');
if (/workspaceKey === DEFAULT_WORKSPACE_KEY \? baseKey/.test(storageText)) {
  findings.push({
    rule: 'workspace-storage-default-scope-fallback',
    detail: 'The default sandbox must not reuse an unscoped browser-storage key across user workspaces.',
  });
}
requirePattern(aiAssistantStateText, /function encodedScope\(scope: WorkspaceRequestScope\)[\s\S]*?encodeURIComponent\(scope\.userWorkspaceKey\)[\s\S]*?encodeURIComponent\(scope\.workspaceKey\)[\s\S]*?encodedScope\(scope\)/,
  'agent-state-dual-storage-scope-missing', 'WebAgent browser state must always bind both the parent user workspace and child sandbox.');
for (const key of ['biAgentAskKeepSession', 'biAgentActionLog']) {
  if (!new RegExp(`(?:read|write|remove)(?:WorkspaceStorage|WebAgentState)\\(['"]${key}['"]`).test(aiAssistantStateText)) {
    findings.push({ rule: 'agent-state-not-workspace-scoped', key });
  }
}

function compileWorkspaceSwitcher(react, globals, { writePassword = () => {}, trapTab = () => {}, workspaces = [] } = {}) {
  const { default: WorkspaceSwitcher } = compileTypeScriptFixture(ts, switcherText, 'WorkspaceSwitcher.tsx')({
    react,
    'react-dom': { createPortal: (tree) => tree },
    'react/jsx-runtime': jsxRuntime,
    './Button': 'fixture-button',
    '@douyinfe/semi-ui/lib/es/input': 'fixture-input',
    '@douyinfe/semi-ui/lib/es/tag': 'fixture-tag',
    '@douyinfe/semi-icons': {},
    './viewportFloor': { DIALOG_FOCUSABLE: 'button', getViewportOverlayRoot: () => null, trapDialogTab: trapTab },
    './tabKeyboardNavigation': {},
    './operationApi': {},
    './workspaceClient': {},
    './WorkspaceMemberManager': { WorkspaceMemberManager: 'fixture-members' },
    './useWorkspaceActions': { useWorkspaceActions: () => ({ task: null, changeUserWorkspacePassword: writePassword }) },
  }, globals);
  const userWorkspaces = ['parent-a', 'parent-b'].map((key) => ({ key, name: key, passwordRequired: true }));
  return (requestScope, role = 'owner') => elements(WorkspaceSwitcher({
    userWorkspaces,
    activeUserWorkspaceKey: requestScope.userWorkspaceKey,
    workspaces,
    sandboxContext: { activeKey: requestScope.workspaceKey, requestScope },
    currentMember: { role },
  }));
}

function assertWorkspaceListAndPermissions() {
  const { react, render, reset } = createHookFixture();
  const workspaces = [
    { key: 'sandbox-a', name: '默认环境' },
    { key: 'sandbox-copy', name: '同级沙盒' },
    { key: 'sandbox-archived', name: '已归档沙盒', status: 'archived' },
  ];
  const scope = { userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' };
  const switcher = compileWorkspaceSwitcher({ ...react, useEffect: () => {} }, {}, { workspaces });
  const actionText = (nodes, text) => nodes.find(({ props }) =>
    [props.children].flat().some((child) => typeof child === 'string' && child.trim() === text));
  for (const role of ['owner', 'editor', 'viewer']) {
    reset();
    const draw = () => render(() => switcher(scope, role));
    draw().find(({ props }) => props['aria-haspopup'] === 'dialog').props.onClick();
    const list = draw();
    const sections = list.filter(({ props }) => props.className === 'workspace-switcher-section');
    assert.equal(sections.length, 1);
    const workspaceNames = elements(sections[0]).filter(({ type }) => type === 'strong').map(({ props }) => props.children);
    assert.deepEqual(workspaceNames, ['默认环境', '同级沙盒']);
    assert.equal(Boolean(actionText(list, '新建')), role !== 'viewer');
    const archive = list.filter(({ props }) => props['aria-label']?.startsWith('归档工作区 '));
    assert.deepEqual(archive.map(({ props }) => [props['aria-label'], props.disabled]), role === 'owner' ? [
      ['归档工作区 默认环境', true], ['归档工作区 同级沙盒', false],
    ] : []);
    actionText(list, '回收站').props.onClick();
    const lifecycle = draw().filter(({ props }) => /^(恢复|彻底删除)工作区 /.test(props['aria-label']));
    assert.deepEqual(lifecycle.map(({ props }) => props['aria-label']), role === 'owner' ? [
      '恢复工作区 已归档沙盒', '彻底删除工作区 已归档沙盒',
    ] : []);
  }
}

function assertWorkspacePopoverFocusLifecycle() {
  const { react, render } = createHookFixture();
  const listeners = new Set();
  const frames = new Map();
  const focused = [];
  const traps = [];
  const trigger = { contains: (node) => node === trigger, focus: () => focused.push('trigger') };
  const popoverChild = {};
  const popover = {
    contains: (node) => node === popoverChild,
    querySelector: (selector) => ({ focus: () => focused.push(selector === '.workspace-member-entry' ? 'member trigger' : 'popover') }),
  };
  const drawer = { contains: () => false, querySelector: () => ({ focus: () => focused.push('drawer') }) };
  const document = {
    activeElement: null,
    querySelector: () => drawer,
    addEventListener(event, listener) {
      assert.equal(event, 'pointerdown');
      listeners.add(listener);
    },
    removeEventListener(event, listener) {
      assert.equal(event, 'pointerdown');
      listeners.delete(listener);
    },
  };
  let frameCount = 0;
  const switcher = compileWorkspaceSwitcher(react, {
    document,
    Node: Object,
    requestAnimationFrame: (callback) => { frames.set(++frameCount, callback); return frameCount; },
    cancelAnimationFrame: (frame) => frames.delete(frame),
  }, { trapTab: (...args) => traps.push(args) });
  const draw = () => render(() => {
    const nodes = switcher({ userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' });
    const triggerButton = nodes.find(({ props }) => props['aria-haspopup'] === 'dialog');
    const dialog = nodes.find(({ props }) => props['aria-label'] === '工作区切换与管理');
    triggerButton.props.ref.current = trigger;
    if (dialog) dialog.props.ref.current = popover;
    return { triggerButton, dialog, memberControl: nodes.find(({ type }) => type === 'fixture-members') };
  });
  const runFrames = () => {
    const pending = [...frames.values()];
    frames.clear();
    pending.forEach((callback) => callback());
  };

  const closed = draw();
  assert.equal(listeners.size, 0);
  assert.equal(frames.size, 0);
  closed.triggerButton.props.onClick();
  draw();
  runFrames();
  assert.deepEqual(focused, ['popover']);
  assert.equal(listeners.size, 1);
  const [outsidePointer] = listeners;
  outsidePointer({ target: trigger });
  outsidePointer({ target: popoverChild });
  assert.ok(draw().dialog);
  outsidePointer({ target: {} });
  assert.equal(draw().dialog, undefined);
  assert.equal(listeners.size, 0);
  runFrames();
  assert.deepEqual(focused, ['popover', 'trigger']);

  closed.triggerButton.props.onClick();
  draw().memberControl.props.onOpenChange(true);
  const memberLayer = draw();
  runFrames();
  assert.equal(listeners.size, 0, 'The drawer must receive its own outside clicks.');
  assert.deepEqual(focused, ['popover', 'trigger', 'drawer']);
  const nativeTab = { key: 'Tab' };
  memberLayer.dialog.props.onKeyDown({ key: 'Tab', nativeEvent: nativeTab });
  assert.deepEqual(traps, [[nativeTab, drawer, true]]);

  memberLayer.memberControl.props.onOpenChange(false);
  const listLayer = draw();
  document.activeElement = popoverChild;
  runFrames();
  assert.deepEqual(focused, ['popover', 'trigger', 'drawer', 'member trigger']);
  listLayer.dialog.props.onKeyDown({ key: 'Tab', nativeEvent: nativeTab });
  assert.deepEqual(traps.at(-1), [nativeTab, popover, false]);
  assert.equal(listeners.size, 1);
  listLayer.memberControl.props.onOpenChange(true);
  const reopenedMember = draw();
  assert.equal(frames.size, 1);
  reopenedMember.triggerButton.props.onClick();
  draw();
  assert.equal(listeners.size, 0);
  assert.equal(frames.size, 0);
}

function assertWorkspaceFormOwnership() {
  const { react, render, reset } = createHookFixture();
  const writes = [];
  let childDropdownOpen = false;
  let role = 'owner';
  const memberDialog = { querySelector: () => childDropdownOpen ? {} : null };
  const switcher = compileWorkspaceSwitcher({ ...react, useEffect: () => {} }, {
    document: { querySelector: () => memberDialog },
    requestAnimationFrame: (callback) => callback(),
  }, { writePassword: (parent, password, confirmation) => writes.push([parent.key, password, confirmation]) });
  let requestScope = { userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' };
  const draw = () => render(() => switcher(requestScope, role));
  const labeled = (label) => draw().find(({ props }) => props['aria-label'] === label);
  const button = (text) => draw().find(({ props }) => props.children === text);
  const password = () => labeled('用户工作区密码');
  const confirmation = () => labeled('确认用户工作区密码');
  const memberManager = () => draw().find(({ type }) => type === 'fixture-members');
  const openSwitcher = () => draw().find(({ props }) => props['aria-haspopup'] === 'dialog').props.onClick();
  const pressEscape = () => {
    const events = [];
    labeled('工作区切换与管理').props.onKeyDown({
      key: 'Escape',
      preventDefault: () => events.push('prevent'),
      stopPropagation: () => events.push('stop'),
    });
    return events;
  };

  openSwitcher();
  button('修改当前工作区密码').props.onClick();
  password().props.onChange('fixture-draft-a');
  confirmation().props.onChange('fixture-draft-a');
  assert.equal(button('保存密码').props.disabled, false);

  requestScope = { ...requestScope, workspaceKey: 'sandbox-a-other' };
  draw();
  assert.equal(password()?.props.value, 'fixture-draft-a', 'A sandbox change must preserve its parent draft.');

  requestScope = { userWorkspaceKey: 'parent-b', workspaceKey: 'sandbox-b' };
  // The next draw observes any render-time reset queued by the scope change.
  draw();
  assert.equal(button('保存密码'), undefined, 'A parent change must close the stale password form.');
  assert.deepEqual(writes, []);

  button('修改当前工作区密码').props.onClick();
  assert.equal(password().props.value, '');
  password().props.onChange('fixture-draft-b');
  confirmation().props.onChange('fixture-mismatch');
  assert.equal(button('保存密码').props.disabled, true);
  confirmation().props.onChange('fixture-draft-b');
  const submit = button('保存密码');
  assert.equal(submit.props.disabled, false);
  submit.props.onClick();
  assert.deepEqual(writes, [['parent-b', 'fixture-draft-b', 'fixture-draft-b']]);

  reset();
  requestScope = { userWorkspaceKey: 'parent-a', workspaceKey: 'sandbox-a' };
  openSwitcher();
  assert.equal(memberManager().key, 'parent-a');
  memberManager().props.onOpenChange(true);
  assert.equal(memberManager().props.open, true);

  childDropdownOpen = true;
  assert.deepEqual(pressEscape(), [], 'The dropdown owns Escape while it is open.');
  assert.equal(memberManager().props.open, true);
  childDropdownOpen = false;
  assert.deepEqual(pressEscape(), ['prevent', 'stop']);
  assert.equal(memberManager().props.open, false);
  assert.deepEqual(pressEscape(), ['prevent', 'stop']);
  assert.equal(labeled('工作区切换与管理'), undefined);

  openSwitcher();
  memberManager().props.onOpenChange(true);
  requestScope = { ...requestScope, workspaceKey: 'sandbox-a-other' };
  draw();
  assert.equal(memberManager().props.open, true);
  requestScope = { userWorkspaceKey: 'parent-b', workspaceKey: 'sandbox-b' };
  draw();
  const nextManager = memberManager();
  assert.equal(nextManager.key, 'parent-b');
  assert.equal(nextManager.props.workspace.key, 'parent-b');
  assert.equal(nextManager.props.open, false);
  nextManager.props.onOpenChange(true);
  role = 'viewer';
  draw();
  assert.equal(memberManager(), undefined, 'Viewers cannot keep an owner-only member sheet open.');
}

async function assertMemberPanelReceiptOwnership() {
  const member = { memberKey: 'fixture-member', displayName: 'Fixture member', role: 'viewer', enabled: true };
  for (const settle of ['resolve', 'reject']) {
    const { react, render } = createHookFixture();
    const notifications = [], reads = [], writes = [];
    let open = false;
    const widgetImports = Object.fromEntries(['empty', 'input', 'select', 'sideSheet', 'tag'].map((name) =>
      [`@douyinfe/semi-ui/lib/es/${name}`, { default: { Option: 'option' }, __esModule: true }]));
    const { WorkspaceMemberManager } = compileTypeScriptFixture(ts, memberManagerText, 'WorkspaceMemberManager.tsx')({
      react, './Button': 'fixture-button', 'react/jsx-runtime': jsxRuntime,
      ...widgetImports, '@douyinfe/semi-icons': {}, '@douyinfe/semi-ui/lib/es/toast': { default: {
        success: (message) => notifications.push(message), error: (message) => notifications.push(message),
      }, __esModule: true },
      './workspaceApi': {
        fetchUserWorkspaceMembers: async (key) => { reads.push(key); return { members: [member] }; },
        saveUserWorkspaceMember: (key, draft) => new Promise((resolve, reject) => writes.push({ key, draft, resolve, reject })),
      },
    });
    const draw = () => elements(render(() => WorkspaceMemberManager({
      workspace: { key: 'parent-a' }, open, onOpenChange: (next) => { open = next; },
    })));
    const panel = draw().find(({ props }) => props.className === 'workspace-member-panel');
    panel.props.ref.current = {};
    draw().find(({ props }) => props.className?.includes('workspace-member-entry')).props.onClick();
    draw();
    await new Promise(setImmediate);
    draw().find(({ props }) => props.children === '编辑').props.onClick();
    draw().find(({ props }) => props.children === '保存成员').props.onClick();
    assert.deepEqual(writes.map(({ key, draft }) => [key, draft]), [['parent-a', {
      memberKey: member.memberKey, displayName: member.displayName, role: member.role, enabled: true,
    }]]);
    panel.props.ref.current = null;
    writes[0][settle](new Error('Synthetic settled old member request'));
    await new Promise(setImmediate);
    assert.deepEqual(reads, ['parent-a']);
    assert.deepEqual(notifications, []);
  }
}

for (const [rule, check] of [
  ['workspace-switcher-list-and-permissions', assertWorkspaceListAndPermissions],
  ['workspace-switcher-focus-lifecycle', assertWorkspacePopoverFocusLifecycle],
  ['workspace-switcher-form-ownership', assertWorkspaceFormOwnership],
  ['workspace-member-receipt-ownership', assertMemberPanelReceiptOwnership],
]) {
  try {
    await check();
  } catch (error) {
    findings.push({ rule, detail: String(error) });
  }
}
requirePattern(appText, /acceptWorkspaceScope\(userWorkspaceRegistry.activeUserWorkspaceKey, workspaceRegistry.activeWorkspaceKey, data.workspace\)[\s\S]*?setPayload\(data\)/,
  'validate-view-scope', 'Bootstrap registries and data must match this tab before rendering.');
// Run the real selector and request code twice with separate histories, as
// two browser documents with the same origin and localStorage.
{
  const ts = createRequire(import.meta.url)(path.join(root, 'frontend/node_modules/typescript/lib/typescript.js'));
  const prefs = new Map();
  const storage = { getItem: k => prefs.get(k) ?? null, setItem: (k, v) => prefs.set(k, v) };
  const tab = (state = null) => {
    const listeners = new Set();
    let applyPopState;
    const location = {
      href: 'http://fixture.invalid/?ui=studio', pathname: '/', hash: '',
      get search() { return new URL(this.href).search; },
      reload: () => listeners.forEach(run => run()),
    };
    const entries = [{ state, url: location.href }];
    let position = 0;
    const history = {
      get state() { return entries[position].state; },
      replaceState(s, _, url) {
        if (url) location.href = new URL(url, location.href).href;
        entries[position] = { state: structuredClone(s), url: location.href };
      },
      pushState(s, title, url) {
        entries.length = ++position;
        this.replaceState(s, title, url);
      },
      go(delta) {
        assert.ok(delta && entries[position + delta], 'must traverse to an existing history entry');
        position += delta;
        location.href = entries[position].url;
        applyPopState();
      },
    };
    const win = { history, location, setTimeout, clearTimeout, localStorage: storage, addEventListener: (type, fn) => {
      if (type === 'popstate') { applyPopState = fn; return; }
      assert.equal(type, 'beforeunload');
      listeners.add(fn);
    }};
    const load = (text, req) => {
      const out = {};
      const js = ts.transpileModule(text, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
      new Function('exports', 'require', 'window', 'fetch', js)(out, req, win, async (_, init) => init.headers);
      return out;
    };
    const client = load(storageText);
    const api = load(apiClientText, name => name === './workspaceClient' ? client : {});
    const requestScope = async () => {
      const headers = await api.request('/api/dashboard-modules', { method: 'POST' });
      return [headers.get('X-BI-User-Workspace-Key'), headers.get('X-BI-Workspace-Key')];
    };
    const accept = (user, key) => client.acceptWorkspaceScope(user, key, { key, userWorkspaceKey: user });
    const refs = [];
    let cursor;
    const react = {
      useEffect: fn => fn(), useLayoutEffect: fn => fn(),
      useState: init => [refs[cursor++] ??= init()],
      useRef: value => refs[cursor++] ??= { current: value },
    };
    const routeApi = load(read('frontend/src/appRoute.ts'), () => load(workspaceNavigationText));
    const sync = load(read('frontend/src/useAppRouteSync.ts'), name =>
      ({ react, 'react-dom': { flushSync: fn => fn() }, './workspaceClient': client, './appRoute': routeApi })[name] ?? { __esModule: true, default: { warning() {} } });
    const guard = appText.match(/function canSwitchPanel\(\) \{[\s\S]*?\n  \}/)[0];
    const canSwitch = new Function('panel', 'tableImportExitBlocked', 'Toast', guard + '\nreturn canSwitchPanel();');
    const navigate = (area, panel = null, dashboardDirty = false, moduleKey = '') => {
      cursor = 0;
      sync.useAppRouteSync({ enabled: true, dashboardDirty, route: { area, panel, moduleKey },
        onApplyRoute: () => canSwitch(panel, panel === 'tableImport', { warning() {} }) });
    };
    return { client, requestScope, accept, location, history, navigate, entries };
  };
  const a = tab(), b = tab();
  a.accept('user-main', 'main');
  b.accept('user-main', 'main');
  b.client.reloadInWorkspace('copy', 'other');
  const c = tab(b.history.state);
  c.accept('other', 'copy');
  assert.deepEqual(await a.requestScope(), ['user-main', 'main']);
  assert.deepEqual(await c.requestScope(), ['other', 'copy']);
  assert.deepEqual(await tab(a.history.state).requestScope(), ['user-main', 'main']);
  assert.deepEqual(await tab().requestScope(), ['other', 'copy']);
  // Both initial route normalization and subsequent in-app navigation must
  // preserve this tab's selection when another tab updated the preference.
  for (const area of ['views', 'dashboards']) {
    a.navigate(area);
    assert.deepEqual(await tab(a.history.state).requestScope(), ['user-main', 'main']);
  }
  a.navigate('jobs', 'tableImport');
  const importUrl = a.location.href;
  a.history.go(-1);
  assert.equal(a.location.href, importUrl, 'refusing to discard a batch must also restore the import URL');
  const importing = tab(a.history.state);
  importing.navigate('sources', 'tableImport', false, 'A');
  importing.navigate('sources', null, false, 'A');
  importing.navigate('sources', null, false, 'B');
  importing.navigate('sources', 'tableImport', false, 'B');
  const pending = importing.location.href;
  importing.history.go(-3);
  assert.equal(importing.location.href, pending, 'an unresolved import must retain its original source and mode');
  assert.deepEqual(await tab(a.history.state).requestScope(), ['user-main', 'main']);
  a.client.writeWorkspaceStorage('test', 'alpha');
  c.client.writeWorkspaceStorage('test', 'beta');
  assert.equal(a.client.readWorkspaceStorage('test'), 'alpha');
  assert.equal(c.client.readWorkspaceStorage('test'), 'beta');
  // Return to B in A → B → C → D. Block forward, back and a multi-entry
  // traversal while dirty, then check that all original entries still work.
  const guarded = tab(a.history.state);
  guarded.accept('user-main', 'main');
  for (const area of ['views', 'dashboards', 'sources', 'jobs']) guarded.navigate(area);
  const original = structuredClone(guarded.entries);
  guarded.history.go(-2);
  guarded.navigate('dashboards', null, true);
  for (const delta of [1, -1, 2]) {
    guarded.history.go(delta);
    assert.equal(guarded.location.href, original[1].url);
    assert.deepEqual(guarded.entries, original, 'a blocked navigation must preserve the entire history');
  }
  guarded.navigate('dashboards');
  guarded.history.go(-1);
  assert.equal(guarded.location.href, original[0].url);
  guarded.navigate('views');
  guarded.history.go(3);
  assert.equal(guarded.location.href, original[3].url);
  guarded.navigate('jobs');
  guarded.navigate('views');
  guarded.history.go(-4);
  // Identical route fields need no React update. The next click should push
  // a new entry, not replace the first 'views' entry.
  guarded.navigate('dashboards');
  assert.equal(guarded.entries.length, 2);
  assert.deepEqual(guarded.entries[0], original[0]);
  a.client.reloadInWorkspace('new');
  assert.deepEqual(a.history.state.biScope, ['user-main', 'new']);
  // Simulate cancel, continuing to edit, then a normal reload.
  assert.deepEqual(await a.requestScope(), ['user-main', 'main']);
  a.location.reload();
  assert.deepEqual(await tab(a.history.state).requestScope(), ['user-main', 'main']);
  assert.throws(() => a.client.acceptWorkspaceScope('user-main', 'main', {key: 'copy', userWorkspaceKey: 'user-main'}), a.client.WorkspaceSelectorError);
  assert.throws(() => a.accept('other', 'main'), a.client.WorkspaceSelectorError);
  await assert.rejects(tab({biScope: ['user-main', '']}).requestScope(), { code: 'WORKSPACE_SELECTOR_INVALID' });
  prefs.set('biActiveWorkspaceKey','invalid key');
  await assert.rejects(tab().requestScope(), { code: 'WORKSPACE_SELECTOR_INVALID' });
}

const payload = {
  ok: findings.length === 0,
  checked: [
    'frontend/src/workspaceClient.ts',
    'frontend/src/api.ts',
    'frontend/src/apiClient.ts',
    'frontend/src/workspaceSnapshotApi.ts',
    'frontend/src/WorkspaceRecoveryPanel.tsx',
    'frontend/src/TableImportPanel.tsx',
    'frontend/src/ViewSourceDialogs.tsx',
    'frontend/src/ConfigCodePanel.tsx',
    'frontend/src/WorkspaceSwitcher.tsx',
    'frontend/src/WorkspaceMemberManager.tsx',
    'frontend/src/AppPanelBody.tsx',
    'frontend/src/App.tsx',
  ],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
