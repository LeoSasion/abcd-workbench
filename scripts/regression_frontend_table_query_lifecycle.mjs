import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';
import { createPatternForbidder, createPatternRequirement } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const appLazyModulesPath = path.join(projectRoot, 'frontend/src/appLazyModules.tsx');
const dashboardEditorPath = path.join(projectRoot, 'frontend/src/DashboardEditor.tsx');
const drilldownPath = path.join(projectRoot, 'frontend/src/DashboardDrilldownPanel.tsx');
const widgetPath = path.join(projectRoot, 'frontend/src/DashboardWidgetCard.tsx');
const relationshipWidgetPath = path.join(projectRoot, 'frontend/src/DashboardRelationshipWidgetCard.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const sourceApiPath = path.join(projectRoot, 'frontend/src/sourceApi.ts');
const hookPath = path.join(projectRoot, 'frontend/src/useTableQueryResult.ts');
const operationApiPath = path.join(projectRoot, 'frontend/src/operationApi.ts');
const operationHookPath = path.join(projectRoot, 'frontend/src/useOperationRequest.ts');
const latestRequestPath = path.join(projectRoot, 'frontend/src/useLatestRequest.ts');
const operationFeedbackPath = path.join(projectRoot, 'frontend/src/OperationFeedback.tsx');
const sourcePath = path.join(projectRoot, 'frontend/src/SourceWorkspace.tsx');
const appText = fs.readFileSync(appPath, 'utf8');
const appLazyModulesText = fs.readFileSync(appLazyModulesPath, 'utf8');
const dashboardSection = fs.readFileSync(dashboardEditorPath, 'utf8');
const drilldownSection = fs.readFileSync(drilldownPath, 'utf8');
const viewSection = fs.readFileSync(path.join(projectRoot, 'frontend/src/ViewWorkspace.tsx'), 'utf8');
const widgetSection = fs.readFileSync(widgetPath, 'utf8');
const relationshipWidgetSection = fs.readFileSync(relationshipWidgetPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const sourceApiText = fs.readFileSync(sourceApiPath, 'utf8');
const hookSection = fs.readFileSync(hookPath, 'utf8');
const operationApiSection = fs.readFileSync(operationApiPath, 'utf8');
const operationHookSection = fs.readFileSync(operationHookPath, 'utf8');
const latestRequestSection = fs.readFileSync(latestRequestPath, 'utf8');
const operationFeedbackSection = fs.readFileSync(operationFeedbackPath, 'utf8');
const sourceSection = fs.readFileSync(sourcePath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);
const forbidPattern = createPatternForbidder(findings);

const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');

const instantiateFixture = compileTypeScriptFixture(ts, `
  import { prefix } from './fixture';
  declare const suffix: string;
  export const value = prefix + suffix;
`);
const firstFixture = instantiateFixture({ './fixture': { prefix: 'one' } }, { suffix: '-first' });
const secondFixture = instantiateFixture({ './fixture': { prefix: 'two' } }, { suffix: '-second' });
assert.notEqual(firstFixture, secondFixture);
assert.equal(firstFixture.value, 'one-first');
assert.equal(secondFixture.value, 'two-second');
assert.throws(() => instantiateFixture({}, { suffix: '-missing' }), /Unexpected TypeScript fixture import: \.\/fixture/);
assert.throws(() => instantiateFixture(Object.create({ './fixture': { prefix: 'inherited' } }), { suffix: '-hidden' }),
  /Unexpected TypeScript fixture import: \.\/fixture/);

function compileRequestModule(source, dependencies) {
  return compileTypeScriptFixture(ts, source)(dependencies);
}

const operationStatus = compileRequestModule(
  fs.readFileSync(path.join(projectRoot, 'frontend/src/operationStatus.ts'), 'utf8')
    + '\nexport const regressionStatusValues = Object.keys(OPERATION_STATUS_PHASE);',
  {},
);

function assertImportStatusParity(runtimeImport) {
  const importApiPath = path.join(projectRoot, 'frontend/src/importApi.ts');
  const program = ts.createProgram([importApiPath], {
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    skipLibCheck: true,
    types: [],
  });
  const checker = program.getTypeChecker();
  const apiModule = checker.getSymbolAtLocation(program.getSourceFile(importApiPath));
  const statusSymbol = checker.getExportsOfModule(apiModule).find((symbol) => symbol.name === 'PersistentImportJobStatus');
  assert.ok(statusSymbol, 'The import API must export its persistent status type');
  const statusType = checker.getDeclaredTypeOfSymbol(statusSymbol);
  assert.ok(statusType.isUnion() && statusType.types.every((type) => type.isStringLiteral()));
  const statuses = statusType.types.map((type) => type.value).sort();
  assert.deepEqual(statuses, runtimeImport.all, 'The frontend import status type must match the stored status set');

  const importApi = compileRequestModule(fs.readFileSync(importApiPath, 'utf8'), { './apiClient': {} });
  const { jobIsActive } = compileRequestModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/importJobModel.ts'), 'utf8'),
    { './importApi': importApi, './importOptions': {}, './abortableDelay': {} },
  );
  assert.deepEqual(
    statuses.filter(importApi.importJobIsTerminal), runtimeImport.stop,
    'Frontend receipt polling must stop at the same states as the import worker',
  );
  assert.deepEqual(statuses.filter((status) => jobIsActive({ status })), runtimeImport.active);
  assert.ok(runtimeImport.stop.includes('preview-ready') && !runtimeImport.terminal.includes('preview-ready'),
    'A sealed preview stops polling and remains eligible for confirmation');
  assert.ok(jobIsActive({ status: 'running' }) && !importApi.importJobIsTerminal('running'),
    'Legacy running log rows remain active');
}

const pythonOption = process.argv.indexOf('--python');
if (pythonOption !== -1) {
  const python = process.argv[pythonOption + 1];
  assert.ok(python, '--python requires the regression runner interpreter');
  const code = [
    'import json',
    'import import_job_schema as imports',
    'from operation_runtime import ACTIVE_STATUSES, TERMINAL_STATUSES, STATUS_SUCCEEDED',
    'print(json.dumps({',
    '    "active": sorted(ACTIVE_STATUSES), "terminal": sorted(TERMINAL_STATUSES), "success": STATUS_SUCCEEDED,',
    '    "imports": {"all": sorted(imports.IMPORT_JOB_STATUSES), "active": sorted(imports.IMPORT_ACTIVE_STATUSES),',
    '                "stop": sorted(imports.IMPORT_WORKER_STOP_STATUSES), "terminal": sorted(imports.IMPORT_TERMINAL_STATUSES)},',
    '}))',
  ].join('\n');
  const runtime = JSON.parse(execFileSync(python, ['-B', '-c', code], { cwd: projectRoot, encoding: 'utf8' }));
  const statuses = operationStatus.regressionStatusValues;
  assert.deepEqual(statuses.filter(operationStatus.isActiveOperationStatus).sort(), runtime.active);
  assert.deepEqual(statuses.filter(operationStatus.isTerminalOperationStatus).sort(), runtime.terminal);
  assert.deepEqual(
    statuses.filter(operationStatus.isUnsuccessfulTerminalOperationStatus).sort(),
    runtime.terminal.filter((status) => status !== runtime.success),
  );
  assert.deepEqual([...statuses].sort(), [...runtime.active, ...runtime.terminal].sort());
  assertImportStatusParity(runtime.imports);
}

async function assertOperationStatusContract() {
  const apiErrors = compileRequestModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'), {});
  const { parseJsonResponse } = compileRequestModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/apiResponse.ts'), 'utf8'),
    { './apiErrors': apiErrors, './operationStatus': operationStatus },
  );
  const { stableMutationFailureOutcome } = compileRequestModule(latestRequestSection, {
    react: {}, './apiErrors': apiErrors, './operationApi': {}, './operationStatus': operationStatus, './workspaceClient': {},
  });
  const groups = [
    ['active', ['queued', 'running', 'canceling']],
    ['success', ['succeeded']],
    ['failure', ['failed', 'canceled', 'timed-out']],
    ['invalid', ['idle', 'unknown', 'constructor', ['running'], ['succeeded'], { status: 'failed' }, null, undefined]],
  ];
  const errorReceipt = (status) => ({
    operationKey: 'fixture-receipt',
    userWorkspaceKey: 'fixture-user',
    workspaceKey: 'fixture-sandbox',
    kind: 'table-query',
    status,
    stage: 'fixture',
    progress: null,
    message: 'Fixture',
    startedAt: '',
    finishedAt: null,
    durationMs: 0,
    timeoutSeconds: 1,
    cancelRequested: false,
    cancelable: false,
    error: null,
    result: {},
  });

  for (const [phase, statuses] of groups) {
    for (const status of statuses) {
      assert.equal(operationStatus.isOperationReceiptStatus(status), phase !== 'invalid');
      assert.equal(operationStatus.isActiveOperationStatus(status), phase === 'active');
      assert.equal(operationStatus.isTerminalOperationStatus(status), phase === 'success' || phase === 'failure');
      assert.equal(operationStatus.isUnsuccessfulTerminalOperationStatus(status), phase === 'failure');

      const admissibleErrorReceipt = phase !== 'invalid' && status !== 'queued';
      for (const [httpStatus, committed, expectedOutcome] of [
        [409, null, phase === 'failure' ? 'known-failure' : 'unknown'],
        [409, false, 'known-failure'],
        [500, false, 'unknown'],
      ]) {
        const response = new Response(JSON.stringify({ operation: errorReceipt(status), committed }), { status: httpStatus });
        await assert.rejects(parseJsonResponse(response), (error) => {
          assert.ok(error instanceof apiErrors.ApiResponseError);
          assert.equal(error.operation?.status ?? null, admissibleErrorReceipt ? status : null);
          assert.equal(stableMutationFailureOutcome(error), expectedOutcome);
          return true;
        });
      }
    }
  }
}

