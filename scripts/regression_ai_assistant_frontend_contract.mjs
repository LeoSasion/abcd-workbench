import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';
import { assertWebAgentExecution, assertWebAgentLifecycle } from './lib/web_agent_lifecycle_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const dashboardEditorPath = path.join(projectRoot, 'frontend/src/DashboardEditor.tsx');
const aiAssistantPanelPath = path.join(projectRoot, 'frontend/src/AiAssistantPanel.tsx');
const aiAssistantPromptComposerPath = path.join(projectRoot, 'frontend/src/AiAssistantPromptComposer.tsx');
const aiAssistantAnalysisStatusPath = path.join(projectRoot, 'frontend/src/AiAssistantAnalysisStatus.tsx');
const webAgentFailurePath = path.join(projectRoot, 'frontend/src/WebAgentFailure.tsx');
const analysisDefinitionPath = path.join(projectRoot, 'frontend/src/AnalysisDefinitionPanel.tsx');
const aiAssistantContextEvidencePath = path.join(projectRoot, 'frontend/src/AiAssistantContextEvidence.tsx');
const aiAssistantMatchSectionPath = path.join(projectRoot, 'frontend/src/AiAssistantMatchSection.tsx');
const widgetPath = path.join(projectRoot, 'frontend/src/DashboardWidgetCard.tsx');
const relationshipWidgetPath = path.join(projectRoot, 'frontend/src/DashboardRelationshipWidgetCard.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const agentActionModelPath = path.join(projectRoot, 'frontend/src/agentActionModel.ts');
const aiAssistantStatePath = path.join(projectRoot, 'frontend/src/aiAssistantState.ts');
const actionCardPath = path.join(projectRoot, 'frontend/src/AiAssistantOperationDraftCard.tsx');
const matchControlPath = path.join(projectRoot, 'frontend/src/AiAssistantDataMatchControl.tsx');
const historyPath = path.join(projectRoot, 'frontend/src/AiAssistantActionHistoryPanel.tsx');
const planSectionsPath = path.join(projectRoot, 'frontend/src/AiAssistantPlanSections.tsx');
const actionControllerPath = path.join(projectRoot, 'frontend/src/useAgentActionController.ts');
const webAgentRunsPath = path.join(projectRoot, 'frontend/src/useWebAgentRuns.ts');
const webAgentApiPath = path.join(projectRoot, 'frontend/src/webAgentApi.ts');
const typesPath = path.join(projectRoot, 'frontend/src/types.ts');
const requestHookPath = path.join(projectRoot, 'frontend/src/useLatestRequest.ts');
const serviceConnectionPath = path.join(projectRoot, 'frontend/src/useServiceConnection.ts');
const actionExecutorPath = path.join(projectRoot, 'frontend/src/agentActionExecutor.ts');
const dashboardActionExecutorPath = path.join(projectRoot, 'frontend/src/agentDashboardActionExecutor.ts');
const widgetPropertiesPath = path.join(projectRoot, 'frontend/src/DashboardWidgetPropertiesPanel.tsx');
const widgetChromePath = path.join(projectRoot, 'frontend/src/DashboardWidgetCardChrome.tsx');
const dashboardModelPath = path.join(projectRoot, 'frontend/src/dashboardModel.ts');
const appText = fs.readFileSync(appPath, 'utf8');
const dashboardEditorText = fs.readFileSync(dashboardEditorPath, 'utf8');
const aiAssistantPanelImplementationText = fs.readFileSync(aiAssistantPanelPath, 'utf8');
const aiAssistantPromptComposerText = fs.readFileSync(aiAssistantPromptComposerPath, 'utf8');
const aiAssistantAnalysisStatusText = fs.readFileSync(aiAssistantAnalysisStatusPath, 'utf8');
const webAgentFailureText = fs.readFileSync(webAgentFailurePath, 'utf8');
const analysisDefinitionText = fs.readFileSync(analysisDefinitionPath, 'utf8');
const aiAssistantContextEvidenceText = fs.readFileSync(aiAssistantContextEvidencePath, 'utf8');
const aiAssistantMatchSectionText = fs.readFileSync(aiAssistantMatchSectionPath, 'utf8');
const widgetText = fs.readFileSync(widgetPath, 'utf8');
const relationshipWidgetText = fs.readFileSync(relationshipWidgetPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const agentActionModelText = fs.readFileSync(agentActionModelPath, 'utf8');
const aiAssistantStateText = fs.readFileSync(aiAssistantStatePath, 'utf8');
const actionCardText = fs.readFileSync(actionCardPath, 'utf8');
const matchControlText = fs.readFileSync(matchControlPath, 'utf8');
const historyText = fs.readFileSync(historyPath, 'utf8');
const planSectionsText = fs.readFileSync(planSectionsPath, 'utf8');
const actionControllerText = fs.readFileSync(actionControllerPath, 'utf8');
const webAgentRunsText = fs.readFileSync(webAgentRunsPath, 'utf8');
const webAgentApiText = fs.readFileSync(webAgentApiPath, 'utf8');
const typesText = fs.readFileSync(typesPath, 'utf8');
const requestHookText = fs.readFileSync(requestHookPath, 'utf8');
const serviceConnectionText = fs.readFileSync(serviceConnectionPath, 'utf8');
const actionExecutorText = fs.readFileSync(actionExecutorPath, 'utf8');
const dashboardActionExecutorText = fs.readFileSync(dashboardActionExecutorPath, 'utf8');
const widgetPropertiesText = fs.readFileSync(widgetPropertiesPath, 'utf8');
const widgetChromeText = fs.readFileSync(widgetChromePath, 'utf8');
const dashboardModelText = fs.readFileSync(dashboardModelPath, 'utf8');
const widgetActionsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardWidgetActions.ts'), 'utf8');
const dashboardText = `${widgetText}\n${relationshipWidgetText}\n${dashboardEditorText}\n${appText}\n${actionExecutorText}\n${dashboardActionExecutorText}`;
const findings = [];
const requirePattern = createPatternRequirement(findings);

const runAgentActionSection = `${actionExecutorText}\n${dashboardActionExecutorText}`;

requirePattern(
  requestHookText,
  /function useLatestRequest\([^)]*\)[\s\S]*?leaseRef[\s\S]*?const cancel = useCallback[\s\S]*?const begin = useCallback[\s\S]*?const isCurrent = useCallback[\s\S]*?const finish = useCallback[\s\S]*?useEffect\(\(\) => cancel/,
  'latest-request-hook-incomplete',
  'The shared latest-request hook should own cancellation, request identity, stale guards, finishing, and unmount cleanup.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /const webAgentRuns = useWebAgentRuns\(requestScope\)[\s\S]*?const busy = webAgentRuns\.busy[\s\S]*?onBusyChange\(busy\)[\s\S]*?return \(\) => onBusyChange\(false\)/,
  'ai-assistant-panel-change-cleanup-missing',
  'Unmounting the AI assistant should use the persistent WebAgent run flow and clear shell busy state.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${webAgentRunsText}\n${webAgentApiText}`,
  /async function runAsk[\s\S]*?webAgentRuns\.start\([\s\S]*?const start = useCallback[\s\S]*?createWebAgentRun\(payload, options\)[\s\S]*?export async function createWebAgentRun\([\s\S]*?requestOptions/,
  'ai-assistant-run-missing-request-lifecycle',
  'runAsk should use the persistent WebAgent run flow and propagate its AbortSignal.',
);
requirePattern(
  webAgentRunsText,
  /const poll = useCallback[\s\S]*?options\.signal\.throwIfAborted\(\)[\s\S]*?fetchWebAgentRun\(current\.runKey, sequence, options\)[\s\S]*?options\.signal\.throwIfAborted\(\)[\s\S]*?assignRun\(current\)/,
  'ai-assistant-success-missing-stale-guard',
  'AI assistant polling should abort stale work before accepting a newer run result.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /const isAbortError[\s\S]*?catch \(error\) \{[\s\S]*?if \(isAbortError\(error\) \|\| !isCurrent\(\)\) return null;[\s\S]*?Toast\.error/,
  'ai-assistant-error-missing-stale-guard',
  'AI assistant error handling should not toast for aborted or stale requests.',
);
requirePattern(
  webAgentRunsText,
  /useEffect\(\(\) => \(\) => stopPolling\(true\)[\s\S]*?busy: Boolean\(run && !isTerminalOperationStatus\(run\.status\)\)/,
  'ai-assistant-finally-missing-current-guard',
  'AI assistant busy state should derive from the current persisted run and polling must stop on unmount.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /FAILED_AGENT_RUN_STATUSES = new Set\(\['failed', 'timed-out'\]\)[\s\S]*?isTerminalOperationStatus\(item\.status\)/,
  'ai-assistant-timeout-terminal-contract-incomplete',
  'The panel should treat timed-out as a terminal failed outcome for restored history and results.',
);
requirePattern(
  aiAssistantStateText,
  /biWebAgentDurableEventRequests[\s\S]*?DurableWebAgentEventIdentity[\s\S]*?sessionKey: string[\s\S]*?workflowKey: string[\s\S]*?actionKey: string[\s\S]*?eventType: DurableWebAgentEventType[\s\S]*?readStoredDurableWebAgentEventRequests[\s\S]*?acquireDurableWebAgentEventRequestId[\s\S]*?normalized\.sessionKey, normalized\.workflowKey, normalized\.actionKey, normalized\.eventType[\s\S]*?encodeURIComponent[\s\S]*?encodedScope\(scope\)[\s\S]*?if \(existing\) return existing[\s\S]*?if \(storedRequestId\)[\s\S]*?writeStoredDurableWebAgentEventRequests[\s\S]*?settleDurableWebAgentEventRequest/,
  'web-agent-durable-event-identity-missing',
  'Confirm/action-result request IDs must persist for the same scoped session, workflow, action, and event until terminal settlement.',
);
requirePattern(
  aiAssistantStateText,
  /encodeURIComponent\(scope\.userWorkspaceKey\)[\s\S]*?encodeURIComponent\(scope\.workspaceKey\)[\s\S]*?:v2:\$\{encodedScope\(scope\)\}[\s\S]*?readWebAgentState\('biAgentAskKeepSession', scope\)[\s\S]*?readWebAgentState\('biAgentActionLog', scope\)/,
  'web-agent-browser-state-double-scope-missing',
  'Browser-retained WebAgent preferences and logs must use a versioned user-workspace plus workspace key.',
);
if (/readWorkspaceStorage|writeWorkspaceStorage|record\.undoAction|record\.undoneAt/.test(aiAssistantStateText)) {
  findings.push({
    code: 'web-agent-legacy-or-undo-state-remains',
    detail: 'Legacy workspace-only storage and locally persisted undo payloads must be ignored fail-closed.',
  });
}
requirePattern(
  aiAssistantStateText,
  /newDurableWebAgentEventRequestId[\s\S]*?crypto\?\.randomUUID\?\.\(\)[\s\S]*?writeStoredDurableWebAgentEventRequests\(\{ \.\.\.storedRequests, \[identityKey\]: requestId \}, scope\)[\s\S]*?remainingRequests[\s\S]*?storedRequestId !== normalizedRequestId/,
  'web-agent-durable-event-storage-lifecycle-missing',
  'A durable event ID must survive reload but be removed from the double-scoped store after terminal settlement.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${webAgentRunsText}`,
  /confirmWebAgentAction[\s\S]*?webAgentRuns\.startDurable\([\s\S]*?eventType: 'confirm-action'[\s\S]*?reportWebAgentActionResult[\s\S]*?webAgentRuns\.startDurable\([\s\S]*?eventType: 'action-result'[\s\S]*?responseUnknown[\s\S]*?createWebAgentRun\(payload, options\)[\s\S]*?function startDurable[\s\S]*?acquireDurableWebAgentEventRequestId\([\s\S]*?requestScope\)[\s\S]*?await start\(\{ \.\.\.event, requestId \}\)[\s\S]*?isTerminalOperationStatus\(outcome\.run\.status\)[\s\S]*?settleDurableWebAgentEventRequest\(requestId, requestScope\)/,
  'web-agent-durable-event-replay-missing',
  'Unknown confirm/action-result POST outcomes must replay the same stored request ID and release it only after a terminal run is observed.',
);
requirePattern(
  `${webAgentApiText}\n${aiAssistantPanelImplementationText}`,
  /hasCompleteWebAgentAncestry[\s\S]*?selectWebAgentRunForRestore[\s\S]*?currentRunAnchored[\s\S]*?restoreAnchorRunKey[\s\S]*?!currentRunAnchored && !hasCompleteWebAgentAncestry\(currentRun, candidatesByKey\)\) return null[\s\S]*?sessionWorkflowKey[\s\S]*?rawCurrentRun\.workflowKey !== sessionWorkflowKey\) return null[\s\S]*?currentWorkflowKey !== snapshotWorkflow\) return null[\s\S]*?lineageWorkflowKey[\s\S]*?lineageRuns[\s\S]*?isActiveOperationStatus\(run\.status\)[\s\S]*?if \(activeRun\) return activeRun[\s\S]*?referencedRunKeys[\s\S]*?!referencedRunKeys\.has\(run\.runKey\)[\s\S]*?selectWebAgentRunForRestore\(agentSession, recentRuns\)/,
  'web-agent-reload-lineage-selection-missing',
  'Reload recovery must lock the authoritative workflow before selecting its latest active run or legal terminal leaf.',
);
try {
  const ts = createRequire(webAgentApiPath)('typescript');
  const { outputText } = ts.transpileModule(webAgentApiText, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const apiClient = { isObject: (value) => Boolean(value && typeof value === 'object' && !Array.isArray(value)) };
  const statusSource = fs.readFileSync(path.join(projectRoot, 'frontend/src/operationStatus.ts'), 'utf8');
  const compiledStatus = ts.transpileModule(statusSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const operationStatus = {};
  Function('exports', compiledStatus)(operationStatus);
  const exports = {};
  Function('require', 'exports', outputText)((specifier) => {
    if (specifier === './operationStatus') return operationStatus;
    if (specifier === './apiClient') return apiClient;
    throw new Error('Unexpected WebAgent API dependency: ' + specifier);
  }, exports);
  const { isTerminalOperationStatus } = operationStatus;
  const { selectWebAgentRunForRestore: selectRun } = exports;
  for (const status of ['succeeded', 'failed', 'canceled', 'timed-out']) {
    if (!isTerminalOperationStatus(status)) throw new Error(status + ' must be terminal');
  }
  for (const status of ['queued', 'running', 'canceling', 'unknown', ['succeeded'], null]) {
    if (isTerminalOperationStatus(status)) throw new Error(JSON.stringify(status) + ' must not be terminal');
  }
  const makeRun = (runKey, workflowKey, status, updatedAt, previousRunKey = '') => ({
    runKey,
    requestId: `request-${runKey}`,
    sessionKey: 'session-1',
    workflowKey,
    status,
    createdAt: updatedAt,
    updatedAt,
    request: previousRunKey
      ? { eventType: 'confirm-action', previousRunKey, workflowState: { workflowKey } }
      : { eventType: 'start-request', workflowState: { workflowKey } },
    result: { workflow: { workflowKey } },
  });
  const runs = [
    makeRun('a-root', 'workflow-a', 'succeeded', '2026-08-27T10:00:00'),
    makeRun('a-active', 'workflow-a', 'running', '2026-08-27T10:01:00', 'a-root'),
    makeRun('b-root', 'workflow-b', 'succeeded', '2026-08-27T10:02:00'),
    makeRun('b-active-newer', 'workflow-b', 'running', '2026-08-27T10:03:00', 'b-root'),
  ];
  const session = {
    sessionKey: 'session-1',
    workflowKey: 'workflow-a',
    currentRunKey: 'a-root',
    snapshot: { workflow: { workflowKey: 'workflow-a' } },
  };
  if (selectRun(session, runs)?.runKey !== 'a-active') {
    throw new Error('newer active run from another workflow escaped the authoritative lineage');
  }
  if (selectRun({ ...session, currentRunKey: 'b-root' }, runs) !== null) {
    throw new Error('cross-workflow currentRunKey did not fail closed');
  }
  if (selectRun({ ...session, workflowKey: '' }, runs)?.runKey !== 'a-active') {
    throw new Error('consistent current/snapshot workflow fallback was not restored');
  }
  if (selectRun({ ...session, workflowKey: '', snapshot: { workflow: { workflowKey: 'workflow-b' } } }, runs) !== null) {
    throw new Error('inconsistent current/snapshot workflow fallback did not fail closed');
  }
  const terminalRuns = [
    makeRun('a-root', 'workflow-a', 'succeeded', '2026-08-27T10:00:00'),
    makeRun('a-terminal-middle', 'workflow-a', 'succeeded', '2026-08-27T10:01:00', 'a-root'),
    makeRun('a-terminal-leaf', 'workflow-a', 'succeeded', '2026-08-27T10:02:00', 'a-terminal-middle'),
    makeRun('b-root', 'workflow-b', 'succeeded', '2026-08-27T10:03:00'),
    makeRun('b-active-newer', 'workflow-b', 'running', '2026-08-27T10:04:00', 'b-root'),
  ];
  if (selectRun(session, terminalRuns)?.runKey !== 'a-terminal-leaf') {
    throw new Error('stale currentRunKey won over the latest terminal lineage leaf');
  }
  const invalidStatusRuns = [
    ...terminalRuns,
    makeRun('a-array-active', 'workflow-a', ['running'], '2026-08-27T10:05:00', 'a-root'),
    makeRun('a-array-terminal', 'workflow-a', ['succeeded'], '2026-08-27T10:06:00', 'a-root'),
    makeRun('a-unknown', 'workflow-a', 'unknown', '2026-08-27T10:07:00', 'a-root'),
  ];
  if (selectRun(session, invalidStatusRuns)?.runKey !== 'a-terminal-leaf') {
    throw new Error('a malformed or unknown status was treated as an active or terminal run');
  }
  const orphanTerminalRuns = [
    ...terminalRuns,
    makeRun('a-orphan-terminal', 'workflow-a', 'succeeded', '2026-08-27T10:05:00', 'missing-parent'),
  ];
  if (selectRun(session, orphanTerminalRuns)?.runKey !== 'a-terminal-leaf') {
    throw new Error('terminal orphan with a missing parent escaped the authoritative currentRunKey lineage');
  }
  const orphanActiveRuns = [
    ...terminalRuns,
    makeRun('a-orphan-active', 'workflow-a', 'running', '2026-08-27T10:06:00', 'missing-parent'),
  ];
  if (selectRun(session, orphanActiveRuns)?.runKey !== 'a-terminal-leaf') {
    throw new Error('active orphan with a missing parent escaped the authoritative currentRunKey lineage');
  }
  if (selectRun({ ...session, currentRunKey: 'missing-current' }, terminalRuns) !== null) {
    throw new Error('missing authoritative currentRunKey did not fail closed');
  }
  const missingParentCurrent = makeRun(
    'missing-parent-current',
    'workflow-a',
    'succeeded',
    '2026-08-27T10:07:00',
    'missing-parent',
  );
  if (selectRun(
    { ...session, currentRunKey: missingParentCurrent.runKey },
    [missingParentCurrent],
  ) !== null) {
    throw new Error('authoritative current run with a missing parent did not fail closed');
  }
  const truncatedSession = {
    ...session,
    currentRunKey: missingParentCurrent.runKey,
    restoreAnchorRunKey: missingParentCurrent.runKey,
  };
  if (selectRun(truncatedSession, [missingParentCurrent])?.runKey !== missingParentCurrent.runKey) {
    throw new Error('server-validated current run did not restore across a truncated recent-run window');
  }
  if (selectRun({
    ...truncatedSession,
    restoreAnchorRunKey: 'different-run',
  }, [missingParentCurrent]) !== null) {
    throw new Error('mismatched server restore anchor did not fail closed');
  }
} catch (error) {
  findings.push({
    code: 'web-agent-reload-cross-workflow-active-selected',
    detail: `Restore must stay inside the authoritative workflow even when another workflow has a newer active run: ${error instanceof Error ? error.message : String(error)}`,
  });
}
const sessionRestoreStart = aiAssistantPanelImplementationText.indexOf("void fetchWebAgentSession({ requestScope, signal: lease.controller.signal }).then");
const sessionRestoreEnd = aiAssistantPanelImplementationText.indexOf('}).catch((error)', sessionRestoreStart);
const sessionRestoreSource = sessionRestoreStart >= 0 && sessionRestoreEnd > sessionRestoreStart
  ? aiAssistantPanelImplementationText.slice(sessionRestoreStart, sessionRestoreEnd)
  : '';
const restoreSelectionIndex = sessionRestoreSource.indexOf(
  'const activeRun = selectWebAgentRunForRestore(agentSession, recentRuns);',
);
const draftHydrationIndex = sessionRestoreSource.indexOf('hydrateSessionDraft(snapshot);');
const invalidRestoreGuardIndex = sessionRestoreSource.indexOf('if (!activeRun) return;', restoreSelectionIndex);
const snapshotHydrationIndex = sessionRestoreSource.indexOf('hydrateSnapshot(snapshot);', restoreSelectionIndex);
const runRestoreIndex = sessionRestoreSource.indexOf('webAgentRuns.restore(activeRun)', snapshotHydrationIndex);
if (
  draftHydrationIndex < 0
  || restoreSelectionIndex <= draftHydrationIndex
  || invalidRestoreGuardIndex <= restoreSelectionIndex
  || snapshotHydrationIndex <= invalidRestoreGuardIndex
  || runRestoreIndex <= snapshotHydrationIndex
) {
  findings.push({
    code: 'web-agent-untrusted-session-snapshot-hydrated',
    detail: 'The UI must restore the non-executable session draft before run selection, while keeping result hydration behind authoritative lineage validation.',
  });
}
requirePattern(
  sessionRestoreSource,
  /await webAgentRuns\.restore\(activeRun\)[\s\S]*?if \(!active\(\)\) return;[\s\S]*?status === 'succeeded' && request\.eventType === 'action-result'[\s\S]*?setActionResult\(getVerifiedAgentActionResult\(outcome\.run\.result,[\s\S]*?String\(request\.actionKey/,
  'web-agent-session-verified-action-result-missing',
  'A restored action result must display only the selected current-scope run through the shared trusted receipt selector.',
);
const draftHydratorStart = aiAssistantPanelImplementationText.indexOf('const hydrateSessionDraft =');
const resultHydratorStart = aiAssistantPanelImplementationText.indexOf('const hydrateSnapshot =', draftHydratorStart);
const draftHydratorSource = draftHydratorStart >= 0 && resultHydratorStart > draftHydratorStart
  ? aiAssistantPanelImplementationText.slice(draftHydratorStart, resultHydratorStart)
  : '';
if (!/snapshot\.prompt[\s\S]*?snapshot\.selection[\s\S]*?setResult\(null\)[\s\S]*?setMatchConfirmed\(false\)[\s\S]*?setMatchHidden\(false\)[\s\S]*?resetActions\(\)/.test(draftHydratorSource)
    || /snapshot\.result|actionStates|actionResult/.test(draftHydratorSource)) {
  findings.push({
    code: 'web-agent-session-draft-hydration-unsafe',
    detail: 'A keep-session record without a restorable run must recover only prompt/selection draft state and must drop persisted result/action authority.',
  });
}
if (/recentRuns\.find\(\(item\) => item\.runKey === agentSession\.currentRunKey\)[\s\S]*?\?\?[\s\S]*?isTerminalOperationStatus/.test(aiAssistantPanelImplementationText)) {
  findings.push({
    code: 'web-agent-reload-prefers-stale-current-run',
    detail: 'Reload recovery must not unconditionally restore a stale session currentRunKey before newer active or descendant runs.',
  });
}
requirePattern(
  aiAssistantAnalysisStatusText,
  /WebAgentFailure[\s\S]*?failurePanel[\s\S]*?if \(!result\) return failurePanel/,
  'ai-assistant-timeout-feedback-missing',
  'WebAgent timeout feedback should remain visible even when no partial analysis result exists.',
);
requirePattern(
  webAgentFailureText,
  /timed-out[\s\S]*?role="alert"[\s\S]*?任务执行超时[\s\S]*?重新分析/,
  'ai-assistant-timeout-alert-missing',
  'Timed-out WebAgent runs should render a persistent retryable alert.',
);
requirePattern(
  webAgentApiText,
  /\/api\/web-agent\/runs[\s\S]*?\/api\/web-agent\/runs\/\$\{encodeURIComponent\(runKey\)\}[\s\S]*?\/cancel[\s\S]*?\/api\/web-agent\/session/,
  'web-agent-api-routes-missing',
  'WebAgent run and session requests should use the dedicated /api/web-agent routes.',
);
if (/\/api\/agent-(?:ask|runs|session)/.test(`${apiText}\n${webAgentApiText}`)) {
  findings.push({
    code: 'legacy-agent-api-route-remains',
    detail: 'The frontend must not retain compatibility calls to /api/agent-ask, /api/agent-runs, or /api/agent-session.',
  });
}
requirePattern(
  typesText,
  /interface WebAgentContextReceipt[\s\S]*?agentIdentity[\s\S]*?contextDigest[\s\S]*?coreSemantics[\s\S]*?domainPack[\s\S]*?providerKey[\s\S]*?packKey[\s\S]*?resourceDigest/,
  'web-agent-context-receipt-type-missing',
  'WebAgent context receipts should expose auditable core semantics and domain-pack provenance.',
);
requirePattern(
  aiAssistantContextEvidenceText,
  /webAgentContextReceipt[\s\S]*?WebAgent 上下文[\s\S]*?上下文回执记录/,
  'web-agent-context-evidence-missing',
  'The analysis evidence area should display the WebAgent context receipt.',
);
for (const marker of ['providerKey', 'version', 'contextDigest', '公共语义（未启用领域增强包）']) {
  if (!aiAssistantContextEvidenceText.includes(marker)) {
    findings.push({
      code: 'web-agent-context-evidence-incomplete',
      detail: `WebAgent context evidence should include "${marker}".`,
    });
  }
}
requirePattern(
  aiAssistantPanelImplementationText,
  /hydrateSnapshot[\s\S]*?snapshot\.result[\s\S]*?buildSessionSnapshot[\s\S]*?result: overrides\.result[\s\S]*?adoptWebAgentOutcome[\s\S]*?webAgentContextReceipt/,
  'web-agent-context-receipt-session-loss',
  'Session snapshot and run adoption should preserve WebAgent context receipts.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /import \{ AiAssistantAnalysisStatus \}[\s\S]*?import \{ AiAssistantMatchSection \}[\s\S]*?import \{ AiAssistantPromptComposer \}[\s\S]*?<AiAssistantPromptComposer[\s\S]*?<AiAssistantAnalysisStatus[\s\S]*?<AiAssistantMatchSection/,
  'ai-assistant-panel-child-boundaries-missing',
  'The AI assistant coordinator should delegate prompt, analysis status, and match rendering to focused child modules.',
);
for (const marker of ['agent-prompt-card', 'agent-result-hero', 'agent-match-section']) {
  if (aiAssistantPanelImplementationText.includes(marker)) {
    findings.push({
      code: 'ai-assistant-panel-child-markup-reinlined',
      detail: `AiAssistantPanel should not inline child-owned markup marker "${marker}".`,
    });
  }
}
requirePattern(
  aiAssistantPromptComposerText,
  /agent-session-toggle[\s\S]*?id="agent-prompt-input"[\s\S]*?ctrlKey \|\| event\.metaKey[\s\S]*?event\.key === 'Enter'[\s\S]*?操作记录[\s\S]*?清空会话[\s\S]*?生成分析计划/,
  'ai-assistant-prompt-composer-contract-incomplete',
  'AiAssistantPromptComposer should own session persistence, accessible prompt entry, keyboard submit, history, clear, and submit controls.',
);
requirePattern(
  aiAssistantAnalysisStatusText,
  /busy && !result[\s\S]*?正在识别需求[\s\S]*?agent-result-hero[\s\S]*?agent-ask-progress[\s\S]*?执行结果[\s\S]*?打开看板[\s\S]*?收起/,
  'ai-assistant-analysis-status-contract-incomplete',
  'AiAssistantAnalysisStatus should own initial loading, result summary, update progress, and completed action feedback.',
);
requirePattern(
  `${aiAssistantAnalysisStatusText}\n${aiAssistantContextEvidenceText}`,
  /businessContextReceipt[\s\S]*?chartRecommendationReceipt[\s\S]*?agent-context-evidence[\s\S]*?分析依据[\s\S]*?业务知识[\s\S]*?图表能力[\s\S]*?已降级为/,
  'ai-assistant-analysis-evidence-missing',
  'AI results should expose matched business knowledge and chart fallback reasons instead of keeping receipts backend-only.',
);
requirePattern(
  aiAssistantMatchSectionText,
  /agent-match-section[\s\S]*?复合关联 \/ 字段映射[\s\S]*?relationshipMatch\.leftTable[\s\S]*?左连接[\s\S]*?relationshipMatch\.rightTable[\s\S]*?全部字段同时满足[\s\S]*?relationshipMappings\.map[\s\S]*?右表限定[\s\S]*?AiAssistantDataMatchControl[\s\S]*?\+ 新建仪表盘[\s\S]*?确认匹配并继续[\s\S]*?等待确认匹配/,
  'ai-assistant-match-section-contract-incomplete',
  'AiAssistantMatchSection should own composite-association mappings, editable field selection, dashboard choice, and the confirmation gate.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${aiAssistantMatchSectionText}\n${matchControlText}`,
  /businessScopeCandidates[\s\S]*?业务口径[\s\S]*?全部条件同时满足：[\s\S]*?matchedRows[\s\S]*?置信度[\s\S]*?reason/,
  'ai-assistant-business-scope-choice-missing',
  'The match gate should expose selectable business definitions, evidence, confidence, and reasoning.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /function buildWebAgentSelection[\s\S]*?businessScopeKey: currentBusinessScopeKey[\s\S]*?confirmSelection[\s\S]*?selection: structuredSelection/,
  'ai-assistant-business-scope-confirmation-missing',
  'The selected business definition should be preserved in the structured confirmed selection.',
);
requirePattern(
  actionCardText,
  /function AiAssistantOperationDraftCard[\s\S]*?agent-operation-title-row[\s\S]*?confirming[\s\S]*?agent-run-button/,
  'ai-assistant-operation-draft-card-missing',
  'AI assistant should render recommended actions as unified operation draft cards with confirmable action buttons.',
);
requirePattern(
  actionCardText,
  /确认执行/,
  'ai-assistant-operation-confirm-label-missing',
  'AI assistant warning/danger operation cards should expose an explicit confirm execution label.',
);
requirePattern(
  actionControllerText,
  /command\.risk === 'warning' \|\| command\.risk === 'danger'[\s\S]*?!actionStates\[stateKey\]\?\.confirming[\s\S]*?\[stateKey\]: \{ \.\.\.current\[stateKey\], confirming: true \}[\s\S]*?请再次点击确认执行/,
  'ai-assistant-action-second-click-confirmation-missing',
  'Warning and danger operation cards should require a second click before executing.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /useAgentActionController\(\{[\s\S]*?onRunAction,[\s\S]*?onConfirmAction: confirmWebAgentAction,[\s\S]*?onReportActionResult: reportWebAgentActionResult,[\s\S]*?\}\)/,
  'ai-assistant-action-controller-boundary-missing',
  'AiAssistantPanel should delegate action state, history, confirmation, and execution to the focused controller.',
);
if (/const \[actionStates, setActionStates\]|const \[actionKey, setActionKey\]|readStoredAgentActionLog/.test(aiAssistantPanelImplementationText)) {
  findings.push({
    code: 'ai-assistant-action-state-reinlined',
    detail: 'AiAssistantPanel should not own action execution state or persisted action history.',
  });
}
requirePattern(
  actionExecutorText,
  /if \(kind === 'copy-view'\)[\s\S]*?createTableView\([\s\S]*?createdBy:[\s\S]*?agentManaged:/,
  'ai-assistant-copy-view-web-action-missing',
  'Web AI actions should support confirmed copy-view drafts through the table-view API.',
);
requirePattern(
  actionExecutorText,
  /if \(kind === 'save-relationship'\)[\s\S]*?saveRelationshipConfig\(/,
  'ai-assistant-save-relationship-web-action-missing',
  'Web AI actions should support confirmed save-relationship drafts through the relationship API.',
);
requirePattern(
  actionExecutorText,
  /if \(kind === 'create-index'\)[\s\S]*?createRecommendedIndex\(/,
  'ai-assistant-create-index-web-action-missing',
  'Web AI actions should support confirmed create-index drafts through the index API.',
);
requirePattern(
  dashboardActionExecutorText,
  /if \(kind === 'delete-dashboard'\)[\s\S]*?updateDashboardConfig\(dashboardKey,\s*\{\s*action:\s*'delete',\s*expectedDashboardRevision: targetDashboard\.templateRevision \?\? ''\s*\}/,
  'ai-assistant-delete-dashboard-web-action-missing',
  'Web AI actions should support confirmed delete-dashboard drafts through the dashboard API.',
);
requirePattern(
  appText,
  /async function runAgentAction\(action: AgentCommandAction\)[\s\S]*?await import\('\.\/agentActionExecutor'\)[\s\S]*?executeAgentAction\(action,/,
  'ai-assistant-action-executor-not-lazy-loaded',
  'App should defer the AI action executor until an operation is actually executed.',
);
try {
  const source = dashboardActionExecutorText.match(/function resolveDashboardMutationState\([\s\S]*?\n\}/)?.[0]
    ?.replace(/function resolveDashboardMutationState\([\s\S]*?\) \{/, 'function resolveDashboardMutationState(context, dashboardKey) {');
  if (!source || !/executeAgentAction\(action, \{[\s\S]*?dashboardDirty,/.test(appText)) {
    throw new Error('缺少看板草稿状态');
  }
  const resolve = Function('restoreDashboardState', source + '\nreturn resolveDashboardMutationState;')(
    (payload, key) => payload[key],
  );
  const ctx = { activeDashboardKey: 'a', dashboardDirty: true, payload: { a: { widgets: [] }, b: { widgets: [{ id: 'old' }] } } };
  for (const key of ['a', 'b']) {
    let blocked = false;
    try { resolve(ctx, key); } catch (error) { blocked = error.message.includes('未保存'); }
    if (!blocked) throw new Error('插入组件可能覆盖当前看板的草稿');
  }
  const saved = resolve({ ...ctx, dashboardDirty: false }, 'b');
  if (saved.preserveWidgetIds.join() !== 'old'
      || (dashboardActionExecutorText.match(/preserveWidgetIds: state\.preserveWidgetIds/g) || []).length !== 1
      || (dashboardActionExecutorText.match(/await persistDashboardAction\(context, targetDashboard, state,/g) || []).length !== 2) {
    throw new Error('单卡和批量插入都须保留目标看板的已有组件');
  }
} catch (error) {
  findings.push({ code: 'ai-assistant-dashboard-draft-or-preservation', detail: error.message });
}
for (const parserName of ['readCliOption', 'readCliOptionValues', 'tokenizeCliCommand', 'readCliArgs', 'readCliArg']) {
  if (agentActionModelText.includes(parserName)) {
    findings.push({
      code: 'ai-assistant-cli-parser-still-present',
      detail: `agentActionModel must consume backend actions instead of parsing CLI strings (${parserName}).`,
    });
  }
}
requirePattern(
  agentActionModelText,
  /command\.executable === false[\s\S]*?command\.action\?\.kind[\s\S]*?command\.risk === 'warning' \|\| command\.risk === 'danger'/,
  'ai-assistant-backend-action-policy-missing',
  'The frontend should consume backend executable, action, and risk fields without reconstructing policy from CLI text.',
);
try {
  const source = agentActionModelText.match(/export function getAgentCommandActionKey\([\s\S]*?\n\}/)?.[0]
    ?.replace(/export function getAgentCommandActionKey\(command: AgentCommandCard\): string/, 'function getAgentCommandActionKey(command)');
  if (!source) throw new Error('action key source not found');
  const getActionKey = Function(`${source}; return getAgentCommandActionKey;`)();
  const shape = { kind: 'create-index', tableKey: 'orders', field: 'id', name: 'idx_orders_id' };
  const first = { title: '重复同构动作', action: { ...shape, id: 'server-action-1', operationKey: 'shared-operation' } };
  const second = { title: first.title, action: { ...shape, id: 'server-action-2', operationKey: 'shared-operation' } };
  const operationOnly = { title: first.title, action: { ...shape, operationKey: 'server-operation-3' } };
  if (getActionKey(first) !== 'server-action-1' || getActionKey(first) === getActionKey(second)
      || getActionKey(operationOnly) !== 'server-operation-3') {
    throw new Error('server action identity is not preferred');
  }
} catch (error) {
  findings.push({
    code: 'ai-assistant-duplicate-action-key-collision',
    detail: `Repeated structurally identical server actions must retain independent action state: ${error instanceof Error ? error.message : String(error)}`,
  });
}
try {
  const source = agentActionModelText.match(/export function getVerifiedAgentActionResult\([\s\S]*?\n\}/)?.[0]
    ?.replace(
      /export function getVerifiedAgentActionResult\([\s\S]*?\): AgentActionExecutionResult \{/,
      'function getVerifiedAgentActionResult(runResult, actionKey, actionKind) {',
    );
  if (!source) throw new Error('trusted action result source not found');
  const getTrustedResult = Function(`${source}; return getVerifiedAgentActionResult;`)();
  const failedRun = {
    status: 'succeeded',
    result: {
      actionExecutions: {
        'action-1': {
          status: 'completed',
          actionKind: 'insert-widget',
          result: { widgetId: 'client-forged-widget' },
          verificationReceipt: { status: 'failed', reason: 'persisted delta mismatch' },
        },
      },
    },
  };
  let rejected = false;
  try {
    if (failedRun.status !== 'succeeded') throw new Error('run failed');
    getTrustedResult(failedRun.result, 'action-1', 'insert-widget');
  } catch (error) {
    rejected = /\u53ef\u80fd\u5df2\u63d0\u4ea4\u4f46\u9a8c\u8bc1\u5931\u8d25/.test(String(error?.message || error));
  }
  if (!rejected) throw new Error('succeeded run with failed verifier was accepted');

  const trustedReceipt = { status: 'verified', reason: 'persisted state matched' };
  const trusted = getTrustedResult({
    actionExecutions: {
      'action-1': {
        status: 'completed',
        actionKind: 'insert-widget',
        result: {
          title: '\u670d\u52a1\u7aef\u53ef\u4fe1\u7ed3\u679c',
          dashboardKey: 'dashboard-server',
          widgetId: 'widget-server',
          undoAction: { kind: 'restore-dashboard-snapshot' },
          openAction: { kind: 'delete-dashboard' },
          analysisReceipt: { receiptKey: 'client-fake' },
        },
        analysisReceipt: { receiptKey: 'receipt-server', definitionDigest: 'sha256:trusted' },
        verificationReceipt: trustedReceipt,
        message: 'verified',
      },
    },
  }, 'action-1', 'insert-widget');
  if (trusted.widgetId !== 'widget-server'
      || trusted.analysisReceipt?.receiptKey !== 'receipt-server'
      || trusted.verificationReceipt !== trustedReceipt
      || 'undoAction' in trusted
      || 'openAction' in trusted) {
    throw new Error('controller result was not reduced to server-trusted data');
  }
} catch (error) {
  findings.push({
    code: 'ai-assistant-unverified-or-client-result-accepted',
    detail: `Only a completed, verified server action result may reach UI/history: ${error instanceof Error ? error.message : String(error)}`,
  });
}
requirePattern(
  aiAssistantPanelImplementationText,
  /outcome\.run\.status !== 'succeeded'[\s\S]*?getVerifiedAgentActionResult\(outcome\.run\.result, actionKey, actionKind\)[\s\S]*?return trustedActionResult/,
  'ai-assistant-server-verification-gate-missing',
  'A succeeded run alone must not resolve an action report without its verified server result.',
);
requirePattern(
  actionControllerText,
  /adoptTrustedActionResult[\s\S]*?rememberAction\(command, trustedResult\)[\s\S]*?if \(!isCurrent\(\)\) return;[\s\S]*?setActionResult\(trustedResult\)[\s\S]*?\[stateKey\]: completed \? \{ result: trustedResult \} : \{\}[\s\S]*?Toast\.success\(trustedResult\.title[\s\S]*?rejectUnverifiedActionResult[\s\S]*?setActionResult\(null\)[\s\S]*?\[stateKey\]: \{\}[\s\S]*?\u53ef\u80fd\u5df2\u63d0\u4ea4[\s\S]*?recoverAndAdoptTrustedResult[\s\S]*?onReportActionResult\(command, stateKey, null, executionError\)[\s\S]*?adoptTrustedActionResult\(command, stateKey, commandAction, trustedResult\)/,
  'ai-assistant-trusted-result-adoption-missing',
  'UI, completion state, toast, and history must adopt only a trusted result returned by action-result verification.',
);
requirePattern(
  actionControllerText,
  /nextResult = await onRunAction\(commandAction\)[\s\S]*?catch \(error\)[\s\S]*?recoverAndAdoptTrustedResult\(command, stateKey, commandAction, executionError\)[\s\S]*?if \(!nextResult\)[\s\S]*?recoverAndAdoptTrustedResult\(command, stateKey, commandAction, missingResult\)/,
  'ai-assistant-unknown-business-result-not-recovered',
  'A committed business POST with an unknown response or no local result must adopt a later verified server result.',
);
try {
  const source = actionControllerText.match(/  async function recoverAndAdoptTrustedResult\([\s\S]*?\n  \}/)?.[0]
    ?.replace(
      /async function recoverAndAdoptTrustedResult\([\s\S]*?\n  \) \{/,
      'async function recoverAndAdoptTrustedResult(command, stateKey, commandAction, executionError) {',
    );
  if (!source) throw new Error('recovery source not found');
  const createRecovery = (report, adopt, reject) => Function(
    'onReportActionResult', 'adoptTrustedActionResult', 'rejectUnverifiedActionResult',
    `${source}; return recoverAndAdoptTrustedResult;`,
  )(report, adopt, reject);
  const command = { action: { kind: 'insert-widget' } };
  const networkError = new Error('network response unknown after commit');
  const trusted = { title: 'server verified', detail: 'persisted', verificationReceipt: { status: 'verified' } };
  let reportedArgs = null;
  let adoptedArgs = null;
  let rejected = false;
  const recoverCommitted = createRecovery(
    async (...args) => { reportedArgs = args; return trusted; },
    (...args) => { adoptedArgs = args; },
    () => { rejected = true; },
  );
  await recoverCommitted(command, 'action-1', command.action, networkError);
  if (reportedArgs?.[2] !== null || reportedArgs?.[3] !== networkError
      || adoptedArgs?.[3] !== trusted || rejected) {
    throw new Error('verified result after unknown committed POST was not adopted');
  }
  const verifierError = new Error('\u64cd\u4f5c\u53ef\u80fd\u5df2\u63d0\u4ea4\u4f46\u9a8c\u8bc1\u5931\u8d25');
  let falselyAdopted = false;
  let rejectedError = null;
  const recoverUnverified = createRecovery(
    async () => { throw verifierError; },
    () => { falselyAdopted = true; },
    (_stateKey, error) => { rejectedError = error; },
  );
  await recoverUnverified(command, 'action-1', command.action, networkError);
  if (falselyAdopted || rejectedError !== verifierError) {
    throw new Error('unverified recovery was accepted');
  }
} catch (error) {
  findings.push({
    code: 'ai-assistant-unknown-commit-recovery-broken',
    detail: `Network-unknown committed actions must adopt only the later verified server result: ${error instanceof Error ? error.message : String(error)}`,
  });
}
const buildSessionSnapshotSection = aiAssistantPanelImplementationText
  .match(/function buildSessionSnapshot\([\s\S]*?\n  \}/)?.[0] ?? '';
if (/actionStates|actionResult/.test(buildSessionSnapshotSection)
    || !/hydrateSessionDraft[\s\S]*?resetActions\(\)/.test(aiAssistantPanelImplementationText)) {
  findings.push({
    code: 'ai-assistant-untrusted-action-result-restored',
    detail: 'Legacy session action state/results must be dropped instead of restored as trusted executable state.',
  });
}
if (/restoreActions|onUndo|undoAction|undoneAt/.test(`${actionControllerText}\n${historyText}`)) {
  findings.push({
    code: 'ai-assistant-local-undo-authority-remains',
    detail: 'Action history must not restore results or expose locally persisted undo authority.',
  });
}
requirePattern(
  runAgentActionSection,
  /const metricFormulaText = String\(action\.metricFormulaText \?\? ''\)\.trim\(\)[\s\S]*?measure: metricFormulaText \? undefined : measure \|\| undefined[\s\S]*?metricFormulaText: metricFormulaText \|\| undefined[\s\S]*?metricFormulaName: metricFormulaText \? metricFormulaName \|\| title : undefined/,
  'ai-assistant-insert-widget-formula-config-missing',
  'Web AI insert-widget actions should carry widget-local metric formulas and clear ordinary measure binding.',
);
requirePattern(
  runAgentActionSection,
  /metricFormulaDraftPrompt: metricFormulaText \? metricFormulaDraftPrompt \|\| title : undefined[\s\S]*?decimalPlaces: Number\.isFinite\(decimalPlaces\)/,
  'ai-assistant-insert-widget-formula-prompt-format-missing',
  'Web AI insert-widget formula actions should keep the formula prompt and decimal-place formatting.',
);
requirePattern(
  agentActionModelText,
  /metricFormulaText[\s\S]*?metricFormulaName[\s\S]*?自定义公式/,
  'ai-assistant-insert-widget-formula-card-summary-missing',
  'AI operation draft cards should describe widget-local metric formulas as custom formulas.',
);
requirePattern(
  agentActionModelText,
  /duplicateCount > 0[\s\S]*?actionLabel: duplicateCount > 0 \? '定位已有组件' : '打开看板'/,
  'ai-assistant-duplicate-locate-label-missing',
  'Duplicate widget actions should make locating the existing component the primary action.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /const nextPrompt = \(options\.prompt \?\? prompt\)\.trim\(\)[\s\S]*?prompt: eventType === 'start-request' \? nextPrompt : undefined[\s\S]*?selection: options\.selection/,
  'ai-assistant-original-prompt-not-preserved',
  'Match confirmation should send a structured selection without replacing the visible user prompt.',
);
requirePattern(
  actionCardText,
  /agent-technical-details[\s\S]*?<summary>技术详情<\/summary>[\s\S]*?<code>\{command\.command\}<\/code>/,
  'ai-assistant-command-technical-details-missing',
  'CLI implementation details should be collapsed behind a technical details disclosure.',
);
requirePattern(
  appText,
  /const \[editMode, setEditMode\] = useState\(false\)/,
  'dashboard-default-view-mode-missing',
  'Dashboards should open in view mode by default.',
);
requirePattern(
  `${actionControllerText}\n${appText}\n${dashboardActionExecutorText}`,
  /openActionResult[\s\S]*?verificationReceipt\?\.status !== 'verified'[\s\S]*?kind: 'open-dashboard'[\s\S]*?editMode: false[\s\S]*?kind: 'open-source'[\s\S]*?normalizeAgentActionForReadOnly\(openAction\)[\s\S]*?restore-dashboard-snapshot'\) throw new Error/,
  'ai-assistant-trusted-read-only-result-navigation-missing',
  'Opening an action result must derive a read-only allowlisted navigation from a server-verified result and reject local snapshot restore.',
);
if (/nextResult\.openAction|onRunAction\(entry\.undoAction\)|restoreDashboardSnapshot\(|buildUndoAction\(/.test(`${actionControllerText}\n${dashboardActionExecutorText}`)) {
  findings.push({
    code: 'ai-assistant-client-action-capability-remains',
    detail: 'Client result/openAction and localStorage undo payloads must never become executable capabilities.',
  });
}
requirePattern(
  actionExecutorText,
  /const dashboardResult = await executeAgentDashboardAction\(action, \{ \.\.\.context, runMutation \}\)[\s\S]*?dashboardResult !== undefined/,
  'ai-assistant-dashboard-action-delegation-missing',
  'The primary action executor should delegate dashboard-only actions to the dedicated executor.',
);
requirePattern(
  `${agentActionModelText}\n${actionExecutorText}\n${dashboardActionExecutorText}`,
  /export function normalizeAgentRelationshipDefinition[\s\S]*?normalizeAgentRelationshipDefinition\(action\)[\s\S]*?normalizeAgentRelationshipDefinition\(raw\)/,
  'ai-assistant-relationship-action-normalizer-not-shared',
  'Relationship saves and relationship-backed widgets should share one action normalizer.',
);
requirePattern(
  `${actionControllerText}\n${planSectionsText}`,
  /export type AgentActionState[\s\S]*?busy\?: boolean[\s\S]*?confirming\?: boolean[\s\S]*?result\?: AgentActionExecutionResult[\s\S]*?\[stateKey\]: completed \? \{ result: trustedResult \} : \{\}[\s\S]*?\[stateKey\]: \{ \.\.\.current\[stateKey\], busy: true[\s\S]*?busy=\{actionState\?\.busy === true\}[\s\S]*?completedResult=\{actionState\?\.result\}/,
  'ai-assistant-operation-card-state-not-independent',
  'Each AI operation draft should retain its own confirmation and completion result when another draft runs.',
);
requirePattern(
  dashboardEditorText,
  /dragConfig=\{\{[\s\S]*?enabled: effectiveEditMode[\s\S]*?handle: '\.widget-card'[\s\S]*?cancel: '\.semi-button, button, input, textarea, select'/,
  'dashboard-widget-drag-surface-too-narrow',
  'Editable manual and AI widgets should share a full-card drag surface while interactive controls stay excluded.',
);
function createReconnectHarness() {
  const ts = createRequire(serviceConnectionPath)('typescript');
  const compiled = ts.transpileModule(serviceConnectionText, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true },
  }).outputText;
  const slots = [];
  const probes = [];
  const toasts = [];
  const browserEvents = new Map();
  const timers = new Set();
  let refreshes = 0;
  let refresh = async () => true;
  let unmounted = false;
  let index = 0;
  const nextSlot = () => slots[index] ?? (slots[index] = {});
  function useRef(current) {
    const slot = nextSlot();
    index++;
    return slot.ref ??= { current };
  }
  function useEffect(setup, deps) {
    const slot = nextSlot();
    index++;
    if (slot.deps?.length === deps.length && deps.every((value, i) => Object.is(value, slot.deps[i]))) return;
    slot.cleanup?.();
    slot.deps = deps;
    slot.cleanup = setup();
  }
  const react = {
    useRef,
    useEffect,
    useLayoutEffect: useEffect,
    useCallback: (callback) => callback,
    useState: (initial) => {
      const slot = nextSlot();
      index++;
      if (!Object.hasOwn(slot, 'state')) slot.state = typeof initial === 'function' ? initial() : initial;
      return [slot.state, (value) => {
        assert.equal(unmounted, false, 'an unmounted connection must not update state');
        slot.state = typeof value === 'function' ? value(slot.state) : value;
      }];
    },
  };
  const add = (name, callback) => browserEvents.set(name, callback);
  const remove = (name) => browserEvents.delete(name);
  const window = {
    navigator: { onLine: true },
    addEventListener: add, removeEventListener: remove,
    setInterval: () => { const timer = {}; timers.add(timer); return timer; },
    clearInterval: (timer) => timers.delete(timer),
  };
  const document = { visibilityState: 'visible', addEventListener: add, removeEventListener: remove };
  const modules = {
    react,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: {
      success: () => toasts.push('success'),
      warning: () => toasts.push('warning'),
    } },
    './systemApi': {
      fetchSystemStatus: () => new Promise((resolve, reject) => { probes.push({ resolve, reject }); }),
    },
  };
  const exports = {};
  new Function('require', 'exports', 'window', 'document', compiled)((name) => {
    assert.ok(Object.hasOwn(modules, name), 'Unexpected reconnect dependency: ' + name);
    return modules[name];
  }, exports, window, document);
  const refreshData = () => { refreshes++; return refresh(); };
  function render(suspended = false) {
    index = 0;
    return exports.useServiceConnection({ enabled: true, suspended, refreshData });
  }
  function disconnect() {
    render();
    browserEvents.get('offline')();
    assert.equal(render().state, 'disconnected');
  }
  function changeVisibility(visibilityState) {
    document.visibilityState = visibilityState;
    browserEvents.get('visibilitychange')();
  }
  function unmount() {
    unmounted = true;
    slots.forEach((slot) => slot.cleanup?.());
  }
  return {
    render, disconnect, changeVisibility, unmount, probes, toasts, timers,
    setRefresh: (next) => { refresh = next; },
    refreshCount: () => refreshes,
  };
}

async function assertReconnectInterleavings() {
  const paused = createReconnectHarness();
  paused.disconnect();
  const automatic = paused.render().retry();
  assert.equal(paused.probes.length, 1);
  assert.equal(paused.render(true).state, 'disconnected');
  assert.equal(paused.timers.size, 0);
  await paused.render(true).retry(true);
  assert.equal(paused.probes.length, 1, 'an in-flight probe is still single-flight');
  paused.probes[0].resolve();
  await automatic;
  assert.equal(paused.refreshCount(), 0, 'a late automatic probe must not refresh a suspended workspace');
  assert.equal(paused.render(true).state, 'disconnected', 'the skipped refresh has not recovered the workspace');
  assert.deepEqual(paused.toasts, []);

  const resumed = paused.render().retry();
  assert.equal(paused.probes.length, 2, 'the skipped probe must release the in-flight slot');
  paused.probes[1].resolve();
  await resumed;
  assert.equal(paused.refreshCount(), 1);
  assert.equal(paused.render().state, 'connected');

  const manual = createReconnectHarness();
  manual.disconnect();
  const explicit = manual.render(true).retry(true);
  assert.equal(manual.render(true).state, 'reconnecting');
  manual.probes[0].resolve();
  await explicit;
  assert.equal(manual.refreshCount(), 1, 'explicit retry can refresh during suspension');
  assert.equal(manual.render(true).state, 'connected');
  assert.deepEqual(manual.toasts, ['success']);

  const failedManual = createReconnectHarness();
  failedManual.disconnect();
  failedManual.setRefresh(async () => { throw new Error('fixture refresh failed'); });
  const explicitFailure = failedManual.render(true).retry(true);
  failedManual.probes[0].resolve();
  await explicitFailure;
  assert.equal(failedManual.refreshCount(), 1);
  assert.equal(failedManual.render(true).state, 'disconnected');
  assert.deepEqual(failedManual.toasts, ['warning']);

  for (const shouldFail of [false, true]) {
    const refreshing = createReconnectHarness();
    refreshing.disconnect();
    let finishRefresh;
    refreshing.setRefresh(() => new Promise((resolve, reject) => {
      finishRefresh = shouldFail ? () => reject(new Error('fixture refresh failed')) : () => resolve(true);
    }));
    const inFlight = refreshing.render().retry();
    refreshing.probes[0].resolve();
    await Promise.resolve();
    assert.equal(refreshing.refreshCount(), 1);
    refreshing.render(true);
    finishRefresh();
    await inFlight;
    assert.equal(refreshing.render(true).state, shouldFail ? 'disconnected' : 'connected');
    assert.deepEqual(refreshing.toasts, shouldFail ? [] : ['success']);
  }

  for (const explicit of [false, true]) {
    const superseded = createReconnectHarness();
    superseded.disconnect();
    superseded.setRefresh(async () => false);
    const skipped = superseded.render().retry(explicit);
    superseded.probes[0].resolve();
    await skipped;
    assert.equal(superseded.render().state, 'disconnected');
    assert.deepEqual(superseded.toasts, []);
    superseded.setRefresh(async () => true);
    const replacement = superseded.render().retry();
    superseded.probes[1].resolve();
    await replacement;
    assert.equal(superseded.render().state, 'connected');
    assert.deepEqual(superseded.toasts, ['success']);
  }

  const visible = createReconnectHarness();
  visible.render();
  visible.changeVisibility('hidden');
  visible.render();
  assert.equal(visible.timers.size, 0);
  visible.render(true);
  visible.changeVisibility('visible');
  assert.equal(visible.probes.length, 0);
  visible.render();
  const failure = visible.render().retry();
  visible.probes[0].reject(new Error('fixture probe failed'));
  await failure;
  assert.equal(visible.render().state, 'connected', 'one online status failure must not report an outage');
  const afterUnmount = visible.render().retry();
  visible.unmount();
  visible.probes[1].resolve();
  await afterUnmount;
  assert.equal(visible.refreshCount(), 0);
  assert.equal(visible.timers.size, 0);
  assert.deepEqual(visible.toasts, []);
}

try {
  await assertReconnectInterleavings();
} catch (error) {
  findings.push({ rule: 'service-reconnect-interleaving-regressed', detail: String(error) });
}

requirePattern(
  serviceConnectionText,
  /const \[state, setState\][\s\S]*?const \[retryAttempt, setRetryAttempt\][\s\S]*?2000 \* \(2 \*\* retryAttempt\)/,
  'service-reconnect-state-missing',
  'The product shell should retry service connections with backoff and refresh after recovery.',
);
requirePattern(
  serviceConnectionText,
  /failureCountRef[\s\S]*?probeInFlightRef[\s\S]*?failureCountRef\.current >= 2/,
  'service-reconnect-transient-failure-guard-missing',
  'A busy long-running request should not be reported as a service outage after one failed probe.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${appText}\n${serviceConnectionText}`,
  /onBusyChange\(busy\)[\s\S]*?suspended: agentRequestBusy[\s\S]*?if \(!enabled \|\| suspended \|\| !pageVisible\) return undefined/,
  'service-probe-not-paused-for-ai-assistant-request',
  'Health polling should pause while the local service is processing a long AI request.',
);
requirePattern(
  serviceConnectionText,
  /服务已恢复，数据已重新加载/,
  'service-reconnect-success-feedback-missing',
  'Service recovery should refresh data and tell the user that the connection recovered.',
);
requirePattern(
  runAgentActionSection,
  /getWidgetSemanticKey\(widget\) === getWidgetSemanticKey\(nextWidget\)[\s\S]*?action\.allowDuplicates !== true/,
  'ai-assistant-browser-widget-idempotency-missing',
  'Browser execution should block semantic duplicate widgets unless the user explicitly allows a duplicate.',
);
requirePattern(
  aiAssistantPromptComposerText,
  /id="agent-prompt-input"[\s\S]*?htmlFor="agent-prompt-input"|htmlFor="agent-prompt-input"[\s\S]*?id="agent-prompt-input"/,
  'ai-assistant-prompt-label-missing',
  'The AI prompt textarea should have an explicit label association.',
);
requirePattern(
  matchControlText,
  /field \? '匹配字段' : '匹配数据表'[\s\S]*?aria-label="匹配字段"/,
  'ai-assistant-match-table-field-controls-missing',
  'Match correction should expose separate accessible table and field controls.',
);
requirePattern(
  matchControlText,
  /multiField[\s\S]*?字段（可多选）[\s\S]*?type="checkbox"[\s\S]*?currentFieldValues/,
  'ai-assistant-match-multi-field-control-missing',
  'Multi-field intents should expose checkbox selection while single-field intents keep one field value.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /referencedFields[\s\S]*?multiField = referencedFields\.length > 1[\s\S]*?defaultFieldValues[\s\S]*?referencedFields\.map[\s\S]*?fieldIds: currentFieldValues/,
  'ai-assistant-match-multi-field-default-missing',
  'Explicitly referenced fields should become the default editable multi-field selection.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /const semanticQueryPlan = result\?\.semanticQueryPlan[\s\S]*?<AiAssistantPlanSections[\s\S]*?semanticPlan=\{semanticQueryPlan\}/,
  'ai-assistant-semantic-query-plan-not-forwarded',
  'The AI assistant should forward the deterministic semantic query plan to the confirmed plan view.',
);
requirePattern(
  planSectionsText,
  /semanticPlan[\s\S]*?data-testid="agent-semantic-query-plan"[\s\S]*?语义校验[\s\S]*?查看字段与关系依据/,
  'ai-assistant-semantic-query-plan-not-rendered',
  'The confirmed plan should render semantic status with field and relationship evidence behind disclosure.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /SEMANTIC_GATED_ACTION_KINDS[\s\S]*?semanticQueryPlan[\s\S]*?!semanticQueryPlan\.autoExecutable[\s\S]*?return ['"][^'"]+['"]/,
  'ai-assistant-semantic-action-defense-missing',
  'Cached or stale data actions should remain locked when the semantic plan is not executable.',
);
requirePattern(
  planSectionsText,
  /needs-executor[\s\S]*?单表或一跳/,
  'ai-assistant-semantic-gate-recovery-ui-missing',
  'A blocked semantic plan should explain the current execution boundary.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /resumeAfterActionKinds[\s\S]*?eventType: 'action-result'[\s\S]*?execution: \{[\s\S]*?resumePlanning/,
  'ai-assistant-semantic-repair-auto-resume-missing',
  'A successful relationship repair should ask WebAgent to resume the confirmed analysis plan.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${aiAssistantMatchSectionText}`,
  /fieldCandidates\.filter[\s\S]*?candidate\.tableKey[\s\S]*?currentTableValue[\s\S]*?AiAssistantDataMatchControl/,
  'ai-assistant-match-fields-not-scoped-to-table',
  'Changing the matched table should rebuild the field choices for that table.',
);
requirePattern(
  `${aiAssistantPanelImplementationText}\n${aiAssistantMatchSectionText}`,
  /relationshipMatchMappings[\s\S]*?hasCompositeRelationshipMatch[\s\S]*?复合关联 \/ 字段映射[\s\S]*?relationshipMatch\.leftTable[\s\S]*?左连接[\s\S]*?relationshipMatch\.rightTable[\s\S]*?全部字段同时满足[\s\S]*?relationshipMappings\.map[\s\S]*?右表限定/,
  'ai-assistant-composite-relationship-match-missing',
  'Composite-association intents should show two tables, every mapping, the all-fields conjunction, and the right-side filter before confirmation.',
);
requirePattern(
  aiAssistantPanelImplementationText,
  /if \(hasCompositeRelationshipMatch\) return '订单退款口径验收看板'[\s\S]*?onCreated: \(dashboardKey\)[\s\S]*?dashboardKey, dirty: true/,
  'ai-assistant-composite-dashboard-create-not-reused',
  'AI new-dashboard selection should reuse the existing dialog, prefill the refund acceptance name, and select the created dashboard.',
);
requirePattern(
  runAgentActionSection,
  /relationFilters[\s\S]*?preAggregation[\s\S]*?saveRelationshipConfig[\s\S]*?function normalizeRelationshipAction[\s\S]*?dataMode: type === 'text' \? undefined : relationship \? 'relationship' : 'table'/,
  'ai-assistant-composite-relationship-action-incomplete',
  'AI assistant execution should persist relation filters and pre-aggregation and support relationship-backed widgets.',
);
requirePattern(
  agentActionModelText,
  /normalizeAgentRelationshipAggregation[\s\S]*?match-rate[\s\S]*?normalizeAgentAggregation/,
  'ai-assistant-match-rate-aggregation-normalizer-missing',
  'Relationship-backed AI actions should preserve the generic match-rate aggregation instead of coercing it to sum.',
);
requirePattern(
  agentActionModelText,
  /normalizeAgentAggregation[\s\S]*?replace\('_', '-'\)[\s\S]*?count-distinct/,
  'ai-assistant-count-distinct-aggregation-normalizer-missing',
  'AI widget actions should preserve both count-distinct and count_distinct instead of coercing them to sum.',
);
requirePattern(
  dashboardText,
  /aggregation === 'match-rate'[\s\S]*?rightFilterAfterJoin[\s\S]*?筛选后左表行[\s\S]*?全部左表行[\s\S]*?匹配行数[\s\S]*?分母行数[\s\S]*?relationship\?\.aggregation === 'match-rate' \? 'avg'/,
  'ai-assistant-match-rate-widget-rendering-missing',
  'Match rates must expose the active denominator, matched counts, and percentage decimals.',
);
requirePattern(
  aiAssistantAnalysisStatusText,
  /AnalysisDefinitionPanel[\s\S]*?result\.analysisDefinition[\s\S]*?actionResult\?\.analysisReceipt/,
  'ai-assistant-analysis-definition-ui-missing',
  'Confirmed AI analysis should render the shared definition with the latest execution receipt.',
);
requirePattern(
  analysisDefinitionText,
  /本次分析口径[\s\S]*?role="alert"[\s\S]*?查看完整口径/,
  'ai-assistant-analysis-definition-disclosure-missing',
  'The definition panel should provide progressive disclosure and an accessible blocker state.',
);
requirePattern(
  widgetPropertiesText,
  /AnalysisDefinitionPanel[\s\S]*?compact[\s\S]*?selectedWidget\.analysisReceipt/,
  'dashboard-analysis-definition-inspector-missing',
  'The dashboard inspector should reuse the compact analysis definition panel.',
);
requirePattern(
  widgetChromeText,
  /口径已变更[\s\S]*?widget-analysis-badge/,
  'dashboard-analysis-status-badge-missing',
  'Dashboard cards should expose a compact analysis receipt status.',
);
requirePattern(
  `${dashboardModelText}\n${widgetActionsText}`,
  /invalidateWidgetAnalysisReceipt[\s\S]*?status: 'stale'[\s\S]*?function updateWidget[\s\S]*?invalidateWidgetAnalysisReceipt/,
  'dashboard-analysis-receipt-lifecycle-missing',
  'Semantic widget edits should invalidate the prior analysis receipt.',
);
requirePattern(
  `${historyText}\n${actionControllerText}`,
  /analysisReceiptKey[\s\S]*?analysisDefinitionDigest[\s\S]*?trustedResult[\s\S]*?rememberAction\(command, trustedResult\)/,
  'ai-assistant-analysis-history-receipt-missing',
  'AI action history should persist the executed receipt key and definition digest.',
);
requirePattern(
  `${relationshipWidgetText}\n${dashboardActionExecutorText}`,
  /minimumGroupCount[\s\S]*?至少[\s\S]*?minimumGroupCount/,
  'ai-assistant-match-rate-minimum-sample-missing',
  'Refund-rate rankings should preserve and explain their minimum group sample size.',
);

try {
  await assertWebAgentLifecycle(projectRoot);
  await assertWebAgentExecution(projectRoot);
} catch (error) {
  findings.push({ code: 'web-agent-scoped-lifecycle-regression', detail: String(error) });
}

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    app: 'frontend/src/App.tsx',
    widgetActions: 'frontend/src/useDashboardWidgetActions.ts',
    dashboardEditor: 'frontend/src/DashboardEditor.tsx',
    panel: 'frontend/src/AiAssistantPanel.tsx',
    promptComposer: 'frontend/src/AiAssistantPromptComposer.tsx',
    analysisStatus: 'frontend/src/AiAssistantAnalysisStatus.tsx',
    analysisDefinition: 'frontend/src/AnalysisDefinitionPanel.tsx',
    matchSection: 'frontend/src/AiAssistantMatchSection.tsx',
    widget: 'frontend/src/DashboardWidgetCard.tsx',
    relationshipWidget: 'frontend/src/DashboardRelationshipWidgetCard.tsx',
    agentActionModel: 'frontend/src/agentActionModel.ts',
    aiAssistantState: 'frontend/src/aiAssistantState.ts',
    actionCard: 'frontend/src/AiAssistantOperationDraftCard.tsx',
    matchControl: 'frontend/src/AiAssistantDataMatchControl.tsx',
    history: 'frontend/src/AiAssistantActionHistoryPanel.tsx',
    planSections: 'frontend/src/AiAssistantPlanSections.tsx',
    actionController: 'frontend/src/useAgentActionController.ts',
    webAgentRuns: 'frontend/src/useWebAgentRuns.ts',
    webAgentApi: 'frontend/src/webAgentApi.ts',
    requestHook: 'frontend/src/useLatestRequest.ts',
    serviceConnection: 'frontend/src/useServiceConnection.ts',
    actionExecutor: 'frontend/src/agentActionExecutor.ts',
    dashboardActionExecutor: 'frontend/src/agentDashboardActionExecutor.ts',
    widgetProperties: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
    widgetChrome: 'frontend/src/DashboardWidgetCardChrome.tsx',
    dashboardModel: 'frontend/src/dashboardModel.ts',
  },
  signalApiFunctions: ['createWebAgentRun', 'fetchWebAgentRun'],
  formulaActionChecks: ['insert-widget metricFormulaText', 'operation draft custom formula summary'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
