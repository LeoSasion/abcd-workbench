import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { deepStrictEqual } from 'node:assert';
import { pathToFileURL } from 'node:url';

import { assert } from './lib/regression_assertions.mjs';

const root = path.resolve(import.meta.dirname, '..');
const require = createRequire(path.join(root, 'frontend', 'package.json'));
const ts = require('typescript');
const registry = JSON.parse(fs.readFileSync(path.join(root, 'config', 'chart_capabilities.json'), 'utf8'));
const model = fs.readFileSync(path.join(root, 'frontend', 'src', 'dashboardWidgetModel.ts'), 'utf8');
const presentation = fs.readFileSync(path.join(root, 'frontend', 'src', 'dashboardWidgetPresentation.tsx'), 'utf8');
const renderer = fs.readFileSync(path.join(root, 'frontend', 'src', 'charting.tsx'), 'utf8');
const card = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardWidgetCard.tsx'), 'utf8');
const relationshipCard = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardRelationshipWidgetCard.tsx'), 'utf8');
const properties = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardWidgetPropertiesPanel.tsx'), 'utf8');
const display = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardWidgetDisplaySections.tsx'), 'utf8');
const executor = fs.readFileSync(path.join(root, 'frontend', 'src', 'agentDashboardActionExecutor.ts'), 'utf8');
const agentMetadata = fs.readFileSync(path.join(root, 'frontend', 'src', 'agentAnalysisMetadata.ts'), 'utf8');
const dashboardModel = fs.readFileSync(path.join(root, 'frontend', 'src', 'dashboardModel.ts'), 'utf8');
const dashboardSave = fs.readFileSync(path.join(root, 'dashboard_save.py'), 'utf8');
const pivotCard = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardPivotWidgetCard.tsx'), 'utf8');
const pivotModel = fs.readFileSync(path.join(root, 'frontend', 'src', 'pivotModel.ts'), 'utf8');
const inspector = fs.readFileSync(path.join(root, 'frontend', 'src', 'DashboardInspectorPanel.tsx'), 'utf8');

// Exercise actual option builders without mounting a browser or canvas runtime.
export function loadChartOption(source = renderer) {
  return loadFrontendModule('./charting', source).buildChartOption;
}
function loadFrontendModule(entry, source = renderer, nativeChartImports = new Map()) {
  const cache = new Map();
  const loading = [];
  function load(request) {
    if (nativeChartImports.has(request)) return nativeChartImports.get(request);
    if (request === 'echarts/core') return { use() {} };
    if (request.startsWith('echarts/')) return { install() {} };
    if (!request.startsWith('.')) return require(request);
    assert(!loading.includes(request), `Chart runtime dependency cycle: ${[...loading, request].join(' -> ')}`);
    if (cache.has(request)) return cache.get(request).exports;
    const loaded = { exports: {} };
    cache.set(request, loaded);
    const text = request === './charting' ? source
      : fs.readFileSync(path.join(root, 'frontend', 'src', `${request}.ts`), 'utf8');
    const output = ts.transpileModule(text, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    }).outputText;
    loading.push(request);
    new Function('require', 'module', 'exports', output)(load, loaded, loaded.exports);
    loading.pop();
    return loaded.exports;
  }
  return load(entry);
}

async function assertNativeChartRegistration() {
  const advancedSource = fs.readFileSync(path.join(root, 'frontend/src/echartsAdvanced.ts'), 'utf8');
  const imports = [renderer, advancedSource].flatMap((source) => {
    const ast = ts.createSourceFile('registration.tsx', source, ts.ScriptTarget.Latest);
    return ast.statements.filter(ts.isImportDeclaration).map((item) => item.moduleSpecifier.text)
      .filter((name) => name.startsWith('echarts/'));
  });
  const importNative = (name) => import(pathToFileURL(require.resolve(name)).href);
  const nativeChartImports = new Map(await Promise.all([...new Set(imports)].map(async (name) => (
    [name, await importNative(name)]
  ))));
  const { default: ComponentModel } = await importNative('echarts/lib/model/Component.js');
  loadFrontendModule('./charting', renderer, nativeChartImports);
  assert(ComponentModel.getClass('axisPointer'), 'The initial chart runtime must provide the axis pointer.');
  const advancedTypes = ['heatmap', 'scatter', 'treemap'];
  assert(advancedTypes.every((type) => !ComponentModel.getClass('series', type)), 'The initial chart runtime must leave advanced types unloaded.');
  loadFrontendModule('./echartsAdvanced', renderer, nativeChartImports);
  assert(advancedTypes.every((type) => ComponentModel.getClass('series', type)), 'Evaluating the lazy module must register advanced chart types.');
}

await assertNativeChartRegistration();

const { aggregateRows, calculateMetricValue, toNumber, buildStarterWidgets, applyDashboardFilters, restoreDashboardState, getWidgetFilterEditor, getDashboardWidgetSourceSummary } = loadFrontendModule('./dashboardModel');
const { getWidgetTypeLabel } = loadFrontendModule('./chartCapabilities');
deepStrictEqual(['bar', 'slicer', 'pivot', 'future-chart', 'constructor'].map(getWidgetTypeLabel),
  ['柱状图', '交互筛选器', '透视表', 'future-chart', 'constructor']);
