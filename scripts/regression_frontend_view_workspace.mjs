import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const projectRoot = path.resolve(import.meta.dirname, '..');
const read = (relativePath) => fs.readFileSync(path.join(projectRoot, relativePath), 'utf8');
const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const moduleCache = new Map();
function loadModel(request, directory = path.join(projectRoot, 'frontend/src'), imports) {
  if (request === '@douyinfe/semi-icons') return new Proxy({}, { get: () => () => null });
  if (request.startsWith('@douyinfe/semi-ui/')) return { __esModule: true, default: () => null };
  if (!request.startsWith('.')) return require(request);
  const base = path.resolve(directory, request);
  if (base.endsWith('.css')) {
    assert.ok(fs.existsSync(base), `Missing stylesheet: ${base}`);
    return {};
  }
  if (base.endsWith('.json')) return JSON.parse(fs.readFileSync(base, 'utf8'));
  const file = fs.existsSync(`${base}.ts`) ? `${base}.ts` : `${base}.tsx`;
  if (!imports && moduleCache.has(file)) return moduleCache.get(file).exports;
  const module = { exports: {} };
  if (!imports) moduleCache.set(file, module);
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const resolve = (name) => imports?.[name] ?? loadModel(name, path.dirname(file));
  new Function('require', 'module', 'exports', code)(resolve, module, module.exports);
  return module.exports;
}
const { getFieldKindLabel, getDefaultFilterOperatorForField } = loadModel('./tableFilterModel');
const { inferMeasureColumns, inferNumericColumns, formatCompactNumber } = loadModel('./dashboardModel');
const { FieldPicker } = loadModel('./FieldPicker');
const { getFieldSemanticsForTable, getFieldValueProfile, fieldProfileTypeLabel, relationshipPreAggregationFieldCapabilities } = loadModel('./fieldSemantics');
const {
  getPivotFieldOptions, getPivotFieldPresentation, getPivotValueLabel, pivotAggregationNeedsNumericField,
  createDefaultPivotConfig, normalizePivotDefinition, createPivotValueFormatter, buildPivotMatrix,
} = loadModel('./pivotModel');
const { PivotTable } = loadModel('./PivotTable');
const { RelationshipDraftEditor } = loadModel('./RelationshipDraftEditor');
const { ViewDraftFilterEditor } = loadModel('./ViewDraftFilterEditor');
const { FILTER_OPERATOR_OPTIONS } = loadModel('./filterOperators');
function assertViewDraftFilterInteractions() {
  const columns = ['category', 'calculatedDate'];
  const sampleRows = [{ category: 'a' }];
  const calculatedFieldConfigs = [{ name: 'calculatedDate', valueType: 'date' }];
  const retainedRule = { id: 'fixture', enabled: true, operator: 'contains', field: 'category', value: 'a', sourceWidgetId: 'retained' };
  let draftFilters = [retainedRule];
  let defaultFieldReads = 0;
  const render = (overrides = {}) => ViewDraftFilterEditor({
    draftFilters,
    setDraftFilters: (update) => { draftFilters = typeof update === 'function' ? update(draftFilters) : update; },
    columns, sampleRows, calculatedFieldConfigs,
    getDefaultField: () => { defaultFieldReads++; return 'calculatedDate'; },
    deleteLabel: 'delete test filter',
    emptyMessage: 'no test filters',
    ...overrides,
  }).props.children;
  const row = () => render()[1].props.children[0].props.children;

  const [actions, listing] = render();
  assert.equal(actions.props.className, 'view-filter-actions view-filter-actions-top');
  assert.equal(listing.props.className, 'view-filter-list');
  assert.equal(listing.props.children[0].props.className, 'view-filter-rule');
  assert.equal(defaultFieldReads, 0);
  actions.props.children[0].props.onClick();
  assert.equal(defaultFieldReads, 1);
  assert.equal(draftFilters[0], retainedRule);
  assert.deepEqual({ ...draftFilters[1], id: undefined }, {
    id: undefined, enabled: true, field: 'calculatedDate', operator: 'between', value: '["",""]',
  });

  const [toggle, field, operator, value, remove] = row();
  assert.equal(toggle.props.className, 'filter-toggle');
  assert.equal(toggle.props.children.props.checked, true);
  assert.equal(toggle.props.children.props['aria-label'], '启用筛选条件 category');
  assert.equal(field.props.placementPreference, 'down');
  assert.equal(field.props.rows, sampleRows);
  assert.equal(operator.props.className, 'ui-control-full-width');
  assert.equal(operator.props.dropdownClassName, 'view-filter-operator-dropdown');
  assert.equal(operator.props.position, 'bottomLeft');
  assert.equal(operator.props.autoAdjustOverflow, true);
  assert.equal(operator.props.maxHeight, 240);
  assert.equal(operator.props.optionList, FILTER_OPERATOR_OPTIONS);
  assert.equal(value.props.fieldIsDateLike, false);
  assert.equal(remove.props['aria-label'], 'delete test filter');
  assert.equal(remove.props.title, 'delete test filter');

  toggle.props.children.props.onChange({ target: { checked: false } });
  field.props.onChange('calculatedDate');
  assert.deepEqual(draftFilters[0], { ...retainedRule, enabled: false, field: 'calculatedDate', operator: 'between', value: '["",""]' });
  assert.equal(row()[3].props.fieldIsDateLike, true);
  assert.equal(row()[0].props.children.props['aria-label'], '启用筛选条件 calculatedDate');
  row()[2].props.onChange('in');
  assert.equal(draftFilters[0].value, '');
  row()[3].props.onChange('["2025-01-01"]');
  assert.equal(draftFilters[0].value, '["2025-01-01"]');
  row()[4].props.onClick();
  assert.equal(draftFilters.length, 1);
  assert.equal(draftFilters[0].field, 'calculatedDate');
  render()[0].props.children[1].props.onClick();
  assert.deepEqual(draftFilters, []);
  assert.equal(render()[1].props.children.props.children, 'no test filters');
  const disabledActions = render({ columns: [] })[0].props.children;
  assert.equal(disabledActions[0].props.disabled, true);
  assert.equal(disabledActions[1].props.disabled, true);
}
assertViewDraftFilterInteractions();

function find(tree, match) {
  if (Array.isArray(tree)) {
    for (const child of tree) {
      const found = find(child, match);
      if (found) return found;
    }
  }
  if (!tree?.props) return undefined;
  return match(tree) ? tree : find(tree.props.children, match);
}

function assertViewConfigTabs(tree, prefix, label, keys) {
  const list = find(tree, ({ props }) => props.role === 'tablist' && props['aria-label'] === label);
  assert.ok(list, 'The configuration inspector must render an accessible tab list');
  assert.equal(list.props.onKeyDown, loadModel('./tabKeyboardNavigation').handleTabListKeyDown);
  assert.equal(list.props.children.length, keys.length);
  for (const [index, button] of list.props.children.entries()) {
    const key = keys[index];
    assert.equal(button.type, 'button');
    assert.equal(button.props.role, 'tab');
    assert.equal(button.props.id, `${prefix}-tab-${key}`);
    assert.equal(button.props['aria-controls'], `${prefix}-panel-${key}`);
    assert.equal(button.props['aria-selected'], index === 0);
    assert.equal(button.props.tabIndex, index === 0 ? 0 : -1);
    assert.equal(button.props.className, index === 0 ? 'active' : '');
    assert.equal(typeof button.props.onClick, 'function');
  }
  const selectedPanel = find(tree, ({ props }) => props.id === `${prefix}-panel-${keys[0]}`);
  assert.equal(selectedPanel.props.role, 'tabpanel');
  assert.equal(selectedPanel.props['aria-labelledby'], `${prefix}-tab-${keys[0]}`);
}

// Keep the shell and its draft store alive while the revision-keyed editor unmounts.
async function assertRevisionedSave(runtime, fixture, renderEditor, input) {
  const { ViewDrafts } = loadModel('./viewDrafts');
  const { ApiResponseError } = loadModel('./apiErrors');
  const owner = createHookFixture();
  const { react } = owner;
  const scope = { userWorkspaceKey: 'synthetic-parent', workspaceKey: 'synthetic-workspace' };
  const workspaceClient = { ...loadModel('./workspaceClient'), isCurrentWorkspaceRequestScope: pair =>
    pair.userWorkspaceKey === scope.userWorkspaceKey && pair.workspaceKey === scope.workspaceKey };
  const imports = {
    react, './workspaceClient': workspaceClient,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { error() {}, success() {} } },
  };
  const writes = [];
  const { useSourceViewActions } = loadModel('./useSourceViewActions', undefined, {
    ...imports,
    './useMetadataActionChannel': loadModel('./useMetadataActionChannel', undefined, {
      ...imports, './useLatestRequest': loadModel('./useLatestRequest', undefined, imports),
    }),
    './sourceApi': { updateTableView: (origin, { config }, options) => new Promise((resolve, reject) => {
      writes.push({ origin, config, options, resolve, reject });
    }) },
  });
  const button = (tree, label) => find(tree, ({ props }) => props.children === label && props.onClick).props;
  for (const mode of ['clear', 'restore', 'switch', 'fail', 'fail-away', 'unchanged', 'canceled', 'unknown', 'uncommitted']) {
    owner.reset();
    runtime.reset();
    const viewDrafts = new ViewDrafts(JSON.stringify(scope), () => {});
    let payload = structuredClone(fixture);
    payload.workspace = { userWorkspaceKey: scope.userWorkspaceKey, key: scope.workspaceKey };
    const view = () => payload.config.tableViews[0];
    Object.assign(view(), { id: 42, viewRevision: 'original' });
    payload.config.navigation = [{ moduleKey: view().moduleKey, tableKey: view().tableKey, type: 'table' }];
    const actions = () => owner.render(() => useSourceViewActions({
      payload, viewDrafts, setPayload: next => { payload = next; },
    }));
    const render = () => {
      const onSaveConfig = actions()[2][6];
      return runtime.render(() => renderEditor({ payload, view: view(), viewDrafts, onSaveConfig }));
    };
    const readInput = () => input(render);
    const original = readInput().value;
    readInput().onChange('北京');
    const writing = button(render(), '保存配置').onClick();
    const request = writes.shift();
    assert.equal(request.origin.viewRevision, 'original');
    assert.deepEqual(request.options.requestScope, scope);
    assert.equal(render().props.inert, '', 'The mounted editor is locked while saving');
    // Switching via the asset panel remounts the editor without canceling its shell-owned write.
    runtime.reset();
    assert.equal(render().props.inert, undefined);
    assert.equal(readInput().value, '北京');
    if (mode === 'restore' || mode === 'canceled') button(render(), '还原').onClick();
    else if (mode !== 'unchanged') readInput().onChange(original);
    render();
    if (mode === 'switch' || mode === 'fail-away') {
      runtime.reset();
      if (mode === 'switch') assert.equal(readInput().value, original);
    }
    if (mode.startsWith('fail')) {
      request.reject(new ApiResponseError('rejected', 'BAD_REQUEST', null, 400, false));
      await writing;
      assert.equal(viewDrafts.size, 0, 'A failed write leaves no draft for a reverted editor, even while away');
      continue;
    }
    const next = structuredClone(payload);
    Object.assign(next.config.tableViews[0], { config: structuredClone(request.config), viewRevision: 'saved' });
    const uncertain = ['canceled', 'unknown', 'uncommitted'].includes(mode);
    if (mode === 'canceled') {
      actions()[1][0]();
      assert.equal(request.options.signal.aborted, true);
      request.resolve(next);
    } else if (uncertain) request.reject(new Error('connection lost'));
    else request.resolve(next);
    await writing;
    if (uncertain) {
      assert.equal(view().viewRevision, 'original');
      runtime.reset();
      assert.equal(readInput().value, original);
      assert.equal(viewDrafts.size, 1, 'Remounting stale data cannot clear a reset after a lost receipt');
      if (mode === 'uncommitted') {
        payload = structuredClone(payload);
        render();
        assert.equal(viewDrafts.size, 0, 'A fresh unchanged projection reconciles a reset');
        continue;
      }
      payload = next;
    }
    assert.equal(view().viewRevision, 'saved');
    runtime.reset();
    assert.equal(readInput().value, mode === 'unchanged' ? '北京' : original, mode + ' after the revision remount');
    assert.equal(button(render(), '保存配置').disabled, mode === 'unchanged');
    if (mode === 'unchanged') {
      assert.equal(viewDrafts.size, 0);
      continue;
    }
    const expectedRevision = uncertain ? 'original' : 'saved';
    assert.equal(viewDrafts.read(view()).origin.viewRevision, expectedRevision);
    payload = structuredClone(payload);
    view().viewRevision = 'external';
    runtime.reset();
    assert.equal(readInput().value, original);
    const retry = button(render(), '保存配置').onClick();
    const conflict = writes.shift();
    assert.equal(conflict.origin.viewRevision, expectedRevision, 'External refresh cannot authorize overwriting a newer version');
    conflict.reject(new ApiResponseError('changed', 'VIEW_EDIT_CONFLICT', null, 409, false));
    await retry;
    assert.equal(actions()[0][0]?.mode, 'recover');
    assert.equal(writes.length, 0, 'No copy is created without confirmation');
  }
}

