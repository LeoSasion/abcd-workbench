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
  const payload = { ...workflowPayload, config: { ...workflowPayload.config, importJobs } };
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
  assert.doesNotMatch(renderJobs([{ ...summaryJob, status }, legacyJob]), /class="workflow-followup-card"/);
}
assert.doesNotMatch(renderJobs([{ ...durableJob, tableKey: '' }]), /class="workflow-followup-card"/);

const checks = [
  ['App imports the extracted workflow workspace', app.includes("import { WorkflowWorkspace } from './WorkflowWorkspace';")],
  ['App renders the extracted workflow workspace', app.includes('<WorkflowWorkspace')],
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
    'frontend/src/workspaceNavigation.ts',
  ],
  findings,
};

console.log(JSON.stringify(result, null, 2));
if (!result.ok) process.exit(1);