await assertOperationStatusContract();

function assertLatestRequestLifecycle() {
  let dispose;
  let operationSequence = 0;
  const originalScope = { userWorkspaceKey: 'first-user', workspaceKey: 'first-sandbox' };
  const switchedScope = { userWorkspaceKey: 'second-user', workspaceKey: 'second-sandbox' };
  let scope = originalScope;
  const requested = [];
  const latest = compileRequestModule(latestRequestSection, {
    react: {
      useRef: (current) => ({ current }),
      useCallback: (callback) => callback,
      useEffect: (setup) => { dispose = setup(); },
    },
    './apiErrors': {},
    './operationStatus': operationStatus,
    './operationApi': {
      createOperationKey: (kind) => `${kind}-${++operationSequence}`,
      requestOperationCancel: async (...request) => { requested.push(request); },
    },
    './workspaceClient': {
      getWorkspaceRequestScope: () => scope,
    },
  });
  const channel = latest.useLatestRequest();

  const stale = channel.begin();
  const finished = channel.begin();
  assert.equal(stale.controller.signal.aborted, true);
  assert.equal(channel.isCurrent(stale), false);
  channel.finish(stale);
  assert.equal(channel.isCurrent(finished), true);
  assert.equal(channel.isCurrent({ ...finished }), false, 'only the exact active lease owns the response');
  channel.finish(finished);
  assert.equal(channel.isCurrent(finished), false);
  assert.equal(finished.controller.signal.aborted, false);
  channel.cancel();
  assert.deepEqual(requested, []);

  const local = channel.begin();
  channel.cancel();
  assert.equal(channel.isCurrent(local), false);
  assert.equal(local.controller.signal.aborted, true);
  assert.deepEqual(requested, []);

  const old = channel.begin('query');
  scope = switchedScope;
  const replacement = channel.begin('query');
  assert.deepEqual(requested, [[old.operationKey, originalScope]]);
  channel.finish(old);
  assert.equal(channel.isCurrent(replacement), true, 'finishing an old lease must preserve its replacement');
  assert.equal(replacement.controller.signal.aborted, false);
  channel.finish(replacement);
  const unmounted = channel.begin('query');
  dispose();
  assert.equal(unmounted.controller.signal.aborted, true);
  assert.equal(channel.isCurrent(unmounted), false);
  assert.deepEqual(requested, [[old.operationKey, originalScope], [unmounted.operationKey, switchedScope]]);

  const explicit = channel.begin('view-export', originalScope);
  assert.equal(explicit.userWorkspaceKey, originalScope.userWorkspaceKey);
  assert.equal(explicit.workspaceKey, originalScope.workspaceKey);
  channel.cancel();
  assert.deepEqual(requested.at(-1), [explicit.operationKey, originalScope]);

  const mutations = latest.useLatestRequest();
  const unknown = mutations.beginMutation('apply', 'intent');
  mutations.finishMutation(unknown, 'unknown');
  const retry = mutations.beginMutation('apply', 'intent');
  assert.equal(retry.operationKey, unknown.operationKey);
  mutations.finishMutation(retry, 'succeeded');
  const fresh = mutations.beginMutation('apply', 'intent');
  assert.notEqual(fresh.operationKey, retry.operationKey);
  mutations.finishMutation(fresh, 'unknown');
  scope = originalScope;
  const otherWorkspace = mutations.beginMutation('apply', 'intent');
  assert.notEqual(otherWorkspace.operationKey, fresh.operationKey);
}

