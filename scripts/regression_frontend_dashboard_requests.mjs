import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternForbidder, createPatternRequirement } from './lib/regression_assertions.mjs';
import { APP_STYLE_FILES } from './lib/frontend_styles.mjs';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const metadataActionsPath = path.join(projectRoot, 'frontend/src/useMetadataActions.ts');
const filterPanelPath = path.join(projectRoot, 'frontend/src/DashboardFilterPanel.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const dashboardApiPath = path.join(projectRoot, 'frontend/src/dashboardApi.ts');
const dashboardEditorPath = path.join(projectRoot, 'frontend/src/DashboardEditor.tsx');
const dashboardDialogsPath = path.join(projectRoot, 'frontend/src/DashboardDialogs.tsx');
const dashboardInspectorPath = path.join(projectRoot, 'frontend/src/DashboardInspectorPanel.tsx');
const dashboardControllerPath = path.join(projectRoot, 'frontend/src/useDashboardEditorController.ts');
const agentDashboardExecutorPath = path.join(projectRoot, 'frontend/src/agentDashboardActionExecutor.ts');
const dashboardChromePath = path.join(projectRoot, 'frontend/src/DashboardEditorChrome.tsx');
const dashboardVersionHistoryPath = path.join(projectRoot, 'frontend/src/DashboardVersionHistory.tsx');
const dashboardCanvasLifecyclePath = path.join(projectRoot, 'frontend/src/useDashboardCanvasLifecycle.ts');
const dashboardShortcutsPath = path.join(projectRoot, 'frontend/src/useDashboardWidgetShortcuts.ts');
const dashboardCreateModelPath = path.join(projectRoot, 'frontend/src/dashboardCreateModel.ts');
const dashboardRecommendationsPath = path.join(projectRoot, 'frontend/src/dashboardRecommendations.ts');
const workspaceNavigationPath = path.join(projectRoot, 'frontend/src/workspaceNavigation.ts');
const dashboardModelPath = path.join(projectRoot, 'frontend/src/dashboardModel.ts');
const dashboardLayoutPath = path.join(projectRoot, 'frontend/src/dashboardLayout.ts');
const dashboardWidgetModelPath = path.join(projectRoot, 'frontend/src/dashboardWidgetModel.ts');
const dashboardPropertiesPath = path.join(projectRoot, 'frontend/src/DashboardWidgetPropertiesPanel.tsx');
const dashboardWidgetCardPath = path.join(projectRoot, 'frontend/src/DashboardWidgetCard.tsx');
const dashboardSlicerControlsPath = path.join(projectRoot, 'frontend/src/DashboardSlicerControls.tsx');
const dashboardWidgetDisplayPath = path.join(projectRoot, 'frontend/src/DashboardWidgetDisplaySections.tsx');
const tableFieldModelPath = path.join(projectRoot, 'frontend/src/tableFieldModel.ts');
const tableFilterModelPath = path.join(projectRoot, 'frontend/src/tableFilterModel.ts');
const viewModelPath = path.join(projectRoot, 'frontend/src/viewModel.ts');
const stylePaths = APP_STYLE_FILES.map((relativePath) => path.join(projectRoot, relativePath));
const appText = fs.readFileSync(appPath, 'utf8');
const pageActionsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardPageActions.ts'), 'utf8');
const metadataActionsText = fs.readFileSync(metadataActionsPath, 'utf8');
const dashboardActionRequestPath = path.join(projectRoot, 'frontend/src/useDashboardActionRequest.ts');
const filterPanelText = fs.readFileSync(filterPanelPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const dashboardApiText = fs.readFileSync(dashboardApiPath, 'utf8');
const dashboardEditorText = fs.readFileSync(dashboardEditorPath, 'utf8');
const dashboardDialogsText = fs.readFileSync(dashboardDialogsPath, 'utf8');
const businessDialogPath = path.join(projectRoot, 'frontend/src/BusinessDashboardTemplateDialog.tsx');
const businessDialogText = fs.readFileSync(businessDialogPath, 'utf8');
const businessTemplatePath = path.join(projectRoot, 'frontend/src/businessDashboardTemplates.ts');
const dashboardInspectorText = fs.readFileSync(dashboardInspectorPath, 'utf8');
const dashboardControllerText = fs.readFileSync(dashboardControllerPath, 'utf8');
const agentDashboardExecutorText = fs.readFileSync(agentDashboardExecutorPath, 'utf8');
const dashboardChromeText = fs.readFileSync(dashboardChromePath, 'utf8');
const dashboardVersionHistoryText = fs.readFileSync(dashboardVersionHistoryPath, 'utf8');
const dashboardCanvasLifecycleText = fs.readFileSync(dashboardCanvasLifecyclePath, 'utf8');
const dashboardShortcutsText = fs.readFileSync(dashboardShortcutsPath, 'utf8');
const widgetActionsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardWidgetActions.ts'), 'utf8');
const dashboardCreateModelText = fs.readFileSync(dashboardCreateModelPath, 'utf8');
const dashboardRecommendationsText = fs.readFileSync(dashboardRecommendationsPath, 'utf8');
const workspaceNavigationText = fs.readFileSync(workspaceNavigationPath, 'utf8');
const dashboardModelText = fs.readFileSync(dashboardModelPath, 'utf8');
const dashboardLayoutText = fs.readFileSync(dashboardLayoutPath, 'utf8');
const dashboardWidgetModelText = fs.readFileSync(dashboardWidgetModelPath, 'utf8');
const dashboardPropertiesText = fs.readFileSync(dashboardPropertiesPath, 'utf8');
const dashboardWidgetCardText = fs.readFileSync(dashboardWidgetCardPath, 'utf8');
const dashboardSlicerControlsText = fs.readFileSync(dashboardSlicerControlsPath, 'utf8');
const dashboardWidgetDisplayText = fs.readFileSync(dashboardWidgetDisplayPath, 'utf8');
const stylesText = stylePaths.map((stylePath) => fs.readFileSync(stylePath, 'utf8')).join('\n');

const findings = [];
const requirePattern = createPatternRequirement(findings);
const forbidPattern = createPatternForbidder(findings);

function assertStoredDashboardModuleCounts() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const file = ts.createSourceFile(appPath, appText, ts.ScriptTarget.ES2020, true, ts.ScriptKind.TSX);
  const app = file.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'App');
  const declarations = app.body.statements.filter(ts.isVariableStatement).filter((statement) =>
    statement.declarationList.declarations.some((declaration) =>
      ['countedDashboardModules', 'getDashboardModuleCounts'].includes(declaration.name.getText(file))));
  assert.equal(declarations.length, 2);
  const evaluate = compileTypeScriptFixture(ts,
    declarations.map((statement) => statement.getText(file)).join('\n') + '\nexport { getDashboardModuleCounts };');
  const modules = [
    { config: { schemaVersion: 1 } },
    { dashboardKey: null, config: { schemaVersion: 0 } },
    { dashboardKey: 'default' },
    { dashboardKey: '' },
    { dashboardKey: '__proto__' },
    { dashboardKey: 'constructor' },
    { dashboardKey: 'constructor' },
  ];
  const read = (area, dashboardDeleteDialog, dashboardModules) => [...evaluate({}, {
    area, dashboardDeleteDialog, payload: { config: { dashboardModules } }, useMemo: (create) => create(),
  }).getDashboardModuleCounts(Boolean(dashboardDeleteDialog))];
  const expected = [['default', 3], ['', 1], ['__proto__', 1], ['constructor', 2]];
  assert.deepEqual(read('dashboards', null, modules), expected);
  assert.deepEqual(read('workflow', null, modules), []);
  assert.deepEqual(read('workflow', { dashboard: { key: 'default' } }, modules), expected);
  assert.deepEqual(read('dashboards', null, [{ dashboardKey: 'new' }]), [['new', 1]]);
}

try {
  assertStoredDashboardModuleCounts();
} catch (error) {
  findings.push({ rule: 'stored-dashboard-module-counts-regressed', detail: String(error) });
}

requirePattern(
  appText + pageActionsText,
  /<AssetPanel[\s\S]*?dashboardModuleCounts=\{dashboardModuleCounts\}[\s\S]*?widgetCount:[\s\S]*?dashboardModuleCounts\.get\(dashboardDeleteDialog\.dashboard\.key\)/,
  'dashboard-module-count-owner-missing',
  'Dashboard assets and delete confirmation should read the same saved module counts.',
);
requirePattern(
  fs.readFileSync(path.join(projectRoot, 'frontend/src/AssetPanel.tsx'), 'utf8'),
  /dashboardModuleCounts\.get\(dashboard\.key\) \?\? 0/,
  'dashboard-sidebar-module-count-owner-missing',
  'The asset list should use the shared dashboard module counts.',
);

// Delay the metadata response while a new render edits the same board, navigates,
// or replaces the payload. Only a current successful refresh may invalidate queries.
async function checkDashboardRefresh() {
  const ts = createRequire(import.meta.url)(path.join(projectRoot, 'frontend/node_modules/typescript/lib/typescript.js'));
  const noop = () => {};
  const target = {};
  let fetch, loaded = 0, warned = 0, cursor, lease;
  const slots = [];
  const deps = {
    react: { useRef: () => target, useCallback: fn => fn, useState(initial) {
      const i = cursor++;
      if (!(i in slots)) slots[i] = initial;
      return [slots[i], next => { slots[i] = typeof next === 'function' ? next(slots[i]) : next; }];
    } },
    './useMetadataActionChannel': { useMetadataActionChannel: () => ({ cancel: noop }) },
    './workspaceClient': { getPayloadRequestScope: noop, getWorkspaceRequestScope: () => ({ userWorkspaceKey: 'u', workspaceKey: 'w' }),
      isCurrentWorkspaceRequestScope: scope => scope.userWorkspaceKey === 'u' && scope.workspaceKey === 'w' },
    './dashboardApi': { fetchDashboardData: () => new Promise(resolve => { fetch = resolve; }) },
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { warning: () => warned++, success: noop, error: assert.fail } },
  };
  function load(source) {
    const result = {};
    new Function('require', 'exports', ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
    }).outputText)(id => deps[id] ?? {}, result);
    return result;
  }
  const { useMetadataActions } = load(metadataActionsText);
  const { dashboardDataRevision, blankCategoryLabel, categoryLabel } = load(fs.readFileSync(path.join(projectRoot, 'frontend/src/dashboardMetricValue.ts'), 'utf8'));
  const blank = blankCategoryLabel([{ k: null }, { k: '（空值）' }, { k: '（空值 · 2）' }], 'k');
  assert.equal(categoryLabel(null, blank), '（空值 · 3）');
  assert.equal(categoryLabel('（空值）', blank), '（空值）');
  assert.equal(categoryLabel(0, blank), '0');
  const original = { config: { dashboards: [{ key: 'first' }], navigation: [], tableViews: [] }, summary: { tableCounts: { sales: 2 } } };
  const render = (next = {}) => {
    cursor = 0;
    const [, [busy, revision], , , [, , refresh]] = useMetadataActions({
      payload: original, area: 'dashboards', activeDashboardKey: 'first', dashboardDirty: false,
      requestDiscardDashboardChanges: (_, run) => run(), reconcileDashboardRefresh: () => { loaded++; return 'applied'; },
      setPayload: noop, setDashboardRecommendationTableKey: noop,
      cancelDashboardActions: noop, cancelSourceViewActions: noop, setBusinessDashboardBusy: noop,
      setDashboardDialogBusy: noop, setDashboardDeleteBusy: noop, setActiveModuleKey: noop, setActiveViewKey: noop,
      dashboardDataRequest: { begin: () => (lease = { controller: new AbortController() }), isCurrent: l => l === lease, finish: noop },
      ...next,
    });
    return { refresh, busy, revision };
  };
  const changed = [{ dashboardDirty: true }, { activeDashboardKey: 'other' }, { area: 'workflow' }, { payload: { ...original } }];
  for (const next of changed) {
    render().refresh();
    assert.equal(render(next).busy, true);
    fetch(original);
    await Promise.resolve();
    assert.equal(render(next).busy, false);
    assert.equal(render(next).revision, 0);
    assert.equal(loaded, 0);
  }
  assert.equal(warned, changed.length);
  render().refresh();
  const old = fetch;
  render().refresh();
  old(original);
  await Promise.resolve();
  assert.equal(loaded, 0);
  assert.equal(render().busy, true);
  fetch(original);
  await Promise.resolve();
  assert.equal(loaded, 1);
  assert.notEqual(dashboardDataRevision(original), dashboardDataRevision(original, render().revision));
  const key = (status, formulaText) => dashboardDataRevision({ ...original, config: {
    importJobs: [{ jobKey: 'new', status: 'success' }, { jobKey: 'earlier', status }],
    metricDefinitions: [{ metricKey: 'sales', updatedAt: 'same', formulaText }],
  } });
  assert.notEqual(key('pending', 'sum'), key('success', 'sum'));
  assert.notEqual(key('success', 'sum'), key('success', 'avg'));
  const model = revision => dashboardDataRevision({ ...original, config: { relationships: [{ relationshipRevision: revision }] } });
  assert.notEqual(model('new'), model('old'), 'changed projections must expire a detail result even with identical counts');
}
await checkDashboardRefresh();

// Editing A must survive changes to B. Replaying a lost copy response must use
// the same identifiers and the server revision of B, not the editor's revision.
async function checkDashboardPageActions() {
  const ts = createRequire(import.meta.url)(path.join(projectRoot, 'frontend/node_modules/typescript/lib/typescript.js'));
  const noop = () => {};
  const slots = [], writes = [], errors = [], opened = [], metadata = [];
  let cursor = 0, count = 0, current = true;
  const scope = { userWorkspaceKey: 'owner', key: 'sandbox' };
  const a = { key: 'a', name: '原件', templateRevision: 'rev-A' };
  const b = { key: 'b', name: '其他', templateRevision: 'rev-B', templateWidgetCount: 3 };
  const data = { workspace: scope, config: { dashboards: [a, b], dashboardModules: [] } };
  const requestScope = { userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.key };
  let response = data;
  const draft = {
    widgets: [{ id: 'q', type: 'text', title: '新内容', filters: [{ id: 'local' }] }],
    layout: [{ i: 'q', x: 1, y: 2, w: 3, h: 4 }],
    filters: [{ id: 'f', sourceWidgetId: 'q', targetWidgetIds: ['q'] }], canvasWidthMode: 'center',
  };
  const deps = {
    './workspaceClient': { getPayloadRequestScope: () => requestScope },
    react: { useRef: current => ({ current }), useCallback: f => f, useState(initial) {
      const i = cursor++;
      if (!(i in slots)) slots[i] = initial;
      return [slots[i], next => { slots[i] = typeof next === 'function' ? next(slots[i]) : next; }];
    } },
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { success: noop, warning: assert.fail, error: e => errors.push(e) } },
    './operationApi': { createOperationKey: () => 'dashboard-test-' + (++count) },
    './dashboardModel': { restoreDashboardState: (_data, key) => {
      assert.equal(key, 'b');
      return { ...draft, widgets: [{ ...draft.widgets[0], title: '其他内容' }] };
    } },
    './dashboardApi': {
      fetchDashboardData: async () => response,
      updateDashboard: async (key, body) => { writes.push({ key, ...body }); return data; },
      saveDashboardModules: async body => {
        writes.push(body);
        if (writes.length === 1) throw new Error('丢失回执');
        return { ...data, config: { ...data.config, dashboards: [a, b, { key: body.dashboardKey }] },
          savedDashboardKey: body.dashboardKey };
      },
    },
  };
  function loadModule(source) {
    const exports = {};
    new Function('require', 'exports', ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
    }).outputText)(id => deps[id] ?? {}, exports);
    return exports;
  }
  deps['./dashboardCreateModel'] = loadModule(dashboardCreateModelText);
  const { useDashboardPageActions } = loadModule(pageActionsText);
  function render() {
    cursor = 0;
    return useDashboardPageActions({
      payload: data, activeDashboardKey: 'a', dashboardDirty: true,
      currentDraft: { ...draft, dashboardKey: 'a', signature: 'draft' }, getDashboardModuleCounts: () => new Map(),
      latestDashboard: { current: ['a', 'draft'] }, requireDeleteNameConfirmation: true,
      dashboardActionRequest: {
        beginWrite: scope => {
          assert.deepEqual(scope, requestScope);
          return { options: { requestScope, signal: new AbortController().signal } };
        },
        finish: noop, canPublish: () => current,
      },
      setBusinessDashboardBusy: noop, setArea: noop, setEditMode: noop,
      setPayload: d => metadata.push(d), loadDashboardFromPayload: (_, key) => opened.push(key),
      requestDiscardDashboardChanges: assert.fail,
    });
  }
  render().duplicateDashboard('b');
  await render().dashboardForm.onSubmit();
  assert.deepEqual(errors, ['丢失回执']);
  await render().dashboardForm.onSubmit();
  assert.deepEqual(writes[0], writes[1]);
  assert.equal(count, 1);
  const copy = writes[0], id = copy.widgets[0].id;
  assert.deepEqual(copy.copyIntent, { mode: 'saved', sourceKey: 'b', revision: 'rev-B', userWorkspaceKey: 'owner', workspaceKey: 'sandbox' });
  assert.equal(copy.widgets[0].title, '其他内容');
  assert.notEqual(id, 'q');
  assert.notEqual(copy.widgets[0].filters[0].id, 'local');
  assert.equal(copy.layout[0].i, id);
  assert.equal(copy.filters[0].sourceWidgetId, id);
  assert.deepEqual(copy.filters[0].targetWidgetIds, [id]);
  render().renameDashboard('b');
  render().dashboardForm.onChange({ name: '改名' });
  await render().dashboardForm.onSubmit();
  render().deleteDashboard('b');
  assert.equal(render().dashboardDelete.widgetCount, 3);
  render().dashboardDelete.onChange('其他');
  await render().dashboardDelete.onConfirm();
  assert.deepEqual(writes.slice(2), [
    { key: 'b', action: 'update', name: '改名', expectedDashboardRevision: 'rev-B' },
    { key: 'b', action: 'delete', expectedDashboardRevision: 'rev-B' },
  ]);
  assert.equal(metadata.length, 3);
  assert.deepEqual(opened, []);
  const recovery = { mode: 'recover', scope: requestScope, name: '草稿副本', copyKey: 'dashboard-local', draft: { key: 'a', title: '原件' } };
  render().setDashboardDialog(recovery);
  response = { ...data, workspace: { ...scope, key: 'wrong' } };
  await render().dashboardForm.onReload();
  assert.match(errors.at(-1), /工作区/);
  assert.deepEqual(opened, []);
  response = data;
  current = false;
  await render().dashboardForm.onReload();
  assert.deepEqual(opened, []);
  current = true;
  await render().dashboardForm.onSubmit();
  assert.equal(writes.at(-1).copyIntent.mode, 'draft');
  assert.equal(writes.at(-1).widgets[0].title, '新内容');
  assert.deepEqual(opened, ['dashboard-local']);
  assert.equal(render().dashboardForm.state, null);
}
await checkDashboardPageActions();

function loadDashboardRecommendationRuntime(stubs = {}) {
  const requireFromRegression = createRequire(import.meta.url);
  const typescript = requireFromRegression(path.join(projectRoot, 'frontend/node_modules/typescript/lib/typescript.js'));
  const modulePaths = {
    './chartCapabilities': path.join(projectRoot, 'frontend/src/chartCapabilities.ts'),
    './BusinessDashboardTemplateDialog': businessDialogPath,
    './businessDashboardTemplates': businessTemplatePath,
    './dashboardCreateModel': dashboardCreateModelPath,
    './dashboardRollingDates': path.join(projectRoot, 'frontend/src/dashboardRollingDates.ts'),
    './dashboardLayout': dashboardLayoutPath,
    './DashboardWidgetCard': dashboardWidgetCardPath,
    './dashboardSourceVersions': path.join(projectRoot, 'frontend/src/dashboardSourceVersions.tsx'),
    './DashboardWidgetMiniTable': path.join(projectRoot, 'frontend/src/DashboardWidgetMiniTable.tsx'),
    './dashboardMetricValue': path.join(projectRoot, 'frontend/src/dashboardMetricValue.ts'),
    './dashboardModel': dashboardModelPath,
    './dashboardRecommendations': dashboardRecommendationsPath,
    './dashboardWidgetModel': dashboardWidgetModelPath,
    './filterOperators': path.join(projectRoot, 'frontend/src/filterOperators.ts'),
    './tableFieldModel': tableFieldModelPath,
    './tableFilterModel': tableFilterModelPath,
    './viewModel': viewModelPath,
    './workspaceNavigation': workspaceNavigationPath,
  };
  const moduleCache = new Map();
  function loadModule(request) {
    if (Object.hasOwn(stubs, request)) return stubs[request];
    if (moduleCache.has(request)) return moduleCache.get(request).exports;
    const sourcePath = modulePaths[request];
    if (!sourcePath) throw new Error(`Unexpected dashboard recommendation dependency: ${request}`);
    const source = fs.readFileSync(sourcePath, 'utf8');
    const output = typescript.transpileModule(source, {
      fileName: sourcePath,
      compilerOptions: {
        jsx: typescript.JsxEmit.ReactJSX,
        target: typescript.ScriptTarget.ES2020,
        module: typescript.ModuleKind.CommonJS,
      },
    }).outputText;
    const loadedModule = { exports: {} };
    moduleCache.set(request, loadedModule);
    new Function('require', 'module', 'exports', output)(loadModule, loadedModule, loadedModule.exports);
    return loadedModule.exports;
  }
  const dashboardModel = loadModule('./dashboardModel');
  const dashboardLayout = loadModule('./dashboardLayout');
  const tableFieldModel = loadModule('./tableFieldModel');
  const tableFilterModel = loadModule('./tableFilterModel');
  const viewModel = loadModule('./viewModel');
  return {
    loadModule,
    ...loadModule('./dashboardRecommendations'),
    ...loadModule('./dashboardWidgetModel'),
    createDashboardStateSignature: dashboardLayout.createDashboardStateSignature,
    appendDashboardLayoutItems: dashboardLayout.appendDashboardLayoutItems,
    getDefaultLayoutForType: dashboardModel.getDefaultLayoutForType,
    restoreDashboardState: dashboardModel.restoreDashboardState,
    isIdentifierColumn: dashboardModel.isIdentifierColumn,
    getDashboardWidgetSourceSummary: dashboardModel.getDashboardWidgetSourceSummary,
    getMetricColumns: tableFieldModel.getMetricColumns,
    getDefaultFilterOperatorForField: tableFilterModel.getDefaultFilterOperatorForField,
    getEmptyValueForOperator: tableFilterModel.getEmptyValueForOperator,
    inferDimensionColumns: dashboardModel.inferDimensionColumns,
    isFilterFieldDateLike: tableFilterModel.isFilterFieldDateLike,
    getViewColumns: viewModel.getViewColumns,
    getViewFilters: viewModel.getViewFilters,
    getViewSort: viewModel.getViewSort,
  };
}

try {
  const { ts, loadModule } = createDashboardHookRuntime();
  const { getDefaultFilterOperatorForField, getEmptyValueForOperator, inferDimensionColumns } = loadDashboardRecommendationRuntime();
  const file = ts.createSourceFile(filterPanelPath, filterPanelText, ts.ScriptTarget.ES2020, true, ts.ScriptKind.TSX);
  const defaults = file.statements.find((node) =>
    ts.isFunctionDeclaration(node) && node.name?.text === 'getFilterFieldDefaults');
  assert.ok(defaults);
  const { getFilterFieldDefaults } = loadModule('export ' + defaults.getText(file), {}, {
    getDefaultFilterOperatorForField, getEmptyValueForOperator, inferDimensionColumns,
  });
  const columns = ['category', '付款日期', 'amount', 'order_id', 'derived_total'];
  const rows = [{ category: 'Blue', 付款日期: '2026-01-01', amount: 10, order_id: 5 }];
  const context = { columns, rows, calculatedFieldConfigs: [{ name: 'derived_total', enabled: true, valueType: 'number' }] };
  for (const [input, field, operator, value] of [
    [undefined, '付款日期', 'between', '["",""]'],
    ['', '', 'contains', ''],
    ['category', 'category', 'contains', ''],
    ['amount', 'amount', 'between', '["",""]'],
    ['order_id', 'order_id', 'contains', ''],
    ['derived_total', 'derived_total', 'between', '["",""]'],
  ]) {
    assert.deepEqual(getFilterFieldDefaults(context, input), {
      field, operator, value, origin: 'filter-center', targetMode: 'compatible',
    });
  }
} catch (error) {
  findings.push({ rule: 'dashboard-filter-field-defaults-regressed', detail: String(error) });
}
function checkDashboardWidgetActions() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const hooks = createHookFixture();
  let timestamp = 1000;
  const { loadModule, getDefaultLayoutForType } = loadDashboardRecommendationRuntime();
  const dependencies = {
    react: hooks.react,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { success() {}, warning: assert.fail } },
  };
  const { useDashboardWidgetActions } = compileTypeScriptFixture(ts, widgetActionsText, 'useDashboardWidgetActions.ts')({
    ...dependencies,
    ...Object.fromEntries(['./dashboardLayout', './dashboardModel', './dashboardWidgetModel', './chartCapabilities', './workspaceNavigation']
      .map(name => [name, loadModule(name)])),
  }, { Date: { now: () => ++timestamp } });
  let keydown;
  const document = {
    addEventListener(name, handler) { assert.equal(name, 'keydown'); assert.equal(keydown, undefined); keydown = handler; },
    removeEventListener(name, handler) { assert.equal(name, 'keydown'); assert.equal(handler, keydown); keydown = undefined; },
  };
  class Canvas { closest(selector) { return selector === '.canvas-frame' ? this : null; } }
  const { useDashboardWidgetShortcuts } = compileTypeScriptFixture(ts, dashboardShortcutsText, 'useDashboardWidgetShortcuts.ts')(
    dependencies, { document, HTMLElement: Canvas });
  const payload = {
    config: { navigation: [{ type: 'table', tableKey: 'sales', name: '销售表' }] },
    tableColumns: { sales: ['日期', '销售额'] }, tableData: { sales: [{ 日期: '2026-01-01', 销售额: 12 }] },
  };
  const render = (editMode = true) => hooks.render(() => {
    const [widgets, setWidgets] = hooks.react.useState([]);
    const [layout, setLayout] = hooks.react.useState([]);
    const [selectedWidgetId, setSelectedWidgetId] = hooks.react.useState('');
    const actions = useDashboardWidgetActions({ payload, widgets, setWidgets, setLayout, setSelectedWidgetId });
    const { pasteWidget, removeWidget } = actions.editorActions;
    useDashboardWidgetShortcuts({ editMode, widgets, selectedWidgetId, setSelectedWidgetId, pasteWidget, removeWidget });
    assert.deepEqual(layout.map(item => item.i), widgets.map(item => item.id));
    return { ...actions, widgets, layout, selectedWidgetId, setLayout };
  });
  function press(key, expected = true) {
    let handled = false;
    keydown({ key, ctrlKey: key !== 'Delete', target: new Canvas(), preventDefault() { handled = true; } });
    assert.equal(handled, expected);
  }
  const counted = render().createDashboardWidget('metric', { tableKey: 'sales', aggregation: 'count' }, 'fixed');
  assert.equal(counted.id, 'metric-fixed');
  assert.equal(counted.measure, undefined);
  render().editorActions.addWidget('line', {
    tableKey: 'sales', filters: [{ field: '日期', value: '2026-01-01' }],
    analysisDefinition: { definitionDigest: 'draft' }, analysisReceipt: { status: 'verified' },
  });
  const original = render().widgets[0];
  assert.equal(original.dimension, '日期');
  assert.equal(original.timeGrain, 'month');
  assert.equal(original.measure, '销售额');
  render().setLayout([{ i: original.id, x: 0, y: 0, w: 4, h: 6 }]);
  render().editorActions.duplicateWidget(original);
  assert.equal(render().widgetDuplicate.state.filterCount, 1);
  assert.equal(render().widgets.length, 1);
  render().widgetDuplicate.onDuplicate({ keepFilters: false });
  let state = render();
  assert.equal(state.widgetDuplicate.state, null);
  assert.deepEqual(state.widgets[1].filters, []);
  assert.equal(state.widgets[1].analysisReceipt.status, 'stale');
  assert.equal(state.selectedWidgetId, state.widgets[1].id);
  assert.equal(state.layout[1].w, 4);
  press('Delete');
  assert.equal(render().widgetDelete.sourceName, '销售表');
  render().widgetDelete.onConfirm();
  assert.equal(render().selectedWidgetId, original.id);
  press('c');
  render().editorActions.updateWidget({ ...original, title: '改名' });
  assert.equal(render().widgets[0].analysisReceipt.status, 'verified');
  render().editorActions.updateWidget({ ...original, filters: [] });
  assert.equal(render().widgets[0].analysisReceipt.status, 'stale');
  render(false);
  press('v', false);
  render();
  press('v');
  state = render();
  assert.equal(state.widgets[1].title, original.title + ' - 副本');
  assert.deepEqual(state.widgets[1].filters, original.filters);
  assert.notEqual(state.widgets[1].filters[0], original.filters[0]);
  assert.equal(state.layout[1].w, 4);
  assert.equal(state.selectedWidgetId, state.widgets[1].id);
  state.editorActions.removeWidget(original);
  render().widgetDelete.onConfirm();
  assert.equal(render().selectedWidgetId, state.widgets[1].id);
  press('v');
  state = render();
  assert.equal(state.layout[1].w, getDefaultLayoutForType('line', state.widgets[1].id, 1).w);
}
checkDashboardWidgetActions();