async function assertDetailViewDraftRefresh() {
  const runtime = createHookFixture();
  const { react } = runtime;
  let queryRequest;
  const fixtureWorkspace = { userWorkspaceKey: 'synthetic-parent', key: 'synthetic-workspace' };
  let payload = {
    config: {
      navigation: [{ moduleKey: 'fixture-module', type: 'table', tableKey: 'fixture-table', name: 'Table' }],
      tableViews: [{
        viewKey: 'fixture-view', name: 'Fixture', moduleKey: 'fixture-module', tableKey: 'fixture-table',
        config: { columns: ['quantity', 'category'], filters: [], search: 'saved query' },
      }],
      calculatedFields: [], relationships: [], tableFields: [], fieldSemantics: [],
    },
    tableColumns: { 'fixture-table': ['category', 'quantity'] },
    tableData: { 'fixture-table': [{ category: 'A', quantity: 3 }] },
    summary: { tableCounts: { 'fixture-table': 1 } },
  };
  const { PivotViewWorkspace } = loadModel('./PivotViewWorkspace');
  const modules = {
    react,
    './InterfaceMode': { useStudio: () => false },
    './useViewDraftReceipt': loadModel('./useViewDraftReceipt', undefined, { react: { ...react, useLayoutEffect: react.useEffect } }),
    './useTableQueryResult': {
      DEFAULT_TABLE_QUERY_PAGE_SIZE: 50,
      TABLE_QUERY_EXPORT_LIMIT: 10_000,
      usePaginatedTableQuery(_payload, request) {
        queryRequest = { ...request, offset: 0, limit: 50 };
        return { query: { loading: false, status: 'succeeded', result: {
          rows: payload.tableData['fixture-table'], totalRows: 1, filteredRows: 1,
        } }, pageIndex: 0, pageSize: 50, setPageIndex() {}, setPageSize() {} };
      },
    },
    './useOperationRequest': { useOperationRequest: () => ({ status: 'idle' }) },
    './OperationFeedback': { ExportOperationFeedback: () => null, QueryOperationFeedback: () => null },
  };
  const { ViewWorkspace } = loadModel('./ViewWorkspace', undefined, modules);
  const pivotView = { ...payload.config.tableViews[0], config: { analysisType: 'pivot' } };
  const pivotElement = (scope) => ViewWorkspace({
    view: pivotView,
    payload: { ...payload, config: { ...payload.config, preferenceSettings: { context: scope } } },
  });
  const pivotScope = { userWorkspaceKey: fixtureWorkspace.userWorkspaceKey, workspaceKey: fixtureWorkspace.key };
  const pivot = pivotElement(pivotScope);
  assert.equal(pivot.type, PivotViewWorkspace);
  assert.equal(pivot.key, ViewWorkspace({ view: pivotView, payload: { ...payload, workspace: fixtureWorkspace } }).key);
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    assert.notEqual(pivotElement({ ...pivotScope, [key]: 'other' }).key, pivot.key);
  }
  assert.equal(ViewWorkspace({ payload, view: payload.config.tableViews[0] }).key, null);
  const saved = [];
  const pending = [];
  function publishViewConfig(config, acknowledge) {
    const next = structuredClone(payload);
    const savedView = next.config.tableViews[0];
    savedView.config = structuredClone(config);
    acknowledge?.(next.config.tableViews);
    payload = next;
  }
  function render() {
    return runtime.render(() => {
      const wrapped = ViewWorkspace({
        payload, view: payload.config.tableViews[0],
        onSaveConfig: (view, config, acknowledge) => new Promise((resolve, reject) => {
          saved.push({ view: view.viewKey, config });
          pending.push({ config, acknowledge, resolve, reject });
        }),
      });
      return wrapped.type(wrapped.props);
    });
  }
  const search = (tree) => find(tree, ({ props }) => props.placeholder === '搜索当前视图').props;
  const empty = structuredClone(payload);
  empty.config.tableViews[0].config.search = '';
  await assertRevisionedSave(runtime, empty, props => {
    const wrapped = ViewWorkspace(props);
    return wrapped.type(wrapped.props);
  }, render => search(render()));
  runtime.reset();
  const filterTab = (tree) => find(tree, ({ props }) => props.id === 'view-config-tab-filters').props;
  const filterEditor = (tree) => find(tree, ({ type }) => type === ViewDraftFilterEditor).props;
  const quantityCheckbox = (tree) => find(tree,
    ({ type, key }) => type === 'label' && key === 'quantity').props.children[0].props;
  const draftFilter = { id: 'draft-filter', field: 'category', operator: 'contains', value: 'A', enabled: true };
  assertViewConfigTabs(render(), 'view-config', '配置类型', ['fields', 'filters', 'sort']);
  quantityCheckbox(render()).onChange();
  quantityCheckbox(render()).onChange();
  const sortHeader = find(render(), ({ props }) => props.column === 'quantity' && props.onSort);
  sortHeader.props.onSort('quantity');
  filterTab(render()).onClick();
  filterEditor(render()).setDraftFilters([draftFilter]);
  search(render()).onChange('unsaved edit');
  const beforeRefresh = render();
  assert.equal(search(beforeRefresh).value, 'unsaved edit');
  assert.deepEqual(queryRequest.columns, ['category', 'quantity']);
  assert.deepEqual(queryRequest.sort, [{ field: 'quantity', direction: 'asc' }]);

  payload = structuredClone(payload);
  payload.tableData['fixture-table'][0].quantity = null;
  render();
  const afterRefresh = render();
  assert.equal(search(afterRefresh).value, 'unsaved edit', 'Equivalent data refresh must preserve detail view search');
  assert.equal(filterTab(afterRefresh)['aria-selected'], true);
  assert.deepEqual(filterEditor(afterRefresh).draftFilters, [draftFilter]);
  assert.deepEqual(queryRequest.columns, ['category', 'quantity']);
  assert.deepEqual(queryRequest.sort, [{ field: 'quantity', direction: 'asc' }]);
  assert.equal(find(afterRefresh, ({ type, key }) => type === 'td' && key === 'quantity').props.children, '');

  payload = { ...payload, workspace: fixtureWorkspace };
  render();
  assert.equal(search(render()).value, 'unsaved edit', 'New workspace metadata must preserve the existing draft');
  payload = { ...payload, workspace: undefined };
  render();
  assert.equal(search(render()).value, 'unsaved edit', 'Missing workspace metadata must preserve the existing draft');
  payload = { ...payload, workspace: { ...fixtureWorkspace } };
  render();
  assert.deepEqual(filterEditor(render()).draftFilters, [draftFilter]);
  assert.equal(search(render()).value, 'unsaved edit', 'Returning workspace metadata must preserve the existing draft');

  const saveButton = (tree) => find(tree, ({ props }) => props.children === '保存配置' && props.onClick).props;
  assert.equal(saveButton(render()).disabled, false);
  const save = saveButton(render()).onClick();
  const receipt = pending.shift();
  publishViewConfig(receipt.config, receipt.acknowledge);
  render();
  assert.equal(saveButton(render()).disabled, true);
  assert.equal(filterTab(render())['aria-selected'], false);
  receipt.resolve();
  await save;
  assert.deepEqual(saved, [{
    view: 'fixture-view',
    config: {
      columns: ['category', 'quantity'], filters: [draftFilter],
      sort: { field: 'quantity', direction: 'asc' }, search: 'unsaved edit', searchTerms: undefined, searchColumns: undefined, rowHeight: 'standard',
    },
  }]);

  payload = structuredClone(payload);
  payload.config.tableViews[0].config = { ...saved[0].config, search: 'saved on server' };
  render();
  const afterSave = render();
  assert.equal(search(afterSave).value, 'saved on server');
  assert.equal(filterTab(afterSave)['aria-selected'], false);
  assert.equal(find(afterSave, ({ props }) => props.children === '保存配置' && props.onClick).props.disabled, true);

  search(afterSave).onChange('edit before source reorder');
  payload = structuredClone(payload);
  payload.tableColumns['fixture-table'].reverse();
  render();
  assert.equal(search(render()).value, 'saved on server', 'Available column order changes still reset the draft');

  for (const scopeKey of ['userWorkspaceKey', 'key']) {
    search(render()).onChange('edit before scope change');
    const workspace = { ...payload.workspace, [scopeKey]: payload.workspace[scopeKey] + '-new' };
    payload = { ...payload, workspace: undefined };
    render();
    assert.equal(search(render()).value, 'edit before scope change');
    payload = {
      ...payload, workspace: undefined,
      config: { ...payload.config, preferenceSettings: { context: { userWorkspaceKey: workspace.userWorkspaceKey, workspaceKey: workspace.key } } },
    };
    render();
    assert.equal(search(render()).value, 'saved on server', `A mutation receipt changing ${scopeKey} resets the draft without workspace metadata`);
    payload = { ...payload, workspace, config: { ...payload.config, preferenceSettings: undefined } };
    render();
  }


  search(render()).onChange('submitted ordinary draft');
  const delayedSave = saveButton(render()).onClick();
  const delayed = pending.shift();
  search(render()).onChange('newer ordinary draft');
  filterTab(render()).onClick();
  const newerFilter = { ...draftFilter, value: 'newer value' };
  filterEditor(render()).setDraftFilters([newerFilter]);
  render();
  publishViewConfig(delayed.config, delayed.acknowledge);
  render();
  const afterDelayed = render();
  assert.equal(search(afterDelayed).value, 'newer ordinary draft', 'The acknowledged save must preserve later edits');
  assert.equal(filterTab(afterDelayed)['aria-selected'], true);
  assert.deepEqual(filterEditor(afterDelayed).draftFilters, [newerFilter]);
  assert.equal(saveButton(afterDelayed).disabled, false);
  delayed.resolve();
  await delayedSave;
  assert.equal(saveButton(render()).loading, false);
  find(render(), ({ props }) => props.children === '还原' && props.onClick).props.onClick();
  assert.equal(search(render()).value, 'submitted ordinary draft', 'Restore must use the version acknowledged by the server');
  assert.deepEqual(filterEditor(render()).draftFilters, [draftFilter]);
  assert.equal(saveButton(render()).disabled, true);

  search(render()).onChange('submitted before parent update');
  const failedSave = saveButton(render()).onClick();
  const failed = pending.shift();
  search(render()).onChange('transient edit');
  render();
  publishViewConfig(failed.config);
  render();
  assert.equal(search(render()).value, 'submitted before parent update', 'An external parent update still hydrates even if it matches a pending submission');
  failed.reject(new Error('synthetic save failed'));
  await failedSave;
  assert.equal(saveButton(render()).loading, false);

  search(render()).onChange('pending canonical config');
  const serverSave = saveButton(render()).onClick();
  const rewritten = pending.shift();
  search(render()).onChange('edit before unexpected receipt');
  render();
  publishViewConfig({ ...rewritten.config, search: 'server changed config' }, rewritten.acknowledge);
  render();
  assert.equal(search(render()).value, 'server changed config', 'A different saved config must still hydrate');
  rewritten.resolve();
  await serverSave;

  search(render()).onChange('submitted on previous baseline');
  const lateSave = saveButton(render()).onClick();
  const late = pending.shift();
  publishViewConfig({ ...late.config, search: 'new parent baseline' });
  render();
  search(render()).onChange('edit on new baseline');
  render();
  publishViewConfig(late.config, late.acknowledge);
  render();
  assert.equal(search(render()).value, 'submitted on previous baseline', 'A receipt from a replaced baseline must hydrate normally');
  late.resolve();
  await lateSave;

  search(render()).onChange('edit before reopening');
  render();
  runtime.reset();
  assert.equal(search(render()).value, 'submitted on previous baseline', 'A remount must start at the published baseline');
}
await assertDetailViewDraftRefresh();

