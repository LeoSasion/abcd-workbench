import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { createHookFixture } from './lib/typescript_fixture.mjs';
import { checkReviewFollowup } from './lib/review_followup_checks.mjs';
import { checkWorkbench } from './lib/workbench_checks.mjs';
import { checkRecovery } from './lib/review_recovery_checks.mjs';

const projectRoot = path.resolve(import.meta.dirname, '..');
const app = fs.readFileSync(path.join(projectRoot, 'frontend/src/App.tsx'), 'utf8');
const workspace = fs.readFileSync(path.join(projectRoot, 'frontend/src/WorkflowWorkspace.tsx'), 'utf8');
const navigation = fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceNavigation.ts'), 'utf8');

const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const compile = (source) => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
function loadImportModel(file, dependencies = {}, globals = {}) {
  const source = fs.readFileSync(path.join(projectRoot, 'frontend/src', file), 'utf8');
  const module = { exports: {} };
  new Function('require', 'module', 'exports', ...Object.keys(globals), compile(source))((name) => {
    assert.ok(name in dependencies, name);
    return dependencies[name];
  }, module, module.exports, ...Object.values(globals));
  return module.exports;
}
const workspaceNavigation = loadImportModel('workspaceNavigation.ts');
await checkRecovery(loadImportModel);
const importModel = loadImportModel('importJobModel.ts', {
  './importOptions': loadImportModel('importOptions.ts'),
  './importJobStatus': loadImportModel('importJobStatus.ts'),
  './importApi': {},
  './abortableDelay': {},
});
const { workbench, readiness, testHandoff, reportFixture } =
  await checkWorkbench(loadImportModel, React, require('react/jsx-runtime'), renderToStaticMarkup, importModel);
const importStatuses = ['staging', 'planning', 'committing', 'running', 'preview-ready', 'preview-stale',
  'failed', 'canceled', 'success', 'succeeded', 'outcome-unknown', 'unrecognized'];
assert.deepEqual(importStatuses.filter((status) => importModel.jobHasFailureStatus({ status })), ['preview-stale', 'failed']);
let graphBuilds = 0;
let displayedRecommendationCount;
const actionHandlers = new Map();
const workflowModule = { exports: {} };
const workflowRequire = (name) => {
  if (name === './DailyWorkbench') return workbench;
  if (name === './InterfaceMode') return { useStudio: () => false };
  if (name === './dashboardMetricValue') return { dashboardDataRevision: () => 'scoped' };
  if (name === './Button' || name.startsWith('@douyinfe/semi-ui/')) {
    return { __esModule: true, default: ({ children, onClick }) => {
      if (onClick && typeof children === 'string') actionHandlers.set(children, onClick);
      return React.createElement('span', null, children);
    } };
  }
  if (name === './workspaceNavigation') return workspaceNavigation;
  if (name === './dashboardModel') return { formatCompactNumber: String };
  if (name === './formulaManagementModel') return { manageableCalculatedFields: (items) => items ?? [] };
  if (name === './importJobModel') return importModel;
  if (name === './metadataImpact') return { buildRelationshipGraphEdges: () => { graphBuilds++; return [{ saved: true }, { saved: false }]; } };
  if (name === './WorkspaceContextStrip') return { WorkspaceContextStrip: ({ summary, children }) => { displayedRecommendationCount = summary.find((item) => item.label === '关联建议').value; return children; } };
  return require(name);
};
new Function('require', 'module', 'exports', compile(workspace))(workflowRequire, workflowModule, workflowModule.exports);
testHandoff((hooks) => {
  const module = { exports: {} };
  new Function('require', 'module', 'exports', compile(workspace))(name => name === 'react'
    ? { ...React, ...hooks.react } : workflowRequire(name), module, module.exports);
  return module.exports.WorkflowWorkspace;
});
const workflowPayload = { config: { navigation: [], relationships: [], dashboards: [], dashboardModules: [], tableViews: [] }, summary: {} };
const tableCatalog = [
  { type: 'group', tableKey: 'orders' },
  { type: 'table' },
  { type: 'table', tableKey: '' },
  { type: 'table', tableKey: 'orders' },
  { type: 'table', tableKey: ' ' },
];
assert.deepEqual(tableCatalog.filter(workspaceNavigation.isWorkspaceTableModule), tableCatalog.slice(3));
const catalogMarkup = renderToStaticMarkup(React.createElement(workflowModule.exports.WorkflowWorkspace, {
  payload: { config: { ...workflowPayload.config, navigation: tableCatalog }, summary: { relationshipRecommendations: 0 } },
}));
assert.match(catalogMarkup, /2 个数据源/, 'The workflow counts table modules in the shared navigation catalog.');
for (const title of ['订单量怎么变了？', '哪些商品在退款？', '净销售额为什么变了？']) {
  assert.ok(actionHandlers.has(title) && catalogMarkup.includes(title));
}
for (const count of [0, 7, undefined]) {
  workflowPayload.summary.relationshipRecommendations = count;
  renderToStaticMarkup(React.createElement(workflowModule.exports.WorkflowWorkspace, { payload: workflowPayload }));
  assert.equal(displayedRecommendationCount, count ?? 1);
  assert.equal(graphBuilds, count === undefined ? 1 : 0, 'an available summary, including zero, must skip graph construction');
}