function checkScatterCoordinates() {
  const jsx = (type, props) => ({ type, props });
  const result = { mode: 'aggregate', metricNames: ['X', 'Y'], rows: [
    { channel: 'missing-x', X: '', Y: 2 }, { channel: 'missing-y', X: 1, Y: null },
    { channel: 'invalid', X: 'NaN', Y: 3 }, { channel: 'zero', X: 0, Y: '0' },
    { channel: 'valid', X: -1.5, Y: '4.25' },
  ] };
  let points;
  const { loadModule } = loadDashboardRecommendationRuntime({
    react: { useMemo: f => f(), useCallback: f => f, useEffect: () => {} },
    'react/jsx-runtime': { jsx, jsxs: jsx },
    '@douyinfe/semi-ui/lib/es/empty': {}, './OperationFeedback': {}, './DashboardRelationshipWidgetCard': {},
    './DashboardPivotWidgetCard': {}, './DashboardSlicerControls': {},
    './DashboardWidgetCardChrome': { getWidgetCardClassName: () => '' },
    './dashboardWidgetPresentation': { getWidgetCardInteractionProps: () => ({}) },
    './useNearViewport': { useNearViewport: () => ({ ready: true }) },
    './useTableQueryResult': { useTableQueryResult: () => ({ status: 'succeeded', result }) },
    './charting': { buildChartOption: (_, rows) => { points = rows; return {}; } },
  });
  const card = loadModule('./DashboardWidgetCard').WidgetCard({
    widget: { type: 'scatter', tableKey: 'sales', dimension: 'channel', measure: 'price', secondaryMeasure: 'cost' },
    filters: [], payload: { tableColumns: { sales: ['channel', 'price', 'cost'] }, tableData: { sales: [] },
      config: { navigation: [{ tableKey: 'sales', type: 'table' }], tableFields: [], calculatedFields: [] } },
  });
  card.type(card.props);
  assert.deepEqual(points.map(({ name, x, y, value }) => [name, x, y, value]),
    [['zero', 0, 0, 0], ['valid', -1.5, 4.25, 4.25]]);
}
checkScatterCoordinates();

function checkDashboardSourceVersions() {
  const { loadModule } = loadDashboardRecommendationRuntime({ react: {}, 'react/jsx-runtime': {} });
  const { conflictingCards } = loadModule('./dashboardSourceVersions');
  const cards = new Map([
    ['metric', { sales: 'one' }], ['pivot', { sales: 'one' }],
    ['joined', { sales: 'one', refunds: 'old' }], ['independent', { stock: 'one' }],
  ]);
  const mixed = () => [...conflictingCards(cards)].sort();
  assert.deepEqual(mixed(), []);
  cards.set('refund', { refunds: 'new' });
  assert.deepEqual(mixed(), ['joined', 'refund']);
  cards.set('metric', { sales: 'two' });
  assert.deepEqual(mixed(), ['joined', 'metric', 'pivot', 'refund']);
  cards.delete('joined');
  assert.deepEqual(mixed(), ['metric', 'pivot']);
  cards.set('pivot', { sales: 'two' });
  assert.deepEqual(mixed(), []);
}
checkDashboardSourceVersions();