async function assertPivotViewDraftReceipt() {
  const runtime = createHookFixture();
  const { react } = runtime;
  const { PivotViewWorkspace } = loadModel('./PivotViewWorkspace', undefined, {
    react,
    './DashboardDrilldownPanel': { DashboardDrilldownPanel: () => null },
    './OperationFeedback': { QueryOperationFeedback: () => null },
    './InterfaceMode': { useStudio: () => false },
    './useViewDraftReceipt': loadModel('./useViewDraftReceipt', undefined, { react: { ...react, useLayoutEffect: react.useEffect } }),
    './usePivotTableData': { usePivotTableData: () => ({ result: {}, matrix: { rows: [], columns: [] } }) },
  });
  const view = {
    viewKey: 'saved-pivot', name: 'Saved pivot', tableKey: 'fixture-table', moduleKey: 'fixture-module',
    config: {
      analysisType: 'pivot', columns: ['category', 'quantity'], filters: [],
      pivot: {
        rows: [{ field: 'category' }], columns: [],
        values: [{ id: 'count', aggregation: 'count', field: '', label: 'Original value', valueFormat: 'plain', decimalPlaces: 0 }],
      },
    },
  };
  const makePayload = () => ({
    config: { navigation: [], tableViews: [view], tableFields: [], fieldSemantics: [], calculatedFields: [] },
    tableData: { 'fixture-table': [{ category: 'A', quantity: 1 }] },
    tableColumns: { 'fixture-table': ['category', 'quantity'] },
    summary: { tableCounts: { 'fixture-table': 1 } },
  });
  const valuesTab = (tree) => find(tree, ({ props }) => props.id === 'pivot-config-tab-values').props;
  const input = (tree) => find(tree, ({ type, props }) => type === 'label'
    && props.children?.[0]?.props.children === '名称').props.children[1].props;
  const saveButton = (tree) => find(tree, ({ props }) => props.children === '保存配置' && props.onClick).props;
  await assertRevisionedSave(runtime, makePayload(), PivotViewWorkspace, render => {
    valuesTab(render()).onClick();
    return input(render());
  });
  for (const mode of ['same', 'newer', 'rewrite', 'external', 'error']) {
    runtime.reset();
    let payload = makePayload();
    let save;
    const render = () => runtime.render(() => PivotViewWorkspace({
      payload, view: payload.config.tableViews[0],
      onSaveConfig: (view, config, acknowledge) => new Promise((resolve, reject) => {
        save = { config, acknowledge, resolve, reject };
      }),
    }));
    assertViewConfigTabs(render(), 'pivot-config', '透视配置类型', ['rows', 'columns', 'values', 'filters', 'display']);
    valuesTab(render()).onClick();
    input(render()).onChange('Submitted value');
    const writing = saveButton(render()).onClick();
    assert.equal(save.config.pivot.values[0].label, 'Submitted value');
    if (mode !== 'same') input(render()).onChange('Newer local value');
    if (mode === 'error') {
      save.reject(new Error('Fixture write rejected'));
    } else {
      const next = structuredClone(payload);
      next.config.tableViews[0].config = structuredClone(save.config);
      if (mode === 'rewrite') next.config.tableViews[0].config.pivot.values[0].label = 'Server canonical value';
      if (mode !== 'external') save.acknowledge(next.config.tableViews);
      payload = next;
      save.resolve();
    }
    await writing;
    render();
    const retained = mode === 'newer' || mode === 'error';
    assert.equal(valuesTab(render())['aria-selected'], retained, mode);
    valuesTab(render()).onClick();
    assert.equal(input(render()).value, retained ? 'Newer local value'
      : mode === 'rewrite' ? 'Server canonical value' : 'Submitted value', mode);
    assert.equal(saveButton(render()).disabled, !retained, mode);
    assert.equal(saveButton(render()).loading, false, mode);
  }
}