const OriginalNumberFormat = Intl.NumberFormat;
let formatConstructions = 0;
try {
  Intl.NumberFormat = class extends OriginalNumberFormat {
    constructor(...args) { super(...args); formatConstructions++; }
  };
  const { formatPlainNumber, formatWidgetValue } = loadFrontendModule('./dashboardModel');
  const widget = { measure: 'amount', aggregation: 'sum', decimalPlaces: 2 };
  deepStrictEqual(formatWidgetValue(-1234.5, { ...widget, valueFormat: 'currency' }), '¥-1,234.50');
  deepStrictEqual(formatWidgetValue(0.125, { ...widget, valueFormat: 'percent' }), '12.50%');
  deepStrictEqual(formatWidgetValue(1.2e8, { ...widget, valueFormat: 'compact' }), '1.20亿');
  for (let index = 0; index < 100; index++) formatWidgetValue(index, widget);
  deepStrictEqual(formatConstructions, 1, 'widget formats with the same precision reuse one number formatter');
  const cacheModel = loadFrontendModule('./dashboardModel');
  formatConstructions = 0;
  for (let digits = 0; digits < 8; digits++) cacheModel.formatPlainNumber(1.25, digits);
  cacheModel.formatPlainNumber(1.25, 0);
  deepStrictEqual(formatConstructions, 8);
  cacheModel.formatPlainNumber(1.25, 8);
  cacheModel.formatPlainNumber(1.25, 0);
  deepStrictEqual(formatConstructions, 10, 'the formatter cache must stay bounded');
  deepStrictEqual(formatPlainNumber(1.234, 2), '1.23', 'other consumers keep their own format configuration');
} finally { Intl.NumberFormat = OriginalNumberFormat; }
const { FILTER_OPERATOR_OPTIONS } = loadFrontendModule('./filterOperators');
const { normalizeAgentActionFilters } = loadFrontendModule('./agentActionModel');
const { normalizeWidgetFilters, retargetWidgetToTable, retargetWidgetToView } = loadFrontendModule('./dashboardWidgetModel');
const { getViewFilters } = loadFrontendModule('./viewModel');
const filterOptions = [
  ['contains', '包含'], ['equals', '等于'], ['in', '属于'], ['between', '介于'], ['notEquals', '不等于'],
  ['gt', '大于'], ['gte', '大于等于'], ['lt', '小于'], ['lte', '小于等于'], ['empty', '为空'], ['notEmpty', '不为空'],
];
deepStrictEqual(FILTER_OPERATOR_OPTIONS.map(({ value, label }) => [value, label]), filterOptions);
const knownOperators = filterOptions.map(([operator]) => operator);
const invalidOperators = ['equals ', 'NotEmpty', 'notempty', 'custom', 'constructor', ['equals'], null];
const operators = [...knownOperators, ...invalidOperators];
const savedFilterRules = operators.map((operator, index) => (
  { id: `filter-${index}`, field: `field-${index}`, operator, value: '  sample  ', enabled: index % 2 === 0 }
));
const filterFields = savedFilterRules.map(({ field }) => field);
const dashboardFallback = [...knownOperators, ...invalidOperators.map(() => 'contains')];
const agentFallback = [...knownOperators, ...invalidOperators.map(() => 'equals')];
const dashboardPayload = { config: { navigation: [], dashboardModules: [], dashboardState: { filters: savedFilterRules } } };
const readFilterRule = ({ id, field, operator, value, enabled }) => ({ id, field, operator, value, enabled });
const expectedRules = (normalizedOperators) => savedFilterRules.map((rule, index) => ({ ...rule, operator: normalizedOperators[index] }));
deepStrictEqual(restoreDashboardState(dashboardPayload).filters.map(readFilterRule), expectedRules(dashboardFallback));
deepStrictEqual(normalizeWidgetFilters(savedFilterRules, filterFields), expectedRules(dashboardFallback));
deepStrictEqual(getViewFilters({ config: { filters: savedFilterRules } }, filterFields), expectedRules(dashboardFallback));
deepStrictEqual(normalizeAgentActionFilters(savedFilterRules, filterFields), expectedRules(agentFallback));
const filterRules = ['状态', '净额', '预计利润', '已禁用字段', '已删除字段'].map((field, index) => ({
  id: 'saved-' + index, field, operator: 'gte', value: '15', enabled: index !== 2,
}));
const savedFilterPayload = {
  tableColumns: { orders: ['状态'], empty: [] },
  tableData: {},
  calculatedFields: { orders: ['净额'], empty: ['正在加载的字段'] },
  config: {
    navigation: [],
    tableViews: [{ viewKey: 'saved-orders', tableKey: 'orders' }],
    calculatedFields: [
      { name: '预计利润', tableKey: 'orders', enabled: true },
      { name: '已禁用字段', tableKey: 'orders', enabled: false },
    ],
    dashboardModules: [
      ['plain', 'bar', 'orders', {}],
      ['view', 'bar', 'orders', { viewKey: 'saved-orders' }],
      ['pivot', 'pivot', 'orders', { viewKey: 'saved-orders' }],
      ['relation', 'bar', 'orders', { dataMode: 'relationship' }],
      ['empty-schema', 'bar', 'empty', {}],
    ].map(([moduleKey, chartType, sourceKey, config], sort) => ({
      moduleKey, chartType, sourceKey, dashboardKey: 'example', title: moduleKey, sort,
      config: { schemaVersion: 1, ...config, filters: filterRules },
    })),
  },
};
const { getMetricColumns } = loadFrontendModule('./tableFieldModel');
const savedFilterWidgets = restoreDashboardState(savedFilterPayload, 'example').widgets;
for (const widget of savedFilterWidgets.slice(0, 3)) {
  const permitted = filterRules.slice(0, 3);
  const columns = getMetricColumns(savedFilterPayload, widget.tableKey);
  const editor = getWidgetFilterEditor(widget, columns, columns);
  deepStrictEqual(editor.filters.map(readFilterRule), filterRules, widget.id + ' keeps invalid bindings visible for repair');
  deepStrictEqual(editor.missing, ['已禁用字段', '已删除字段']);
  deepStrictEqual(getDashboardWidgetSourceSummary(savedFilterPayload, widget).kind, 'invalid');
  const restored = normalizeWidgetFilters(widget.filters, columns);
  deepStrictEqual(restored, permitted, widget.id + ' restores all available physical and calculated filter fields');
  assert(getDashboardWidgetSourceSummary(savedFilterPayload, { ...widget, filters: restored }).kind !== 'invalid',
    widget.id + ' resolves after removing invalid filters');
}
deepStrictEqual(savedFilterWidgets[3].filters.map(readFilterRule), filterRules.slice(0, 1), 'relationship retains prior raw-field restoration');
deepStrictEqual(savedFilterWidgets[4].filters.map(readFilterRule), filterRules, 'empty historical schemas retain saved rules for later resolution');
const mixedFilterInputs = [
  null, 'ignored', {}, { field: ' excluded ' }, [],
  { field: ' alpha ', operator: 'Equals', value: false, enabled: false },
  { id: 0, field: 5, operator: 'gte', value: 0, enabled: 0 },
  { id: '', field: 'alpha', operator: 'in', value: ['A', 'B'], enabled: null },
];
const allowedFields = ['alpha', '5'];
const acceptedFilterRows = (id, fallback) => [
  { id, field: 'alpha', operator: fallback, value: 'false', enabled: false },
  { id: '0', field: '5', operator: 'gte', value: '0', enabled: true },
  { id: '', field: 'alpha', operator: 'in', value: '["A","B"]', enabled: true },
];
const mixedView = { config: { filters: mixedFilterInputs } };
deepStrictEqual(normalizeWidgetFilters(mixedFilterInputs, allowedFields), acceptedFilterRows('widget-filter-alpha', 'contains'));
deepStrictEqual(getViewFilters(mixedView, allowedFields), acceptedFilterRows('view-filter-alpha', 'contains'));
deepStrictEqual(normalizeWidgetFilters(mixedFilterInputs, []), []);
deepStrictEqual(getViewFilters(mixedView, []), []);
const repeatedConditions = [{ field: 'alpha', operator: 'in', value: ['a,b', 'c'] }, { field: 'alpha', operator: 'gt', value: 1 }];
for (const rules of [normalizeWidgetFilters(repeatedConditions, allowedFields), getViewFilters({ config: { filters: repeatedConditions } }, allowedFields)]) {
  deepStrictEqual(JSON.parse(rules[0].value), ['a,b', 'c'], 'preserve embedded commas in list entries');
  assert(rules[0].id !== rules[1].id, 'rules on the same field can be edited independently');
}
const originalNow = Date.now;
try {
  Date.now = () => 987;
  const normalizedAgentRows = acceptedFilterRows('agent-filter-987-3', 'equals');
  deepStrictEqual(normalizeAgentActionFilters(mixedFilterInputs, allowedFields), normalizedAgentRows);
  deepStrictEqual(normalizeAgentActionFilters(mixedFilterInputs), [
    { id: 'agent-filter-987-1', field: 'excluded', operator: 'equals', value: '', enabled: true },
    ...normalizedAgentRows,
  ]);
} finally {
  Date.now = originalNow;
}
const legacyFilters = Object.fromEntries(savedFilterRules.map((rule) => [rule.field, rule]));
deepStrictEqual(
  getViewFilters({ config: { filters: legacyFilters } }, filterFields),
  expectedRules(dashboardFallback).map((rule) => ({ ...rule, id: `view-filter-${rule.field}` })),
);
const filterRows = ['', null, ' ', 'a', 'aa', '2', '10', 'bad'].map((v, id) => ({ v, id }));
const filterCases = [
  ['empty', '', [0, 1, 2]], ['notEmpty', '', [3, 4, 5, 6, 7]], ['equals', ' a ', [3]], ['notEquals', 'a', [0, 1, 2, 4, 5, 6, 7]],
  ['contains', 'a', [3, 4, 7]], ['in', '["a","10","a"]', [3, 6]], ['in', 'a，10', [3, 6]],
  ['in', '[]', [0, 1, 2, 3, 4, 5, 6, 7]], ['between', '["", ""]', [0, 1, 2, 3, 4, 5, 6, 7]],
  ['between', '["2", "10"]', [5, 6]], ['gt', '2', [6]], ['gte', '2', [5, 6]], ['lt', '2', [0, 1, 2, 3, 4, 7]], ['lte', '2', [0, 1, 2, 3, 4, 5, 7]],
];
for (const [operator, value, ids] of filterCases) deepStrictEqual(applyDashboardFilters(filterRows, ['v'], [{ field: 'v', operator, value, enabled: true }]).map((row) => row.id), ids);
deepStrictEqual(applyDashboardFilters([{ v: '2026/01/01' }, { v: '2026/02/01' }, { v: 'bad' }], ['v'], [{ field: 'v', operator: 'between', value: '["2026-01-01","2026-01-31"]', enabled: true }]), [{ v: '2026/01/01' }]);
assert(applyDashboardFilters(filterRows, ['v'], [{ field: 'missing', enabled: true }]) === filterRows, 'unknown columns should not activate filters');
assert(applyDashboardFilters(filterRows, ['v'], [{ field: 'v', enabled: false }]) === filterRows, 'disabled filters should preserve input identity');
const changingFilter = { field: 'v', operator: 'in', value: '["a"]', enabled: true };
deepStrictEqual(applyDashboardFilters(filterRows, ['v'], [changingFilter]).map((row) => row.id), [3]);
changingFilter.value = '["aa"]';
deepStrictEqual(applyDashboardFilters(filterRows, ['v'], [changingFilter]).map((row) => row.id), [4]);
let filterDefinitionReads = 0, listParses = 0;
const originalJsonParse = JSON.parse;
try {
  JSON.parse = (...args) => { listParses++; return originalJsonParse(...args); };
  const manyFilterRows = Array.from({ length: 1000 }, (_, i) => ({ v: String(i % 4) }));
  const selectedRows = applyDashboardFilters(manyFilterRows, ['v'], [{ field: 'v', enabled: true, operator: 'in', get value() { filterDefinitionReads++; return '["1","3"]'; } }]);
  deepStrictEqual(selectedRows.length, 500);
  deepStrictEqual(filterDefinitionReads, 1, 'read a filter definition once per filtering operation');
  deepStrictEqual(listParses, 1, 'parse membership lists once, not once per row');
} finally { JSON.parse = originalJsonParse; }
const starters = buildStarterWidgets({ config: { navigation: [{ type: 'table', tableKey: 'sample', name: '示例' }] }, tableColumns: { sample: ['类别', '金额'] }, tableData: { sample: [{ 类别: '商品', 金额: 12 }] } });
deepStrictEqual(starters.map(({ id, type, aggregation, valueFormat, decimalPlaces }) => [id, type, aggregation, valueFormat, decimalPlaces]), [
  ['records', 'metric', 'count', 'plain', 0], ['primary-sum', 'metric', 'sum', 'auto', 2], ['bar-preview', 'bar', 'sum', 'auto', 2], ['detail-preview', 'table', undefined, 'auto', 2],
]);
assert(starters.every((widget) => widget.tableKey === 'sample' && widget.subtitle === '示例' && widget.showAxis && widget.crossFilter && widget.drillDown), 'starter widgets retain their source and interaction defaults');
deepStrictEqual(buildStarterWidgets({ config: { navigation: [] } }), []);
const emptyPage = {
  config: { navigation: [{ type: 'table', tableKey: 'sample', name: '示例' }],
    dashboards: [{ key: 'default', canvasWidthMode: 'center' }], dashboardModules: [] },
  tableColumns: { sample: ['类别', '金额'] }, tableData: { sample: [{ 类别: '商品', 金额: 12 }] },
};
deepStrictEqual(restoreDashboardState(emptyPage, 'default').widgets.length, starters.length);
deepStrictEqual(restoreDashboardState(emptyPage, 'default', false), {
  widgets: [], layout: [], filters: [], canvasWidthMode: 'center',
});
const missingPage = { ...emptyPage, config: { ...emptyPage.config, dashboards: [] } };
deepStrictEqual(restoreDashboardState(missingPage, 'default').widgets, []);
for (const [input, expected] of [[null, 0], [undefined, 0], ['', 0], [' \t\n', 0], [' 1,234.5 ', 1234.5], ['-0', -0], [-0, -0], [Infinity, 0], [NaN, 0], ['bad', 0], ['1e3', 1000], [false, 0], [[1, 2], 12]]) deepStrictEqual(toNumber(input), expected);
const aggregationRows = [{ g: 'a', v: -4 }, { g: 'a', v: 2 }, { g: 'a', v: '' }, { g: 'b', v: '1,000' }, { g: 'b', v: null }, { g: 'b', v: 'bad' }];
const expectedAggregations = {
  count: [3, 3, 6], 'count-distinct': [2, 2, 4], sum: [-2, 1000, 998],
  avg: [-2 / 3, 1000 / 3, 998 / 6], min: [-4, 0, -4], max: [2, 1000, 1000],
};
for (const [aggregation, [a, b, total]] of Object.entries(expectedAggregations)) {
  deepStrictEqual(aggregateRows(aggregationRows, 'g', 'v', aggregation, { sortBy: 'dimension', sortDirection: 'asc' }), [{ name: 'a', value: a }, { name: 'b', value: b }]);
  deepStrictEqual(calculateMetricValue(aggregationRows, { aggregation, measure: 'v' }), total);
  deepStrictEqual(calculateMetricValue([], { aggregation, measure: 'v' }), 0);
  deepStrictEqual(aggregateRows([], 'g', 'v', aggregation), []);
}
deepStrictEqual(aggregateRows([{ g: null }, { g: '' }, { g: 'b' }], 'g', undefined, 'count-distinct'), [{ name: '未填写', value: 0 }, { name: 'b', value: 0 }]);
deepStrictEqual(aggregateRows([{ g: 'a' }, { g: 'a' }], 'g', undefined, 'sum'), [{ name: 'a', value: 2 }]);
deepStrictEqual(aggregateRows([{ g: '2026-02-03', v: 2 }, { g: '2026-01-10', v: 4 }, { g: '2026-01-01', v: 3 }], 'g', 'v', 'sum', { timeGrain: 'month', sortDirection: 'asc', topN: 1 }), [{ name: '2026-01', value: 7 }]);
deepStrictEqual(calculateMetricValue(new Array(10), { aggregation: 'min', measure: 'v' }), 0);
const sparseValues = new Array(10); sparseValues[3] = { v: 6 };
deepStrictEqual(calculateMetricValue(sparseValues, { aggregation: 'avg', measure: 'v' }), 6);
for (const aggregation of ['min', 'max']) {
  const manyRows = Array.from({ length: 300000 }, (_, i) => ({ v: i - 150000 }));
  deepStrictEqual(calculateMetricValue(manyRows, { aggregation, measure: 'v' }), aggregation === 'min' ? -150000 : 149999);
}
let aggregationValueReads = 0;
const countedRows = Array.from({ length: 1000 }, () => ({ g: 'a', get v() { aggregationValueReads++; return 5; } }));
deepStrictEqual(aggregateRows(countedRows, 'g', 'v', 'count'), [{ name: 'a', value: 1000 }]);
deepStrictEqual(aggregationValueReads, 0, 'count must not inspect metric values');
deepStrictEqual(aggregateRows(countedRows, 'g', 'v', 'sum'), [{ name: 'a', value: 5000 }]);
deepStrictEqual(aggregationValueReads, 1000, 'sum should read each value once and skip distinct collection');

