import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';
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

  const importStatus = compileRequestModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/importJobStatus.ts'), 'utf8'), {},
  );
  const importApi = compileRequestModule(fs.readFileSync(importApiPath, 'utf8'), {
    './apiClient': {}, './importJobStatus': importStatus,
  });
  const { jobIsActive } = compileRequestModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/importJobModel.ts'), 'utf8'),
    { './importApi': importApi, './importJobStatus': importStatus, './importOptions': {}, './abortableDelay': {} },
  );
  assert.deepEqual(
    statuses.filter(importStatus.importJobStopsPolling), runtimeImport.stop,
    'Frontend receipt polling must stop at the same states as the import worker',
  );
  assert.deepEqual(statuses.filter(importStatus.importJobIsTerminal), runtimeImport.terminal);
  assert.deepEqual(statuses.filter((status) => jobIsActive({ status })), runtimeImport.active);
  // A poll may skip worker phases. Compare reads with all reachable states,
  // including hydration of the same final receipt but never a different outcome.
  assert.deepEqual(Object.keys(runtimeImport.allowedFrom).sort(), statuses);
  for (const status of statuses) {
    const reachable = new Set([status]);
    for (const from of reachable) {
      for (const next of statuses) {
        if (runtimeImport.allowedFrom[next].includes(from)) reachable.add(next);
      }
    }
    const terminal = runtimeImport.terminal.includes(status);
    if (terminal) assert.equal(reachable.size, 1, status + ' must stay terminal');
    const current = { status, updatedAt: '2026-01-02' };
    for (const next of statuses) {
      const receipt = { status: next, updatedAt: current.updatedAt };
      assert.equal(importStatus.shouldApplyJobUpdate(current, receipt, 'detail'), reachable.has(next),
        'Detail hydration ' + status + ' -> ' + next);
      assert.equal(importStatus.shouldApplyJobUpdate(current, receipt), !terminal && reachable.has(next),
        'Task list ' + status + ' -> ' + next);
    }
    assert.equal(importStatus.shouldApplyJobUpdate(current, { status, updatedAt: '2026-01-01' }, 'detail'), false);
  }
  assert.ok(runtimeImport.stop.includes('preview-ready') && !runtimeImport.terminal.includes('preview-ready'),
    'A sealed preview stops polling and remains eligible for confirmation');
  assert.ok(jobIsActive({ status: 'running' }) && !importStatus.importJobIsTerminal('running'),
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
    '                "allowedFrom": imports.IMPORT_JOB_ALLOWED_FROM,',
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

  const needsReview = {
    ...errorReceipt('failed'), error: { code: 'REVIEW', message: 'check result', requiresReview: true, retryable: true },
  };
  await assert.rejects(parseJsonResponse(new Response(JSON.stringify({ operation: needsReview }), { status: 409 })), (error) => {
    assert.deepEqual(error.operation.error, needsReview.error);
    assert.equal(stableMutationFailureOutcome(error), 'unknown', 'a review flag must preserve the original request key');
    return true;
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
    { status: null, visible: 'cancel-accepted', live: false },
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
    assert.equal(render().status, 'cancel-accepted');
  }

  for (const status of ['running', 'canceling', 'succeeded']) {
    const interrupted = createOperationCancelHarness();
    const lease = interrupted.render().begin();
    const error = new operationErrors.ApiResponseError('body lost', '', { status }, 409);
    assert.equal(interrupted.render().fail(lease, error, 'request failed'), true);
    assert.equal(interrupted.render().status, 'failed', 'an unavailable response must not leave phantom progress or success');
    assert.equal(interrupted.render().active, false);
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
  assert.equal(local.render().status, 'stopped-locally');

  const timing = createOperationCancelHarness();
  const old = timing.render().begin();
  const pending = timing.render().cancel();
  settle(timing.confirmations[0], old.operationKey, 'canceled');
  queueMicrotask(() => timing.render().begin());
  await pending;
  assert.equal(timing.render().status, 'running', 'new loading can start before the cancel promise returns to its caller');
}

await assertOperationCancelLifecycle();

async function assertOperationPollingLifecycle() {
  const scope = { userWorkspaceKey: 'user', workspaceKey: 'sandbox' };
  const hooks = createHookFixture();
  const timers = new Map();
  const window = {
    setInterval: () => 0, clearInterval() {},
    setTimeout: (fn) => { timers.set(fn, fn); return fn; }, clearTimeout: (timer) => timers.delete(timer),
  };
  const received = ['queued', 'running', 'succeeded'];
  const operationApi = {
    createOperationKey: () => 'operation',
    fetchOperationReceipt: async (operationKey) => ({ operationKey, ...scope, status: received.shift(), durationMs: 1 }),
  };
  const imports = {
    react: hooks.react, './operationApi': operationApi, './operationStatus': operationStatus, './apiErrors': operationErrors,
    './workspaceClient': { getWorkspaceRequestScope: () => scope, isCurrentWorkspaceRequestScope: () => true },
  };
  const latest = compileRequestModule(latestRequestSection, imports);
  const { useOperationRequest } = compileTypeScriptFixture(ts, operationHookSection)(
    { ...imports, './useLatestRequest': latest }, { window },
  );
  const render = () => hooks.render(() => useOperationRequest('table-query'));
  const lease = render().begin();
  render();
  for (const expected of ['queued', 'running', 'succeeded']) {
    assert.equal(timers.size, 1, 'polling must continue through the queued state');
    const [timer] = timers.keys();
    timers.delete(timer);
    await timer();
    const waiting = render();
    assert.equal(waiting.receipt.status, expected);
    assert.equal(waiting.active, true, 'the request still owns the response until publication');
  }
  assert.equal(render().complete(lease), true);
  assert.equal(render().active, false);
  assert.equal(timers.size, 0);

  let response;
  const { parseJsonResponse } = compileRequestModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/apiResponse.ts'), 'utf8'),
    { './apiErrors': operationErrors, './operationStatus': operationStatus },
  );
  const api = compileRequestModule(operationApiSection, {
    './apiClient': { parseJsonResponse, request: async (_url, _init, _label, binding) => {
      assert.deepEqual(binding, { scope }, 'Polling and cancellation must retain the original workspace.');
      return new Response(JSON.stringify(response));
    } },
    './operationStatus': operationStatus,
  });
  const receipt = { ...scope, operationKey: 'original', status: 'queued' };
  for (const call of [api.fetchOperationReceipt, api.requestOperationCancel]) {
    response = { operation: receipt };
    assert.deepEqual(await call('original', scope), receipt);
    for (const override of [{ userWorkspaceKey: 'other' }, { workspaceKey: 'other' },
      { operationKey: 'other' }, { status: 'not-a-state' }, { status: ['succeeded'] }]) {
      response = { operation: { ...receipt, ...override } };
      await assert.rejects(call('original', scope));
    }
  }
  response = { operation: null, pendingRegistration: true };
  await assert.rejects(api.fetchOperationReceipt('original', scope), /尚未注册/);
  await assert.rejects(api.requestOperationCancel('original', scope));
  response.cancelAccepted = true;
  assert.equal(await api.requestOperationCancel('original', scope), null);
}

await assertOperationPollingLifecycle();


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
  /if \(!queryRequest\.canPublish\(lease\)\) return;[\s\S]*?setAccepted\(\{ scopeKey, result: response\[resultKey\], dataRevision, shape, requestSignature \}\);[\s\S]*?queryRequest\.complete\(lease, response\.operation\)/,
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
  /status: 'canceling'[\s\S]*?await cancelOperationAndWait\(operationKey, \{ userWorkspaceKey, workspaceKey \}\)[\s\S]*?isUnsuccessfulTerminalOperationStatus\(receipt\.status\)[\s\S]*?fetchOperationReceipt/,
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
    './Button': {}, '@douyinfe/semi-icons': {}, './operation-feedback.css': {}, './operationStatus': operationStatus,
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
  const queue = OperationFeedback({ ...props, status: 'queued', receipt: { cancelable: true } });
  assert.equal(queue.props.role, 'status');
  const [cancelButton, retryButton] = queue.props.children[1].props.children;
  assert.equal(cancelButton.props['aria-label'], '取消操作');
  assert.ok(!retryButton);
  for (const [status, receipt, error, expected] of [
    ['stopped-locally', null, '', /仅停止本地等待.*服务端状态未确认/],
    ['cancel-accepted', null, '', /已接受取消请求.*尚未收到操作登记回执/],
    ['canceling', { cancelRequested: true }, '', /已接受取消，等待确认/],
    ['running', { status: 'succeeded' }, '', /已完成，正在接收结果/],
    ['running', null, '取消未确认', /取消未确认/],
    ['canceled', { totalMs: 500, queueMs: 430, durationMs: 70 }, '', /排队.*430.*执行.*70.*共.*500/],
  ]) {
    const feedback = OperationFeedback({ ...props, status, receipt, error });
    const copy = JSON.stringify(feedback.props.children[0]);
    assert.match(copy, expected);
    if (status !== 'canceled') assert.doesNotMatch(copy, /操作已取消/);
  }
  const review = OperationFeedback({ ...props, status: 'failed', receipt: {
    error: { requiresReview: true, retryable: true },
  } });
  assert.equal(review.props.role, 'alert');
  assert.ok(review.props.children[1].props.children.every((node) => !node), 'review takes precedence over retry');
  assert.equal(review.props.children[0].props.children[0].props.children, '执行结果待核对');
  const outdated = OperationFeedback({ ...props, status: 'failed', receipt: {
    error: { code: 'QUERY_VERSION_CHANGED' },
  } });
  const advice = outdated.props.children[0].props.children[1].props.children;
  assert.match(advice, /原结果已过期.*核对/);
  assert.doesNotMatch(advice, /可直接重试/);
  assert.deepEqual(props, {
    status: request.status, receipt: request.receipt, elapsedMs: request.elapsedMs, error: request.error,
    onCancel: request.cancel, onRetry, compact: true,
  });
  props.onCancel();
  props.onRetry();
  assert.deepEqual(actions, ['cancel', 'retry']);

  const pivot = fs.readFileSync(path.join(projectRoot, 'frontend/src/PivotViewWorkspace.tsx'), 'utf8');
  for (const [name, source] of [
    ['DashboardDrilldownPanel.tsx', drilldownSection], ['ViewWorkspace.tsx', viewSection], ['PivotViewWorkspace.tsx', pivot],
  ]) {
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
    const toolbar = resolveImport('./ViewExports', 'ViewExports');
    const activeRequests = new Set();
    const feedbackRequests = [];
    function visit(node) {
      if (ts.isJsxSelfClosingElement(node) && ts.isIdentifier(node.tagName) && node.tagName.text === toolbar) {
        const busy = node.attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.getText(file) === 'busy');
        const value = busy?.initializer?.expression;
        assert.ok(value && ts.isPropertyAccessExpression(value) && value.name.text === 'active');
        activeRequests.add(value.expression.getText(file));
      }
      if (!toolbar && ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === activeStatus) {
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
  /const useSampleAggregationFallback = Boolean\(tableQuery\.error\) && !hasSqlAggregateResult && !formulaMetric[\s\S]*?const sampleAggregationFallbackMessage = useSampleAggregationFallback \? `数据查询失败，当前仅显示样本兜底结果：\$\{tableQuery\.error\}` : '';/,
  'widget-sql-aggregation-fallback-not-explicit',
  'Dashboard widgets should only use frontend aggregation as an explicitly labelled sample fallback after backend SQL errors.',
);
requirePattern(
  widgetSection,
  /if \(useSampleAggregationFallback && dimension\) \{\s*return aggregateRows\(rows,/,
  'widget-chart-aggregation-not-gated-by-sql-error',
  'Chart aggregation should be SQL-first; aggregateRows should only run after backend SQL errors.',
);
requirePattern(
  widgetSection,
  /: useSampleAggregationFallback && dimension\s*\?\s*aggregateRows\(rows,/,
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
  /const detailRequest: TableQueryRequest \| null =[\s\S]*?mode: 'detail',[\s\S]*?query: drilldownQuery, pageIndex: drilldownPageIndex,[\s\S]*?} = usePaginatedTableQuery\(payload, detailRequest,[\s\S]*?dataRevision\)/,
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

// Render the real card, header and model against a synthetic query hook without a browser or service.
function testDashboardMetricResults() {
  const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
  const ts = require('typescript');
  const React = require('react');
  const { renderToStaticMarkup } = require('react-dom/server');
  const modules = new Map();
  const requests = [], exports = [], buttons = {};
  let query, openDetail, clickPoint, pointFilters, selection, panelFilters;
  const options = new Map();
  function load(name) {
    if (name === 'react/jsx-runtime') {
      const jsx = require(name);
      return { ...jsx, jsxs(type, props, key) {
        if (props.role === 'option') options.set(props.title, props);
        return jsx.jsxs(type, props, key);
      } };
    }
    if (name === 'react') return { ...React, useState: initial => React.useState(panelFilters && Array.isArray(initial)
      ? panelFilters : initial === null && openDetail ? openDetail : initial) };
    if (name === './useTableQueryResult') return {
      useWorkspaceQueryResult: () => query,
      DEFAULT_TABLE_QUERY_PAGE_SIZE: 50, TABLE_QUERY_EXPORT_LIMIT: 10000,
      getTableQueryPageCount: (rows, size) => Math.max(1, Math.ceil(rows / size)),
      usePaginatedTableQuery(payload, request, resetOn, revision) {
        return { query: load('./useTableQueryResult').useTableQueryResult(payload, request && { ...request, offset: 0, limit: 50 }, revision),
          pageIndex: 0, pageSize: 50 };
      },
      useTableQueryResult(payload, request, revision) {
        if (!request) return {};
        requests.push({ request, revision });
        return query;
      },
    };
    if (name === './useOperationRequest') return { useOperationRequest: () => ({
      begin: () => ({ controller: new AbortController() }), canPublish: () => false, isCurrent: () => false,
    }) };
    if (name === './sourceApi') return { queryTable: async (request) => exports.push(request) };
    if (name === './fileDownload') return {};
    if (name.endsWith('/toast')) return { __esModule: true, default: { warning() {}, info() {}, success() {} } };
    if (name === './Button') return { __esModule: true, default: (props) => { buttons[props.children] = props; return props.children; } };
    if (name.endsWith('/sideSheet')) return { __esModule: true, default: ({ children, footer }) => React.createElement('div', {}, children, footer) };
    if (name === './useNearViewport') return { useNearViewport: () => ({ ready: true }) };
    if (name === './charting') return { Chart: ({ option, onPointClick }) => {
      clickPoint = onPointClick;
      return JSON.stringify(option);
    }, buildChartOption: (_, rows) => rows };
    if (name === '@douyinfe/semi-icons') return new Proxy({}, { get: () => () => null });
    if (name.startsWith('@douyinfe/semi-ui/')) return { __esModule: true, default: ({ title, children }) => title ?? children };
    if (name.endsWith('.css') || name === './DashboardPivotWidgetCard') return {};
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
  const { WidgetCard } = load('./DashboardWidgetCard');
  const { DashboardFilterPanel } = load('./DashboardFilterPanel');
  const { dashboardDataRevision } = load('./dashboardMetricValue');
  const scope = { userWorkspaceKey: 'owner', key: 'main' };
  const revision = (count, jobKey, workspace = scope, status = 'success') => dashboardDataRevision({
    config: { importJobs: [{ jobKey, status }] }, summary: { tableCounts: { sales: count } }, workspace,
  });
  assert.match(dashboardSection, /<WidgetCard\s+key=\{dataRevision\}/);
  assert.notEqual(revision(2, 'first'), revision(3, 'first'), 'append invalidates a mounted widget');
  assert.notEqual(revision(2, 'first'), revision(2, 'replace'), 'same-sized import also refreshes results');
  assert.notEqual(revision(2, 'first'), revision(2, 'first', { ...scope, userWorkspaceKey: 'other' }));
  assert.notEqual(revision(2, 'first'), revision(2, 'first', { ...scope, key: 'other' }));
  assert.equal(revision(2, 'a', scope, 'failed'), revision(2, 'b', scope, 'failed'));
  const payload = {
    workspace: { userWorkspaceKey: 'user-main', key: 'main' },
    summary: { tableCounts: { sales: 1 } },
    config: {
      tableFields: [], navigation: [{ type: 'table', tableKey: 'sales', name: '销售' }],
      tableViews: [{ viewKey: 'view', tableKey: 'sales', config: { search: 'A' } }],
      metricDefinitions: [{ metricKey: 'saved', metricType: 'formula', tableKey: 'sales', name: '退款率' }],
    },
    tableColumns: { sales: ['store', 'amount'] }, tableData: { sales: [{ store: 'sample', amount: '123' }] },
    chartCapabilities: { capabilities: [{ type: 'metric' }, { type: 'bar' }] },
  };
  const card = {
    id: 'card', type: 'metric', tableKey: 'sales', title: '金额', measure: 'amount', aggregation: 'sum',
    analysisDefinition: { metrics: [{ unit: 'currency' }], conditions: [] },
    analysisReceipt: { status: 'executed', reconciliation: { status: 'passed' } },
  };
  const render = (changes = {}, filters = []) => renderToStaticMarkup(React.createElement(WidgetCard, {
    widget: { ...card, ...changes }, payload, filters, editMode: false,
    onCrossFilter: (_, field, value, points) => { pointFilters = points; },
    onSetFieldFilter: (_, field, operator, value) => { selection = [field, operator, value]; },
  }));
  const result = (value, filteredRows = 2) => ({
    status: 'succeeded', result: { mode: 'aggregate', metricName: 'value', rows: [{ value }], filteredRows },
  });
  const crossTable = () => renderToStaticMarkup(React.createElement(WidgetCard, {
    widget: { id: 'linked', title: '跨表', type: 'bar', dataMode: 'relationship',
      relationship: { leftTableKey: 'sales', rightTableKey: 'shops', joinType: 'left',
        fieldMappings: [{ leftField: 'store', rightField: 'code' }],
        groupFields: [{ side: 'left', field: 'store' }], aggregation: 'count' } },
    payload: { ...payload, tableColumns: { ...payload.tableColumns, shops: ['code'] },
      config: { ...payload.config, relationships: [], navigation: [...payload.config.navigation, { type: 'table', tableKey: 'shops', name: '店铺' }] } },
    filters: [], editMode: false,
  }));
  const lastCrossTableResult = { groups: [{ outputName: 'store' }], metricName: 'count', rows: [{ store: 'A', count: 2 }] };
  query = { status: 'succeeded', result: lastCrossTableResult };
  assert.match(crossTable(), /双击联动/);
  assert.equal(typeof clickPoint, 'function');
  for (const status of ['succeeded', 'running', 'failed', 'canceled']) {
    query = { status, result: lastCrossTableResult, hasPreviousResult: true };
    const html = crossTable();
    assert.match(html, /上次结果/);
    assert.doesNotMatch(html, /双击联动/);
    assert.equal(clickPoint, undefined, 'Previous relationship rows must not change current filters');
  }
  const formula = { measure: undefined, aggregation: 'count', metricFormulaText: 'SAFE_DIVIDE(SUM([amount]),0)', valueFormat: 'percent' };
  const saved = { measure: undefined, aggregation: 'count', metricKey: 'saved', valueFormat: 'percent' };
  query = result(0.0012);
  for (const metric of [formula, saved]) assert.match(render(metric), /<strong>0\.12%<\/strong>/);
  query = result(0);
  assert.match(render(), /<strong>0\.00<\/strong>/);
  assert.match(render(formula), /<strong>0\.00%<\/strong>/);
  assert.match(render(), /保存时已对账/);
  const filter = { id: 'store-scope', sourceTableKey: 'sales', field: 'store', value: 'A', operator: 'equals' };
  assert.match(render({}, [filter]), /当前筛选待核验/);
  assert.match(render({ viewKey: 'view' }), /当前筛选待核验/);
  assert.match(render({}, [{ ...filter, sourceTableKey: 'other' }]), /保存时已对账/);
  assert.match(render({ analysisReceipt: { status: 'stale' } }), /口径已变更/);
  for (const empty of [null, undefined, '', '  ', false, 'invalid', Infinity]) {
    query = result(empty);
    assert.match(render(formula), /指标值为空或无效/);
    assert.doesNotMatch(render(saved), /<strong>|已对账/);
  }
  query = result(0, 0);
  assert.match(render(formula), /当前范围无数据/);
  for (const aggregation of ['count', 'count-distinct']) assert.match(render({ aggregation }), /<strong>0<\/strong>/);
  const failure = { status: 'failed', error: 'synthetic failure' };
  const sourceExport = () => {
    renderToStaticMarkup(React.createElement(DashboardFilterPanel, {
      payload, scope: 'table', tableKey: 'sales', filters: [], setFilters() {},
    }));
    return buttons['导出 CSV'];
  };
  for (query of [failure, { ...result(5), hasPreviousResult: true }, { status: 'running' }, result(0, 0)]) {
    assert.equal(sourceExport().disabled, true, 'source export requires a current, successful preview');
  }
  query = result(5, 10001);
  sourceExport();
  assert.equal(buttons['仅导出前 10,000 行'].title, '共匹配 10,001 行，仅导出前 10,000 行');
  delete buttons['仅导出前 10,000 行'];
  query = result(5);
  assert.equal(sourceExport().disabled, false);
  const beforeReplace = requests.at(-1).revision;
  payload.config.importJobs = [{ jobKey: 'same-size-replacement', status: 'succeeded' }];
  sourceExport();
  assert.notEqual(requests.at(-1).revision, beforeReplace, 'table preview must refresh after same-size replacement');
  delete payload.config.importJobs;
  const previewCount = requests.length;
  panelFilters = [{ ...filter, enabled: true, field: 'removed' }];
  assert.equal(sourceExport().disabled, true);
  panelFilters[0].field = 'store';
  payload.config.tableFields = payload.tableColumns.sales.map(name => ({ tableKey: 'sales', name, filterable: false }));
  assert.equal(sourceExport().disabled, true);
  assert.equal(requests.length, previewCount, 'a lost filter must not result in an unfiltered preview');
  panelFilters[0].enabled = false;
  sourceExport();
  assert.equal(requests.length, previewCount + 1);
  panelFilters = undefined;
  payload.config.tableFields = [];
  query = failure;
  for (const metric of [formula, saved]) {
    assert.match(render(metric), /暂无统计结果/);
    assert.doesNotMatch(render(metric), /样本兜底|已对账|<strong>\d/);
    assert.doesNotMatch(render({ ...metric, type: 'bar', dimension: 'store' }), /样本兜底|sample|已对账/);
  }
  assert.match(render({ type: 'bar', dimension: 'store' }), /样本兜底/);
  query = { ...result(5), ...failure, hasPreviousResult: true };
  assert.match(render(), /上次结果/);
  const staleChart = render({ type: 'bar', dimension: 'store' });
  assert.match(staleChart, /上次结果/);
  assert.doesNotMatch(staleChart, /双击联动|明细下钻/);
  assert.doesNotMatch(render(), /已对账|明细下钻/);
  query = result(null);
  query.result.rows = [{ store: 'valid', value: 0 }, { store: 'unknown', value: null }];
  const chart = render({ ...formula, type: 'bar', dimension: 'store' });
  assert.match(chart, /valid/);
  assert.match(chart, /已略过 1 个空值或无效值/);
  assert.doesNotMatch(chart, /unknown/);

  const previous = query;
  query = { status: 'running', loading: true, elapsedMs: 10, hasPreviousResult: true,
    result: { mode: 'detail', columns: ['store'], rows: [{ store: '原门店' }], filteredRows: 1 } };
  assert.match(render({ type: 'table' }), /上次结果[\s\S]*原门店/);
  const capabilities = payload.chartCapabilities;
  payload.chartCapabilities = JSON.parse(fs.readFileSync(path.join(projectRoot, 'config/chart_capabilities.json'), 'utf8'));
  payload.tableColumns.sales.push('region');
  query = result(null);
  query.result.groups = [{ outputName: 'store' }, { outputName: 'region' }];
  query.result.rows = ['', '（空值）', '未分类', 'amount'].map((region, value) => ({ store: 'A', region, value }));
  for (const type of ['stacked-bar', 'heatmap', 'treemap']) {
    const markup = render({ type, dimension: 'store', secondaryDimension: 'region' });
    for (const label of ['（空值 · 2）', '（空值）', '未分类', 'amount']) assert(markup.includes(label), markup);
    for (const label of ['（空值 · 2）', '（空值）', '未分类']) {
      clickPoint('A', label);
      assert.deepEqual(pointFilters.map(p => [p.field, p.operator, p.value]), [
        ['store', 'equals', 'A'], label === '（空值 · 2）' ? ['region', 'empty', ''] : ['region', 'equals', label],
      ]);
    }
    clickPoint('A');
    assert.equal(pointFilters, undefined, 'a parent click has no secondary dimension');
  }
  payload.tableColumns.sales.pop();
  payload.chartCapabilities = capabilities;
  query = previous;
  const { DashboardSlicerControls } = load('./DashboardSlicerControls');
  function selectBlank(multi, activeFilter, name = '（空值 · 2）') {
    options.clear();
    const calls = [];
    renderToStaticMarkup(React.createElement(DashboardSlicerControls, {
      widget: { id: 's', slicerMultiSelect: multi }, dimension: 'store', activeFilter, blank: '（空值 · 2）',
      items: ['（空值）', '（空值 · 2）'].map(name => ({ name, value: 1 })),
      onSetFilter: (...args) => calls.push(args.slice(0, 3)), onClearFilter: () => calls.push('clear'),
    }));
    assert.equal(options.get('（空值 · 2）')['aria-selected'], activeFilter?.operator === 'empty');
    options.get(name).onClick({ stopPropagation() {} });
    return calls;
  }
  for (const multi of [false, true]) {
    assert.deepEqual(selectBlank(multi), [['store', 'empty', '']]);
    assert.deepEqual(selectBlank(multi, { operator: 'empty', value: '' }), ['clear']);
  }
  assert.deepEqual(selectBlank(false, undefined, '（空值）'), [['store', 'equals', '（空值）']]);
  assert.deepEqual(selectBlank(true, { operator: 'in', value: '["A"]' }), []);
  assert.deepEqual(selectBlank(true, { operator: 'empty', value: '' }, '（空值）'), []);
  const rangeWidget = { type: 'slicer', dimension: 'amount', slicerDisplay: 'range', measure: undefined };
  const rangeRules = [['between', '[0,10]'], ['gte', '0'], ['lt', '5']].map(([operator, value], i) => ({
    id: operator, operator, value, field: 'amount', sourceTableKey: 'sales', origin: 'interactive-filter',
    sourceWidgetId: i ? 'histogram' : card.id, enabled: true,
  }));
  render(rangeWidget, rangeRules);
  assert.deepEqual(requests.at(-1).request.filters.map(f => f.operator), ['between', 'gte', 'lt']);
  render({ ...rangeWidget, slicerDisplay: 'list' }, rangeRules);
  assert.deepEqual(requests.at(-1).request.filters.map(f => f.operator), ['gte', 'lt']);
  const list = { ...rangeWidget, slicerDisplay: 'list' };
  for (const status of ['running', 'failed']) {
    query = { status, error: status === 'failed' ? 'failed' : '', hasPreviousResult: true,
      result: { mode: 'aggregate', groups: [{ outputName: 'store' }], rows: [{ store: '华北', 记录数: 4 }] } };
    options.clear();
    render(list);
    assert.equal(options.size, 0, 'a previous dimension must not supply clickable options');
  }
  const sample = payload.tableData.sales;
  payload.tableData.sales = [null, ' ', '未填写', '（空值）'].map(store => ({ store }));
  query = { status: 'failed', error: 'failed' };
  options.clear();
  render({ ...list, dimension: 'store' });
  for (const label of ['（空值 · 2）', '未填写', '（空值）']) {
    options.get(label).onClick({ stopPropagation() {} });
    assert.deepEqual(selection, label === '（空值 · 2）' ? ['store', 'empty', ''] : ['store', 'equals', label]);
  }
  payload.tableData.sales = sample;
  query = previous;

  // A saved metric may have its own row filters, including one-sided ranges.
  // Reopen the dashboard, then drive both export entry points and save the drilldown.
  const { restoreDashboardState, getDashboardWidgetSourceSummary } = load('./dashboardModel');
  const { useDashboardEditorController } = load('./useDashboardEditorController');
  const { DashboardDrilldownPanel } = load('./DashboardDrilldownPanel');
  const sort = { field: 'amount', direction: 'desc' };
  const metricFilter = { field: 'amount', operator: 'between', value: ['', 10] };
  const definition = payload.config.metricDefinitions[0];
  definition.filters = [metricFilter];
  payload.summary = { tableCounts: { sales: 100 } };
  Object.assign(payload.config.tableViews[0].config, { sort, columns: ['amount', 'store'], searchTerms: ['shop 12'] });
  const config = { schemaVersion: 1, ...saved, metricName: definition.name, viewKey: 'view' };
  const restore = (overrides) => {
    payload.config.dashboardModules = [{ moduleKey: 'm', dashboardKey: 'd', sourceKey: 'sales', chartType: 'metric', title: '退款率', config, ...overrides }];
    return restoreDashboardState(payload, 'd').widgets[0];
  };
  payload.tableColumns.sales.push('order_number');
  payload.tableData.sales[0].order_number = '12';
  for (const aggregation of ['sum', 'count-distinct']) {
    const title = '按 order_number 统计';
    const explicit = restore({ title, config: { schemaVersion: 1, measure: 'order_number', aggregation } });
    assert.equal(explicit.measure, 'order_number');
    assert.equal(explicit.title, title);
    render(explicit);
    assert.equal(requests.at(-1).request.measure, 'order_number');
    assert.equal(requests.at(-1).request.aggregation, aggregation);
  }
  payload.tableColumns.sales.pop();
  delete payload.tableData.sales[0].order_number;
  const basic = { metricKey: 'total', metricType: 'basic', tableKey: 'sales', name: '销售金额', field: 'amount', aggregation: 'sum' };
  payload.config.metricDefinitions = [{ ...basic, tableKey: 'other', name: '其他表金额' }, basic];
  const basicBar = restore({
    chartType: 'bar', config: { ...config, metricKey: basic.metricKey, metricName: '旧名称', dimension: 'store', sortBy: 'metric' },
  });
  assert.match(render(basicBar, [filter]), /基础指标 · 销售金额/);
  assert.equal(requests.at(-1).request.metricKey, basic.metricKey);
  assert.equal(requests.at(-1).request.sort[0].field, basic.name, 'sort by the live metric output, not COUNT or the saved name');
  render({ ...basicBar, sortBy: 'dimension' });
  assert.equal(requests.at(-1).request.sort[0].field, 'store');
  payload.config.metricDefinitions = [definition];
  const restored = restore();
  let selected = restored;
  assert.equal(restored.metricName, definition.name);
  for (const widget of [restored, restore({ chartType: 'bar' })]) {
    render(widget, [filter]);
    assert.equal(requests.at(-1).request.metricKey, 'saved', 'reopening the dashboard must not switch to COUNT');
    if (widget.type === 'bar') assert.equal(requests.at(-1).request.sort[0].field, definition.name);
  }
  const { filters, search, searchTerms } = requests.at(-1).request;
  assert.deepEqual(searchTerms, ['shop 12']);
  assert.equal(search, 'A');
  assert.equal(filters[0].field, 'store');
  const sourceVersion = 'a'.repeat(64), queryVersion = 'b'.repeat(64);
  query = { status: 'succeeded', result: { mode: 'detail', sourceVersion, queryVersion, rangeVersion:'c'.repeat(64),
    rows: [], filteredRows: 7, totalRows: 100, filters: [metricFilter, ...filters] } };
  let linked;
  const props = { payload, filters: [filter], dataRevision: 'refresh-2', setFilters: update => { linked = update([])[0]; } };
  let controller, view;
  function Controller() {
    controller = useDashboardEditorController({ ...props, widgets: [selected], exportWidget: selected, layout: [],
      cardPreview: selected.type === 'table' ? query.result : { mode: 'aggregate', sourceVersion }, refreshQueries: assert.fail });
    return null;
  }
  renderToStaticMarkup(React.createElement(Controller));
  assert.equal(controller.exportFilteredCount, 7);
  assert.deepEqual([controller.retryCount, controller.hasColumns], [false, true]);
  const count = requests.at(-1);
  assert.equal(count.revision, props.dataRevision);
  assert.equal(count.request.expectedSourceVersion, sourceVersion);
  assert.deepEqual(count.request.previewColumns, ['amount']);
  assert.deepEqual(count.request.columns, ['amount', 'store']);
  assert.deepEqual(count.request.sort, [sort]);
  assert.equal(count.request.metricKey, 'saved');
  assert.deepEqual(count.request.filters, filters);
  const { buildPivotCellFilters } = load('./pivotModel');
  controller.applyChartCrossFilter({ ...selected, type: 'line', dataMode: 'relationship', timeGrain: 'month', crossFilter: true,
    relationship: { leftTableKey: 'sales', rightTableKey: 'refunds', groupFields: [{ field: 'store', side: 'left' }] },
  }, 'store', '2026-03');
  assert.deepEqual([linked.operator, linked.value], ['equals', '2026-03'], 'relationship lines group raw values');
  for (const [timeGrain, value, range] of [
    ['day', '2026-05-32'], ['month', '2026-13'], ['quarter', ' 2026-Q2 '], ['year', '2025-Q5'],
    ['day', '2025-02-29'], ['month', '2024-02', ['2024-02-01', '2024-02-29']],
    ['quarter', '2026-Q2', ['2026-04-01', '2026-06-30']], ['year', '2025', ['2025-01-01', '2025-12-31']],
  ]) {
    controller.applyChartCrossFilter({ ...selected, type: 'line', crossFilter: true, drillDown: false, timeGrain }, 'store', value);
    assert.equal(linked.operator, range ? 'between' : 'equals', value);
    assert.equal(linked.value, range ? JSON.stringify(range) : value);
    const pivot = buildPivotCellFilters({ rows: [{ field: 'store', timeGrain }], columns: [] }, [value]);
    assert.equal(pivot[0].operator, range ? 'gte' : 'equals', value);
    assert.equal(pivot[0].value, range?.[0] ?? value);
    if (range) assert.deepEqual([pivot[1].operator, pivot[1].value], ['lte', range[1]]);
  }
  void controller.exportFilteredRows();
  const showDetail = () => renderToStaticMarkup(React.createElement(DashboardDrilldownPanel, {
    ...props, drilldown: { widget: selected, sourceVersion }, onSaveDrilldownView: (_, config) => { view = config; },
  }));
  showDetail();
  const page = requests.at(-1);
  assert.equal(page.revision, props.dataRevision);
  assert.deepEqual(page.request, {
    mode: 'detail', tableKey: 'sales', metricKey: 'saved', columns: ['amount', 'store'], filters, expectedSourceVersion: sourceVersion,
    search, searchTerms, searchColumns: ['store', 'amount'], sort: [sort], offset: 0, limit: 50,
  });
  void buttons['导出明细'].onClick();
  assert.deepEqual(exports, Array(2).fill({ ...page.request, expectedQueryVersion: queryVersion, limit: 10000 }));
  buttons['保存为视图'].onClick();
  assert.equal(view.filters[0].value, '["",10]');
  assert.equal(view.filters[1].field, 'store');
  assert.deepEqual(view.sort, sort);
  assert.equal(view.search, search);
  assert.deepEqual(view.searchTerms, searchTerms);
  assert.deepEqual(view.searchColumns, page.request.searchColumns);
  const smallResult = query;
  query = { ...query, result: { ...query.result, filteredRows: 10002, totalRows: 20000 } };
  renderToStaticMarkup(React.createElement(Controller));
  assert.match(controller.exportSummary.exportActionLabel, /^仅导出前 10,000 行.*10002/);
  showDetail();
  assert.equal(buttons['仅导出前 10,000 行'].title, '共匹配 10,002 行，仅导出前 10,000 行');
  query = smallResult;
  for (const viewKey of ['view', undefined]) {
    selected = restore({ chartType: 'table', config: { ...config, viewKey } });
    render(selected, [filter]);
    const detail = requests.at(-1).request;
    assert.equal(detail.mode, 'detail');
    assert.equal(detail.metricKey, 'saved', 'the detail card needs the metric definition filters');
    const beforeCount = requests.length;
    renderToStaticMarkup(React.createElement(Controller));
    assert.equal(requests.length, beforeCount, 'a table reuses the visible preview instead of independently recounting');
    assert.equal(controller.exportFilteredCount, 7);
    showDetail();
    assert.equal(requests.at(-1).request.metricKey, 'saved', 'table drilldown must use the same metric');
    const confirmed = query;
    query = failure;
    assert.doesNotMatch(render(selected), /样本明细|>sample</);
    query = confirmed;
  }
  selected = restored;
  query = { ...query, ...failure, hasPreviousResult: true };
  showDetail();
  assert(buttons['导出明细'].disabled && buttons['保存为视图'].disabled);
  renderToStaticMarkup(React.createElement(Controller));
  assert.equal(controller.exportFilteredCount, undefined, 'failed counts cannot use the last result or sample length');
  assert.equal(controller.retryCount, true);
  let rechecked = 0;
  query = { ...query, retry: () => rechecked++ };
  renderToStaticMarkup(React.createElement(Controller));
  void controller.exportFilteredRows();
  assert.equal(rechecked, 1);
  assert.equal(exports.length, 2, 'count retry must never start a download');
  function assertBrokenSource(widget, expectedMetric = 'saved') {
    selected = widget;
    assert.equal(widget.metricKey ?? '', expectedMetric);
    assert(getDashboardWidgetSourceSummary(payload, widget).exportUnavailableReason);
    const before = requests.length;
    assert.match(render(widget), /missing-source-state/);
    renderToStaticMarkup(React.createElement(Controller));
    void controller.exportFilteredRows();
    showDetail();
    assert(buttons['导出明细'].disabled && buttons['保存为视图'].disabled);
    assert.equal(requests.length, before, 'a broken source must not broaden any query');
    assert.equal(exports.length, 2);
  }
  assertBrokenSource(restore({ config: { schemaVersion: 1, measure: '已删除金额', aggregation: 'sum' } }), '');
  assertBrokenSource(restore({ chartType: 'bar', config: { ...config, dimension: '已删除店铺' } }));
  for (const invalid of [{ ...definition, enabled: false }, { ...definition, tableKey: 'other' }, null]) {
    payload.config.metricDefinitions = invalid ? [invalid] : [];
    assertBrokenSource(restore());
    assertBrokenSource(restore({ chartType: 'table' }));
  }
  payload.config.metricDefinitions = [definition];
  const { getWidgetFilterEditor } = load('./dashboardModel');
  const gone = { field: '旧净额', operator: 'gt', value: 0, enabled: true };
  const local = restore({ config: { ...config, filters: [gone] } });
  assertBrokenSource(local);
  const editor = getWidgetFilterEditor(local, payload.tableColumns.sales, payload.tableColumns.sales);
  assert(editor.editable && editor.filters[0].value === '0');
  assert.deepEqual(editor.missing, ['旧净额']);
  const repaired = { ...local, filters: [] };
  assert.equal(getDashboardWidgetSourceSummary(payload, repaired).kind, 'view');
  assert.equal(getDashboardWidgetSourceSummary(payload, { ...local, filters: [{ ...gone, enabled: false }] }).kind, 'view');
  const viewConfig = payload.config.tableViews[0].config;
  for (const badFilters of [[gone], { 旧净额: { operator: 'gt', value: 0 } }]) {
    viewConfig.filters = badFilters;
    assertBrokenSource(restore());
  }
  viewConfig.filters = [{ ...gone, enabled: false }];
  assert.equal(getDashboardWidgetSourceSummary(payload, restore()).kind, 'view');
  delete viewConfig.filters;
  const calculated = { tableKey: 'sales', name: gone.field, valueType: 'number', enabled: true };
  payload.config.calculatedFields = [calculated];
  const scoped = restore({ config: { ...config, filters: [gone] } });
  render(scoped);
  assert.equal(requests.at(-1).request.filters[0].field, gone.field);
  assert.equal(requests.at(-1).request.filters[0].value, '0');
  selected = scoped;
  renderToStaticMarkup(React.createElement(Controller));
  assert(requests.at(-1).request.filters.some(rule => rule.field === gone.field));
  showDetail();
  assert(requests.at(-1).request.filters.some(rule => rule.field === gone.field));
  calculated.enabled = false;
  assertBrokenSource(scoped);
  calculated.enabled = true;
  const fields = { schemaVersion: 1, dimension: 'store', measure: 'amount', aggregation: 'sum' };
  for (const chartType of ['stacked-bar', 'heatmap', 'treemap', 'scatter']) {
    const role = chartType === 'scatter' ? 'secondaryMeasure' : 'secondaryDimension';
    const secondary = value => restore({ chartType, config: { ...fields, [role]: value } });
    const stale = secondary('已删除的字段');
    assert.equal(stale[role], '已删除的字段');
    assertBrokenSource(stale, '');
    const valid = secondary(gone.field);
    render(valid);
    const request = requests.at(-1).request;
    assert.equal(chartType === 'scatter' ? request.measures[1].field : request.groupFields[1], gone.field);
    const primary = chartType === 'scatter' ? fields.measure : fields.dimension;
    assert.equal(secondary(primary)[role], secondary(undefined)[role], 'duplicate roles keep the standard fallback');
  }
  delete payload.config.calculatedFields;
  const tableCard = restore({ chartType: 'table', config: { schemaVersion: 1, viewKey: 'view' } });
  const oldConfig = payload.config.tableViews[0].config;
  const projection = { columns: ['store', '品类'], sort: { field: '品类', direction: 'asc' },
    filters: [{ id: 'outer', field: '品类', operator: 'notEmpty', enabled: true }] };
  for (const broken of [
    projection, { columns: ['store'], sort: projection.sort }, { searchColumns: ['品类'], search: 'T' },
  ]) {
    payload.config.tableViews[0].config = broken;
    assertBrokenSource(tableCard, '');
  }
  payload.config.tableViews[0].config = projection;
  payload.detailFieldSources = { sales: { 品类: 'sku' } };
  assertBrokenSource(restore());
  selected = tableCard;
  render(selected);
  assert.deepEqual(requests.at(-1).request.columns, projection.columns);
  assert.equal(requests.at(-1).request.filters[0].field, '品类');
  assert.deepEqual(requests.at(-1).request.sort, [projection.sort]);
  showDetail();
  assert.deepEqual(requests.at(-1).request.columns, projection.columns);
  delete payload.detailFieldSources;
  payload.config.tableViews[0].config = oldConfig;
  assertBrokenSource(restore({ sourceKey: 'gone' }));
  assert.equal(selected.tableKey, 'gone');
  payload.config.tableViews[0].tableKey = 'other';
  assertBrokenSource(restore());
  payload.config.tableViews = [];
  assertBrokenSource(restore());
  const unbound = restore({ sourceKey: '', config: { schemaVersion: 1, metricFormulaText: 'SUM([amount])' } });
  assert(!unbound.tableKey && getDashboardWidgetSourceSummary(payload, unbound).exportUnavailableReason);
  selected = load('./dashboardWidgetModel').retargetWidgetToTable(payload, payload.config.navigation, selected, 'sales');
  assert(!selected.viewKey && !selected.metricKey);
  query = result(7);
  assert.doesNotMatch(render(selected), /missing-source-state/);
  renderToStaticMarkup(React.createElement(Controller));
  assert.equal(controller.exportSummary.exportTableKey, 'sales');
  assert.equal(requests.at(-1).request.tableKey, 'sales');
  openDetail = { widget: restored };
  renderToStaticMarkup(React.createElement(Controller));
  assert.equal(controller.drilldown, null, 'a deleted view cannot keep a previous drilldown open');
  openDetail = { widget: { ...selected, metricKey: 'older-formula' } };
  renderToStaticMarkup(React.createElement(Controller));
  assert.equal(controller.drilldown.widget, selected, 'refresh uses the current definition of the same widget');
}
try { testDashboardMetricResults(); } catch (error) {
  findings.push({ rule: 'dashboard-metric-results', detail: error.stack || String(error) });
}

// Drive the real hook's effects through a revision change and out-of-order responses.
async function testTableQueryRefresh() {
  const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
  const ts = require('typescript');
  const cells = [], effects = [], pending = [];
  let cursor, active;
  const react = {
    useCallback: (fn) => fn, useMemo: (fn) => fn(),
    useState(initial) {
      const slot = cursor++;
      if (!(slot in cells)) cells[slot] = initial;
      return [cells[slot], (value) => { cells[slot] = value; }];
    },
    useEffect(effect, deps) {
      const slot = cursor++, prev = cells[slot];
      if (prev && deps.every((value, i) => value === prev.deps[i])) return;
      effects.push(() => { prev?.cleanup?.(); cells[slot] = { deps, cleanup: effect() }; });
    },
  };
  const operation = {
    begin: () => active = { controller: new AbortController() }, abandon: () => { active = null; },
    canPublish: (lease) => lease === active, complete() {}, status: 'succeeded', fail: assert.fail,
  };
  const deps = {
    react, './useOperationRequest': { useOperationRequest: () => operation },
    './operationStatus': operationStatus,
    './workspaceClient': compileRequestModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceClient.ts'), 'utf8'), {}),
    './sourceApi': { queryTable: (request) => new Promise(resolve => pending.push({ request, resolve })) },
  };
  const exports = {};
  new Function('require', 'exports', ts.transpileModule(hookSection, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText)(name => deps[name], exports);
  const preview = { tableKey: 'sales', mode: 'detail', sourceVersion: 'a'.repeat(64), queryVersion: 'b'.repeat(64), rangeVersion: 'd'.repeat(64),
    filteredRows: 1, totalRows: 5, columns: ['price'], rows: [{ price: 10 }] };
  assert(exports.matchesExportPreview(preview, preview));
  assert(!exports.matchesExportPreview({}, {}), 'a missing version is never evidence of agreement');
  const priced = { ...preview, columns: ['price'], filteredRows: 3, offset: 1, rows: [{ price: 10 }, { price: 10 }] };
  const prices = (...values) => ({ ...priced, offset: 0, columns: ['id', 'price'], rows: values.map((price, id) => ({ id, price })) });
  assert(exports.matchesExportPreview(priced, prices(20, 10, 10)), 'a narrow preview must agree at the original page offset');
  assert(!exports.matchesExportPreview(priced, prices(10, 10, 20)), 'same values in a different order are stale');
  assert(!exports.matchesExportPreview(priced, prices(20, 10, 999)), 'each previewed occurrence must still be present');
  assert(!exports.matchesExportPreview(prices(10, 20, 30), prices(10, 20, 999)));
  assert(exports.matchesExportPreview({ ...priced, filteredRows: 10001, offset: 10000, rows: [{ price: 9 }] },
    { ...priced, filteredRows: 10001, offset: 0, rows: Array(10000).fill({ price: 1 }) }));
  for (const size of [9999, 10000, 10001]) {
    const verified = { ...preview, filteredRows: size, totalRows: size };
    const delivered = { ...verified, rows: Array(Math.min(size, 10000)).fill({ price: 10 }) };
    assert(exports.matchesExportPreview(verified, delivered));
    assert(!exports.matchesExportPreview(verified, { ...delivered, queryVersion: 'c'.repeat(64) }));
    assert(!exports.matchesExportPreview(verified, { ...delivered, sourceVersion: 'c'.repeat(64) }));
    assert(!exports.matchesExportPreview(verified, { ...delivered, rows: [{ price: 99 }, ...delivered.rows.slice(1)] }));
  }
  for (const patch of [{ tableKey: 'other' }, { mode: 'aggregate' }, { filteredRows: 0 }, { totalRows: 6 }, { rows: [] },
    { queryVersion: undefined }, { sourceVersion: undefined }, { rangeVersion:undefined }, { rangeVersion:'b'.repeat(64) }]) {
    assert.equal(exports.matchesExportPreview(preview, { ...preview, ...patch }), false);
  }
  assert.match(fs.readFileSync(path.join(projectRoot, 'frontend/src/DashboardFilterPanel.tsx'), 'utf8'),
    /exportDetailCsv\([\s\S]*?}, preview\);\s*if \(outcome === 'stale'\) sourceQuery\.restart\(\);/);
  assert.match(fs.readFileSync(path.join(projectRoot, 'frontend/src/detailCsvExport.ts'), 'utf8'),
    /!matchesExportPreview\(preview, tableQuery\)[\s\S]*?return stale\(\)[\s\S]*?downloadCsv\(/);
  function render(revision, tableKey = 'sales', search = '', query = {}) {
    cursor = 0;
    const payload = { workspace: { key: 'main', userWorkspaceKey: 'user-main' }, config: {} };
    const state = exports.useTableQueryResult(payload, { tableKey, search, ...query }, revision);
    effects.splice(0).forEach(effect => effect());
    return state;
  }
  render('first');
  pending[0].resolve({ tableQuery: { tableKey: 'sales', filteredRows: 5 } });
  await Promise.resolve();
  assert.equal(render('first').result.filteredRows, 5);
  assert.equal(pending.length, 1);
  assert.equal(render('next').result, null, 'refresh cannot show the count from the old import');
  assert.deepEqual(pending[1].request, pending[0].request, 'revision is local, outside the query protocol');
  render('last');
  pending[2].resolve({ tableQuery: { tableKey: 'sales', filteredRows: 8 } });
  pending[1].resolve({ tableQuery: { tableKey: 'sales', filteredRows: 4 } });
  await Promise.resolve();
  assert.equal(render('last').result.filteredRows, 8);
  assert.equal(render('last', 'sales', 'new filter').hasPreviousResult, true);
  assert.equal(render('last', 'other').result, null, 'switching source cannot display the previous table');
  const chart = { mode: 'aggregate', groupFields: ['store'], measure: 'amount', aggregation: 'sum' };
  const draw = changes => render('last', 'sales', '', { ...chart, ...changes });
  draw();
  pending.at(-1).resolve({ tableQuery: { tableKey: 'sales', mode: 'aggregate', rows: [{ store: 'A', sum_amount: 9 }] } });
  await Promise.resolve();
  assert.equal(draw({ filters: [{ field: 'store', operator: 'equals', value: 'A' }] }).hasPreviousResult, true);
  for (const change of [
    { groupFields: [] }, { groupFields: ['product'] }, { measure: 'cost' }, { aggregation: 'avg' },
    { histogram: { field: 'amount', bins: 2 } }, { metricKey: 'saved' }, { metricFormulaText: 'SUM([cost])' },
    { mode: 'detail', columns: ['store'] },
  ]) assert.equal(draw(change).result, null, 'a new metric or layout must not reinterpret prior groups');
}
await testTableQueryRefresh();

// A server cancel can complete after a new query starts or the original succeeds.
async function testLateCancel() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const cells = [];
  let cursor, settled;
  const modules = {
    react: {
      useCallback: fn => fn, useEffect() {},
      useRef: current => cells[cursor++] ??= { current },
      useState(initial) {
        const i = cursor++;
        if (!(i in cells)) cells[i] = initial;
        return [cells[i], value => { cells[i] = typeof value === 'function' ? value(cells[i]) : value; }];
      },
    },
    './operationApi': {
      createOperationKey: () => 'synthetic',
      requestOperationCancel: async () => {},
      cancelOperationAndWait: () => new Promise(resolve => { settled = resolve; }),
      isTerminalOperation: () => true,
    },
    './workspaceClient': { getWorkspaceRequestScope: () => ({ userWorkspaceKey: 'user', workspaceKey: 'sandbox' }) },
    './operationStatus': operationStatus,
    './apiErrors': {},
  };
  for (const [name, source] of [['./useLatestRequest', latestRequestSection], ['./useOperationRequest', operationHookSection]]) {
    new Function('require', 'exports', ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    }).outputText)(key => modules[key], modules[name] = {});
  }
  const render = () => {
    cursor = 0;
    return modules['./useOperationRequest'].useOperationRequest('table-query');
  };
  render().begin();
  const stale = render().cancel();
  const next = render().begin();
  settled({ status: 'canceled' });
  await stale;
  assert.equal(render().status, 'running');
  assert(render().isCurrent(next));
  const raced = render().cancel();
  render().complete(next);
  settled({ status: 'succeeded' });
  await raced;
  assert.equal(render().status, 'succeeded');
  const last = render().begin();
  const cancel = render().cancel();
  settled({ status: 'canceled' });
  await cancel;
  assert.equal(render().status, 'canceled');
  assert(last.controller.signal.aborted);
}
await testLateCancel();

// Exercise the actual scoped transport with synthetic responses; no live server is contacted.
async function testQueryBatchTransport() {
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
    widgetTableKey: 'fixture', columns: ['amount'], effectiveFilters: [], viewSearch: '', searchScope: {},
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
  const detail = widgetExpression('tableQueryRequest', { ...planScope, source: {}, widget: { type: 'table' }, visibleColumns: ['amount'], viewColumns: ['amount', 'item'], viewSort: [], tableRowLimit: 8 }, true);
  assert.deepEqual(detail, { mode: 'detail', tableKey: 'fixture', filters: [], search: '', columns: ['amount', 'item'], previewColumns: ['amount'], sort: [], limit: 8, offset: 0 });
  for (const type of ['metric', 'text', 'table', 'slicer']) {
    assert.deepEqual(widgetExpression('chartRows', { widget: { type } }, true), [], 'non-chart cards must skip chart-row conversion');
    assert.equal(widgetExpression('inferredSecondaryMeasure', { widget: { type } }), '', 'non-scatter cards must skip second-measure inference');
  }
  let chartBuilds = 0;
  const chartScope = {
    widget: { type: 'bar' }, chartRows: [], selectedFormulaMetric: undefined, selectedBasicMetric: undefined,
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
    const queryResult = { ...queryRequest, rows: [], totalRows: 0, filteredRows: 0,
      sourceVersion: 'a'.repeat(64), queryVersion: 'b'.repeat(64), rangeVersion:'d'.repeat(64), queryReceipt: { requestId: 'view-export' } };
    const receipt = { operationKey: 'view-export', status: 'succeeded', kind: 'table-query', ...explicitScope };
    const signal = new AbortController().signal;
    transport = async () => json({ tableQuery: queryResult, operation: receipt });
    assert.deepEqual(await queryTable(queryRequest, { operationKey: receipt.operationKey, signal, requestScope: explicitScope }),
      { tableQuery: queryResult, operation: receipt });
    const [exported] = calls;
    assert.equal(JSON.parse(exported.init.body).versioned, true);
    assert.equal(exported.init.signal, signal);
    const headers = new Headers(exported.init.headers);
    assert.equal(headers.get('X-BI-User-Workspace-Key'), explicitScope.userWorkspaceKey);
    assert.equal(headers.get('X-BI-Workspace-Key'), explicitScope.workspaceKey);
    assert.equal(headers.get('X-BI-Operation-Key'), receipt.operationKey);
    for (const invalid of [
      { operation: { ...receipt, workspaceKey: 'other' } }, { operation: { ...receipt, userWorkspaceKey: 'other' } },
      { operation: { ...receipt, operationKey: 'old' } }, { operation: { ...receipt, status: 'canceled' } },
      { tableQuery: { ...queryResult, queryReceipt: { requestId: 'old' } } }, { tableQuery: { ...queryResult, tableKey: 'old' } },
      { tableQuery: { ...queryResult, offset: 50 } },
    ]) {
      transport = async () => json({ tableQuery: queryResult, operation: receipt, ...invalid });
      await assert.rejects(queryTable(queryRequest, { operationKey: receipt.operationKey, requestScope: explicitScope }), /回执不匹配/);
    }
    const { queryRelationship, previewRelationship, fetchRelationshipValidationHistory } = load('./relationshipApi');
    const relation = { leftTableKey: 'left', rightTableKey: 'right', fieldMappings: [{ leftField: 'id', rightField: 'id' }], joinType: 'left' };
    const sources = { left: queryResult.sourceVersion, right: 'c'.repeat(64) };
    const versioned = { ...relation, versioned: true };
    const relationReply = {
      relationshipQuery: { ...relation, sourceVersions: sources, queryReceipt: queryResult.queryReceipt },
      operation: { ...receipt, kind: 'relationship-query' },
    };
    const linked = { ...queryResult, externalFields:['refund'], sourceVersions: { fixture:sources.left, right:sources.right } };
    const { isTableQueryEnvelope } = load('./sourceApi');
    assert.ok(isTableQueryEnvelope({ tableQuery: linked }));
    for (const sourceVersions of [undefined, { fixture:sources.left }, { fixture:sources.right,right:sources.left }]) {
      assert.equal(isTableQueryEnvelope({ tableQuery:{ ...linked, sourceVersions } }),false);
    }
    const read = () => queryRelationship(versioned, { signal, operationKey: receipt.operationKey, requestScope: explicitScope });
    transport = async () => json(relationReply);
    assert.deepEqual(await read(), relationReply);
    for (const patch of [
      { sourceVersions: { left: sources.left } }, { rightTableKey:'other' }, { queryReceipt: { requestId:'late' } },
    ]) {
      transport = async () => json({ ...relationReply, relationshipQuery:{ ...relationReply.relationshipQuery,...patch } });
      await assert.rejects(read(), /跨表来源版本或回执不匹配/);
    }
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