// Run the real template model, dialog event handlers and atomic save flow without a browser or network.
async function checkBusinessTemplateFlow() {
  const ts = createRequire(import.meta.url)(path.join(projectRoot, 'frontend/node_modules/typescript/lib/typescript.js'));
  const rows = [
    { 订单编号: '88', 付款日期: '2026-05-01', 发货时间: '2026-05-02 10:00:00', 月份: '2026-05', sku: 'a', 渠道: '直营', 金额: 0, 净额: 30, 转化率: 0.2 },
    { 订单编号: '99', 付款日期: '2026-05-02', 发货时间: '2026-05-04 12:00:00', 月份: '2026-05', sku: 'b', 渠道: '代理', 金额: 0, 净额: 20, 转化率: 0.3 },
  ];
  const payload = {
    workspace: { userWorkspaceKey: 'alice', key: 'local', name: '测试沙盒' },
    tableColumns: { sales: Object.keys(rows[0]), other: ['region', 'value'], text: ['备注'] },
    tableData: { sales: rows, other: [{ region: 'east', value: 10 }], text: [{ 备注: 'n/a' }] },
    config: {
      navigation: ['sales', 'other', 'text'].map((tableKey, index) => ({
        id: index + 1, moduleKey: 'nav-' + tableKey, tableKey, name: tableKey, type: 'table', formulaRevision: index ? undefined : 'f1',
      })),
      dashboards: [{ key: 'active', name: '测试看板', filters: [{ id: 'old' }], templateRevision: 'v1', templateWidgetCount: 3, canvasWidthMode: 'center' }],
      dashboardModules: [{ dashboardKey: 'active' }],
      tableFields: [], calculatedFields: [],
    },
  };
  const context = { payload, tableKey: 'sales', dashboardKey: 'active', signature: 'initial', workspaceKey: 'local', userKey: 'alice' };
  let cursor = 0, applied;
  const slots = [];
  const jsx = (type, props) => ({ type, props });
  const { loadModule } = loadDashboardRecommendationRuntime({
    react: {
      useMemo: compute => compute(),
      useState(initial) {
        const index = cursor++;
        if (!(index in slots)) slots[index] = initial;
        return [slots[index], value => { slots[index] = value; }];
      },
    },
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './AppDialogFrame': { AppDialogFrame: 'dialog' },
    './Button': { __esModule: true, default: 'button' },
    './styles-business-dashboard.css': {},
  });
  const { buildTemplatePreview, templateFields } = loadModule('./businessDashboardTemplates');
  const { BusinessDashboardChoiceDialog } = loadModule('./BusinessDashboardTemplateDialog');
  const preview = (template, tableKey = 'sales', extra = {}) =>
    buildTemplatePreview(payload, templateFields(payload, tableKey), { template, tableKey, ...extra });
  assert.equal(new Set(preview('overview', '').widgets.flatMap(item => item.tableKey ? [item.tableKey] : [])).size, 3);
  assert.deepEqual(preview('overview', '').sources.map(item => item.tableKey), ['sales', 'other', 'text']);
  assert.deepEqual(templateFields(payload, 'sales').measures.map(item => item.field), ['金额', '净额']);
  for (const template of ['trend', 'product', 'channel']) {
    const board = preview(template);
    assert.equal(board.widgets.length, 7);
    assert.equal(board.widgets[0].measure, '金额', 'true zero is an eligible amount');
    assert.equal(board.filters.length, 0, 'rolling scope must be explicitly chosen');
    assert.ok(board.widgets.every(item => item.tableKey === 'sales'));
    const cells = new Set();
    for (const [index, item] of board.layout.entries()) {
      assert.equal(item.i, board.widgets[index].id);
      assert.equal(board.widgets[index].title, board.recommendations[index].title);
      assert.ok(item.x >= 0 && item.x + item.w <= 12);
      for (let x = item.x; x < item.x + item.w; x++) for (let y = item.y; y < item.y + item.h; y++) {
        const cell = x + '/' + y;
        assert.ok(!cells.has(cell), 'template layout must not overlap');
        cells.add(cell);
      }
    }
  }
  assert.deepEqual(preview('product').widgets.slice(4, 6).map(item => [item.dimension, item.rankingMode, item.aggregation]),
    [['sku', 'ranked', 'sum'], ['sku', 'ranked', 'count']]);
  assert.deepEqual(preview('channel').widgets.slice(4, 6).map(item => [item.dimension, item.sortBy, item.aggregation]),
    [['渠道', 'dimension', 'sum'], ['渠道', 'dimension', 'avg']]);
  const mixedColumns = { ...payload, tableColumns: { ...payload.tableColumns, sales: ['shop_sku_id', '店铺商品名称', '金额'] } };
  assert.ok(buildTemplatePreview(mixedColumns, templateFields(mixedColumns, 'sales'),
    { template: 'channel', tableKey: 'sales' }).missing.some(gap => gap.includes('渠道字段')));
  const manual = preview('channel', 'other', { measure: 'value', dimension: 'region' });
  assert.equal(manual.widgets[4].measure, 'value');
  assert.equal(manual.widgets[4].dimension, 'region');
  const withDates = {
    ...payload,
    tableColumns: { ...payload.tableColumns, sales: [...payload.tableColumns.sales, '空白日期', 'update_time', '自定义列'] },
    tableData: { ...payload.tableData, sales: rows.map(row => ({ ...row, 空白日期: '', update_time: '2026-02-30', 自定义列: '2026-05-01' })) },
    config: { ...payload.config, calculatedFields: [
      { tableKey: 'sales', name: '发货日', valueType: 'date', enabled: true },
      { tableKey: 'sales', name: '停用日期', valueType: 'date', enabled: false },
    ] },
    fieldProfiles: { sales: [{ field: '发货日', samples: ['2026-01-02', '2026-01-04'] }] },
  };
  const dateFields = templateFields(withDates, 'sales');
  assert.deepEqual(dateFields.rollingDates, ['付款日期', '发货时间', '发货日']);
  const calculated = buildTemplatePreview(withDates, dateFields, { template: 'trend', tableKey: 'sales', dimension: '发货日', rollingDays: 30 });
  assert.equal(calculated.filters[0].field, '发货日');
  assert.equal(calculated.sources[0].formulaRevision, 'f1');
  assert.ok(!calculated.sources[0].columns.includes('发货日'), 'only raw source columns belong in the schema check');
  for (const invalid of [preview('trend', 'text'), preview('overview', 'deleted'), preview('product', 'other'),
    preview('product', 'sales', { measure: '转化率' }), preview('channel', 'sales', { measure: '订单编号' }),
    preview('trend', 'sales', { dimension: '月份', rollingDays: 1 }), preview('trend', 'sales', { dimension: 'gone' })]) {
    assert.ok(invalid.missing.length);
    assert.equal(invalid.widgets.length, 0);
    assert.equal(invalid.filters.length, 0);
  }

  function render(extra = {}) {
    cursor = 0;
    const wrapper = BusinessDashboardChoiceDialog({ open: true, context, onChoose: (mode, draft) => { applied = { mode, draft }; }, ...extra });
    const frame = wrapper.type(wrapper.props);
    if (!frame) return null;
    const nodes = [];
    function collect(value) {
      if (Array.isArray(value)) return value.map(collect).join('');
      if (!value?.props) return String(value ?? '');
      const label = collect(value.props.children);
      nodes.push({ ...value.props, type: value.type, label });
      return label;
    }
    const body = collect(frame.props.children);
    collect(frame.props.actions);
    const controls = nodes.filter(node => node.type === 'select');
    const button = label => nodes.find(node => node.type === 'button' && node.label.startsWith(label));
    return { body, controls, button };
  }
  const select = (index, value) => render().controls[index].onChange({ target: { value } });
  const oldContext = { ...context, payload: { ...payload, config: { ...payload.config, dashboards: [{ key: 'active' }] } } };
  assert.ok(render({ context: oldContext }).button('覆盖当前看板').disabled);
  assert.equal(render({ context: oldContext }).button('新建看板').disabled, false);
  render().button('销售趋势').onClick();
  assert.equal(render().controls[3].value, 'day', 'a single sample month should not collapse daily activity to one point');
  assert.equal(render().controls[4].value, '');
  select(4, '7');
  assert.match(render().body, /付款日期.*近 7 天.*上海/);
  select(2, '发货时间');
  assert.equal(render().controls[4].value, '', 'changing dates clears rolling scope');
  select(4, '30');
  select(0, 'other');
  assert.ok(render().button('新建看板').disabled);
  select(0, 'sales');
  assert.equal(render().controls[4].value, '', 'switching back to a table cannot reuse its previous scope');
  select(2, '月份');
  assert.equal(render().controls.length, 4, 'monthly fields cannot enable a daily filter');
  select(2, '付款日期');
  select(1, '净额');
  select(3, 'day');
  select(4, '7');
  assert.ok(render({ stale: true }).button('新建看板').disabled);
  render().button('覆盖当前看板').onClick();
  assert.equal(applied, undefined);
  assert.match(render().body, /测试沙盒.*local.*测试看板.*active.*全部 3 个组件（含停用）及布局.*1 条原有全局筛选.*写入 7 个组件和 1 条全局筛选/);
  const fallback = { ...payload.config.dashboards[0], templateWidgetCount: undefined };
  const unknownCount = { ...context, payload: { ...payload, config: { ...payload.config, dashboards: [fallback] } } };
  assert.match(render({ context: unknownCount }).body, /全部组件（含停用，当前显示 1 个）/);
  render().button('返回调整').onClick();
  assert.equal(render({ open: false }), null);
  assert.equal(render().controls[4].value, 7);
  render().button('新建看板').onClick();
  assert.equal(applied.mode, 'create');
  const draft = applied.draft;
  assert.equal(draft.widgets[4].timeGrain, 'day');
  assert.equal(draft.widgets[4].measure, '净额');
  assert.deepEqual(draft.filters.map(item => [item.sourceTableKey, item.field, item.rollingDays]), [['sales', '付款日期', 7]]);
  render().button('覆盖当前看板').onClick();
  render().button('确认覆盖').onClick();
  assert.equal(applied.mode, 'overwrite');

  const noop = () => {};
  const actions = appText.slice(appText.indexOf('  function createBusinessDashboard('), appText.indexOf('  if (loading) {'));
  const compiled = ts.transpileModule(actions, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText;
  const created = { ...payload, savedDashboardKey: 'new',
    config: { ...payload.config, dashboards: [...payload.config.dashboards, { key: 'new', name: draft.name }] } };
  function harness(overrides = {}) {
    const writes = [], errors = [], loaded = [];
    let discard;
    const env = {
      payload, templateTarget: { current: payload }, latestDashboard: { current: ['active', 'initial'] },
      businessDashboardDraft: context, businessDashboardBusy: false, activeDashboardKey: 'active', activeDashboard: payload.config.dashboards[0],
      getActiveUserWorkspaceKey: () => 'alice', getActiveWorkspaceKey: () => 'local',
      setBusinessDashboardDraft: noop, setBusinessDashboardBusy: noop, dashboardDirty: false,
      setDashboardDiscardDialog: state => { discard = state; },
      payloadScope: { userWorkspaceKey: 'alice', workspaceKey: 'local' },
      getPayloadRequestScope: source => ({ userWorkspaceKey: source.workspace.userWorkspaceKey, workspaceKey: source.workspace.key }),
      beginDashboardWrite: (requestScope, kind) => {
        assert.equal(kind, 'business');
        assert.deepEqual(requestScope, { userWorkspaceKey: 'alice', workspaceKey: 'local' });
        return { options: { requestScope, signal: new AbortController().signal } };
      },
      canPublishDashboardAction: () => true,
      isCurrentDashboardActionRequest: () => true, finishDashboardActionRequest: noop,
      createOperationKey: kind => { assert.equal(kind, 'dashboard'); return 'new'; },
      saveDashboardModules: async input => { writes.push(input); return { ...created, savedDashboardKey: input.dashboardKey }; },
      loadDashboardFromPayload: (_, key) => loaded.push(key),
      Toast: { success: noop, warning: noop, error: message => errors.push(message) }, ...overrides,
    };
    const run = new Function(...Object.keys(env), compiled + '\nreturn runBusinessDashboardAction;')(...Object.values(env));
    return { run, writes, errors, loaded, env, get discard() { return discard; } };
  }
  for (const mode of ['create', 'overwrite']) {
    const app = harness();
    await app.run(mode, draft);
    assert.deepEqual(app.errors, []);
    assert.equal(app.writes.length, 1);
    const [saved] = app.writes;
    assert.equal(saved.dashboardKey, mode === 'create' ? 'new' : 'active');
    assert.equal(saved.dashboardName, mode === 'create' ? draft.name : '测试看板');
    assert.equal(saved.canvasWidthMode, mode === 'create' ? 'stretch' : 'center');
    assert.equal(saved.widgets, draft.widgets);
    assert.deepEqual(saved.filters, draft.filters);
    assert.deepEqual(saved.templateIntent, {
      mode, userWorkspaceKey: 'alice', workspaceKey: 'local', revision: mode === 'create' ? '' : 'v1',
      sources: [{ id: 1, moduleKey: 'nav-sales', tableKey: 'sales', name: 'sales', formulaRevision: 'f1', columns: payload.tableColumns.sales }],
    });
    assert.deepEqual(app.loaded, [saved.dashboardKey]);
    for (const override of [{ templateTarget: { current: null } }, { templateTarget: { current: { ...payload } } },
      { latestDashboard: { current: ['other', 'initial'] } }, { latestDashboard: { current: ['active', 'changed'] } },
      { getActiveUserWorkspaceKey: () => 'bob' }, { getActiveWorkspaceKey: () => 'other' }]) {
      const blocked = harness(override);
      await blocked.run(mode, draft);
      assert.equal(blocked.writes.length, 0);
    }
  }
  const old = harness({ businessDashboardDraft: oldContext, templateTarget: { current: oldContext.payload } });
  await old.run('overwrite', draft);
  assert.equal(old.writes.length, 0, 'missing server revision must block overwrite');
  for (const response of [{ ...created, savedDashboardKey: 'wrong' }, { ...created, config: payload.config }]) {
    const mismatch = harness({ saveDashboardModules: async () => response });
    await mismatch.run('create', draft);
    assert.equal(mismatch.loaded.length, 0, 'a mismatched response must not load a fallback dashboard');
    assert.match(mismatch.errors[0], /回执/);
  }
  const dirty = harness({ dashboardDirty: true });
  await dirty.run('overwrite', draft);
  assert.equal(dirty.writes.length, 0);
  dirty.env.latestDashboard.current[1] = 'newer';
  assert.equal(dirty.discard.canDiscard(), false);
  dirty.discard.onDiscard();
  assert.equal(dirty.writes.length, 0);
  const moved = harness();
  const pending = moved.run('create', draft);
  moved.env.templateTarget.current = null;
  await pending;
  assert.equal(moved.writes.length, 1);
  assert.equal(moved.loaded.length, 0);
}
await checkBusinessTemplateFlow();

requirePattern(
  dashboardModelText,
  /aggregation === 'count-distinct'[\s\S]*?new Set[\s\S]*?const measure = asString\(config\.measure\) \|\|/,
  'dashboard-count-distinct-model-incomplete',
  'Dashboard restore and sample aggregation must preserve identifier fields and calculate distinct counts.',
);
requirePattern(
  dashboardWidgetModelText,
  /aggregation === 'count-distinct'[\s\S]*?`去重计数_\$\{measure\}`/,
  'dashboard-count-distinct-result-name-missing',
  'Dashboard result lookup must use the same count-distinct metric alias as the SQL query layer.',
);
requirePattern(
  dashboardPropertiesText,
  /label: '去重计数', value: 'count-distinct'[\s\S]*?selectedWidget\.aggregation !== 'count-distinct'/,
  'dashboard-count-distinct-editor-missing',
  'The widget editor should expose distinct count without warning that identifier measures are invalid.',
);

requirePattern(
  `${appText}\n${pageActionsText}`,
  /import type \{ DashboardCreatePreset \} from '\.\/dashboardCreateModel';[\s\S]*?import type \{ BusinessDashboardContext, BusinessDashboardPreview \} from '\.\/businessDashboardTemplates';[\s\S]*?useDashboardPageActions\(\{[\s\S]*?import \{ cloneDashboardStateForCopy \} from '\.\/dashboardCreateModel';/,
  'dashboard-create-model-import-missing',
  'App should keep template construction in the lazy dialog and delegate copy construction to dashboardCreateModel.',
);
forbidPattern(
  `${appText}\n${pageActionsText}`,
  /function (?:cloneDashboardStateForCopy|buildBusinessDashboardDraft)\(/,
  'dashboard-create-model-reinlined',
  'Pure dashboard construction must not return to App.',
);
requirePattern(
  dashboardCreateModelText,
  /export function cloneDashboardStateForCopy[\s\S]*?const idMap = new Map[\s\S]*?filter-copy-[\s\S]*?export function buildBusinessDashboardDraft[\s\S]*?buildBusinessAnalysisTemplates[\s\S]*?createSequentialBusinessLayout/,
  'dashboard-create-model-contract-incomplete',
  'dashboardCreateModel should rebuild copied identifiers and compose business dashboard widgets with a sequential layout.',
);
requirePattern(
  dashboardRecommendationsText,
  /buildRecommendationMeasureCandidates[\s\S]*?fieldProfiles\?\.\[tableKey\][\s\S]*?fieldSemantics[\s\S]*?config\.calculatedFields[\s\S]*?!NUMERIC_FIELD_TYPES\.has\(valueType\)[\s\S]*?usage\?\.aggregatable === false[\s\S]*?profileHasValues && !profileNumeric/,
  'dashboard-recommendation-semantic-safety-missing',
  'Dashboard recommendations must combine field profiles, field semantics, and calculated-field types before choosing numeric measures.',
);
requirePattern(
  dashboardRecommendationsText,
  /export type WidgetRecommendationEvidence[\s\S]*?evidence: WidgetRecommendationEvidence[\s\S]*?evidence: \{[\s\S]*?sourceTableKey:[\s\S]*?confidence:[\s\S]*?basis:/,
  'dashboard-recommendation-evidence-missing',
  'Every dashboard recommendation should retain inspectable source and confidence evidence.',
);
forbidPattern(
  dashboardRecommendationsText,
  /buildWidgetRecommendations\(\s*payload\.tableData|payload\.calculatedFields\?\.\[source\.tableKey\]/,
  'dashboard-recommendation-legacy-field-bypass-returned',
  'Business recommendations must not bypass semantic validation by passing raw rows or all calculated field names directly.',
);
requirePattern(
  dashboardCreateModelText,
  /recommendations: WidgetRecommendation\[\][\s\S]*?const orderedTemplates[\s\S]*?recommendations: orderedTemplates,[\s\S]*?widgets,[\s\S]*?layout: createSequentialBusinessLayout\(widgets\)/,
  'dashboard-business-draft-not-frozen',
  'The generated dashboard draft should return the reviewed recommendations together with the widgets and layout produced from that same snapshot.',
);

try {
  const { isIdentifierColumn: isIdentifierColumnUnderTest } = loadDashboardRecommendationRuntime();
  const expectedIdentifiers = [
    '动账流水号', '订单编号', '订单编号（原始）', '商品编码_旧',
    '手机号', '达人ID', 'user_id', 'userId', 'userid', 'orderid', 'order_id_legacy', 'userGuid', 'sku',
  ];
  const expectedMeasures = ['paid_amount', 'valid_count', 'order_id_count', '订单编号数量', '支付金额', '订单量'];
  const missedIdentifiers = expectedIdentifiers.filter((column) => !isIdentifierColumnUnderTest(column));
  const falseIdentifiers = expectedMeasures.filter((column) => isIdentifierColumnUnderTest(column));
  if (missedIdentifiers.length || falseIdentifiers.length) {
    findings.push({
      rule: 'dashboard-identifier-classification-regressed',
      detail: `Identifier classification missed [${missedIdentifiers.join(', ')}] or misclassified measures [${falseIdentifiers.join(', ')}].`,
    });
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-identifier-contract-not-executable',
    detail: `Could not execute the identifier classification contract: ${error instanceof Error ? error.message : String(error)}`,
  });
}

try {
  const { getDashboardWidgetSourceSummary: summarizeSource } = loadDashboardRecommendationRuntime();
  const sourcePayload = {
    tableColumns: { orders: ['订单号'], aftersales: ['订单号'] },
    config: {
      navigation: [
        { moduleKey: 'orders', type: 'table', tableKey: 'orders', name: '订单' },
        { moduleKey: 'aftersales', type: 'table', tableKey: 'aftersales', name: '售后单' },
      ],
      referenceSources: [{ tableKey: 'talent-map', name: '达人映射' }],
      tableViews: [{ viewKey: 'refund-view', tableKey: 'aftersales', name: '退款明细', config: {} }],
      relationships: [{ relationKey: 'order-refund', name: '订单-售后关系', leftTableKey: 'orders', rightTableKey: 'aftersales' }],
    },
  };
  const table = summarizeSource(sourcePayload, { id: 'table', type: 'bar', title: '订单', tableKey: 'orders' });
  const view = summarizeSource(sourcePayload, { id: 'view', type: 'table', title: '退款', tableKey: 'aftersales', viewKey: 'refund-view', dataMode: 'view' });
  const relationship = summarizeSource(sourcePayload, { id: 'relation', type: 'bar', title: '关联', tableKey: 'orders', dataMode: 'relationship', relationship: { relationKey: 'order-refund', leftTableKey: 'orders', rightTableKey: 'aftersales', fieldMappings: [], joinType: 'left', groupFields: [], aggregation: 'count' } });
  const referenceRelationship = summarizeSource(sourcePayload, { id: 'reference', type: 'bar', title: '达人', tableKey: 'orders', subtitle: '订单-达人映射', dataMode: 'relationship', relationship: { leftTableKey: 'orders', rightTableKey: 'talent-map', fieldMappings: [], joinType: 'left', groupFields: [], aggregation: 'count' } });
  const text = summarizeSource(sourcePayload, { id: 'text', type: 'text', title: '说明' });
  if (table.exportTableKey !== 'orders' || table.exportActionLabel !== '导出“订单”筛选明细'
    || view.label !== '视图“退款明细” · 源表“售后单”' || view.exportName !== '退款明细'
    || relationship.label !== '关系“订单-售后关系” · 订单 ↔ 售后单' || relationship.exportTableKey || !relationship.exportUnavailableReason
    || referenceRelationship.label !== '关系“订单-达人映射” · 订单 ↔ 达人映射'
    || text.tableKeys.length || !text.exportUnavailableReason) {
    findings.push({ rule: 'dashboard-widget-source-summary-regressed', detail: JSON.stringify({ table, view, relationship, referenceRelationship, text }) });
  }
} catch (error) {
  findings.push({ rule: 'dashboard-widget-source-summary-not-executable', detail: error instanceof Error ? error.message : String(error) });
}

try {
  const {
    getDashboardApplicableFilters: applicableFilters,
    getDashboardFilterImpactedWidgets: impactedWidgets,
    getDashboardWidgetTableKeys,
    getRelationshipApplicableFilters: relationshipFilters,
  } = loadDashboardRecommendationRuntime();
  const filterPayload = {
    tableColumns: {
      orders: ['状态', '订单号'],
      funds: ['状态', '资金流水号'],
    },
    tableData: { orders: [], funds: [] },
    calculatedFields: {},
    config: { navigation: [], tableViews: [], calculatedFields: [] },
  };
  const orderWidget = { id: 'orders-widget', type: 'bar', title: '订单', tableKey: 'orders' };
  const fundsWidget = { id: 'funds-widget', type: 'bar', title: '资金', tableKey: 'funds' };
  const relationshipWidget = {
    id: 'relationship-widget',
    type: 'bar',
    title: '订单与资金',
    dataMode: 'relationship',
    relationship: {
      leftTableKey: 'orders',
      rightTableKey: 'funds',
      fieldMappings: [],
      joinType: 'left',
      groupFields: [],
      aggregation: 'count',
    },
  };
  const sourceBoundFilter = {
    id: 'orders-status',
    field: '状态',
    operator: 'equals',
    value: '完成',
    enabled: true,
    sourceTableKey: 'orders',
    targetMode: 'compatible',
  };
  filterPayload.config.tableViews = [{ viewKey: 'funds-view', tableKey: 'funds' }];
  const referencedView = { id: 'view-widget', type: 'table', viewKey: 'funds-view' };
  assert.deepEqual(getDashboardWidgetTableKeys(filterPayload, referencedView), ['funds']);
  assert.deepEqual(getDashboardWidgetTableKeys(filterPayload, { ...referencedView, tableKey: 'orders' }), ['orders']);
  assert.deepEqual(getDashboardWidgetTableKeys(filterPayload, relationshipWidget), ['orders', 'funds']);
  assert.deepEqual(getDashboardWidgetTableKeys(filterPayload, { ...orderWidget, type: 'text' }), []);
  const widgets = [orderWidget, fundsWidget, relationshipWidget];
  assert.deepEqual(getDashboardWidgetTableKeys(filterPayload, relationshipWidget), ['orders', 'funds']);
  const orderMatches = applicableFilters(filterPayload, orderWidget, [sourceBoundFilter]);
  const fundsMatches = applicableFilters(filterPayload, fundsWidget, [sourceBoundFilter]);
  const relationshipMatches = applicableFilters(filterPayload, relationshipWidget, [sourceBoundFilter]);
  const normalizedRelationshipFilters = relationshipFilters(relationshipWidget.relationship, filterPayload, relationshipMatches);
  const selectedFilter = { ...sourceBoundFilter, targetMode: 'selected', targetWidgetIds: ['relationship-widget'] };
  const selectedTargets = impactedWidgets(filterPayload, widgets, selectedFilter).map((widget) => widget.id);
  const ambiguousLegacyMatches = applicableFilters(filterPayload, orderWidget, [{ ...sourceBoundFilter, sourceTableKey: undefined }]);
  if (orderMatches.length !== 1 || fundsMatches.length !== 0 || relationshipMatches.length !== 1
    || normalizedRelationshipFilters.length !== 1 || normalizedRelationshipFilters[0].side !== 'left'
    || JSON.stringify(selectedTargets) !== JSON.stringify(['relationship-widget'])
    || ambiguousLegacyMatches.length !== 0) {
    findings.push({
      rule: 'dashboard-filter-source-target-contract-regressed',
      detail: JSON.stringify({
        orderMatches,
        fundsMatches,
        relationshipMatches,
        normalizedRelationshipFilters,
        selectedTargets,
        ambiguousLegacyMatches,
      }),
    });
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-filter-source-target-contract-not-executable',
    detail: error instanceof Error ? error.message : String(error),
  });
}

try {
  const {
    createDashboardStateSignature: createDraftSignature,
  } = loadDashboardRecommendationRuntime();
  const signatureFor = (filter) => createDraftSignature('operations', {
    widgets: [],
    layout: [],
    filters: [filter],
    canvasWidthMode: 'stretch',
  });
  const compatibleFilter = {
    id: 'region-filter',
    field: '区域',
    operator: 'equals',
    value: '华东',
    enabled: true,
    sourceTableKey: 'orders',
    sourceWidgetId: 'slicer-a',
    origin: 'interactive-filter',
    targetMode: 'compatible',
  };
  const selectedFilter = {
    ...compatibleFilter,
    targetMode: 'selected',
    targetWidgetIds: ['widget-b', 'widget-a', 'widget-a'],
  };
  const selectedReordered = {
    ...selectedFilter,
    targetWidgetIds: ['widget-a', 'widget-b'],
  };
  const implicitDefaults = {
    id: 'default-filter',
    field: '区域',
    operator: 'equals',
    value: '华东',
    enabled: true,
  };
  const explicitDefaults = {
    ...implicitDefaults,
    sourceTableKey: '',
    sourceWidgetId: '',
    origin: 'filter-center',
    targetMode: 'compatible',
    targetWidgetIds: ['ignored-for-compatible-scope'],
  };
  const compatibleSignature = signatureFor(compatibleFilter);
  if (compatibleSignature === signatureFor(selectedFilter)
    || signatureFor(selectedFilter) !== signatureFor(selectedReordered)
    || signatureFor(implicitDefaults) !== signatureFor(explicitDefaults)
    || compatibleSignature === signatureFor({ ...compatibleFilter, sourceTableKey: 'funds' })
    || compatibleSignature === signatureFor({ ...compatibleFilter, sourceWidgetId: 'slicer-b' })
    || compatibleSignature === signatureFor({ ...compatibleFilter, origin: 'filter-center' })) {
    findings.push({
      rule: 'dashboard-draft-signature-regressed',
      detail: 'Filter scope metadata must dirty the draft and normalized selected targets must remain stable.',
    });
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-draft-signature-not-executable',
    detail: error instanceof Error ? error.message : String(error),
  });
}

try {
  const {
    clearDashboardFieldControlFilter: clearFieldControlFilter,
    getDashboardFieldControlFilter: getFieldControlFilter,
    upsertDashboardFieldControlFilter: upsertFieldControlFilter,
    histogramFilters, replaceChartFilters,
  } = loadDashboardRecommendationRuntime();
  const slicerPayload = {
    tableColumns: { orders: ['区域'], funds: ['区域'] },
    tableData: { orders: [], funds: [] },
    calculatedFields: {},
    config: { navigation: [], tableViews: [], calculatedFields: [] },
  };
  const slicerA = { id: 'slicer-a', type: 'slicer', title: '区域 A', tableKey: 'orders', dimension: '区域' };
  const slicerB = { id: 'slicer-b', type: 'slicer', title: '区域 B', tableKey: 'orders', dimension: '区域' };
  const selectedForB = {
    id: 'selected-b',
    field: '区域',
    operator: 'equals',
    value: '华北',
    enabled: true,
    sourceTableKey: 'orders',
    origin: 'filter-center',
    targetMode: 'selected',
    targetWidgetIds: ['slicer-b'],
  };
  const otherSource = {
    ...selectedForB,
    id: 'funds-region',
    sourceTableKey: 'funds',
    targetMode: 'compatible',
    targetWidgetIds: undefined,
  };
  const middle = histogramFilters('区域', -1, 0, false);
  assert.deepEqual(middle.map(r => [r.operator, r.value]), [['gte', '-1'], ['lt', '0']]);
  const last = histogramFilters('区域', 0, 0.2, true);
  assert.deepEqual(last.map(r => [r.operator, r.value]), [['gte', '0'], ['lte', '0.2']]);
  const firstBin = replaceChartFilters([selectedForB, otherSource], slicerA, middle, 'orders');
  const replaced = replaceChartFilters(firstBin, slicerA, last, 'orders');
  assert.deepEqual(replaced.slice(0, 2), [selectedForB, otherSource]);
  assert.deepEqual(replaced.slice(2).map(r => r.id), last.map(r => r.id));
  assert.ok(replaced.slice(2).every(r => r.sourceTableKey === 'orders' && r.sourceWidgetId === slicerA.id));
  const emptyFilter = upsertFieldControlFilter(slicerPayload, slicerA, [], '区域', 'empty', '');
  assert.equal(emptyFilter[0].operator, 'empty');
  assert.equal(emptyFilter[0].sourceTableKey, 'orders');
  const { formatSlicerSummary } = loadDashboardRecommendationRuntime();
  assert.equal(formatSlicerSummary(emptyFilter[0]), '当前：为空');
  assert.equal(formatSlicerSummary({ ...emptyFilter[0], operator: 'notEmpty' }), '当前：非空');
  assert.deepEqual(clearFieldControlFilter(slicerPayload, slicerA, emptyFilter, '区域'), []);
  const activeForA = getFieldControlFilter(slicerPayload, slicerA, [selectedForB, otherSource], '区域');
  const activeForB = getFieldControlFilter(slicerPayload, slicerB, [selectedForB, otherSource], '区域');
  const emptied = upsertFieldControlFilter(slicerPayload, slicerB, [selectedForB], '区域', 'empty', '', activeForB.id);
  const activeEmpty = getFieldControlFilter(slicerPayload, slicerB, emptied, '区域');
  assert.equal(activeEmpty?.id, selectedForB.id);
  assert.deepEqual(upsertFieldControlFilter(slicerPayload, slicerB, emptied, '区域', 'equals', '华北', activeEmpty.id),
    [{ ...selectedForB, rollingDays: undefined }]);
  const dates = { ...slicerPayload, tableColumns: { orders: ['日期'] } };
  const line = { ...slicerB, id: 'trend', type: 'line', dimension: '日期', timeGrain: 'month' };
  const restricted = upsertFieldControlFilter(dates, { ...slicerA, dimension: '日期' }, [], '日期',
    'between', '["2026-05-15","2026-05-31"]');
  const linked = replaceChartFilters(restricted, line, [{ ...restricted[0], id: 'may', value: '["2026-05-01","2026-05-31"]' }], 'orders');
  assert.deepEqual(linked.slice(0, 1), restricted, 'a chart click must not widen another widget’s date range');
  assert.equal(linked.length, 2);
  assert.equal(linked[1].sourceWidgetId, line.id);
  assert.deepEqual(clearFieldControlFilter(dates, line, linked, '日期'), restricted);
  const afterA = upsertFieldControlFilter(
    slicerPayload,
    slicerA,
    [selectedForB, otherSource],
    '区域',
    'equals',
    '华东',
    activeForA?.id,
  );
  const interactiveForA = afterA.find((filter) => filter.origin === 'interactive-filter');
  const afterAUpdate = upsertFieldControlFilter(
    slicerPayload,
    slicerA,
    afterA,
    '区域',
    'in',
    '["华东","华南"]',
    interactiveForA?.id,
  );
  const afterAClear = clearFieldControlFilter(
    slicerPayload,
    slicerA,
    afterAUpdate,
    '区域',
    interactiveForA?.id,
  );
  const afterStaleClear = clearFieldControlFilter(
    slicerPayload,
    slicerA,
    afterAUpdate,
    '区域',
    'stale-filter-id',
  );
  const selectedUpdated = upsertFieldControlFilter(
    slicerPayload,
    slicerB,
    [selectedForB, otherSource],
    '区域',
    'equals',
    '华南',
    activeForB?.id,
  );
  const updatedSelected = selectedUpdated.find((filter) => filter.id === selectedForB.id);
  if (activeForA !== undefined
    || activeForB?.id !== selectedForB.id
    || afterA.length !== 3
    || !interactiveForA
    || interactiveForA.sourceWidgetId !== slicerA.id
    || interactiveForA.targetMode !== 'compatible'
    || afterAUpdate.find((filter) => filter.id === interactiveForA.id)?.operator !== 'in'
    || afterAUpdate.filter((filter) => filter.id === selectedForB.id || filter.id === otherSource.id).length !== 2
    || afterAClear.length !== 2
    || afterAClear.some((filter) => filter.id === interactiveForA.id)
    || !afterAClear.some((filter) => filter.id === selectedForB.id)
    || !afterAClear.some((filter) => filter.id === otherSource.id)
    || afterStaleClear.length !== afterAUpdate.length
    || updatedSelected?.value !== '华南'
    || updatedSelected?.origin !== selectedForB.origin
    || updatedSelected?.targetMode !== 'selected'
    || JSON.stringify(updatedSelected?.targetWidgetIds) !== JSON.stringify(['slicer-b'])
    || !selectedUpdated.some((filter) => filter.id === otherSource.id)) {
    findings.push({
      rule: 'dashboard-slicer-filter-identity-regressed',
      detail: JSON.stringify({ activeForA, activeForB, afterA, afterAUpdate, afterAClear, afterStaleClear, selectedUpdated }),
    });
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-slicer-filter-identity-not-executable',
    detail: error instanceof Error ? error.message : String(error),
  });
}

try {
  const {
    getDefaultFilterOperatorForField: getDefaultOperator,
    isFilterFieldDateLike: isDateField,
  } = loadDashboardRecommendationRuntime();
  const calculatedDateConfigs = [{
    tableKey: 'orders',
    name: '账期',
    expression: '订单日期',
    valueType: 'date',
    enabled: true,
  }];
  const namedFields = [{ name: 'time_count', valueType: 'number' }, { name: '日期备注', valueType: 'text' }];
  if (namedFields.some(({ name }) => isDateField(name, namedFields))
    || getDefaultOperator('日期备注', [], [], namedFields) !== 'contains'
    || getDefaultOperator('time_count', [], [], namedFields) !== 'between') {
    findings.push({
      rule: 'dashboard-calculated-filter-value-type-regressed',
      detail: 'Declared calculated-field types must take precedence over date-like names.',
    });
  }
  if (!isDateField('账期', calculatedDateConfigs)
    || getDefaultOperator('账期', [], ['账期'], calculatedDateConfigs) !== 'between') {
    findings.push({
      rule: 'dashboard-calculated-date-slicer-inference-regressed',
      detail: 'A calculated date with a neutral field name must use date range semantics.',
    });
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-calculated-date-slicer-inference-not-executable',
    detail: error instanceof Error ? error.message : String(error),
  });
}

try {
  const {
    getMetricColumns: getExportFieldDomain,
    getViewColumns: getExportViewColumns,
    getViewFilters: getExportViewFilters,
    getViewSort: getExportViewSort,
  } = loadDashboardRecommendationRuntime();
  const exportPayload = {
    tableColumns: { orders: ['订单号', '支付金额'] },
    calculatedFields: { orders: ['净销售额'] },
    config: {
      calculatedFields: [
        { tableKey: 'orders', name: '达人昵称', enabled: true },
        { tableKey: 'orders', name: '旧附加字段', enabled: false },
      ],
    },
  };
  const exportFieldDomain = getExportFieldDomain(exportPayload, 'orders');
  const savedView = {
    config: {
      columns: ['订单号', '净销售额', '达人昵称'],
      filters: [{ id: 'creator-filter', field: '达人昵称', operator: 'equals', value: '小王', enabled: true }],
      sort: { field: '净销售额', direction: 'desc' },
    },
  };
  const exportContract = {
    fieldDomain: exportFieldDomain,
    columns: getExportViewColumns(savedView, exportFieldDomain),
    filters: getExportViewFilters(savedView, exportFieldDomain),
    sort: getExportViewSort(savedView, exportFieldDomain),
  };
  const expectedExportContract = {
    fieldDomain: ['订单号', '支付金额', '净销售额', '达人昵称'],
    columns: ['订单号', '净销售额', '达人昵称'],
    filters: [{ id: 'creator-filter', field: '达人昵称', operator: 'equals', value: '小王', enabled: true }],
    sort: [{ field: '净销售额', direction: 'desc' }],
  };
  if (JSON.stringify(exportContract) !== JSON.stringify(expectedExportContract)) {
    findings.push({ rule: 'dashboard-saved-view-export-field-domain-regressed', detail: JSON.stringify(exportContract) });
  }
} catch (error) {
  findings.push({ rule: 'dashboard-saved-view-export-contract-not-executable', detail: error instanceof Error ? error.message : String(error) });
}

try {
  const { buildBusinessAnalysisTemplates, buildWidgetRecommendations: executeRecommendations, getRecommendationColumns } =
    loadDashboardRecommendationRuntime();
  const tableField = (name, type) => ({
    tableKey: 'table_test', name, label: name, type,
    filterable: true, sortable: true, defaultVisible: true, width: null, sort: 0,
  });
  const fieldProfile = (field, options = {}) => ({
    tableKey: 'table_test',
    field,
    rowCount: 100,
    nonEmptyCount: options.nonEmptyCount ?? 100,
    emptyCount: 100 - (options.nonEmptyCount ?? 100),
    emptyRate: (100 - (options.nonEmptyCount ?? 100)) / 100,
    distinctCount: 50,
    groupable: false,
    numericRatio: options.numericRatio ?? 1,
    valueType: options.valueType ?? 'number',
    values: [],
  });
  const recommendationPayload = ({ columns, rows, profiles = [], fields = [], semantics = [], calculatedFields = [], calculatedNames = [] }) => ({
    generatedAt: '',
    summary: { tableCounts: { table_test: 100 } },
    tableData: { table_test: rows },
    tableColumns: { table_test: columns },
    fieldProfiles: { table_test: profiles },
    calculatedFields: { table_test: calculatedNames },
    config: {
      navigation: [{ moduleKey: 'module_test', type: 'table', tableKey: 'table_test', name: '测试表' }],
      tableViews: [], dashboards: [], dashboardModules: [], dashboardState: {},
      tableFields: fields, tableImportPolicies: [], relationships: [], connectors: [], importJobs: [],
      fieldSemantics: semantics,
      calculatedFields,
    },
  });
  const recommendedMeasures = (payload) => executeRecommendations(payload, 'table_test')
    .filter((recommendation) => recommendation.evidence.measure)
    .map((recommendation) => recommendation.evidence.measure);
  const tableSource = { type: 'table', tableKey: 'table_test', name: '测试表' };
  for (const { columns, sources, eligible } of [
    { columns: ['名称'], sources: [], eligible: false },
    { columns: undefined, sources: [tableSource], eligible: false },
    { columns: [], sources: [tableSource], eligible: false },
    { columns: ['名称'], sources: [{ ...tableSource, type: 'view' }], eligible: false },
    { columns: ['名称'], sources: [{ ...tableSource, tableKey: '' }], eligible: false },
    { columns: ['名称'], sources: [tableSource], eligible: true },
    { columns: ['名称'], sources: [tableSource, { ...tableSource, name: '别名' }], eligible: true },
  ]) {
    const payload = recommendationPayload({ columns, rows: [] });
    const tableSources = sources.filter((source) => source.type === 'table' && source.tableKey);
    assert.equal(tableSources.some(({ tableKey }) => getRecommendationColumns(payload, tableKey)?.length), eligible);
    assert.equal(Boolean(buildBusinessAnalysisTemplates(payload, sources).length), eligible);
  }
  const identifierPayload = recommendationPayload({
    columns: ['userid', 'orderid', '订单编号（原始）', 'paid_amount', 'valid_count'],
    rows: Array.from({ length: 70 }, (_, index) => ({
      userid: index + 1,
      orderid: index + 1000,
      '订单编号（原始）': index + 2000,
      paid_amount: index + 10,
      valid_count: index + 2,
    })),
    profiles: ['userid', 'orderid', '订单编号（原始）', 'paid_amount', 'valid_count'].map((field) => fieldProfile(field)),
    fields: ['userid', 'orderid', '订单编号（原始）', 'paid_amount', 'valid_count'].map((field) => tableField(field, 'number')),
  });
  const identifierMeasures = new Set(recommendedMeasures(identifierPayload));
  if (identifierMeasures.has('userid') || identifierMeasures.has('orderid') || identifierMeasures.has('订单编号（原始）')
    || !identifierMeasures.has('paid_amount') || !identifierMeasures.has('valid_count')) {
    findings.push({
      rule: 'dashboard-recommendation-compact-identifier-safety-regressed',
      detail: `Expected userid/orderid to be excluded and paid_amount/valid_count to remain measures; got [${[...identifierMeasures].join(', ')}].`,
    });
  }

  const profilePayload = recommendationPayload({
    columns: ['amount'],
    rows: Array.from({ length: 70 }, () => ({ amount: null })),
    profiles: [fieldProfile('amount', { nonEmptyCount: 0, numericRatio: 0 })],
  });
  const configPayload = recommendationPayload({
    columns: ['configured_amount'],
    rows: Array.from({ length: 70 }, () => ({ configured_amount: null })),
    fields: [tableField('configured_amount', 'number')],
  });
  const semanticPayload = recommendationPayload({
    columns: ['semantic_amount'],
    rows: Array.from({ length: 70 }, () => ({ semantic_amount: null })),
    semantics: [{
      tableKey: 'table_test', tableName: '测试表', field: 'semantic_amount', label: 'semantic_amount',
      role: 'measure', tags: [], usage: {}, confidence: 0.95, source: 'test', note: '', updatedAt: '',
    }],
  });
  const legacyCalculatedPayload = recommendationPayload({
    columns: ['分类'],
    rows: [{ 分类: 'A' }, { 分类: 'B' }],
    profiles: [fieldProfile('旧版计算金额')],
    calculatedNames: ['旧版计算金额'],
    calculatedFields: [{
      fieldKey: 'calc_legacy_amount', tableKey: 'table_test', name: '旧版计算金额', label: '旧版计算金额',
      formulaType: 'expression', formulaText: '[金额]', dependencies: {}, format: {}, enabled: true,
    }],
  });
  for (const [source, payload, expectedMeasure] of [
    ['profile', profilePayload, 'amount'],
    ['config', configPayload, 'configured_amount'],
    ['semantics', semanticPayload, 'semantic_amount'],
    ['legacy-calculated-profile', legacyCalculatedPayload, '旧版计算金额'],
  ]) {
    const recommendation = executeRecommendations(payload, 'table_test')
      .find((item) => item.evidence.measure === expectedMeasure);
    if (!recommendation || recommendation.evidence.confidence !== 'medium') {
      findings.push({
        rule: `dashboard-recommendation-empty-sample-${source}-regressed`,
        detail: `Expected ${source} numeric evidence to retain ${expectedMeasure} with medium confidence when samples are empty.`,
      });
    }
  }

  const unsafePayload = recommendationPayload({
    columns: ['event_date', 'customerid', 'blocked_amount', 'safe_amount'],
    rows: Array.from({ length: 70 }, (_, index) => ({
      event_date: index,
      customerid: index,
      blocked_amount: index,
      safe_amount: index,
    })),
    profiles: ['event_date', 'customerid', 'blocked_amount', 'safe_amount'].map((field) => fieldProfile(field)),
    fields: [
      tableField('event_date', 'date'),
      tableField('customerid', 'number'),
      tableField('blocked_amount', 'number'),
      tableField('safe_amount', 'number'),
    ],
    semantics: [{
      tableKey: 'table_test', tableName: '测试表', field: 'blocked_amount', label: 'blocked_amount',
      role: 'measure', tags: [], usage: { aggregatable: false }, confidence: 0.95, source: 'test', note: '', updatedAt: '',
    }],
  });
  const unsafeMeasures = new Set(recommendedMeasures(unsafePayload));
  if (unsafeMeasures.has('event_date') || unsafeMeasures.has('customerid') || unsafeMeasures.has('blocked_amount')
    || !unsafeMeasures.has('safe_amount')) {
    findings.push({
      rule: 'dashboard-recommendation-unsafe-field-exclusion-regressed',
      detail: `Date, identifier, and aggregatable=false fields must stay excluded; got [${[...unsafeMeasures].join(', ')}].`,
    });
  }

  const aggregationCases = [
    {
      label: 'Chinese ratio field name',
      measure: '退款金额比例',
      expectedAggregation: 'avg',
      payload: recommendationPayload({
        columns: ['退款金额比例'],
        rows: Array.from({ length: 70 }, (_, index) => ({ 退款金额比例: index / 100 })),
        profiles: [fieldProfile('退款金额比例')],
        fields: [tableField('退款金额比例', 'number')],
      }),
    },
    {
      label: 'English rate field name',
      measure: 'refund_rate',
      expectedAggregation: 'avg',
      payload: recommendationPayload({
        columns: ['refund_rate'],
        rows: Array.from({ length: 70 }, (_, index) => ({ refund_rate: index / 100 })),
        profiles: [fieldProfile('refund_rate')],
        fields: [tableField('refund_rate', 'number')],
      }),
    },
    {
      label: 'Percent field type',
      measure: '折扣系数',
      expectedAggregation: 'avg',
      payload: recommendationPayload({
        columns: ['折扣系数'],
        rows: Array.from({ length: 70 }, (_, index) => ({ 折扣系数: index / 100 })),
        profiles: [fieldProfile('折扣系数')],
        fields: [tableField('折扣系数', 'percent')],
      }),
    },
    {
      label: 'Calculated percent format',
      measure: '展示系数',
      expectedAggregation: 'avg',
      payload: recommendationPayload({
        columns: ['分类'],
        rows: [{ 分类: 'A' }, { 分类: 'B' }],
        profiles: [fieldProfile('展示系数', { nonEmptyCount: 0, numericRatio: 0 })],
        calculatedNames: ['展示系数'],
        calculatedFields: [{
          fieldKey: 'calc_percent', tableKey: 'table_test', name: '展示系数', label: '展示系数',
          formulaType: 'expression', formulaText: '[金额]/100', valueType: 'number',
          dependencies: {}, format: { type: 'percent' }, enabled: true,
        }],
      }),
    },
    ...['退款金额', '商品数量'].map((measure) => ({
      label: `Additive field ${measure}`,
      measure,
      expectedAggregation: 'sum',
      payload: recommendationPayload({
        columns: [measure],
        rows: Array.from({ length: 70 }, (_, index) => ({ [measure]: index + 1 })),
        profiles: [fieldProfile(measure)],
        fields: [tableField(measure, 'number')],
      }),
    })),
  ];
  for (const { label, measure, expectedAggregation, payload } of aggregationCases) {
    const recommendation = executeRecommendations(payload, 'table_test')
      .find((item) => item.type === 'metric' && item.evidence.measure === measure);
    const averageExpected = expectedAggregation === 'avg';
    const wordingMatches = recommendation
      && (averageExpected
        ? recommendation.title.includes('平均值') && recommendation.reason.includes('平均')
        : recommendation.title.includes('汇总') && recommendation.reason.includes('总额或总量'));
    const evidenceMatches = recommendation
      && recommendation.evidence.aggregation === expectedAggregation
      && recommendation.preset.aggregation === expectedAggregation
      && (averageExpected ? recommendation.evidence.basis.some((item) => item.includes('平均值聚合')) : true);
    if (!wordingMatches || !evidenceMatches) {
      findings.push({
        rule: 'dashboard-recommendation-measure-aggregation-regressed',
        detail: `${label} should recommend ${measure} with ${expectedAggregation} and matching title/reason/evidence; got ${JSON.stringify(recommendation ?? null)}.`,
      });
    }
  }
} catch (error) {
  findings.push({
    rule: 'dashboard-recommendation-behavior-contract-not-executable',
    detail: `Could not execute dashboard recommendation behavior contract: ${error instanceof Error ? error.message : String(error)}`,
  });
}

requirePattern(
  dashboardEditorText,
  /DashboardGlobalFilterStrip[\s\S]*?from '\.\/DashboardEditorChrome';/,
  'dashboard-quick-filter-import-missing',
  'DashboardEditor should delegate the filter strip to DashboardEditorChrome.',
);
requirePattern(
  dashboardChromeText,
  /export function DashboardGlobalFilterStrip[\s\S]*?<span>筛选中心<\/span>[\s\S]*?applicableFilters\.map/,
  'dashboard-advanced-filter-entry-missing',
  'Dashboard chrome should expose the generic advanced filter entry and render active filter tags.',
);
requirePattern(
  dashboardWidgetCardText,
  /widget\.type === 'slicer'[\s\S]*?sort: \[\{[\s\S]*?getEffectiveWidgetSortBy\(widget\) === 'dimension' \? dimension : '记录数'[\s\S]*?<DashboardSlicerControls/,
  'dashboard-slicer-query-contract-missing',
  'Interactive filters should send the configured database sort and delegate their controls to a bounded module.',
);
requirePattern(
  dashboardSlicerControlsText,
  /<Popover[\s\S]*?contentClassName="slicer-dropdown-popover"[\s\S]*?role="listbox"|role="listbox"[\s\S]*?<Popover/,
  'dashboard-slicer-portaled-listbox-missing',
  'The interactive-filter dropdown should be portaled outside the clipped widget and expose listbox semantics.',
);
requirePattern(
  dashboardSlicerControlsText,
  /const \[rangeDraft, setRangeDraft\][\s\S]*?const applyRange[\s\S]*?onSetFilter\(dimension, 'between'[\s\S]*?应用范围/,
  'dashboard-slicer-range-apply-contract-missing',
  'Range controls should keep a local draft and only refresh dashboard queries after explicit apply.',
);
requirePattern(
  dashboardWidgetCardText,
  /getDashboardFieldControlFilter\(payload, widget, filters, slicerDimension\)[\s\S]*?isFilterFieldDateLike\(slicerDimension, calculatedFieldConfigs\)[\s\S]*?rangeValueType=\{slicerRangeValueType\}[\s\S]*?slicerActiveFilter\?\.id/,
  'dashboard-slicer-filter-identity-or-value-type-missing',
  'Interactive filters must resolve an applicable rule by identity and pass calculated date value types into range controls.',
);
requirePattern(
  dashboardSlicerControlsText,
  /rangeValueType: 'date' \| 'number'[\s\S]*?const temporalField = rangeValueType === 'date'[\s\S]*?type=\{temporalField \? 'date' : 'number'\}/,
  'dashboard-slicer-calculated-date-input-missing',
  'Range controls must use the semantic value type supplied by the widget model instead of guessing from the field name.',
);
forbidPattern(
  dashboardSlicerControlsText,
  /isDateLikeColumn/,
  'dashboard-slicer-name-only-date-inference-returned',
  'Interactive-filter range inputs must not infer calculated date fields from the display name alone.',
);
requirePattern(
  dashboardWidgetDisplayText,
  /label: '日期\/数值范围'[\s\S]*?disabled=\{option\.value === 'range' && !slicerRangeSupported\}[\s\S]*?isIdentifierColumn\(selectedWidget\.dimension\)[\s\S]*?可能是编号，取值很多/,
  'dashboard-slicer-field-safety-missing',
  'Interactive filters should restrict range mode to numeric/date fields and warn for high-cardinality identifiers.',
);
forbidPattern(
  dashboardEditorText,
  /dashboard-tabs|onSelectDashboard|onCreateDashboard/,
  'dashboard-duplicate-navigation-present',
  'DashboardEditor should leave dashboard switching and creation to the asset panel.',
);
forbidPattern(
  stylesText,
  /\.dashboard-tabs\b/,
  'dashboard-duplicate-navigation-styles-present',
  'Removed dashboard navigation should not leave orphaned dashboard-tabs styles.',
);
requirePattern(
  appText,
  /focusWorkspaceActive[\s\S]*?effectiveAssetPanelCollapsed[\s\S]*?workspace-focus-mode/,
  'dashboard-focus-layout-missing',
  'Dashboard editing should auto-collapse the asset panel through a reversible focus layout.',
);
requirePattern(
  dashboardCanvasLifecycleText,
  /readStoredBoolean\('biInspectorPanelCollapsed', true\)[\s\S]*?if \(editMode\) setInspectorCollapsed\(false\)/,
  'dashboard-inspector-focus-default-missing',
  'Dashboard edit mode should automatically open the inspector.',
);
requirePattern(
  dashboardEditorText,
  /onSelect=\{\(target,\s*intent\) => \{[\s\S]*?selectLayoutWidget\(target,\s*intent\);[\s\S]*?setInspectorTab\('properties'\);[\s\S]*?setInspectorCollapsed\(false\);/,
  'dashboard-widget-selection-inspector-refresh-missing',
  'Selecting a widget in edit mode should update the managed layout selection, reopen the inspector, and refresh it to that widget properties.',
);
requirePattern(
  dashboardEditorText,
  /useDashboardCanvasLifecycle\(\{[\s\S]*?activeDashboardKey[\s\S]*?selectedWidgetId[\s\S]*?widgets[\s\S]*?zoom/,
  'dashboard-canvas-lifecycle-hook-missing',
  'DashboardEditor should delegate canvas measurement, selection focus, and inspector preferences to the shared hook.',
);
requirePattern(
  dashboardCanvasLifecycleText,
  /export function useDashboardCanvasLifecycle[\s\S]*?new ResizeObserver[\s\S]*?observer\.disconnect\(\)[\s\S]*?requestAnimationFrame[\s\S]*?cancelAnimationFrame[\s\S]*?writeStoredPreference\('biInspectorPanelWidth'[\s\S]*?writeStoredPreference\('biInspectorPanelCollapsed'/,
  'dashboard-canvas-lifecycle-contract-incomplete',
  'The dashboard canvas lifecycle hook should own measurement, selection focus cleanup, and persisted inspector preferences.',
);
forbidPattern(
  dashboardEditorText,
  /new ResizeObserver|requestAnimationFrame|readStored(?:Boolean|Integer)|writeStoredPreference\('biInspectorPanel/,
  'dashboard-canvas-lifecycle-reinlined',
  'DashboardEditor should not re-inline canvas or inspector lifecycle effects.',
);
requirePattern(
  dashboardEditorText,
  /onDragStop=\{onLayoutCommit\}[\s\S]*?onResizeStop=\{onLayoutCommit\}/,
  'dashboard-layout-user-commit-missing',
  'Dashboard layout changes should be committed only after a user drag or resize.',
);
requirePattern(
  dashboardControllerText,
  /\(nextLayout: Layout\) => setLayout\(\[\.\.\.nextLayout\]\)/,
  'dashboard-layout-controller-incomplete',
  'The dashboard editor controller should own committed drag and resize layout updates.',
);
requirePattern(
  dashboardEditorText,
  /useDashboardWidgetShortcuts\(\{[\s\S]*?editMode:\s*effectiveEditMode,[\s\S]*?widgets,[\s\S]*?pasteWidget,[\s\S]*?removeWidget,[\s\S]*?\}\);/,
  'dashboard-widget-shortcuts-hook-missing',
  'DashboardEditor should delegate global copy, paste, and delete shortcuts to the shared hook.',
);
forbidPattern(
  dashboardEditorText,
  /document\.addEventListener\('keydown'|widgetClipboardRef/,
  'dashboard-widget-shortcuts-reinlined',
  'DashboardEditor should not own the global shortcut listener or clipboard ref after extraction.',
);
requirePattern(
  dashboardShortcutsText,
  /export function useDashboardWidgetShortcuts[\s\S]*?widgetClipboardRef[\s\S]*?key === 'c'[\s\S]*?key === 'v'[\s\S]*?event\.key === 'Delete'[\s\S]*?document\.addEventListener\('keydown', handleWidgetShortcuts\)[\s\S]*?document\.removeEventListener\('keydown', handleWidgetShortcuts\)/,
  'dashboard-widget-shortcuts-contract-incomplete',
  'The dashboard shortcut hook should own the clipboard, key dispatch, and listener cleanup.',
);
forbidPattern(
  dashboardEditorText,
  /onLayoutChange=\{\(nextLayout\) => setLayout/,
  'dashboard-layout-initialization-dirties-draft',
  'Grid initialization must not write layout state and mark an untouched dashboard dirty.',
);
requirePattern(
  stylesText,
  /\.editor-content\.inspector-collapsed[\s\S]*?grid-template-columns:\s*minmax\(0, 1fr\)/,
  'dashboard-focus-css-missing',
  'Collapsed inspector mode should return the full width to the dashboard canvas.',
);
forbidPattern(
  dashboardChromeText,
  /DashboardQuickFilterBar|经营筛选|资金动账|资金下单|订单支付|流量体裁|达人ID|动账方向/,
  'dashboard-business-quick-filters-returned',
  'Dashboard chrome must not reintroduce test-data-specific quick filters.',
);
requirePattern(
  filterPanelText,
  /widgets = \[\][\s\S]*?widgets\.flatMap[\s\S]*?getDashboardWidgetTableKeys\(payload, widget\)[\s\S]*?sourceTableKey[\s\S]*?targetMode[\s\S]*?筛选中心管理当前看板/,
  'dashboard-multi-source-filter-scope-missing',
  'Advanced dashboard filters should derive their field scope from the data sources used by current widgets.',
);
requirePattern(
  filterPanelText,
  /quickDateSourceOptions = filterSourceOptions\.filter[\s\S]*?isFilterFieldDateLike[\s\S]*?quickDateSourceOptions\[0\]\?\.value[\s\S]*?optionList=\{quickDateSourceOptions\}/,
  'dashboard-quick-date-source-fallback-missing',
  'Quick date filters should remain available when the first dashboard source has no temporal field but another source does.',
);
requirePattern(
  filterPanelText,
  /applyQuickDateFilter[\s\S]*?filter\.sourceTableKey === quickDateSourceKey[\s\S]*?filter\.field === selectedQuickDateField[\s\S]*?filter\.operator === 'between'[\s\S]*?filter\.targetMode !== 'selected'/,
  'dashboard-quick-date-selected-scope-not-preserved',
  'Quick date replacement must preserve selected-scope rules for the same source and field.',
);
forbidPattern(
  `${appText}\n${pageActionsText}\n${dashboardApiText}\n${dashboardCreateModelText}\n${dashboardDialogsText}\n${businessDialogText}\n${dashboardEditorText}\n${dashboardInspectorText}\n${agentDashboardExecutorText}`,
  /defaultTableKey|默认数据源|资金优先|set-dashboard-source/,
  'dashboard-default-source-model-returned',
  'Dashboard runtime, dialogs, recommendations, and agent actions must not depend on a dashboard-level default source.',
);
requirePattern(
  dashboardInspectorText,
  /组件数据源[\s\S]*?tableModules\.map[\s\S]*?addWidget\(type, type === 'text' \? \{\} : \{ tableKey: componentTableKey \}\)[\s\S]*?application\/x-widget-source/,
  'dashboard-component-source-selection-missing',
  'Manual and dragged widgets must carry the explicitly selected component data source.',
);
requirePattern(
  dashboardInspectorText,
  /export type InspectorTab = 'components' \| 'properties' \| 'layers' \| 'data'[\s\S]*?\['components', '添加'\],\s*\['properties', '属性'\],\s*\['layers', '图层'\],\s*\['data', '数据'\][\s\S]*?renderTabList\('dashboard-inspector', '仪表盘编辑工具', INSPECTOR_TABS, tab, setTab, 'inspector-tabs'\)/,
  'dashboard-inspector-information-architecture-missing',
  'Dashboard inspector should expose accessible Add, Properties, Layers, and Data workspaces.',
);
requirePattern(
  dashboardInspectorText,
  /slice\(0, 3\)[\s\S]*?slice\(3\)[\s\S]*?生成经营看板[\s\S]*?recommendation-more[\s\S]*?查看其余[\s\S]*?组件库/,
  'dashboard-recommendations-progressive-disclosure-missing',
  'Dashboard Add workspace should lead with three recommendations and disclose the remaining component library progressively.',
);
requirePattern(
  dashboardInspectorText,
  /disabled=\{!tableModules\.some\(\(\{ tableKey \}\) => getRecommendationColumns\(payload, tableKey\)\?\.length\)\}[\s\S]*?onClick=\{\(\) => onCreateBusinessDashboard\(effectiveRecommendationTableKey\)\}/,
  'dashboard-business-template-eligibility-missing',
  'Dashboard Add should check source eligibility and defer template generation to the create action.',
);
forbidPattern(
  dashboardInspectorText,
  /\bbuildBusinessAnalysisTemplates\(/,
  'dashboard-business-template-generated-during-render',
  'Checking whether creation is available must not generate the workspaces templates.',
);
requirePattern(
  dashboardEditorText,
  /const showStarterRecommendations = !widgets\.length && !readOnly;[\s\S]*?showStarterRecommendations \? buildWidgetRecommendations\(/,
  'dashboard-starter-recommendations-run-when-hidden',
  'The empty canvas should generate recommendations only when it can show them.',
);
requirePattern(
  dashboardInspectorText,
  /recommendation\.evidence\.sourceName[\s\S]*?维度：[\s\S]*?指标：[\s\S]*?聚合：[\s\S]*?置信度：/,
  'dashboard-recommendation-evidence-not-visible',
  'Recommendation cards should show source-backed dimension, measure, aggregation, and confidence evidence.',
);
requirePattern(
  `${dashboardEditorText}\n${businessDialogText}`,
  /getAggregationLabel\(recommendation\.evidence\.aggregation\)[\s\S]*?'不聚合'[\s\S]*?getAggregationLabel\(evidence\.aggregation\)[\s\S]*?'不聚合'/,
  'dashboard-recommendation-aggregation-labels-diverged',
  'Empty-canvas and frozen-preview recommendation evidence should distinguish averages, counts, and non-aggregating text components.',
);
forbidPattern(
  dashboardInspectorText,
  /businessAnalysisGroups|analysis-template-groups|analysis-template-card/,
  'dashboard-duplicate-business-template-list-returned',
  'The Add workspace should not repeat recommendations as a second long business-template list.',
);
requirePattern(
  dashboardInspectorText,
  /tab === 'layers'[\s\S]*?onAutoArrangeLayout[\s\S]*?自动排版[\s\S]*?aria-pressed=/,
  'dashboard-layers-workspace-missing',
  'Layer selection and automatic arrangement should live in a dedicated inspector workspace.',
);
requirePattern(
  dashboardInspectorText,
  /selectedWidgetReadsSingleSource[\s\S]*?: selectedWidget \? '' : recommendationDefaultTableKey[\s\S]*?文本组件不读取数据源/,
  'dashboard-text-widget-data-fallback-returned',
  'Text and relationship widgets must not inherit an unrelated single-table field catalog when the Data workspace is opened.',
);
requirePattern(
  dashboardChromeText,
  /label="筛选器"[\s\S]*?label=\{effectiveEditMode \? '预览' : '编辑'\}[\s\S]*?LazyDashboardVersionHistory[\s\S]*?DisclosureMenu[\s\S]*?打开仪表盘更多操作[\s\S]*?刷新数据[\s\S]*?exportLabel[\s\S]*?保存改动/,
  'dashboard-toolbar-priority-order-missing',
  'Dashboard toolbar should keep primary actions visible and place width, refresh, and export in an accessible More menu.',
);
requirePattern(
  dashboardChromeText,
  /exportActionLabel[\s\S]*?exportUnavailableReason[\s\S]*?const exportLabel = exportUnavailableReason \? `\$\{exportActionLabel\}，\$\{exportUnavailableReason\}` : exportActionLabel[\s\S]*?disabled=\{exportingDashboard \|\| Boolean\(exportUnavailableReason\)\}/,
  'dashboard-export-target-feedback-missing',
  'Export must name the selected source detail target and stay disabled with a visible reason when that target cannot be exported.',
);
forbidPattern(dashboardChromeText, /导出仪表盘数据|导出当前组件数据|编辑后选择组件导出/, 'dashboard-export-overclaim-returned', 'A single-table detail export must not be presented as a dashboard or relationship-result export.');
requirePattern(
  dashboardChromeText,
  /dashboardDirty \? 'toolbar-action-button primary dirty' : 'toolbar-action-button saved'[\s\S]*?label=\{dashboardDirty \? '保存改动' : '已保存'\}[\s\S]*?disabled=\{!dashboardDirty\}/,
  'dashboard-clean-save-still-prominent',
  'A clean dashboard should expose a quiet disabled saved state rather than a primary save action.',
);
requirePattern(
  dashboardChromeText,
  /sourceCount\?: number[\s\S]*?resolvedSourceCount[\s\S]*?label: '数据源'[\s\S]*?value: resolvedSourceCount[\s\S]*?sourceDescription/,
  'dashboard-header-source-count-missing',
  'Dashboard summary should report data-source count instead of row counts from one selected source.',
);
requirePattern(
  dashboardEditorText,
  /sourceCount=\{widgetSourceKeys\.length\}[\s\S]*?<DashboardCanvasStatusBar[\s\S]*?selectedWidgetTitle=\{effectiveEditMode \? selectedWidget\?\.title : undefined\}[\s\S]*?selectedSourceName=\{effectiveEditMode[\s\S]*?selectedSourceSummary\.label/,
  'dashboard-status-context-not-wired',
  'Dashboard header and status bar should distinguish dashboard source count from the shared selected-component source description.',
);
requirePattern(
  dashboardChromeText,
  /<span>\{editMode \? '编辑模式' : '预览模式'\}<\/span>[\s\S]*?\{editMode && <span>\{selectedWidgetTitle \? `选中组件：\$\{selectedWidgetTitle\}` : '未选择组件'\}<\/span>\}/,
  'dashboard-preview-selection-status-not-suppressed',
  'Preview mode must not claim that no component is selected when selection is an edit-only concept.',
);
requirePattern(
  dashboardEditorText,
  /getDashboardWidgetSourceSummary\(payload, widget\)\.tableKeys[\s\S]*?referenceSources[\s\S]*?sourceCount=\{widgetSourceKeys\.length\}/,
  'dashboard-relationship-source-count-incomplete',
  'Dashboard source counts must include both sides of relationship widgets, including system reference sources.',
);
forbidPattern(
  dashboardEditorText,
  /<div className="canvas-statusbar">[\s\S]*?saveState\.className/,
  'dashboard-bottom-save-state-duplicated',
  'The bottom status bar should not repeat the primary dashboard save state.',
);
requirePattern(
  dashboardVersionHistoryText,
  /IconHistory, IconRefresh[\s\S]*?看板版本历史[\s\S]*?<IconHistory \/>/,
  'dashboard-version-trigger-icon-ambiguous',
  'The version trigger should use a history icon while its internal refresh action keeps the refresh icon.',
);
requirePattern(
  dashboardEditorText,
  /requestScope=\{getPayloadRequestScope\(payload\)\}/,
  'dashboard-version-scope-not-from-payload',
  'The displayed payload should own the scope for version history.',
);
requirePattern(
  dashboardChromeText,
  /<LazyDashboardVersionHistory\s+key=\{JSON\.stringify\(\[requestScope\?\.userWorkspaceKey, requestScope\?\.workspaceKey, activeDashboardKey\]\)\}[\s\S]*?requestScope=\{requestScope\}/,
  'dashboard-version-panel-identity-incomplete',
  'Version lists and confirmations should retire on a change to either workspace key or dashboard key.',
);
requirePattern(
  dashboardVersionHistoryText,
  /useLayoutEffect\(\(\) => channel\.cancel, \[channel\.cancel\]\)[\s\S]*?channel\.run\(\s*requestScope, \(options\) => fetchDashboardVersions\(dashboardKey, options\)[\s\S]*?channel\.run\(\s*requestScope, \(options\) => previewDashboardRestore\(dashboardKey, version\.id, options\)[\s\S]*?channel\.run\(\s*requestScope, \(options\) => restoreDashboardVersion\(dashboardKey, plan\.versionId, plan\.currentSignature, options\)/,
  'dashboard-version-requests-not-scoped',
  'Version reads and writes should share the displayed scope and retire requests when the panel unmounts.',
);
{
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  const apiSource = ts.createSourceFile(dashboardApiPath, dashboardApiText, ts.ScriptTarget.ES2020, true);
  const methods = apiSource.statements.filter((statement) => ts.isFunctionDeclaration(statement)
    && ['fetchDashboardVersions', 'previewDashboardRestore', 'restoreDashboardVersion'].includes(statement.name?.text));
  assert.equal(methods.length, 3);
  const evaluate = compileTypeScriptFixture(ts, methods.map((method) => method.getText(apiSource)).join('\n'));
  const { signal } = new AbortController();
  const requestScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-b' };
  const options = { signal, requestScope };
  const calls = [];
  const api = evaluate({}, {
    request: async (route, init, _fallback, context) => {
      calls.push([route, init?.signal, context?.scope]);
      return {};
    },
    parseJsonResponse: async (response) => response,
    postJson: async (route, body, sentOptions) => {
      calls.push([route, body, sentOptions]);
      return {};
    },
  });
  await api.fetchDashboardVersions('scope test', options);
  const expectedCurrentSignature = 'a'.repeat(64);
  await api.previewDashboardRestore('scope test', 7, options);
  await api.restoreDashboardVersion('scope test', 7, expectedCurrentSignature, options);
  assert.deepEqual(calls, [
    ['/api/dashboard-versions?dashboardKey=scope%20test', signal, requestScope],
    ['/api/dashboard-versions?dashboardKey=scope%20test&previewVersionId=7', signal, requestScope],
    ['/api/dashboard-versions/restore', { dashboardKey: 'scope test', versionId: 7, expectedCurrentSignature }, options],
  ]);
}
requirePattern(
  dashboardCanvasLifecycleText,
  /INSPECTOR_WIDTH_MIN = 360[\s\S]*?INSPECTOR_WIDTH_DEFAULT = 360[\s\S]*?INSPECTOR_WIDTH_MAX = 520[\s\S]*?readStoredInteger\('biInspectorPanelWidth', INSPECTOR_WIDTH_DEFAULT/,
  'dashboard-inspector-width-contract-missing',
  'Dashboard inspector should default to 360px, retain a 360-520px user preference, and let the editor constrain its rendered width when canvas space is tight.',
);
requirePattern(
  dashboardEditorText,
  /--inspector-panel-width': `clamp\(240px, calc\(100% - 344px\), \$\{inspectorWidth\}px\)`/,
  'dashboard-inspector-canvas-reserve-missing',
  'Dashboard inspector rendering must reserve at least 344px for the canvas at intermediate widths.',
);
requirePattern(
  stylesText,
  /\.editor-content \.inspector-panel\s*\{[\s\S]*?width:\s*100% !important;/,
  'dashboard-inspector-track-fill-missing',
  'Dashboard inspector must fill its already-resolved grid track instead of recalculating the percentage-based width inside the child.',
);
requirePattern(
  dashboardControllerText,
  /exportWidget[\s\S]*?dashboardExportSource\(payload, exportWidget\)[\s\S]*?exportSummary\.exportTableKey[\s\S]*?getWidgetView\(payload, exportWidget\)[\s\S]*?tableKey: exportTableKey/,
  'dashboard-selected-widget-export-scope-missing',
  'Dashboard export must use the explicitly selected exportable widget, including its saved-view context, instead of an implicit first widget or dashboard source.',
);
requirePattern(
  dashboardControllerText,
  /getMetricColumns\(payload, exportTableKey\)[\s\S]*?getViewColumns\(exportView, exportSourceColumns\)[\s\S]*?getViewFilters\(exportView, exportSourceColumns\)[\s\S]*?getViewSort\(exportView, exportSourceColumns\)/,
  'dashboard-saved-view-export-field-domain-missing',
  'Saved-view export must validate columns, filters, and sort against the complete raw-plus-calculated query field domain.',
);
forbidPattern(dashboardEditorText, /widgets\.find\(\(widget\) => widget\.id === selectedWidgetId\) \?\? widgets\[0\]|widgetSourceKeys\.length === 1 \? widgetSourceKeys\[0\]/, 'dashboard-export-silent-fallback-returned', 'Export must not silently fall back to the first widget or sole dashboard table when no explicit component is selected.');
requirePattern(dashboardInspectorText, /getDashboardWidgetSourceSummary\(payload, widget\)\.label[\s\S]*?选中跨表组件[\s\S]*?selectedSourceSummary\.label/, 'dashboard-relationship-source-summary-not-shared', 'Layer and Data workspaces must reuse the same relation name and left-to-right table summary.');
requirePattern(
  dashboardChromeText,
  /<strong>筛选<\/strong>[\s\S]{0,180}<span>筛选中心<\/span>/,
  'dashboard-advanced-filter-preview-entry-missing',
  'Advanced dashboard filters should remain available in both preview and edit modes.',
);

for (const functionName of ['saveDashboardModules', 'createDashboard', 'updateDashboard']) {
  const functionText = dashboardApiText.split(`export function ${functionName}(`)[1]?.split('\nexport ')[0] ?? '';
  requirePattern(
    functionText,
    /options:\s*[^=\n]+ = \{\}[\s\S]*?postJson\([\s\S]*?, (?:\{\s*\.\.\.)?options\b/,
    `${functionName}-api-missing-write-options`,
    `${functionName} should pass its AbortSignal and workspace scope through postJson().`,
  );
}

requirePattern(
  appText,
  /const dashboardDataRequest = useLatestRequest\(\)[\s\S]*?const dashboardActionRequest = useDashboardActionRequest\(\(\) => getPayloadRequestScope\(viewNavigationPayloadRef\.current\)\)[\s\S]*?cancel: cancelDashboardActions,[\s\S]*?isCurrent: isCurrentDashboardActionRequest,[\s\S]*?finish: finishDashboardActionRequest,[\s\S]*?= dashboardActionRequest;[\s\S]*?\] = useMetadataActions\(\{[\s\S]*?dashboardDataRequest,\s*cancelDashboardActions,/,
  'dashboard-action-request-owner-missing',
  'App should keep data and action leases separate and pass the action owner cancellation to metadata refresh.',
);
requirePattern(
  appText + pageActionsText,
  /const businessDashboardBusy = busyAction === 'business';[\s\S]*?busyAction \} = dashboardActionRequest;[\s\S]*?const dashboardDialogBusy = busyAction === 'form';\s*const dashboardDeleteBusy = busyAction === 'delete';/,
  'dashboard-action-busy-consumers-disconnected',
  'Dashboard dialogs should derive their busy flags from the active action.',
);

function createDashboardHookRuntime() {
  const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
  let nextSlot = 0;
  const slots = [];
  const useRef = (initial) => {
    const index = nextSlot++;
    return slots[index] ??= { current: initial };
  };
  const react = {
    useCallback: (callback) => callback,
    useEffect: () => undefined,
    useMemo: (create) => create(),
    useRef,
    useState: (initial) => {
      const slot = useRef(initial);
      return [slot.current, (value) => { slot.current = typeof value === 'function' ? value(slot.current) : value; }];
    },
  };
  function loadModule(text, imports, globals = {}) {
    return compileTypeScriptFixture(ts, text)(imports, globals);
  }
  function loadWorkspaceClient(readScope, sessionStorage) {
    const localStorage = { getItem: (key) => {
      const scope = readScope();
      if (key === 'biActiveUserWorkspaceKey') return scope.userWorkspaceKey;
      if (key === 'biActiveWorkspaceKey') return scope.workspaceKey;
      return null;
    } };
    // Switching pages instantiates a new client. A storage update alone cannot retarget an open document.
    const source = fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceClient.ts'), 'utf8');
    const evaluate = compileTypeScriptFixture(ts, source);
    const history = { state: {}, replaceState(state) { this.state = state; } };
    const open = () => evaluate({}, { window: { localStorage, sessionStorage, history } });
    const client = open();
    const current = () => {
      const scope = readScope();
      history.state = { biScope: [scope.userWorkspaceKey, scope.workspaceKey] };
      return open();
    };
    return { ...client,
      getWorkspaceRequestScope: (input) => current().getWorkspaceRequestScope(input),
      getActiveUserWorkspaceKey: () => current().getActiveUserWorkspaceKey(),
      getActiveWorkspaceKey: () => current().getActiveWorkspaceKey(),
      isCurrentWorkspaceRequestScope: scope => current().isCurrentWorkspaceRequestScope(scope),
    };
  }
  function loadMetadataActionChannel(latestRequest, toast, workspaceClient) {
    return loadModule(
      fs.readFileSync(path.join(projectRoot, 'frontend/src/useMetadataActionChannel.ts'), 'utf8'),
      { react, './useLatestRequest': latestRequest, './workspaceClient': workspaceClient, '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: toast } },
    );
  }
  const beginRender = () => { nextSlot = 0; };
  return { ts, react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender };
}

async function assertMetadataActionChannelLifecycle() {
  const { react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender } = createDashboardHookRuntime();
  const readSource = (name) => fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8');
  const apiErrors = loadModule(readSource('apiErrors.ts'), {});
  const scope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  let selectedScope = scope;
  const workspaceClient = loadWorkspaceClient(() => selectedScope);
  const cancellations = [];
  let nextKey = 0;
  const latestRequest = loadModule(readSource('useLatestRequest.ts'), {
    react,
    './apiErrors': apiErrors,
    './operationApi': {
      createOperationKey: (kind) => kind + '-' + ++nextKey,
      requestOperationCancel: async (key, requestScope) => cancellations.push([key, requestScope]),
    },
    './operationStatus': loadModule(readSource('operationStatus.ts'), {}),
    './workspaceClient': workspaceClient,
  });
  const errors = [];
  const { useMetadataActionChannel } = loadMetadataActionChannel(latestRequest, { error: (message) => errors.push(message) }, workspaceClient);
  const applied = [];
  let busy = false;
  const setBusy = (value) => { busy = value; };
  const apply = (value) => applied.push(value);
  beginRender();
  const channel = useMetadataActionChannel(() => setBusy(false));
  const pending = [];
  const execute = (options) => new Promise((resolve, reject) => pending.push({ ...options, resolve, reject }));
  const old = channel.run(scope, execute, apply, '删除失败', setBusy, false, 'delete', 'item-a');
  const current = channel.run(scope, execute, apply, '保存失败', setBusy);
  assert.equal(pending[0].signal.aborted, true);
  assert.deepEqual(cancellations, [[pending[0].operationKey, scope]]);
  pending[0].resolve('stale');
  assert.equal(await old, false);
  assert.equal(busy, true, 'A stale completion should preserve the current busy indicator.');
  assert.deepEqual(applied, []);
  pending[1].resolve('saved');
  assert.equal(await current, true);
  assert.equal(busy, false);
  assert.deepEqual(applied, ['saved']);

  const unknown = new Error('connection lost');
  const remove = () => channel.run(scope, execute, apply, '删除失败', setBusy, false, 'delete', 'item-a');
  const unknownRemoval = remove();
  pending[2].reject(unknown);
  assert.equal(await unknownRemoval, false);
  assert.match(errors[0], /删除结果尚未确认.*connection lost/);
  const retry = remove();
  assert.equal(pending[3].operationKey, pending[2].operationKey, 'An unknown outcome should keep the operation key.');
  const rejected = new apiErrors.ApiResponseError('validation rejected', '', null, 400, false);
  pending[3].reject(rejected);
  assert.equal(await retry, false);
  assert.equal(errors[1], rejected.message);
  const afterRejection = remove();
  assert.notEqual(pending[4].operationKey, pending[3].operationKey, 'A known rejection should release the operation key.');
  channel.cancel();
  assert.equal(pending[4].signal.aborted, true);
  assert.equal(busy, false);
  pending[4].reject(unknown);
  assert.equal(await afterRejection, false);
  assert.equal(errors.length, 2, 'Cancellation should suppress late rejection feedback.');

  const save = channel.run(scope, execute, apply, '保存失败', undefined, true);
  pending[5].reject(rejected);
  await assert.rejects(save, (error) => error === rejected);
  assert.equal(errors[2], rejected.message);

  for (const selector of ['userWorkspaceKey', 'workspaceKey']) {
    for (const outcome of ['succeeded', 'known-failure', 'unknown']) {
      const settling = remove();
      const request = pending.at(-1);
      assert.equal(request.requestScope, scope);
      selectedScope = { ...scope, [selector]: 'changed' };
      if (outcome === 'succeeded') request.resolve('other-scope receipt');
      else request.reject(outcome === 'known-failure' ? rejected : unknown);
      assert.equal(await settling, false);
      assert.equal(busy, false, 'An out-of-scope receipt still releases its own busy state.');
      assert.equal(errors.length, 3, 'An out-of-scope error is silent.');
      assert.deepEqual(applied, ['saved']);
      assert.equal(await remove(), false, 'A stale action cannot dispatch in the selected workspace.');
      assert.equal(pending.at(-1), request);
      selectedScope = scope;
      const next = remove();
      const sameKey = pending.at(-1).operationKey === request.operationKey;
      assert.equal(sameKey, outcome === 'unknown', 'Stable retry distinguishes an observed stale result from an unknown result.');
      pending.at(-1).resolve('confirmed');
      assert.equal(await next, true);
      applied.pop();
    }
  }
  const cancelAfterScopeChange = channel.run(scope, execute, apply, '删除失败', (busy) => {
    if (busy) selectedScope = { userWorkspaceKey: 'unrelated-user', workspaceKey: 'unrelated-sandbox' };
  }, false, 'delete', 'item-a');
  const running = pending.at(-1);
  assert.equal(running.requestScope, scope);
  channel.cancel();
  assert.deepEqual(cancellations.at(-1), [running.operationKey, scope]);
  running.reject(unknown);
  assert.equal(await cancelAfterScopeChange, false);

  const preview = channel.begin('talent-import-preview', '', scope);
  channel.cancel();
  assert.equal(preview.controller.signal.aborted, true);
  assert.deepEqual(cancellations.at(-1), [preview.operationKey, scope], 'A non-mutation operation must cancel in its explicit scope.');
}

try {
  await assertMetadataActionChannelLifecycle();
} catch (error) {
  findings.push({ rule: 'metadata-action-lifecycle-regressed', detail: String(error) });
}

async function assertScopedMetadataWrites() {
  const { react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender } = createDashboardHookRuntime();
  const load = (name, deps = {}, globals) => loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src', name + '.ts'), 'utf8'), deps, globals);
  const scope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  let selectors = scope;
  const workspaceClient = loadWorkspaceClient(() => selectors, { getItem: (key) => 'synthetic-' + key.split(':').at(-1) });
  const apiErrors = load('apiErrors');
  const operationStatus = load('operationStatus');
  const pending = [];
  const apiClient = load('apiClient', {
    './apiErrors': apiErrors, './apiResponse': load('apiResponse', { './apiErrors': apiErrors, './operationStatus': operationStatus }),
    './workspaceClient': workspaceClient, './tableQueryBatch': {},
  }, { fetch: (url, init) => new Promise((resolve) => pending.push({ url, init, resolve })) });
  const operationApi = load('operationApi', { './apiClient': apiClient, './operationStatus': operationStatus });
  const latestRequest = load('useLatestRequest', {
    react, './apiErrors': apiErrors, './operationStatus': operationStatus, './operationApi': operationApi, './workspaceClient': workspaceClient,
  });
  const feedback = [];
  const toast = { success: (message) => feedback.push(message), error: (message) => feedback.push(message), warning: (message) => feedback.push(message) };
  const channel = loadMetadataActionChannel(latestRequest, toast, workspaceClient);
  const sourceApi = load('sourceApi', { './apiClient': apiClient });
  const metadataImpact = load('metadataImpact', { './dashboardModel': loadDashboardRecommendationRuntime().loadModule('./dashboardModel') });
  const moduleDependencies = {
    './apiErrors': apiErrors, './apiClient': apiClient,
    './workspaceNavigation': load('workspaceNavigation'),
    react, '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: toast },
    './useMetadataActionChannel': channel, './workspaceClient': workspaceClient, './metadataImpact': metadataImpact,
  };
  const { useSourceViewActions } = load('useSourceViewActions', { ...moduleDependencies, './sourceApi': sourceApi, './pivotModel': {} });
  const { useMetadataActions } = load('useMetadataActions', {
    ...moduleDependencies,
    './relationshipApi': load('relationshipApi', { './apiClient': apiClient }),
    './importApi': load('importApi', { './apiClient': apiClient, './importJobStatus': load('importJobStatus', {}) }),
    './api': load('api', Object.fromEntries([
      ['./apiClient', apiClient], ...['dashboard', 'formula', 'import', 'relationship', 'source', 'system', 'workspace'].map((name) => ['./' + name + 'Api', {}]),
    ])),
    './dashboardApi': {},
  });
  const module = { moduleKey: 'module-a', tableKey: 'table-a', name: 'source', type: 'table', sourceRevision: 'synthetic-source-revision' };
  const view = { viewKey: 'view-a', tableKey: 'table-a', moduleKey: module.moduleKey, name: 'view', tagName: '', config: {} };
  const relation = { relationKey: 'relation-a', name: 'relationship', enabled: true,
    leftTableKey: 'table-a', rightTableKey: 'table-b', fieldMappings: [{ leftField: 'id=a', rightField: 'id-b' }], joinType: 'lookup' };
  const job = { jobKey: 'job-a' };
  const connector = { connectorKey: 'connector-a', name: 'connector', capabilities: { executable: true } };
  const makePayload = (requestScope) => ({
    config: { navigation: [module], tableViews: [view], preferenceSettings: { context: requestScope },
      relationships: [relation], dashboardModules: [], dashboards: [], tableFields: [], tableImportPolicies: [] },
    tableColumns: { 'table-a': [] },
  });
  let payload = makePayload(scope);
  const publications = [];
  const noop = () => {};
  const renderOptions = () => ({
    payload, setPayload: (value) => publications.push(value), activeViewKey: view.viewKey,
    activeModuleKey: module.moduleKey, contextTableKey: module.tableKey, setArea: noop,
    setActiveModuleKey: noop, setContextTableKey: noop, setActiveViewKey: noop, dashboardDataRequest: {},
  });
  function render() {
    beginRender();
    const [sourceDialogs, , sourceActions] = useSourceViewActions(renderOptions());
    const [metadataDialogs, , metadataActions] = useMetadataActions(renderOptions());
    const [, setViewDialog, , , , , , setSourceRenameDialog] = sourceDialogs;
    const [, setConnectorActionDialog, , relationshipDeleteDialog, setRelationshipDeleteDialog, relationshipDeleteBusy] = metadataDialogs;
    const [createView, , , , renameView, , saveView, deleteView, submitView, confirmDeleteView,
      renameSource, submitSourceRename, deleteSource, confirmDeleteSource] = sourceActions;
    const [saveRelationship, deleteRelationship, confirmDeleteRelationship, deleteImportJob,
      confirmDeleteImportJob, saveConnector, deleteConnector, syncConnector, confirmConnectorAction] = metadataActions;
    return {
      setViewDialog, setSourceRenameDialog, setConnectorActionDialog,
      relationshipDeleteDialog, setRelationshipDeleteDialog, relationshipDeleteBusy,
      createView, renameView, saveView, deleteView, submitView, confirmDeleteView,
      renameSource, submitSourceRename, deleteSource, confirmDeleteSource,
      saveRelationship, deleteRelationship, confirmDeleteRelationship, deleteImportJob,
      confirmDeleteImportJob, saveConnector, deleteConnector, syncConnector, confirmConnectorAction,
    };
  }
  const rename = (actions, open, setDialog, value) => {
    actions[open](value);
    render()[setDialog]((state) => ({ ...state, name: 'renamed ' + value.name }));
  };
  const writeCases = [
    ['saveViewConfig', null, (actions) => actions.saveView(view, {}), '/api/table-views/view-a'],
    ['createView', (actions) => actions.createView(), (actions) => actions.submitView(), '/api/table-views', true],
    ['renameView', (actions) => rename(actions, 'renameView', 'setViewDialog', view), (actions) => actions.submitView(), '/api/table-views/view-a'],
    ['deleteView', (actions) => actions.deleteView(view), (actions) => actions.confirmDeleteView(), '/api/table-views/view-a'],
    ['renameSource', (actions) => rename(actions, 'renameSource', 'setSourceRenameDialog', module), (actions) => actions.submitSourceRename(), '/api/navigation/module-a'],
    ['deleteSource', (actions) => actions.deleteSource(module), (actions) => actions.confirmDeleteSource(), '/api/navigation/module-a', true],
    ['saveRelationship', null, (actions) => actions.saveRelationship(relation), '/api/relationships', true],
    ['deleteRelationship', (actions) => actions.deleteRelationship(relation), (actions) => actions.confirmDeleteRelationship(), '/api/relationships/relation-a'],
    ['deleteImportJob', (actions) => actions.deleteImportJob(job), (actions) => actions.confirmDeleteImportJob(), '/api/import-jobs/job-a'],
    ['saveConnector', null, (actions) => actions.saveConnector(connector), '/api/connectors'],
    ['deleteConnector', (actions) => actions.deleteConnector(connector), (actions) => actions.confirmConnectorAction(), '/api/connectors/connector-a'],
    ['syncConnector', (actions) => {
      actions.syncConnector(connector);
      render().setConnectorActionDialog((state) => ({ ...state, confirmName: connector.name }));
    }, (actions) => actions.confirmConnectorAction(), '/api/connectors/connector-a/sync', true],
  ];
  for (const [name, open, write, url, stable = false] of writeCases) {
    for (const key of ['userWorkspaceKey', 'workspaceKey']) {
      const switched = { ...scope, [key]: 'other-scope' };
      open?.(render());
      const saving = write(render());
      assert.equal(pending.length, 1, name + ' must dispatch once while current');
      if (name === 'deleteRelationship') assert.equal(render().relationshipDeleteBusy, true);
      const request = pending.shift();
      assert.equal(request.url, url);
      assert.equal(request.init.method, 'POST');
      assert.equal(request.init.headers.get('X-BI-User-Workspace-Key'), scope.userWorkspaceKey);
      assert.equal(request.init.headers.get('X-BI-Workspace-Key'), scope.workspaceKey);
      assert.equal(request.init.headers.get('X-BI-User-Workspace-Token'), 'synthetic-user-a');
      assert.equal(Boolean(request.init.headers.get('X-BI-Operation-Key')), stable);
      assert.ok(request.init.signal instanceof AbortSignal);
      selectors = switched;
      request.resolve(new Response(JSON.stringify(makePayload(scope))));
      await saving;
      if (name === 'deleteRelationship') assert.equal(render().relationshipDeleteBusy, false);
      assert.deepEqual(publications, [], name + ' must not publish old payload after a selector change');
      assert.deepEqual(feedback, [], name + ' must not show old feedback');
      const fromStalePayload = write(render());
      assert.equal(pending.length, 0, name + ' must not dispatch from an old payload');
      await fromStalePayload;
      if (open) {
        payload = makePayload(switched);
        const fromStaleDialog = write(render());
        assert.equal(pending.length, 0, name + ' must not reuse a dialog in a new payload with identical keys');
        await fromStaleDialog;
      }
      selectors = scope;
      payload = makePayload(scope);
    }
  }
  for (const incomplete of [undefined, { key: scope.workspaceKey }]) {
    payload = makePayload(undefined);
    payload.workspace = incomplete;
    const { saveView, saveRelationship } = render();
    const savingView = saveView(view, {});
    const savingRelationship = saveRelationship(relation);
    assert.equal(pending.length, 0, 'An unscoped legacy or malformed payload must not read ambient keys when sending a write.');
    await Promise.all([savingView, savingRelationship]);
  }

  const widget = (moduleKey) => ({ moduleKey, title: moduleKey, dashboardKey: 'dashboard', chartType: 'table',
    config: { dataMode: 'relationship', relationship: relation } });
  for (const [initialWidgets, refresh] of [
    [[widget('original widget')], { dashboardModules: [widget('different widget')] }],
    [[widget('original widget')], { relationships: [{ ...relation, name: 'New name' }] }],
    [[widget('original widget')], { relationships: [{ ...relation, fieldMappings: [{ leftField: 'id', rightField: 'a=id-b' }] }] }],
    [[], { dashboardModules: [widget('new usage')] }],
  ]) {
    payload = makePayload(scope);
    payload.config.dashboardModules = initialWidgets;
    render().deleteRelationship(relation);
    if (initialWidgets.length) {
      render().setRelationshipDeleteDialog((dialog) => ({ ...dialog, confirmName: relation.name }));
    }
    const updated = { ...payload, config: { ...payload.config, ...refresh } };
    payload = updated;
    const staleConfirmation = render().confirmDeleteRelationship();
    assert.equal(pending.length, 0, 'The old confirmation cannot authorize a changed relation or impacted widget.');
    await staleConfirmation;
    const review = render().relationshipDeleteDialog;
    assert.strictEqual(review.confirmName, '');
    assert.equal(review.relationship.name, updated.config.relationships[0].name);
    assert.equal(review.affectedWidgets[0].moduleKey, updated.config.dashboardModules[0].moduleKey);
    const confirmationWithoutName = render().confirmDeleteRelationship();
    assert.equal(pending.length, 0, 'Affected widgets require the current relation name even when the optional name preference is off.');
    await confirmationWithoutName;
    render().setRelationshipDeleteDialog((dialog) => ({ ...dialog, confirmName: review.relationship.name }));
    const deleting = render().confirmDeleteRelationship();
    const request = pending.shift();
    assert.equal(request.url, '/api/relationships/relation-a');
    assert.deepEqual(JSON.parse(request.init.body), {
      action: 'delete', force: true,
      confirmedWidgets: updated.config.dashboardModules.map(({ dashboardKey, moduleKey }) => ({ dashboardKey, moduleKey })),
    });
    assert.equal(request.init.headers.get('X-BI-User-Workspace-Key'), scope.userWorkspaceKey);
    assert.equal(request.init.headers.get('X-BI-Workspace-Key'), scope.workspaceKey);
    request.resolve(Response.json(updated));
    await deleting;
  }

  payload = makePayload(scope);
  render().deleteRelationship(relation);
  payload = structuredClone(payload);
  const deleting = render().confirmDeleteRelationship();
  assert.equal(pending.length, 1, 'An equivalent same-scope refresh may use the existing confirmation.');
  const request = pending.shift();
  assert.deepEqual(JSON.parse(request.init.body), { action: 'delete', force: false, confirmedWidgets: [] });
  request.resolve(Response.json(payload));
  await deleting;

  payload = makePayload(scope);
  render().deleteRelationship(relation);
  payload = { ...payload, config: { ...payload.config, relationships: [] } };
  const confirmationAfterRemoval = render().confirmDeleteRelationship();
  assert.equal(pending.length, 0, 'A relation already missing from the same-scope catalog must not be deleted again.');
  await confirmationAfterRemoval;
  assert.equal(render().relationshipDeleteDialog, null);
}

try {
  await assertScopedMetadataWrites();
} catch (error) {
  findings.push({ rule: 'metadata-write-request-scope', detail: String(error) });
}

async function assertDashboardActionLifecycle() {
  const { ts, react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender } = createDashboardHookRuntime();
  const originalScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  let selectors = originalScope;
  const workspaceClient = loadWorkspaceClient(() => selectors);
  const operationStatus = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/operationStatus.ts'), 'utf8'), {},
  );
  const latestRequest = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useLatestRequest.ts'), 'utf8'),
    { react, './apiErrors': {}, './operationApi': {}, './operationStatus': operationStatus, './workspaceClient': {} },
  );
  const { useDashboardActionRequest } = loadModule(
    fs.readFileSync(dashboardActionRequestPath, 'utf8'),
    { react, './useLatestRequest': latestRequest, './workspaceClient': workspaceClient },
  );
  const refreshedPayload = {
    generatedAt: 'synthetic-dashboard-refresh',
    config: { dashboards: [], navigation: [], tableViews: [] },
  };
  const loadedPayloads = [];
  const hydratedPayloads = [];
  const toasts = [];
  const cancellations = [];
  const pending = [];
  const toast = {
    success: (message) => toasts.push(['success', message]),
    error: (message) => toasts.push(['error', message]),
  };
  const { useMetadataActions } = loadModule(metadataActionsText, {
    './apiErrors': loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'), {}),
    './workspaceNavigation': loadModule(workspaceNavigationText, {}),
    react,
    '@douyinfe/semi-ui/lib/es/toast': toast,
    './api': {},
    './dashboardApi': { fetchDashboardData: ({ signal, scope }) => new Promise((resolve, reject) => {
      assert.equal(signal.aborted, false);
      pending.push({ signal, scope, resolve, reject });
    }) },
    './importApi': {},
    './metadataImpact': {},
    './relationshipApi': {},
    './useMetadataActionChannel': loadMetadataActionChannel(latestRequest, toast, workspaceClient),
    './workspaceClient': workspaceClient,
  });
  function render() {
    beginRender();
    const actions = useDashboardActionRequest();
    const dashboardDataRequest = latestRequest.useLatestRequest();
    const [, [refreshingDashboard, , beginDashboardDataRequest, isCurrentDashboardDataRequest, finishDashboardDataRequest, beginConfigActionRequest], , , [, , refreshDashboard, refreshDashboardDataOnly]] = useMetadataActions({
      dashboardDataRequest,
      cancelDashboardActions: actions.cancel,
      cancelSourceViewActions: () => cancellations.push('source-view'),
      requestDiscardDashboardChanges: (_, action) => action(),
      reconcileDashboardRefresh: (payload) => {
        hydratedPayloads.push(payload);
        return 'applied';
      },
      setDashboardRecommendationTableKey: () => {},
      setPayload: (payload) => loadedPayloads.push(payload),
      setActiveModuleKey: () => {},
      setActiveViewKey: () => {},
    });
    return { actions, refreshingDashboard, beginDashboardDataRequest, isCurrentDashboardDataRequest, finishDashboardDataRequest, beginConfigActionRequest, refreshDashboard, refreshDashboardDataOnly };
  }

  const { actions, beginDashboardDataRequest, beginConfigActionRequest, refreshDashboardDataOnly } = render();
  assert.equal(actions.busyAction, null);
  const data = beginDashboardDataRequest();
  data.controller.signal.addEventListener('abort', () => cancellations.push('data'));
  cancellations.length = 0;
  const form = actions.begin('form');
  assert.equal(render().actions.busyAction, 'form');
  const business = actions.begin('business');
  assert.equal(form.controller.signal.aborted, true);
  actions.finish(form);
  assert.equal(actions.isCurrent(business), true);
  assert.equal(render().actions.busyAction, 'business', 'late form completion must preserve business busy state');

  business.controller.signal.addEventListener('abort', () => cancellations.push('dashboard'));
  const config = beginConfigActionRequest();
  config.controller.signal.addEventListener('abort', () => cancellations.push('config'));
  const refresh = refreshDashboardDataOnly();
  assert.deepEqual(cancellations, ['dashboard', 'source-view', 'config', 'data']);
  pending.shift().resolve(refreshedPayload);
  await refresh;
  assert.equal(business.controller.signal.aborted, true, 'refresh should abort the pending dashboard write');
  assert.equal(render().actions.busyAction, null, 'refresh should clear the canceled action busy state');
  assert.deepEqual(loadedPayloads, [refreshedPayload]);

  const deletion = actions.begin('delete');
  actions.finish(business);
  assert.equal(render().actions.busyAction, 'delete', 'canceled write completion must preserve replacement busy state');
  actions.finish(deletion);
  assert.equal(actions.isCurrent(deletion), false);
  assert.equal(render().actions.busyAction, null);

  const secondForm = actions.begin('form');
  const backgroundWrite = actions.begin();
  assert.equal(secondForm.controller.signal.aborted, true);
  assert.equal(actions.isCurrent(backgroundWrite), true);
  assert.equal(render().actions.busyAction, null, 'draft save and WebAgent writes have no dialog busy indicator');

  assert.equal(render().refreshingDashboard, false);
  render().refreshDashboard();
  assert.equal(render().refreshingDashboard, true);
  const fullToReplace = pending.shift();
  const dataOnlyRefresh = render().refreshDashboardDataOnly();
  assert.equal(fullToReplace.signal.aborted, true);
  assert.equal(render().refreshingDashboard, false, 'a data-only replacement clears the canceled full refresh indicator');
  fullToReplace.resolve(refreshedPayload);
  pending.shift().resolve(refreshedPayload);
  await dataOnlyRefresh;
  assert.equal(render().refreshingDashboard, false);
  assert.deepEqual(hydratedPayloads, []);
  assert.deepEqual(loadedPayloads, [refreshedPayload, refreshedPayload]);
  assert.deepEqual(toasts, []);

  const staleDataOnly = render().refreshDashboardDataOnly();
  const dataOnlyToReplace = pending.shift();
  render().refreshDashboard();
  assert.equal(dataOnlyToReplace.signal.aborted, true);
  dataOnlyToReplace.reject(new Error('superseded data-only refresh'));
  await staleDataOnly;
  assert.equal(render().refreshingDashboard, true, 'stale data-only completion preserves the replacement full refresh indicator');
  pending.shift().resolve(refreshedPayload);
  await new Promise(setImmediate);
  assert.equal(render().refreshingDashboard, false);
  assert.deepEqual(hydratedPayloads, [refreshedPayload]);
  assert.deepEqual(loadedPayloads, [refreshedPayload, refreshedPayload, refreshedPayload]);
  assert.equal(toasts.length, 1);
  assert.equal(toasts[0][0], 'success');

  const failure = new Error('dashboard refresh failed');
  const failingDataOnly = render().refreshDashboardDataOnly();
  pending.shift().reject(failure);
  await assert.rejects(failingDataOnly, (error) => error === failure);
  assert.equal(toasts.length, 1, 'data-only failures are returned to their caller');
  render().refreshDashboard();
  pending.shift().reject(failure);
  await new Promise(setImmediate);
  assert.equal(render().refreshingDashboard, false);
  assert.deepEqual(toasts[1], ['error', failure.message]);

  render().refreshDashboard();
  const fullBeforeBootstrap = pending.shift();
  const bootstrap = render().beginDashboardDataRequest();
  assert.equal(fullBeforeBootstrap.signal.aborted, true);
  assert.equal(render().refreshingDashboard, false, 'bootstrap also clears a superseded full refresh indicator');
  fullBeforeBootstrap.resolve(refreshedPayload);
  await new Promise(setImmediate);
  render().finishDashboardDataRequest(bootstrap);
  assert.deepEqual(hydratedPayloads, [refreshedPayload]);
  assert.equal(toasts.length, 2);

  for (const key of Object.keys(originalScope)) {
    for (const result of ['resolve', 'reject']) {
      const backgroundRefresh = render().refreshDashboardDataOnly();
      const dataOnlyRequest = pending.shift();
      selectors = { ...originalScope, [key]: 'changed' };
      dataOnlyRequest[result](result === 'resolve' ? refreshedPayload : failure);
      await backgroundRefresh;
      assert.equal(loadedPayloads.length, 3, 'A stale data-only response must not publish after changing ' + key);
      assert.deepEqual(dataOnlyRequest.scope, originalScope, 'Data-only refresh pins its dispatch-time scope.');
      selectors = originalScope;

      render().refreshDashboard();
      const fullRequest = pending.shift();
      assert.equal(render().refreshingDashboard, true);
      selectors = { ...originalScope, [key]: 'changed' };
      fullRequest[result](result === 'resolve' ? refreshedPayload : failure);
      await new Promise(setImmediate);
      assert.equal(render().refreshingDashboard, false, 'The finished request owns its indicator even after changing ' + key);
      assert.equal(loadedPayloads.length, 3);
      assert.equal(hydratedPayloads.length, 1, 'A stale full refresh must not reconcile navigation or the draft.');
      assert.equal(toasts.length, 2, 'Stale refresh successes and failures are silent.');
      assert.deepEqual(fullRequest.scope, originalScope, 'Full refresh pins its dispatch-time scope.');
      selectors = originalScope;
    }
  }

  await assertDashboardBootstrapScope({ ts, loadModule, render, workspaceClient, originalScope, select: (scope) => { selectors = scope; } });
}

try {
  await assertDashboardActionLifecycle();
} catch (error) {
  findings.push({ rule: 'dashboard-action-lifecycle-regressed', detail: String(error) });
}

async function assertDashboardBootstrapScope({ ts, loadModule, render, workspaceClient, originalScope, select }) {
  const { ApiResponseError } = loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'), {});
  const file = ts.createSourceFile(appPath, appText, ts.ScriptTarget.ES2020, true);
  const app = file.statements.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === 'App');
  const bootstrap = app.body.statements.filter(ts.isVariableStatement).flatMap((statement) => Array.from(statement.declarationList.declarations))
    .find((declaration) => declaration.name.getText(file) === 'loadWorkspaceBootstrap');
  const functionSource = 'const bootstrap = ' + bootstrap.initializer.arguments[0].getText(file);
  const { outputText } = ts.transpileModule(functionSource, { compilerOptions: { target: ts.ScriptTarget.ES2020 } });
  const buildPending = (queue) => (options) => new Promise((resolve, reject) => queue.push({ options, resolve, reject }));
  const pending = [];
  const registry = [];
  const writes = [];
  const loading = [];
  const denied = new ApiResponseError('synthetic authorization failure', 'WORKSPACE_SCOPE_INVALID', null, 401);
  const record = (name) => (...args) => writes.push([name, ...args]);
  const dependencies = {
    ...render(), ...workspaceClient, ...loadModule(workspaceNavigationText, {}),
    ApiResponseError, WorkspaceSelectorError: class WorkspaceSelectorError extends Error {},
    fetchAppBootstrap: buildPending(pending), fetchUserWorkspaces: buildPending(registry),
    Toast: { error: record('toast') },
    setLoading: (value) => loading.push(value), setLoadError: record('error'), setPayload: record('payload'),
    setWorkspaceAuthRequired: record('auth'), setUserWorkspaceToken: record('token'),
    setUserWorkspaces: record('users'), setWorkspaceSession: record('session'), setWorkspaces: record('workspaces'),
  };
  const run = new Function(...Object.keys(dependencies), outputText + '\nreturn bootstrap;')(...Object.values(dependencies));

  for (const key of Object.keys(originalScope)) {
    for (const result of ['resolve', 'reject']) {
      select(originalScope);
      writes.length = 0;
      loading.length = 0;
      const running = run();
      const request = pending.shift();
      select({ ...originalScope, [key]: 'changed' });
      request[result](result === 'resolve' ? {} : denied);
      await running;
      assert.deepEqual(request.options.scope, originalScope, 'Startup pins its dispatch-time scope.');
      assert.deepEqual(writes, [['error', '']], 'Stale startup has no auth, payload or recovery side effects after changing ' + key);
      assert.deepEqual(loading, [true, false], 'The last startup request releases loading even after changing ' + key);
    }
  }

  select(originalScope);
  writes.length = 0;
  loading.length = 0;
  const recovering = run();
  pending.shift().reject(denied);
  await Promise.resolve();
  assert.deepEqual(writes, [['error', ''], ['token', originalScope.userWorkspaceKey, '']], 'Current startup still begins the existing authorization recovery.');
  assert.equal(registry.length, 1);
  select({ ...originalScope, workspaceKey: 'changed' });
  registry.shift().resolve({ userWorkspaces: [{}] });
  await recovering;
  assert.deepEqual(writes, [['error', ''], ['token', originalScope.userWorkspaceKey, '']], 'A stale recovery must not publish its users, auth screen or error.');
  assert.deepEqual(loading, [true, false]);

  select(originalScope);
  loading.length = 0;
  const replaced = run();
  const replacement = run();
  const [oldRequest, currentRequest] = pending.splice(0);
  assert.equal(oldRequest.options.signal.aborted, true);
  oldRequest.reject(denied);
  await replaced;
  assert.deepEqual(loading, [true, true], 'Superseded startup cannot clear the replacement loading indicator.');
  select({ ...originalScope, userWorkspaceKey: 'changed' });
  currentRequest.reject(denied);
  await replacement;
  assert.deepEqual(loading, [true, true, false]);

  const session = { memberKey: 'mock-viewer', role: 'viewer' };
  const userWorkspaceRegistry = { activeUserWorkspaceKey: originalScope.userWorkspaceKey, userWorkspaces: [{ key: originalScope.userWorkspaceKey }] };
  const workspaceRegistry = { activeUserWorkspaceKey: originalScope.userWorkspaceKey, activeWorkspaceKey: originalScope.workspaceKey, workspaces: [{ key: originalScope.workspaceKey }] };
  const dashboardData = { config: {}, workspace: { key: originalScope.workspaceKey, userWorkspaceKey: originalScope.userWorkspaceKey } };
  const response = { session, userWorkspaceRegistry, workspaceRegistry, dashboardData };

  select(originalScope);
  writes.length = 0;
  loading.length = 0;
  const reconnected = run(true);
  const reconnectRequest = pending.shift();
  assert.deepEqual(reconnectRequest.options.scope, originalScope);
  assert.ok(reconnectRequest.options.signal instanceof AbortSignal);
  reconnectRequest.resolve(response);
  assert.equal(await reconnected, true);
  assert.deepEqual(writes, [
    ['auth', false], ['session', session], ['users', userWorkspaceRegistry.userWorkspaces],
    ['workspaces', workspaceRegistry.workspaces], ['payload', dashboardData],
  ], 'A trusted reconnect publishes session, both registries and payload without resetting navigation or draft.');

  for (const mismatch of [
    { dashboardData: { ...dashboardData, workspace: { ...dashboardData.workspace, key: 'wrong-sandbox' } } },
    { dashboardData: { ...dashboardData, workspace: { ...dashboardData.workspace, userWorkspaceKey: 'wrong-parent' } } },
    { workspaceRegistry: { ...workspaceRegistry, activeWorkspaceKey: 'wrong-sandbox' } },
    { userWorkspaceRegistry: { ...userWorkspaceRegistry, activeUserWorkspaceKey: 'wrong-parent' } },
    { workspaceRegistry: { ...workspaceRegistry, activeUserWorkspaceKey: 'wrong-parent' } },
    { dashboardData: {
      ...dashboardData, workspace: { ...dashboardData.workspace, key: 'wrong-sandbox' },
      config: { preferenceSettings: { context: originalScope } },
    } },
  ]) {
    writes.length = 0;
    const rejected = run(true);
    pending.shift().resolve({ ...response, ...mismatch });
    await assert.rejects(rejected, (error) => error.constructor === Error && /响应与请求作用域不一致/.test(error.message));
    assert.deepEqual(writes, [], 'A mismatched reconnect publishes none of the bootstrap state.');
  }

  for (const axis of Object.keys(originalScope)) {
    for (const result of ['resolve', 'reject']) {
      select(originalScope);
      writes.length = 0;
      const late = run(true);
      select({ ...originalScope, [axis]: 'later-choice' });
      pending.shift()[result](result === 'resolve' ? response : denied);
      assert.equal(await late, false);
      assert.deepEqual(writes, [], 'A superseded reconnect publishes none of the bootstrap state for ' + axis);
    }
  }

  select(originalScope);
  writes.length = 0;
  const firstReconnect = run(true);
  const laterReconnect = run(true);
  const [firstReply, laterReply] = pending.splice(0);
  assert.equal(firstReply.options.signal.aborted, true);
  const editor = { ...session, role: 'editor' };
  laterReply.resolve({ ...response, session: editor });
  firstReply.resolve(response);
  assert.equal(await firstReconnect, false);
  assert.equal(await laterReconnect, true);
  assert.deepEqual(writes.filter(([key]) => key === 'session'), [['session', editor]]);

  writes.length = 0;
  const malformedInitial = run();
  pending.shift().resolve({ ...response, workspaceRegistry: { ...workspaceRegistry, activeUserWorkspaceKey: 'wrong-parent' } });
  await malformedInitial;
  assert.ok(writes.some(([key]) => key === 'toast'));
  assert.ok(writes.every(([key]) => key !== 'token'), 'A malformed response does not trigger credential recovery.');
  assert.equal(registry.length, 0);

  writes.length = 0;
  const unavailable = run(true);
  const networkError = new Error('fixture refresh failed');
  pending.shift().reject(networkError);
  await assert.rejects(unavailable, (error) => error === networkError);
  assert.deepEqual(writes, []);
}

async function assertDashboardReadTransport() {
  const { loadModule } = createDashboardHookRuntime();
  const read = (name) => fs.readFileSync(path.join(projectRoot, 'frontend/src', name + '.ts'), 'utf8');
  const load = (name, imports, globals) => loadModule(read(name), imports, globals);
  const apiErrors = load('apiErrors', {});
  const operationStatus = load('operationStatus', {});
  const apiResponse = load('apiResponse', { './operationStatus': operationStatus, './apiErrors': apiErrors });
  const subsequentScope = { userWorkspaceKey: 'user-b', workspaceKey: 'sandbox-b' };
  const scope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  const workspaceClient = {
    getActiveUserWorkspaceKey: () => subsequentScope.userWorkspaceKey,
    getActiveWorkspaceKey: () => subsequentScope.workspaceKey,
    getUserWorkspaceToken: (key) => 'test-token-for-' + key,
    WorkspaceSelectorError: class WorkspaceSelectorError extends Error {},
  };
  const requests = [];
  const response = { userWorkspaceRegistry: { userWorkspaces: [] }, workspaceRegistry: { workspaces: [] },
    session: { role: 'owner' }, dashboardData: { config: { navigation: [] } } };
  const signal = new AbortController().signal;
  const apiClient = load('apiClient', {
    './apiErrors': apiErrors, './apiResponse': apiResponse, './workspaceClient': workspaceClient, './tableQueryBatch': {},
  }, {
    fetch: async (url, { headers, signal }) => {
      requests.push([url, headers.get('X-BI-User-Workspace-Key'), headers.get('X-BI-Workspace-Key'), headers.get('X-BI-User-Workspace-Token'), signal]);
      return Response.json(response);
    },
  });
  const { fetchAppBootstrap } = load('workspaceApi', { './apiClient': apiClient, './workspaceClient': workspaceClient });
  const { fetchDashboardData } = load('dashboardApi', { './apiClient': apiClient });
  for (const [url, request] of [['/api/app-bootstrap', fetchAppBootstrap], ['/api/dashboard-data', fetchDashboardData]]) {
    await request({ signal, scope });
    assert.deepEqual(requests.pop(), [url, 'user-a', 'sandbox-a', 'test-token-for-user-a', signal]);
    await request({ signal });
    assert.deepEqual(requests.pop(), [url, 'user-b', 'sandbox-b', 'test-token-for-user-b', signal]);
    for (const key of Object.keys(scope)) {
      await assert.rejects(request({ signal, scope: { ...scope, [key]: '' } }), workspaceClient.WorkspaceSelectorError);
      assert.equal(requests.length, 0, 'An invalid captured selector never falls back to a different scope.');
    }
  }
}

try {
  await assertDashboardReadTransport();
} catch (error) {
  findings.push({ rule: 'dashboard-read-scope-transport', detail: String(error) });
}

async function assertScopedDashboardCreation() {
  const { ts, react, loadModule, loadWorkspaceClient, beginRender } = createDashboardHookRuntime();
  const read = (name) => fs.readFileSync(path.join(projectRoot, 'frontend/src', name + '.ts'), 'utf8');
  const load = (name, imports, globals) => loadModule(read(name), imports, globals);
  const originalScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  let selectedScope = originalScope;
  const workspaceClient = loadWorkspaceClient(() => selectedScope, { getItem: (key) => 'test-token-for-' + key.split(':').at(-1) });
  const operationStatus = load('operationStatus', {});
  const apiErrors = load('apiErrors', {});
  const apiResponse = load('apiResponse', { './apiErrors': apiErrors, './operationStatus': operationStatus });
  const pending = [];
  const apiClient = load('apiClient', {
    './apiErrors': apiErrors, './apiResponse': apiResponse, './workspaceClient': workspaceClient, './tableQueryBatch': {},
  }, {
    fetch: (url, { headers, body, signal }) => new Promise((resolve) => {
      pending.push({ url, headers, body: JSON.parse(body), signal, resolve });
    }),
  });
  const dashboardApi = load('dashboardApi', { './apiClient': apiClient });
  const latest = load('useLatestRequest', {
    react, './apiErrors': apiErrors, './operationStatus': operationStatus, './operationApi': {}, './workspaceClient': workspaceClient,
  });
  const { useDashboardActionRequest } = load('useDashboardActionRequest', {
    react, './useLatestRequest': latest, './workspaceClient': workspaceClient,
  });
  const file = ts.createSourceFile(appPath, appText, ts.ScriptTarget.ES2020, true);
  const app = file.statements.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === 'App');
  const declarations = app.body.statements.filter(ts.isFunctionDeclaration);
  const names = ['createDashboard', 'createBusinessDashboard', 'isTemplateCurrent', 'runBusinessDashboardAction'];
  const flow = names.map((name) => declarations.find((statement) => statement.name?.text === name).getText(file)).join('\n');
  const { outputText } = ts.transpileModule(flow, { compilerOptions: { target: ts.ScriptTarget.ES2020 } });
  const source = { key: 'source', name: 'Source', templateRevision: 'rev-source' };
  const payload = {
    generatedAt: 'synthetic', tableData: {}, tableColumns: {},
    workspace: { userWorkspaceKey: originalScope.userWorkspaceKey, key: originalScope.workspaceKey },
    config: { navigation: [], tableViews: [], dashboards: [source],
      dashboardModules: [], tableFields: [], relationships: [], connectors: [], importJobs: [] },
  };
  const contents = { widgets: [{ id: 'widget-a' }], layout: [{ i: 'widget-a' }], filters: [{ id: 'filter-a' }], canvasWidthMode: 'stretch' };
  const preview = { ...contents, name: 'Template', missing: [], sources: [{ tableKey: 'sales', revision: 'sales-rev' }] };
  const createOperationKey = () => 'created-dashboard';
  const events = [];
  const Toast = Object.fromEntries(['success', 'warning', 'error'].map(name => [name, message => events.push([name, message])]));
  const { useDashboardPageActions } = load('useDashboardPageActions', {
    react, './workspaceClient': workspaceClient, './dashboardApi': dashboardApi, './operationApi': { createOperationKey },
    './dashboardModel': { restoreDashboardState: () => contents }, './dashboardCreateModel': { cloneDashboardStateForCopy: () => contents },
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: Toast },
  });
  function useAction(ref = { current: payload }) {
    beginRender();
    return useDashboardActionRequest(() => workspaceClient.getPayloadRequestScope(ref.current));
  }
  function setup(flow, { dirty = false } = {}) {
    selectedScope = originalScope;
    events.length = 0;
    const templateTarget = { current: payload };
    const { beginWrite, isCurrent, finish, canPublish } = useAction(templateTarget);
    const deps = {
      ...workspaceClient, payload, payloadScope: workspaceClient.getPayloadRequestScope(payload), templateTarget,
      activeUserWorkspace: { key: originalScope.userWorkspaceKey }, activeDashboardKey: 'source', dashboardDirty: dirty,
      latestDashboard: { current: ['source', 'draft'] }, draftSignature: 'draft', businessDashboardBusy: false,
      createOperationKey, saveDashboardModules: dashboardApi.saveDashboardModules,
      beginDashboardWrite: beginWrite, canPublishDashboardAction: canPublish,
      isCurrentDashboardActionRequest: isCurrent, finishDashboardActionRequest: finish,
      requestDiscardDashboardChanges: (_, action) => action(),
      setArea: (area) => events.push(['area', area]), setEditMode: (edit) => events.push(['edit', edit]),
      loadDashboardFromPayload: (_, key) => events.push(['payload', key]),
      setPayload: () => events.push(['payload']), Toast,
    };
    const render = () => useDashboardPageActions({
      ...deps, dashboardActionRequest: useAction(templateTarget), requireDeleteNameConfirmation: true,
      getDashboardModuleCounts: () => new Map(), currentDraft: { ...contents, dashboardKey: 'source', signature: 'draft' },
    });
    render().dashboardForm.onClose();
    render().dashboardDelete.onClose();
    deps.setDashboardDialog = render().setDashboardDialog;
    const actions = new Function(...Object.keys(deps), [
      'let businessDashboardDraft, dashboardDiscardDialog;',
      'const setBusinessDashboardDraft = (state) => { businessDashboardDraft = state; };',
      'const setDashboardDiscardDialog = (state) => { dashboardDiscardDialog = state; };',
      outputText,
      'return { createDashboard, createBusinessDashboard, runBusinessDashboardAction,',
      '  getBusinessDraft: () => businessDashboardDraft,',
      '  confirmBusinessDiscard: () => dashboardDiscardDialog.onDiscard() };',
    ].join('\n'))(...Object.values(deps));
    switch (flow) {
      case 'duplicate': render().duplicateDashboard('source'); break;
      case 'create': actions.createDashboard(); break;
      case 'rename': render().renameDashboard('source'); render().dashboardForm.onChange({ name: 'Renamed' }); break;
      case 'delete': render().deleteDashboard('source'); render().dashboardDelete.onChange('Source'); break;
      default: actions.createBusinessDashboard('sales');
    }
    const run = flow === 'delete' ? () => render().dashboardDelete.onConfirm()
      : ['business', 'overwrite'].includes(flow)
        ? () => actions.runBusinessDashboardAction(flow === 'business' ? 'create' : 'overwrite', preview)
        : () => render().dashboardForm.onSubmit();
    return { run, events, setVisiblePayload: value => { templateTarget.current = value; },
      replaceDialog: () => actions.createDashboard({ name: 'Replacement dialog' }),
      getDashboardDialog: () => render().dashboardForm.state, getBusinessDraft: actions.getBusinessDraft,
      confirmBusinessDiscard: actions.confirmBusinessDiscard };
  }
  function verifyScope(request, url) {
    assert.equal(request.url, url);
    assert.equal(request.headers.get('X-BI-User-Workspace-Key'), originalScope.userWorkspaceKey);
    assert.equal(request.headers.get('X-BI-Workspace-Key'), originalScope.workspaceKey);
    assert.equal(request.headers.get('X-BI-User-Workspace-Token'), 'test-token-for-user-a');
    assert.equal(request.headers.get('X-BI-Operation-Key'), null, 'Existing write identity and audit policy stay unchanged.');
  }
  for (const [flow, url, body] of [
    ['create', '/api/dashboards', { name: '新建仪表盘 02' }],
    ['rename', '/api/dashboards/source', { action: 'update', name: 'Renamed', expectedDashboardRevision: source.templateRevision }],
    ['delete', '/api/dashboards/source', { action: 'delete', expectedDashboardRevision: source.templateRevision }],
    ['duplicate', '/api/dashboard-modules', { ...contents, dashboardKey: 'created-dashboard', dashboardName: 'Source - 副本',
      copyIntent: { mode: 'saved', sourceKey: 'source', revision: source.templateRevision, ...originalScope } }],
    ['business', '/api/dashboard-modules', { ...contents, dashboardKey: 'created-dashboard', dashboardName: preview.name,
      templateIntent: { mode: 'create', ...originalScope, revision: '', sources: preview.sources } }],
    ['overwrite', '/api/dashboard-modules', { ...contents, dashboardKey: 'source', dashboardName: source.name,
      templateIntent: { mode: 'overwrite', ...originalScope, revision: source.templateRevision, sources: preview.sources } }],
  ]) {
    const nextKey = ['create', 'duplicate', 'business'].includes(flow) ? 'created-dashboard' : 'source';
    const receipt = { ...payload, createdDashboardKey: 'created-dashboard', savedDashboardKey: nextKey,
      config: { ...payload.config, dashboards: [source, { key: 'created-dashboard', name: 'New' }] } };
    const current = setup(flow);
    const saving = current.run();
    const request = pending.shift();
    verifyScope(request, url);
    assert.deepEqual(request.body, body, flow);
    assert.equal(request.headers.get('X-BI-Request-Key'), flow === 'duplicate' ? nextKey : null);
    request.resolve(Response.json(receipt));
    await saving;
    assert.equal(pending.length, 0, 'The write must be atomic.');
    assert.ok(current.events.some(([event, key]) => event === 'payload' && key === nextKey));
    assert.ok(current.events.some(([event]) => event === 'success'));
    assert.equal(useAction().busyAction, null);
    for (const selector of Object.keys(originalScope)) {
      const other = { ...originalScope, [selector]: 'changed' };
      for (const fail of [false, true]) {
        const stale = setup(flow);
        const running = stale.run();
        const request = pending.shift();
        verifyScope(request, url);
        selectedScope = other;
        stale.replaceDialog();
        const replacement = stale.getDashboardDialog();
        assert.equal(replacement.name, 'Replacement dialog');
        request.resolve(fail ? Response.json({ error: 'fixture error' }, { status: 409 }) : Response.json(receipt));
        await running;
        assert.deepEqual(stale.events, [], flow + ' must suppress results from the old selection');
        assert.equal(stale.getDashboardDialog(), replacement, 'A stale result must leave the replacement dialog open.');
        assert.equal(useAction().busyAction, null);
      }
      const retained = setup(flow);
      selectedScope = other;
      const dispatch = retained.run();
      assert.equal(pending.length, 0, flow + ' cannot dispatch from an old dialog');
      await dispatch;
      selectedScope = originalScope;
      retained.setVisiblePayload({ ...payload, workspace: undefined, config: { ...payload.config, preferenceSettings: { context: other } } });
      const foreignPayload = retained.run();
      assert.equal(pending.length, 0, flow + ' cannot mix its prepared scope with a different visible payload');
      await foreignPayload;
    }

    if (url === '/api/dashboard-modules') {
      for (const wrong of [{ savedDashboardKey: undefined }, { savedDashboardKey: 'different' }, { config: { ...payload.config, dashboards: [] } }]) {
        const noId = setup(flow);
        const missingId = noId.run();
        pending.shift().resolve(Response.json({ ...receipt, ...wrong }));
        await missingId;
        assert.equal(pending.length, 0, 'An invalid receipt cannot trigger a second write.');
        assert.deepEqual(noId.events.map(([event]) => event), ['error']);
      }
    }
    const canceled = setup(flow);
    const superseded = canceled.run();
    const first = pending.shift();
    const replacementOwner = useAction();
    const replacement = replacementOwner.begin('delete');
    assert.equal(first.signal.aborted, true);
    first.resolve(Response.json(receipt));
    await superseded;
    assert.equal(pending.length, 0);
    assert.deepEqual(canceled.events, []);
    assert.equal(useAction().busyAction, 'delete', 'An old finally may not clear the replacement busy indicator.');
    replacementOwner.finish(replacement);
  }

  for (const flow of ['business', 'overwrite']) {
    for (const dashboards of [[{ key: 'other', name: 'Another dashboard' }], [{ ...source, name: 'Renamed independently' }]]) {
      const target = setup(flow, { dirty: true });
      const frozenDraft = target.getBusinessDraft();
      await target.run();
      assert.equal(pending.length, 0, 'A dirty dashboard requires confirmation before saving.');
      assert.strictEqual(target.getBusinessDraft(), frozenDraft, 'Opening confirmation preserves the frozen template preview.');
      target.setVisiblePayload({ ...payload, config: { ...payload.config, dashboards } });
      target.confirmBusinessDiscard();
      assert.equal(pending.length, 0, 'A removed or renamed dashboard invalidates the prior preview.');
      assert.strictEqual(target.getBusinessDraft(), frozenDraft);
      assert.equal(useAction().busyAction, null);
    }
  }
}

try {
  await assertScopedDashboardCreation();
} catch (error) {
  findings.push({ rule: 'dashboard-atomic-write-workspace-scope', detail: String(error) });
}

async function assertDashboardRefreshNavigation() {
  const { react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender } = createDashboardHookRuntime();
  const workspaceClient = loadWorkspaceClient(() => ({ userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' }));
  const dashboardModel = loadDashboardRecommendationRuntime();
  const operationStatus = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/operationStatus.ts'), 'utf8'), {},
  );
  const latestRequest = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useLatestRequest.ts'), 'utf8'),
    { react, './apiErrors': {}, './operationApi': {}, './operationStatus': operationStatus, './workspaceClient': {} },
  );
  const { useDashboardDraft } = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardDraft.ts'), 'utf8'),
    { react, './dashboardLayout': dashboardModel, './dashboardModel': dashboardModel, './workspaceClient': workspaceClient },
  );
  const pending = [];
  const warnings = [];
  const outcomes = [];
  const toast = {
    success: () => {},
    warning: (message) => warnings.push(message),
    error: (message) => assert.fail(message),
  };
  const { useMetadataActions } = loadModule(metadataActionsText, {
    './apiErrors': loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiErrors.ts'), 'utf8'), {}),
    './workspaceNavigation': loadModule(workspaceNavigationText, {}),
    react,
    '@douyinfe/semi-ui/lib/es/toast': toast,
    './api': {},
    './dashboardApi': { fetchDashboardData: () => new Promise((resolve) => pending.push(resolve)) },
    './importApi': {},
    './metadataImpact': {},
    './relationshipApi': {},
    './useMetadataActionChannel': loadMetadataActionChannel(latestRequest, toast, workspaceClient),
    './workspaceClient': workspaceClient,
  });
  const makePayload = (keys) => ({ config: {
    dashboards: keys.map((key) => ({ key, name: key })),
    navigation: keys.map((key) => ({ type: 'table', moduleKey: 'module-' + key, tableKey: 'table-' + key })),
    tableViews: keys.map((key) => ({ viewKey: 'view-' + key })),
    dashboardModules: [],
  } });
  let payload = makePayload(['a', 'b', 'c']);
  let activeModuleKey = 'module-a';
  let activeViewKey = 'view-a';
  const setKey = (current, update) => typeof update === 'function' ? update(current) : update;
  function render() {
    beginRender();
    const owner = useDashboardDraft('a');
    const dashboardDataRequest = latestRequest.useLatestRequest();
    const [, [refreshingDashboard], , , [, , refreshDashboard]] = useMetadataActions({
      payload, activeDashboardKey: owner.draft.dashboardKey,
      dashboardDataRequest, cancelDashboardActions: () => {}, cancelSourceViewActions: () => {},
      requestDiscardDashboardChanges: (_, action) => action(),
      setActiveModuleKey: (update) => { activeModuleKey = setKey(activeModuleKey, update); },
      setActiveViewKey: (update) => { activeViewKey = setKey(activeViewKey, update); },
      setPayload: (next) => { payload = next; },
      setDashboardRecommendationTableKey: () => {},
      loadDashboardFromPayload: (next, key) => {
        payload = next;
        owner.applyDashboardState(next, key);
      },
      reconcileDashboardRefresh: (next) => {
        const outcome = owner.reconcileDashboardRefresh(next);
        outcomes.push(outcome);
        return outcome;
      },
    });
    return { ...owner, refreshingDashboard, refreshDashboard };
  }

  function select(key) {
    render().applyDashboardState(payload, key);
    activeModuleKey = 'module-' + key;
    activeViewKey = 'view-' + key;
    render();
  }
  const selection = () => [render().draft.dashboardKey, activeModuleKey, activeViewKey];
  async function complete(keys) {
    assert.equal(render().refreshingDashboard, true);
    const response = makePayload(keys);
    pending.shift()(response);
    await new Promise(setImmediate);
    assert.equal(render().refreshingDashboard, false);
    return response;
  }

  select('a');
  render().refreshDashboard();
  assert.equal(await complete(['a', 'b', 'c']), payload);
  assert.deepEqual(selection(), ['a', 'module-a', 'view-a']);
  assert.equal(outcomes.at(-1), 'applied');

  // A delayed refresh for A must never replace a newer selection B. A fresh request
  // from B can reconcile its own catalog, including fallback when B is gone.
  for (const keys of [['a', 'c', 'b'], ['c', 'b'], ['a', 'c']]) {
    select('a');
    render().refreshDashboard();
    select('b');
    const previous = payload;
    const dispatchCount = outcomes.length;
    await complete(keys);
    assert.equal(payload, previous);
    assert.equal(outcomes.length, dispatchCount);
    assert.deepEqual(selection(), ['b', 'module-b', 'view-b']);
  }
  assert.equal(warnings.length, 3);
  warnings.length = 0;
  render().refreshDashboard();
  assert.equal(await complete(['a', 'c', 'b']), payload);
  assert.deepEqual(selection(), ['b', 'module-b', 'view-b']);
  assert.equal(outcomes.at(-1), 'applied');
  render().refreshDashboard();
  assert.equal(await complete(['c', 'b']), payload);
  assert.deepEqual(selection(), ['b', 'module-b', 'view-b']);
  render().refreshDashboard();
  assert.equal(await complete(['a', 'c']), payload);
  assert.deepEqual(selection(), ['a', 'module-a', 'view-a']);

  render().refreshDashboard();
  render().setCanvasWidthMode('center');
  assert.equal(render().dashboardDirty, true);
  assert.equal(await complete(['a', 'c']), payload);
  assert.equal(outcomes.at(-1), 'preserved');
  assert.equal(render().draft.canvasWidthMode, 'center');
  assert.equal(render().dashboardDirty, true);

  select('a');
  render().refreshDashboard();
  render().setCanvasWidthMode('center');
  const lastPayload = payload;
  await complete(['c']);
  assert.equal(outcomes.at(-1), 'blocked');
  assert.equal(warnings.length, 1);
  assert.equal(payload, lastPayload);
  assert.deepEqual(selection(), ['a', 'module-a', 'view-a']);
  assert.equal(render().dashboardDirty, true);

  select('a');
  render().refreshDashboard();
  assert.equal(await complete([]), payload);
  assert.deepEqual(selection(), ['', '', '']);
  assert.equal(outcomes.at(-1), 'applied');
}

try {
  await assertDashboardRefreshNavigation();
} catch (error) {
  findings.push({ rule: 'dashboard-refresh-overrides-current-navigation-or-draft', detail: String(error) });
}

async function assertViewSaveKeepsCurrentNavigation() {
  const { react, loadModule, loadWorkspaceClient, loadMetadataActionChannel, beginRender } = createDashboardHookRuntime();
  const workspaceClient = loadWorkspaceClient(() => ({ userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' }));
  const operationStatus = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/operationStatus.ts'), 'utf8'), {},
  );
  const latestRequest = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useLatestRequest.ts'), 'utf8'),
    { react, './apiErrors': { ApiResponseError: Error }, './operationApi': {}, './operationStatus': operationStatus, './workspaceClient': {} },
  );
  const pending = [];
  const toasts = [];
  const toast = { success: (message) => toasts.push(message), error: (message) => assert.fail(message) };
  const { useSourceViewActions } = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useSourceViewActions.ts'), 'utf8'),
    {
      './workspaceNavigation': loadModule(workspaceNavigationText, {}),
      react,
      '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: toast },
      './apiClient': { ApiResponseError: Error },
      './sourceApi': { updateTableView: (view, body, { signal }) => new Promise((resolve) => {
        pending.push({ view, body, signal, resolve });
      }) },
      './metadataImpact': {},
      './useMetadataActionChannel': loadMetadataActionChannel(latestRequest, toast, workspaceClient),
      './workspaceClient': workspaceClient,
      './pivotModel': {},
    },
  );
  const view = { viewKey: 'fixture-view', name: 'Saved view', config: { columns: ['amount'] } };
  let payload = { workspace: { userWorkspaceKey: 'user-a', key: 'sandbox-a' }, config: { navigation: [], tableViews: [view] } };
  let activeViewKey = view.viewKey;
  let area = 'views';
  beginRender();
  const [, , [, , , , , , saveViewConfig]] = useSourceViewActions({
    payload, activeViewKey, activeModuleKey: '', contextTableKey: '',
    setPayload: (next) => { payload = next; },
    setArea: (next) => { area = next; },
    setActiveViewKey: (next) => { activeViewKey = next; },
  });
  const config = { ...view.config, search: 'fixture query' };
  const save = saveViewConfig(view, config);
  assert.equal(pending.length, 1);
  assert.equal(pending[0].view, view);
  assert.deepEqual(pending[0].body, { action: 'update', config });

  activeViewKey = 'another-view';
  area = 'sources';
  assert.equal(pending[0].signal.aborted, false);
  const response = { config: { navigation: [], tableViews: [{ ...view, config }] }, updatedViewKey: view.viewKey };
  pending[0].resolve(response);
  await save;
  assert.equal(payload, response, 'A completed save still publishes saved data');
  assert.equal(toasts.length, 1, 'A completed save still reports success');
  assert.equal(activeViewKey, 'another-view', 'A view save preserves the later view selection');
  assert.equal(area, 'sources', 'A view save preserves the later section');
}

try {
  await assertViewSaveKeepsCurrentNavigation();
} catch (error) {
  findings.push({ rule: 'view-save-overrides-current-navigation', detail: String(error) });
}

async function assertSavedViewNavigation() {
  const { ts, loadModule, loadWorkspaceClient } = createDashboardHookRuntime();
  const navigation = loadModule(workspaceNavigationText, {});
  const { readAppRoute } = loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/appRoute.ts'), 'utf8'), {
    './workspaceNavigation': navigation,
  });
  const appFile = ts.createSourceFile(appPath, appText, ts.ScriptTarget.ES2020, true);
  const app = appFile.statements.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === 'App');
  const statements = Array.from(app.body.statements);
  const declarations = statements.filter(ts.isVariableStatement).flatMap((statement) => Array.from(statement.declarationList.declarations));
  const bootstrap = declarations.find((declaration) => declaration.name.getText(appFile) === 'loadWorkspaceBootstrap');
  const selection = declarations.find((declaration) => declaration.name.getText(appFile) === 'applyViewSelection');
  const routeSync = statements.find((statement) => ts.isExpressionStatement(statement)
    && ts.isCallExpression(statement.expression) && statement.expression.expression.getText(appFile) === 'useAppRouteSync');
  const history = routeSync.expression.arguments[0].properties.find((property) => property.name?.getText(appFile) === 'onApplyRoute');
  const flow = [
    ...(selection ? ['const ' + selection.getText(appFile)] : []),
    'const bootstrap = ' + bootstrap.initializer.arguments[0].getText(appFile),
    'const history = ' + history.initializer.getText(appFile),
    ...['canSwitchPanel', 'selectDashboard', 'openDashboardWidget', 'selectView', 'requestDiscardDashboardChanges', 'confirmDiscardDashboardDraft'].map((name) => statements.find(
      (statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === name,
    ).getText(appFile)),
  ].join('\n');
  const { outputText } = ts.transpileModule(flow, { compilerOptions: { target: ts.ScriptTarget.ES2020 } });
  const bind = new Function('dependencies', [
    'const { area, payload, payloadScope, panel, activeDashboardKey, matchesDashboardPayloadScope, dashboardDirty, tableImportExitBlocked, userPreferences, viewNavigationPayloadRef, Toast, useCallback,',
    '  setArea, setPanel, setEditMode, setSelectedWidgetId, setActiveViewKey, setActiveModuleKey, setActiveTableContextKey, loadDashboardFromPayload,',
    '  isWorkspaceTableModule, readAppRoute, beginDashboardDataRequest, finishDashboardDataRequest, isCurrentDashboardDataRequest, fetchAppBootstrap,',
    '  setLoading, setLoadError, setWorkspaceAuthRequired, setWorkspaceSession, setUserWorkspaces, getActiveUserWorkspaceKey,',
    '  acceptWorkspaceScope, getActiveWorkspaceKey, getWorkspaceRequestScope, isCurrentWorkspaceRequestScope, hasSameScope, getPayloadRequestScope, WorkspaceSelectorError, setWorkspaces, setPayload, restoreDashboardState, applyDashboardState, persistDashboardDraft } = dependencies;',
    'let dashboardDiscardDialog = null;',
    'const setDashboardDiscardDialog = (dialog) => { dashboardDiscardDialog = dialog; };',
    outputText,
    'return { bootstrap, history, selectDashboard, openDashboardWidget, selectView, requestDiscardDashboardChanges, confirmDiscardDashboardDraft };',
  ].join('\n'));

  const table = (key) => ({ type: 'table', tableKey: 'table-' + key, moduleKey: 'module-' + key });
  const viewA = { ...table('a'), viewKey: 'view-a' };
  const viewB = { ...table('b'), viewKey: 'view-b' };
  const viewMoved = { ...table('c'), viewKey: 'view-b' };
  const workspace = { userWorkspaceKey: 'user-a', key: 'workspace-a' };
  const scope = { userWorkspaceKey: workspace.userWorkspaceKey, workspaceKey: workspace.key };
  const payload = { workspace, config: { navigation: [table('a'), table('b')], tableViews: [viewA, viewB], dashboards: [], dashboardModules: [] } };
  const movedPayload = { config: { ...payload.config, preferenceSettings: { context: scope }, tableViews: [viewA, viewMoved], navigation: [
    table('a'), { ...table('c'), moduleKey: 'same-table-module' }, table('c'),
  ] } };
  const removedPayload = { config: { ...payload.config, tableViews: [viewA] } };
  const route = (query) => readAppRoute('https://synthetic.invalid/?' + query);
  assert.deepEqual(route('area=sources&source=%20module-a%20&dashboard=%20dashboard-a&view=view-b%20&panel=workspaceRecovery'), {
    area: 'sources', moduleKey: 'module-a', dashboardKey: 'dashboard-a', viewKey: 'view-b', panel: 'workspaceRecovery',
  });
  for (const unknown of ['__proto__', 'constructor', 'toString', 'hasOwnProperty', 'sources%20']) {
    assert.equal(route(`area=${unknown}`).area, 'workflow');
    assert.equal(route(`panel=${unknown}`).panel, null);
  }
  const targetRoute = route('area=views&view=view-b');
  const noop = () => undefined;
  const selectedViewB = ['views', 'view-b', 'module-b', 'table-b'];
  const movedViewB = ['views', 'view-b', 'same-table-module', 'table-c'];
  function setup({ area = 'views', panel = null, blocked = false, dirty = false, autoSave = false, bootstrapRoute = targetRoute, data = payload } = {}) {
    const state = { area, panel, view: 'view-a', module: 'module-a', table: 'table-a', restored: 0 };
    const selectors = { ...workspace };
    const ref = { current: data };
    const warnings = [];
    let finishSave;
    const pendingSave = new Promise((resolve) => { finishSave = resolve; });
    const workspaceClient = loadWorkspaceClient(() => ({ userWorkspaceKey: selectors.userWorkspaceKey, workspaceKey: selectors.key }));
    const actions = bind({
      area, panel, payload: data, payloadScope: workspaceClient.getPayloadRequestScope(data), activeDashboardKey: 'dashboard-a', dashboardDirty: dirty, tableImportExitBlocked: blocked, userPreferences: { autoSaveDashboardOnSwitch: autoSave },
      viewNavigationPayloadRef: ref, Toast: { warning: (message) => warnings.push(message), success: noop }, useCallback: (callback) => callback,
      setArea: (area) => { state.area = area; }, setPanel: (panel) => { state.panel = panel; },
      setActiveViewKey: (view) => { state.view = view; }, setActiveModuleKey: (module) => { state.module = module; },
      setActiveTableContextKey: (table) => { state.table = table; }, setEditMode: noop,
      setSelectedWidgetId: (id) => { state.selectedWidget = id; },
      loadDashboardFromPayload: (data, key) => { state.loadedDashboard = { data, key }; },
      isWorkspaceTableModule: navigation.isWorkspaceTableModule,
      readAppRoute: () => bootstrapRoute, beginDashboardDataRequest: () => ({
        controller: new AbortController(), scope: { userWorkspaceKey: selectors.userWorkspaceKey, workspaceKey: selectors.key },
      }),
      isCurrentDashboardDataRequest: () => true, finishDashboardDataRequest: noop,
      fetchAppBootstrap: async () => ({
        userWorkspaceRegistry: { userWorkspaces: [], activeUserWorkspaceKey: selectors.userWorkspaceKey },
        workspaceRegistry: { workspaces: [], activeUserWorkspaceKey: selectors.userWorkspaceKey, activeWorkspaceKey: selectors.key }, session: {}, dashboardData: data,
      }),
      ...workspaceClient,
      matchesDashboardPayloadScope: (scope) => workspaceClient.hasSameScope(scope, workspaceClient.getPayloadRequestScope(ref.current))
        && workspaceClient.isCurrentWorkspaceRequestScope(scope),
      setLoading: noop, setLoadError: noop, setWorkspaceAuthRequired: noop, setWorkspaceSession: noop,
      setUserWorkspaces: noop, setWorkspaces: noop, setPayload: noop, restoreDashboardState: noop,
      applyDashboardState: (data, _key, preserveSelection) => {
        if (preserveSelection) { state.restored++; state.restoredPayload = data; }
      },
      persistDashboardDraft: () => { state.saved = true; return pendingSave; },
    });
    return { actions, state, ref, warnings, selectors, finishSave, selection: () => [state.area, state.view, state.module, state.table] };
  }

  const sidebar = setup();
  sidebar.actions.selectView(viewB);
  assert.deepEqual(sidebar.selection(), selectedViewB, 'Sidebar selects the saved view and its source.');
  const startup = setup();
  await startup.actions.bootstrap();
  assert.deepEqual(startup.selection(), selectedViewB, 'Startup resolves the source from the saved view in the URL.');
  const historyState = setup();
  historyState.actions.history(targetRoute);
  assert.deepEqual(historyState.selection(), selectedViewB, 'Browser history matches the sidebar and startup selection.');

  const fallback = setup({ bootstrapRoute: route('area=views&view=missing'), data: { ...payload, config: { ...payload.config, tableViews: [viewB, viewA] } } });
  await fallback.actions.bootstrap();
  assert.deepEqual(fallback.selection(), selectedViewB, 'Startup falls back to the first saved view and its source.');
  const sourceRoute = route('area=sources&source=module-a&view=view-b');
  const startupSource = setup({ bootstrapRoute: sourceRoute });
  await startupSource.actions.bootstrap();
  assert.deepEqual(startupSource.selection(), ['sources', 'view-b', 'module-a', 'table-a'], 'A source URL with a view parameter still opens its source at startup.');
  const invalid = setup();
  invalid.actions.history(route('area=views&view=missing&source=module-b'));
  assert.deepEqual(invalid.selection(), ['views', 'view-a', 'module-b', 'table-b'], 'An invalid history view preserves its previous fallback.');
  invalid.actions.history(route('area=views'));
  assert.deepEqual(invalid.selection(), ['views', 'view-a', 'module-b', 'table-b'], 'History without a view key leaves selection unchanged.');
  invalid.actions.history(sourceRoute);
  assert.deepEqual(invalid.selection(), ['sources', 'view-b', 'module-a', 'table-a'], 'A source URL with a view parameter still selects its source.');

  const importPending = setup({ panel: 'tableImport', blocked: true });
  importPending.actions.history(targetRoute);
  assert.deepEqual(importPending.selection(), ['views', 'view-a', 'module-a', 'table-a'], 'A busy import blocks history navigation that would close its panel.');
  assert.equal(importPending.state.panel, 'tableImport');
  assert.equal(importPending.warnings.length, 1);
  importPending.actions.history(route('area=views&view=view-b&panel=tableImport'));
  assert.deepEqual(importPending.selection(), ['views', 'view-a', 'module-a', 'table-a'], 'History cannot retarget a busy import by retaining its panel.');
  assert.equal(importPending.warnings.length, 2);

  const saveAndSwitch = setup({ area: 'dashboards', dirty: true, autoSave: true });
  saveAndSwitch.actions.selectView(viewB);
  assert.equal(saveAndSwitch.state.area, 'dashboards', 'Opening a saved view waits for autosave.');
  saveAndSwitch.finishSave(movedPayload);
  await Promise.resolve();
  assert.deepEqual(saveAndSwitch.selection(), movedViewB, 'Autosave resolves the original view key in the receipt and keeps the existing module fallback order.');
  const saveAndRemove = setup({ area: 'dashboards', dirty: true, autoSave: true });
  saveAndRemove.actions.selectView(viewB);
  saveAndRemove.finishSave(removedPayload);
  await Promise.resolve();
  assert.deepEqual(saveAndRemove.selection(), ['dashboards', 'view-a', 'module-a', 'table-a'], 'Autosave never opens a view removed from the returned config.');
  assert.equal(saveAndRemove.warnings.length, 1);

  const discardAndSwitch = setup({ area: 'dashboards', dirty: true });
  discardAndSwitch.actions.selectView(viewB);
  assert.equal(discardAndSwitch.state.area, 'dashboards', 'Opening a saved view waits for explicit discard confirmation.');
  discardAndSwitch.ref.current = movedPayload;
  discardAndSwitch.actions.confirmDiscardDashboardDraft();
  assert.equal(discardAndSwitch.state.restored, 1);
  assert.deepEqual(discardAndSwitch.selection(), movedViewB, 'Discard confirmation resolves the view in the current config.');

  const dashboard = { key: 'dashboard-b', name: 'Old dashboard title' };
  const initialDashboards = { ...payload, config: { ...payload.config, dashboards: [dashboard], dashboardModules: [{ dashboardKey: dashboard.key, moduleKey: 'widget', title: 'Widget' }] } };
  const updatedDashboards = { ...initialDashboards, config: { ...initialDashboards.config,
    dashboards: [{ ...dashboard, name: 'Fresh dashboard title' }],
  } };
  const discardAndSelectDashboard = setup({ area: 'dashboards', dirty: true, data: initialDashboards });
  discardAndSelectDashboard.actions.selectDashboard(dashboard.key);
  discardAndSelectDashboard.ref.current = updatedDashboards;
  discardAndSelectDashboard.actions.confirmDiscardDashboardDraft();
  assert.strictEqual(discardAndSelectDashboard.state.loadedDashboard.data, updatedDashboards, 'Discarding and selecting another dashboard uses the newly displayed catalog.');
  assert.equal(discardAndSelectDashboard.state.loadedDashboard.key, dashboard.key);
  assert.strictEqual(discardAndSelectDashboard.state.restoredPayload, updatedDashboards, 'Discarding also restores the latest saved draft state.');

  const usage = { dashboardKey: dashboard.key, dashboardName: dashboard.name, moduleKey: 'widget', title: 'Relationship widget' };
  const discardAndLocateUsage = setup({ area: 'dashboards', dirty: true, data: initialDashboards });
  discardAndLocateUsage.actions.openDashboardWidget(usage);
  discardAndLocateUsage.ref.current = updatedDashboards;
  discardAndLocateUsage.actions.confirmDiscardDashboardDraft();
  assert.strictEqual(discardAndLocateUsage.state.loadedDashboard.data, updatedDashboards);
  assert.equal(discardAndLocateUsage.state.selectedWidget, usage.moduleKey);

  const discardAndLocateRemovedUsage = setup({ area: 'dashboards', dirty: true, data: initialDashboards });
  discardAndLocateRemovedUsage.actions.openDashboardWidget(usage);
  discardAndLocateRemovedUsage.ref.current = payload;
  discardAndLocateRemovedUsage.actions.confirmDiscardDashboardDraft();
  assert.equal(discardAndLocateRemovedUsage.state.loadedDashboard, undefined, 'The old catalog cannot reopen a removed dashboard.');
  assert.equal(discardAndLocateRemovedUsage.state.selectedWidget, undefined);
  assert.equal(discardAndLocateRemovedUsage.warnings.length, 1);

  const unchangedDashboard = ['dashboards', 'view-a', 'module-a', 'table-a'];
  for (const [key, value] of [['userWorkspaceKey', 'user-b'], ['key', 'workspace-b']]) {
    const scopeChanged = setup({ area: 'dashboards', dirty: true });
    scopeChanged.actions.selectView(viewB);
    scopeChanged.selectors[key] = value;
    scopeChanged.ref.current = movedPayload;
    scopeChanged.actions.confirmDiscardDashboardDraft();
    assert.deepEqual(scopeChanged.selection(), unchangedDashboard, 'Discard confirmation checks the original ' + key + '.');
    assert.equal(scopeChanged.state.restored, 0, 'A changed selector must preserve the draft before invoking the continuation.');
  }
  const requestReplacement = (context) => context.actions.requestDiscardDashboardChanges(
    'Open the displayed workspace', () => { context.state.adopted = true; }, scope,
  );
  const replacement = setup({ area: 'dashboards', dirty: true, autoSave: true });
  requestReplacement(replacement);
  assert.equal(replacement.state.saved, undefined);
  assert.equal(replacement.state.adopted, undefined);
  replacement.actions.confirmDiscardDashboardDraft();
  assert.equal(replacement.state.restored, 0, 'Scoped adoption skips the prior draft reset.');
  assert.equal(replacement.state.adopted, true);
  for (const [key, value] of [['userWorkspaceKey', 'user-b'], ['key', 'workspace-b']]) {
    const staleReplacement = setup({ area: 'dashboards', dirty: true, autoSave: true });
    requestReplacement(staleReplacement);
    staleReplacement.selectors[key] = value;
    staleReplacement.actions.confirmDiscardDashboardDraft();
    assert.equal(staleReplacement.state.saved, undefined);
    assert.equal(staleReplacement.state.restored, 0, 'A stale confirmation retains the old draft.');
    assert.equal(staleReplacement.state.adopted, undefined);
  }
  const foreignPayload = { workspace: { ...workspace, key: 'workspace-b' }, config: {
    ...movedPayload.config, preferenceSettings: { context: { ...scope, workspaceKey: 'workspace-b' } },
  } };
  const oldDialog = setup({ area: 'dashboards', dirty: true });
  oldDialog.actions.selectView(viewB);
  oldDialog.ref.current = foreignPayload;
  oldDialog.actions.confirmDiscardDashboardDraft();
  assert.deepEqual(oldDialog.selection(), unchangedDashboard);
  assert.equal(oldDialog.state.restored, 0, 'An updated displayed scope must preserve the draft even if the selectors returned.');
  const replacedPayload = setup({ area: 'dashboards', dirty: true, autoSave: true });
  requestReplacement(replacedPayload);
  replacedPayload.ref.current = foreignPayload;
  replacedPayload.actions.confirmDiscardDashboardDraft();
  assert.equal(replacedPayload.state.restored, 0);
  assert.equal(replacedPayload.state.adopted, undefined, 'A stale dialog cannot adopt a different displayed payload.');
  const wrongReceiptScope = setup({ area: 'dashboards', dirty: true, autoSave: true });
  wrongReceiptScope.actions.selectView(viewB);
  wrongReceiptScope.finishSave(foreignPayload);
  await Promise.resolve();
  assert.deepEqual(wrongReceiptScope.selection(), unchangedDashboard, 'A save response marked for another workspace cannot select its identically keyed view.');
}

async function assertBrowserHistory() {
  const { ts } = createDashboardHookRuntime();
  const { react, render } = createHookFixture();
  const origin = 'https://synthetic.invalid';
  let keySequence = 0;
  const entry = (url, state, key = String(++keySequence)) => ({ url: new URL(url, origin), state, key });
  const entries = [entry('/?area=dashboards&dashboard=%20a%20&keep=foreign#anchor', null)];
  const listeners = new Set();
  const navigationListeners = new Set();
  const applied = [];
  const warnings = [];
  const restorations = [];
  const pendingNativeRejections = [];
  const timers = new Map();
  let timerSequence = 0;
  let index = 0;
  let enabled = true;
  let dirty = false;
  let blocked = false;
  let native = false;
  let holdNative = false;
  let callbackVersion = 'initial';
  const window = {
    get location() { return entries[index].url; },
    get navigation() {
      if (!native) return;
      return {
        get currentEntry() { return entries[index]; },
        addEventListener(event, listener) { assert.equal(event, 'navigate'); navigationListeners.add(listener); },
        removeEventListener(event, listener) { assert.equal(event, 'navigate'); navigationListeners.delete(listener); },
        traverseTo(key) {
          restorations.push(entries.findIndex((candidate) => candidate.key === key));
          const outcome = holdNative
            ? new Promise((_resolve, reject) => { pendingNativeRejections.push(reject); })
            : Promise.resolve();
          return { committed: outcome, finished: outcome };
        },
      };
    },
    setTimeout(callback) { timers.set(++timerSequence, callback); return timerSequence; },
    clearTimeout(timer) { timers.delete(timer); },
    history: {
      get state() { return entries[index].state; },
      replaceState(state, _title, url) {
        entries[index] = entry(url, state, entries[index].key);
      },
      pushState(state, _title, url) {
        entries.splice(++index, Infinity, entry(url, state));
      },
      go(step) { restorations.push(index + step); },
      forward() { this.go(1); },
    },
    addEventListener(event, listener) { assert.equal(event, 'popstate'); listeners.add(listener); },
    removeEventListener(event, listener) { assert.equal(event, 'popstate'); listeners.delete(listener); },
  };
  const compile = (name, imports) => compileTypeScriptFixture(ts,
    fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8'), name)(imports, { window });
  const navigation = compile('workspaceNavigation.ts', {});
  const codec = compile('appRoute.ts', { './workspaceNavigation': navigation });
  const sourceRoute = { area: 'sources', dashboardKey: '', moduleKey: 'module-a', viewKey: '', panel: null };
  const recoveryRoute = { area: 'views', dashboardKey: '', moduleKey: '', viewKey: 'view-a', panel: 'workspaceRecovery' };
  for (const [input, expected] of [
    [{ ...sourceRoute, dashboardKey: 'stale-dashboard', viewKey: 'stale-view' }, sourceRoute],
    [{ ...recoveryRoute, dashboardKey: 'stale-dashboard', moduleKey: 'stale-source' }, recoveryRoute],
  ]) {
    assert.deepEqual(codec.readAppRoute(new URL(codec.appRouteUrl(input), origin)), expected);
  }
  const firstUrl = window.location;
  for (const [raw, expected] of [['//', '/'], ['///app', '/app'], ['/sub//folder/', '/sub//folder/']]) {
    entries[index].url = new URL(origin + raw + '?keep=scope#anchor');
    const next = new URL(codec.appRouteUrl(sourceRoute), origin);
    assert.equal(next.origin, origin);
    assert.equal(next.pathname, expected);
    assert.equal(next.searchParams.get('keep'), 'scope');
    assert.equal(next.hash, '#anchor');
    assert.deepEqual(codec.readAppRoute(next), sourceRoute);
  }
  entries[index].url = firstUrl;
  const { useAppRouteSync } = compile('useAppRouteSync.ts', {
    react: { ...react, useLayoutEffect: react.useEffect }, './appRoute': codec,
    'react-dom': { flushSync(commit) { commit(); draw(); } },
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { warning: (message) => warnings.push(message) } },
  });
  let route = codec.readAppRoute();
  const draw = () => {
    const version = callbackVersion;
    render(() => useAppRouteSync({
      enabled, route, dashboardDirty: dirty,
      onApplyRoute(next) {
        if (blocked) return false;
        route = next;
        applied.push([version, route.dashboardKey]);
      },
    }));
  };
  const historyKeys = () => entries.map(({ url }) => url.searchParams.get('dashboard'));
  const traverse = (step) => {
    index += step;
    for (const listener of [...listeners]) listener({ state: window.history.state });
    draw();
  };

  draw();
  assert.deepEqual(historyKeys(), ['a'], 'Canonical startup must update the current entry in place.');
  for (const dashboardKey of ['b', 'c']) {
    route = { ...route, dashboardKey };
    draw();
  }
  assert.deepEqual(historyKeys(), ['a', 'b', 'c'], 'Each local route change must preserve prior entries.');
  entries[1].url.searchParams.set('dashboard', ' b ');
  callbackVersion = 'latest';
  draw();
  traverse(-1);
  assert.equal(route.dashboardKey, 'b');
  assert.deepEqual(historyKeys(), ['a', 'b', 'c'], 'Canonicalizing a visited entry must preserve forward history.');
  traverse(1);
  assert.equal(route.dashboardKey, 'c');
  assert.deepEqual(applied, [['latest', 'b'], ['latest', 'c']]);
  assert.deepEqual(historyKeys(), ['a', 'b', 'c'], 'Browser traversal must not write another entry.');
  for (const { url } of entries) {
    assert.equal(url.hash, '#anchor');
    assert.equal(url.searchParams.get('keep'), 'foreign');
  }
  assert.deepEqual(warnings, []);
  traverse(-1);
  assert.equal(route.dashboardKey, 'b');

  function rejectTraversal(direction, description, dashboardDirty = true) {
    dirty = dashboardDirty;
    blocked = !dirty;
    draw();
    const accepted = index;
    const acceptedEntry = entries[index];
    const acceptedRoute = route;
    const appliedCount = applied.length;
    const warningCount = warnings.length;
    const entryCount = entries.length;
    traverse(direction);
    assert.equal(route, acceptedRoute, description + ' must retain the displayed route.');
    assert.deepEqual(restorations, [accepted], description + ' must restore the accepted entry.');
    traverse(restorations.shift() - index);
    assert.equal(entries[index], acceptedEntry, description + ' must not replace the accepted entry.');
    assert.equal(entries.length, entryCount);
    assert.equal(applied.length, appliedCount, 'Restoring the accepted entry must not apply navigation again.');
    assert.equal(warnings.length, warningCount + Number(dirty), 'Restoring the accepted entry must not warn twice.');
    assert.deepEqual(restorations, []);
    dirty = false;
    blocked = false;
    draw();
  }
  for (const direction of [-1, 1]) rejectTraversal(direction, 'Classic app-owned traversal ' + direction);

  enabled = false;
  draw();
  native = true;
  enabled = true;
  draw();
  const opaqueState = ['same legacy state'];
  const opaqueUrl = entries[index].url.href;
  window.history.replaceState(structuredClone(opaqueState), '', opaqueUrl);
  window.history.pushState(structuredClone(opaqueState), '', opaqueUrl);
  window.history.pushState(structuredClone(opaqueState), '', opaqueUrl);
  traverse(-1);
  const sameUrlEntries = entries.slice(index - 1, index + 2);
  assert.equal(new Set(sameUrlEntries.map(({ key }) => key)).size, 3);
  assert.ok(sameUrlEntries.every(({ url, state }) => url.href === opaqueUrl && state[0] === opaqueState[0]));
  for (const direction of [-1, 1]) {
    rejectTraversal(direction, 'Native opaque traversal ' + direction);
    rejectTraversal(direction, 'Native traversal blocked by the active panel ' + direction, false);
  }
  const destination = entries[index + 1];
  traverse(1);
  assert.equal(entries[index], destination, 'A clean traversal can still reach a different entry at the same URL.');

  holdNative = true;
  dirty = true;
  draw();
  const accepted = index;
  async function abortRestore() {
    assert.equal(pendingNativeRejections.length, 1);
    pendingNativeRejections.shift()(new DOMException('An overlapping traversal interrupted this restore', 'AbortError'));
    await new Promise(setImmediate);
  }
  traverse(-1);
  assert.deepEqual(restorations.splice(0), [accepted]);
  await abortRestore();
  assert.equal(timers.size, 1, 'An interrupted native restore may need one retry even without a second popstate.');
  const [retryId, retry] = timers.entries().next().value;
  timers.delete(retryId);
  retry();
  assert.deepEqual(restorations.splice(0), [accepted]);
  await abortRestore();
  assert.equal(timers.size, 0, 'One interrupted native restore must never retry twice.');

  traverse(-1);
  assert.deepEqual(restorations.splice(0), [accepted]);
  await abortRestore();
  assert.equal(timers.size, 1);
  dirty = false;
  draw();
  traverse(1);
  assert.equal(timers.size, 0, 'A newer accepted traversal must revoke the prior recovery.');
  assert.deepEqual(restorations, []);

  dirty = true;
  draw();
  const beforeLeaving = index;
  traverse(1);
  assert.deepEqual(restorations.splice(0), [beforeLeaving]);
  assert.equal(navigationListeners.size, 1);
  for (const listener of navigationListeners) listener({ destination: { sameDocument: false } });
  await abortRestore();
  assert.equal(timers.size, 0, 'A cross-document departure must revoke the prior same-document recovery.');

  enabled = false;
  draw();
  assert.equal(listeners.size, 0);
  assert.equal(navigationListeners.size, 0);
  const appliedBeforeDisable = applied.length;
  traverse(-1);
  assert.equal(applied.length, appliedBeforeDisable, 'The disabled hook must not apply browser navigation.');
}

try {
  await assertBrowserHistory();
} catch (error) {
  findings.push({ rule: 'browser-route-history', detail: String(error) });
}

try {
  await assertSavedViewNavigation();
} catch (error) {
  findings.push({ rule: 'saved-view-selection-drift', detail: String(error) });
}

async function assertDashboardDraftSaveLifecycle() {
  const { ts, react, loadModule, loadWorkspaceClient, beginRender } = createDashboardHookRuntime();
  const dashboardModel = loadDashboardRecommendationRuntime();
  const originalScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  let selectors = originalScope;
  const workspaceClient = loadWorkspaceClient(() => selectors);
  const { useDashboardDraft } = loadModule(
    fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardDraft.ts'), 'utf8'),
    { react, './dashboardLayout': dashboardModel, './dashboardModel': dashboardModel, './workspaceClient': workspaceClient },
  );
  const appFile = ts.createSourceFile(appPath, appText, ts.ScriptTarget.ES2020, true);
  const app = appFile.statements.find((statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === 'App');
  const load = (name, deps) => loadModule(fs.readFileSync(path.join(projectRoot, 'frontend/src', name + '.ts'), 'utf8'), deps);
  const latestRequest = load('useLatestRequest', {
    react, './apiErrors': load('apiErrors', {}), './operationStatus': load('operationStatus', {}),
    './operationApi': {}, './workspaceClient': workspaceClient,
  });
  const { useDashboardActionRequest } = load('useDashboardActionRequest', {
    react, './useLatestRequest': latestRequest, './workspaceClient': workspaceClient,
  });
  const actions = ['loadDashboardFromPayload', 'persistDashboardDraft'];
  const flowSource = actions.map((name) => app.body.statements.find(
    (statement) => ts.isFunctionDeclaration(statement) && statement.name?.text === name,
  ).getText(appFile)).join('\n');
  const flow = ts.transpileModule(flowSource, { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText;
  const bindAppFlow = new Function('dependencies', [
    'const { dashboardDraft, activeDashboard, activeDashboardKey, applyDashboardState, classifyDashboardSaveResponse, acknowledgeDashboardSave,',
    '  saveDashboardModules, beginDashboardWrite, canPublishDashboardAction, finishDashboardActionRequest, Toast,',
    '  payload, hasSameScope, getPayloadRequestScope, appendDashboardLayoutItems, getDefaultLayoutForType, setPayload, setDashboardRecommendationTableKey } = dependencies;',
    flow, 'return { loadDashboardFromPayload, persistDashboardDraft };',
  ].join('\n'));

  function makePayload(firstTitle, scope = originalScope) {
    const module = (dashboardKey, moduleKey, title, sort) => ({
      dashboardKey, moduleKey, title, sort, chartType: 'text', config: { schemaVersion: 1 },
    });
    return { workspace: { userWorkspaceKey: scope.userWorkspaceKey, key: scope.workspaceKey }, config: {
      navigation: [],
      dashboardModules: [
        module('one', 'first', firstTitle, 0), module('one', 'second', 'Second', 1), module('two', 'third', 'Third', 0),
      ],
      dashboards: [{ key: 'one', name: 'One' }, { key: 'two', name: 'Two' }],
    } };
  }

  let payload = makePayload('Initial');
  let pending;
  let lease;
  const recommendationKeys = [];
  function render() {
    beginRender();
    const owner = useDashboardDraft('one');
    const requests = useDashboardActionRequest(() => workspaceClient.getPayloadRequestScope(payload));
    return {
      ...owner,
      cancelDashboardWrite: requests.cancel,
      ...bindAppFlow({
        ...dashboardModel, ...owner, ...workspaceClient, payload, dashboardDraft: owner.draft,
        activeDashboardKey: owner.draft.dashboardKey, activeDashboard: { name: owner.draft.dashboardKey },
        setPayload: (value) => { payload = value; },
        setDashboardRecommendationTableKey: (key) => recommendationKeys.push(key),
        Toast: { success: () => {}, warning: () => {}, error: (message) => { throw new Error(message); } },
        beginDashboardWrite: (scope) => {
          lease = requests.beginWrite(scope);
          return lease;
        },
        canPublishDashboardAction: requests.canPublish,
        finishDashboardActionRequest: requests.finish,
        saveDashboardModules: (submitted, options) => new Promise((resolve, reject) => { pending = { submitted, options, resolve, reject }; }),
      }),
    };
  }

  assert.equal(render().dashboardDirty, false, 'an unhydrated draft is clean');
  render().applyDashboardState(payload, 'one');
  render().setSelectedWidgetId('second');
  render().applyDashboardState(payload, 'one');
  assert.equal(render().selectedWidgetId, 'first', 'bootstrap resets selection even at the same dashboard key');
  render().setSelectedWidgetId('second');
  render().loadDashboardFromPayload(payload, 'one');
  assert.equal(render().selectedWidgetId, 'second', 'ordinary same-dashboard hydration preserves selection');
  assert.equal(render().dashboardDirty, false);

  const changeTitle = (title) => render().setWidgets((widgets) => [{ ...widgets[0], title }, ...widgets.slice(1)]);
  changeTitle('Submitted');
  const save = render().persistDashboardDraft(false);
  assert.deepEqual(pending.options.requestScope, originalScope);
  assert.equal(pending.submitted.widgets[0].title, 'Submitted');
  assert.equal(pending.options.signal, lease.controller.signal);
  changeTitle('Newer');
  render();
  assert.equal(pending.submitted.widgets[0].title, 'Submitted', 'a later edit does not change the request snapshot');
  const acknowledged = makePayload('Canonical saved');
  pending.resolve(acknowledged);
  assert.equal(await save, null, 'newer drafts stop automatic navigation after save');
  assert.equal(payload, acknowledged);
  assert.equal(render().draft.widgets[0].title, 'Newer');
  assert.equal(render().selectedWidgetId, 'second');
  assert.equal(render().dashboardDirty, true, 'newer edits remain dirty after an older save');
  changeTitle('Canonical saved');
  assert.equal(render().dashboardDirty, false, 'only the server-confirmed baseline is acknowledged');

  changeTitle('Next save');
  const switchedSave = render().persistDashboardDraft(false);
  render().loadDashboardFromPayload(payload, 'two');
  const switched = render();
  const otherResponse = makePayload('Saved after navigating');
  pending.resolve(otherResponse);
  assert.equal(await switchedSave, null, 'a late save must preserve the active dashboard selection and draft');
  assert.equal(payload, otherResponse, 'a switched save still updates the dashboard data cache');
  assert.deepEqual(render().draft, switched.draft);
  assert.equal(render().selectedWidgetId, 'third');
  assert.equal(render().dashboardDirty, false, 'a switched save must not replace the active baseline');

  const supersededSave = render().persistDashboardDraft(false);
  render().cancelDashboardWrite();
  pending.resolve(makePayload('Canceled'));
  assert.equal(await supersededSave, null, 'an invalidated save must not continue navigation');
  assert.equal(payload, otherResponse, 'an invalidated save must not update the data cache');

  render().loadDashboardFromPayload(payload, 'one');
  changeTitle('Finish');
  const acceptedSave = render().persistDashboardDraft(false);
  const accepted = makePayload('Accepted');
  pending.resolve(accepted);
  assert.equal(await acceptedSave, accepted, 'an accepted save supplies canonical payload for navigation');
  assert.equal(render().draft.widgets[0].title, 'Accepted');
  assert.equal(render().dashboardDirty, false);
  assert.ok(recommendationKeys.every((key) => key === ''));

  for (const selector of ['userWorkspaceKey', 'workspaceKey']) {
    const foreignScope = { ...originalScope, [selector]: 'foreign' };
    const foreign = makePayload('Foreign saved state', foreignScope);
    changeTitle('Draft from the original scope');
    const lastRequest = pending;
    payload = foreign;
    assert.equal(await render().persistDashboardDraft(), null);
    assert.equal(pending, lastRequest, 'A payload-only update must not retarget the existing draft.');
    assert.equal(render().draft.widgets[0].title, 'Draft from the original scope');
    assert.equal(render().dashboardDirty, true);
    payload = accepted;
    for (const hydrate of [false, true]) {
      for (const error of [false, true]) {
        changeTitle('Draft from the original scope');
        const late = render().persistDashboardDraft();
        if (hydrate) render().loadDashboardFromPayload(foreign, 'one');
        else payload = foreign;
        render();
        // Independent publishers leave the old lease in place, even after selectors have returned.
        if (error) pending.reject(new Error('Old scope error'));
        else pending.resolve(makePayload('Old scope receipt'));
        assert.equal(await late, null);
        assert.equal(payload, foreign);
        assert.equal(render().draft.widgets[0].title, hydrate ? 'Foreign saved state' : 'Draft from the original scope');
        render().loadDashboardFromPayload(accepted, 'one');
      }
    }
  }
}

try {
  await assertDashboardDraftSaveLifecycle();
} catch (error) {
  findings.push({ rule: 'dashboard-draft-save-lifecycle-regressed', detail: String(error) });
}
requirePattern(
  appText,
  /async function persistDashboardDraft\([\s\S]*?const submitted = dashboardDraft[\s\S]*?beginDashboardWrite\(submitted\.scope\)[\s\S]*?const \{ dashboardKey: submittedKey, widgets, layout, filters, canvasWidthMode \} = submitted[\s\S]*?saveDashboardModules\([\s\S]*?\}, lease\.options\)[\s\S]*?canPublishDashboardAction\(lease\)[\s\S]*?classifyDashboardSaveResponse\(submitted\)[\s\S]*?disposition === 'replace-draft'[\s\S]*?loadDashboardFromPayload\(response, submittedKey\)[\s\S]*?return response;\s*\}\s*setPayload\(response\);\s*if \(disposition === 'ignore-response'\)[\s\S]*?else \{\s*acknowledgeDashboardSave\(submittedKey, response\)[\s\S]*?return null[\s\S]*?catch \(error\) \{[\s\S]*?canPublishDashboardAction\(lease\)[\s\S]*?Toast\.error[\s\S]*?finally \{[\s\S]*?finishDashboardActionRequest\(lease\)/,
  'dashboard-save-draft-missing-stale-guard',
  'Saving the current dashboard draft should preserve newer local edits and stop an automatic switch until they are saved.',
);
requirePattern(
  dashboardLayoutText,
  /function normalizeFilter[\s\S]*?sourceTableKey:[\s\S]*?sourceWidgetId:[\s\S]*?origin:[\s\S]*?targetMode:[\s\S]*?targetWidgetIds[\s\S]*?filters: filters\.map\(normalizeFilter\)/,
  'dashboard-draft-signature-scope-metadata-missing',
  'Dashboard dirty tracking must include normalized filter source, origin, and target scope metadata.',
);
requirePattern(
  pageActionsText,
  /beginWrite\(dashboardDialog\?\.scope, 'form'\)[\s\S]*?saveDashboardModules\(\{[\s\S]*?copyIntent: \{[\s\S]*?userWorkspaceKey: scope\.userWorkspaceKey, workspaceKey: scope\.key,[\s\S]*?\}, lease\.options\);[\s\S]*?if \(!canPublish\(lease\)\) return;/,
  'dashboard-create-and-save-missing-pinned-scope',
  'Atomic dashboard copies use one captured scope and abort lease and recheck ownership before publication.',
);
requirePattern(
  appText,
  /async function runBusinessDashboardAction\([\s\S]*?beginDashboardWrite\(getPayloadRequestScope\(target\.payload\), 'business'\)[\s\S]*?saveDashboardModules\([\s\S]*?templateIntent: \{[\s\S]*?\}, lease\.options\)[\s\S]*?!canPublishDashboardAction\(lease\) \|\| !isTemplateCurrent\(false\)[\s\S]*?catch \(error\) \{[\s\S]*?canPublishDashboardAction\(lease\)[\s\S]*?Toast\.error[\s\S]*?finally \{[\s\S]*?finishDashboardActionRequest\(lease\)/,
  'business-dashboard-action-missing-stale-guard',
  'Business dashboard create/overwrite should use one dashboard action lifecycle across create and save requests.',
);
requirePattern(
  appText,
  /const target = businessDashboardDraft;[\s\S]*?const action = async \(\) => \{\s*if \(!isTemplateCurrent\(\)\) return;[\s\S]*?finally \{[\s\S]*?setBusinessDashboardDraft\(null\);[\s\S]*?if \(dashboardDirty\) \{\s*setDashboardDiscardDialog\([\s\S]*?businessDashboard=\{\{ open: Boolean\(businessDashboardDraft\) && !dashboardDiscardDialog/,
  'business-dashboard-frozen-preview-cancel-restore-missing',
  'A dirty-dashboard confirmation should temporarily hide, not destroy, the frozen business-dashboard preview; only the confirmed action may clear it.',
);
forbidPattern(
  appText,
  /if \(dashboardDirty\) \{\s*setBusinessDashboardDraft\(null\);\s*setDashboardDiscardDialog\(/,
  'business-dashboard-frozen-preview-cleared-before-confirmation',
  'Opening the discard confirmation must preserve the frozen business-dashboard draft so cancel can restore the same preview.',
);
requirePattern(
  pageActionsText,
  /async function submitDashboardDialog\(\)[\s\S]*?beginWrite\(dashboardDialog\?\.scope, 'form'\)[\s\S]*?createDashboardConfig\([\s\S]*?\}, lease\.options\)[\s\S]*?saveDashboardModules\([\s\S]*?copyIntent:[\s\S]*?\}, lease\.options\)[\s\S]*?updateDashboardConfig\(dashboard\.key, \{ action: 'update', name, expectedDashboardRevision:[^\n]*lease\.options\)[\s\S]*?catch \(error\) \{[\s\S]*?canPublish\(lease\)[\s\S]*?finally \{[\s\S]*?finish\(lease\)/,
  'dashboard-dialog-action-missing-stale-guard',
  'Dashboard create/duplicate/rename dialog should use the dashboard action lifecycle and ignore stale responses.',
);
requirePattern(
  pageActionsText,
  /async function confirmDeleteDashboard\(\)[\s\S]*?beginWrite\(dashboardDeleteDialog\.scope, 'delete'\)[\s\S]*?updateDashboardConfig\(dashboard\.key, \{ action: 'delete', expectedDashboardRevision:[^\n]*lease\.options\)[\s\S]*?canPublish\(lease\)[\s\S]*?showDashboardAfterAction[\s\S]*?catch \(error\) \{[\s\S]*?canPublish\(lease\)[\s\S]*?finally \{[\s\S]*?finish\(lease\)/,
  'dashboard-delete-action-missing-stale-guard',
  'Dashboard delete should use the dashboard action lifecycle and ignore stale responses.',
);

requirePattern(
  fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardDraft.ts'), 'utf8') + appText,
  /const activeDashboard = payload\.config\.dashboards\.find[\s\S]*?setSelection\(\{ dashboardKey: key, activeDashboard, scope:[\s\S]*?const acknowledgeDashboardSave[\s\S]*?setSelection\(current => current\.dashboardKey === key \? \{ \.\.\.current, activeDashboard \}[\s\S]*?expectedDashboardRevision: activeDashboard\?\.templateRevision \?\? ''[\s\S]*?error\.code === 'DASHBOARD_EDIT_CONFLICT' && error\.committed === false[\s\S]*?mode: 'recover'/,
  'dashboard-revision-guard-missing',
  'Ordinary saves must pin the editor revision independently of metadata refreshes and offer recovery on a confirmed 409.',
);
requirePattern(
  dashboardDialogsText,
  /discard \?[\s\S]*?onClick=\{onReload\}>放弃草稿并加载最新版本[\s\S]*?setDiscard\(true\)[\s\S]*?继续编辑[\s\S]*?另存为新看板/,
  'dashboard-draft-choice-missing',
  'Restoring the server copy needs a second confirmation and a choice to retain or copy the local draft.',
);
const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    dashboardApi: 'frontend/src/dashboardApi.ts',
    dashboardActionRequest: 'frontend/src/useDashboardActionRequest.ts',
    dashboardDraft: 'frontend/src/useDashboardDraft.ts',
    pageActions: 'frontend/src/useDashboardPageActions.ts',
    app: 'frontend/src/App.tsx',
    routeCodec: 'frontend/src/appRoute.ts',
    routeSync: 'frontend/src/useAppRouteSync.ts',
    metadataActions: 'frontend/src/useMetadataActions.ts',
    metadataActionChannel: 'frontend/src/useMetadataActionChannel.ts',
    filterPanel: 'frontend/src/DashboardFilterPanel.tsx',
    dashboardEditor: 'frontend/src/DashboardEditor.tsx',
    dashboardController: 'frontend/src/useDashboardEditorController.ts',
    dashboardChrome: 'frontend/src/DashboardEditorChrome.tsx',
    dashboardVersionHistory: 'frontend/src/DashboardVersionHistory.tsx',
    dashboardCanvasLifecycle: 'frontend/src/useDashboardCanvasLifecycle.ts',
    dashboardShortcuts: 'frontend/src/useDashboardWidgetShortcuts.ts',
    widgetActions: 'frontend/src/useDashboardWidgetActions.ts',
    dashboardCreateModel: 'frontend/src/dashboardCreateModel.ts',
    dashboardRecommendations: 'frontend/src/dashboardRecommendations.ts',
    dashboardModel: 'frontend/src/dashboardModel.ts',
    dashboardWidgetModel: 'frontend/src/dashboardWidgetModel.ts',
    dashboardProperties: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
    styles: stylePaths.map((stylePath) => path.relative(projectRoot, stylePath).replace(/\\/g, '/')),
  },
  signalApiFunctions: ['saveDashboardModules', 'createDashboard', 'updateDashboard'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