await assertPivotViewDraftReceipt();
for (const numeric of [false, true]) {
  const html = renderToStaticMarkup(React.createElement(RelationshipDraftEditor, {
    tableModules: [], fieldMappings: [], leftColumns: [], rightColumns: ['amount'], relationFilters: [],
    preAggregationEnabled: true, preAggregationMeasures: [{ field: 'amount', aggregation: 'sum' }],
    rightPreAggregationFieldCapabilities: { amount: { numeric, typeLabel: numeric ? '数值字段' : '文本字段', reason: '' } },
    impactItems: [], editingUsageItems: [], migrationItems: [],
  }));
  const options = html.match(/aria-label="预聚合方式 1"[^>]*>([\s\S]*?)<\/select>/)[1];
  assert.match(options, /value="none"/, 'passthrough is always available');
  for (const value of ['sum', 'count', 'avg', 'min', 'max']) assert.equal(options.includes(`value="${value}"`), numeric, `${value} must be available only for numeric fields`);
}
const capabilityPayload = {
  config: {
    tableFields: [{ tableKey: 'a', name: 'amount', type: 'number' }, { tableKey: 'a', name: 'amount', type: 'text' }],
    fieldSemantics: [{ tableKey: 'a', field: 'amount', role: 'measure' }, { tableKey: 'a', field: 'amount', role: 'text' }],
  },
  tableColumns: { a: ['amount', 'mixed', 'id', '日期', 'sample', 'empty'], b: ['amount'] },
  tableData: { a: Array.from({ length: 81 }, (_, i) => ({ sample: i < 80 ? '1,000' : 'invalid' })), b: [{ amount: 'invalid' }] },
  fieldProfiles: { a: [{ field: 'amount', nonEmptyCount: 1, numericRatio: 0 }, { field: 'amount', nonEmptyCount: 1, numericRatio: 1 }, { field: 'mixed', nonEmptyCount: 2, numericRatio: .5 }] },
};
let capability = relationshipPreAggregationFieldCapabilities(capabilityPayload, 'a', [...capabilityPayload.tableColumns.a, 'unknown']);
assert.equal(capability.amount.numeric, true, 'configuration and semantics retain first match; profiles retain last match');
for (const field of ['mixed', 'id', '日期', 'empty', 'unknown']) assert.equal(capability[field].numeric, false, field);
assert.equal(capability.sample.numeric, true, 'sample inference remains limited to the first 80 rows');
assert.equal(relationshipPreAggregationFieldCapabilities(capabilityPayload, 'b').amount.numeric, false, 'table capabilities stay isolated');
assert.deepEqual(relationshipPreAggregationFieldCapabilities({ config: { get tableFields() { throw new Error('unrequested inference'); } } }, 'a', []), {}, 'empty requests never scan metadata');
capabilityPayload.config.fieldSemantics[0].usage = { aggregatable: false };
assert.equal(relationshipPreAggregationFieldCapabilities(capabilityPayload, 'a').amount.numeric, false, 'updated semantic policy is respected');
capabilityPayload.config.fieldSemantics[0].usage = {};
capabilityPayload.config.tableFields[0].type = 'date';
assert.equal(relationshipPreAggregationFieldCapabilities(capabilityPayload, 'a').amount.typeLabel, '日期字段', 'new field types invalidate previous results');
capabilityPayload.tableData.a[79].sample = 'invalid';
assert.equal(relationshipPreAggregationFieldCapabilities(capabilityPayload, 'a').sample.numeric, false, 'mixed samples cannot aggregate');
const identifierFields = ['id', ' UUID ', 'sku', 'spu', 'account_id', 'account-id', 'account id', '客户id', '编号', '编码', '号码', '单号', '订单号', '子订单号', '商品编号'];
const identifierCapabilities = relationshipPreAggregationFieldCapabilities({
  config: { tableFields: [], fieldSemantics: [] }, tableColumns: { a: identifierFields },
  tableData: { a: [Object.fromEntries(identifierFields.map(field => [field, 123]))] },
}, 'a');
for (const field of identifierFields) assert.equal(identifierCapabilities[field].typeLabel, '编号字段', field);
const OriginalNumberFormat = Intl.NumberFormat;
let numberFormatConstructions = 0;
try {
  Intl.NumberFormat = class extends OriginalNumberFormat {
    constructor(...args) { super(...args); numberFormatConstructions++; }
  };
  const valueDefinition = { id: 'amount', field: 'amount', label: '金额', aggregation: 'sum', valueFormat: 'plain', decimalPlaces: 2 };
  const format = createPivotValueFormatter(valueDefinition);
  assert.equal(format(null), '—');
  assert.equal(format(NaN), '—');
  assert.equal(numberFormatConstructions, 0, 'empty cells should not create formatters');
  assert.equal(format(1234.5), '1,234.50');
  for (let index = 0; index < 100; index++) format(index);
  assert.equal(numberFormatConstructions, 1, 'all cells for a value reuse the same formatter');
  assert.equal(createPivotValueFormatter({ ...valueDefinition, decimalPlaces: 0 })(1234.5), '1,235');
  assert.equal(format(1234.5), '1,234.50', 'changed settings must not affect an existing formatter');
  const constructionsBeforeSummary = numberFormatConstructions;
  for (const value of [0, 12.6, 9999.9, 10000, 12345.6, 1e6, -12345.6, NaN, Infinity]) {
    const expected = new OriginalNumberFormat('zh-CN', { maximumFractionDigits: value >= 10000 ? 1 : 0, notation: value >= 1e6 ? 'compact' : 'standard' }).format(value);
    assert.equal(formatCompactNumber(value), expected);
  }
  assert.ok(numberFormatConstructions - constructionsBeforeSummary <= 3, 'summary formats are prepared only for the three display modes');
  const warmedSummaryConstructions = numberFormatConstructions;
  for (const value of [0, 12.6, 10000, 12345.6, 1e6]) formatCompactNumber(value);
  assert.equal(numberFormatConstructions, warmedSummaryConstructions, 'summary number formats are reused');
  numberFormatConstructions = 0;
  const values = [valueDefinition, { ...valueDefinition, id: 'percent', valueFormat: 'percent' }];
  const html = renderToStaticMarkup(React.createElement(PivotTable, {
    definition: { rows: [{ field: 'category' }], columns: [], values, showColumnTotals: true }, loading: false, onCellClick() {},
    matrix: { rows: Array.from({ length: 20 }, (_, index) => ({ key: `r${index}`, labels: [`分类${index}`], cells: { all: [1234.5, 0.25] } })), columns: [{ key: 'all' }], grandTotals: [1234.5, 0.25] },
  }));
  assert.equal(numberFormatConstructions, 2, 'table body and totals share one formatter per value');
  assert.match(html, /查看 1,234.50 的构成明细/);
  assert.match(html, /25.00%/);
} finally { Intl.NumberFormat = OriginalNumberFormat; }
for (const aggregation of ['count', 'count-distinct']) {
  const definition = { id: 'count', field: 'id', label: '计数', aggregation, valueFormat: 'plain' };
  for (let decimalPlaces = 0; decimalPlaces <= 6; decimalPlaces++) {
    const format = createPivotValueFormatter({ ...definition, decimalPlaces });
    assert.equal(format(null), '—');
    const expected = '1,234' + (decimalPlaces ? '.' + '0'.repeat(decimalPlaces) : '');
    assert.equal(format(1234), expected, `${aggregation} must honor ${decimalPlaces} explicitly selected decimal places`);
  }
  const value = 1234567;
  for (const valueFormat of ['auto', 'compact']) {
    const expected = new Intl.NumberFormat('zh-CN', {
      ...(valueFormat === 'compact' ? { notation: 'compact' } : {}),
      maximumFractionDigits: 3,
    }).format(value);
    assert.equal(createPivotValueFormatter({ ...definition, valueFormat, decimalPlaces: 3 })(value), expected, 'Explicit precision is retained for compact counts.');
  }
  for (const valueFormat of ['currency', 'percent']) {
    const expected = new Intl.NumberFormat('zh-CN', {
      style: valueFormat,
      currency: 'CNY',
      minimumFractionDigits: 3,
      maximumFractionDigits: 3,
    }).format(value);
    assert.equal(createPivotValueFormatter({ ...definition, valueFormat, decimalPlaces: 3 })(value), expected);
  }
}
let pivotAliasReads = 0;
const matrixDefinition = { rows: [{ field: 'category' }], columns: [{ field: 'month' }], values: [{ field: 'amount', aggregation: 'sum' }, { field: 'quantity', aggregation: 'sum' }], sortDirection: 'desc' };
const matrixResult = (prefix, rows) => ({ rows, limit: 1000, measures: [0, 1].map(index => ({
  get outputName() { pivotAliasReads++; return `${prefix}${index}`; },
})) });
const mainMatrixResult = matrixResult('main', Array.from({ length: 20 }, (_, i) => ({
  __pivot_row_0: i % 2 ? '甲' : '乙', __pivot_column_0: i % 2 ? '阿' : '中', main0: '1,000', main1: 'invalid',
})));
const rowMatrixResult = matrixResult('row', ['甲', '乙'].map(label => ({ __pivot_row_0: label, row0: 10, row1: 20 })));
const columnMatrixResult = matrixResult('column', ['阿', '中'].map(label => ({ __pivot_column_0: label, column0: 30, column1: 40 })));
const grandMatrixResult = matrixResult('grand', [{ grand0: 50, grand1: 60 }]);
const assembledMatrix = buildPivotMatrix(matrixDefinition, mainMatrixResult, rowMatrixResult, columnMatrixResult, grandMatrixResult);
assert.equal(pivotAliasReads, 8, 'each result has its own alias map, read once regardless of row count');
assert.deepEqual(assembledMatrix.rows.map(row => row.labels), [['甲'], ['乙']], 'equal totals retain Chinese label ordering');
assert.deepEqual(assembledMatrix.columns.map(column => column.label), ['阿', '中']);
assert.deepEqual(assembledMatrix.rows[1].cells['["中"]'], [1000, null]);
assert.deepEqual(assembledMatrix.rows[1].totals, [10, 20]);
assert.deepEqual(assembledMatrix.columnTotals['["中"]'], [30, 40]);
assert.deepEqual(assembledMatrix.grandTotals, [50, 60]);
{
  // Independently limited totals can drop a visible key even at identical
  // filtered row counts. A returned group with only null measures is valid.
  const definition = { ...matrixDefinition, showColumnTotals: true, showRowTotals: true };
  const groups = (key, first) => matrixResult('value', Array.from({ length: 1000 }, (_, i) => ({
    [key]: String(i + first).padStart(4, '0'), value0: 120, value1: 20,
  })));
  const main = matrixResult('main', [{ __pivot_row_0: '0000', __pivot_column_0: '0000', main0: 100 }]);
  const row = matrixResult('row', [{ __pivot_row_0: '0000', row0: null, row1: null }]);
  const col = matrixResult('col', [{ __pivot_column_0: '0000', col0: null, col1: null }]);
  for (const [r, c] of [[row, groups('__pivot_column_0', 1)], [groups('__pivot_row_0', 1), col]]) {
    const incomplete = buildPivotMatrix(definition, main, r, c, grandMatrixResult);
    assert.equal(incomplete.missingTotals, true);
    assert.equal(incomplete.rows.length, 0, 'incomplete totals must not enable CSV export');
  }
  assert.equal(buildPivotMatrix(definition, main, row, col, grandMatrixResult).rows.length, 1);
  assert.equal(buildPivotMatrix(definition, main, row, groups('__pivot_column_0', 0), grandMatrixResult).rows.length, 1);
  assert.equal(buildPivotMatrix({ ...definition, showColumnTotals: false }, main, row, null, null).rows.length, 1);
}
mainMatrixResult.measures = [{ outputName: 'updated0' }, { outputName: 'updated1' }];
mainMatrixResult.rows[0].updated0 = 99;
mainMatrixResult.rows = mainMatrixResult.rows.slice(0, 1);
assert.deepEqual(buildPivotMatrix(matrixDefinition, mainMatrixResult, null, null, null).rows[0].cells['["中"]'], [99, null], 'new builds must read new result metadata');
const blankGroupMatrix = buildPivotMatrix({ ...matrixDefinition, columns: [] }, matrixResult('value', [
  { __pivot_row_0: undefined, value0: 1, value1: 2 }, { __pivot_row_0: null, value0: 3, value1: 4 },
]), null, null, null);
assert.equal(blankGroupMatrix.rows.length, 1, 'null and undefined dimensions share the existing blank group');
assert.equal(blankGroupMatrix.rows[0].key, '[null]');
assert.deepEqual(blankGroupMatrix.rows[0].totals, [3, 4]);
{
  const { emptyPreview, sourcePreviewRequest, sourcePreviewView } = loadModel('./studio/sourcePreview');
  const { getViewSort, getViewFilters, getViewSearch, detailViewIssue } = loadModel('./viewModel');
  const { getViewSearchScope, intersectSearch } = loadModel('./viewModel');
  const { buildPivotQueryBundle } = loadModel('./pivotModel');
  const scope = getViewSearchScope({ config: { searchTerms: ['June 12'], searchColumns: ['month', 'category'] } });
  assert.deepEqual(intersectSearch(scope, ' mall ', 'sku 44'), { search: 'sku 44', searchTerms: ['June 12', 'mall'] });
  assert.deepEqual(intersectSearch(scope, ' June 12', '  '), { search: 'June 12', searchTerms: undefined });
  const bundle = buildPivotQueryBundle('a', { ...matrixDefinition, showColumnTotals: true }, [], 'mall', scope);
  for (const query of Object.values(bundle)) {
    assert.equal(query.search, 'mall');
    assert.deepEqual(query.searchTerms, ['June 12']);
    assert.deepEqual(query.searchColumns, ['month', 'category']);
  }
  const columns = ['id2', 'amount'];
  assert.equal(sourcePreviewRequest('a', columns, emptyPreview), null, 'opening a source must not fetch details');
  for (const tab of ['fields', 'impact', 'records']) {
    assert.equal(sourcePreviewRequest('a', columns, { ...emptyPreview, tab, selected: 'amount' }), null);
  }
  const state = { ...emptyPreview, tab: 'rows', gap: 'id2', sort: { field: 'amount', direction: 'desc' },
    search: 'June', input: 'July', page: 2 };
  const request = sourcePreviewRequest('a', columns, state);
  assert.equal(request.offset, 60);
  assert.equal(sourcePreviewRequest('a', ['amount'], state), null, 'missing filter must not expand an old source preview');
  assert.equal(sourcePreviewRequest('a', ['id2'], state), null, 'missing source sort must be reset explicitly');
  const view = sourcePreviewView(request, { filteredRows: 63 });
  assert.match(view.summary, /63/);
  assert.deepEqual(getViewSort(view, columns), request.sort);
  assert.deepEqual(getViewFilters(view, columns), request.filters);
  assert.equal(getViewSearch(view), 'June');
  assert.ok(!('offset' in view.config) && !('limit' in view.config));
  const rules = getViewFilters(view, ['amount'], true);
  assert.equal(detailViewIssue(['amount'], columns, rules, '').tab, 'filters');
  rules[0].enabled = false;
  assert.equal(detailViewIssue(['amount'], columns, rules, '').tab, 'fields');
  assert.equal(detailViewIssue(['amount'], ['amount'], rules, 'id2').tab, 'sort');
  assert.equal(detailViewIssue(['amount'], ['amount'], rules, ''), null);
  assert.equal(detailViewIssue(columns, ['amount'], [], '', ['amount', 'retired']).tab, 'search');
  assert.equal(detailViewIssue(columns, ['amount'], [], '', ['amount']), null);
  const oldRules = getViewFilters({ config: { filters: [
    { field: 'amount', operator: 'between', value: [0, 15] },
    { field: 'amount', operator: 'in', value: ['a,b', 't'] },
  ] } }, columns);
  assert.notEqual(oldRules[0].id, oldRules[1].id);
  assert.equal(oldRules[0].value, '[0,15]');
  assert.equal(oldRules[1].value, '["a,b","t"]');
  assert.equal(getViewFilters({ config: { filters: { amount: { operator: 'in', value: ['a,b'] } } } }, columns)[0].value, '["a,b"]');
}
{
  const { pivotExport } = loadModel('./pivotExport');
  const item = { field: 'a', label: '同名', valueFormat: 'plain', aggregation: 'avg', decimalPlaces: 0 };
  const d = { rows: [{ field: 'shop' }], showRowTotals: true, showColumnTotals: true,
    values: [item, { ...item, field: 'b', aggregation: 'count-distinct' }] };
  const matrix = { hasColumnDimension: true, columns: [{ key: 'q', label: 'Q' }],
    rows: [{ labels: ['x'], cells: { q: [13, 0] }, totals: [21, 6] }],
    grandTotals: [12, 8], columnTotals: { q: [17, 5] }, queryLimitReached: true };
  const csv = pivotExport(d, matrix, {});
  assert.ok(csv.limited);
  assert.deepEqual(csv.headers, ['shop', 'Q · 同名', 'Q · 同名 (2)', '总计 · 同名', '总计 · 同名 (2)']);
  assert.deepEqual(csv.headers.map(key => csv.rows[0][key]), ['x', '13', '0', '21', '6']);
  assert.deepEqual(csv.headers.map(key => csv.rows[1][key]), ['总计', '17', '5', '12', '8']);
  assert.equal(pivotExport({ ...d, showColumnTotals: false }, matrix, {}).rows.length, 1);
  for (const aggregation of ['count', 'count-distinct']) {
    const count = { ...item, aggregation, decimalPlaces: 2 };
    assert.equal(createPivotValueFormatter(count)(13), '13.00');
    const counts = pivotExport({ ...d, values: [count] }, matrix, {});
    assert.equal(counts.rows[0]['Q · 同名'], '13.00');
    assert.equal(counts.rows[1]['总计 · 同名'], '12.00');
  }
}
const firstSemantic = { tableKey: 'a', field: 'amount', role: 'measure' };
const metadataPayload = {
  config: {
    tableFields: [], calculatedFields: [],
    fieldSemantics: [
      { tableKey: 'b', field: 'amount', role: 'text' }, firstSemantic,
      { tableKey: 'a', field: 'amount', role: 'identifier' },
      { tableKey: 'a', field: 'category', role: 'dimension' },
    ],
  },
  tableColumns: { a: ['amount', 'category'] }, tableData: { a: [{ amount: 10, category: 'x' }] },
};
assert.equal(getFieldSemanticsForTable(metadataPayload, 'a').get('amount'), firstSemantic, 'first matching semantic wins');
assert.equal(getFieldSemanticsForTable(metadataPayload, 'b').get('amount').role, 'text');
assert.equal(getFieldSemanticsForTable(metadataPayload, 'missing').size, 0);
assert.deepEqual(getPivotFieldOptions(metadataPayload, 'a'), { measureFields: ['amount'], dimensionFields: ['category'] });
const labeledPayload = { ...metadataPayload, config: { ...metadataPayload.config, tableFields: [
  { tableKey: 'b', name: 'amount', label: '其他表的金额' },
  { tableKey: 'a', name: 'amount', label: '销售金额' },
] } };
assert.deepEqual(getPivotFieldPresentation(labeledPayload, 'a'), {
  allFields: ['amount', 'category'],
  fieldLabels: { amount: '销售金额', category: 'category' },
});
const noFieldPayload = new Proxy({}, { get() { throw new Error('empty table key must not read payload metadata'); } });
assert.deepEqual(getPivotFieldPresentation(noFieldPayload, ''), { allFields: [], fieldLabels: {} });
for (const [aggregation, numeric, label] of [
  ['count', false, '记录数'], ['count-distinct', false, '去重计数 · 销售金额'], ['sum', true, '求和 · 销售金额'],
  ['avg', true, '平均值 · 销售金额'], ['min', true, '最小值 · 销售金额'], ['max', true, '最大值 · 销售金额'],
]) {
  assert.equal(pivotAggregationNeedsNumericField(aggregation), numeric);
  assert.equal(getPivotValueLabel(aggregation, '销售金额'), label);
}
{
  const { pivotFieldIssue } = loadModel('./pivotModel');
  const pivot = { rows: [{ field: 'category' }], values: [{ field: 'removed', aggregation: 'sum', label: '旧金额' }] };
  const definition = normalizePivotDefinition({ tableKey: 'a', config: { pivot } }, metadataPayload);
  assert.equal(definition.values[0].field, 'removed', 'an unrelated measure must never replace the configured amount');
  const issue = (d, f = []) => pivotFieldIssue(d, f, ['category', 'amount'], ['category'], ['amount']);
  assert.equal(issue(definition).tab, 'values');
  assert.equal(issue(definition, [{ field: 'removed', enabled: true }]).tab, 'filters');
  definition.values[0].field = 'amount';
  assert.equal(issue(definition), null);
  assert.equal(issue({ ...definition, rows: [{ field: 'lost' }] }).tab, 'rows');
}
{
  const { ViewDrafts } = loadModel('./viewDrafts');
  let signals = 0;
  const tab = new ViewDrafts('user1/sandbox/a', () => signals++);
  const other = new ViewDrafts('user2/sandbox/a', () => {});
  const base = { id: 22, viewKey: 'summary', moduleKey: 'module', tableKey: 'sales', viewRevision: 'first', config: {} };
  const draft = { search: 'first input' };
  const later = { search: 'next input' };
  const renamed = { ...base, viewRevision: 'rename' };
  tab.remember(base, draft);
  assert.equal(tab.size, 1);
  assert.equal(other.read(base), undefined);
  assert.equal(tab.read({ ...base, id: 23 }), undefined);
  assert.equal(tab.read({ ...base, tableKey: 'replacement' }), undefined);
  assert.equal(tab.read({ ...base, config: { analysisType: 'pivot' } }), undefined);
  assert.equal(tab.initial(renamed).config.search, draft.search);
  assert.equal(tab.read(renamed).origin.viewRevision, 'first', 'refresh must not advance the editing version');
  tab.accepted(base, renamed);
  tab.remember(renamed, later);
  assert.equal(signals, 1, 'typing does not re-render the shell');
  assert.equal(tab.read(renamed).origin.viewRevision, 'rename');
  tab.accepted(base, undefined, later);
  assert.equal(tab.size, 1, 'a late receipt from another revision cannot discard newer edits');
  tab.accepted(renamed, { ...base, viewRevision: 'saved' }, draft);
  assert.equal(tab.read(renamed).config.search, later.search);
  tab.accepted(tab.read(renamed).origin, undefined, { ...later });
  assert.equal(tab.size, 0, 'confirmed copy clears its own draft');
  tab.remember(base, later);
  tab.prune([{ ...base, id: 23 }]);
  assert.equal(tab.size, 0);
}
{
  const { workflowChecks } = loadModel('./studio/workflowChecks');
  const card = (moduleKey, dashboardKey, chartType, viewKey, config = {}) => ({
    moduleKey, dashboardKey, sourceKey: 'a', chartType, title: moduleKey, sort: 0,
    config: { schemaVersion: 1, viewKey, aggregation: 'sum', measure: 'amount', ...config },
  });
  const detail = { tableKey: 'a', name: '明细', viewKey: 'detail', config: { columns: ['amount', 'old'] } };
  const pivot = { tableKey: 'a', name: '透视', viewKey: 'pivot', config: { analysisType: 'pivot',
    pivot: { rows: [{ field: 'category' }], values: [{ field: 'lost', aggregation: 'sum' }] } } };
  const payload = { ...metadataPayload, config: { ...metadataPayload.config,
    navigation: [{ tableKey: 'a', name: '来源', type: 'table' }],
    relationships: [{ relationKey: 'draft', name: '草稿', enabled: true }, { relationKey: 'off', enabled: false }],
    dashboards: [{ key: 'one', name: '甲' }, { key: 'two', name: '乙' }, { key: 'default', name: '空' }],
    tableViews: [pivot, detail], dashboardModules: [
      card('summary', 'one', 'metric', 'detail'),
      card('detail1', 'one', 'table', 'detail'), card('detail2', 'two', 'table', 'detail'),
      card('invalid', 'one', 'metric', '', { measure: 'lost' }),
      card('matrix', 'two', 'pivot', 'pivot'),
    ],
  } };
  const { dashboardExportSource } = loadModel('./pivotViewSource');
  const widget = { type: 'pivot', dataMode: 'view', viewKey: 'pivot', tableKey: 'a' };
  const source = () => dashboardExportSource(payload, widget);
  assert.equal(source().exportTableKey, undefined, 'broken pivot must not export unvalidated table detail');
  assert.match(source().exportUnavailableReason, /lost/);
  assert.equal(dashboardExportSource(payload, { ...widget, viewKey: 'detail' }).exportTableKey, undefined);
  const before = JSON.stringify(payload);
  const items = workflowChecks(payload);
  assert.deepEqual(items.map(v => v.group), ['视图', '视图', '组件', '关系']);
  assert.equal(items[0].key, 'detail', 'most affected view first');
  assert.deepEqual(items[0].affected.map(a => [a.board, a.widget]), [['one', 'detail1'], ['two', 'detail2']]);
  assert.equal(items[1].affected[0].widget, 'matrix');
  assert.equal(items[2].widget, 'invalid');
  assert.equal(items[3].key, 'draft');
  assert.equal(JSON.stringify(payload), before, 'workflow inspection cannot mutate saved configurations');
  detail.config.columns.pop();
  pivot.config.pivot.values[0].field = 'amount';
  assert.deepEqual(workflowChecks(payload).map(v => v.group), ['组件', '关系']);
  assert.equal(source().exportTableKey, 'a');
  pivot.config.searchColumns = ['gone'];
  assert.equal(source().exportTableKey, undefined);
  assert.ok(workflowChecks(payload).some(c => c.key === 'pivot' && c.reason.includes('gone')));
}
const pivotDefault = createDefaultPivotConfig(metadataPayload, 'a');
assert.deepEqual(pivotDefault.pivot, normalizePivotDefinition({ tableKey: 'a', config: {} }, metadataPayload));
assert.deepEqual(pivotDefault.pivot.rows, [{ field: 'category' }]);
assert.equal(pivotDefault.pivot.values[0].aggregation, 'count');
assert.deepEqual(createDefaultPivotConfig(metadataPayload, 'missing').pivot.rows, []);
const replacementPayload = { ...metadataPayload, config: { ...metadataPayload.config, fieldSemantics: [{ ...firstSemantic, role: 'text' }] } };
assert.equal(getFieldSemanticsForTable(replacementPayload, 'a').get('amount').role, 'text', 'metadata must not leak across payloads');
let semanticReads = 0;
const countedPayload = { ...metadataPayload, config: { ...metadataPayload.config, fieldSemantics: Array.from({ length: 200 }, (_, i) => ({
  get tableKey() { semanticReads++; return 'a'; }, field: `field${i}`, role: 'dimension',
})) }, tableColumns: { a: Array.from({ length: 200 }, (_, i) => `field${i}`) }, tableData: { a: [] } };
getPivotFieldOptions(countedPayload, 'a');
assert.equal(semanticReads, 200, 'pivot candidates scan table semantics once, not once per field');
let pivotSchemaReads = 0;
let pivotLabelReads = 0;
const instrumentedPivotPayload = {
  ...countedPayload,
  tableColumns: { get a() { pivotSchemaReads++; return countedPayload.tableColumns.a; } },
  config: { ...countedPayload.config, get tableFields() {
    pivotLabelReads++;
    return [{ tableKey: 'a', name: 'field1', label: '业务别名' }];
  } },
};
semanticReads = 0;
const labeledPivotView = { tableKey: 'a', config: { pivot: {
  rows: [{ field: 'field0' }],
  values: [{ id: 'value-a', aggregation: 'count-distinct', field: 'field1', label: '已保存名称' }],
} } };
const alreadyLabeled = normalizePivotDefinition(labeledPivotView, instrumentedPivotPayload);
assert.deepEqual(alreadyLabeled.rows, [{ field: 'field0' }]);
assert.equal(alreadyLabeled.values[0].label, '已保存名称');
assert.deepEqual([pivotSchemaReads, pivotLabelReads, semanticReads], [1, 0, 200], 'Labeled pivot definitions need one field scan and no label catalog or unused time-grain lookups.');
const unnamed = normalizePivotDefinition({ tableKey: 'a', config: { pivot: {
  rows: [{ field: 'field0', timeGrain: 'year' }],
  values: Array.from({ length: 2 }, () => ({ aggregation: 'count-distinct', field: 'field1' })),
} } }, instrumentedPivotPayload);
assert.deepEqual(unnamed.rows, [{ field: 'field0' }], 'Configured time grain is still restricted to a time field.');
assert.deepEqual(unnamed.values.map((value) => value.label), ['去重计数 · 业务别名', '去重计数 · 业务别名']);
assert.equal(pivotLabelReads, 1, 'All values that need labels use the same field catalog.');
let fallbackCalls = 0;
const fallback = () => { fallbackCalls++; return true; };
for (const [profile, semantic, label] of [
  [{ analysis: { label: '日期范围' } }, undefined, '日期范围'],
  [{ analysis: { label: '标识字段', kind: 'identifier' } }, undefined, '编号字段'],
  [{ analysisKind: 'time' }, undefined, '时间字段'],
  [undefined, { role: 'time' }, '时间字段'], [undefined, { role: 'identifier' }, '编号字段'],
  [undefined, { role: 'measure' }, '数值字段'], [undefined, { role: 'dimension' }, '分类字段'],
  [undefined, { role: 'status' }, '分类字段'], [{ valueType: 'number' }, undefined, '数值字段'],
  [{ groupable: true }, undefined, '分类字段'], [{ groupable: false }, undefined, '文本字段'],
]) assert.equal(fieldProfileTypeLabel(profile, semantic, fallback), label);
assert.equal(fallbackCalls, 0, 'known field types and cached profiles need no sample analysis');
assert.equal(fieldProfileTypeLabel(undefined, undefined, fallback), '分类字段');
assert.equal(fallbackCalls, 1);
const boundedRows = Array.from({ length: 1001 }, (_, i) => i < 1000 ? { value: i % 2 ? 'b' : 'a' } : Object.defineProperty({}, 'value', { get() { throw new Error('sample limit exceeded'); } }));
const noValuesProfile = getFieldValueProfile(boundedRows, 'value', 15, 0);
assert.equal(noValuesProfile.groupable, true);
assert.deepEqual(noValuesProfile.values, []);
assert.equal(getFieldValueProfile(boundedRows, 'value', 1, 0).truncated, true);
assert.deepEqual(getFieldValueProfile(boundedRows, 'value', 15, 1).values, [{ value: 'a', count: 500 }]);
let sampleReads = 0;
const numericFields = Array.from({ length: 80 }, (_, index) => `金额${index}`);
const numericRows = Array.from({ length: 60 }, () => Object.defineProperties({}, Object.fromEntries(
  numericFields.map((field) => [field, { get() { sampleReads++; return 10; }, enumerable: true }]),
)));
assert.equal(getFieldKindLabel(numericFields[0], numericRows, numericFields), '数值');
assert.equal(sampleReads, 60, 'one field label must not scan every other column');
sampleReads = 0;
assert.equal(getDefaultFilterOperatorForField(numericFields[0], numericRows, numericFields), 'between');
assert.equal(sampleReads, 60, 'selecting a filter field should inspect only that field');
sampleReads = 0;
assert.equal(getDefaultFilterOperatorForField('日期', numericRows, numericFields), 'between');
assert.equal(getDefaultFilterOperatorForField('订单号', numericRows, numericFields), 'contains');
assert.equal(sampleReads, 0, 'date and identifier fields need no numeric sample scan');
const numericColumns = inferNumericColumns(numericRows, numericFields);
sampleReads = 0;
assert.deepEqual(inferMeasureColumns(numericRows, numericFields, numericColumns), numericFields);
assert.equal(sampleReads, 0, 'measure ordering should reuse known numeric columns');
assert.deepEqual(inferMeasureColumns([{ 金额: 10, 订单号: 100 }], ['订单号', '金额']), ['金额']);
for (const mode of ['measure', 'dimension', 'filter']) {
  sampleReads = 0;
  const html = renderToStaticMarkup(React.createElement(FieldPicker, { mode, rows: numericRows, columns: numericFields, onChange() {} }));
  assert.match(html, /金额0/);
  assert.equal(sampleReads, 80 * 60 * 2, 'picker should scan numeric types and previews once each, never once per label');
}
const kinds = [
  ['', [], '字段'], ['订单号', [], '编号'], ['日期', [], '时间'], ['missing', [], '文本'],
  ['附加', [{ name: '附加', valueType: 'boolean' }], '布尔'],
  ['附加', [{ name: '附加', valueType: 'date' }], '时间'],
  ['附加', [{ name: '附加', valueType: 'text' }], '文本'],
  ['附加', [{ name: '附加', valueType: 'number' }], '数值'],
  ['附加', [{ name: '附加', valueType: 'number', enabled: false }], '文本'],
];
for (const [field, configs, expected] of kinds) {
  assert.equal(getFieldKindLabel(field, numericRows, numericFields, configs), expected);
  assert.equal(getFieldKindLabel(field, numericRows, numericFields, configs, new Set(numericColumns)), expected);
}
const app = read('frontend/src/App.tsx');
{
  // An empty sandbox can have saved views before its first dashboard. Run the
  // actual entry points without setters so any attempt to create a draft fails.
  const hooks = createHookFixture();
  const warnings = [];
  const { useDashboardWidgetActions } = loadModel('./useDashboardWidgetActions', undefined, {
    react: hooks.react,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { warning: text => warnings.push(text), success() {} } },
  });
  for (const [key, dashboards] of [['', []], ['removed', [{ key: 'other' }]]]) {
    const entry = hooks.render(() => useDashboardWidgetActions({ activeDashboardKey: key, payload: { config: { dashboards } } }));
    entry.addViewToDashboard({}, 'table', 2);
    entry.addViewToDashboard({}, 'pivot', 2);
    entry.addAnalysisWidget({});
  }
  assert.equal(warnings.length, 6);
  assert.ok(warnings.every(text => text.includes('仪表盘')));
  const opened = [];
  let widgets = [], layout = [], selected;
  const view = { tableKey: 'sales', viewKey: 'detail', name: '销售' };
  const actions = hooks.render(() => useDashboardWidgetActions({
    activeDashboardKey: 'active',
    payload: {
      config: { dashboards: [{ key: 'active' }], navigation: [{ type: 'table', tableKey: 'sales' }] },
      tableColumns: { sales: ['sku'] }, tableData: { sales: [] },
    },
    setWidgets: update => { widgets = update(widgets); },
    setLayout: update => { layout = update(layout); },
    setSelectedWidgetId: id => { selected = id; },
    onOpenDashboard: source => opened.push(source),
  }));
  actions.addViewToDashboard(view, 'table', 0);
  assert.equal(widgets.length, 0);
  actions.addViewToDashboard(view, 'table', 22);
  const pivot = { ...view, viewKey: 'pivot' };
  actions.addViewToDashboard(pivot, 'pivot', 2);
  actions.addAnalysisWidget({ id: 'relation', type: 'bar' });
  assert.deepEqual(opened, [view, pivot, undefined]);
  assert.deepEqual(widgets.slice(0, 2).map(item => [item.type, item.viewKey, item.tableColumnLimit, item.topN]),
    [['table', 'detail', 20, 100], ['pivot', 'pivot', 2, 1000]]);
  assert.equal(selected, 'relation');
  assert.deepEqual(layout.map(cell => cell.i), widgets.map(item => item.id));
}
const assetPanel = read('frontend/src/AssetPanel.tsx');
const assetOriginBadge = read('frontend/src/AssetOriginBadge.tsx');
const appPanelBody = read('frontend/src/AppPanelBody.tsx');
const dashboardFilterPanel = read('frontend/src/DashboardFilterPanel.tsx');
const dashboardFilterRuleEditor = read('frontend/src/DashboardFilterRuleEditor.tsx');
const viewWorkspace = read('frontend/src/ViewWorkspace.tsx');
const viewModel = read('frontend/src/viewModel.ts');
const types = read('frontend/src/types.ts');
const sourceViewActions = read('frontend/src/useSourceViewActions.ts');
const agentActionExecutor = read('frontend/src/agentActionExecutor.ts');
const dashboardServer = read('dashboard_server.py');
const queryHook = read('frontend/src/useTableQueryResult.ts');
const detailExport = read('frontend/src/detailCsvExport.ts');
const dashboardExportController = read('frontend/src/useDashboardEditorController.ts');
const dashboardDrilldown = read('frontend/src/DashboardDrilldownPanel.tsx');
const fieldPicker = read('frontend/src/FieldPicker.tsx');
const fieldSemantics = read('frontend/src/fieldSemantics.ts');
const main = read('frontend/src/main.tsx');
const viewStyles = read('frontend/src/styles-views.css');
const themeFinal = read('frontend/src/theme-final.css');
const pivotWorkspace = read('frontend/src/PivotViewWorkspace.tsx');
const pivotModel = read('frontend/src/pivotModel.ts');
const pivotTable = read('frontend/src/PivotTable.tsx');
const pivotQueryHook = read('frontend/src/usePivotTableData.ts');
const pivotStyles = read('frontend/src/styles-pivot.css');
const sourceWorkspace = read('frontend/src/SourceWorkspace.tsx');
const sourceStyles = read('frontend/src/styles-data-workspaces.css');
const workspaceStyles = read('frontend/src/styles-workspaces.css');
const viewDialogs = read('frontend/src/ViewFormDialog.tsx');
const { reviewPresets } = loadModel('./viewReviewPresets');
assert.deepEqual(reviewPresets(['订单号', '备注']), []);
assert.deepEqual(reviewPresets(['订单状态', '退款金额', '结算金额']), []);
assert.deepEqual(reviewPresets(['订单号', '商品名称', '结算时间', '结算金额', '备注']), [
  { name: '订单核对', columns: ['订单号', '商品名称'] },
  { name: '结算核对', columns: ['结算时间', '订单号', '结算金额'] },
]);
const dashboardCard = read('frontend/src/DashboardWidgetCard.tsx');
const dashboardPivotCard = read('frontend/src/DashboardPivotWidgetCard.tsx');