assertLatestRequestLifecycle();

const operationErrors = compileRequestModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'), {});

function createOperationCancelHarness(kind = 'table-query') {
  const slots = [];
  const confirmations = [];
  const cancelled = [];
  const originalScope = { userWorkspaceKey: 'first-user', workspaceKey: 'first-sandbox' };
  const switchedScope = { userWorkspaceKey: 'second-user', workspaceKey: 'second-sandbox' };
  let scope = originalScope;
  let nextSlot = 0;
  let operationSequence = 0;
  const useRef = (value) => {
    const index = nextSlot++;
    return slots[index] ??= { current: value };
  };
  const react = {
    useRef,
    useCallback: (callback) => callback,
    useEffect: () => {},
    useState: (initial) => {
      const slot = useRef(initial);
      return [slot.current, (value) => { slot.current = typeof value === 'function' ? value(slot.current) : value; }];
    },
  };
  const operationApi = {
    createOperationKey: (operationKind) => operationKind + '-' + ++operationSequence,
    requestOperationCancel: async (...args) => { cancelled.push(args); },
    cancelOperationAndWait: (...request) => new Promise((resolve, reject) => {
      confirmations.push({ request, resolve, reject });
    }),
  };
  const latest = compileRequestModule(latestRequestSection, {
    react, './apiErrors': operationErrors, './operationApi': operationApi, './operationStatus': operationStatus,
    './workspaceClient': {
      getWorkspaceRequestScope: () => scope,
    },
  });
  const { useOperationRequest } = compileRequestModule(operationHookSection, {
    react, './apiErrors': operationErrors, './operationApi': operationApi, './operationStatus': operationStatus, './useLatestRequest': latest,
    './workspaceClient': { isCurrentWorkspaceRequestScope: (original) => (
      original.userWorkspaceKey === scope.userWorkspaceKey && original.workspaceKey === scope.workspaceKey
    ) },
  });
  function render() {
    nextSlot = 0;
    return useOperationRequest(kind);
  }
  return { render, confirmations, cancelled, originalScope, switchedScope, switchScope: () => { scope = switchedScope; } };
}

async function assertOperationCancelLifecycle() {
  const failure = new Error('synthetic cancellation failure');
  const outcomes = [
    { status: 'canceled', visible: 'canceled', live: false },
    { status: 'timed-out', visible: 'timed-out', live: false },
    { status: 'failed', visible: 'failed', live: false },
    { status: 'succeeded', visible: 'running', live: true },
    { status: 'canceling', visible: 'canceling', live: true },
    { status: null, visible: 'canceled', live: false },
    { status: failure, visible: 'running', live: true },
  ];
  function settle(attempt, operationKey, status) {
    if (status instanceof Error) {
      attempt.reject(status);
      return null;
    }
    const receipt = status ? { status, operationKey, durationMs: 123 } : null;
    attempt.resolve(receipt);
    return receipt;
  }

  for (const { status, visible, live } of outcomes) {
    const { render, confirmations, originalScope, switchScope } = createOperationCancelHarness();
    assert.equal(await render().cancel(), null);
    const lease = render().begin();
    switchScope();
    const pending = render().cancel();
    assert.deepEqual(confirmations[0].request, [lease.operationKey, originalScope]);
    assert.equal(render().status, 'canceling');
    assert.equal(render().isCurrent(lease), true);
    const receipt = settle(confirmations[0], lease.operationKey, status);
    assert.equal(await pending, receipt);
    const current = render();
    assert.equal(current.status, visible);
    assert.equal(current.receipt, receipt);
    assert.equal(current.isCurrent(lease), live);
    assert.equal(lease.controller.signal.aborted, !live);
    if (status === failure) assert.ok(current.error.includes(failure.message));
    if (status === 'succeeded') {
      assert.equal(current.complete(lease, receipt), true, 'the successful main response can still publish');
      assert.equal(render().status, 'succeeded');
    }
  }

  for (const { status } of outcomes) {
    const { render, confirmations, originalScope, switchedScope, switchScope } = createOperationCancelHarness();
    const lease = render().begin();
    const pending = render().cancel();
    assert.deepEqual(confirmations[0].request, [lease.operationKey, originalScope]);
    switchScope();
    const replacement = render().begin();
    settle(confirmations[0], lease.operationKey, status);
    assert.equal(await pending, null);
    const current = render();
    assert.equal(current.isCurrent(replacement), true);
    assert.equal(current.status, 'running', 'a delayed cancellation must preserve the replacement status');
    assert.equal(current.receipt, null, 'a delayed cancellation must not publish its receipt over the replacement');
    assert.equal(current.error, '', 'a delayed cancellation must not publish its error over the replacement');
    const replacementCancel = current.cancel();
    assert.deepEqual(confirmations[1].request, [replacement.operationKey, switchedScope]);
    confirmations[1].resolve(null);
    await replacementCancel;
    assert.equal(render().status, 'canceled');
  }

  const completed = createOperationCancelHarness();
  const finished = completed.render().begin();
  const lateAfterSuccess = completed.render().cancel();
  assert.equal(completed.render().complete(finished), true);
  settle(completed.confirmations[0], finished.operationKey, 'canceled');
  assert.equal(await lateAfterSuccess, null);
  assert.equal(completed.render().status, 'succeeded');
  assert.equal(finished.controller.signal.aborted, false);

  const local = createOperationCancelHarness('');
  const lease = local.render().begin();
  assert.equal(await local.render().cancel(), null);
  assert.equal(lease.controller.signal.aborted, true);
  assert.deepEqual(local.confirmations, []);
  assert.equal(local.render().status, 'canceled');

  const timing = createOperationCancelHarness();
  const old = timing.render().begin();
  const pending = timing.render().cancel();
  settle(timing.confirmations[0], old.operationKey, 'canceled');
  queueMicrotask(() => timing.render().begin());
  await pending;
  assert.equal(timing.render().status, 'running', 'new loading can start before the cancel promise returns to its caller');
}

await assertOperationCancelLifecycle();