const buildChartOption = loadChartOption();
const sampleRows = [
  { name: 'B', series: 'east', parent: 'P2', value: 3 },
  { name: 'A', series: 'west', parent: 'P1', value: -2, x: 0, y: 0, filterName: 'chosen' },
  { name: 'B', series: 'east', parent: 'P2', value: 5 },
  { name: 'C', series: '', value: 7 },
];
const optionFor = (type, rows = sampleRows) => buildChartOption({ type }, rows, 'fallback');
const stacked = optionFor('stacked-bar');
deepStrictEqual(stacked.xAxis.data, ['B', 'A', 'C']);
deepStrictEqual(stacked.series.map((item) => [item.name, item.data.map((point) => point.value)]),
  [['east', [5, '-', '-']], ['west', ['-', -2, '-']], ['fallback', ['-', '-', 7]]]);
const sparseStack = optionFor('stacked-bar', [{ name: 'A', series: 'east', value: 0 }, { name: 'B', series: 'west', value: 4 }]);
deepStrictEqual(sparseStack.series[0].data.map(point => point.value), [0, '-']);
deepStrictEqual(sparseStack.tooltip.valueFormatter('-'), '—');
const { chartNavigation } = loadFrontendModule('./charting', renderer + '\nexport { chartNavigation };');
deepStrictEqual(chartNavigation(sparseStack), { points: [
  { name: 'A', secondary: 'east', seriesIndex: 0, dataIndex: 0 },
  { name: 'B', secondary: 'west', seriesIndex: 1, dataIndex: 1 },
] });
const cells = optionFor('heatmap', [
  { name: 'A', series: 'east', value: 7 }, { name: 'A', series: 'west', value: 20 }, { name: 'B', series: 'east', value: 4 },
]);
deepStrictEqual(chartNavigation(cells).points[1], { name: 'A', secondary: 'west', seriesIndex: 0, dataIndex: 1 });
deepStrictEqual(chartNavigation(cells).axis, undefined, 'a pixel fallback cannot identify the secondary dimension');
deepStrictEqual(chartNavigation(optionFor('bar')).axis, 0);
deepStrictEqual(chartNavigation(buildChartOption({ type: 'bar', barOrientation: 'horizontal' }, sampleRows, 'amount')).axis, 1);
const scatter = optionFor('scatter');
deepStrictEqual(scatter.series.map((item) => [item.name, item.data.map((point) => point.value)]),
  [['east', [[0, 3], [0, 5]]], ['west', [[0, 0]]], ['fallback', [[0, 7]]]]);
