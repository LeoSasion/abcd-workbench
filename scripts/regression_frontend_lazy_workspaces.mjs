import fs from 'fs';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import path from 'path';
import { fileURLToPath } from 'url';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';
import { checkMultiUpdate } from './lib/multi_update_checks.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const ts = createRequire(path.join(projectRoot, 'frontend/package.json'))('typescript');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const lazyModulesPath = path.join(projectRoot, 'frontend', 'src', 'appLazyModules.tsx');
const boundaryPath = path.join(projectRoot, 'frontend', 'src', 'WorkspaceLoadBoundary.tsx');
const navigationPath = path.join(projectRoot, 'frontend', 'src', 'AppNavigationRail.tsx');
const workspaceSwitcherPath = path.join(projectRoot, 'frontend', 'src', 'WorkspaceSwitcher.tsx');
const appText = fs.readFileSync(appPath, 'utf8');
const lazyModulesText = fs.readFileSync(lazyModulesPath, 'utf8');
const boundaryText = fs.readFileSync(boundaryPath, 'utf8');
const navigationText = fs.readFileSync(navigationPath, 'utf8');
const workspaceSwitcherText = fs.readFileSync(workspaceSwitcherPath, 'utf8');

const workspaces = [
  { module: 'WorkflowWorkspace', component: 'LazyWorkflowWorkspace', label: '工作流' },
  { module: 'SourceWorkspace', component: 'LazySourceWorkspace', label: '数据源' },
  { module: 'ViewWorkspace', component: 'LazyViewWorkspace', label: '视图' },
  { module: 'RelationshipWorkspace', component: 'LazyRelationshipWorkspace', label: '关联' },
  { module: 'JobsWorkspace', component: 'LazyJobsWorkspace', label: '导入任务' },
];

const findings = [];
for (const workspace of workspaces) {
  const escapedModule = workspace.module.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (new RegExp(`import\\s+\\{[^}]*${escapedModule}[^}]*\\}\\s+from\\s+['\"]\\./${escapedModule}['\"]`).test(`${appText}\n${lazyModulesText}`)) {
    findings.push({ rule: `${workspace.module}-static-import`, detail: `${workspace.module} must not return to the initial app chunk.` });
  }
  if (!appText.includes(`<${workspace.component}`)) {
    findings.push({ rule: `${workspace.module}-render-path-missing`, detail: `Missing render path for ${workspace.module}.` });
  }
  if (!appText.includes(`fallback={<WorkspaceLoading label="${workspace.label}" />}`)) {
    findings.push({ rule: `${workspace.module}-loading-state-missing`, detail: `${workspace.module} must expose a stable Suspense loading state.` });
  }
}

