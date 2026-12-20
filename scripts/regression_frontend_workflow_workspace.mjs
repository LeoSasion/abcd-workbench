import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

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
function loadImportModel(file, dependencies = {}) {
  const source = fs.readFileSync(path.join(projectRoot, 'frontend/src', file), 'utf8');
  const module = { exports: {} };
  new Function('require', 'module', 'exports', compile(source))((name) => {
    assert.ok(name in dependencies, name);
    return dependencies[name];
  }, module, module.exports);
  return module.exports;
}
const workspaceNavigation = loadImportModel('workspaceNavigation.ts');
const importModel = loadImportModel('importJobModel.ts', {
  './importOptions': loadImportModel('importOptions.ts'),
  './importJobStatus': loadImportModel('importJobStatus.ts'),
  './importApi': {},
  './abortableDelay': {},
});
const importStatuses = ['staging', 'planning', 'committing', 'running', 'preview-ready', 'preview-stale',
  'failed', 'canceled', 'success', 'succeeded', 'outcome-unknown', 'unrecognized'];
assert.deepEqual(importStatuses.filter((status) => importModel.jobHasFailureStatus({ status })), ['preview-stale', 'failed']);
let graphBuilds = 0;
let displayedRecommendationCount;
const actionHandlers = new Map();
const workflowModule = { exports: {} };
const workflowRequire = (name) => {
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
  if (name === './WorkspaceContextStrip') return { WorkspaceContextStrip: ({ summary }) => { displayedRecommendationCount = summary.find((item) => item.label === '关联建议').value; return null; } };
  return require(name);
};
new Function('require', 'module', 'exports', compile(workspace))(workflowRequire, workflowModule, workflowModule.exports);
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
    channelSellThrough: { shared: { shopName: '同店', netSalesQty: 0 }, added: { shopName: '新增', netSalesQty: 500 } },
  }, '期末需核对'),
  previous: period('2026-06-29', {
    netSalesAmount: 90, grossSalesAmount: 100, refundAmount: 10, dynamicSalesRate: 0.5,
    channelSellThrough: { shared: { shopName: '旧名', netSalesQty: 5 } },
  }, '期初需核对'),
  review: { hasActivity: true, previousHasActivity: true, asOf: '2026-06-30', latestSnapshot: '2026-06-30', lagDays: 0 },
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
    'frontend/src/ApparelReport.tsx',
    'frontend/src/apparelModel.ts',
    'frontend/src/apparelResults.ts',
    'frontend/src/DailyReview.tsx',
    'frontend/src/apparelReview.ts',
    'frontend/src/reviewTracking.ts',
    'frontend/src/dashboardRollingDates.ts',
    'frontend/src/workspaceNavigation.ts',
  ],
  findings,
};

console.log(JSON.stringify(result, null, 2));
if (!result.ok) process.exit(1);
