import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternForbidder, createPatternRequirement } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const formulaManagementPanelPath = path.join(projectRoot, 'frontend/src/FormulaManagementPanel.tsx');
const formulaCatalogListsPath = path.join(projectRoot, 'frontend/src/FormulaCatalogLists.tsx');
const formulaEditorDialogPath = path.join(projectRoot, 'frontend/src/FormulaEditorDialog.tsx');
const formulaManagementModelPath = path.join(projectRoot, 'frontend/src/formulaManagementModel.ts');
const formulaUsageIndexPath = path.join(projectRoot, 'frontend/src/formulaUsageIndex.ts');
const inspectorPath = path.join(projectRoot, 'frontend/src/DashboardInspectorPanel.tsx');
const widgetPropertiesPath = path.join(projectRoot, 'frontend/src/DashboardWidgetPropertiesPanel.tsx');
const dashboardEditorPath = path.join(projectRoot, 'frontend/src/DashboardEditor.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const formulaApiPath = path.join(projectRoot, 'frontend/src/formulaApi.ts');
const appText = fs.readFileSync(appPath, 'utf8');
const formulaManagementPanelText = fs.readFileSync(formulaManagementPanelPath, 'utf8');
const formulaCatalogListsText = fs.readFileSync(formulaCatalogListsPath, 'utf8');
const formulaEditorDialogText = fs.readFileSync(formulaEditorDialogPath, 'utf8');
const formulaManagementModelText = fs.readFileSync(formulaManagementModelPath, 'utf8');
const formulaUsageIndexText = fs.readFileSync(formulaUsageIndexPath, 'utf8');
const inspectorText = fs.readFileSync(inspectorPath, 'utf8');
const widgetPropertiesText = fs.readFileSync(widgetPropertiesPath, 'utf8');
const dashboardEditorText = fs.readFileSync(dashboardEditorPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const formulaApiText = fs.readFileSync(formulaApiPath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);
const forbidPattern = createPatternForbidder(findings);

const signalApiFunctions = [
  'updateCalculatedFields',
  'previewFormula',
  'suggestFormula',
  'saveCalculatedFormula',
  'deleteCalculatedFormula',
  'saveMetricFormula',
  'deleteMetricFormula',
];

for (const functionName of signalApiFunctions) {
  const functionPattern = new RegExp(`export\\s+async\\s+function\\s+${functionName}\\([\\s\\S]*?options:\\s*[^=\\n]+?\\s*=\\s*\\{\\}[\\s\\S]*?postJson\\([\\s\\S]*?,\\s*options\\)[\\s\\S]*?\\n\\}`);
  requirePattern(
    formulaApiText,
    functionPattern,
    `${functionName}-missing-abort-signal`,
    `${functionName} should accept an AbortSignal option and pass it to request().`,
  );
}
requirePattern(apiText, /export (?:\*|\{[\s\S]*?previewFormula[\s\S]*?updateCalculatedFields[\s\S]*?\}) from '\.\/formulaApi';/, 'formula-api-barrel-missing', 'The public API barrel should preserve formula API imports for existing callers.');

const panelBodySection = formulaManagementPanelText;
const inspectorSection = widgetPropertiesText;

requirePattern(panelBodySection, /FormulaRowFieldList[\s\S]*?FormulaMetricList[\s\S]*?FormulaEditorDialog/, 'formula-management-child-boundaries-missing', 'Formula management should delegate row cards, metric cards, and editor rendering to owned child modules.');
forbidPattern(panelBodySection, /className="extension-field-card|className="formula-editor-backdrop/, 'formula-management-presentation-reinlined', 'Formula management should not re-inline extracted catalog cards or editor dialog markup.');
requirePattern(formulaCatalogListsText, /export function FormulaRowFieldList[\s\S]*?missingCalculatedDependencies[\s\S]*?onUpdate[\s\S]*?onOpen[\s\S]*?onRemove/, 'formula-row-catalog-incomplete', 'The row formula catalog should own dependency, edit, copy, and delete presentation.');
requirePattern(formulaCatalogListsText, /export function FormulaMetricList[\s\S]*?getMetricFormulaUsage[\s\S]*?编辑公式[\s\S]*?复制[\s\S]*?删除/, 'formula-metric-catalog-incomplete', 'The metric formula catalog should own usage and action presentation.');
requirePattern(formulaEditorDialogText, /<AppDialogFrame[\s\S]*?formula-template-row[\s\S]*?formula-preview-table/, 'formula-editor-dialog-incomplete', 'The formula editor child should keep templates and preview results together inside the shared dialog frame.');
requirePattern(formulaEditorDialogText, /(?=[\s\S]*onClick=\{onPreview\})(?=[\s\S]*onClick=\{onSubmit\})/, 'formula-editor-actions-incomplete', 'The formula editor child should expose preview and save actions.');
for (const helper of ['calculatedDependencyEntries', 'missingCalculatedDependencies']) {
  requirePattern(formulaManagementModelText, new RegExp(`export function ${helper}`), `formula-model-${helper}-missing`, `Formula model should own ${helper}.`);
}
for (const helper of ['buildFormulaUsageIndex', 'getCalculatedFieldUsage', 'getMetricFormulaUsage']) {
  requirePattern(formulaUsageIndexText, new RegExp(`export function ${helper}`), `formula-usage-${helper}-missing`, `Formula usage index should own ${helper}.`);
}
requirePattern(
  formulaManagementModelText,
  /export const LEGACY_TALENT_LOOKUP_FORMULA = 'talent_nickname_lookup';[\s\S]*?export function isLegacyTalentLookupField[\s\S]*?export function manageableCalculatedFields[\s\S]*?\.filter\(\(field\) => !isLegacyTalentLookupField\(field\)\)/,
  'legacy-talent-formula-boundary-missing',
  'The formula model should keep one explicit compatibility boundary for historical talent lookup fields.',
);
requirePattern(
  panelBodySection,
  /useFormulaCatalogDraft\(payload\.config\.calculatedFields,/,
  'legacy-talent-formula-initialization-filter-missing',
  'Formula management should exclude historical talent lookup fields when initializing its editable draft.',
);
requirePattern(
  panelBodySection,
  /const \{ fields: calculatedDraft, originalFields \} = catalogDraft[\s\S]*?const count = originalFields\.filter/,
  'legacy-talent-formula-count-filter-missing',
  'Table selectors, summaries, usage, dependency, and change counts should use only manageable calculated fields.',
);
requirePattern(
  formulaManagementModelText,
  /达人跨表规则请到“关联建模”按需配置[\s\S]*?历史达人匹配规则仅供查询兼容，不可在此编辑/,
  'legacy-talent-formula-migration-copy-missing',
  'Formula management should explain that historical talent matching is compatibility-only and new work belongs to relationship modeling.',
);
requirePattern(
  panelBodySection,
  /onClick=\{catalogDraft\.restore\}/,
  'legacy-talent-formula-restore-filter-missing',
  'Restoring the formula draft must not reintroduce historical talent lookup fields.',
);
requirePattern(
  panelBodySection,
  /useEffect\(\(\) => \{[\s\S]*?setFormulaEditor\(null\)[\s\S]*?setFormulaPreview\(null\)[\s\S]*?return cancel;\s*\}, \[userWorkspaceKey, workspaceKey, calculatedTableKey, cancel\]/,
  'formula-workspace-request-reset-missing',
  'Switching workspaces should cancel formula requests and discard editor state from the previous workspace.',
);

requirePattern(panelBodySection, /const formulaRequest = useLatestRequest\(\);[\s\S]*?const \{ begin, cancel, finish, isCurrent \} = formulaRequest/, 'panel-formula-request-channel-missing', 'Formula management should use the shared request channel.');
requirePattern(panelBodySection, /\bfinish\(lease\)/, 'panel-formula-finish-missing', 'Formula management should release completed request leases.');
requirePattern(panelBodySection, /cancelFormulaRequest/, 'panel-formula-missing-cancel-helper', 'Formula management panel should cancel stale formula requests when the editor changes or closes.');
requirePattern(panelBodySection, /const lease = \bbegin\(\)/, 'panel-formula-missing-begin-helper', 'Formula management panel should start each formula request through a lifecycle helper.');
requirePattern(panelBodySection, /\bisCurrent\(lease\)/, 'panel-formula-missing-current-check', 'Formula management panel should verify the active request before writing state.');
requirePattern(panelBodySection, /previewFormula\([\s\S]*?requestOptions\(lease, formulaEditor\.requestScope\)\)/, 'panel-formula-preview-missing-signal', 'Formula preview should pass the current lease signal.');
requirePattern(panelBodySection, /const options = requestOptions\(lease, requestScope\);[\s\S]*?saveCalculatedFormula\([\s\S]*?\}, options\)/, 'panel-row-formula-save-missing-signal', 'Row formula save should pass the current lease signal.');
requirePattern(panelBodySection, /const options = requestOptions\(lease, requestScope\);[\s\S]*?saveMetricFormula\([\s\S]*?\}, options\)/, 'panel-metric-formula-save-missing-signal', 'Metric formula save should pass the current lease signal.');
requirePattern(panelBodySection, /async function removeFormulaItem[\s\S]*?const options = requestOptions\(lease\);[\s\S]*?deleteCalculatedFormula\([^;\n]*?, options\)/, 'panel-row-formula-delete-missing-signal', 'Row formula delete should pass the current lease signal.');
requirePattern(panelBodySection, /async function removeFormulaItem[\s\S]*?const options = requestOptions\(lease\);[\s\S]*?deleteMetricFormula\([^;\n]*?, options\)/, 'panel-metric-formula-delete-missing-signal', 'Metric formula delete should pass the current lease signal.');

requirePattern(inspectorSection, /const \{ cancel: cancelWidgetFormulaRequest, run: runWidgetFormulaRequest \} = useMetadataActionChannel\(resetFormulaAction\)/, 'widget-formula-request-channel-missing', 'Widget formula requests must use the shared scoped lifecycle.');
requirePattern(inspectorSection, /useLayoutEffect\(\(\) => \{\s*setWidgetFormulaPreview\(null\);\s*return cancelWidgetFormulaRequest;\s*\}, \[selectedWidget\?\.id, selectedTableKey, selectedWidget\?\.metricFormulaText,\s*requestScope\?\.userWorkspaceKey, requestScope\?\.workspaceKey, cancelWidgetFormulaRequest\]/, 'widget-formula-ownership-missing', 'Changing the widget, source, formula, or workspace should cancel the old widget formula request.');
for (const endpoint of ['previewFormula', 'suggestFormula']) {
  requirePattern(inspectorSection,
    new RegExp('runWidgetFormulaRequest\\(requestScope, \\(options\\) => ' + endpoint + '\\(\\{[^;]*?\\}, options\\)'),
    endpoint + '-widget-scope-missing', 'Widget formula requests must forward the scoped lifecycle options.');
}
requirePattern(dashboardEditorText, /import \{[^}]*InspectorPanel[^}]*\} from '.\/DashboardInspectorPanel'/, 'dashboard-inspector-delegation-missing', 'DashboardEditor should delegate inspector behavior to DashboardInspectorPanel.');
forbidPattern(appText, /function InspectorPanel\(/, 'dashboard-inspector-reinlined', 'App should not re-inline the extracted dashboard inspector.');

requirePattern(
  panelBodySection,
  /const requestScope = payload\.config\.preferenceSettings\?\.context \?\? getWorkspaceRequestScope\(payload\.workspace\);\s*const \{ userWorkspaceKey, workspaceKey \} = requestScope;\s*const navigationKey = JSON\.stringify\(\[userWorkspaceKey, workspaceKey, activeTableKey\]\)/,
  'formula-catalog-navigation-identity-missing',
  'The formula catalog must compare both workspace keys and the host source rather than equivalent payload references.',
);
requirePattern(
  panelBodySection,
  /const followNavigation = lastNavigation\.current !== navigationKey;[\s\S]*?setCalculatedTableKey\(\(current\) => resolveFormulaCatalogTable\(\s*tableModules, originalFields, \[current, activeTableKey, contextTableKey\], followNavigation,/,
  'formula-catalog-manual-source-lost',
  'Refresh should preserve a valid manual source choice until the host source or workspace changes.',
);
requirePattern(
  panelBodySection,
  /function openFormulaEditor[\s\S]*?setFormulaEditor\(\{[\s\S]*?tableKey: calculatedTableKey[\s\S]*?async function previewFormulaEditor[\s\S]*?previewFormula\(\{[\s\S]*?tableKey: formulaEditor\.tableKey[\s\S]*?async function submitFormulaEditor[\s\S]*?formulaPreview\?\.tableKey !== formulaEditor\.tableKey \|\| formulaPreview\.formulaText !== formulaEditor\.formulaText\.trim\(\)[\s\S]*?const \{ tableKey,[^\n]+\} = formulaEditor;[\s\S]*?saveCalculatedFormula\(tableKey[\s\S]*?saveMetricFormula\(tableKey[\s\S]*?<FormulaEditorDialog[\s\S]*?preview=\{formulaPreview\}[\s\S]*?sourceColumns=\{payload\.tableColumns\[formulaEditor\.tableKey\]/,
  'formula-editor-target-drift',
  'The editor must keep the original source for its preview, both saves and the available fields.',
);

requirePattern(
  panelBodySection,
  /tableKey: calculatedTableKey,\s*requestScope,[\s\S]*?function requestOptions[\s\S]*?return \{ signal: lease\.controller\.signal, requestScope: scope \};[\s\S]*?function canPublish[\s\S]*?isCurrent\(lease\) && isCurrentWorkspaceRequestScope\(scope\)[\s\S]*?async function previewFormulaEditor\(\) \{\s*if \(!formulaEditor\?\.tableKey \|\| !isCurrentWorkspaceRequestScope\(formulaEditor\.requestScope\)\) return;[\s\S]*?if \(!canPublish\(lease, formulaEditor\.requestScope\)\) return;\s*const preview = response\.formulaPreview;\s*const matches = preview\.tableKey === formulaEditor\.tableKey;\s*setFormulaPreview\(matches \? preview : null\);\s*if \(matches\) Toast\.success[\s\S]*?async function submitFormulaEditor\(\) \{\s*if \(!formulaEditor\?\.tableKey \|\| !isCurrentWorkspaceRequestScope\(formulaEditor\.requestScope\)\) return;[\s\S]*?if \(!canPublish\(lease, formulaEditor\.requestScope\)\) return;\s*onCalculatedFieldsSaved\(nextPayload\)/,
  'formula-editor-scope-publication-missing',
  'Formula preview and save should use a draft created for the selected dual-key workspace and reject stale publications.',
);

const requireFromFrontend = createRequire(path.join(projectRoot, 'frontend/package.json'));
const ts = requireFromFrontend('typescript');
const widgetAst = ts.createSourceFile(widgetPropertiesPath, widgetPropertiesText, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const widgetPanel = widgetAst.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'DashboardWidgetPropertiesPanel');
const suggestion = widgetPanel?.body?.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'suggestWidgetCustomFormula');
assert.ok(suggestion, 'Widget properties should own the formula suggestion action.');
const loadSuggestion = compileTypeScriptFixture(ts, 'export ' + suggestion.getText(widgetAst));
for (const edit of [{ title: 'Newer title' }, { metricFormulaDraftPrompt: 'Newer prompt' }]) {
  const selectedWidget = { id: 'widget-a', title: 'Original title', metricFormulaText: 'SUM([amount])', metricFormulaDraftPrompt: 'Original prompt' };
  const requestScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  const latestWidget = { current: selectedWidget };
  const completions = [];
  let resolve;
  let receipt;
  const { suggestWidgetCustomFormula } = loadSuggestion({}, {
    selectedWidget, latestWidget, requestScope, selectedTableKey: 'sales',
    suggestFormula: (body, options) => {
      assert.equal(body.prompt, 'Original prompt');
      assert.equal(options.requestScope, requestScope);
      return new Promise((finish) => { resolve = finish; });
    },
    runWidgetFormulaRequest: (scope, request, apply) => {
      assert.equal(scope, requestScope);
      receipt = request({ requestScope }).then(apply);
    },
    applyWidgetCustomFormula: (widget, patch) => completions.push({ ...widget, ...patch }),
    Toast: { success() {} },
  });
  suggestWidgetCustomFormula();
  latestWidget.current = { ...selectedWidget, ...edit };
  resolve({ formulaSuggestion: { formulaText: 'MAX([amount])', metricName: '' } });
  await receipt;
  assert.deepEqual(completions, edit.title ? [{
    ...latestWidget.current, metricFormulaText: 'MAX([amount])', metricFormulaName: 'Newer title',
  }] : []);
}

const preview = widgetPanel?.body?.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'previewWidgetCustomFormula');
assert.ok(preview, 'Widget properties should own the formula preview action.');
let previewCalls = 0;
const previewScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
const { previewWidgetCustomFormula } = compileTypeScriptFixture(ts, 'export ' + preview.getText(widgetAst))({}, {
  selectedWidget: { dimension: 'removed_category', metricFormulaText: 'SUM([amount])' },
  selectedCustomMetricName: 'Total',
  selectedTableKey: 'sales',
  requestScope: previewScope,
  previewFormula: (body, options) => {
    previewCalls++;
    assert.equal(options.requestScope, previewScope);
    return body;
  },
  runWidgetFormulaRequest: (scope, request) => {
    assert.equal(scope, previewScope);
    assert.deepEqual(request({ requestScope: previewScope }), {
      scope: 'metric', tableKey: 'sales', metricName: 'Total', formulaText: 'SUM([amount])',
    }, 'Widget preview requests the total displayed by the inspector.');
    return Promise.resolve();
  },
});
previewWidgetCustomFormula();
assert.equal(previewCalls, 1);

function loadRuntimeModule(text, dependencies, requestFetch) {
  const module = { exports: {} };
  new Function('require', 'module', 'exports', 'fetch', ts.transpileModule(text, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText)((request) => dependencies[request], module, module.exports, requestFetch);
  return module.exports;
}

const formulaPanelAst = ts.createSourceFile(
  'FormulaManagementPanel.tsx', formulaManagementPanelText, ts.ScriptTarget.ES2020, true, ts.ScriptKind.TSX,
);
const formulaPanel = formulaPanelAst.statements.find((statement) =>
  ts.isFunctionDeclaration(statement) && statement.name?.text === 'FormulaManagementPanel',
);
const formulaActions = formulaPanel.body.statements.filter(ts.isFunctionDeclaration);
const findAction = (name) => formulaActions.find((action) => action.name?.text === name);
const settlementSources = ['cancelFormulaRequest', 'finishFormulaRequest'].map((name) => {
  const definition = findAction(name);
  assert.ok(definition, name);
  return 'export ' + definition.getText(formulaPanelAst);
});
const { useLatestRequest } = loadRuntimeModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/useLatestRequest.ts'), 'utf8'), {
  react: { useCallback: (callback) => callback, useEffect: () => {}, useRef: (current) => ({ current }) },
  './operationApi': {}, './apiErrors': {}, './operationStatus': {}, './workspaceClient': {},
});
const { begin, cancel, finish, isCurrent } = useLatestRequest();
let activeFormulaAction = 'catalog';
const { cancelFormulaRequest, finishFormulaRequest } = compileTypeScriptFixture(ts, settlementSources.join('\n'))({}, {
  cancel, finish, isCurrent, setActiveFormulaAction: (action) => { activeFormulaAction = action; },
});
const oldFormulaLease = begin();
cancelFormulaRequest();
assert.equal(activeFormulaAction, null, 'Opening the editor can cancel a pending catalog save without leaving it busy.');
assert.equal(oldFormulaLease.controller.signal.aborted, true);
const newFormulaLease = begin();
activeFormulaAction = 'formula';
finishFormulaRequest(oldFormulaLease);
assert.equal(activeFormulaAction, 'formula', 'A replacement request keeps its busy state when an older request finishes.');
finishFormulaRequest(newFormulaLease);
assert.equal(activeFormulaAction, null);
assert.equal(isCurrent(newFormulaLease), false);
for (const action of ['openFormulaEditor', 'updateFormulaEditor']) {
  assert.match(findAction(action).getText(formulaPanelAst), /cancelFormulaRequest\(\)/);
}
for (const action of ['submitCalculatedFields', 'previewFormulaEditor', 'submitFormulaEditor', 'removeFormulaItem']) {
  assert.match(findAction(action).getText(formulaPanelAst), /finally\s*\{\s*finishFormulaRequest\(lease\)/);
}

const formulaManagementModel = loadRuntimeModule(formulaManagementModelText, {});
const { resolveFormulaCatalogTable } = formulaManagementModel;
let renderedDraft;
let needsRender = false;
const { useFormulaCatalogDraft, calculatedFieldChanged } = loadRuntimeModule(
  fs.readFileSync(path.join(projectRoot, 'frontend/src/useFormulaCatalogDraft.ts'), 'utf8'), {
    './formulaManagementModel': formulaManagementModel,
    react: {
      useMemo: (compute) => compute(),
      useState(initial) {
        renderedDraft ??= initial;
        return [renderedDraft, (value) => {
          renderedDraft = typeof value === 'function' ? value(renderedDraft) : value;
          needsRender = true;
        }];
      },
    },
  },
);
function renderCatalog(fields, owner = 'user-a:sandbox-a', saving = false) {
  let catalog;
  for (let attempt = 0; attempt < 3; attempt++) {
    needsRender = false;
    catalog = useFormulaCatalogDraft(fields, owner, saving);
    if (!needsRender) return catalog;
  }
  assert.fail('Formula catalog should settle its saved baseline in one rerender.');
}
const activeField = { fieldKey: 'active', tableKey: 'sales', formulaType: 'expression', formulaText: 'old',
  label: 'saved', enabled: true, agentManaged: false, dependencies: {}, format: {} };
const disabledField = { ...activeField, fieldKey: 'disabled', label: 'disabled', enabled: false, agentManaged: true,
  format: { type: 'number', digits: 3 } };
const historical = { ...activeField, fieldKey: 'historical', formulaType: 'talent_nickname_lookup' };
const initialCatalog = [activeField, disabledField, historical];
renderCatalog(initialCatalog).update('active', { label: 'submitted', enabled: false });
const equalCatalog = renderCatalog(structuredClone(initialCatalog));
assert.deepEqual(equalCatalog.fields.map((field) => field.fieldKey), ['active', 'disabled']);
assert.equal(equalCatalog.fields[0].label, 'submitted', 'Equivalent payloads preserve the draft.');
assert.equal(calculatedFieldChanged(equalCatalog.originalFields[0], equalCatalog.fields[0]), true);
const submittedCatalog = renderCatalog(initialCatalog, undefined, true);
submittedCatalog.update('active', { label: 'post-submit', enabled: true, format: { type: 'text' } });
submittedCatalog.update('disabled', { label: 'do not resurrect' });
const committedCatalog = [
  { ...activeField, formulaText: 'canonical', label: 'canonical', enabled: false, agentManaged: true, format: { type: 'currency' } },
  historical,
];
assert.equal(renderCatalog(committedCatalog, undefined, true).fields[0].label, 'post-submit');
submittedCatalog.acceptReceipt(committedCatalog, submittedCatalog.fields);
const ackedCatalog = renderCatalog(committedCatalog);
assert.deepEqual(ackedCatalog.fields, [{ ...committedCatalog[0], label: 'post-submit', enabled: true, format: { type: 'text' } }],
  'Receipt retains only editable properties changed after submission and does not restore a removed row.');
ackedCatalog.restore();
assert.deepEqual(renderCatalog(committedCatalog).fields, [committedCatalog[0]], 'Restore uses the current canonical catalog.');
const realUpdate = [{ ...activeField, label: 'latest label' }, disabledField];
renderCatalog(committedCatalog).update('active', { label: 'uncommitted old baseline edit' });
assert.deepEqual(renderCatalog(realUpdate).fields, realUpdate, 'A changed saved catalog refreshes the baseline.');
for (const owner of ['user-b:sandbox-a', 'user-a:sandbox-b']) {
  const oldOwner = renderCatalog(realUpdate);
  oldOwner.update('active', { label: 'another workspace draft' });
  assert.deepEqual(renderCatalog(realUpdate, owner, true).fields, realUpdate);
  oldOwner.acceptReceipt(committedCatalog, oldOwner.fields);
  assert.deepEqual(renderCatalog(realUpdate, owner, true).fields, realUpdate, 'An old-owner receipt cannot restore a previous workspace catalog.');
}

const otherTableField = { ...activeField, fieldKey: 'other', tableKey: 'purchases' };
for (const serverChanged of [false, true]) {
  renderedDraft = undefined;
  const twoTables = [activeField, otherTableField];
  renderCatalog(twoTables).update('other', { label: 'Unsaved other-table edit' });
  const onlySales = renderCatalog(twoTables, undefined, true);
  const newOther = serverChanged ? { ...otherTableField, label: 'New saved other-table label' } : otherTableField;
  const nextCatalog = [{ ...activeField, label: 'Saved sales label' }, newOther];
  onlySales.acceptReceipt(nextCatalog, [onlySales.fields[0]]);
  assert.equal(renderCatalog(nextCatalog).fields[1].label,
    serverChanged ? 'New saved other-table label' : 'Unsaved other-table edit');
}
renderedDraft = undefined;
const legacyShape = { ...disabledField, format: ['legacy'], dependencies: 'id' };
const normalizedLegacy = { ...legacyShape, format: { 0: 'legacy' }, dependencies: { 0: 'i', 1: 'd' } };
assert.deepEqual(renderCatalog([legacyShape]).fields, [normalizedLegacy], 'Historical row shapes retain the old bulk-submit normalization.');
const timestampOnly = [{ ...activeField, updatedAt: 'new saved timestamp' }];
renderCatalog([activeField]).update('active', { label: 'old baseline label' });
assert.deepEqual(renderCatalog(timestampOnly).fields, timestampOnly, 'A persisted catalog revision replaces the old saved baseline.');
const catalogTables = ['first', 'manual', 'host', 'context', 'formula'].map((tableKey) => ({ tableKey }));
const formulaFields = [{ tableKey: 'formula' }];
const catalogSelection = ['manual', 'host', 'context'];
assert.equal(resolveFormulaCatalogTable(catalogTables, formulaFields, catalogSelection, false), 'manual');
assert.equal(resolveFormulaCatalogTable(catalogTables, formulaFields, catalogSelection, true), 'host');
assert.equal(resolveFormulaCatalogTable(catalogTables, formulaFields, ['removed', 'host', 'context'], false), 'host');
assert.equal(resolveFormulaCatalogTable(catalogTables, formulaFields, ['removed', 'missing', 'context'], false), 'context');
assert.equal(resolveFormulaCatalogTable(catalogTables, formulaFields, ['removed'], true), 'formula');
assert.equal(resolveFormulaCatalogTable(catalogTables, [], [], false), 'first');
assert.equal(resolveFormulaCatalogTable([], formulaFields, catalogSelection, true), '');

const seenRequests = [];
const tokenUsers = [];
const ambientScope = { userWorkspaceKey: 'user-later', workspaceKey: 'sandbox-later' };
const capturedScope = { userWorkspaceKey: 'user-original', workspaceKey: 'sandbox-original' };
const apiClient = loadRuntimeModule(fs.readFileSync(path.join(projectRoot, 'frontend/src/apiClient.ts'), 'utf8'), {
  './workspaceClient': {
    getActiveUserWorkspaceKey: () => ambientScope.userWorkspaceKey,
    getActiveWorkspaceKey: () => ambientScope.workspaceKey,
    getUserWorkspaceToken: (key) => { tokenUsers.push(key); return key + '-token'; },
    WorkspaceSelectorError: Error,
  },
  './apiErrors': {},
  './apiResponse': { parseJsonResponse: (response) => response.json() },
  './tableQueryBatch': {},
}, async (route, { headers, signal }) => {
  seenRequests.push({ route, headers, signal });
  return Response.json({});
});
const formulaApi = loadRuntimeModule(formulaApiText, { './apiClient': apiClient });
const signal = new AbortController().signal;
const options = { signal, requestScope: capturedScope };
const formula = { name: 'synthetic', formulaText: '[amount]' };
const table = 'fixture-table';
for (const [functionName, args, route] of [
  ['previewFormula', [{ ...formula, tableKey: table, scope: 'row' }], '/api/formula-preview'],
  ['updateCalculatedFields', [table, []], '/api/calculated-fields/' + table],
  ['saveCalculatedFormula', [table, formula], '/api/calculated-fields/' + table],
  ['saveMetricFormula', [table, formula], '/api/metric-formulas/' + table],
  ['deleteCalculatedFormula', [table, 'calculated-field'], '/api/calculated-fields/' + table],
  ['deleteMetricFormula', [table, { metricKey: 'metric-field', metricRevision: 'v1' }], '/api/metric-formulas/' + table],
]) {
  await formulaApi[functionName](...args, options);
  const request = seenRequests.at(-1);
  assert.equal(request.route, route, functionName);
  assert.equal(request.signal, signal, functionName);
  assert.equal(request.headers.get('X-BI-User-Workspace-Key'), capturedScope.userWorkspaceKey, functionName);
  assert.equal(request.headers.get('X-BI-Workspace-Key'), capturedScope.workspaceKey, functionName);
  assert.equal(tokenUsers.at(-1), capturedScope.userWorkspaceKey, functionName);
}
await formulaApi.previewFormula({ ...formula, scope: 'row', tableKey: table });
assert.equal(seenRequests.at(-1).headers.get('X-BI-User-Workspace-Key'), ambientScope.userWorkspaceKey);
assert.equal(seenRequests.at(-1).headers.get('X-BI-Workspace-Key'), ambientScope.workspaceKey);

{
// Drive the actual panel callbacks and API serialization using synthetic data only.
async function checkMetricScope() {
  const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
  const ts = require('typescript');
  const React = require('react');
  const { renderToStaticMarkup } = require('react-dom/server');
  const cells = [], requests = [];
  let failure = null;
  let cursor = 0;
  const hooks = {
    ...React, useMemo: fn => fn(), useEffect() {}, useRef: current => ({ current }),
    useState(initial) {
      const i = cursor++;
      if (i === cells.length) cells.push(typeof initial === 'function' ? initial() : initial);
      return [cells[i], next => { cells[i] = typeof next === 'function' ? next(cells[i]) : next; }];
    },
  };
  const modules = new Map([
    ['react', hooks],
    ['./Button', ({ children }) => children],
    ['./AppDialogFrame', { AppDialogFrame: ({ children }) => children }],
    ['./FormulaCatalogLists', { FormulaMetricList: 'metrics', FormulaRowFieldList: 'fields' }],
    ['./useLatestRequest', { useLatestRequest: () => ({
      begin: () => ({ controller: new AbortController() }), cancel() {}, finish() {}, isCurrent: () => true,
    }) }],
    ['./workspaceClient', { getWorkspaceRequestScope: () => ({ userWorkspaceKey: 'user-main', workspaceKey: 'main' }), isCurrentWorkspaceRequestScope: () => true, getPayloadRequestScopeKey: () => 'user-main:main' }],
    ['./apiClient', { postJson: async (url, body) => {
      requests.push([url, JSON.parse(JSON.stringify(body))]);
      if (failure) throw failure;
      return { formulaPreview: body };
    } }],
  ]);
  function load(id) {
    if (modules.has(id)) return modules.get(id);
    if (id.endsWith('/toast')) return { success() {}, warning() {}, error(message) { throw Error(message); } };
    if (id.startsWith('@douyinfe/')) return id.endsWith('semi-icons') ? { IconPlus: () => null } : () => null;
    if (!id.startsWith('.')) return require(id);
    const src = path.join(projectRoot, 'frontend/src', id);
    const code = fs.readFileSync(fs.existsSync(src + '.ts') ? src + '.ts' : src + '.tsx', 'utf8');
    const js = ts.transpileModule(code, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    }).outputText;
    const exports = {};
    modules.set(id, exports);
    new Function('require', 'exports', js)(load, exports);
    return exports;
  }
  const FormulaManagementPanel = load('./FormulaManagementPanel').default;
  const { FormulaEditorDialog } = load('./FormulaEditorDialog');
  const filters = [
    { field: '金额', operator: 'between', value: ['', 10] },
    { field: '状态', operator: 'equals', value: '成交' },
    { field: '金额', operator: 'gt', value: 0, enabled: false },
  ];
  const metric = { tableKey: 'sales', metricType: 'formula', metricKey: 'm', metricRevision: 'original',
    name: '收入', formulaText: 'SUM([金额])', timeField: '支付日期', filters, format: { type: 'number', digits: 3 } };
  const data = {
    config: { navigation: [{ type: 'table', tableKey: 'sales' }], metricDefinitions: [metric] },
    tableColumns: { sales: ['下单日期', '支付日期', '状态', '金额'] },
  };
  function flatten(element) {
    if (!React.isValidElement(element)) return [];
    return [element, ...React.Children.toArray(element.props.children).flatMap(flatten)];
  }
  function panel() {
    cursor = 0;
    return flatten(FormulaManagementPanel({ contextTableKey: 'sales', payload: data, onCalculatedFieldsSaved() {} }));
  }
  const dialog = () => panel().find(node => node.type === FormulaEditorDialog);
  const invoke = async callback => { callback(); await new Promise(resolve => setImmediate(resolve)); };
  panel().find(node => node.props.children === '新建公式').props.onClick();
  await invoke(dialog().props.onPreview);
  const [, rowPreview] = requests.shift();
  assert.equal(rowPreview.scope, 'row');
  assert(!('filters' in rowPreview) && !('groupField' in rowPreview));
  dialog().props.onClose();
  panel().find(node => node.props.id === 'formula-scope-tab-metric').props.onClick();
  for (const mode of ['edit', 'copy', 'create']) {
    if (mode === 'create') panel().find(node => node.props.children === '新建公式').props.onClick();
    else panel().find(node => node.type === 'metrics').props.onOpen(mode, metric);
    const expected = mode === 'create' ? [] : filters;
    dialog().props.onChange({ formulaText: 'AVG([金额])', groupField: '状态' });
    await invoke(dialog().props.onSubmit);
    assert.equal(requests.length, 0, 'saving an unpreviewed change must not send a request');
    const html = renderToStaticMarkup(dialog());
    await invoke(dialog().props.onPreview);
    const [previewUrl, preview] = requests.shift();
    assert.equal(previewUrl, '/api/formula-preview');
    assert.equal(preview.groupField, '状态');
    for (const [total, shown] of [[0, '0'], [null, '—'], [7.5, '7.5']]) {
      const result = renderToStaticMarkup(React.cloneElement(dialog(), {
        preview: {
          ...preview, columns: ['指标'], rows: [{ 指标: total }],
          groupColumns: ['状态', '指标'], groupRows: [{ 状态: '成交', 指标: 10 }],
        },
      }));
      assert.ok(result.includes('整体结果　' + shown) && result.includes('<td>10</td>'), result);
    }
    await invoke(dialog().props.onSubmit);
    const [saveUrl, { metric: saved, expectedMetricRevision }] = requests.shift();
    assert.equal(saveUrl, '/api/metric-formulas/sales');
    assert.equal(saved.metricKey, mode === 'edit' ? 'm' : undefined);
    assert.equal(expectedMetricRevision, mode === 'edit' ? 'original' : undefined);
    assert(!('metricRevision' in saved));
    assert.deepEqual(saved.format, mode === 'create' ? {} : metric.format);
    assert.deepEqual({ preview: preview.filters, save: saved.filters, timeField: saved.timeField },
      { preview: expected, save: expected, timeField: mode === 'create' ? '' : '支付日期' });
    assert.equal(saved.formulaText, 'AVG([金额])');
    if (mode !== 'create') {
      assert.match(html, /时间字段为「支付日期」/);
      assert.match(html, /金额 介于 最小 至 10/);
      assert.match(html, /状态 等于 成交/);
    } else assert.doesNotMatch(html, /保存时保留原有口径/);
  }
  panel().find(node => node.type === 'metrics').props.onOpen('edit', metric);
  dialog().props.onChange({ name: '另一页草稿', formulaText: 'MAX([金额])' });
  data.config.metricDefinitions = [{ ...metric, metricRevision: 'latest', filters: [] }];
  await invoke(dialog().props.onPreview);
  requests.shift();
  const { ApiResponseError } = load('./apiErrors');
  failure = new ApiResponseError('指标已在其他页面修改。', 'METRIC_EDIT_CONFLICT', null, 409, false);
  await invoke(dialog().props.onSubmit);
  const [, refused] = requests.shift();
  assert.equal(refused.expectedMetricRevision, 'original', 'A background refresh must not rebase an open editor.');
  assert.deepEqual(refused.metric.filters, filters);
  assert.equal(dialog().props.editor.formulaText, 'MAX([金额])');
  assert.match(renderToStaticMarkup(dialog()), /指标已在其他页面修改。.*当前草稿.*改为副本/);
  failure = null;
  await invoke(dialog().props.onSubmit);
  assert.equal(requests.length, 0, 'The conflicted draft cannot overwrite the latest definition.');
  flatten(dialog().props.conflict).find(node => node.props.children === '改为副本').props.onClick();
  assert.equal(dialog().props.preview, null);
  assert.equal(dialog().props.editor.name, '另一页草稿 副本');
  await invoke(dialog().props.onPreview);
  requests.shift();
  await invoke(dialog().props.onSubmit);
  const [, copy] = requests.shift();
  assert(!('expectedMetricRevision' in copy) && !('metricKey' in copy.metric));
  assert.deepEqual(copy.metric.filters, filters);
  assert.equal(copy.metric.timeField, '支付日期');
  assert.equal(copy.metric.formulaText, 'MAX([金额])');
  await invoke(() => panel().find(node => node.type === 'metrics').props.onRemove(data.config.metricDefinitions[0]));
  assert.deepEqual(requests.shift()[1], { action: 'delete', metricKey: 'm', expectedMetricRevision: 'latest' });
}
try { await checkMetricScope(); } catch (error) {
  findings.push({ rule: 'formula-preserved-scope', detail: error.stack || String(error) });
}
}

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    formulaApi: 'frontend/src/formulaApi.ts',
    app: 'frontend/src/App.tsx',
    formulaManagementPanel: 'frontend/src/FormulaManagementPanel.tsx',
    formulaCatalogLists: 'frontend/src/FormulaCatalogLists.tsx',
    formulaEditorDialog: 'frontend/src/FormulaEditorDialog.tsx',
    formulaManagementModel: 'frontend/src/formulaManagementModel.ts',
    formulaUsageIndex: 'frontend/src/formulaUsageIndex.ts',
    dashboardEditor: 'frontend/src/DashboardEditor.tsx',
    inspector: 'frontend/src/DashboardInspectorPanel.tsx',
    widgetProperties: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
  },
  signalApiFunctions,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