assert(scatter.series[1].data[0].filterName === 'chosen', 'scatter must retain explicit filter values');
const heatmap = optionFor('heatmap');
deepStrictEqual(heatmap.series[0].data.map((point) => point.value), [[0, 0, 3], [1, 1, -2], [0, 0, 5], [2, 2, 7]]);
deepStrictEqual([heatmap.visualMap.min, heatmap.visualMap.max], [-2, 7]);
// Render the actual options. ECharts requires axes and a heatmap visualMap even when hidden.
const echarts = createRequire(path.join(root, 'frontend', 'package.json'))('echarts');
for (const type of ['bar', 'line', 'stacked-bar', 'heatmap', 'scatter', 'histogram', 'waterfall']) {
  for (const barOrientation of ['bar', 'stacked-bar'].includes(type) ? ['vertical', 'horizontal'] : ['vertical']) {
    const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width: 600, height: 300 });
    try {
      for (const [showAxis, showLegend] of [[false, true], [true, false], [false, false]]) {
        const option = buildChartOption({ type, barOrientation, showAxis, showLegend }, sampleRows, 'amount');
        deepStrictEqual([option.xAxis.show, option.yAxis.show], [showAxis, showAxis]);
        if (type === 'heatmap') deepStrictEqual(option.visualMap.show, showLegend);
        chart.setOption(option, true);
        assert(chart.renderToSVGString().includes('<path'), `${type} must still render when decorations are hidden`);
      }
    } finally {
      chart.dispose();
    }
  }
}
const treemap = optionFor('treemap');
deepStrictEqual(stacked.series[0].data[0].secondary, 'east');
deepStrictEqual(heatmap.series[0].data[0].secondary, 'east');
deepStrictEqual(treemap.series[0].data[0].children[0].secondary, 'B');
deepStrictEqual(treemap.series[0].data.map((item) => [item.name, item.children.map((child) => child.value)]),
  [['P2', [3, 5]], ['P1', [0]]]);
