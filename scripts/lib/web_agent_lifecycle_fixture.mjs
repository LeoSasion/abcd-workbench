import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { compileTypeScriptFixture, createHookFixture } from './typescript_fixture.mjs';

function agentCompiler(root) {
  const source = path.join(root, 'frontend/src');
  const ts = createRequire(path.join(source, 'webAgentApi.ts'))('typescript');
  return (file, imported = {}, globals = {}) => (
    compileTypeScriptFixture(ts, fs.readFileSync(path.join(source, file), 'utf8'), file)(imported, globals)
  );
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

export async function assertWebAgentLifecycle(root) {
  const compile = agentCompiler(root);
  await assertWebAgentActionTransitions(compile);
  await assertWebAgentSessionWrites(compile);
  const scopeA = { userWorkspaceKey: 'fixture-a', workspaceKey: 'main' };
  const sameParentB = { ...scopeA, workspaceKey: 'fixture-b' };
  const sameSandboxB = { ...scopeA, userWorkspaceKey: 'fixture-b' };
  const storage = new Map();
  const globals = { window: { localStorage: {
    getItem(key) { return storage.get(key) ?? null; },
    setItem(key, value) { storage.set(key, value); },
  } } };
  const identity = { sessionKey: 'session', workflowKey: 'workflow', actionKey: 'action', eventType: 'confirm-action' };
  const loadState = () => compile('aiAssistantState.ts', {}, globals);
  const before = loadState();
  const existingKey = 'biWebAgentDurableEventRequests:v2:fixture-a:main';
  const existingId = 'web_agent_event:confirm-action:legacy-id';
  storage.set(existingKey, JSON.stringify({ 'fixture-a:main:session:workflow:action:confirm-action': existingId }));
  assert.equal(before.acquireDurableWebAgentEventRequestId(identity, scopeA), existingId);
  const retryB = before.acquireDurableWebAgentEventRequestId(identity, sameParentB);
  const retryC = before.acquireDurableWebAgentEventRequestId(identity, sameSandboxB);
  assert.equal(new Set([existingId, retryB, retryC]).size, 3);
  const after = loadState();
  assert.equal(after.acquireDurableWebAgentEventRequestId(identity, scopeA), existingId);
  assert.equal(after.acquireDurableWebAgentEventRequestId(identity, sameParentB), retryB);
  assert.equal(after.acquireDurableWebAgentEventRequestId(identity, sameSandboxB), retryC);
  after.settleDurableWebAgentEventRequest(retryB, scopeA);
  after.settleDurableWebAgentEventRequest(existingId, scopeA);
  assert.notEqual(after.acquireDurableWebAgentEventRequestId(identity, scopeA), existingId);
  assert.equal(after.acquireDurableWebAgentEventRequestId(identity, sameParentB), retryB);
  assert.equal(after.acquireDurableWebAgentEventRequestId(identity, sameSandboxB), retryC);
  storage.set('biAgentAskKeepSession:v2:fixture-a:main', 'true');
  assert.equal(after.readStoredAgentAskKeepSession(scopeA), true);
  assert.equal(after.readStoredAgentAskKeepSession(sameSandboxB), false);
  assert.equal(after.readStoredAgentAskKeepSession(undefined), false);

  const operationStatus = compile('operationStatus.ts');
  class ApiResponseError extends Error {}
  function runtime(createWebAgentRun, fetchWebAgentRun) {
    const effects = [];
    const react = {
      useState(initial) { return [initial, () => undefined]; },
      useRef(current) { return { current }; },
      useCallback(callback) { return callback; },
      useEffect(effect) { effects.push(effect()); },
    };
    const { useWebAgentRuns } = compile('useWebAgentRuns.ts', {
      react,
      './abortableDelay': compile('abortableDelay.ts'),
      './apiClient': { ApiResponseError },
      './aiAssistantState': after,
      './operationStatus': operationStatus,
      './webAgentApi': { createWebAgentRun, fetchWebAgentRun },
    });
    return { run: useWebAgentRuns(scopeA), unmount: () => effects.forEach((dispose) => dispose()) };
  }

  for (const type of ['confirm-action', 'action-result']) {
    const first = deferred(), poll = deferred();
    const payload = { sessionKey: 'action-session', workflowKey: 'action-workflow', actionKey: 'action-key', eventType: type, keepSession: true };
    const requestKeys = [];
    const requestBodies = [];
    const { run, unmount } = runtime(async (body, options) => {
      requestBodies.push(body);
      assert.equal(body.sessionKey, payload.sessionKey);
      assert.equal(body.eventType, type);
      assert.ok(body.requestId.startsWith('web_agent_event:' + type));
      assert.equal(Object.hasOwn(body, 'workflowKey'), false);
      requestKeys.push(options);
      if (requestKeys.length === 1) {
        return first.promise.then(() => { throw new TypeError('unknown response'); });
      }
      return { agentRun: { runKey: 'active-a', status: 'queued', lastSequence: 0, result: {} } };
    }, (key, sequence, options) => {
      assert.equal(key, 'active-a');
      assert.equal(sequence, 0);
      assert.equal(options, requestKeys[0]);
      assert.equal(options.signal.aborted, false);
      return poll.promise;
    });
    const pending = run.startDurable(payload);
    unmount();
    assert.deepEqual(requestKeys[0].requestScope, scopeA);
    assert.equal(requestKeys[0].signal.aborted, false);
    first.resolve();
    poll.resolve({ agentRun: { runKey: 'active-a', status: 'succeeded', lastSequence: 1, result: {} }, events: [] });
    assert.equal((await pending).run.status, 'succeeded');
    assert.equal(requestKeys[0], requestKeys[1]);
    assert.equal(requestBodies[0], requestBodies[1]);
    assert.notEqual(after.acquireDurableWebAgentEventRequestId(payload, scopeA), requestBodies[0].requestId);
  }
  const choose = deferred();
  let ordinaryOptions;
  const ordinary = runtime((_, options) => {
    ordinaryOptions = options;
    return choose.promise;
  }, () => { throw new Error('must not poll after abort'); });
  const ordinaryPending = ordinary.run.start({ eventType: 'start-request', requestId: 'same-id' });
  ordinary.unmount();
  assert.equal(ordinaryOptions.signal.aborted, true);
  choose.resolve({ agentRun: { runKey: 'old-a', status: 'queued', result: {} } });
  await assert.rejects(ordinaryPending, { name: 'AbortError' });

  let confirmationCount = 0;
  const knownError = runtime(() => {
    confirmationCount += 1;
    throw new ApiResponseError('authorization refused');
  }, () => { throw new Error('must not poll a refused request'); });
  await assert.rejects(knownError.run.start({ eventType: 'confirm-action' }), ApiResponseError);
  assert.equal(confirmationCount, 1);

  let response;
  const seenRequests = [];
  function unpack(contract) {
    assert.equal(contract(response), true, 'Invalid WebAgent envelope');
    return response;
  }
  const api = compile('webAgentApi.ts', {
    './operationStatus': operationStatus,
    './apiClient': {
      isObject: (value) => Boolean(value && typeof value === 'object' && !Array.isArray(value)),
      request(url, { signal }, _, { scope }) {
        seenRequests.push({ url, signal, scope });
        return {};
      },
      postJson(url, _, options, _failure, contract) {
        seenRequests.push({ url, signal: options.signal, scope: options.requestScope });
        return unpack(contract);
      },
      parseJsonResponse(_, _failure, contract) { return unpack(contract); },
    },
  });
  const scopedOptions = { signal: new AbortController().signal, requestScope: scopeA };
  const agentRun = { ...scopeA, runKey: 'real-run', status: 'running', requestId: 'real-request', request: {}, result: {}, error: {} };
  const workflow = { stage: 'succeeded' };
  const agentSession = { ...scopeA, sessionKey: 'real-session', version: 1 };
  const apis = [
    [agentSession, (item) => ({ agentSession: item, recentRuns: [agentRun] }), () => api.fetchWebAgentSession(scopedOptions)],
    [agentRun, (item) => ({ agentSession, recentRuns: [item] }), () => api.fetchWebAgentSession(scopedOptions)],
    [agentSession, (item) => ({ agentSession: item }), () => api.saveWebAgentSession({ keep: true, snapshot: {} }, scopedOptions)],
    [agentRun, (item) => ({ agentRun: item, workflow, session: { sessionKey: 'real-session' } }), () => api.createWebAgentRun({ requestId: 'real-request' }, scopedOptions)],
    [agentRun, (item) => ({ agentRun: item, events: [] }), () => api.fetchWebAgentRun('real-run', 0, scopedOptions)],
    [agentRun, (item) => ({ agentRun: item }), () => api.cancelWebAgentRun('real-run', scopedOptions)],
  ];
  response = { agentRun, workflow, session: { sessionKey: 'real-session' } };
  await assert.rejects(api.createWebAgentRun({ requestId: 'other' }, scopedOptions), /Invalid WebAgent envelope/);
  for (const event of [{ runKey: 'wrong-run', sequence: 1 }, { runKey: 'real-run', sequence: null }]) {
    response = { agentRun, events: [event] };
    await assert.rejects(api.fetchWebAgentRun('real-run', 0, scopedOptions), /Invalid WebAgent envelope/);
  }
  for (const changed of [{ runKey: 'wrong-run' }, { status: 'not-a-status' }, { result: null }]) {
    response = { agentRun: { ...agentRun, ...changed }, events: [] };
    await assert.rejects(api.fetchWebAgentRun('real-run', 0, scopedOptions), /Invalid WebAgent envelope/);
    await assert.rejects(api.cancelWebAgentRun('real-run', scopedOptions), /Invalid WebAgent envelope/);
  }
  for (const invalid of [{ sessionKey: ' ' }, { version: undefined }, { version: -1 }, { version: 1.5 }]) {
    response = { agentSession: { ...agentSession, ...invalid }, recentRuns: [] };
    await assert.rejects(api.fetchWebAgentSession(scopedOptions), /Invalid WebAgent envelope/);
    await assert.rejects(api.saveWebAgentSession({ keep: true, snapshot: {} }, scopedOptions), /Invalid WebAgent envelope/);
  }
  for (const [record, wrap, send] of apis) {
    response = wrap(record);
    await send();
    for (const wrong of [sameParentB, sameSandboxB, {}]) {
      response = wrap({ ...record, userWorkspaceKey: undefined, workspaceKey: undefined, ...wrong });
      await assert.rejects(send(), /Invalid WebAgent envelope/);
    }
  }
  assert.ok(seenRequests.every((item) => item.scope === scopeA && item.signal === scopedOptions.signal));
  await assertWebAgentPollPages(compile, operationStatus, scopeA, [sameParentB, sameSandboxB]);
}

async function assertWebAgentPollPages(compile, operationStatus, scope, replacementScopes) {
  const record = (status, lastSequence = 0, runKey = 'paged-run') => ({
    runKey, status, lastSequence, result: { workflow: { workflowKey: runKey, stage: status } },
  });
  const page = (status, lastSequence, sequences) => ({
    agentRun: record(status, lastSequence), events: sequences.map((sequence) => ({ sequence, message: `event ${sequence}` })),
  });
  function runtime(read, { hidden = false, wait = true, initialStatus = 'running', cancelReply } = {}) {
    const hooks = createHookFixture();
    const delays = [], canceledTimers = [], calls = [], cancellations = [];
    const backoff = deferred();
    const nextPage = typeof read === 'function' ? read : () => {
      assert.ok(read.length, 'Unexpected extra event page');
      return read.shift();
    };
    const window = {
      setTimeout(callback, ms) {
        delays.push(ms);
        backoff.resolve();
        if (wait) queueMicrotask(callback);
        return delays.length;
      },
      clearTimeout(timer) { canceledTimers.push(timer); },
    };
    const { useWebAgentRuns } = compile('useWebAgentRuns.ts', {
      react: hooks.react, './apiClient': { ApiResponseError: class extends Error {} },
      './abortableDelay': compile('abortableDelay.ts', {}, { window }),
      './aiAssistantState': {}, './operationStatus': operationStatus,
      './webAgentApi': {
        createWebAgentRun: async (payload) => ({ agentRun: record(initialStatus, 513, payload.requestId), workflow: null }),
        fetchWebAgentRun: async (runKey, cursor, options) => {
          assert.equal(getEventListeners(options.signal, 'abort').length, 0, 'A completed WebAgent delay must detach its abort listener.');
          calls.push({ runKey, cursor, options });
          return nextPage({ runKey, cursor, options });
        },
        cancelWebAgentRun: async (...args) => { cancellations.push(args); return cancelReply ?? record('canceled'); },
      },
    }, {
      document: { visibilityState: hidden ? 'hidden' : 'visible' },
    });
    const draw = (requestScope = scope) => hooks.render(() => useWebAgentRuns(requestScope));
    const start = (requestScope = scope, requestId = 'paged-run') => draw(requestScope).start({ eventType: 'start-request', requestId });
    const cursors = () => calls.map((call) => call.cursor);
    const sequences = () => draw().events.map((event) => event.sequence);
    return { calls, cancellations, delays, canceledTimers, draw, start, cursors, sequences, firstBackoff: backoff.promise };
  }
  const sequenceRange = (first, last) => Array.from({ length: last - first + 1 }, (_, index) => first + index);
  for (const status of ['running', 'succeeded']) {
    const run = runtime([page(status, 513, sequenceRange(1, 500)), page('succeeded', 513, sequenceRange(501, 513))]);
    const result = await run.start();
    assert.deepEqual(result, { run: record('succeeded', 513), workflow: record('succeeded', 513).result.workflow });
    assert.deepEqual(run.cursors(), [0, 500]);
    assert.deepEqual(run.sequences(), sequenceRange(1, 513));
    assert.deepEqual(run.delays, [], 'A page which advances behind the high-water mark drains immediately.');
    assert.ok(run.calls.every((call) => call.options === run.calls[0].options && call.options.requestScope === scope));
  }
  const duplicate = page('running', 9, [5]);
  duplicate.events[0].message = 'updated duplicate';
  for (const hidden of [false, true]) {
    const run = runtime([page('running', 9, [5, 2, 5]), duplicate, page('running', 9, []), page('succeeded', 9, [9, 7])], { hidden });
    await run.start();
    assert.deepEqual(run.cursors(), [0, 5, 5, 5]);
    assert.deepEqual(run.delays, hidden ? [2000, 2000] : [600, 600]);
    assert.equal(getEventListeners(run.calls[0].options.signal, 'abort').length, 0);
    assert.deepEqual(run.sequences(), [2, 5, 7, 9], 'Unordered pages and gaps preserve the sorted delivered sequences.');
    assert.equal(run.draw().events[1].message, 'updated duplicate');
  }
  for (const stalled of [[], [2, 1, 2]]) {
    const run = runtime([page('succeeded', 6, [1, 2]), page('succeeded', 6, stalled)]);
    assert.equal((await run.start()).run.status, 'succeeded');
    assert.deepEqual(run.cursors(), [0, 2]);
    assert.deepEqual(run.delays, [], 'A terminal page without new events does not spin.');
    assert.deepEqual(run.sequences(), [1, 2]);
  }
  const timedOut = runtime([page('timed-out', 2, [1]), page('timed-out', 2, [2])]);
  assert.equal((await timedOut.start()).run.status, 'timed-out');
  assert.deepEqual(timedOut.cursors(), [0, 1]);
  assert.equal(timedOut.draw().busy, false);
  const failure = new TypeError('synthetic poll read failure');
  const activeFailure = runtime(() => { throw failure; });
  await assert.rejects(activeFailure.start(), (error) => error === failure);
  assert.deepEqual(activeFailure.cursors(), [0]);
  assert.equal(activeFailure.draw().busy, false, 'A transport error must release the busy state');
  assert.equal(activeFailure.draw().phase, 'interrupted');
  let unavailable = true;
  const reconnect = runtime(() => {
    if (unavailable) { unavailable = false; throw failure; }
    return page('succeeded', 1, [1]);
  });
  const initial = reconnect.start();
  assert.equal(reconnect.draw().busy, true, 'Submitting is busy even before the server assigns a run key');
  assert.equal(reconnect.draw().canCancel, false);
  await assert.rejects(initial, (error) => error === failure);
  const original = reconnect.draw().run;
  const resumed = await reconnect.draw().restore(original);
  assert.equal(resumed.run.runKey, original.runKey);
  assert.equal(resumed.run.status, 'succeeded');
  assert.equal(reconnect.draw().phase, 'idle');
  assert.equal(reconnect.draw().busy, false);
  for (const restoreTerminal of [false, true]) {
    const pending = deferred(), entered = deferred(), cancelReply = deferred();
    const racing = runtime(({ runKey }) => {
      if (runKey === 'newer') return { agentRun: record('succeeded', 0, 'newer'), events: [] };
      entered.resolve();
      return pending.promise;
    }, { cancelReply: cancelReply.promise });
    const outdated = assert.rejects(racing.start(), { name: 'AbortError' });
    await entered.promise;
    const canceling = racing.draw().cancel();
    assert.equal(racing.draw().canCancel, false);
    await racing.draw().cancel();
    assert.equal(racing.cancellations.length, 1);
    if (restoreTerminal) await racing.draw().restore(record('succeeded', 0, 'newer'));
    else await racing.start(scope, 'newer');
    cancelReply.resolve(record('canceled'));
    await canceling;
    pending.resolve(page('running', 1, [1]));
    await outdated;
    assert.equal(racing.draw().run.runKey, 'newer', 'A delayed cancel must not replace a new or restored run');
    assert.equal(racing.draw().phase, 'idle');
    assert.deepEqual(racing.sequences(), []);
  }
  for (const status of ['running', 'canceling']) {
    const pending = deferred(), ready = deferred();
    const task = runtime(() => { ready.resolve(); return pending.promise; }, { cancelReply: record(status) });
    const started = task.start();
    await ready.promise;
    if (status === 'canceling') {
      assert.equal(await task.draw().cancel(), true);
      assert.equal(task.draw().phase, 'canceling');
      assert.equal(task.draw().canCancel, false);
      assert.match(task.draw().progressHint, /正在取消/);
    } else {
      await assert.rejects(task.draw().cancel(), /尚未确认取消/);
      assert.equal(task.draw().canCancel, true);
    }
    pending.resolve(page('succeeded', 1, [1]));
    assert.equal((await started).run.status, 'succeeded', 'the final result can beat a cancellation request');
  }
  const cancelRead = deferred(), waitRead = deferred();
  const current = runtime(() => { waitRead.resolve(); return cancelRead.promise; });
  const pendingRun = current.start();
  await waitRead.promise;
  await current.draw().cancel();
  cancelRead.resolve(page('running', 1, [1]));
  assert.equal((await pendingRun).run.status, 'canceled');
  assert.equal(current.draw().busy, false);
  assert.equal(current.draw().run.status, 'canceled', 'Stale progress cannot overwrite a terminal cancel receipt');
  const terminalFailure = runtime(({ cursor }) => {
    if (cursor) throw failure;
    return page('succeeded', 3, [1, 2]);
  });
  assert.equal((await terminalFailure.start()).run.status, 'succeeded', 'An event-page read cannot undo a known terminal receipt.');
  assert.deepEqual(terminalFailure.cursors(), [0, 2]);
  const abortWait = runtime([page('running', 0, [])], { wait: false });
  const waiting = assert.rejects(abortWait.start(), { name: 'AbortError', message: 'Aborted' });
  await abortWait.firstBackoff;
  assert.deepEqual(abortWait.delays, [600]);
  const waitingSignal = abortWait.calls[0].options.signal;
  assert.equal(getEventListeners(waitingSignal, 'abort').length, 1);
  abortWait.draw().reset();
  await waiting;
  assert.deepEqual(abortWait.canceledTimers, [1]);
  assert.equal(getEventListeners(waitingSignal, 'abort').length, 0);
  for (const replacement of replacementScopes) {
    const entered = deferred(), late = deferred();
    const run = runtime(({ runKey, cursor }) => {
      if (runKey === 'replacement') return { ...page('succeeded', 1, [1]), agentRun: record('succeeded', 1, runKey) };
      if (!cursor) return page('succeeded', 3, [1, 2]);
      entered.resolve();
      return late.promise;
    });
    const stale = assert.rejects(run.start(), { name: 'AbortError' });
    await entered.promise;
    assert.equal(run.draw().busy, true, 'The terminal run remains busy until its last page settles.');
    await run.draw().cancel();
    assert.deepEqual(run.cancellations, [], 'Draining cannot cancel an already completed durable run.');
    await run.start(replacement, 'replacement');
    late.resolve(page('succeeded', 3, [3]));
    await stale;
    assert.equal(run.draw(replacement).run.runKey, 'replacement');
    assert.deepEqual(run.sequences(), [1]);
    assert.equal(run.calls[0].options, run.calls[1].options);
    assert.equal(run.calls[1].options.requestScope, scope);
    assert.equal(run.calls[1].options.signal.aborted, true);
    assert.equal(run.calls[2].options.requestScope, replacement);
  }
  const initiallyTerminal = runtime([], { initialStatus: 'succeeded' });
  assert.equal((await initiallyTerminal.start()).run.status, 'succeeded');
  for (const status of ['succeeded', 'timed-out']) {
    assert.equal((await initiallyTerminal.draw().restore(record(status, 513))).run.status, status);
  }
  assert.deepEqual(initiallyTerminal.cursors(), [], 'Terminal submission and terminal restore retain their existing history policy.');
}

export function createAgentExecutorFixture(root) {
  const compile = agentCompiler(root);
  const chartCapabilities = compile('chartCapabilities.ts');
  const filterOperators = compile('filterOperators.ts');
  const dashboardLayout = compile('dashboardLayout.ts');
  const agentModel = compile('agentActionModel.ts', {
    './chartCapabilities': chartCapabilities,
    './filterOperators': filterOperators,
  });
  const dashboardModel = compile('dashboardModel.ts', {
    './workspaceNavigation': compile('workspaceNavigation.ts'),
    './chartCapabilities': chartCapabilities,
    './dashboardLayout': dashboardLayout,
    './filterOperators': filterOperators,
    './tableFieldModel': compile('tableFieldModel.ts'),
  });
  const scope = { userWorkspaceKey: 'fixture-parent', workspaceKey: 'fixture-sandbox' };
  const payload = {
    workspace: { userWorkspaceKey: scope.userWorkspaceKey, key: scope.workspaceKey },
    tableColumns: { orders: ['id', 'amount'], sales: ['id', 'price'] },
    config: {
      navigation: [{ type: 'table', tableKey: 'orders', moduleKey: 'table-orders', name: 'Orders' }],
      dashboardModules: [],
      dashboards: [{ key: 'dashboard', name: 'Dashboard', filters: [] }, { key: 'secondary', name: 'Secondary', filters: [] }],
      tableViews: [],
      calculatedFields: [],
    },
  };
  const trace = [];
  const publications = [];
  let current = true, leaseCurrent = true;
  let reply;
  const receive = (api, result = payload) => async (...args) => {
    trace.push({ api, args });
    return reply ? reply(api, result) : result;
  };
  const dashboardExecutor = compile('agentDashboardActionExecutor.ts', {
    './dashboardApi': { saveDashboardModules: receive('modules'), updateDashboard: receive('dashboard') },
    './agentActionModel': agentModel,
    './agentAnalysisMetadata': compile('agentAnalysisMetadata.ts', { './agentActionModel': agentModel }),
    './dashboardLayout': dashboardLayout,
    './dashboardModel': dashboardModel,
    './chartCapabilities': chartCapabilities,
  }, { Date: { now: () => 123 } });
  const { executeAgentAction: execute } = compile('agentActionExecutor.ts', {
    './formulaApi': { deleteCalculatedFormula: receive('delete-field'), saveCalculatedFormula: receive('field') },
    './sourceApi': { createRecommendedIndex: receive('index'), createTableView: receive('view') },
    './agentActionModel': agentModel,
    './agentDashboardActionExecutor': dashboardExecutor,
    './dashboardModel': dashboardModel,
    './relationshipValidation': compile('relationshipValidation.ts'),
    './relationshipApi': {
      previewRelationship: receive('preview', { relationshipPreview: { metrics: { leftRows: 1, matchedLeftRows: 1, refundReconciliation: [] } } }),
      saveRelationship: receive('relationship'),
    },
    './workspaceClient': compile('workspaceClient.ts'),
  });
  function publish(name) {
    return (...args) => publications.push({ name, args });
  }
  const channel = { begin: () => ({ controller: new AbortController() }), isCurrent: () => leaseCurrent, finish: () => publications.push({ name: 'finish' }) };
  const context = {
    payload, readOnly: false, widgets: [], layout: [], filters: [], activeDashboardKey: 'dashboard', area: 'views',
    canvasWidthMode: 'stretch', dashboardRequest: channel, configRequest: channel, sourceViewRequest: channel,
    scopeMatches: (requested) => current && requested.userWorkspaceKey === scope.userWorkspaceKey && requested.workspaceKey === scope.workspaceKey,
    createDashboardWidget: (type, preset, id) => ({ id, type, ...preset }),
    closePanel: publish('closePanel'), openPanel: publish('openPanel'), setArea: publish('setArea'),
    loadDashboardFromPayload: publish('loadDashboardFromPayload'), setPayload: publish('setPayload'),
    setSelectedWidgetId: publish('setSelectedWidgetId'), setAgentHighlightedWidgetId: publish('setAgentHighlightedWidgetId'),
    setEditMode: publish('setEditMode'), setDashboardRecommendationTableKey: publish('setDashboardRecommendationTableKey'),
  };
  return {
    execute, context, trace, publications, scope,
    setCurrent(next) { current = next; },
    setLeaseCurrent(next) { leaseCurrent = next; },
    setReply(next) { reply = next; },
  };
}

export async function assertWebAgentExecution(root) {
  const { execute, context, trace, publications, scope, setCurrent, setLeaseCurrent, setReply } = createAgentExecutorFixture(root);
  const action = { kind: 'create-index', tableKey: 'table-orders', field: 'id', id: 'id', operationKey: 'scoped-key' };
  const readOnly = { ...context, readOnly: true };
  for (const kind of ['copy-view', 'create-index', 'delete-calculated-field', 'delete-dashboard',
    'insert-recommended-widgets', 'insert-widget', 'open-config-code', 'restore-dashboard-snapshot',
    'save-calculated-field', 'save-relationship', 'show-recommendations']) {
    await assert.rejects(execute({ ...action, kind }, readOnly), /查看者不能执行写入或编辑动作/);
  }
  await execute({ kind: 'open-dashboard', dashboardKey: 'dashboard', editMode: true }, readOnly);
  assert.deepEqual(publications.find(({ name }) => name === 'setEditMode').args, [false]);
  assert.deepEqual(trace, []);
  publications.length = 0;
  setCurrent(false);
  await assert.rejects(execute(action, context), /工作区已切换/);
  assert.deepEqual(trace, []);
  setCurrent(true);
  setReply((_, receipt) => { setCurrent(false); return receipt; });
  assert.equal((await execute(action, context)).tone, 'success');
  assert.deepEqual(trace[0].args[0], { tableKey: 'orders', field: 'id' });
  assert.deepEqual(trace[0].args[1].requestScope, scope);
  assert.equal(trace[0].args[1].operationKey, 'scoped-key');
  assert.deepEqual(publications, [{ name: 'finish' }]);
  publications.length = 0;
  setCurrent(true);
  setReply((_, receipt) => { setLeaseCurrent(false); return receipt; });
  assert.equal(await execute(action, context), null);
  assert.deepEqual(publications, [{ name: 'finish' }]);
  trace.length = 0;
  setLeaseCurrent(true);
  setReply((_, receipt) => { setCurrent(false); return receipt; });
  await assert.rejects(execute({
    kind: 'save-relationship', id: 'rel-op', leftTableKey: 'orders', rightTableKey: 'sales',
    fieldMappings: [{ leftField: 'id', rightField: 'id' }],
  }, context), /工作区已切换/);
  assert.deepEqual(trace.map(({ api }) => api), ['preview']);
  assert.deepEqual(trace[0].args[1].requestScope, scope);
  assert.equal(Object.hasOwn(trace[0].args[1], 'operationKey'), false);
}

async function assertWebAgentActionTransitions(compile) {
  const model = compile('agentActionModel.ts', {
    './chartCapabilities': compile('chartCapabilities.ts'),
    './filterOperators': compile('filterOperators.ts'),
  });
  const command = { title: 'add', action: { id: 'a', kind: 'insert-widget', dashboardKey: 'd1' }, risk: 'warning' };
  const trusted = { title: 'verified', detail: 'persisted', verificationReceipt: { status: 'verified' } };
  const unknown = new Error('response lost after commit');
  function setup(overrides = {}) {
    const hooks = createHookFixture();
    const trace = { confirmations: [], executions: [], reports: [], log: [], success: [], errors: [] };
    const { useAgentActionController } = compile('useAgentActionController.ts', {
      react: hooks.react, './agentActionModel': model,
      '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: {
        success: (t) => trace.success.push(t), error: (t) => trace.errors.push(t), warning() {}, info() {},
      } },
      './aiAssistantState': {
        readStoredAgentActionLog: () => trace.log, writeStoredAgentActionLog: (log) => { trace.log = log; },
      },
    });
    const props = {
      isCurrent: () => true,
      onConfirmAction: async (...args) => { trace.confirmations.push(args); },
      onRunAction: async (action) => { trace.executions.push(action); throw unknown; },
      onReportActionResult: async (...args) => { trace.reports.push(args); return trusted; },
      ...overrides,
    };
    const render = () => {
      const [states, result, , reset, restore, , , run] = hooks.render(() => useAgentActionController(props));
      return { states, result, reset, restore, run };
    };
    return { trace, render };
  }

  const one = setup();
  const first = one.render();
  await Promise.all([first.run(command), first.run(command)]);
  assert.equal(one.trace.confirmations.length, 0, 'a stale render cannot double as explicit confirmation');
  const confirmed = one.render();
  await Promise.all([confirmed.run(command), confirmed.run(command)]);
  assert.equal(one.trace.confirmations.length, 1, 'repeated confirmation dispatched more than one write');
  assert.deepEqual(one.trace.executions, [command.action]);
  assert.deepEqual(one.trace.reports, [[command, 'a', null, unknown]]);
  assert.equal(one.render().states.a.result, trusted);
  assert.equal(one.render().result, trusted);
  assert.deepEqual(one.trace.success, ['verified']);
  assert.equal(one.trace.log[0].resultTitle, 'verified');
  await one.render().run(command);
  assert.equal(one.render().states.a.phase, 'completed', 'the same action may only open its verified result');
  const changed = { ...command, action: { ...command.action, dashboardKey: 'd2' } };
  const two = setup({ onRunAction: async () => undefined });
  await two.render().run(command);
  await two.render().run(changed);
  assert.equal(two.trace.confirmations.length, 0, 'a changed target must not inherit confirmation');
  await two.render().run(changed);
  assert.equal(two.trace.reports[0][2], null);
  assert.match(two.trace.reports[0][3].message, /未返回可验证结果/);
  await two.render().run({ ...command, action: { ...command.action, id: 'b' } });
  assert.equal(two.render().states.a.result, trusted);
  assert.equal(two.render().states.b.phase, 'confirming');

  for (const report of [async () => { throw unknown; }, async () => ({ title: 'unverified' })]) {
    const failed = setup({ onReportActionResult: report });
    await failed.render().run(command);
    await failed.render().run(command);
    assert.equal(failed.render().result, null);
    assert.equal(failed.render().states.a.phase, 'review');
    assert.equal(failed.trace.errors.length, 1);
    assert.deepEqual(failed.trace.success, []);
    assert.deepEqual(failed.trace.log, []);
    await failed.render().run(command);
    await failed.render().run(command);
    assert.equal(failed.trace.executions.length, 1, 'lost verification must not re-enable a write');
    failed.render().restore(trusted, 'a');
    assert.equal(failed.render().states.a.result, trusted);
  }
  const alternative = setup();
  const main = { ...command, action: { ...command.action, duplicateAction: changed.action } };
  const duplicate = model.duplicateCommandFor(main);
  await alternative.render().run(main);
  await alternative.render().run(duplicate, 'a');
  assert.deepEqual(alternative.trace.executions, [], 'primary confirmation cannot authorize explicit duplication');
  await alternative.render().run(duplicate, 'a');
  assert.deepEqual(alternative.trace.executions, [changed.action]);
  assert.equal(alternative.render().states.a.result, trusted);

  const gate = deferred();
  const delayed = setup({ onConfirmAction: () => gate.promise });
  await delayed.render().run(command);
  const writing = delayed.render().run(command);
  assert.equal(delayed.render().states.a.phase, 'working');
  delayed.render().reset();
  gate.resolve();
  await writing;
  assert.deepEqual(delayed.trace.executions, []);
  assert.deepEqual(delayed.render().states, {});
  const viewer = setup({ canExecuteWriteActions: false });
  await viewer.render().run(command);
  await viewer.render().run(command);
  assert.deepEqual(viewer.trace.confirmations, []);
}