function assertScopedReadPublication() {
  const current = createOperationCancelHarness();
  const original = current.render().begin(current.originalScope);
  assert.equal(current.render().canPublish(original), true);
  current.switchScope();
  assert.equal(current.render().canPublish(original), false);
  assert.equal(current.render().status, 'idle');
  assert.equal(current.render().isCurrent(original), false);
  assert.equal(original.controller.signal.aborted, true);
  assert.deepEqual(current.cancelled, [[original.operationKey, current.originalScope]]);

  const replacement = current.render().begin(current.switchedScope);
  assert.equal(current.render().canPublish(original), false);
  assert.equal(current.render().canPublish(replacement), true);
  assert.equal(current.render().status, 'running');
  assert.equal(current.render().isCurrent(replacement), true);
}
assertScopedReadPublication();



function assertOperationSettlement() {
  const { render } = createOperationCancelHarness('view-save');
  const read = render().begin();
  assert.equal(render().fail(read, null, 'synthetic fallback'), true);
  assert.equal(render().status, 'failed');
  assert.equal(render().error, 'synthetic fallback');
  assert.equal(render().isCurrent(read), false);

  const mutation = render().beginMutation('draft');
  assert.equal(render().failMutation(mutation, new Error('synthetic transport loss'), '保存'), 'unknown');
  assert.equal(render().outcomeUnknown, true);
  assert.equal(render().isCurrent(mutation), true);
  const retry = render().beginMutation('draft');
  assert.equal(retry.operationKey, mutation.operationKey);
  const receipt = { status: 'succeeded', operationKey: retry.operationKey, durationMs: 87 };
  assert.equal(render().completeMutation(mutation, receipt), false);
  assert.equal(render().completeMutation(retry, receipt), true);
  assert.equal(render().status, 'succeeded');
  assert.equal(render().receipt, receipt);
  assert.equal(render().elapsedMs, 87);
  assert.equal(render().error, '');
  assert.equal(render().outcomeUnknown, false);
  assert.equal(render().recoveredAfterUnknown, false);

  const fresh = render().beginMutation('draft');
  assert.notEqual(fresh.operationKey, retry.operationKey);
  const denied = { status: 'failed', operationKey: fresh.operationKey, durationMs: 42 };
  const failure = new operationErrors.ApiResponseError('synthetic denial', 'VALIDATION_FAILED', denied, 422, false);
  assert.equal(render().failMutation(fresh, failure, '保存'), 'known-failure');
  assert.equal(render().status, 'failed');
  assert.equal(render().receipt, denied);
  assert.equal(render().elapsedMs, 42);
  assert.equal(render().error, failure.message);
  assert.equal(render().isCurrent(fresh), false);
}

assertOperationSettlement();