const checks = [
  ['App no longer defines ViewWorkspace inline', !app.includes('function ViewWorkspace(')],
  ['ViewWorkspace remains exported', viewWorkspace.includes('export function ViewWorkspace(')],
  ['ViewWorkspace uses the shared paginated query hook', /usePaginatedTableQuery\(payload, useMemo<TableQueryRequest \| null>/.test(viewWorkspace)],
  ['ViewWorkspace and drilldown share query limits', dashboardDrilldown.includes('usePaginatedTableQuery(') && viewWorkspace.includes('TABLE_QUERY_EXPORT_LIMIT') && queryHook.includes('export const DEFAULT_TABLE_QUERY_PAGE_SIZE') && queryHook.includes('export const TABLE_QUERY_EXPORT_LIMIT')],
  ['ViewWorkspace uses shared view config parsing', viewWorkspace.includes("from './viewModel';")],
  ['Plain and pivot view workspaces use the same filter editor with their original preferred fields',
    viewWorkspace.includes('<ViewDraftFilterEditor') && viewWorkspace.includes("getDefaultField={() => inferDimensionColumns(columns)[0] ?? columns[0] ?? ''}")
      && pivotWorkspace.includes('<ViewDraftFilterEditor') && pivotWorkspace.includes("getDefaultField={() => dimensionFields[0] ?? allFields[0] ?? ''}")],
  ['ViewWorkspace uses shared column parsing before supplying the dashboard projection', viewWorkspace.includes('getViewColumns(initial, columns, true)') && app.includes('onAddToDashboard={addViewToDashboard}')],
  ['Dashboard accepts the verified detail projection including relationship columns', viewWorkspace.includes("onAddToDashboard(view, 'table', visibleColumns.length)")],
  ['App panel composes the extracted dashboard filter panel', appPanelBody.includes('<LazyDashboardFilterPanel')],
  ['Dashboard filter panel uses shared filter field controls', dashboardFilterPanel.includes('<DashboardFilterRuleEditor') && dashboardFilterRuleEditor.includes("import { FilterFieldPicker } from './FieldPicker';") && dashboardFilterRuleEditor.includes("import { FilterValueEditor } from './FilterValueEditor';")],
  ['Source preview and export use bounded server-side table queries', dashboardFilterPanel.includes('useTableQueryResult') && dashboardFilterPanel.includes('exportDetailCsv(exportRequest, payload,') && detailExport.includes('TABLE_QUERY_EXPORT_LIMIT') && dashboardFilterPanel.includes('只用于本次预览与导出')],
  ['View model exposes all saved-view readers', ['getViewColumns', 'getViewFilters', 'getViewSearch', 'getViewSort'].every((name) => viewModel.includes(`export function ${name}(`))],
  ['Saved views have no default identity', !types.includes('isDefault') && !viewModel.includes('normalizeViewTagName')],
  ['View subtitles and analysis types render directly', assetPanel.includes("getViewAnalysisType(view) === 'pivot'") && assetPanel.includes("isPivot ? `透视表") && viewWorkspace.includes('{view.tagName && <Tag')],
  ['Creation origin moves from asset lists into workspace context', !assetPanel.includes('<AssetOriginBadge') && viewWorkspace.includes('<AssetOriginBadge createdBy={view.createdBy} />') && pivotWorkspace.includes('<AssetOriginBadge createdBy={view.createdBy} />') && sourceWorkspace.includes('<AssetOriginBadge createdBy={module.createdBy} />') && sourceWorkspace.includes('className="source-context-strip"') && sourceStyles.includes('.data-workspace-header .toolbar-title {') && workspaceStyles.includes('.workspace-context-strip {') && assetOriginBadge.includes("const label = isAgent ? 'AI创建' : '人工创建';")],
  ['View copies only inherit ordinary subtitles', sourceViewActions.includes("tagName: view.tagName || '保存的筛选口径'") && agentActionExecutor.includes("sourceView.tagName || 'AI 生成视图'")],
  ['The final view can be deleted and recreated', !dashboardServer.includes('当前表至少需要保留一个视图') && app.includes('title="暂无分析视图"') && app.includes("onAction={isViewer ? undefined : () => createAsset('views')}") && app.includes('? createViewFromContext')],
  ['Query hook cancels stale server operations', queryHook.includes("import { useOperationRequest } from './useOperationRequest';") && queryHook.includes('return queryRequest.abandon') && queryHook.includes('queryRequest.canPublish(lease)') && queryHook.includes('operationKey: lease.operationKey')],
  ['Field picker owns its cleanup lifecycle', fieldPicker.includes('cancelAnimationFrame') && fieldPicker.includes('clearTimeout')],
  ['View columns stay stable across draft edits', viewWorkspace.includes('const columns = useMemo(') && viewWorkspace.includes('[calculatedFieldConfigs, fieldOrigins, rawColumns]')],
  ['Formula calculations never become detail-view columns', /const columns = useMemo\([\s\S]*?\.\.\.rawColumns,[\s\S]*?\.\.\.fieldOrigins\.keys\(\),[\s\S]*?\.\.\.calculatedFieldConfigs\.map\(\(field\) => field\.name\)/.test(viewWorkspace) && !viewWorkspace.includes('metricDefinitions')],
  ['View data table is the primary workbench surface', /className=\{`view-workbench/.test(viewWorkspace) && viewWorkspace.includes('className="view-data-pane"') && !viewWorkspace.includes('className="source-overview"')],
  ['View configuration keeps its collapsible inspector and three content panels', viewWorkspace.includes('aria-controls="view-config-inspector"') && ['fields', 'filters', 'sort'].every((tab) => viewWorkspace.includes(`configTab === '${tab}'`))],
  ['View field selector is direct and grouped by source field types', !viewWorkspace.includes('showFieldPicker') && viewWorkspace.includes('VIEW_FIELD_TYPE_ORDER') && viewWorkspace.includes('fieldProfileTypeLabel(profile, semantic,') && viewWorkspace.includes('className="view-field-groups"') && fieldSemantics.includes('export function fieldProfileTypeLabel(')],
  ['View fields prioritize relationship, external, add-on, then owned within each type group', viewWorkspace.includes('const VIEW_FIELD_ORIGIN_PRIORITY = {') && viewWorkspace.includes('relationship: 0') && viewWorkspace.includes('external: 1') && viewWorkspace.includes('calculated: 2') && viewWorkspace.includes('owned: 3') && viewWorkspace.includes('VIEW_FIELD_ORIGIN_PRIORITY[left.originKind] - VIEW_FIELD_ORIGIN_PRIORITY[right.originKind]') && viewWorkspace.includes('left.sourceIndex - right.sourceIndex')],
  ['View fields distinguish owned relationship, external, and calculated sources', viewWorkspace.includes("type ViewFieldOriginTone = 'owned' | 'external';") && viewWorkspace.includes('relationship.fieldMappings.forEach') && viewWorkspace.includes("addOrigin(mapping.leftField, 'owned'") && viewWorkspace.includes("addOrigin(mapping.rightField, 'owned'") && /addOrigin\(\s*measure\.outputField,\s*'external',/.test(viewWorkspace) && viewWorkspace.includes("field.origin?.tone ?? 'owned'") && viewWorkspace.includes('field.origin?.sources') && viewStyles.includes('label.origin-owned') && viewStyles.includes('label.origin-external') && viewStyles.includes('label.origin-calculated')],
  ['Owned fields are green, external fields are yellow, and add-on fields are orange with source badges', viewWorkspace.includes('<em>关联</em>') && viewWorkspace.includes('<em>外部</em>') && viewWorkspace.includes('<em>附加</em>') && viewWorkspace.includes('本表字段') && viewWorkspace.includes('外部字段') && viewWorkspace.includes('附加字段') && !viewWorkspace.includes('<em>计算</em>') && viewStyles.includes('--view-owned-color:') && viewStyles.includes('--view-external-color:') && viewStyles.includes('--view-calculated-color:')],
  ['View field quick selectors expose all, clear, and related-only choices', viewWorkspace.includes('>全部</Button>') && viewWorkspace.includes('setDraftColumns([])') && viewWorkspace.includes('setDraftColumns(relatedColumns)') && viewWorkspace.includes('>关联</Button>') && viewWorkspace.includes('fieldOrigins.has(column) || calculatedNames.has(column)') && !viewWorkspace.includes('前 12 个')],
  ['Explicitly empty saved view columns stay empty while missing configuration uses all fields', viewModel.includes('if (!Array.isArray(view.config.columns)) return allColumns;') && viewModel.includes('return configured;') && viewWorkspace.includes('visibleColumns.length ? {') && viewWorkspace.includes('请选择要显示的字段')],
  ['Sort inspector separates vertical row sort from draggable horizontal field order', viewWorkspace.includes('<strong>纵向排序</strong>') && viewWorkspace.includes('<strong>横向排序</strong>') && viewWorkspace.includes('visibleColumns.map((column, index)') && viewWorkspace.includes('data-view-column-order') && viewWorkspace.includes("setPointerCapture(event.pointerId)") && viewWorkspace.includes('onPointerMove={handleColumnPointerMove}') && viewWorkspace.includes('onPointerUp={handleColumnPointerUp}') && viewWorkspace.includes('moveDraftColumnByOffset') && viewStyles.includes('.view-column-order-list') && viewStyles.includes('touch-action: none;')],
  ['View preview keeps a 48px default and two-state fit controls before the right-aligned search and export actions', viewWorkspace.includes('VIEW_DEFAULT_COLUMN_WIDTH = 48') && viewWorkspace.includes('let width = VIEW_DEFAULT_COLUMN_WIDTH;') && !viewWorkspace.includes('getFieldWidth(fieldConfigMap, column)') && viewWorkspace.includes('fitHeader') && viewWorkspace.includes('fitCells') && viewWorkspace.includes('measurePreviewText(row[column])') && viewWorkspace.includes('className="view-fit-toggle"') && (viewWorkspace.match(/type="tertiary"/g) ?? []).length >= 2 && viewWorkspace.includes('aria-pressed={fitHeader}') && viewWorkspace.includes('aria-pressed={fitCells}') && !viewWorkspace.includes('view-min-column-width') && !viewWorkspace.includes('setMinColumnWidth') && viewWorkspace.indexOf('className="view-column-width-tools"') < viewWorkspace.indexOf('<Input placeholder="搜索当前视图"') && viewWorkspace.indexOf('<Input placeholder="搜索当前视图"') < viewWorkspace.indexOf('className="table-action-button primary"') && viewStyles.includes('.view-fit-toggle[aria-pressed="false"]') && viewStyles.includes('.view-fit-toggle[aria-pressed="true"]') && themeFinal.includes('button.view-fit-toggle[aria-pressed="false"]') && themeFinal.includes('button.view-fit-toggle[aria-pressed="true"]')],
  ['Sorting a preview header force-fits only that column cells', viewWorkspace.includes("const [forcedFitColumn, setForcedFitColumn] = useState('');") && viewWorkspace.includes('const fitColumnCells = fitCells || forcedFitColumn === column;') && viewWorkspace.includes('if (fitColumnCells) previewRows.forEach') && viewWorkspace.includes('setForcedFitColumn(column);') && viewWorkspace.includes('[fieldConfigMap, fitCells, fitHeader, forcedFitColumn, previewRows, visibleColumns]')],
  ['View pagination is separated from the preview toolbar', /<div className="full-table-wrap">[\s\S]*?<div className="view-preview-footer">[\s\S]*?<TablePaginationControls/.test(viewWorkspace)],
  ['View styles load as the final app style domain', main.includes("import './styles-views.css';")],
  ['View workspace owns a single fixed-height data surface', viewStyles.includes('.view-workspace {') && viewStyles.includes('overflow: hidden;') && viewStyles.includes('.view-workspace .full-table-wrap') && viewStyles.includes('overflow: auto;')],
  ['Compact desktop uses an overlay inspector', viewStyles.includes('@container bi-viewport (max-width: 1279px)') && viewStyles.includes('.view-workbench.config-open .view-config-panel') && viewStyles.includes('position: absolute;')],
  ['View preview toolbar overrides legacy narrow flex growth', viewStyles.includes('flex-direction: row;') && viewStyles.includes('.view-workspace .view-preview-toolbar > .view-preview-title { min-width: 0; display: flex; flex: 0 1 auto;')],
  ['Mobile preview actions keep content height', viewStyles.includes('.view-workspace .table-preview-actions { width: 100%; flex: 0 0 auto; justify-content: stretch; }')],
  ['Pivot queries stay server-side and use bounded aggregate requests', pivotQueryHook.includes('useTableQueryResult(payload, requests.main, revision)') && pivotModel.includes("mode: 'aggregate'") && pivotModel.includes('PIVOT_QUERY_LIMIT = 1000')],
  ['Pivot totals use independent server queries', pivotModel.includes('rowTotals: hasColumns ? buildPivotAggregateRequest') && pivotModel.includes('columnTotals: hasColumns && definition.showColumnTotals') && pivotModel.includes('grandTotal: needsGrandTotal')],
  ['Pivot matrix supports multiple values and cell drilldown', pivotTable.includes('definition.values.map') && pivotWorkspace.includes('buildPivotCellFilters') && pivotWorkspace.includes('<DashboardDrilldownPanel')],
  ['Pivot view creation is available from both view and source flows', viewDialogs.includes('analysisType') && viewDialogs.includes('透视视图') && sourceWorkspace.includes('新建透视视图') && sourceViewActions.includes('createDefaultPivotConfig')],
  ['New view creation explicitly selects and validates its primary data source', viewDialogs.includes("import Select from '@douyinfe/semi-ui/lib/es/select';") && viewDialogs.includes('sourceModules: NavigationModule[];') && viewDialogs.includes("'analysisType' | 'module'") && viewDialogs.includes('<span>主数据源</span>') && viewDialogs.includes('aria-label="主数据源"') && viewDialogs.includes('placeholder="请选择主数据源"') && viewDialogs.includes('zIndex={1301}') && viewDialogs.includes('onSelect={(_value, option) => {') && viewDialogs.includes('String(option.value)') && !viewDialogs.includes('                filter') && app.includes('sourceModules: tableModules') && sourceViewActions.includes("Toast.warning('请选择有效的主数据源')")],
  ['Saved pivot views render as dedicated dashboard widgets', pivotWorkspace.includes("onAddToDashboard(view, 'pivot', allFields.length)") && dashboardCard.includes("widget.type === 'pivot'") && dashboardPivotCard.includes('<PivotTable')],
  ['Pivot styles provide internal matrix scrolling and sticky headers', main.includes("import './styles-pivot.css';") && pivotStyles.includes('.pivot-table-scroll') && pivotStyles.includes('overflow: auto;') && pivotStyles.includes('position: sticky;')],
];


for (const source of [dashboardFilterPanel, viewWorkspace, dashboardDrilldown, dashboardExportController]) {
  assert.match(source, /exportDetailCsv\(exportRequest, payload,/, 'Detail export entry should use the shared execution path.');
}

async function assertDetailCsvExport() {
  const columns = ['item', 'amount'];
  const rows = [{ item: 'Blue', amount: 0 }];
  const operation = { operationKey: 'operation-a', status: 'succeeded' };
  const query = { tableKey: 'sales', columns, filters: [], search: 'blue', sort: [{ field: 'amount', direction: 'desc' }] };
  const lease = { controller: new AbortController(), operationKey: operation.operationKey };
  const requestScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  const payload = { workspace: { key: requestScope.workspaceKey, userWorkspaceKey: requestScope.userWorkspaceKey }, config: {} };
  const messages = { fileName: 'Synthetic detail', success: (count) => String(count), failure: 'Fallback error' };
  for (const test of [
    { count: 1, expectedSuffix: '' },
    { count: 2, expectedSuffix: '，结果超过 10000 行，已导出前 10000 行' },
    { count: 2, suffix: '；导出上限', expectedSuffix: '；导出上限' },
    { count: 2, stale: true },
    { count: 2, obsoleteScope: true, stale: true },
    { count: 2, obsoleteScope: true },
    { count: 2, preflightBlocked: true },
    { count: 2, missingScope: true },
    { error: new Error('Old scope error'), obsoleteScope: true },
    { error: new Error('Business error'), expectedError: 'Business error' },
    { error: 'unknown failure', expectedError: messages.failure },
    { error: new Error('Late error'), stale: true },
  ]) {
    const events = [];
    let release;
    let current = true;
    let scopeCurrent = !test.preflightBlocked;
    const response = new Promise((resolve, reject) => {
      release = () => test.error ? reject(test.error) : resolve({ tableQuery: { rows, filteredRows: test.count }, operation });
    });
    const { exportDetailCsv } = loadModel('./detailCsvExport', undefined, {
      './workspaceClient': {
        ...loadModel('./workspaceClient'),
        isCurrentWorkspaceRequestScope: (scope) => {
          assert.deepEqual(scope, requestScope);
          return scopeCurrent;
        },
      },
      './sourceApi': { queryTable: (body, options) => {
        assert.deepEqual(body, { ...query, mode: 'detail', limit: 10000, offset: 0 });
        assert.deepEqual(options, { signal: lease.controller.signal, operationKey: operation.operationKey, requestScope });
        events.push('query');
        return response;
      } },
      './fileDownload': { downloadCsv: (name, actualColumns, actualRows) => {
        assert.match(name, /^Synthetic detail_\d{4}-\d{2}-\d{2}$/u);
        assert.equal(actualColumns, columns);
        assert.equal(actualRows, rows);
        events.push('download');
      } },
      '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: {
        success: (message) => { assert.equal(message, '1' + test.expectedSuffix); events.push('success'); },
        error: (message) => { assert.equal(message, test.expectedError); events.push('error'); },
      } },
    });
    const request = {
      begin: (scope) => { assert.deepEqual(scope, requestScope); return lease; },
      canPublish: (value) => {
        assert.equal(value, lease);
        if (!current) return false;
        if (scopeCurrent) return true;
        events.push('abandon');
        return false;
      },
      complete: (value, receipt) => { assert.equal(value, lease); assert.equal(receipt, operation); events.push('complete'); },
      fail: (value, error, fallback) => {
        assert.equal(value, lease);
        assert.equal(error, test.error);
        assert.equal(fallback, messages.failure);
        events.push('fail');
      },
    };
    const done = exportDetailCsv(request, test.missingScope ? { config: {} } : payload, query, { ...messages, truncated: test.suffix });
    current = !test.stale;
    scopeCurrent = !test.obsoleteScope;
    release();
    await done;
    const expected = test.missingScope || test.preflightBlocked ? [] : ['query'];
    if (expected.length && !test.stale) {
      if (test.obsoleteScope) expected.push('abandon');
      else if (test.error) expected.push('fail', 'error');
      else expected.push('download', 'success', 'complete');
    }
    assert.deepEqual(events, expected);
  }
}
await assertDetailCsvExport();

function assertPaginatedTableQuery() {
  const { react, render } = createHookFixture();
  const model = ts.createSourceFile('useTableQueryResult.ts', queryHook, ts.ScriptTarget.Latest, true);
  const pagination = model.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'usePaginatedTableQuery');
  assert.ok(pagination, 'Detail views should share one pagination owner.');
  const { getTableQueryPageCount } = loadModel('./useTableQueryResult');
  let filteredRows = 220;
  let requested;
  const { usePaginatedTableQuery } = compileTypeScriptFixture(ts, pagination.getText(model))({}, {
    ...react,
    DEFAULT_TABLE_QUERY_PAGE_SIZE: 50,
    getTableQueryPageCount,
    useTableQueryResult(_payload, request) {
      requested = request;
      return { result: { filteredRows } };
    },
  });
  const payload = { config: {} };
  const base = { mode: 'detail', tableKey: 'fixture', columns: ['amount'] };
  const firstPage = render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  assert.deepEqual(requested, { ...base, offset: 0, limit: 50 });
  firstPage.setPageIndex(2);
  const thirdPage = render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  assert.equal(thirdPage.pageIndex, 2);
  assert.equal(requested.offset, 100);

  const sorted = { ...base, sort: [{ field: 'amount', direction: 'asc' }] };
  const reset = render(() => usePaginatedTableQuery(payload, sorted, ['view', 'sorted']));
  assert.equal(reset.pageIndex, 0);
  assert.deepEqual(requested, { ...sorted, offset: 0, limit: 50 });
  render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  assert.equal(requested.offset, 0, 'Returning to the prior conditions must keep the reset.');

  const reopened = render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  reopened.setPageIndex(3);
  filteredRows = 85;
  render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  const clamped = render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  assert.equal(clamped.pageIndex, 1);
  assert.equal(requested.offset, 50);
  clamped.setPageSize(100);
  const resized = render(() => usePaginatedTableQuery(payload, base, ['view', 'default']));
  assert.equal(resized.pageIndex, 0);
  assert.deepEqual(requested, { ...base, offset: 0, limit: 100 });
}
assertPaginatedTableQuery();

const findings = checks.filter(([, passed]) => !passed).map(([message]) => message);
console.log(JSON.stringify({
  ok: findings.length === 0,
  checked: [
    'frontend/src/App.tsx',
    'frontend/src/useDashboardWidgetActions.ts',
    'frontend/src/AppPanelBody.tsx',
    'frontend/src/DashboardFilterPanel.tsx',
    'frontend/src/ViewWorkspace.tsx',
    'frontend/src/viewModel.ts',
    'frontend/src/useTableQueryResult.ts',
    'frontend/src/detailCsvExport.ts',
    'frontend/src/FieldPicker.tsx',
    'frontend/src/fieldSemantics.ts',
    'frontend/src/main.tsx',
    'frontend/src/styles-views.css',
    'frontend/src/theme-final.css',
    'frontend/src/PivotViewWorkspace.tsx',
    'frontend/src/pivotModel.ts',
    'frontend/src/usePivotTableData.ts',
    'frontend/src/DashboardPivotWidgetCard.tsx',
    'frontend/src/styles-pivot.css',
  ],
  findings,
}, null, 2));

if (findings.length) process.exit(1);
