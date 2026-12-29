import assert from 'node:assert/strict';
import { createHookFixture } from './typescript_fixture.mjs';

const scope = { userWorkspaceKey: 'u', workspaceKey: 'sandbox' };
const base = { workspace: { userWorkspaceKey: 'u', key: 'sandbox' }, config: {
  navigation: [], tableViews: [], dashboards: [], dashboardModules: [], relationships: [],
}, summary: { relationshipRecommendations: 0 } };
const labels = { orders: '平台订单', sales: '平台售后', funds: '资金流水' };
const payload = {
  ...base, summary: { ...base.summary, tableCounts: { orders: 20, sales: 5, funds: 3 } },
  config: { ...base.config, navigation: Object.keys(labels).map(key => ({ tableKey: key, type: 'table', name: labels[key] })) },
  tableColumns: { orders: ['order'], sales: ['sale'], funds: ['cash'] },
};
const reportFixture = {
  freshness: 'original', operation: { ...scope, operationKey: 'synthetic' }, platform: true, rowCounts: payload.summary.tableCounts,
  review: { today: '2026-03-15', asOf: '2026-03-14', days: 1, lagDays: 0 },
  analysisWindow: { start: '2026-03-14', end: '2026-03-14' },
  previous: { analysisWindow: { start: '2026-03-13', end: '2026-03-13' } },
  decision: {
    cards: [
      { key: 'orderLines', label: '提交子订单', unit: '单', value: 6, previous: 8, delta: -2,
        adverse: true, comparable: true, items: [{ name: 'do-not-persist' }] },
      { key: 'refundAmount', label: '退款', unit: '元', value: 40, previous: 42, delta: -2,
        adverse: false, comparable: true, items: [] },
    ],
    issues: [], latest: { orders: '2026-03-14', sales: '2026-03-14' },
  },
  followup: { saved: true, suggestions: [], history: [], active: [{ comparable: true, ticket: { token: 'not-amodel' } }] },
};
const roles = Object.keys(labels).map(key => ({ key, name: labels[key], fields: payload.tableColumns[key] }));