assert(treemap.series[0].data[1].children[0].filterName === 'chosen', 'treemap must retain explicit filters');
const flatTree = optionFor('treemap', [{ name: 'A', value: -1 }, { name: 'B', value: 2 }]);
deepStrictEqual(flatTree.series[0].data.map((item) => item.value), [0, 2]);
assert(!flatTree.series[0].breadcrumb.show, 'flat treemaps have no parent breadcrumb');
for (const type of ['stacked-bar', 'scatter', 'heatmap', 'treemap']) {
  const empty = optionFor(type, []);
  assert(empty.series.every((item) => item.data.length === 0), `${type} must handle empty results`);
}
const largeHeatmap = optionFor('heatmap', Array.from({ length: 150000 }, (_, index) => (
  { name: `category-${index}`, value: index - 1 }
)));
deepStrictEqual(largeHeatmap.series[0].data.at(-1).value, [149999, 0, 149998]);
deepStrictEqual([largeHeatmap.visualMap.min, largeHeatmap.visualMap.max], [-1, 149998]);

const registered = registry.capabilities.map((item) => item.type);
const added = ['stacked-bar', 'scatter', 'heatmap', 'waterfall', 'treemap', 'histogram'];
const { WIDGET_NAME, getRegisteredWidgetTypes } = loadFrontendModule('./chartCapabilities');
deepStrictEqual(getRegisteredWidgetTypes({ chartCapabilities: registry }), registered);
deepStrictEqual(
  getRegisteredWidgetTypes({ chartCapabilities: { capabilities: [{ type: 'unknown' }, { type: 'line' }, { type: 'metric' }] } }),
  ['line', 'metric'],
);
deepStrictEqual(getRegisteredWidgetTypes({}), Object.keys(WIDGET_NAME));
deepStrictEqual(
  getRegisteredWidgetTypes({ chartCapabilities: { capabilities: [{ type: 'unknown' }] } }),
  Object.keys(WIDGET_NAME),
);

