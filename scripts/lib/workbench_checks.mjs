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
  operation: { ...scope, operationKey: 'synthetic' }, platform: true, rowCounts: payload.summary.tableCounts,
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
  const readiness = load('reviewReadiness.ts', {
    './apparelModel': model, './importJobStatus': load('importJobStatus.ts'), './importJobModel': importModel,
  });
  const { sourceChecks } = readiness;
  const jobs = (...importJobs) => sourceChecks({ ...payload, config: { ...payload.config, importJobs } })[0];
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
    react: React, 'react/jsx-runtime': jsx, './styles-daily-workbench.css': {}, './apparelApi': {},
    './reviewReadiness': readiness, './reviewActions': load('reviewActions.ts'),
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
  for (const stale of [{ dataRevision: 'new' }, { snapshot: { ...snapshot, day: day - 1 } }]) {
    assert.doesNotMatch(render(stale), /首要线索|待处理 1|提交子订单/);
    assert.match(render(stale), /需重新核对/);
  }
  const hooks = createHookFixture();
  const requests = [];
  let focus;
  const active = load('DailyWorkbench.tsx', { ...deps, react: { ...React, ...hooks.react },
    './apparelApi': { fetchReviewPlan: ({ signal, headers }) => new Promise(resolve => requests.push({ signal, headers, resolve })) },
  }, {
    document: { hidden: false },
    window: { addEventListener: (_, fn) => { focus = fn; }, removeEventListener: () => { focus = undefined; } },
  });
  const draw = () => markup(hooks.render(() => active.DailyWorkbench({ payload, snapshot, dataRevision: 'data' })));
  draw();
  assert.equal(requests.length, 0, 'opening the workflow must not initiate business queries');
  focus(); focus();
  assert.ok(requests[0].signal.aborted);
  assert.deepEqual(requests[1].headers, { 'X-BI-User-Workspace-Key': 'u', 'X-BI-Workspace-Key': 'sandbox' });
  requests[0].resolve({ revision: 'old', plan: {} });
  await Promise.resolve();
  assert.match(draw(), /待处理 1/);
  requests[1].resolve({ revision: 'new', plan: {} });
  await Promise.resolve();
  assert.doesNotMatch(draw(), /待处理 1/);
  assert.equal(focus, undefined);

  function testHandoff(makeWorkspace) {
    const hooks = createHookFixture();
    const Workflow = makeWorkspace(hooks);
    const findDaily = item => !React.isValidElement(item) ? undefined : item.props.onSnapshot ? item.props
      : React.Children.toArray(item.props.children).map(findDaily).find(Boolean);
    let count = 0;
    const render = reviewRequest => findDaily(hooks.render(() => Workflow({
      payload, reviewRequest, onReviewHandled: () => { count++; },
    })));
    const request = { ...scope, tableKeys: ['orders', 'sales', 'orders'] };
    for (const invalid of [{ ...request, workspaceKey: 'other' }, { ...request, userWorkspaceKey: 'other' }]) {
      render(invalid); assert.equal(render(invalid), undefined);
    }
    render(request);
    const daily = render(request);
    assert.deepEqual(daily.updated, ['orders', 'sales']);
    daily.onClose();
    assert.equal(render(request), undefined);
    assert.equal(count, 3, 'a request must be consumed once despite a fresh inline completion callback');
  }
  return { workbench, readiness, testHandoff, reportFixture };
}