const recommendations = { semanticFields: 23, metrics: 17, indexRecommendations: ['a', 'b'] };
const summaryJob = { tableKey: 'table-a', moduleKey: 'module-a', tableName: '合成导入数据', filename: 'sample.csv', importedRows: 12 };
const durableJob = { ...summaryJob, status: 'succeeded', result: { importResult: { postImportRecommendations: recommendations } } };
const legacyJob = { ...summaryJob, status: 'success', result: { postImportRecommendations: recommendations } };
const opened = [];
function renderJobs(importJobs, readOnly = false) {
  actionHandlers.clear();
  const payload = { ...workflowPayload, config: { ...workflowPayload.config, importJobs,
    navigation: [{ type: 'table', tableKey: summaryJob.tableKey, moduleKey: summaryJob.moduleKey, name: summaryJob.tableName }],
  } };
  return renderToStaticMarkup(React.createElement(workflowModule.exports.WorkflowWorkspace, {
    payload, readOnly, onAskImportFollowUp: (target) => opened.push(target),
  }));
}
for (const job of [durableJob, legacyJob]) {
  for (const readOnly of [false, true]) {
    const markup = renderJobs([job], readOnly);
    assert.match(markup, /class="workflow-followup-card"/, job.status + ' should offer the workflow follow-up');
    assert.match(markup, /最近成功导入 12 行/);
    assert.match(markup, /语义 23/);
    assert.match(markup, /指标 17/);
    assert.match(markup, /索引建议 2/);
    assert.equal(actionHandlers.has('推荐看板'), !readOnly);
    assert.equal(actionHandlers.has('检查字段'), !readOnly);
    assert.equal(actionHandlers.has('查看数据源'), readOnly);
    actionHandlers.get('让 AI 继续')();
    assert.deepEqual(opened.pop(), {
      tableKey: 'table-a', moduleKey: 'module-a', tableName: '合成导入数据',
      filename: 'sample.csv', postImport: recommendations,
    });
  }
}
for (const status of ['preview-ready', 'failed', 'preview-stale', 'canceled']) {
  assert.doesNotMatch(renderJobs([{ ...summaryJob, status }]), /class="workflow-followup-card"/);
  assert.match(renderJobs([{ ...summaryJob, status }, legacyJob]), /最近成功导入 12 行/, 'Only a successful import of an existing table can supply the follow-up.');

}
assert.doesNotMatch(renderJobs([{ ...durableJob, tableKey: 'deleted' }]), /class="workflow-followup-card"/);
assert.doesNotMatch(renderJobs([{ ...durableJob, tableKey: '' }]), /class="workflow-followup-card"/);
const reportModel = { exports: {} };
new Function('module', 'exports', ts.transpileModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apparelModel.ts'), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
}).outputText)(reportModel, reportModel.exports);
const { rememberedSelection, reportScope, matchReportSources, shiftDay, snapshotMonths } = reportModel.exports;
const scoped = (userWorkspaceKey, key) => reportScope({ workspace: { userWorkspaceKey, key } });
const last = { scope: scoped('owner-a', 'main'), bindings: { sale: 'orders' } };
assert.equal(rememberedSelection(last.scope, last), last);
for (const other of [scoped('owner-b', 'main'), scoped('owner-a', 'other'), reportScope({})]) {
  assert.equal(rememberedSelection(other, last), undefined);
}
assert.equal(rememberedSelection('', { scope: '' }), undefined);
const roles = [{ key: 'sale', fields: ['amount', 'qty'] }, { key: 'refund', fields: ['refund', 'qty'] }];
const columns = { orders: ['amount', 'qty'], after: ['refund', 'qty'], extra: ['qty'] };
const match = (tableColumns, selection = {}) => matchReportSources({
  config: { navigation: Object.keys(tableColumns).map(tableKey => ({ type: 'table', tableKey })) }, tableColumns,
}, roles, selection);
assert.deepEqual(match(columns).bindings, { sale: 'orders', refund: 'after' });
assert.equal(match(columns).ready, true);
assert.equal(match({ ...columns, second: columns.orders }).ready, false);
assert.equal(match({ ...columns, second: columns.orders }, last.bindings).ready, true);
const stale = match({ ...columns, orders: [], second: columns.orders }, last.bindings);
assert.equal(stale.ready, false, 'a stale binding may not silently switch to a different compatible table');
assert.ok(stale.inputs[0].stale);
assert.deepEqual(match({ extra: ['qty'] }).inputs[0].closest.missing, ['amount']);
const reused = match({ both: ['qty', 'amount', 'refund'] });
assert.ok(reused.duplicates.has('both') && !reused.ready);
{
  let inspect;
  const questions = loadImportModel('ReviewQuestions.tsx', {
    'react/jsx-runtime': require('react/jsx-runtime'), './apparelModel': reportModel.exports,
    './Button': { __esModule: true, default: ({ onClick, children }) => { inspect = onClick; return children; } },
  });
  const { initialSource, rolesFor, temporary, ReviewRequirements } = questions;
  const quickRoles = [
    { key: 'orders', name: '平台订单', fields: ['店铺标记', '子订单编号', '订单提交时间'], matchFields: ['主订单编号', '商品ID'] },
    { key: 'sales', name: '平台售后', fields: ['店铺标记', '售后单号', '售后申请时间', '售后状态', '退商品金额（元）'],
      matchFields: ['订单号', '商品单号', '商品ID'] },
  ];
  const spec = { roles, quickRoles, platformRoles: [...quickRoles, { key: 'funds', fields: ['动账金额'] }] };
  const payload = tableColumns => ({ config: { navigation: Object.keys(tableColumns).map(tableKey =>
    ({ tableKey, name: tableKey, type: 'table' })) }, tableColumns });
  const onlyOrders = payload({ orders: quickRoles[0].fields });
  const onlySales = payload({ sales: quickRoles[1].fields });
  const aliases = matchReportSources(payload({ approx: ['门店','子订单号','下单时间'] }),[quickRoles[0]],{});
  assert.equal(aliases.ready,false);
  assert.equal(aliases.inputs[0].closest.hints.length,3);
  assert.match(renderToStaticMarkup(React.createElement(ReviewRequirements, {
    match:aliases,source:'orders',busy:false,onSource() {},
  })),/门店.*店铺标记.*子订单号.*子订单编号.*下单时间.*订单提交时间.*未自动替换/);
  const both = payload({ ...onlyOrders.tableColumns, ...onlySales.tableColumns });
  const full = payload({ ...both.tableColumns, cash: ['动账金额'] });
  const saved = { bindings: { sale: 'earlier' } };
  assert.equal(initialSource(payload({}), spec), 'orders');
  assert.equal(initialSource(payload({ partial: ['售后单号', '售后申请时间'] }), spec), 'sales');
  assert.equal(initialSource(payload({ partial: ['子订单编号', '订单提交时间'] }), spec), 'orders');
  assert.equal(initialSource(onlyOrders, spec), 'orders');
  assert.equal(initialSource(onlySales, spec), 'sales');
  assert.equal(initialSource(both, spec), 'pair');
  assert.equal(initialSource(full, spec), 'platform');
  assert.equal(initialSource(both, spec, undefined, saved), 'apparel');
  assert.equal(initialSource(both, spec, 'sales', saved), 'pair');
  assert.equal(initialSource(full, spec, 'orders', saved), 'orders');
  assert.ok(temporary('pair') && temporary('orders') && temporary('sales') && !temporary('platform'));
  let inspected;
  const match = matchReportSources(both, rolesFor(spec, 'pair'), {});
  assert.ok(match.ready && !matchReportSources(both, rolesFor(spec, 'platform'), {}).ready);
  const html = renderToStaticMarkup(React.createElement(ReviewRequirements, {
    match, source: 'pair', busy: false, onSource: key => { inspected = key; },
  }));
  assert.match(html, /匹配原单还缺.*主订单编号/);
  assert.match(html, /商品单号/);
  inspect();
  assert.equal(inspected, 'sales');

  const hooks = createHookFixture(), queries = [];
  const scope = { userWorkspaceKey: 'owner-a', workspaceKey: 'mine' };
  const shared = { revision: 'original', plan: {
    bindings: { orders: 'orders', sales: 'sales', funds: 'cash' }, review: 'yesterday',
  } };
  let planReads = 0, failedRead = false, override, failedCalculation, refreshActive, currentRole = 'editor';
  const tab = new EventTarget();
  const access = { readPlanAccess: async () => ({ ...shared, ...scope, memberKey: 'fixture', role: currentRole, freshness: 'current' }) };
  const freshness = loadImportModel('useReviewFreshness.ts', {
    react: React, './reviewRecoveryApi': access,
  }, { window: tab, document: tab });
  const Daily = loadImportModel('DailyReview.tsx', {
    './useReviewFreshness': freshness,
    react: { ...React, ...hooks.react }, 'react/jsx-runtime': require('react/jsx-runtime'),
    './InterfaceMode': {}, './DecisionBrief': { __esModule: true, default: 'brief' }, './studio/SalesBridge': {},
    './AppDialogFrame': { AppDialogFrame: 'dialog' }, './Button': { __esModule: true, default: 'button' },
    './ApparelReport': { ApparelSources: 'sources' }, './apparelModel': reportModel.exports,
    './DailyWorkbench': workbench, './reviewReadiness': readiness,
    './reviewRecovery': {}, './reviewRecoveryApi': access,
    './ReviewPlanChanges': { __esModule: true, default: 'confirm-plan', PlanDiff: 'plan-diff' },
    './ReviewQuestions': questions, './apparelReview': { modes: { latest: '最近快照日', last7: '近 7 天' } },
    './reviewTracking': { ruleInputs: () => ({}), parseRules: () => ({ rules: {}, changes: [], valid: true }) },
    './ReviewTrackingPanel': { RuleFields: 'rules' }, './fileDownload': {}, './operationApi': {},
    './OperationFeedback': { OperationFeedback: 'feedback' },
    './useRollingFilters': { useShanghaiDay: active => { refreshActive = active; return '2026-03-15'; } },
    './dashboardRollingDates': { shanghaiDay: () => '2026-03-15' },
    './useOperationRequest': { useOperationRequest: () => ({ active: false, reset() {},
      begin: () => ({ ...scope, operationKey: 'operation', controller: new AbortController() }), complete: () => true,
      fail: (_, error) => { failedCalculation = error; return true; } }) },
    './apparelApi': {
      describeApparelMetrics: async () => spec, fetchReviewPlan: async () => {
        planReads++;
        if (failedRead) throw Error('synthetic read interrupted');
        return shared;
      },
      saveReviewPlan: () => assert.fail('temporary review attempted to modify a saved plan'),
      calculateReview: async input => {
        queries.push(JSON.parse(JSON.stringify(input)));
        return { ...reportFixture, bindings: input.bindings, review: { ...reportFixture.review, mode: input.review },
          operation: { ...scope, operationKey: 'operation' }, ...override };
      },
    },
  }).default;
  const nodes = element => !React.isValidElement(element) ? [] : [element, ...React.Children.toArray(
    [element.props.actions, element.props.children]).flatMap(nodes)];
  let digest;
  const onSnapshot = snapshot => { digest = snapshot; };
  const render = (question, extra = {}) => nodes(hooks.render(() => Daily({
    payload: { ...full, summary: {}, workspace: { ...scope, key: scope.workspaceKey } },
    question, member: JSON.stringify(['owner-a', 'mine', 'fixture', 'editor']), readOnly: false, dataRevision: 'scoped', onSnapshot, ...extra,
  })));
  const action = (tree, name) => tree.find(node => node.type === 'button' && node.props.children === name)?.props.onClick;
  const change = (tree, value, next) => tree.find(node => node.type === 'select' && node.props.value === value)
    .props.onChange({ target: { value: next } });
  const tick = () => new Promise(resolve => setImmediate(resolve));
  render();
  await tick();
  assert.equal(queries.pop().reviewRevision, 'original');
  render().find(node => node.type === 'brief').props.onFollow('object-id', 'orderLines');
  const followup = render().find(node => node.props.data?.saved).props;
  assert.deepEqual(followup.focus, { objectKey: 'object-id', kind: 'orderLines' });
  assert.equal(followup.revision, 'original');
  assert.equal(followup.readOnly, false);
  action(render(), '调整方案')();
  change(render(), 'platform', 'pair');
  change(render(), 'yesterday', 'last7');
  const trial = render();
  for (const label of ['清除方案', '更新方案', '保存方案']) assert.equal(action(trial, label), undefined);
  action(trial, '生成复盘')();
  await tick();
  assert.deepEqual(queries.pop(), { bindings: { orders: 'orders', sales: 'sales' }, review: 'last7', rules: {} });
  assert.equal(render().find(node => node.props.data?.saved), undefined);
  assert.equal(render().find(node => node.type === 'brief').props.onFollow, undefined);
  action(render(), '带入日常复盘')();
  await tick();
  const carried = render();
  assert.ok(carried.find(n => n.type === 'select' && n.props.value === 'last7'));
  assert.deepEqual(carried.find(n => n.type === 'sources').props.match.bindings,shared.plan.bindings);
  assert.ok(carried.find(n => n.type === 'plan-diff'));
  assert.ok(action(carried,'更新方案'));
  assert.equal(queries.length,0,'trial transfer cannot query or replace the saved plan');
  const complex = { ...spec, platformRoles:[{...quickRoles[0],fields:[...quickRoles[0].fields,'商品ID']},...spec.platformRoles.slice(1)] };
  const spare = payload({ ...full.tableColumns, usable:complex.platformRoles[0].fields });
  const proposed = questions.carrySources(spare,complex,'orders',{}, {orders:'orders'});
  const unfit = matchReportSources(spare,complex.platformRoles,proposed.binding);
  assert.ok(!unfit.ready && unfit.inputs[0].stale && !unfit.bindings.orders);
  assert.deepEqual(unfit.inputs[0].closest.missing,['商品ID']);
  const twins = payload({...full.tableColumns,extra:quickRoles[1].fields});
  assert.equal(questions.carrySources(twins,spec,'orders',{}, {orders:'orders'}).binding.sales,'');
  assert.equal(questions.carrySources(full,spec,'orders',{sales:''}, {orders:'orders'}).binding.sales,'');
  assert.equal(questions.carrySources(full,spec,'apparel',{},{sale:'old'}).next,'apparel');
  hooks.reset();
  render('apparel');
  await tick();
  render('apparel').find(node => node.type === 'input' && node.props.type === 'date')
    .props.onChange({ target: { value: '2026-03-08' } });
  change(render('apparel'), 'apparel', 'sales');
  action(render('apparel'), '生成复盘')();
  await tick();
  assert.deepEqual(queries.pop(), { bindings: { sales: 'sales' }, review: 'latest', rules: {} });
  assert.equal(planReads, 1, 'business questions do not load the shared review plan');
  assert.equal(shared.plan.review, 'yesterday');
  currentRole = 'viewer';
  action(render('apparel'), '带入日常复盘')();
  await tick();
  const changed = render('apparel');
  assert.match(changed.find(n => n.props.role === 'alert').props.children, /权限已变化/);
  assert.equal(changed.find(n => n.type === 'plan-diff'), undefined);
  hooks.reset();
  const viewer = { member: JSON.stringify(['owner-a', 'mine', 'fixture', 'viewer']), readOnly: true };
  render('sales', viewer);
  await tick();
  change(render('sales', viewer), 'pair', 'sales');
  action(render('sales', viewer), '生成复盘')();
  await tick();
  assert.deepEqual(queries.pop().bindings, { sales: 'sales' });
  action(render('sales', viewer), '带入日常复盘')();
  await tick();
  const viewed = render('sales', viewer);
  assert.ok(viewed.some(n => n.type === 'p' && /最近订单日.*最近售后申请日/.test(n.props.children)));
  for (const name of ['保存方案', '更新方案', '清除方案']) assert.equal(action(viewed, name), undefined);
  action(viewed, '生成复盘')();
  await tick();
  assert.deepEqual(queries.pop().bindings, shared.plan.bindings);
  assert.equal(render('sales', viewer).find(n => n.type === 'brief').props.focus, 'refundAmount');
  currentRole = 'editor';
  hooks.reset();
  const updated = { updated: ['orders', 'sales', 'cash'], focus: { revision: shared.revision, target: 'tasks' } };
  render(undefined, updated);
  await tick();
  assert.equal(queries.pop().reviewRevision, shared.revision);
  const tasks = render(undefined, updated).find(n => n.props.data?.saved).props;
  assert.equal(tasks.focusCenter, 1);
  assert.equal(digest.revision, shared.revision);
  assert.equal(refreshActive, true);
  tasks.onHold(true);
  render(undefined, updated);
  assert.equal(refreshActive, false, 'crossing midnight cannot interrupt a pending confirmation');
  tasks.onChange(undefined);
  render(undefined, updated);
  assert.equal(digest.tasks, undefined, 'unknown receipts cannot expose a stale count');
  tasks.onRefresh();
  render(undefined, updated);
  await tick();
  render(undefined, updated);
  assert.equal(queries.pop().reviewRevision, shared.revision);
  assert.equal(refreshActive, true);
  assert.equal(digest.tasks.pending, 1);
  assert.equal(failedCalculation, undefined);
  hooks.reset();
  const mixed = { updated: ['orders', 'other'] };
  failedRead = true;
  render(undefined, mixed);
  await tick();
  assert.equal(digest, undefined, 'a failed plan read invalidates the previous summary');
  failedRead = false;
  action(render(undefined, mixed), '重新读取方案')();
  render(undefined, mixed);
  await tick();
  const verifyFirst = render(undefined, mixed);
  assert.equal(queries.length, 0, 'an unrelated file in this round requires a binding check');
  assert.ok(action(verifyFirst, '生成复盘'));
  assert.equal(digest, undefined);
  hooks.reset();
  const unrelated = { updated: ['removed'] };
  render(undefined, unrelated);
  await tick();
  assert.equal(render(undefined, unrelated).find(node => node.type === 'sources').props.match.ready, false);
  assert.equal(queries.length, 0);
  assert.equal(questions.afterUpdate(full, spec, ['orders'], shared.plan).auto, true);
  assert.equal(questions.afterUpdate(full, spec, ['sales'], null).source, 'platform');
  assert.equal(questions.afterUpdate(onlySales, spec, ['sales'], null).source, 'sales');
  const alsoOrders = payload({ ...full.tableColumns, extra: quickRoles[0].fields });
  const hint = questions.afterUpdate(alsoOrders, spec, ['extra'], shared.plan);
  assert.ok(!hint.auto && !hint.reuse);
  assert.equal(matchReportSources(alsoOrders, rolesFor(spec, hint.source), {}).bindings.orders, '');
  assert.match(renderToStaticMarkup(React.createElement(questions.UpdatedTables, {
    payload: full, keys: ['orders', 'removed'], bindings: shared.plan.bindings,
  })), /最近一次导入 2 张表.*选用其中 1 张.*核对未选用的表.*此表已不可用.*另选用 2 张表.*sales.*cash/);
  for (const invalid of [{ bindings: { ...shared.plan.bindings, orders: 'another' } },
    { review: { mode: 'latest' } }, { decision: { cards: [] } }]) {
    hooks.reset();
    digest = { revision: shared.revision };
    failedCalculation = undefined;
    override = invalid;
    render(undefined, updated);
    await tick();
    assert.match(failedCalculation.message, /来源或日期不符|没有返回经营指标/);
    assert.equal(render(undefined, updated).find(node => node.type === 'brief'), undefined);
    assert.equal(digest, undefined, 'a failed recheck cannot leave the prior task count behind');
  }
}
await checkReviewFollowup(loadImportModel);
assert.deepEqual(snapshotMonths(['2023-12-31', '2024-01-31', '2024-02-29', '2024-03-30', '2024-04-30']), [
  { start: '2024-02-01', end: '2024-02-29' }, { start: '2024-01-01', end: '2024-01-31' },
]);
assert.equal(shiftDay('2026-01-01', -1), '2025-12-31');
assert.equal(shiftDay('', 1), '');
const apparel = fs.readFileSync(path.join(projectRoot, 'frontend/src/ApparelReport.tsx'), 'utf8');
assert.match(apparel, /focus\(\{ preventScroll: true \}\)/);
assert.doesNotMatch(apparel, /\.scrollIntoView\(/, 'Report focus must not scroll the scaled viewport frame.');
const resultsModule = { exports: {} };
new Function('module', 'exports', ts.transpileModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apparelResults.ts'), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
}).outputText)(resultsModule, resultsModule.exports);
const reportModule = { exports: {} };
const reportRequire = (name) => name === './apparelResults' ? resultsModule.exports
  : name === './reviewTracking' ? trackingModule
  : name === './Button' ? { __esModule: true, default: 'button' } : name.startsWith('./') ? {} : require(name);
