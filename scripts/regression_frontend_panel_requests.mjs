import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
const appPanelBodyPath = path.join(projectRoot, 'frontend/src/AppPanelBody.tsx');
const configPanelPath = path.join(projectRoot, 'frontend/src/ConfigCodePanel.tsx');
const systemStatusPanelPath = path.join(projectRoot, 'frontend/src/SystemStatusPanel.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const systemApiPath = path.join(projectRoot, 'frontend/src/systemApi.ts');
const appPanelBodyText = fs.readFileSync(appPanelBodyPath, 'utf8');
const configPanelText = fs.readFileSync(configPanelPath, 'utf8');
const systemStatusPanelText = fs.readFileSync(systemStatusPanelPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const systemApiText = fs.readFileSync(systemApiPath, 'utf8');
const workspaceNavigation = compileTypeScriptFixture(ts,
  fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceNavigation.ts'), 'utf8'), 'workspaceNavigation.ts')({});
const apiModulesText = `${apiText}\n${systemApiText}`;

const findings = [];
const requirePattern = createPatternRequirement(findings);

function findElement(element, match) {
  if (Array.isArray(element)) return element.map((child) => findElement(child, match)).find(Boolean);
  if (element && match(element)) return element;
  return element?.props && findElement(element.props.children, match);
}

function findLazyPanel(tree) {
  return findElement(tree, (element) => typeof element.type?.load === 'function');
}

function createLazyPanelFixture(exportsByModule, dependencies) {
  const { react, render } = createHookFixture();
  const loads = [];
  const panelModules = {};
  const suspense = Symbol('Suspense');
  const jsx = (type, props) => ({ type, props });
  const imports = {
    ...dependencies,
    react: { ...react, lazy: (load) => ({ load }), Suspense: suspense },
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
  };
  for (const [modulePath, names] of Object.entries(exportsByModule)) {
    const module = { __esModule: true };
    for (const name of names) module[name] = Symbol(name);
    if (names.length === 1) module.default = module[names[0]];
    panelModules[modulePath] = module;
    Object.defineProperty(imports, modulePath, { get() {
      loads.push(modulePath);
      return module;
    } });
  }
  return {
    render,
    compile: (source, fileName) => compileTypeScriptFixture(ts, source, fileName)(imports),
    assertNoEagerImports(owner) {
      const loaded = loads.map((modulePath) => modulePath.slice(2)).join(', ');
      assert.deepEqual(loads, [], `${owner} must not eagerly import ${loaded}.`);
    },
    async assertPanelLoad(panel, modulePath, exportName) {
      assert.ok(panel, `${exportName} should render through React.lazy.`);
      assert.deepEqual(loads, [], `${exportName} should defer its import to the lazy loader.`);
      const loaded = await panel.type.load();
      assert.deepEqual(loads.splice(0), [modulePath], `${exportName} should load only its designated panel module.`);
      assert.equal(loaded.default, panelModules[modulePath][exportName], `${exportName} should resolve its own component.`);
    },
    findSuspendedPanel(tree, panelName) {
      const boundary = findElement(tree, (element) => element.type === suspense && findLazyPanel(element));
      const panel = findLazyPanel(boundary);
      assert.ok(panel, `${panelName} must mount lazily in its Suspense boundary.`);
      return panel;
    },
  };
}

async function assertPanelModulesLoadOnDemand() {
  const panels = [
    ['agentAsk', './AiAssistantPanel', 'AiAssistantPanel'],
    ['talent', './TalentManagementPanel', 'TalentManagementPanel'],
    ['extensionFields', './FormulaManagementPanel', 'FormulaManagementPanel'],
    ['configCode', './AppUtilityPanels', 'ConfigCodePanel'],
    ['settings', './AppUtilityPanels', 'SettingsPanel'],
    ['systemStatus', './AppUtilityPanels', 'SystemStatusPanel'],
    ['tableFields', './AppUtilityPanels', 'TableFieldsPanel'],
  ];
  const modules = {};
  for (const [, modulePath, exportName] of panels) (modules[modulePath] ??= []).push(exportName);
  const fixture = createLazyPanelFixture(modules, {
    '@douyinfe/semi-ui/lib/es/input': 'input',
    './workspaceNavigation': workspaceNavigation,
    './workspaceClient': { getPayloadRequestScopeKey: () => 'synthetic-scope' },
  });
  const { PanelBody } = fixture.compile(appPanelBodyText, 'AppPanelBody.tsx');
  fixture.assertNoEagerImports('AppPanelBody');

  for (const [kind, modulePath, exportName] of panels) {
    const panel = findLazyPanel(PanelBody({ kind, payload: { config: {} }, memberRole: 'owner' }));
    await fixture.assertPanelLoad(panel, modulePath, exportName);
  }
  assert.equal(PanelBody({ kind: null, payload: { config: {} }, memberRole: 'owner' }), null, 'Closing the active panel should remove its component.');
}

await assertPanelModulesLoadOnDemand();

async function assertDashboardPanelsLoadOnDemand() {
  const noop = () => {};
  const panelDependencies = {
    './InterfaceMode': { useStudio: () => false },
    './dashboardMetricValue': { dashboardDataRevision: () => 'revision' },
    './dashboardSourceVersions': { useDashboardSources: () => ({ blocked: new Set() }) },
    './workspaceNavigation': workspaceNavigation,
    './Button': 'button',
    '@douyinfe/semi-ui/lib/es/select': 'select',
    '@douyinfe/semi-ui/lib/es/tag': 'tag',
    '@douyinfe/semi-icons': {},
    './dashboardWidgetPresentation': {},
    './dashboardModel': { inferMeasureColumns: () => [], inferDimensionColumns: () => [], findTableModule: noop, isDateLikeColumn: noop, isIdentifierColumn: noop },
    './dashboardRecommendations': { buildWidgetRecommendations: () => [] },
  };
  const payload = { config: { navigation: [], dashboards: [] }, tableColumns: {}, tableData: {} };
  const layout = { widgets: [], payload };
  const readSource = (fileName) => fs.readFileSync(path.join(projectRoot, 'frontend/src', fileName), 'utf8');
  const drilldownModule = './DashboardDrilldownPanel';
  const drilldownName = 'DashboardDrilldownPanel';
  let drilldown = null;
  const toolbarType = Symbol('DashboardEditorToolbar');
  const inspectorType = Symbol('InspectorPanel');
  const canvasEvents = [];
  let exportCalls = 0;
  const { isActiveOperationStatus } = compileTypeScriptFixture(ts, readSource('operationStatus.ts'))({});
  let exportStatus = 'canceling';
  const exportSummary = { exportActionLabel: 'Fixture detail export', exportUnavailableReason: 'Fixture reason' };
  const editorFixture = createLazyPanelFixture({ [drilldownModule]: [drilldownName] }, {
    ...panelDependencies,
    'react-grid-layout': {}, 'react-grid-layout/core': {},
    './DashboardWidgetCard': {}, './DashboardLayoutSelectionToolbar': {}, './DashboardEditorChrome': { DashboardEditorToolbar: toolbarType },
    './DashboardInspectorPanel': { InspectorPanel: inspectorType }, './OperationFeedback': { ExportOperationFeedback: noop }, './dashboardLayout': {},
    './viewportFloor': { useViewportFloor: () => ({ scale: 1 }) },
    './workspaceClient': { getPayloadRequestScope: noop },
    './useDashboardCanvasLifecycle': { useDashboardCanvasLifecycle: () => ({}) },
    './useDashboardEditorController': { useDashboardEditorController: () => ({
      onCanvasDrop: () => canvasEvents.push('drop'),
      exportRequest: { status: exportStatus, active: isActiveOperationStatus(exportStatus) },
      zoom: 100,
      drilldown,
      effectiveLayout: [],
      onCanvasDragOver: () => canvasEvents.push('enter'),
      exportSummary,
      setDrilldown(value) { drilldown = value; },
      exportFilteredRows: () => { exportCalls++; },
      onCanvasDragLeave: () => canvasEvents.push('leave'),
    }) },
    './useDashboardLayoutSelection': { useDashboardLayoutSelection: () => ({ selectedWidgetIds: [] }) },
    './useDashboardWidgetShortcuts': { useDashboardWidgetShortcuts: noop },
    './useHorizontalPanelResize': { useHorizontalPanelResize: () => noop },
  });
  const editorFile = 'DashboardEditor.tsx';
  const { DashboardEditor } = editorFixture.compile(readSource(editorFile), editorFile);
  const renderEditor = () => editorFixture.render(() => DashboardEditor({ ...layout, readOnly: true }));
  editorFixture.assertNoEagerImports('DashboardEditor');
  const preview = renderEditor();
  assert.ok(!findLazyPanel(preview), 'DashboardDrilldownPanel must not mount while closed.');
  const exportToolbar = findElement(preview, (node) => node.type === toolbarType).props;
  assert.equal(exportToolbar.exportingDashboard, true);
  for (const [status, expected] of [['queued', true], ['running', true], ['failed', false], ['succeeded', false]]) {
    exportStatus = status;
    assert.equal(findElement(renderEditor(), (node) => node.type === toolbarType).props.exportingDashboard, expected, status);
  }
  assert.equal(exportToolbar.exportActionLabel, exportSummary.exportActionLabel);
  assert.equal(exportToolbar.exportUnavailableReason, exportSummary.exportUnavailableReason);
  exportToolbar.onExport();
  assert.equal(exportCalls, 1);
  const canvas = findElement(preview, (node) => node.props?.['aria-labelledby'] === 'dashboard-canvas-heading').props;
  canvas.onDragOver();
  canvas.onDragLeave();
  canvas.onDrop();
  assert.deepEqual(canvasEvents, ['enter', 'leave', 'drop']);
  drilldown = { widget: { id: 'synthetic' } };
  const drilldownPanel = editorFixture.findSuspendedPanel(renderEditor(), drilldownName);
  await editorFixture.assertPanelLoad(drilldownPanel, drilldownModule, drilldownName);
  drilldownPanel.props.onClose();
  assert.ok(!findLazyPanel(renderEditor()), 'DashboardDrilldownPanel should leave the tree after closing.');
  let saves = 0;
  const saveDashboard = () => { saves++; };
  for (const dashboardDirty of [false, true]) {
    const tree = editorFixture.render(() => DashboardEditor({
      ...layout, editMode: true, dashboardDirty, saveDashboard, readOnly: false,
    }));
    const toolbar = findElement(tree, (node) => node.type === toolbarType);
    const inspector = findElement(tree, (node) => node.type === inspectorType);
    assert.equal(toolbar.props.dashboardDirty, dashboardDirty);
    assert.equal(toolbar.props.onSave, saveDashboard);
    assert.equal(inspector.props.dashboardDirty, dashboardDirty);
    assert.equal(inspector.props.saveDashboard, saveDashboard);
    toolbar.props.onSave();
    inspector.props.saveDashboard();
  }
  assert.equal(saves, 4);


  const propertiesModule = './DashboardWidgetPropertiesPanel';
  const propertiesName = 'DashboardWidgetPropertiesPanel';
  const inspectorFixture = createLazyPanelFixture({ [propertiesModule]: [propertiesName] }, {
    ...panelDependencies,
    './tableFieldModel': { getCalculatedFieldNames: () => [], getCalculatedFieldsForTable: () => [] },
    './chartCapabilities': {}, './renderTabList': { renderTabList: noop },
  });
  const inspectorFile = 'DashboardInspectorPanel.tsx';
  const { InspectorPanel } = inspectorFixture.compile(readSource(inspectorFile), inspectorFile);
  const renderInspector = (tab) => inspectorFixture.render(() => InspectorPanel({ ...layout, tab, tableModules: [] }));
  inspectorFixture.assertNoEagerImports('InspectorPanel');
  assert.ok(!findLazyPanel(renderInspector('layers')), 'DashboardWidgetPropertiesPanel must not mount while closed.');
  const propertiesPanel = inspectorFixture.findSuspendedPanel(renderInspector('properties'), propertiesName);
  await inspectorFixture.assertPanelLoad(propertiesPanel, propertiesModule, propertiesName);
  assert.ok(!findLazyPanel(renderInspector('layers')), 'DashboardWidgetPropertiesPanel should leave the tree after changing tabs.');
}

await assertDashboardPanelsLoadOnDemand();

requirePattern(apiModulesText,
  /export async function fetchSystemStatus\(options:\s*[^=\n]+ = \{\}\)[\s\S]*?request\('\/api\/system-status', \{ signal: options\.signal \}, undefined, \{ scope: options\.requestScope \}\)/,
  'fetchSystemStatus-missing-scoped-read', 'fetchSystemStatus should pass the caller signal and optional scope to request().');
requirePattern(apiModulesText,
  /export async function exportConfig\(options:\s*[^=\n]+ = \{\}\)[\s\S]*?request\('\/api\/config-export', \{ signal: options\.signal \}, undefined, \{ scope: options\.requestScope \}\)/,
  'exportConfig-scope-or-signal-missing', 'exportConfig should pass the caller AbortSignal and workspace scope to request().');

const panelBodySection = appPanelBodyText;

requirePattern(
  configPanelText,
  /const loadConfig = useCallback\(async[\s\S]*?exportRequest\.begin\(\)[\s\S]*?exportConfig\(\{ signal: lease\.controller\.signal, requestScope \}\)[\s\S]*?return exportRequest\.cancel/,
  'config-code-export-missing-request-lifecycle',
  'The config-code panel should abort the config export request when the panel closes or changes.',
);
requirePattern(
  panelBodySection,
  /if \(kind === 'configCode'\) return <LazyConfigCodePanel key=\{scopeKey\} payload=\{payload\} onApplied=\{onConfigApplied\} onClose=\{onClose\} \/>/,
  'config-code-panel-delegation-missing',
  'PanelBody should delegate config-code behavior to ConfigCodePanel.',
);
requirePattern(panelBodySection,
  /if \(kind === 'tableFields'\) return <LazyTableFieldsPanel key=\{scopeKey\} payload=\{payload\} activeModule=\{activeModule\} onSaved=\{setPayload\} \/>/,
  'table-fields-scope-mount-missing', 'A new workspace should remount the field editor instead of keeping the old source draft.');
requirePattern(
  appPanelBodyText,
  /const scopeKey = getPayloadRequestScopeKey\(payload\);[\s\S]*?<LazySystemStatusPanel key=\{scopeKey\}/,
  'system-status-scope-mount-missing',
  'An updated workspace payload should remount the status panel and drop pending relationship results from the previous workspace.',
);
requirePattern(
  systemStatusPanelText,
  /const \{ userWorkspaceKey, workspaceKey \} = getPayloadRequestScope\(payload\)[\s\S]*?const loadStatus = useCallback\(async[\s\S]*?if \(!userWorkspaceKey \|\| !workspaceKey\) return;[\s\S]*?statusRequest\.begin\(\)[\s\S]*?fetchSystemStatus\(\{ signal: lease\.controller\.signal, requestScope: \{ userWorkspaceKey, workspaceKey \} \}\)[\s\S]*?useEffect\(\(\) => \{[\s\S]*?void loadStatus\(\)[\s\S]*?return statusRequest\.cancel/,
  'system-status-missing-request-lifecycle',
  'The system-status panel should read the displayed workspace and abort when the panel closes or changes.',
);
requirePattern(
  configPanelText,
  /exportRequest\.isCurrent\(lease\)[\s\S]*?setBusy\(false\)/,
  'config-code-missing-aborted-guard',
  'The config-code panel should avoid writing state after its request is aborted.',
);
requirePattern(
  configPanelText,
  /onClick=\{\(\) => void loadConfig\(true\)\}/,
  'config-code-refresh-bypasses-shared-lifecycle',
  'Manual config refresh should reuse the guarded loadConfig lifecycle.',
);
requirePattern(
  systemStatusPanelText,
  /statusRequest\.isCurrent\(lease\)[\s\S]*?setBusy\(false\)/,
  'system-status-missing-aborted-guard',
  'The system-status panel should avoid writing state after its request is aborted.',
);

async function assertConfigDraftSurvivesPendingRead() {
  const { react, render } = createHookFixture();
  const jsx = (type, props) => ({ type, props });
  const pendingReads = [];
  const messages = [];
  const scope = { userWorkspaceKey: 'config-user', workspaceKey: 'config-sandbox' };
  const lease = { controller: new AbortController() };
  const request = { begin: () => lease, isCurrent: (candidate) => candidate === lease, finish() {}, cancel() {} };
  const { ConfigCodePanel } = compileTypeScriptFixture(ts, configPanelText, 'ConfigCodePanel.tsx')({
    react,
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './Button': 'button',
    '@douyinfe/semi-ui/lib/es/input': 'input',
    '@douyinfe/semi-ui/lib/es/toast': { success: (message) => messages.push(message) },
    '@douyinfe/semi-icons': {},
    './AppDialogFrame': {},
    './api': { exportConfig: (options) => {
      assert.deepEqual(options, { signal: lease.controller.signal, requestScope: scope });
      return new Promise((resolve) => pendingReads.push(resolve));
    } },
    './dashboardModel': { formatCompactNumber: String },
    './fileDownload': {},
    './useLatestRequest': { useLatestRequest: () => request },
    './useMetadataActionChannel': { useMetadataActionChannel: () => ({}) },
    './workspaceClient': { getPayloadRequestScope: () => scope, isCurrentWorkspaceRequestScope: () => true },
  });
  const panel = () => render(() => ConfigCodePanel({}));
  const textarea = () => findElement(panel(), (element) => element.type === 'textarea').props;
  const reload = () => findElement(panel(), (element) => element.type === 'button' && element.props.children === '重新读取').props;
  const draft = '{"tables":{"local draft":[]}}';
  const config = { tables: { 'server export': [] }, exportedAt: '2026-01-01T00:00:00Z' };
  textarea().onChange({ currentTarget: { value: draft } });
  pendingReads.shift()(config);
  await Promise.resolve();
  assert.equal(textarea().value, draft, 'Opening configuration must retain edits made after the read started.');
  assert.equal(reload().loading, false);

  reload().onClick();
  pendingReads.shift()(config);
  await Promise.resolve();
  assert.equal(textarea().value, JSON.stringify(config, null, 2), 'Explicit reload replaces the earlier draft if no new edits occur.');

  reload().onClick();
  textarea().onChange({ currentTarget: { value: draft } });
  pendingReads.shift()(config);
  await Promise.resolve();
  assert.equal(textarea().value, draft, 'Manual reloading must retain edits made after the read started.');
  assert.equal(reload().loading, false);
  assert.deepEqual(messages, ['已重新读取当前配置']);
}

await assertConfigDraftSurvivesPendingRead();

async function assertStatusRelationshipCandidatesFollowDisplayedConfig() {
  const { react, render } = createHookFixture();
  const jsx = (type, props) => ({ type, props });
  const pendingReads = [];
  const scope = { userWorkspaceKey: 'status-user', workspaceKey: 'status-sandbox' };
  const lease = { controller: new AbortController() };
  const request = { begin: () => lease, isCurrent: (candidate) => candidate === lease, finish() {}, cancel() {} };
  const { SystemStatusPanel } = compileTypeScriptFixture(ts, systemStatusPanelText, 'SystemStatusPanel.tsx')({
    react,
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './Button': 'button',
    '@douyinfe/semi-ui/lib/es/empty': 'empty',
    '@douyinfe/semi-ui/lib/es/tag': 'tag',
    '@douyinfe/semi-ui/lib/es/toast': {},
    '@douyinfe/semi-icons': {},
    './systemApi': { fetchSystemStatus: () => new Promise((resolve) => pendingReads.push(resolve)) },
    './relationshipApi': {},
    './chartCapabilities': {},
    './dashboardModel': { findTableModule: () => undefined, formatCompactNumber: String },
    './relationshipValidation': {},
    './relationshipModel': { relationshipJoinTypeLabel: String },
    './useLatestRequest': { useLatestRequest: () => request },
    './useMetadataActionChannel': { useMetadataActionChannel: () => ({}) },
    './workspaceClient': { getPayloadRequestScope: () => scope },
  });
  const inputs = { leftTableKey: 'orders', rightTableKey: 'payments', joinType: 'left' };
  const fieldMappings = [{ leftField: 'order', rightField: 'order_id' }, { leftField: 'store', rightField: 'store_id' }];
  const modules = [fieldMappings, [...fieldMappings].reverse()].map((mappings, index) => ({
    moduleKey: String(index), title: String(index), config: { dataMode: 'relationship', relationship: { ...inputs, fieldMappings: mappings } },
  }));
  let reads = 0;
  const saved = { ...inputs, get fieldMappings() { reads++; return fieldMappings; } };
  const draw = (relationships) => render(() => SystemStatusPanel({
    payload: { config: { dashboardModules: modules, relationships } }, memberRole: 'owner',
  }));
  const matchingButtons = (element) => {
    if (Array.isArray(element)) return element.flatMap(matchingButtons);
    if (element?.type === 'button' && element.props.children.includes('关联')) return [element.props.disabled];
    return element?.props ? matchingButtons(element.props.children) : [];
  };
  const relationships = [saved];
  draw(relationships);
  draw(relationships);
  assert.equal(reads, 0, 'The hidden candidate list should not examine saved mappings while status is loading.');
  pendingReads.shift()({
    health: { ok: true, errors: [], warnings: [] }, summary: {}, tables: [], dashboards: [],
    widgets: { byType: {}, byDataMode: {} }, relationships: {}, notes: [], recommendedCommands: [],
  });
  await Promise.resolve();
  assert.deepEqual(matchingButtons(draw(relationships)), [true, false]);
  assert.deepEqual(matchingButtons(draw(relationships)), [true, false]);
  assert.equal(reads, 1, 'The report and same-input rerenders should share one index of saved mappings.');
  const replacement = [{ ...inputs, fieldMappings: modules[1].config.relationship.fieldMappings }];
  assert.deepEqual(matchingButtons(draw(replacement)), [false, true], 'A new saved catalog must recompute both candidate states.');
}

await assertStatusRelationshipCandidatesFollowDisplayedConfig();

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    systemApi: 'frontend/src/systemApi.ts',
    appPanelBody: 'frontend/src/AppPanelBody.tsx',
    dashboardEditor: 'frontend/src/DashboardEditor.tsx',
    dashboardInspector: 'frontend/src/DashboardInspectorPanel.tsx',
    configPanel: 'frontend/src/ConfigCodePanel.tsx',
    systemStatusPanel: 'frontend/src/SystemStatusPanel.tsx',
  },
  signalApiFunctions: ['fetchSystemStatus', 'exportConfig'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