requirePattern(
  dashboardSection,
  /import \{ WidgetCard \} from '\.\/DashboardWidgetCard';/,
  'dashboard-widget-card-import-missing',
  'DashboardEditor should compose the extracted dashboard widget card.',
);
forbidPattern(
  dashboardSection,
  /function WidgetCard\(/,
  'dashboard-widget-card-still-inline',
  'DashboardEditor should not own the dashboard widget renderer after extraction.',
);
requirePattern(
  `${appLazyModulesText}\n${appText}`,
  /export const \[LazyDashboardEditor, preloadDashboardEditor\] = lazyWithPreload\(\s*\(\) => import\('\.\/DashboardEditor'\)[\s\S]*?<LazyDashboardEditor/,
  'dashboard-editor-delegation-missing',
  'App should lazy-load and delegate dashboard editing to DashboardEditor.',
);
forbidPattern(
  appText,
  /function DashboardEditor\(/,
  'dashboard-editor-reinlined',
  'App should not re-inline the extracted dashboard editor.',
);
requirePattern(
  widgetSection,
  /export function WidgetCard\(/,
  'dashboard-widget-card-export-missing',
  'DashboardWidgetCard should export the dashboard widget renderer.',
);
requirePattern(
  widgetSection,
  /if \(widget\.dataMode === 'relationship'\)[\s\S]*?<DashboardRelationshipWidgetCard/,
  'relationship-widget-dispatch-missing',
  'DashboardWidgetCard should delegate relationship data mode before constructing table-query state.',
);
forbidPattern(
  widgetSection,
  /queryRelationship\(|relationshipQueryRequest/,
  'relationship-query-still-owned-by-table-widget',
  'The ordinary table widget renderer should not own relationship request state.',
);
requirePattern(
  relationshipWidgetSection,
  /const relationshipQuery = useWorkspaceQueryResult\(payload,[\s\S]*?'relationship-query', queryRelationship, 'relationshipQuery'/,
  'relationship-widget-request-lifecycle-incomplete',
  'Relationship widgets should route their queries through the same scoped lease as table previews.',
);
requirePattern(
  relationshipWidgetSection,
  /<OperationFeedback[\s\S]*?status=\{relationshipQuery\.status\}[\s\S]*?onCancel=\{relationshipQuery\.cancel\}/,
  'relationship-widget-operation-feedback-missing',
  'Relationship widgets should expose the shared operation feedback and confirmed cancel control.',
);

requirePattern(
  sourceApiText,
  /export\s+async\s+function\s+queryTable\([\s\S]*?options:\s*ScopedRequestOptions\s*=\s*\{\}[\s\S]*?headers\.set\('X-BI-Operation-Key', options\.operationKey\)[\s\S]*?signal: options\.signal[\s\S]*?scope: options\.requestScope/,
  'query-table-api-missing-operation-contract',
  'queryTable should propagate request options and return the server operation receipt.',
);
requirePattern(
  hookSection,
  /const queryRequest = useOperationRequest\(kind\)[\s\S]*?const lease = queryRequest\.begin\(requestScope\)[\s\S]*?execute\(nextRequest, \{ signal: lease\.controller\.signal, operationKey: lease\.operationKey, requestScope \}\)[\s\S]*?queryRequest\.canPublish\(lease\)/,
  'table-query-hook-operation-lifecycle-missing',
  'useTableQueryResult should start a scoped server operation and propagate its key.',
);
requirePattern(
  hookSection,
  /if \(!queryRequest\.canPublish\(lease\)\) return;[\s\S]*?setAccepted\(\{ scopeKey, result: response\[resultKey\] \}\);[\s\S]*?queryRequest\.complete\(lease, response\.operation\)/,
  'table-query-hook-result-missing-operation-guard',
  'useTableQueryResult should only apply current results and record the completion receipt.',
);
requirePattern(
  hookSection,
  /\.catch\(\(requestError\) => \{[\s\S]*?if \(!queryRequest\.canPublish\(lease\)\) return;[\s\S]*?queryRequest\.fail\(lease, requestError, failure\)/,
  'table-query-hook-error-missing-operation-guard',
  'useTableQueryResult should ignore stale errors and record current operation failures.',
);
requirePattern(
  hookSection,
  /return queryRequest\.abandon/,
  'table-query-hook-missing-cleanup-abandon',
  'useTableQueryResult should abandon and cancel in-flight server operations during cleanup.',
);
requirePattern(
  hookSection,
  /loading: isActiveOperationStatus\(queryRequest\.status\)/,
  'table-query-hook-terminal-poll-keeps-loading',
  'Table loading should follow the status of its operation, including terminal polling receipts.',
);
forbidPattern(
  hookSection,
  /const lease = queryRequest\.begin\(\);[\s\S]{0,200}setResult\(null\)/,
  'table-query-hook-clears-confirmed-result',
  'A refresh should keep the last confirmed result visible until the replacement succeeds.',
);
requirePattern(
  operationApiSection,
  /operation: OperationReceipt \| null;[\s\S]*?pendingRegistration\?: boolean;[\s\S]*?if \(!envelope\.operation\) throw new Error\('操作尚未注册'\)/,
  'operation-pending-registration-contract-missing',
  'Operation polling should treat a server-confirmed pre-registration state as a local retry condition without an HTTP error.',
);
requirePattern(
  operationHookSection,
  /status: 'canceling'[\s\S]*?await cancelOperationAndWait\(lease\.operationKey[\s\S]*?isUnsuccessfulTerminalOperationStatus\(receipt\.status\)[\s\S]*?fetchOperationReceipt/,
  'operation-hook-confirmed-cancel-missing',
  'The shared operation hook should wait for server confirmation before reporting cancellation.',
);
requirePattern(
  hookSection,
  /await queryRequest\.cancel\(\)/,
  'table-query-cancel-feedback-not-owned',
  'Table query cancellation should settle through the same operation that supplies the loading state.',
);
function assertExportFeedbackOwner() {
  const jsx = (type, props) => ({ type, props });
  const { ExportOperationFeedback, OperationFeedback } = compileTypeScriptFixture(
    ts, operationFeedbackSection, 'OperationFeedback.tsx',
  )({
    './Button': {}, '@douyinfe/semi-icons': {}, './operation-feedback.css': {},
    'react/jsx-runtime': { jsx, jsxs: jsx },
  });
  const actions = [];
  const request = {
    status: 'running', receipt: { stage: 'querying' }, elapsedMs: 1200, error: '',
    cancel: () => actions.push('cancel'),
  };
  const onRetry = () => actions.push('retry');
  const { type, props } = ExportOperationFeedback({ request, onRetry, compact: true });
  assert.equal(type, OperationFeedback);
  assert.deepEqual(props, {
    status: request.status, receipt: request.receipt, elapsedMs: request.elapsedMs, error: request.error,
    onCancel: request.cancel, onRetry, compact: true,
  });
  props.onCancel();
  props.onRetry();
  assert.deepEqual(actions, ['cancel', 'retry']);

  for (const [name, source] of [['DashboardDrilldownPanel.tsx', drilldownSection], ['ViewWorkspace.tsx', viewSection]]) {
    const file = ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true);
    const resolveImport = (module, exported) => {
      const declaration = file.statements.find((statement) => ts.isImportDeclaration(statement)
        && ts.isStringLiteral(statement.moduleSpecifier) && statement.moduleSpecifier.text === module);
      const bindings = declaration?.importClause?.namedBindings;
      if (!bindings || !ts.isNamedImports(bindings)) return undefined;
      return bindings.elements.find((element) => (element.propertyName ?? element.name).text === exported)?.name.text;
    };
    const activeStatus = resolveImport('./operationStatus', 'isActiveOperationStatus');
    const feedback = resolveImport('./OperationFeedback', 'ExportOperationFeedback');
    const activeRequests = new Set();
    const feedbackRequests = [];
    function visit(node) {
      if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === activeStatus) {
        const status = node.arguments[0];
        if (status && ts.isPropertyAccessExpression(status) && status.name.text === 'status') {
          activeRequests.add(status.expression.getText(file));
        }
      }
      if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && ts.isIdentifier(node.tagName) && node.tagName.text === feedback) {
        const requestAttribute = node.attributes.properties.find((property) => ts.isJsxAttribute(property) && property.name.getText(file) === 'request');
        feedbackRequests.push(requestAttribute?.initializer?.expression?.getText(file));
      }
      ts.forEachChild(node, visit);
    }
    visit(file);
    assert.equal(feedbackRequests.length, 1, `${name} must render one export feedback.`);
    assert.ok(activeRequests.has(feedbackRequests[0]), `${name} must use the same request for export activity and feedback.`);
  }
}

try {
  assertExportFeedbackOwner();
} catch (error) {
  findings.push({ rule: 'export-feedback-owner', detail: String(error) });
}
requirePattern(
  operationFeedbackSection,
  /status === 'running' && elapsedMs < 650[\s\S]*?status === 'timed-out'[\s\S]*?缩小时间范围[\s\S]*?<details>[\s\S]*?const canCancel|const canCancel[\s\S]*?<details>/,
  'operation-feedback-contract-missing',
  'Operation feedback should stay quiet for short work and expose cancel/retry for long-running work.',
);
requirePattern(
  widgetSection,
  /const useSampleAggregationFallback = Boolean\(tableQuery\.error\) && !hasSqlAggregateResult;[\s\S]*?const sampleAggregationFallbackMessage = useSampleAggregationFallback \? `数据查询失败，当前仅显示样本兜底结果：\$\{tableQuery\.error\}` : '';/,
  'widget-sql-aggregation-fallback-not-explicit',
  'Dashboard widgets should only use frontend aggregation as an explicitly labelled sample fallback after backend SQL errors.',
);
requirePattern(
  widgetSection,
  /: useSampleAggregationFallback && dimension\s*\?\s*aggregateRows\(/,
  'widget-chart-aggregation-not-gated-by-sql-error',
  'Chart aggregation should be SQL-first; aggregateRows should only run after backend SQL errors.',
);
requirePattern(
  widgetSection,
  /: useSampleAggregationFallback && dimension\s*\?\s*aggregateRows\(slicerRows,/,
  'widget-slicer-aggregation-not-gated-by-sql-error',
  'Slicer option aggregation should be SQL-first; aggregateRows should only run after backend SQL errors.',
);
forbidPattern(
  widgetSection,
  /已使用本地数据/,
  'widget-fallback-label-uses-ambiguous-local-data',
  'Widget fallback text should say frontend sample fallback, not ambiguous local data.',
);
requirePattern(
  drilldownSection,
  /query: drilldownQuery, pageIndex: drilldownPageIndex,[\s\S]*?} = usePaginatedTableQuery\(payload, useMemo<TableQueryRequest \| null>\(\(\) => \{[\s\S]*?mode: 'detail',/,
  'drilldown-detail-query-missing-sql-pagination',
  'Dashboard drilldown should use the shared backend detail pagination owner.',
);
forbidPattern(
  drilldownSection,
  /applyLocalViewRows\(drilldownSourceRows|applySearchToRows\(drilldownRows|drilldownVisibleRows\.slice\(0,\s*300\)/,
  'drilldown-detail-still-renders-local-full-sample',
  'Dashboard drilldown should not filter/sort/truncate local sample rows as its official detail table.',
);
requirePattern(
  drilldownSection,
  /<TablePaginationControls[\s\S]*?pageIndex=\{drilldownPageIndex\}[\s\S]*?pageSize=\{drilldownPageSize\}[\s\S]*?filteredRows=\{drilldownFilteredRows\}/,
  'drilldown-pagination-controls-missing',
  'Dashboard drilldown should expose backend pagination controls.',
);
if (/previewQuery|previewRows|fallbackPreview/.test(sourceSection)) {
  requirePattern(
    sourceSection,
    /const usePreviewSampleFallback = Boolean\(previewQuery\.error\);[\s\S]*?const previewRows = previewQuery\.result\?\.rows \?\? \(usePreviewSampleFallback \? fallbackPreview\.rows : \[\]\);/,
    'source-preview-sample-fallback-not-explicit',
    'Source preview should not render local sample rows while SQL pagination is loading; samples are only an explicit error fallback.',
  );
}

// Exercise the actual scoped transport with synthetic responses; no live server is contacted.
async function testQueryBatchTransport() {
  const require = createRequire(import.meta.url);
  const ts = require(path.join(projectRoot, 'frontend/node_modules/typescript/lib/typescript.js'));
  const widgetSource = ts.createSourceFile('DashboardWidgetCard.tsx', widgetSection, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  function widgetExpression(name, scope, memo = false) {
    let expression;
    function visit(node) {
      if (ts.isVariableDeclaration(node) && node.name.getText(widgetSource) === name) {
        expression = memo ? node.initializer.arguments[0] : node.initializer;
      }
      ts.forEachChild(node, visit);
    }
    visit(widgetSource);
    assert(expression, `missing widget expression: ${name}`);
    const module = { exports: null };
    const js = ts.transpileModule(`module.exports = ${expression.getText(widgetSource)};`, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText;
    new Function(...Object.keys(scope), 'module', js)(...Object.values(scope), module);
    return memo ? module.exports() : module.exports;
  }
  const queryBase = { mode: 'aggregate', tableKey: 'fixture', filters: [], search: '', limit: 1 };
  const planScope = {
    widgetTableKey: 'fixture', columns: ['amount'], effectiveFilters: [], viewSearch: '',
    customMetricFormulaActive: false, customMetricFormulaName: '净额',
  };
  for (const [widget, extra, expected] of [
    [{ type: 'metric' }, {}, { measure: '', aggregation: 'count' }],
    [{ type: 'metric', measure: 'amount', aggregation: 'avg' }, {}, { measure: 'amount', aggregation: 'avg' }],
    [{ type: 'metric', measure: 'amount' }, {}, { measure: 'amount', aggregation: 'sum' }],
    [{ type: 'metric', metricKey: 'saved', measure: 'amount' }, {}, { metricKey: 'saved' }],
    [{ type: 'metric', metricKey: 'saved', metricFormulaText: ' SUM([amount]) ' }, { customMetricFormulaActive: true },
      { metricFormulaText: 'SUM([amount])', metricFormulaName: '净额' }],
  ]) assert.deepEqual(widgetExpression('tableQueryRequest', { ...planScope, ...extra, widget }, true), { ...queryBase, ...expected });
  assert.equal(widgetExpression('tableQueryRequest', { ...planScope, widget: { type: 'text' } }, true), null);
  const detail = widgetExpression('tableQueryRequest', { ...planScope, widget: { type: 'table' }, visibleColumns: ['amount'], viewSort: [], tableRowLimit: 8 }, true);
  assert.deepEqual(detail, { mode: 'detail', tableKey: 'fixture', filters: [], search: '', columns: ['amount'], sort: [], limit: 8, offset: 0 });
  for (const type of ['metric', 'text', 'table', 'slicer']) {
    assert.deepEqual(widgetExpression('chartRows', { widget: { type } }, true), [], 'non-chart cards must skip chart-row conversion');
    assert.equal(widgetExpression('inferredSecondaryMeasure', { widget: { type } }), '', 'non-scatter cards must skip second-measure inference');
  }
  let chartBuilds = 0;
  const chartScope = {
    widget: { type: 'bar' }, chartRows: [], selectedFormulaMetric: undefined,
    customMetricFormulaActive: false, numeric: 'amount',
    buildChartOption: () => { chartBuilds++; return { series: [] }; },
  };
  assert.deepEqual(widgetExpression('option', chartScope, true), {});
  assert.equal(chartBuilds, 0, 'empty and non-chart cards must not read theme styles or build chart options');
  assert.deepEqual(widgetExpression('option', { ...chartScope, chartRows: [{ name: 'A', value: 1 }] }, true), { series: [] });
  assert.equal(chartBuilds, 1);
  let inferenceCalls = 0;
  assert.equal(widgetExpression('inferredSecondaryMeasure', {
    widget: { type: 'scatter' }, calculatedMeasureFields: [], inferredMeasure: 'amount', rows: [], metricColumns: [],
    inferMeasureColumns: () => { inferenceCalls++; return ['amount', 'fee']; },
  }), 'fee');
  assert.equal(inferenceCalls, 1);
  const modules = new Map();
  const scope = { user: 'fixture-user', workspace: 'fixture-main', token: 'synthetic-token' };
  let calls = [];
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
  const queryBody = (query) => ({ tableQuery: { rows: [{ value: query.measure }], operationKey: query.operationKey } });
  const reply = (init) => {
    const payload = JSON.parse(init.body);
    return json(payload.queries
      ? { queries: payload.queries.map((query) => ({ status: 200, body: queryBody(query) })) }
      : queryBody({ ...payload, operationKey: new Headers(init.headers).get('X-BI-Operation-Key') }));
  };
  let transport = async (_url, init) => reply(init);
  function load(name) {
    if (name === './workspaceClient') return {
      getActiveUserWorkspaceKey: () => scope.user, getActiveWorkspaceKey: () => scope.workspace,
      getUserWorkspaceToken: () => scope.token, WorkspaceSelectorError: class extends Error {},
    };
    assert(['./apiClient', './apiResponse', './apiErrors', './operationStatus', './tableQueryBatch', './sourceApi', './relationshipApi'].includes(name));
    if (modules.has(name)) return modules.get(name).exports;
    const module = { exports: {} };
    modules.set(name, module);
    const output = ts.transpileModule(fs.readFileSync(path.join(projectRoot, 'frontend/src', `${name}.ts`), 'utf8'), {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText;
    new Function('require', 'module', 'exports', 'fetch', output)(load, module, module.exports, (url, init) => {
      calls.push({ url, init });
      return transport(url, init);
    });
    return module.exports;
  }
  const { request, parseJsonResponse, ApiResponseError } = load('./apiClient');
  {
    const { queryTable, analyzeFieldProfiles, analyzeTableDuplicates } = load('./sourceApi');
    const explicitScope = { userWorkspaceKey: 'visible-user', workspaceKey: 'visible-sandbox' };
    const queryRequest = { mode: 'detail', tableKey: 'fixture', limit: 10000, offset: 0, filters: [], sort: [] };
    const queryResult = { ...queryRequest, rows: [], totalRows: 0, filteredRows: 0 };
    const receipt = { operationKey: 'view-export', status: 'succeeded' };
    const signal = new AbortController().signal;
    transport = async () => json({ tableQuery: queryResult, operation: receipt });
    assert.deepEqual(await queryTable(queryRequest, { operationKey: receipt.operationKey, signal, requestScope: explicitScope }),
      { tableQuery: queryResult, operation: receipt });
    const [exported] = calls;
    assert.equal(exported.init.signal, signal);
    const headers = new Headers(exported.init.headers);
    assert.equal(headers.get('X-BI-User-Workspace-Key'), explicitScope.userWorkspaceKey);
    assert.equal(headers.get('X-BI-Workspace-Key'), explicitScope.workspaceKey);
    assert.equal(headers.get('X-BI-Operation-Key'), receipt.operationKey);
    const { queryRelationship, previewRelationship, fetchRelationshipValidationHistory } = load('./relationshipApi');
    const relation = { leftTableKey: 'left', rightTableKey: 'right', fieldMappings: [{ leftField: 'id', rightField: 'id' }], joinType: 'left' };
    const relationshipMetrics = { leftRows: 1, rightRows: 1, scopedRightRows: 1, preAggregatedRightRows: 1,
      matchedLeftRows: 1, unmatchedLeftRows: 0, joinedRows: 1, matchRate: 1, rowInflationRate: 1 };
    for (const [endpoint, dispatch, body, response, operationKey] of [
      ['/api/relationship-query', queryRelationship, { ...relation, aggregation: 'count', groupFields: [] },
        { relationshipQuery: { rows: [] }, operation: receipt }, receipt.operationKey],
      ['/api/relationship-preview', previewRelationship, relation,
        { relationshipPreview: { ...relation, metrics: relationshipMetrics, rows: [] } }, undefined],
    ]) {
      transport = async () => json(response);
      assert.deepEqual(await dispatch(body, { operationKey, signal, requestScope: explicitScope }), response);
      const { url, init } = calls.at(-1);
      assert.equal(url, endpoint);
      assert.equal(init.signal, signal);
      assert.deepEqual(JSON.parse(init.body), body);
      assert.equal(init.headers.get('X-BI-User-Workspace-Key'), explicitScope.userWorkspaceKey);
      assert.equal(init.headers.get('X-BI-Workspace-Key'), explicitScope.workspaceKey);
      assert.equal(init.headers.get('X-BI-Operation-Key'), operationKey ?? null);
    }
    const history = { relationKey: 'left/right', history: [], count: 0 };
    transport = async () => json(history);
    assert.deepEqual(await fetchRelationshipValidationHistory(history.relationKey, { signal, requestScope: explicitScope }), history);
    const requestHistory = calls.at(-1);
    assert.equal(requestHistory.url, '/api/relationship-validation-history?relationKey=left%2Fright');
    assert.equal(requestHistory.init.signal, signal);
    assert.equal(requestHistory.init.headers.get('X-BI-User-Workspace-Key'), explicitScope.userWorkspaceKey);
    assert.equal(requestHistory.init.headers.get('X-BI-Workspace-Key'), explicitScope.workspaceKey);
    assert.equal(requestHistory.init.headers.get('X-BI-Operation-Key'), null);
    const healthRequest = { tableKey: 'fixture', fields: ['amount'] };
    for (const [endpoint, dispatch] of [
      ['/api/field-profiles/analyze', analyzeFieldProfiles],
      ['/api/table-duplicates/analyze', analyzeTableDuplicates],
    ]) {
      const healthResponse = { operation: receipt };
      transport = async () => json(healthResponse);
      assert.deepEqual(await dispatch(healthRequest, { operationKey: receipt.operationKey, signal, requestScope: explicitScope }), healthResponse);
      const { url, init } = calls.at(-1);
      assert.equal(url, endpoint);
      assert.equal(init.signal, signal);
      assert.deepEqual(JSON.parse(init.body), healthRequest);
      assert.equal(init.headers.get('X-BI-User-Workspace-Key'), explicitScope.userWorkspaceKey);
      assert.equal(init.headers.get('X-BI-Workspace-Key'), explicitScope.workspaceKey);
      assert.equal(init.headers.get('X-BI-Operation-Key'), receipt.operationKey);
    }
    transport = async (_url, init) => reply(init);
  }
  let serial = 0;
  function query(index, overrides = {}) {
    const operationKey = `fixture-${serial++}`;
    return request('/api/table-query', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-BI-Operation-Key': operationKey },
      body: JSON.stringify({ mode: 'aggregate', tableKey: 'fixture', measure: String(index), operationKey: 'ignored-body-key' }),
      ...overrides,
    });
  }
  const unpack = (requests) => Promise.all(requests.map((promise) => promise.then((response) => parseJsonResponse(response))));

  for (const count of [1, 6, 24, 48, 100]) {
    calls = [];
    const firstKey = serial;
    const results = await unpack(Array.from({ length: count }, (_, index) => query(index)));
    assert.equal(calls.length, count);
    assert.deepEqual(results.map((item) => item.tableQuery.rows[0].value), Array.from({ length: count }, (_, index) => String(index)));
    assert.deepEqual(results.map((item) => item.tableQuery.operationKey), Array.from({ length: count }, (_, index) => `fixture-${firstKey + index}`));
    assert(calls.every(({ init }) => !JSON.parse(init.body).queries), 'cards receive independent responses');
  }
  calls = [];
  const scoped = [];
  for (const [user, workspace, token] of [['u1', 'w1', 't1'], ['u1', 'w2', 't1'], ['u2', 'w2', 't2'], ['u2', 'w2', 't3']]) {
    Object.assign(scope, { user, workspace, token });
    scoped.push(...Array.from({ length: 8 }, () => query(`${user}/${workspace}/${token}`)));
  }
  await unpack(scoped);
  for (const { init } of calls) {
    const headers = new Headers(init.headers);
    const expected = ['X-BI-User-Workspace-Key', 'X-BI-Workspace-Key', 'X-BI-User-Workspace-Token'].map((name) => headers.get(name)).join('/');
    assert.equal(JSON.parse(init.body).measure, expected, 'queued requests retain their captured scope and token');
  }
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  for (const count of [24, 48, 100]) {
    calls = [];
    const releases = new Map();
    let running = 0, peak = 0;
    transport = (_url, init) => new Promise((resolve, reject) => {
      running++; peak = Math.max(peak, running);
      const id = JSON.parse(init.body).measure;
      const finish = (error) => {
        if (!releases.delete(id)) return;
        running--;
        error ? reject(error) : resolve(reply(init));
      };
      releases.set(id, () => finish());
      init.signal?.addEventListener('abort', () => finish(new DOMException('canceled', 'AbortError')), { once: true });
    });
    const controllers = Array.from({ length: count }, () => new AbortController());
    const pending = controllers.map((controller, i) => query(i, { signal: controller.signal }).then(
      (response) => parseJsonResponse(response), (error) => error,
    ));
    await tick();
    assert.equal(calls.length, 4, 'the dispatch ceiling applies across all scheduled queries');
    controllers[count - 1].abort();
    assert.equal((await pending[count - 1]).name, 'AbortError');
    releases.get('1')();
    assert.equal((await pending[1]).tableQuery.rows[0].value, '1', 'a fast card completes while card 0 is still running');
    await tick();
    assert(releases.has('0') && calls.length === 5, 'completion immediately advances the queue');
    controllers[0].abort();
    await tick();
    while (releases.size) { [...releases.values()].forEach((release) => release()); await tick(); }
    const outcomes = await Promise.all(pending);
    assert.equal(peak, 4);
    assert.equal(calls.length, count - 1, 'canceled waiting requests never reach the server');
    assert.equal(outcomes.filter((item) => item.name === 'AbortError').length, 2);
    assert.equal(running, 0);
  }
  // Table and relationship queries share a ceiling; control requests bypass it.
  calls = [];
  const releases = [];
  transport = (url, init) => url === '/api/operations/cancel' ? Promise.resolve(json({ ok: true }))
    : new Promise((resolve) => releases.push(() => resolve(reply(init))));
  const jobs = Array.from({ length: 4 }, (_, index) => query(index));
  jobs.push(request('/api/relationship-query', { method: 'POST', body: JSON.stringify({ measure: 'relation' }) }));
  await tick();
  assert.equal(calls.length, 4);
  assert((await (await request('/api/operations/cancel', { method: 'POST' })).json()).ok);
  assert.equal(calls.length, 5);
  while (releases.length) { releases.splice(0).forEach((release) => release()); await tick(); }
  await Promise.all(jobs);
  assert.equal(calls.at(-1).url, '/api/relationship-query');

  const receipt = {
    operationKey: 'bad-card', userWorkspaceKey: 'u2', workspaceKey: 'w2', kind: 'table-query', status: 'failed',
    stage: 'failed', progress: 100, message: 'invalid field', startedAt: '', finishedAt: '', durationMs: 1,
    timeoutSeconds: 60, cancelRequested: false, cancelable: false, error: { code: 'BAD_FIELD', message: 'invalid field' }, result: {},
  };
  transport = async (_url, init) => JSON.parse(init.body).measure === '0'
    ? json({ error: 'invalid field', code: 'BAD_FIELD', operation: receipt }, 400) : reply(init);
  const mixed = await Promise.allSettled(Array.from({ length: 8 }, (_, i) => query(i).then((response) => parseJsonResponse(response))));
  assert(mixed[0].reason instanceof ApiResponseError);
  assert.equal(mixed[0].reason.operation.operationKey, 'bad-card');
  assert(mixed.slice(1).every((item) => item.status === 'fulfilled'));
  transport = async () => json({ error: 'session expired', code: 'UNAUTHORIZED' }, 401);
  const denied = await Promise.allSettled(Array.from({ length: 8 }, (_, i) => query(i).then((response) => parseJsonResponse(response))));
  assert(denied.every((item) => item.reason instanceof ApiResponseError && item.reason.status === 401));
  transport = () => { throw new Error('synthetic transport failure'); };
  assert((await Promise.allSettled(Array.from({ length: 8 }, (_, i) => query(i)))).every((item) => item.status === 'rejected'));
  transport = async (_url, init) => reply(init);
  assert.equal((await unpack([query('recovered')]))[0].tableQuery.rows[0].value, 'recovered', 'transport failures release every slot');

}
try { await testQueryBatchTransport(); } catch (error) {
  findings.push({ rule: 'query-batch-transport-runtime', detail: error.stack || String(error) });
}

const payload = {
  ok: findings.length === 0,
  operationWireParityChecked: pythonOption !== -1,
  importWireParityChecked: pythonOption !== -1,
  checked: {
    api: 'frontend/src/api.ts',
    sourceApi: 'frontend/src/sourceApi.ts',
    app: 'frontend/src/App.tsx',
    appLazyModules: 'frontend/src/appLazyModules.tsx',
    dashboardEditor: 'frontend/src/DashboardEditor.tsx',
    drilldown: 'frontend/src/DashboardDrilldownPanel.tsx',
    widget: 'frontend/src/DashboardWidgetCard.tsx',
    relationshipWidget: 'frontend/src/DashboardRelationshipWidgetCard.tsx',
    hook: 'frontend/src/useTableQueryResult.ts',
    operationApi: 'frontend/src/operationApi.ts',
    operationStatus: 'frontend/src/operationStatus.ts',
    operationHook: 'frontend/src/useOperationRequest.ts',
    latestRequest: 'frontend/src/useLatestRequest.ts',
    operationFeedback: 'frontend/src/OperationFeedback.tsx',
    source: 'frontend/src/SourceWorkspace.tsx',
  },
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