new Function('require', 'module', 'exports', ts.transpileModule(apparel, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
}).outputText)(reportRequire, reportModule, reportModule.exports);
const { expected } = JSON.parse(fs.readFileSync(path.join(projectRoot,
  'scripts/fixtures/apparel_metrics.json'), 'utf8'));
function renderReport(metrics, diagnostics = []) {
  const report = {
    metrics, diagnostics, operation: { operationKey: 'report-test' },
    definition: { units: { currency: 'CNY' }, stockSalesStart: '2026-06-01', sales: '销售', returns: '退货',
      eligible: '可售', company: '公司', shop: '店铺', cost: '成本', lateData: '重算' },
  };
  return renderToStaticMarkup(React.createElement(reportModule.exports.ApparelResults, { report }));
}
const rendered = renderReport(expected);
assert.ok(rendered.includes('导出分析 CSV'));
const stores = [['North 10', 10], ['North 2', 2], ['South', null], ['West', 0], ['East', -2], ['North 3', null]];
const { visibleRows } = resultsModule.exports;
assert.deepEqual(visibleRows(stores, ' north ', { column: 1, descending: false }).map(r => r[1]), [2, 10, null]);
assert.deepEqual(visibleRows(stores, '', { column: 1, descending: true }).map(r => r[1]), [10, 2, 0, -2, null, null]);
assert.deepEqual(visibleRows(stores, '缺少'), []);
assert.deepEqual(stores.map(r => r[1]), [10, 2, null, 0, -2, null], 'sorting the table must not mutate CSV order');
const { rows, filename } = resultsModule.exports.reportCsv({
  analysisWindow: { start: '2026-06-01', end: '2026-06-30' }, operation: { operationKey: 'scope-receipt' },
  definition: { units: { currency: 'CNY', unit: '件' } }, diagnostics: ['期末缺数'],
  metrics: { ...expected, stockSalesRatio: null, dynamicSalesRate: 0, netSalesQty: -5 },
}, [['库存', '=原表', 42]]);
assert.equal(filename, '经营分析_2026-06-01_2026-06-30');
assert.ok(rows.every(r => r.计算任务 === 'scope-receipt' && r.统计结束 === '2026-06-30'));
const kpi = label => rows.find(row => row.分组 === '总体' && row.指标 === label);
assert.equal(kpi('净销售额').数值, 12670);
assert.equal(kpi('净销量').数值, -5);
assert.equal(kpi('库销比').数值, null);
assert.equal(kpi('动销率').数值, 0);
assert.equal(kpi('公司售罄率').数值, expected.companySellThroughRate);
assert.ok(rows.some(row => row.分组 === '数据提示' && row.说明 === '期末缺数'));
assert.ok(rows.some(row => row.分组 === '数据来源' && row.说明 === '=原表' && row.数值 === 42));
for (const key of ['JST-SHOP-A', 'JST-WMS-EAST', '2026-06-01']) assert.ok(rows.some(row => row.对象.includes(key)));
for (const value of ['12,670', '80%', '21.8919%', '3.5679', '0.2429', '6,790', '5,880',
  'JST-WMS-EAST', 'JST-WMS-SOUTH', 'JST-SHOP-A', 'JST-SHOP-B', 'report-test']) {
  assert.ok(rendered.includes(value), `Missing expected report value ${value}`);
}
const partial = renderReport({ ...expected, stockSalesRatio: null, dynamicSalesRate: 0 }, ['缺少期末快照']);
assert.match(partial, /缺少期末快照.*动销率<\/dt><dd>0%<\/dd>.*库销比<\/dt><dd>—<\/dd>/);