for (const type of registered) {
  const propertyPattern = type.includes('-') ? `'${type}'` : new RegExp(`\\b${type}\\s*:`);
  assert(Boolean(WIDGET_NAME[type]), `WIDGET_NAME is missing registered type ${type}`);
  assert(
    typeof propertyPattern === 'string' ? presentation.includes(propertyPattern) : propertyPattern.test(presentation),
    `WIDGET_ICON is missing registered type ${type}`,
  );
}

for (const type of added) {
  assert(renderer.includes(`widget.type === '${type}'`), `chart renderer is missing ${type}`);
}
assert(
  renderer.includes('const runtimeReady = !needsAdvancedRuntime || advancedRuntimeReady')
    && renderer.includes('if (!runtimeReady || !ref.current) return;')
    && renderer.includes("void import('./echartsAdvanced')")
    && renderer.includes('}, [runtimeReady]);'),
  'advanced chart modules must register before the ECharts instance is initialized',
);
assert(
  renderer.includes('const needsAdvancedRuntime = useMemo(() => optionNeedsAdvancedCharts(option), [option]);')
    && renderer.includes('chartRef.current?.setOption(option, true);')
    && renderer.includes('}, [option, runtimeReady]);')
    && !renderer.includes('chartOptionSignature')
    && renderer.includes('window.requestAnimationFrame(() => chart.resize())')
    && renderer.includes("if (observer) observer.observe(ref.current);")
    && renderer.includes("else window.addEventListener('resize', resize);"),
  'chart updates must follow the memoized option reference without losing formatter closure changes, and resize work must be coalesced without duplicate observers',
);
assert(
  card.includes('const chartRows = useMemo<ChartDatum[]>')
    && card.includes('const handleChartPointClick = useCallback')
    && relationshipCard.includes('const chartRows = useMemo(')
    && relationshipCard.includes('const option = useMemo('),
  'dashboard chart rows, options, and interactive callbacks must stay memoized',
);
assert(
  renderer.includes('const emitCategoryAtChartPixel = useCallback')
    && renderer.includes('chart.convertFromPixel({ gridIndex: 0 }, point)')
    && renderer.includes('chart.getWidth() / physicalRect.width')
    && renderer.includes('chart.getHeight() / physicalRect.height')
    && renderer.includes('emitCategoryAtChartPixel([offsetX, offsetY])')
    && !renderer.includes("from './viewportFloor'"),
  'chart pointer paths must normalize complete rendered transforms and share ECharts pixel conversion',
);
assert(
  renderer.includes('}, [runtimeReady, axis, emitCategoryAtChartPixel, emitPointClick, onPointClick]);'),
  'chart double-click handlers must re-register when interactivity becomes available after mount',
);