async function assertLazyLoaders() {
  const modules = [
    ...workspaces.map(({ module }) => ({ module, preloaded: true })),
    { module: 'DashboardEditor', preloaded: true },
    { module: 'AppPanelBody', exported: 'PanelBody', preloaded: true },
    { module: 'WorkspaceSwitcher', exported: 'default' },
    { module: 'WorkspaceAccessRecovery' },
  ].map((spec) => ({ exported: spec.module, ...spec, component: () => null }));
  const imports = new Map(modules.map((spec) => ['./' + spec.module, spec]));
  const actualLoads = [];
  const lazyRenderLoads = [];
  const output = ts.transpileModule(lazyModulesText, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const entries = {};
  let nextError;
  new Function('require', 'exports', output)((specifier) => {
    if (specifier === 'react') {
      return { lazy: (load) => ({ load: () => { lazyRenderLoads.push(load); return load(); } }) };
    }
    const spec = imports.get(specifier);
    assert.ok(spec, 'Unexpected module ' + specifier);
    actualLoads.push(spec.module);
    if (nextError) throw nextError;
    return { __esModule: true, default: () => 'wrong component', [spec.exported]: spec.component };
  }, entries);
  assert.deepEqual(actualLoads, [], 'Importing the registry must not load any workspace.');
  for (const { module, preloaded, component } of modules) {
    const start = actualLoads.length;
    const loadCount = lazyRenderLoads.length;
    const preload = entries['preload' + module];
    if (preloaded) {
      assert.equal(preload(), undefined);
      await new Promise(setImmediate);
      assert.deepEqual(actualLoads.slice(start), [module], 'A preload imports only its own module.');
      assert.equal(lazyRenderLoads.length, loadCount, 'A preload does not render or settle React lazy state.');
      nextError = new Error(module + ' fixture failed download');
      assert.equal(preload(), undefined);
      await new Promise(setImmediate);
      assert.deepEqual(actualLoads.slice(start), [module, module], 'A failing preload still imports only its own module.');
    } else {
      assert.equal(preload, undefined);
      nextError = new Error(module + ' fixture failed download');
    }
    const loader = entries['Lazy' + module];
    await assert.rejects(loader.load(), (error) => error === nextError, 'Render imports must expose failures to the boundary.');
    nextError = undefined;
    assert.equal((await loader.load()).default, component, 'The loader must select the owning component export from its own module.');
    assert.deepEqual(actualLoads.slice(-2), [module, module]);
  }
}

try {
  await assertLazyLoaders();
} catch (error) {
  findings.push({ rule: 'workspace-lazy-runtime', detail: String(error) });
}

async function assertConnectorImportTab() {
  const { react, render } = createHookFixture();
  const suspense = Symbol('Suspense');
  const connectorExport = Symbol('ConnectorConfigSection');
  const loads = [];
  const jsx = (type, props, key) => ({ type, props, key });
  const compile = (name, imports = {}) => compileTypeScriptFixture(ts,
    fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8'), name)(imports);
  const workspaceClient = compile('workspaceClient.ts');
  const noop = () => {};
  const { TableImportPanel } = compile('TableImportPanel.tsx', {
    react: { ...react, Suspense: suspense, lazy: (load) => ({ load }) },
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: Symbol('Fragment') },
    './workspaceNavigation': compile('workspaceNavigation.ts'),
    './workspaceClient': workspaceClient,
    './Button': {},
    '@douyinfe/semi-ui/lib/es/select': {},
    '@douyinfe/semi-ui/lib/es/toast': {},
    '@douyinfe/semi-icons': {},
    './dashboardModel': {},
    './metadataImpact': { getSourceAssets: () => null },
    './ImportUpdateChoices': {},
    './ImportReservation': {},
    './InterfaceMode': { useStudio: () => false },
    './importJobModel': {},
    './importOptions': compile('importOptions.ts'),
    './OperationFeedback': {},
    './tabKeyboardNavigation': compile('tabKeyboardNavigation.ts'),
    './styles-import.css': {},
    './usePersistentImportTask': {
      usePersistentImportTask: () => ({ phase: 'idle', resetForFile: noop, resumeSealedPreview: noop }),
    },
    get './ConnectorConfigSection'() {
      loads.push('ConnectorConfigSection');
      return { __esModule: true, ConnectorConfigSection: connectorExport, default: Symbol('unexpected default export') };
    },
  });
  const find = (tree, match) => {
    if (Array.isArray(tree)) return tree.map((child) => find(child, match)).find(Boolean);
    return tree?.props && (match(tree) ? tree : find(tree.props.children, match));
  };
  const findId = (tree, id) => find(tree, ({ props }) => props.id === id);
  const assertDeferred = async (message) => {
    await new Promise(setImmediate);
    assert.deepEqual(loads, [], message);
  };
  await assertDeferred('Evaluating the import panel must not load connector configuration.');

  const table = { type: 'table', tableKey: 'source-a' };
  const connectors = [{ connectorKey: 'fixture-connector' }];
  const workspace = { userWorkspaceKey: 'user-a', key: 'sandbox-a' };
  const payload = {
    workspace,
    config: {
      connectors, tableImportPolicies: [],
      navigation: [table, { type: 'table', tableKey: 'reference-table' }],
      referenceSources: [{ tableKey: 'reference-table', kind: 'system-reference' }],
    },
    tableColumns: {},
  };
  const actions = { onSave: () => {}, onDelete: () => {}, onSync: () => {} };
  const draw = (scope = workspace) => render(() => TableImportPanel({
    payload: { ...payload, workspace: scope }, contextTableKey: '', memberRole: 'owner',
    connectorActions: actions, onExitBlockedChange: noop, importPreset: null,
  }));
  const fileView = draw();
  const tab = findId(fileView, 'import-entry-connector-tab');
  assert.ok(tab, 'Upload must expose an entry tab for connector configuration.');
  assert.equal(tab.props.role, 'tab');
  assert.equal(tab.props['aria-selected'], false);
  assert.equal(tab.props['aria-controls'], 'import-entry-connector-panel');
  const upload = findId(fileView, 'import-entry-file-panel');
  assert.ok(upload, 'The import panel must start on the upload tab.');
  assert.equal(upload.props.role, 'tabpanel');
  assert.equal(upload.props['aria-labelledby'], 'import-entry-file-tab');
  assert.ok(find(upload, ({ type, props }) => type === 'input' && props.type === 'file'));
  assert.equal(findId(fileView, 'import-entry-connector-panel'), undefined);
  await assertDeferred('Rendering the upload tab must not load connector configuration.');

  tab.props.onClick();
  const connectorView = draw();
  const connectorPanel = findId(connectorView, 'import-entry-connector-panel');
  assert.ok(connectorPanel, 'Selecting the connector tab should open its configuration panel.');
  assert.equal(connectorPanel.props.role, 'tabpanel');
  assert.equal(connectorPanel.props['aria-labelledby'], tab.props.id);
  assert.equal(findId(connectorView, tab.props.id).props['aria-selected'], true);
  assert.equal(findId(connectorView, 'import-entry-file-panel'), undefined);
  const boundary = find(connectorPanel, ({ type }) => type === suspense);
  const lazy = find(boundary, ({ type }) => typeof type?.load === 'function');
  assert.ok(lazy, 'The connector tab must render its configuration through Suspense and React.lazy.');
  assert.equal(find(fileView, ({ type }) => type === lazy.type), undefined);
  assert.equal(lazy.key, 'user-a:sandbox-a');
  assert.equal(lazy.props.visible, true);
  assert.equal(lazy.props.connectors, connectors);
  assert.deepEqual(lazy.props.tableModules, [table]);
  assert.equal(lazy.props.memberRole, 'owner');
  for (const [name, callback] of Object.entries(actions)) assert.equal(lazy.props[name], callback);
  await assertDeferred('Selecting the connector tab must defer its import until the lazy component loads.');
  assert.equal((await lazy.type.load()).default, connectorExport);
  assert.deepEqual(loads, ['ConnectorConfigSection']);

  for (const next of [{ ...workspace, userWorkspaceKey: 'user-b' }, { ...workspace, key: 'sandbox-b' }]) {
    const nextConnector = find(draw(next), ({ type }) => type === lazy.type);
    assert.ok(nextConnector, 'Changing either displayed workspace key must retain the connector entry.');
    assert.equal(nextConnector.key, workspaceClient.getPayloadRequestScopeKey({ ...payload, workspace: next }));
    assert.notEqual(nextConnector.key, lazy.key);
  }
  lazy.props.onClose();
  const closed = draw();
  assert.ok(findId(closed, 'import-entry-file-panel'));
  assert.equal(findId(closed, 'import-entry-connector-panel'), undefined);
  assert.equal(find(closed, ({ type }) => type === lazy.type), undefined);
  await new Promise(setImmediate);
  assert.deepEqual(loads, ['ConnectorConfigSection'], 'Closing the connector configuration must not import it again.');
}

try {
  await assertConnectorImportTab();
} catch (error) {
  findings.push({ rule: 'connector-import-lazy-runtime', detail: String(error) });
}

try {
  await checkMultiUpdate(ts, projectRoot);
} catch (error) {
  findings.push({ rule: 'multi-update-runtime', detail: error.stack || String(error) });
}

for (const contract of [
  ['error-boundary', boundaryText.includes('getDerivedStateFromError') && boundaryText.includes('componentDidCatch')],
  ['reload-recovery', boundaryText.includes('window.location.reload()')],
  ['navigation-preload', navigationText.includes('onMouseEnter={onIntent}') && navigationText.includes('onFocus={onIntent}')],
  ['side-sheet-error-boundary', /<SideSheet[\s\S]*?<WorkspaceLoadBoundary[\s\S]*?label="操作面板"[\s\S]*?<LazyAppPanelBody/.test(appText)],
  ['workspace-inline-icon-accessibility', /<IconArchive aria-hidden="true" \/> 回收站/.test(workspaceSwitcherText) && /<IconPlus aria-hidden="true" \/> 新建/.test(workspaceSwitcherText)],
]) {
  if (!contract[1]) findings.push({ rule: contract[0], detail: `Lazy workspace contract missing: ${contract[0]}.` });
}

console.log(JSON.stringify({
  ok: findings.length === 0,
  checked: ['frontend/src/App.tsx', 'frontend/src/appLazyModules.tsx', 'frontend/src/AppNavigationRail.tsx', 'frontend/src/WorkspaceLoadBoundary.tsx', 'frontend/src/WorkspaceSwitcher.tsx', 'frontend/src/TableImportPanel.tsx', 'frontend/src/MultiUpdatePanel.tsx'],
  lazyWorkspaces: workspaces.map((workspace) => workspace.module),
  findings,
}, null, 2));

process.exit(findings.length ? 1 : 0);