function loadModel(file) {
  const module = { exports: {} };
  new Function('require', 'module', 'exports', ts.transpileModule(readSource(file), {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText)(reportRequire, module, module.exports);
  return module.exports;
}
function readSource(file) {
  return fs.readFileSync(path.join(projectRoot, 'frontend/src', file), 'utf8');
}

const trackingModule = loadModel('reviewTracking.ts');
const { reviewFigures, reviewCsv } = loadModel('apparelReview.ts');
const period = (day, values, warning) => ({
  metrics: { ...expected, ...values },
  analysisWindow: { start: day, end: day }, diagnostics: [warning],
  definition: { units: { currency: 'CNY', unit: '件' } },
});
const dayReport = {
  ...period('2026-06-30', {
    netSalesAmount: 0, grossSalesAmount: 200, refundAmount: 200, dynamicSalesRate: 0.25, stockSalesRatio: null,
    channelSellThrough: { shared: { shopName: '同店', netSalesQty: 0 }, added: { shopName: '新增', netSalesQty: null } },
  }, '期末需核对'),
  previous: period('2026-06-29', {
    netSalesAmount: 90, grossSalesAmount: 100, refundAmount: 10, dynamicSalesRate: 0.5,
    channelSellThrough: { shared: { shopName: '旧名', netSalesQty: 5 } },
  }, '期初需核对'),
  review: { hasActivity: true, previousHasActivity: true, asOf: '2026-06-30', latestSnapshot: '2026-06-30', lagDays: 0 },
  shopComparisons: [{ id: 'shared', current: 0, prior: 5, currentDays: 1, priorDays: 1, comparable: true, delta: -5, rate: -100 }],
  operation: { operationKey: 'both-periods' },
};
{
  const { shopRows, shopGroups, shopCsv, changeRate } = loadModel('reviewShops.ts');
  const shop = (net, sold = net) => ({ netSalesQty: net, grossSalesQty: sold, returnedQty: net == null ? null : sold - net });
  const test = {
    ...dayReport,
    metrics: { channelSellThrough: {
      x: { ...shop(0, 12), shopName: '同名' }, y: { ...shop(-3, 2), shopName: '同名' },
      introduced: shop(4), stockOnly: shop(null), flat: shop(-1), negative: shop(6), near: shop(80.000001),
    } },
    previous: { ...dayReport.previous, metrics: { channelSellThrough: {
      x: { ...shop(5, 10), shopName: '旧名' }, y: shop(3, 5), removed: shop(2), flat: shop(0),
      negative: shop(-6), near: shop(100),
    } } },
    tracking: { shopAlerts: { threshold: 20, items: [{ id: 'x', dropPct: 100 }, { id: 'y', dropPct: 200 }] } },
    shopComparisons: [
      ['x', 0, 5, -5, -100, 2, 7], ['y', -3, 3, -6, -200, -3, 3],
      ['flat', -1, 0, -1, null, -1, 0], ['negative', 6, -6, 12, null, 12, 0],
      ['near', 80.000001, 100, -19.999999, -19.999999, -19.999999, 0],
    ].map(([id, current, prior, delta, rate, soldChange, returnChange]) =>
      ({ id, current, prior, delta, rate, soldChange, returnChange, comparable: true, currentDays: 1, priorDays: 1,
        rateReason: prior === 0 ? '前期净销量为零' : prior < 0 ? '前期净销量为负' : '' })),
  };
  const shops = shopRows(test);
  const groups = shopGroups(shops, '');
  assert.equal(groups.全部.length, 8);
  assert.deepEqual(groups.预警.map(r => r.id), ['y', 'x']);
  assert.equal(groups.净销量减少.length, 4);
  assert.equal(groups.不计降幅.length, 5);
  assert.deepEqual(shopGroups(shops, ' 旧名 ').全部.map(r => r.id), ['x']);
  assert.equal(shopGroups(shops, '同名').全部.length, 2);
  assert.equal(shopGroups(shops, 'iNTRO').全部[0].reason, '前期缺少交易');
  assert.equal(groups.预警[0].rate, -200);
  assert.equal(shopGroups(shops, 'near').预警.length, 0);
  assert.equal(changeRate(shops.find(r => r.id === 'near'), 20), '降幅 <20%');
  assert.equal(shops.find(r => r.id === 'negative').rate, null);
  assert.equal(shops.find(r => r.id === 'flat').change, -1);
  assert.equal(shops.find(r => r.id === 'flat').reason, '前期净销量为零');
  assert.equal(shops.find(r => r.id === 'removed').change, null);
  assert.equal(shops.find(r => r.id === 'stockOnly').reason, '两期缺少交易');
  const csv = shopCsv(test, groups.预警);
  assert.equal(csv.rows.length, 2);
  assert.equal(csv.rows[1].本期净销量, 0);
  assert.equal(csv.rows[1].前期名称, '旧名');
  assert.equal(csv.rows[1].销售量变化, 2);
  assert.equal(csv.rows[1]['退货影响（前期减本期）'], -7);
  assert.equal(csv.rows[1].净销量变化, -5);
  assert.equal(csv.rows[1].前期开始, '2026-06-29');
  assert.equal(csv.rows[1].计算任务, 'both-periods');
  const partial = { ...test, review: { ...test.review, partial: true } };
  assert.ok(shopRows(partial).every(r => r.change == null && r.sold == null && r.rate == null && !r.alerted));
  assert.ok(reviewFigures({ ...dayReport, review: { ...dayReport.review, partial: true } }).rows.every(r => r.change == null));
  const none = shopRows({ ...test, review: { ...test.review, hasActivity: false } });
  assert.ok(none.every(r => r.rate == null && !r.alerted && r.change == null && r.a.net == null));
  assert.equal(shopGroups(shopRows(dayReport), '').预警.length, 0);
  for (const complete of [false, true]) {
    const weekly = {
      ...dayReport, review: { ...dayReport.review, days: 7 },
      shopNotice: complete ? undefined : '净销量有 1 家店铺暂不可比，待核差额 -60 件。',
      metrics: { ...dayReport.metrics, channelSellThrough: { A: shop(10), B: shop(70) } },
      previous: { ...dayReport.previous, metrics: { ...dayReport.previous.metrics, channelSellThrough: { A: shop(70), B: shop(70) } } },
      shopComparisons: [
        { id: 'A', current: 10, prior: 70, currentDays: complete ? 7 : 1, priorDays: 7, comparable: complete,
          reason: complete ? '' : '日期覆盖不全', delta: complete ? -60 : null, rate: complete ? -6000 / 70 : null,
          soldChange: complete ? -60 : null, returnChange: complete ? 0 : null },
        { id: 'B', current: 70, prior: 70, currentDays: 7, priorDays: 7, comparable: true, delta: 0, rate: 0, soldChange: 0, returnChange: 0 },
      ],
      tracking: { targets: [], shopAlerts: { threshold: 20, comparable: complete ? 2 : 1, excluded: complete ? 0 : 1,
        items: complete ? [{ id: 'A', name: 'A', dropPct: 6000 / 70, loss: 60, soldChange: -60, returnChange: 0 }] : [] } },
    };
    const rows = shopRows(weekly);
    assert.equal(shopGroups(rows, '').净销量减少.length, complete ? 1 : 0);
    const csv = shopCsv(weekly, rows).rows.find(r => r.店铺编号 === 'A');
    assert.equal(csv.本期净销量, 10);
    assert.equal(csv.前期净销量, 70);
    assert.equal(csv.净销量变化, complete ? -60 : null);
    assert.equal(csv['变化率（%）'], complete ? -6000 / 70 : null);
    assert.equal(csv.销售量变化, complete ? -60 : null);
    assert.equal(csv.本期交易天数, complete ? 7 : 1);
    assert.equal(reviewFigures(weekly).summary.includes('净销量变化最大'), complete);
    assert.equal(reviewFigures(weekly).summary.includes('待核差额 -60'), !complete);
    assert.equal(reviewCsv(weekly, []).rows.some(r => r.说明?.includes('待核差额 -60')), !complete);
    if (!complete) {
      assert.match(csv.预警判断, /日期覆盖不全/);
      const reason = '部分店铺日期覆盖不全';
      const mixed = { ...weekly, review: { ...weekly.review, pauses: { netSalesAmount: reason, netSalesQty: reason } },
        metrics: { ...weekly.metrics, netSalesAmount: 9600, netSalesQty: 80 },
        previous: { ...weekly.previous, metrics: { ...weekly.previous.metrics, netSalesAmount: 16800, netSalesQty: 140 } },
        tracking: { ...weekly.tracking, salesAlert: { actual: 9600, previous: 16800, triggered: null, dropPct: null, threshold: 20 } },
        decision: { cards: [{ label: '净销售额', unit: '元', pauseReason: reason,
          shopScope: { observed: -7200, count: 1, previous: 8400, current: 8400, change: 0, rate: 0, excluded: 1, gap: -7200 } }] } };
      const shown = reviewFigures(mixed);
      assert.match(shown.summary, /实录差额 -7,200.*可比 1 家.*前期 8,400.*可比变化 0（0%）.*待核差额 -7,200/);
      assert.match(shown.summary, /净销售额不可比 · 部分店铺日期覆盖不全/);
      assert.doesNotMatch(shown.summary, /销售额较前期减少|42\.86/);
      assert.equal(shopRows(mixed).find(r => r.id === 'B').change, 0);
      const exported = reviewCsv(mixed, []).rows;
      const scopes = exported.filter(r => r.分组 === '店铺范围');
      assert.deepEqual(scopes.map(r => r.数值), [-7200, 8400, 8400, 0, -7200, 0]);
      assert.equal(exported.find(r => r.指标 === '实际降幅').数值, null);
      assert.equal(exported.find(r => r.分组 === '变化' && r.指标 === '净销售额').数值, null);
    }
    assert.ok(shopRows({ ...weekly, shopComparisons: undefined }).every(r => r.change == null && !r.alerted));
  }
}
const daily = reviewFigures(dayReport);
assert.equal(daily.rows[0].current, '0');
assert.equal(daily.rows[0].delta, '-90 CNY');
assert.equal(daily.rows[2].delta, '-25 个百分点');
assert.equal(daily.rows[4].delta, '不可比');
assert.match(daily.summary, /销售额增加 100 CNY，退款额增加 190 CNY/);
assert.match(daily.summary, /同店 · shared.*减少 5 件/);
assert.doesNotMatch(daily.summary, /新增|旧名/);
assert.deepEqual(daily.diagnostics, ['本期 · 期末需核对', '前期 · 期初需核对']);
const incomplete = reviewFigures({ ...dayReport, review: { ...dayReport.review, lagDays: 3, previousHasActivity: false } });
assert.match(incomplete.summary, /早 3 天.*\n前期未见/);
assert.doesNotMatch(incomplete.summary, /净销量变化最大/);
const exported = reviewCsv(dayReport, [['库存快照', '=样例', 40]]);
assert.ok(exported.rows.every(r => r.计算任务 === 'both-periods'));
assert.equal(exported.rows.find(r => r.期间 === '本期' && r.分组 === '总体' && r.指标 === '净销售额').数值, 0);
assert.equal(exported.rows.find(r => r.期间 === '前期' && r.分组 === '总体' && r.指标 === '净销售额').数值, 90);
assert.equal(exported.rows.find(r => r.分组 === '变化' && r.指标 === '动销率').数值, -25);
assert.equal(exported.rows.find(r => r.分组 === '变化' && r.指标 === '库销比').数值, null);

const { parseRules, ruleInputs } = trackingModule;
const rules = { dailyNetSales: 100.25, shopDropPct: 12.5 };
assert.deepEqual(parseRules(ruleInputs(rules), rules).changes, []);
assert.equal(parseRules({ dailyNetSales: ' 100.25 ' }, rules).changes.length, 1);
assert.match(parseRules({}, rules).changes[0], /100.25 → 未启用/);
for (const raw of ['-1', '0', '0.001', '100.01', '1e2', 'Infinity', 'null', '2,7']) {
  assert.equal(parseRules({ salesDropPct: raw }).valid, false, raw);
}
assert.equal(parseRules({ shopDropPct: '100', dailyNetQty: '0.01' }).valid, true);
const hit = { actual: 0, previous: 5, threshold: 12.5, dropPct: 100, triggered: true };
const tracking = {
  targets: [{ metric: 'netSalesAmount', daily: 100.25, goal: 100.25, actual: 0, difference: -100.25, attainment: 0, met: false }],
  salesAlert: { ...hit, previous: 90 },
  shopAlerts: { threshold: 12.5, comparable: 1, excluded: 1, items: [
    { ...hit, id: 'shared', name: '同店', loss: 5, soldChange: -3, returnChange: 2 },
  ] },
};
const tracked = { ...dayReport, tracking, review: { ...dayReport.review, days: 1 } };
{
  const { shopRows, shopCsv } = loadModel('reviewShops.ts');
  const changed = {
    ...tracked,
    previous: { ...tracked.previous, metrics: { ...tracked.previous.metrics, channelSellThrough: {
      ...tracked.previous.metrics.channelSellThrough, missing: { shopName: '未见本期记录', netSalesQty: 10 },
    } } },
    review: { ...tracked.review, shopCoverageChanged: true },
    tracking: {
      targets: [{ ...tracking.targets[0], difference: null, attainment: null, met: null }],
      salesAlert: { ...tracking.salesAlert, triggered: null, dropPct: null },
      shopAlerts: { threshold: 12.5, comparable: 0, excluded: 3, items: [] },
    },
  };
  const result = reviewFigures(changed);
  assert.match(result.summary, /两期店铺范围不同/);
  assert.doesNotMatch(result.summary, /下降|还差|达标|未触发|前期净销售额不为正|净销量变化最大|销售额增加/);
  assert.ok(result.rows.every(r => r.change === null));
  const csv = reviewCsv(changed, []).rows;
  assert.ok(csv.filter(r => r.分组 === '变化').every(r => r.数值 === null));
  assert.equal(csv.find(r => r.指标 === '实际值').数值, 0);
  assert.match(csv.find(r => r.指标 === '实际降幅').说明, /两期店铺范围不同/);
  const shops = shopCsv(changed, shopRows(changed)).rows;
  assert.ok(shops.every(r => r.预警判断 === '两期店铺范围不同' && r.净销量变化 === null && r['变化率（%）'] === null));
  assert.equal(shops.find(r => r.店铺编号 === 'shared').本期净销量, 0);
}
{
  let download, csv, located;
  const links = [];
  const priorities = loadImportModel('reviewPriorities.ts');
  const Brief = loadImportModel('DecisionBrief.tsx', {
    react: React, 'react/jsx-runtime': require('react/jsx-runtime'), './apparelResults': resultsModule.exports,
    './reviewPriorities': priorities,
    './styles-decision.css': {}, './fileDownload': { downloadCsv: (_, __, rows) => { csv = rows; } },
    './Button': { __esModule: true, default: ({ children, onClick }) => {
      if (children === '导出复盘 CSV') download = onClick;
      if (children === '定位跟进') links.push(onClick);
      return null;
    } },
  }).default;
  const order = { key: 'orderLines', label: '提交子订单', unit: '条', value: 10, previous: 20, delta: null,
    comparable: false, items: [] };
  const refund = { ...order, key: 'refundAmount', label: '成功退款商品额', unit: '元', value: 0 };
  const sales = { ...refund, key: 'netSalesAmount', comparable: true, adverse: true, delta: -100, previous: 500 };
  const loss = { ...order, comparable: true, adverse: true, delta: -1000, previous: 2000 };
  const increased = { ...refund, comparable: true, adverse: true, delta: 100, previous: 200 };
  const rank = cards => priorities.reviewPriorities({ ...tracked, decision: { cards } }).map(x => x.key);
  assert.deepEqual(rank([loss, sales, increased]), ['refundAmount', 'netSalesAmount', 'orderLines']);
  assert.deepEqual(rank([loss, { ...sales, delta: -101 }, increased]), ['netSalesAmount', 'refundAmount', 'orderLines']);
  assert.deepEqual(rank([loss, refund]), ['refundAmount', 'orderLines']);
  assert.equal(priorities.reviewRate({ ...sales, previous: 0 }), null);
  assert.equal(priorities.reviewRate({ ...loss, comparable: false }), null);
  assert.equal(priorities.reviewRate(loss), -0.5);
  const render = (cards, issues = []) => renderToStaticMarkup(React.createElement(Brief, {
    report: { ...tracked, platform: true, rowCounts: { orders: 30, sales: 2, funds: 1 }, decision: { cards, issues },
      bindings: { orders: 'orders-key', sales: 'sales-key', funds: 'funds-key' } },
    sourceNames: { orders: '订单表', sales: '售后表', funds: '资金表' },
  }));
  const html = render([order, refund], ['仅前期有 1 家，请核对导出范围', '本期 1 笔、前期 0 笔售后未结束或状态不明']);
  assert.match(html, /仅前期有 1 家/);
  assert.match(html, /本期 1 笔、前期 0 笔售后未结束/);
  assert.doesNotMatch(html, /优先检查|未见不利变化|下降|改善/);
  download();
  assert.equal(csv[1].本期值, 0);
  assert.equal(csv[0].前期值, 20);
  assert.ok(csv.every(row => row.变化 === null && /仅前期有 1 家/.test(row.整体提示) && /售后未结束/.test(row.整体提示)));
  assert.ok(csv.every(row => row.核对提示.startsWith(row.项目) && row.计算任务 === 'both-periods'));
  assert.match(csv[0].来源表, /^订单表/);
  assert.match(csv[1].来源表, /^售后表/);
  assert.match(csv[0].统计口径, /提交日/);
  assert.match(csv[1].统计口径, /申请日/);
  const mixed = render([{ ...order, pauseReason: '部分店铺日期覆盖不全',
    shopScope: { observed: -10, count: 1, previous: 8, current: 9, change: 1, rate: 0.125, excluded: 1, gap: -11 } }]);
  assert.match(mixed, /实录 10.*可比 1 家.*前期 8.*可比变化 1（12.5%）.*待核差额 -11/);
  download();
  assert.equal(csv[0].变化, null);
  assert.equal(csv[0].可比变化 + csv[0].待核差额, csv[0].实录差额);
  assert.equal(csv[0]['可比变化率（1=100%）'], 0.125);
  const fewerRefunds = { ...refund, comparable: true, adverse: false, value: 100, previous: 120, delta: -20 };
  const moreOrders = { ...order, comparable: true, adverse: false, value: 100, previous: 90, delta: 10 };
  assert.deepEqual(rank([fewerRefunds, loss]), ['orderLines', 'refundAmount']);
  assert.deepEqual(rank([moreOrders, increased]), ['refundAmount', 'orderLines']);
  render([{ ...loss, currentDays: 1, priorDays: 1 }, fewerRefunds], ['排除记录示例　私有单号']);
  download();
  assert.match(csv[0].核对提示, /提交子订单下降/);
  assert.match(csv[0].记录覆盖, /本期 1\/1 天，前期 1\/1 天/);
  assert.match(csv[1].核对提示, /成功退款商品额本期未见不利变化/);
  assert.doesNotMatch(JSON.stringify(csv), /私有单号/);
  render([moreOrders, increased]);
  download();
  assert.match(csv[0].核对提示, /提交子订单本期未见不利变化/);
  assert.match(csv[1].核对提示, /成功退款商品额上升，优先检查退款商品/);
  assert.match(render([{ ...order, comparable: true, adverse: true, delta: -10 }]), /下降，优先检查/);
  for (const [focus, rowCounts, subject, unexpected] of [
    ['orderLines', { orders: 4 }, order, /成功退款|售后单号|全量经营核对|资金流水/],
    ['refundAmount', { sales: 2 }, refund, /提交子订单|店内子订单号|全量经营核对|资金流水/],
  ]) {
    const item = { dimension: '商品', name: '卫衣-09', current: 4, prior: 5 };
    const brief = renderToStaticMarkup(React.createElement(Brief, {
      focus, report: { ...tracked, platform: true, rowCounts,
        decision: { cards: [{ ...subject, items: [item] }], issues: [], notes: ['本期来源核对'] } },
    }));
    assert.match(brief, /卫衣-09/);
    assert.match(brief, /本期来源核对/);
    assert.doesNotMatch(brief, unexpected);
  }
  const breakdown = { 商品: { comparableCount: 5, currentOnly: 0, priorOnly: 1, excluded: 0,
    increases: 30, decreases: -5, remaining: 3, gap: -7 } };
  const rows = [
    { name: '外套', objectKey: 'coat', current: 50, prior: 20, delta: 30 },
    { name: '毛衣', objectKey: 'knit', current: 10, prior: 15, delta: -5 },
    { name: '半裙', objectKey: 'skirt', current: null, prior: 7, delta: null, reason: '单期记录' },
  ].map(row => ({ ...row, dimension: '商品', comparable: !row.reason }));
  const detail = (comparable, follow = true) => renderToStaticMarkup(React.createElement(Brief, {
    focus: refund.key, onFollow: follow ? (...args) => { located = args; } : undefined,
    report: { ...tracked, platform: true, rowCounts: { sales: 14 },
      followup: { suggestions: [{ kind: refund.key, objectKey: 'coat' }, { kind: order.key, objectKey: 'knit' }], active: [] },
      decision: { issues: [], cards: [{ ...refund, value: 73, previous: 52, comparable, adverse: comparable,
        delta: comparable ? 21 : null, items: rows, breakdown }] } },
  }));
  const explanation = detail(true);
  for (const clue of ['已列同向变化', '+30', '已列抵消', '-5', '其余可比', '+3', '待核差额', '-7',
    '单期记录', '先核对商品「外套」', '申请日', '不能证明因果关系']) assert.ok(explanation.includes(clue), clue);
  assert.equal(links.length, 1);
  const diverging = subject => renderToStaticMarkup(React.createElement(Brief, {
    focus: subject.key, report: { ...tracked, platform: true, rowCounts: { orders: 190, sales: 10 },
      decision: { issues: [], cards: [{ ...subject, items: rows }] } },
  }));
  assert.match(diverging(moreOrders), /先核对商品「毛衣」/);
  assert.match(diverging(fewerRefunds), /先核对商品「外套」/);
  links[0]();
  assert.deepEqual(located, ['coat', 'refundAmount']);
  assert.doesNotMatch(detail(false, false), /已列同向变化|已列抵消|优先检查|先核对商品|\+30/);
  assert.equal(links.length, 1);
}
{
  const operation = { operationKey: 'read-key', userWorkspaceKey: 'shop-a', workspaceKey: 'daily', status: 'succeeded' };
  const report = { bindings: { orders: 'order-source' }, decision: { evidence: { version: 'from-report' } }, operation };
  const target = { action: 'records', period: 'current', path: [null, { key: 'id', name: 'private-name' }], page: 1 };
  const options = { operationKey: 'read-key', requestScope: operation, signal: new AbortController().signal };
  const page = { page: 1, pageSize: 20, rows: [], action: 'records', metric: 'orderLines', operation };
  let result = page;
  const api = loadImportModel('reviewEvidenceApi.ts', {
    './apiClient': { postJson: async (url, payload, config) => {
      assert.equal(url, '/api/apparel-metrics');
      assert.equal(config, options);
      assert.deepEqual(payload.path, [null, 'id']);
      assert.equal(payload.evidence, report.decision.evidence);
      assert.equal(payload.bindings, report.bindings);
      return result;
    } },
  });
  const run = () => api.fetchReviewEvidence(report, 'orderLines', target, options);
  assert.equal(await run(), page);
  for (const mismatch of [{ page: 2 }, { metric: 'refundAmount' }, { action: 'trend' },
    ...[{ workspaceKey: 'other' }, { userWorkspaceKey: 'other' }, { operationKey: 'other' }, { status: 'canceled' }]
      .map(change => ({ operation: { ...operation, ...change } }))]) {
    result = { ...page, ...mismatch };
    await assert.rejects(run, /回执与当前复盘不一致/);
  }
}
const checked = reviewFigures(tracked);
assert.match(checked.summary, /目标 100.25 CNY，实际 0，达成 0%，还差 100.25/);
assert.match(checked.summary, /净销售额预警.*下降 100%.*12.5%/);
assert.match(checked.summary, /1 家预警，1 家可比，1 家不可比/);
assert.match(checked.summary, /销售量变化 -3，退货量变化 \+2/);
const evidence = reviewCsv(tracked, []).rows;
assert.ok(evidence.every(r => r.计算任务 === 'both-periods'));
assert.equal(evidence.find(r => r.指标 === '达成率').数值, 0);
assert.equal(evidence.find(r => r.指标 === '实际减目标').数值, -100.25);
assert.equal(evidence.find(r => r.分组 === '店铺预警' && r.指标 === '净销量减少').数值, 5);
assert.equal(evidence.find(r => r.指标 === '退货量变化').数值, 2);
const unavailable = reviewFigures({ ...tracked, tracking: {
  targets: [{ ...tracking.targets[0], actual: null, difference: null, attainment: null, met: null }],
  salesAlert: { ...hit, previous: 0, dropPct: null, triggered: null },
  shopAlerts: { ...tracking.shopAlerts, items: [], comparable: 0 },
} });
assert.match(unavailable.summary, /缺数，暂不判断/);
assert.match(unavailable.summary, /前期净销售额不为正/);
assert.match(unavailable.summary, /暂无可比店铺/);
assert.doesNotMatch(unavailable.summary, /未触发|还差|达成 0%/);
assert.equal(daily.tracking, undefined);

const { shanghaiDay, rollingRange, resolveRollingFilters, createRollingFilter, supportsDayRange } = loadModel('dashboardRollingDates.ts');
const midnight = Date.parse('2024-02-29T16:00:00Z');
assert.deepEqual(rollingRange(1, shanghaiDay(midnight - 1)), ['2024-02-28', '2024-02-28']);
assert.deepEqual(rollingRange(1, shanghaiDay(midnight)), ['2024-02-29', '2024-02-29']);
assert.deepEqual(rollingRange(7, shanghaiDay(Date.parse('2026-01-03T01:00:00Z'))), ['2025-12-27', '2026-01-02']);
assert.equal(supportsDayRange(['2024/02/29', '2024-02-28 00:01:00']), true);
for (const sample of [[], ['2023-02-29'], ['2025-06'], ['2026-04-29', '42']]) assert.equal(supportsDayRange(sample), false);
const rolling = createRollingFilter('orders', 'modified', 30);
const fixed = { ...rolling, rollingDays: undefined };
const stored = JSON.stringify(rolling);
const applied = resolveRollingFilters([rolling, fixed], shanghaiDay(midnight));
assert.deepEqual(JSON.parse(applied[0].value), ['2024-01-31', '2024-02-29']);
assert.equal(applied[1], fixed);
assert.equal(JSON.stringify(rolling), stored, 'calendar updates must not mutate saved filters');
assert.match(readSource('App.tsx'), /const resolvedFilters = useRollingFilters\(filters\)/);
assert.equal(readSource('App.tsx').match(/filters=\{resolvedFilters\}/g)?.length, 2);
assert.match(readSource('DailyReview.tsx'), /loaded\.plan && !loaded\.invalidReason/);

const checks = [
  ['Workflow entry loads on demand', readSource('appLazyModules.tsx').includes("import('./WorkflowWorkspace')")
    && readSource('AppNavigationRail.tsx').includes('onIntent={preloadWorkflowWorkspace}')],
  ['App renders the extracted workflow workspace', app.includes('<LazyWorkflowWorkspace')],
  ['App no longer defines the workflow workspace inline', !app.includes('function WorkflowWorkspace(')],
  ['App imports shared workspace navigation contract', app.includes("from './workspaceNavigation';")
    && app.includes('type Area')
    && app.includes('type PanelKind')
    && app.includes('PANEL_TITLES')
    && app.includes('VIEWER_BLOCKED_PANELS')],
  ['App no longer owns the Area type', !app.includes("type Area = 'workflow'")],
  ['App no longer owns the PanelKind type', !app.includes("type PanelKind = 'filter'")],
  ['Workflow workspace stays exported', workspace.includes('export function WorkflowWorkspace(')],
  ['Workflow workspace retains import follow-up actions', workspace.includes('onAskImportFollowUp(latestFollowUpTarget)')],
  ['Workflow workspace retains relationship navigation', workspace.includes("onNavigate('connectors')")],
  ['Workflow excludes legacy talent lookups from calculated-field progress', workspace.includes('manageableCalculatedFields(payload.config.calculatedFields).filter((item) => item.enabled !== false).length')],
  ['Navigation module exports Area', navigation.includes('export type Area =')],
  ['Navigation module exports PanelKind', navigation.includes('export type PanelKind =')],
];

const findings = checks.filter(([, passed]) => !passed).map(([message]) => message);
const result = {
  ok: findings.length === 0,
  checked: [
    'frontend/src/App.tsx',
    'frontend/src/WorkflowWorkspace.tsx',
    'frontend/src/DailyWorkbench.tsx',
    'frontend/src/reviewReadiness.ts',
    'frontend/src/ApparelReport.tsx',
    'frontend/src/apparelModel.ts',
    'frontend/src/apparelResults.ts',
    'frontend/src/DailyReview.tsx',
    'frontend/src/ReviewFollowup.tsx',
    'frontend/src/reviewFollowupApi.ts',
    'frontend/src/ReviewQuestions.tsx',
    'frontend/src/DecisionBrief.tsx',
    'frontend/src/reviewPriorities.ts',
    'frontend/src/reviewEvidenceApi.ts',
    'frontend/src/reviewShops.ts',
    'frontend/src/apparelReview.ts',
    'frontend/src/reviewTracking.ts',
    'frontend/src/dashboardRollingDates.ts',
    'frontend/src/workspaceNavigation.ts',
  ],
  findings,
};

console.log(JSON.stringify(result, null, 2));
if (!result.ok) process.exit(1);