assert(card.includes("widget.type === 'histogram'") && card.includes('histogram:'), 'dashboard card must request server-side histogram bins');
assert(card.includes("widget.type === 'scatter'") && card.includes('measures:'), 'dashboard card must request multi-measure scatter aggregation');
assert(card.includes("widget.type === 'stacked-bar' || widget.type === 'heatmap'"), 'dashboard card must map two-dimensional chart rows');
assert(properties.includes('X / Y 指标'), 'widget properties must expose scatter X/Y roles');
assert(properties.includes('分箱数量'), 'widget properties must expose histogram bins');
assert(properties.includes('系列维度'), 'widget properties must expose a second dimension role');
assert(display.includes('getRegisteredWidgetTypes(payload)'), 'widget type palette must be registry-driven');
assert(display.includes("capabilityBoolean(getChartCapability(payload, type), 'supportsRelationship'"), 'relationship chart palette must use registry constraints');
assert(
  !display.includes('COLOR_PALETTE_OPTIONS')
    && !display.includes('<span>配色</span>')
    && !display.includes('selectedWidget.colorPalette'),
  'widget properties must not expose a component-level color palette',
);
assert(
  renderer.includes('const colors = getThemeChartPalette();')
    && renderer.includes("const primary = readCssToken('--bi-accent', '#0D7C68');")
    && renderer.includes("const surface = readCssToken('--bi-surface', '#FFFFFF');")
    && !renderer.includes('widget.colorPalette'),
  'chart series colors must follow the active theme instead of saved widget palette overrides',
);
const ranked = buildChartOption({ type: 'bar', barOrientation: 'horizontal', rankingMode: 'ranked' }, sampleRows.slice(0, 2), 'amount');
deepStrictEqual([ranked.yAxis.type, ranked.yAxis.inverse, ranked.yAxis.data], ['category', true, ['B', 'A']]);
deepStrictEqual(ranked.yAxis.data.map(ranked.yAxis.axisLabel.formatter), ['1. B', '2. A']);
assert(
  display.includes("const isRankedBar = selectedWidget.type === 'bar' && selectedWidget.rankingMode === 'ranked';")
    && /\{!isRankedBar && \([\s\S]*?<span>排序<\/span>[\s\S]*?\)\}/.test(display)
    && /\{!isRankedBar && sortTypes\.includes\(selectedWidget\.type\) && \([\s\S]*?<span>排序依据<\/span>[\s\S]*?\)\}/.test(display)
    && display.includes("sortBy: nextRankingMode === 'ranked' ? 'metric' : selectedWidget.sortBy")
    && display.includes("sortDirection: nextRankingMode === 'ranked' ? 'desc' : selectedWidget.sortDirection")
    && display.includes('排行榜固定按指标值从高到低排列，名次从上到下依次为 1、2、3…')
    && dashboardModel.includes('export function getEffectiveWidgetSortBy')
    && dashboardModel.includes("widget.type === 'bar' && widget.rankingMode === 'ranked'")
    && dashboardModel.includes("? 'metric'")
    && dashboardModel.includes("? 'desc'")
    && card.includes('getEffectiveWidgetSortBy(widget)')
    && card.includes('getEffectiveWidgetSortDirection(widget)')
    && relationshipCard.includes('sortBy: effectiveSortBy')
    && relationshipCard.includes('getEffectiveWidgetSortDirection(widget)')
    && relationshipCard.includes('sortDirection: effectiveSortDirection'),
  'ranked bars must hide sorting controls and enforce highest-value-first ranking across data modes',
);
assert(registered.includes('pivot'), 'chart capability registry must include the saved-view pivot type');
assert(registry.capabilities.find((item) => item.type === 'pivot')?.constraints?.savedViewOnly === true, 'pivot must be marked saved-view-only');
assert(pivotCard.includes('<PivotTable') && pivotCard.includes('usePivotTableData'), 'dashboard pivot must use the reusable server-backed matrix renderer');
assert(pivotModel.includes('buildPivotQueryBundle') && pivotModel.includes('grandTotal'), 'pivot model must keep total queries explicit');
assert(inspector.includes("filter((type) => type !== 'pivot')") && display.includes("type !== 'pivot'"), 'pivot must only be created from a saved pivot view');
assert(dashboardModel.includes("pivot: 'pivot'"), 'dashboard restore map is missing pivot');
assert(executor.includes("savedViewOnly !== true"), 'agent widget creation must exclude saved-view-only types');
assert(
  executor.includes('normalizeAgentChartMetadata')
    && ['secondaryDimension', 'secondaryMeasure', 'histogramBins'].every((field) => agentMetadata.includes(field)),
  'agent widget action path must preserve advanced chart roles',
);
for (const type of added) {
  assert(dashboardModel.includes(`${type.includes('-') ? `'${type}'` : type}: '${type}'`), `dashboard restore map is missing ${type}`);
}
assert(model.includes('retargetWidgetFieldRoles'), 'table/view retargeting must preserve advanced chart roles');
assert(properties.includes('updateWidget(retargetWidgetToView(payload, widget, view))'), 'Saved-view updates must use the widget source model');
const sourceModule = { type: 'table', tableKey: 'sales', name: 'Sales' };
const retargetPayload = {
  config: { calculatedFields: [{ tableKey: 'sales', name: 'computed', valueType: 'NUMBER' }] },
  tableColumns: { sales: ['order_date', 'store', 'amount'] },
  tableData: { sales: [{ order_date: '2026-01-01', store: 'A', amount: 5 }] },
  calculatedFields: { sales: ['computed', 'legacy'] },
};
const savedView = { viewKey: 'saved', name: 'Saved view', tableKey: 'sales', config: { columns: ['store', 'computed'] } };
const previousSource = {
  id: 'fixture-widget', type: 'line', title: 'Original', dimension: 'order_date',
  measure: 'computed', timeGrain: 'year', metricKey: 'old', metricName: 'Old formula',
  metricFormulaText: 'old-formula', metricFormulaName: 'Old name', metricFormulaDraftPrompt: 'Old prompt',
  filters: [{ field: 'computed', operator: 'gt', value: '5' }, { field: 'amount', value: '7' }],
};
const nextView = retargetWidgetToView(retargetPayload, previousSource, savedView);
deepStrictEqual(
  [nextView.dataMode, nextView.viewKey, nextView.tableKey, nextView.title, nextView.subtitle, nextView.dimension, nextView.measure, nextView.timeGrain],
  ['view', 'saved', 'sales', 'Original', 'Saved view', 'store', 'computed', 'year'],
);
deepStrictEqual(nextView.filters.map(({ field }) => field), ['computed']);
for (const key of ['metricKey', 'metricName', 'metricFormulaText', 'metricFormulaName', 'metricFormulaDraftPrompt']) {
  deepStrictEqual(nextView[key], undefined);
}
const { timeGrain, ...noPreviousGrain } = previousSource;
assert(!Object.hasOwn(retargetWidgetToView(retargetPayload, noPreviousGrain, savedView), 'timeGrain'), 'View retarget keeps absent time grain absent');
const nextTable = retargetWidgetToTable(retargetPayload, [sourceModule], noPreviousGrain, 'sales', { retitle: true });
deepStrictEqual(
  [nextTable.dataMode, nextTable.viewKey, nextTable.dimension, nextTable.measure, nextTable.timeGrain, nextTable.subtitle, nextTable.title],
  ['table', undefined, 'order_date', 'computed', 'month', 'Sales', 'order_date computed趋势'],
);
const detailWidget = { ...previousSource, type: 'table', tableColumnLimit: 13 };
deepStrictEqual(retargetWidgetToView(retargetPayload, detailWidget, { ...savedView, config: { columns: [] } }).tableColumnLimit, 1);
deepStrictEqual(retargetWidgetToTable(retargetPayload, [sourceModule], detailWidget, 'absent').tableColumnLimit, 13);
assert(dashboardModel.includes('capabilityWarning'), 'unknown saved chart types must produce a recoverable capability warning');
for (const field of ['secondaryDimension', 'secondaryMeasure', 'secondaryAggregation', 'histogramBins']) {
  assert(dashboardSave.includes(`"${field}"`), `dashboard save protocol must persist ${field}`);
}

console.log(JSON.stringify({
  ok: true,
  registeredTypes: registered,
  addedTypes: added,
}, null, 2));