export async function checkWorkbench(load, React, jsx, markup, importModel) {
  const model = load('apparelModel.ts');
  for (const field of ['店铺标记', '店铺编号', 'Store_ID', 'shop-code', '门店编码', '店名', '订单编号']) {
    const source = { ...payload, tableColumns: { ...payload.tableColumns, orders: [field, 'order'] } };
    const match = model.matchReportSources(source, [{ key: 'orders', fields: ['店铺标记', 'order'] }], {});
    assert.equal(match.ready, !['店名', '订单编号'].includes(field));
  }
  const tables = load('tableReadiness.ts', {
    './importJobStatus': load('importJobStatus.ts'), './importJobModel': importModel,
  });
  const readiness = load('reviewReadiness.ts', { './apparelModel': model, './tableReadiness': tables });
  const { sourceChecks } = readiness;
  const jobs = (...importJobs) => tables.tableChecks({ ...payload, config: { ...payload.config, importJobs } })[0];
  const ok = { tableKey: 'orders', status: 'succeeded', committedAt: '2026-03-15T08:00:00' };
  const task = (status, time = '2026-03-15T09:00:00') => ({ jobKey: 'original', tableKey: 'orders', status, updatedAt: time });
  assert.equal(jobs(ok).status, '已更新');
  assert.equal(jobs(task('failed', '2026-03-14T08:00:00'), ok).status, '已更新');
  assert.equal(jobs(ok, task('failed')).status, '异常');
  assert.equal(jobs(task('failed', ok.committedAt), ok).status, '异常');
  for (const status of ['planning', 'preview-ready', 'canceled', 'outcome-unknown', 'unrecognized']) {
    const check = jobs(ok, task(status));
    assert.equal(check.status, '待确认');
    assert.deepEqual(check.jobs, ['original']);
  }
  for (const requestScope of [{ ...scope, userWorkspaceKey: 'other' }, { ...scope, workspaceKey: 'other' }]) {
    assert.equal(jobs({ ...ok, requestScope }).status, '待确认');
  }
  const match = model.matchReportSources(payload, roles, {});
  const checks = sourceChecks(payload, match, reportFixture);
  const mixed = structuredClone(reportFixture);
  mixed.decision.pendingUpdates = ['batch-one', 'batch-two', ''].map(jobKey => ({ tableKey: 'orders', jobKey }));
  const sources = sourceChecks({ ...payload, config: { ...payload.config, importJobs: [ok] } }, match, mixed);
  assert.deepEqual(sources[0].jobs, ['batch-one', 'batch-two']);
  assert.match(sources[0].note, /原操作者/);
  assert.deepEqual(checks.map(row => row.status), ['已更新', '已更新', '待确认']);
  const bad = structuredClone(reportFixture);
  bad.decision.latest.orders = '2026-03-12';
  Object.assign(bad.decision.cards[1], { pendingRefunds: 1, comparable: false, delta: null });
  bad.decision.invalidFunds = 2;
  const risk = sourceChecks(payload, match, bad);
  assert.deepEqual(risk.map(row => row.status), ['过期', '待确认', '异常']);
  assert.match(risk[1].note, /售后未结束/);
  bad.decision.cards[0].invalidDates = 1;
  assert.equal(sourceChecks(payload, match, bad)[0].status, '异常');
  bad.rowCounts.orders = 0;
  assert.equal(sourceChecks(payload, match, bad)[0].status, '缺失');
  const gap = model.matchReportSources(payload, [{ ...roles[0], fields: ['order', 'store'] }], {});
  assert.match(sourceChecks(payload, gap)[0].note, /缺少 store/);
  const inventory = model.matchReportSources(payload, [{ key: 'inventorySnapshot', name: '快照', fields: ['cash'] }], {});
  const stock = { ...reportFixture, platform: false, rowCounts: { inventorySnapshot: 30 },
    review: { ...reportFixture.review, latestSnapshot: '2026-03-11' }, metrics: { endingAvailableInventoryQty: 0 } };
  assert.equal(sourceChecks(payload, inventory, stock)[0].status, '过期');
  stock.metrics.endingAvailableInventoryQty = null;
  assert.equal(sourceChecks(payload, inventory, stock)[0].status, '缺失');
  const actions = [];
  const day = 20303;
  const deps = {
    './useReviewFreshness': load('useReviewFreshness.ts', { react: React, './reviewRecoveryApi': {} }),
    react: React, 'react/jsx-runtime': jsx, './styles-daily-workbench.css': {}, './apparelApi': {},
    './tableReadiness': tables, './reviewActions': load('reviewActions.ts'),
    './reviewPriorities': load('reviewPriorities.ts'), './apparelResults': load('apparelResults.ts'),
    './useRollingFilters': { useShanghaiDay: () => day },
    './Button': { __esModule: true, default: ({ onClick, children }) => {
      actions.push([children, onClick]); return React.createElement('button', null, children);
    } },
  };
  const workbench = load('DailyWorkbench.tsx', deps);
  const snapshot = workbench.workbenchSnapshot(reportFixture, checks, 'rev', day, 'data', reportFixture.followup);
  assert.doesNotMatch(JSON.stringify(snapshot), /do-not-persist|ticket|token|not-amodel/);
  const render = props => markup(React.createElement(workbench.DailyWorkbench, {
    payload, snapshot, dataRevision: 'data', ...props,
  }));
  assert.match(render({ payload: base, onImport: () => {} }), /店铺标记.*子订单编号.*订单提交时间.*导入首份业务表/);
  assert.doesNotMatch(render({ payload: base }), /导入首份业务表/);
  assert.match(render({ snapshot: undefined }), /数据就绪检查/);
  const focuses = [];
  assert.match(render({ onReview: focus => focuses.push(focus) }), /提交子订单.*6.*-2.*优先核对.*今日待办.*待处理 1/);
  for (const name of ['核对首要线索', '打开待办中心']) actions.findLast(([text]) => text === name)[1]();
  assert.deepEqual(focuses, [{ target: 'priority', revision: 'rev' }, { target: 'tasks', revision: 'rev' }]);
  const due = { ...snapshot, tasks: { ...snapshot.tasks, review: 1 } };
  assert.match(render({}), /下一步 · 核对首要线索/);
  assert.match(render({ snapshot: { ...snapshot, top: { ...snapshot.top, level: 'ok' } } }), /下一步 · 查看两期摘要/);
  for (const tasks of [due.tasks, { ...snapshot.tasks, overdue: 1 }]) {
    assert.match(render({ snapshot: { ...snapshot, tasks } }), /下一步 · 打开待办中心/);
  }
  const selected = [];
  const gapPage = render({ snapshot: { ...due, checks: sources }, onJobs: (...keys) => selected.push(keys) });
  assert.match(gapPage, /下一步 · 先核对.*更新缺口.*daily-sources.*open=/);
  const inspect = actions.filter(([text]) => Array.isArray(text) && text[0] === '核对导入任务');
  inspect.at(-1)[1]();
  assert.deepEqual(selected, [['orders', 'batch-two', true]]);
  assert.match(render({ snapshot: due, dataRevision: 'new' }), /下一步 · 重新核对复盘/);
  const uncertain = { ...payload, config: { ...payload.config, importJobs: [task('outcome-unknown')] } };
  assert.match(render({ payload: uncertain, snapshot: due, dataRevision: 'new' }), /下一步 · 先核对.*原任务/);
  for (const stale of [{ dataRevision: 'new' }, { snapshot: { ...snapshot, day: day - 1 } }]) {
    assert.doesNotMatch(render(stale), /首要线索|待处理 1|提交子订单/);
    assert.match(render(stale), /需重新核对/);
  }
  const hooks = createHookFixture();
  const requests = [];
  let focus, show;
  const changed = [];
  const react = { ...React, ...hooks.react };
  const doc = { hidden: false, addEventListener: (_, fn) => { show = fn; }, removeEventListener: () => { show = undefined; } };
  const changes = load('useReviewFreshness.ts', { react, './reviewRecoveryApi': {
    readPlanAccess: options => new Promise((resolve, reject) => requests.push({ ...options, resolve, reject })),
  } }, {
    document: doc,
    window: { addEventListener: (_, fn) => { focus = fn; }, removeEventListener: () => { focus = undefined; } },
  });
  const active = load('DailyWorkbench.tsx', { ...deps, react, './useReviewFreshness': changes });
  const onStale = key => changed.push(key);
  const draw = (value = snapshot) => markup(hooks.render(() =>
    active.DailyWorkbench({ payload, snapshot: value, dataRevision: 'data', onStale })));
  draw();
  assert.equal(requests.length, 0, 'opening the workflow must not initiate business queries');
  focus(); focus();
  assert.ok(requests[0].signal.aborted);
  assert.deepEqual(requests[1].requestScope, scope);
  requests[0].resolve({ revision: 'old', plan: {} });
  const unchanged = { revision: 'rev', plan: {}, freshness: 'original' };
  requests[1].resolve(unchanged);
  await Promise.resolve();
  assert.match(draw(), /待处理 1/);
  doc.hidden = true; show();
  assert.equal(requests.length, 2);
  doc.hidden = false; show();
  requests[2].resolve({ ...unchanged, freshness: 'corrected' });
  await Promise.resolve();
  assert.doesNotMatch(draw(), /待处理 1/);
  assert.deepEqual(changed, ['synthetic']);
  assert.equal(focus, undefined);
  for (const reason of ['changed-plan', 'offline', 'missing']) {
    const newer = { ...snapshot, operationKey: reason };
    assert.match(draw(newer), /待处理 1/);
    focus();
    if (reason === 'offline') requests.at(-1).reject(Error('offline'));
    else requests.at(-1).resolve(reason === 'missing' ? { ...unchanged, freshness: undefined } : { ...unchanged, revision: 'new' });
    await Promise.resolve();
    assert.doesNotMatch(draw(newer), /待处理 1/);
    assert.equal(changed.at(-1), reason);
  }

  // No snapshot exists during an ordinary recalculation. A response that
  // crosses a tab change must not become a usable stale result, even briefly.
  const { signal } = new AbortController();
  const reads = requests.length;
  const normal = { freshness: 'original' };
  assert.equal(await changes.waitForReview(Promise.resolve(normal), 'rev', scope, signal), normal);
  assert.equal(requests.length, reads);
  let deliver;
  const late = changes.waitForReview(new Promise(resolve => { deliver = resolve; }), 'rev', scope, signal);
  focus();
  deliver(normal);
  await Promise.resolve();
  assert.equal(requests.length, reads + 1);
  assert.deepEqual(requests.at(-1).requestScope, scope);
  show();
  requests.at(-1).resolve(unchanged);
  await Promise.resolve();
  assert.equal(requests.length, reads + 2);
  requests.at(-1).resolve({ ...unchanged, freshness: 'changed' });
  await assert.rejects(late, /依据已变化/);
  assert.equal(focus, undefined);
  assert.equal(show, undefined);

  function testHandoff(makeWorkspace) {
    const hooks = createHookFixture();
    const Workflow = makeWorkspace(hooks);
    const find = (item, key) => !React.isValidElement(item) ? undefined : item.props[key] ? item.props
      : React.Children.toArray(item.props.children).map(child => find(child, key)).find(Boolean);
    let count = 0;
    const batches = [], reviewMember = 'scoped-member';
    const render = (reviewRequest, key = 'onSnapshot', readOnly = false) => find(hooks.render(() => Workflow({
      payload, reviewRequest, readOnly, reviewMember, onBatch: item => batches.push(item), onReviewHandled: () => { count++; },
    })), key);
    const request = { ...scope, tableKeys: ['orders', 'sales', 'orders'] };
    for (const invalid of [{ ...request, workspaceKey: 'other' }, { ...request, userWorkspaceKey: 'other' }]) {
      render(invalid); assert.equal(render(invalid), undefined);
    }
    render(request);
    const daily = render(request);
    assert.deepEqual(daily.updated, ['orders', 'sales']);
    const resume = { mode: 'yesterday', asOf: '2026-03-13', binding: { orders: 'orders' } };
    render(request, 'onSnapshot', true).onJobs('orders', 'job', true, resume);
    assert.equal(render(request, 'lookup', true).lookup.locate, undefined);
    render(request).onJobs('orders', 'job', false, resume);
    assert.equal(render(request, 'lookup').lookup.locate, undefined);
    render(request).onJobs('orders', 'job', true, resume);
    render(request, 'lookup').lookup.locate('original');
    assert.deepEqual(batches, [{ table: 'orders', job: 'job', batchKey: 'original', member: reviewMember }]);
    assert.equal(render(request), undefined);
    const updated = { ...scope, tableKeys: ['orders'] };
    render(updated);
    const returned = render(updated);
    assert.deepEqual(returned.updated, ['orders']);
    assert.equal(returned.resume, resume);
    returned.onClose();
    assert.equal(render(updated), undefined);
    assert.equal(count, 4, 'a request must be consumed once despite a fresh inline completion callback');
  }
  return { workbench, readiness, testHandoff, reportFixture };
}