async function assertWebAgentSessionWrites(compile) {
  const scope = { userWorkspaceKey: 'test', workspaceKey: 'test' };
  const first = deferred();
  const requests = [];
  const { createWebAgentSessionWriter } = compile('webAgentSession.ts', {
    './webAgentApi': {
      saveWebAgentSession: async (payload, options) => {
        assert.equal(options.requestScope, scope);
        requests.push([payload.sessionKey, payload.expectedVersion, payload.snapshot.label]);
        if (payload.snapshot.label === 'initial') return first.promise;
        if (payload.snapshot.label === 'adopted' && payload.expectedVersion === undefined) {
          return { sessionKey: payload.sessionKey, version: 8 }; // An unconditional save would overwrite version 7.
        }
        if (payload.snapshot.label === 'conflict' || payload.snapshot.label === 'adopted') throw new Error('SESSION_VERSION_CONFLICT');
        if (payload.snapshot.label === 'wrong') return { sessionKey: 'wrong-key', version: 42 };
        if (payload.snapshot.label === 'stale') return { sessionKey: payload.sessionKey, version: payload.expectedVersion };
        return { sessionKey: payload.sessionKey, version: payload.expectedVersion + 1 };
      },
      clearWebAgentSession: async (key, options) => {
        assert.equal(options.requestScope, scope);
        requests.push(['clear', key]);
      },
    },
  });
  const writer = createWebAgentSessionWriter(scope, true);
  await writer.clear();
  assert.deepEqual(requests, [], 'No current session means no server clear. An empty key would clear other conversations.');
  const save = (label) => writer.save({ snapshot: { label } });
  const tab = createWebAgentSessionWriter(scope, true);
  tab.adopt('existing-run-session');
  await assert.rejects(tab.save({ snapshot: { label: 'adopted' } }), /VERSION_CONFLICT/);
  assert.deepEqual(requests.pop(), ['existing-run-session', 0, 'adopted'], 'A run identity is not an observed session version');
  const firstWrite = save('initial');
  await Promise.resolve();
  const queued = save('obsolete');
  const removed = writer.clear(true);
  assert.equal(writer.enabled, false);
  await save('disabled');
  writer.enable();
  writer.adopt('new', 3);
  const more = [save('latest'), save('newer')];
  first.resolve({ sessionKey: 'initial-key', version: 1 });
  await Promise.all([firstWrite, queued, removed, ...more]);
  assert.deepEqual(requests, [
    ['', 0, 'initial'], ['clear', 'initial-key'], ['new', 3, 'latest'], ['new', 4, 'newer'],
  ]);
  await assert.rejects(save('conflict'), /VERSION_CONFLICT/);
  await assert.rejects(save('wrong'), /未收到匹配/);
  await assert.rejects(save('stale'), /未收到匹配/);
  assert.equal(writer.key, 'new');
  await save('after-failure');
  assert.deepEqual(requests.at(-1), ['new', 5, 'after-failure']);
  const before = requests.length;
  await Promise.all([writer.clear(), writer.clear()]);
  assert.deepEqual(requests.slice(before), [['clear', 'new']]);
}
