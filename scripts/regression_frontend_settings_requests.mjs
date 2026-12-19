import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const appPanelBodyPath = path.join(projectRoot, 'frontend/src/AppPanelBody.tsx');
const settingsPath = path.join(projectRoot, 'frontend/src/SettingsPanel.tsx');
const themeManagerPath = path.join(projectRoot, 'frontend/src/ThemeManager.tsx');
const themePath = path.join(projectRoot, 'frontend/src/theme.ts');
const requestHookPath = path.join(projectRoot, 'frontend/src/useLatestRequest.ts');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const systemApiPath = path.join(projectRoot, 'frontend/src/systemApi.ts');
const serverPath = path.join(projectRoot, 'dashboard_server.py');
const cliPath = path.join(projectRoot, 'bi_cli.py');
const settingsRegistryPath = path.join(projectRoot, 'settings_registry.py');
const workspaceRegistryPath = path.join(projectRoot, 'workspace_registry.py');
const workspaceApiPath = path.join(projectRoot, 'frontend/src/workspaceApi.ts');
const workspaceSwitcherPath = path.join(projectRoot, 'frontend/src/WorkspaceSwitcher.tsx');
const appText = fs.readFileSync(appPath, 'utf8');
const appPanelBodyText = fs.readFileSync(appPanelBodyPath, 'utf8');
const settingsText = fs.readFileSync(settingsPath, 'utf8');
const themeManagerText = fs.readFileSync(themeManagerPath, 'utf8');
const themeText = fs.readFileSync(themePath, 'utf8');
const requestHookText = fs.readFileSync(requestHookPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const systemApiText = fs.readFileSync(systemApiPath, 'utf8');
const serverText = fs.readFileSync(serverPath, 'utf8');
const cliText = fs.readFileSync(cliPath, 'utf8');
const settingsRegistryText = fs.readFileSync(settingsRegistryPath, 'utf8');
const workspaceRegistryText = fs.readFileSync(workspaceRegistryPath, 'utf8');
const workspaceApiText = fs.readFileSync(workspaceApiPath, 'utf8');
const workspaceSwitcherText = fs.readFileSync(workspaceSwitcherPath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);

for (const functionName of ['saveUserPreferences', 'saveGlobalLlmConfig', 'saveThemePalette', 'deleteThemePalette']) {
  requirePattern(
    systemApiText,
    new RegExp(`export\\s+async\\s+function\\s+${functionName}\\([\\s\\S]*?options:\\s*(?:RequestOptions|ScopedRequestOptions|\\{\\s*signal\\?:\\s*AbortSignal[\\s\\S]*?\\})\\s*=\\s*\\{\\}[\\s\\S]*?postJson\\([\\s\\S]*?options[\\s\\S]*?\\n\\}`),
    `${functionName}-api-missing-abort-signal`,
    `${functionName} should accept an AbortSignal option and pass it to request().`,
  );
}
requirePattern(
  requestHookText,
  /function useLatestRequest\([^)]*\)[\s\S]*?leaseRef[\s\S]*?const cancel = useCallback[\s\S]*?const begin = useCallback[\s\S]*?const isCurrent = useCallback[\s\S]*?const finish = useCallback[\s\S]*?useEffect\(\(\) => cancel/,
  'latest-request-hook-incomplete',
  'Shared request lifecycle should cancel stale work, guard responses, finish current requests, and clean up on unmount.',
);
requirePattern(
  appPanelBodyText,
  /if \(kind === 'settings'\)[\s\S]*?<LazySettingsPanel[\s\S]*?payload=\{payload\}[\s\S]*?setPayload=\{setPayload\}[\s\S]*?onPreviewTheme=\{onPreviewTheme\}/,
  'settings-panel-boundary-missing',
  'PanelBody should delegate the settings branch to SettingsPanel.',
);
requirePattern(
  appText,
  /const refreshThemeRendering = useCallback\([\s\S]*?setThemeRevision[\s\S]*?const previewTheme = panel === 'settings' && themePreviewKey[\s\S]*?applyThemePalette\(previewTheme \?\? activeTheme\);\s*refreshThemeRendering\(\)[\s\S]*?onPreviewTheme=\{setThemePreviewKey\}/,
  'theme-preview-revision-not-propagated',
  'App should propagate theme previews into a stable render revision so chart options rebuild from the new tokens.',
);
requirePattern(
  settingsText,
  /const draftThemeKey = previewRequested \|\| currentDraft\.themeKey !== savedOverride\.themeKey \? scopeEffective\.themeKey : '';\s*useLayoutEffect\(\(\) => \{\s*onPreviewTheme\(draftThemeKey\);\s*return \(\) => onPreviewTheme\(''\)/,
  'theme-preview-render-refresh-missing',
  'The theme draft for the visible scope should drive the preview and release it when leaving settings.',
);
requirePattern(
  settingsText,
  /<ThemeManager[\s\S]*?themePalettes=\{availableThemes\}[\s\S]*?selectedThemeKey=\{currentDraft\.themeKey \?\? ''\}[\s\S]*?inheritedThemeKey=\{parentPreferences\.themeKey\}[\s\S]*?onSelectTheme=\{previewThemeKey\}[\s\S]*?onPayloadSaved=\{acceptSettingsReceipt\}/,
  'theme-manager-boundary-missing',
  'SettingsPanel should delegate theme selection and editing to ThemeManager.',
);
requirePattern(
  settingsText,
  /const requestScope = getPayloadRequestScope\(payload\);[\s\S]*?const impactKey = requestScope && JSON\.stringify\(\[scopeKey, sourceDomainEnhancementKey, targetDomainEnhancementKey\]\);[\s\S]*?impactSnapshot\?\.key === impactKey[\s\S]*?fetchDomainEnhancementImpact\([\s\S]*?\{ signal: lease\.controller\.signal, requestScope \}[\s\S]*?domainImpactRequest\.isCurrent\(lease\)[\s\S]*?setImpactSnapshot\(\{ key: impactKey[\s\S]*?domainImpactRequest\.finish\(lease\)[\s\S]*?return \(\) => lease\.controller\.abort\(\);\s*\}, \[impactKey\]\);/,
  'domain-impact-preview-missing-stale-guard',
  'Domain enhancement impact preview should read and display results for its original workspace.',
);
requirePattern(
  settingsText,
  /llmRequest = useLatestRequest\(\)[\s\S]*?async function submitLlmConfig\(\)[\s\S]*?saveGlobalLlmConfig\(llmApiKey, llmModelVariant[\s\S]*?signal:\s*lease\.controller\.signal[\s\S]*?llmRequest\.isCurrent\(lease\)[\s\S]*?llmRequest\.finish\(lease\)/,
  'global-llm-save-missing-stale-guard',
  'Global LLM save should use the shared request lifecycle and ignore stale responses.',
);
requirePattern(
  settingsText,
  /scope === 'global'[\s\S]*?settings-llm-config[\s\S]*?DeepSeek V4[\s\S]*?aria-label="DeepSeek API Key"[\s\S]*?\['flash', 'pro'\][\s\S]*?保存并测试/,
  'global-llm-settings-missing',
  'Global settings should expose only the shared DeepSeek V4 API key and Flash/Pro selector.',
);
requirePattern(
  settingsText,
  /allowInherit=\{scope !== 'global'\}[\s\S]*?scope === 'global'[\s\S]*?\[\['enabled', '开'\], \['disabled', '关'\]\][\s\S]*?\['inherit', '继承'\]/,
  'global-settings-should-not-inherit',
  'Global settings should expose only enabled/disabled choices while child scopes retain inheritance.',
);
requirePattern(
  settingsText,
  /domainEnhancementPacks = payload\.config\.domainEnhancementPacks \?\? \[\][\s\S]*?scope === 'global'[\s\S]*?value: 'inherit'[\s\S]*?label: '无', value: 'none'[\s\S]*?domainEnhancementPacks\.map[\s\S]*?<Select[\s\S]*?aria-label="领域增强包"/,
  'domain-enhancement-options-missing',
  'Settings should list discovered domain enhancement packs, none, and child-scope inheritance while omitting inheritance globally.',
);
requirePattern(
  settingsText,
  /<ThemeManager[\s\S]*?<article className="settings-theme-row settings-domain-enhancement-row">[\s\S]*?领域增强包/,
  'domain-enhancement-placement-missing',
  'Domain enhancement selection should appear immediately after the color theme manager.',
);
requirePattern(
  themeManagerText,
  /allowInherit = true[\s\S]*?allowInherit \? \[\{ label: `未选择（\$\{inheritLabel\}）`, value: '' \}\] : \[\][\s\S]*?value=\{allowInherit \? selectedThemeKey : effectiveThemeKey\}/,
  'global-theme-should-not-inherit',
  'Theme selection should omit the inheritance option when the global scope disables inheritance.',
);
const userPreferenceDefaults = JSON.parse(fs.readFileSync(
  path.join(projectRoot, 'config/user_preferences_defaults.json'), 'utf8',
));
requirePattern(
  themeText,
  /import userPreferenceDefaults from ['"]\.\.\/\.\.\/config\/user_preferences_defaults\.json['"];[\s\S]*?DEFAULT_USER_PREFERENCES: UserPreferencesConfig = userPreferenceDefaults;/,
  'default-preferences-source-missing',
  'Frontend defaults should use the shared preference data.',
);
for (const [key, expected] of Object.entries({
  requireDeleteNameConfirmation: false,
  autoSaveDashboardOnSwitch: true,
  agentCanManageGeneratedAssets: true,
  agentCanManageManualAssets: true,
  talentPluginEnabled: true,
  domainEnhancementPackKey: 'none',
  themeKey: 'L1',
})) {
  if (userPreferenceDefaults[key] !== expected) {
    findings.push({ rule: "default-preference-mismatch", detail: key });
  }
}
requirePattern(
  settingsRegistryText,
  /domain-enhancement-default-none-v1[\s\S]*?BEGIN IMMEDIATE[\s\S]*?schema_table_count = _count_settings_tables\(connection\)[\s\S]*?_ensure_schema\(connection\)[\s\S]*?if schema_table_count:[\s\S]*?LEGACY_DOMAIN_ENHANCEMENT_PACK_KEY[\s\S]*?INSERT INTO settings_migrations/,
  'domain-enhancement-default-migration-missing',
  'The migration should classify the schema and record its marker in the same write transaction.',
);
requirePattern(
  settingsRegistryText,
  /def initialize_user_workspace_settings\([\s\S]*?ensure_settings_migrated\(project_root, default_db_path\)[\s\S]*?def initialize_workspace_settings\([\s\S]*?ensure_settings_migrated\(project_root, default_db_path\)/,
  'domain-enhancement-settings-initializer-migration-missing',
  'User and sandbox settings should share the atomic schema migration before initialization.',
);
requirePattern(
  workspaceRegistryText,
  /_create_user_workspace_once\([\s\S]*?initialize_user_workspace_settings[\s\S]*?clear_created_context_settings[\s\S]*?_create_workspace_once\([\s\S]*?initialize_workspace_settings/,
  'workspace-domain-setting-coordination-missing',
  'Workspace creation should initialize domain settings and compensate failed initialization.',
);
requirePattern(
  workspaceApiText,
  /createUserWorkspace[\s\S]*?WorkspaceCreationSettingsReceipt[\s\S]*?createWorkspace[\s\S]*?WorkspaceCreationSettingsReceipt/,
  'workspace-creation-receipt-missing',
  'Frontend workspace creation contracts should carry the server-resolved settings receipt.',
);
requirePattern(
  workspaceSwitcherText,
  /复制当前领域增强设置[\s\S]*?领域增强包默认为无/,
  'workspace-domain-creation-copy-missing',
  'Workspace creation choices should explain clone and blank domain enhancement semantics.',
);
for (const [label, text] of [['server', serverText], ['cli', cliText]]) {
  requirePattern(
    text,
    /preference_settings[\s\S]*?effectiveDomainEnhancementPackKey/,
    `workspace-domain-receipt-${label}-missing`,
    `${label} workspace creation should return the effective domain enhancement receipt.`,
  );
}
requirePattern(
  settingsText,
  /preferenceRequest = useLatestRequest\(\)[\s\S]*?async function submitPreferences\(clear = false\)[\s\S]*?preferenceRequest\.begin\(\)[\s\S]*?saveUserPreferences\([\s\S]*?signal:\s*lease\.controller\.signal, scope, clear[\s\S]*?preferenceRequest\.isCurrent\(lease\)[\s\S]*?acceptSettingsReceipt\(nextPayload, submitted\)[\s\S]*?finally \{[\s\S]*?preferenceRequest\.finish\(lease\)/,
  'settings-preferences-save-missing-stale-guard',
  'Preference save should use the shared request lifecycle and ignore stale work.',
);
requirePattern(
  settingsText,
  /SCOPES[\s\S]*?'global'[\s\S]*?'user'[\s\S]*?'workspace'[\s\S]*?settings-scope-tabs[\s\S]*?清空设置[\s\S]*?settings-choice/,
  'settings-hierarchy-controls-missing',
  'SettingsPanel should expose global, user, and sandbox tabs, clear the current scope, and support inherited boolean choices.',
);
requirePattern(
  systemApiText,
  /scope:\s*options\.scope \?\? 'workspace'[\s\S]*?action:\s*options\.clear \? 'clear' : 'save'/,
  'settings-scope-api-payload-missing',
  'Preference writes should carry the selected scope and explicit clear action.',
);
requirePattern(
  settingsText,
  /<ThemeManager key=\{scopeKey\}\s+requestScope=\{requestScope\}/,
  'theme-palette-owner-missing',
  'Displayed workspace scope must own the theme editors, confirmations and requests.',
);
requirePattern(
  themeManagerText,
  /const \{ run \} = useMetadataActionChannel\(setThemeSaving\)/,
  'theme-request-lifecycle-missing',
  'Theme saves and confirmed deletes should share the scoped metadata request lifecycle.',
);

requirePattern(
  settingsText,
  /async function submitPreferences\(clear = false\)[\s\S]*?if \(!isCurrentWorkspaceRequestScope\(settings\.context\)\)[\s\S]*?preferenceRequest\.begin\(\)[\s\S]*?if \(!preferenceRequest\.isCurrent\(lease\) \|\| !isCurrentWorkspaceRequestScope\(settings\.context\)\) return;\s*acceptSettingsReceipt\(nextPayload, submitted\)/,
  'settings-save-request-scope-not-owned',
  'The settings save and its receipt must belong to the active workspace of the draft.',
);
requirePattern(
  settingsText,
  /const baseline = settingsDraftSignature\(settings\)[\s\S]*?if \(draftState\.baseline !== baseline && \(!preferencesSaving \|\| draftState\.scopeKey !== scopeKey\)\) \{\s*setDraftState\(\{ scopeKey, baseline, overrides: cloneOverrides\(settings\) \}\)/,
  'settings-draft-baseline-not-owned',
  'Unrelated dashboard payload refreshes must preserve the draft when its saved scope and overrides are unchanged.',
);
const requireSettings = createRequire(path.join(projectRoot, 'frontend/package.json'));
const ts = requireSettings('typescript');
const systemApiAst = ts.createSourceFile(systemApiPath, systemApiText, ts.ScriptTarget.ES2020, true);
const themeManagerAst = ts.createSourceFile(themeManagerPath, themeManagerText, ts.ScriptTarget.ES2020, true, ts.ScriptKind.TSX);
const themeManager = themeManagerAst.statements.find((node) =>
  ts.isFunctionDeclaration(node) && node.name?.text === 'ThemeManager');
const themeHandlers = themeManager.body.statements.filter((node) =>
  ts.isFunctionDeclaration(node) && ['submitThemePalette', 'deleteThemePalette'].includes(node.name?.text));
assert.equal(themeHandlers.length, 2);
const evaluateThemeHandlers = compileTypeScriptFixture(ts, themeHandlers.map((node) =>
  'export ' + node.getText(themeManagerAst)).join('\n'));
const evaluateThemeApi = compileTypeScriptFixture(ts, systemApiText);

for (const action of ['upsert', 'delete']) {
  const fixture = { themeKey: 'fixture-palette', name: 'Saved Palette', mode: 'light', tokens: { primary: '#112233' } };
  const themeEditor = { ...fixture };
  const requestScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
  const response = { config: { themePalettes: [fixture] } };
  const { signal } = new AbortController();
  const settle = [];
  const requests = [];
  const publishes = [];
  const messages = [];
  const writer = evaluateThemeApi({ './apiClient': {
    postJson: async (url, body, options) => {
      requests.push({ url, body, options });
      return response;
    },
  } });
  const setThemeSaving = () => {};
  const run = (scope, send, publish, _error, setBusy, ...operationOptions) => {
    assert.deepEqual(scope, requestScope);
    assert.equal(setBusy, setThemeSaving);
    assert.deepEqual(operationOptions, []);
    settle.push({ receipt: send({ requestScope, signal }), publish });
  };
  let draft = themeEditor;
  let dialog = fixture;
  const handlers = evaluateThemeHandlers({}, {
    requestScope, themeEditor, setThemeSaving, run,
    saveThemePalette: writer.saveThemePalette, deleteThemePaletteConfig: writer.deleteThemePalette,
    setThemeEditor: (update) => { draft = update(draft); },
    setThemeDeleteDialog: (next) => { dialog = next; },
    Toast: { success: (message) => messages.push(message) },
    validateThemeDraft: () => undefined,
    normalizeThemeHex: (value) => value,
    themeIsSystem: () => false,
    THEME_TOKEN_LABELS: [{ key: 'primary' }],
    onPayloadSaved: (payload) => publishes.push(payload),
  });

  for (const keepNewDraft of [false, true]) {
    draft = themeEditor;
    dialog = fixture;
    if (action === 'upsert') handlers.submitThemePalette();
    else handlers.deleteThemePalette(fixture);
    assert.equal(settle.length, 1);
    const [{ receipt, publish }] = settle.splice(0);
    assert.equal(await receipt, response);
    assert.deepEqual(requests.splice(0), [{
      url: '/api/theme-palettes', body: action === 'upsert' ? { action, theme: fixture } : { action, themeKey: fixture.themeKey },
      options: { requestScope, signal },
    }]);
    assert.deepEqual(publishes, []);
    const laterDraft = { ...draft, name: 'Edited after submit' };
    if (keepNewDraft) draft = laterDraft;
    publish(response);
    assert.equal(draft, keepNewDraft ? laterDraft : null);
    assert.equal(dialog, action === 'delete' ? null : fixture);
    assert.deepEqual(publishes.splice(0), [response]);
    assert.deepEqual(messages.splice(0), [action === 'upsert' ? '主题配色已保存' : '主题配色已删除']);
  }
}

const previewImpact = systemApiAst.statements.find((node) =>
  ts.isFunctionDeclaration(node) && node.name?.text === 'fetchDomainEnhancementImpact');
assert.ok(previewImpact, 'Expected a domain impact API wrapper.');
const evaluateImpactApi = compileTypeScriptFixture(ts, previewImpact.getText(systemApiAst));
for (const requestScope of [{ userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-b' }, undefined]) {
  const { signal } = new AbortController();
  const reply = { domainEnhancementImpact: { summary: { total: 0 } } };
  const { fetchDomainEnhancementImpact } = evaluateImpactApi({}, {
    request: async (route, init, _fallbackLabel, options) => {
      const url = new URL(route, 'http://fixture.invalid');
      assert.equal(url.pathname, '/api/domain-enhancement-impact');
      assert.deepEqual(Object.fromEntries(url.searchParams), { packKey: 'source pack', targetPackKey: 'target+pack' });
      assert.equal(init?.method ?? 'GET', 'GET');
      assert.equal(init?.signal, signal);
      assert.deepEqual(options?.scope, requestScope);
      return reply;
    },
    parseJsonResponse: async (response) => response,
  });
  assert.equal(await fetchDomainEnhancementImpact('source pack', 'target+pack', { signal, requestScope }), reply);
}

const settingsAst = ts.createSourceFile(settingsPath, settingsText, ts.ScriptTarget.ES2020, true, ts.ScriptKind.TSX);
const signatureNodes = settingsAst.statements.filter((node) => (
  ts.isFunctionDeclaration(node) && ['cloneOverrides', 'overrideSignature', 'settingsDraftScopeKey', 'settingsDraftSignature', 'retainDraftEdits'].includes(node.name?.text)
  || ts.isVariableStatement(node) && node.declarationList.declarations.some((item) => item.name.getText(settingsAst) === 'SCOPES')
));
if (signatureNodes.length === 6) {
  const { settingsDraftSignature: settingsSignature, retainDraftEdits } = new Function(
    'DEFAULT_USER_PREFERENCES',
    ts.transpileModule(
      signatureNodes.map((node) => node.getText(settingsAst)).join('\n'),
      { compilerOptions: { target: ts.ScriptTarget.ES2020 } },
    ).outputText + '\nreturn { settingsDraftSignature, retainDraftEdits };',
  )(userPreferenceDefaults);
  const saved = {
    context: { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a', workspaceName: 'Before' },
    overrides: { global: { talentPluginEnabled: false }, user: {}, workspace: { themeKey: 'L2', domainEnhancementPackKey: 'fixture' } },
  };
  const equivalent = {
    context: { ...saved.context, workspaceName: 'After' },
    overrides: { ...saved.overrides, workspace: { domainEnhancementPackKey: 'fixture', themeKey: 'L2' } },
  };
  assert.equal(settingsSignature(saved), settingsSignature(equivalent));
  for (const key of ['userWorkspaceKey', 'workspaceKey']) {
    assert.notEqual(settingsSignature(saved), settingsSignature({ ...saved, context: { ...saved.context, [key]: 'different' } }), key);
  }
  for (const scope of ['global', 'user', 'workspace']) {
    assert.notEqual(settingsSignature(saved), settingsSignature({
      ...saved, overrides: { ...saved.overrides, [scope]: { ...saved.overrides[scope], autoSaveDashboardOnSwitch: false } },
    }), scope);
  }
  const submitted = {
    global: { talentPluginEnabled: false },
    user: {},
    workspace: { themeKey: 'submitted', domainEnhancementPackKey: 'removed-after-submit', autoSaveDashboardOnSwitch: false },
  };
  const current = {
    ...submitted,
    user: { autoSaveDashboardOnSwitch: false },
    workspace: { themeKey: 'edited-after-submit', autoSaveDashboardOnSwitch: false },
  };
  const receipt = {
    overrides: {
      global: { talentPluginEnabled: true },
      user: {},
      workspace: { themeKey: 'server-canonical', domainEnhancementPackKey: 'removed-after-submit', autoSaveDashboardOnSwitch: true },
    },
  };
  assert.deepEqual(retainDraftEdits(receipt, submitted, current), {
    global: { talentPluginEnabled: true },
    user: { autoSaveDashboardOnSwitch: false },
    workspace: { themeKey: 'edited-after-submit', autoSaveDashboardOnSwitch: true },
  });
} else {
  findings.push({ rule: 'settings-draft-signature-incomplete', detail: 'Expected the scoped override signature used by SettingsPanel.' });
}

const settingsPanel = settingsAst.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'SettingsPanel');
const saveLlm = settingsPanel.body.statements.find((node) =>
  ts.isFunctionDeclaration(node) && node.name?.text === 'submitLlmConfig');
const updatePayloadConfig = settingsPanel.body.statements.find((node) =>
  ts.isFunctionDeclaration(node) && node.name?.text === 'updatePayloadConfig');
const acceptSettingsReceipt = settingsPanel.body.statements.find((node) =>
  ts.isFunctionDeclaration(node) && node.name?.text === 'acceptSettingsReceipt');
assert.ok(saveLlm, 'Expected SettingsPanel to own the global model form submit.');
assert.ok(updatePayloadConfig, 'Expected SettingsPanel to own partial settings updates.');
assert.ok(acceptSettingsReceipt, 'Expected SettingsPanel to reconcile preference receipts.');
const evaluateSettingsHandlers = compileTypeScriptFixture(
  ts,
  [
    ...signatureNodes.map((node) => node.getText(settingsAst)),
    ...[saveLlm, acceptSettingsReceipt].map((node) => 'export ' + node.getText(settingsAst)),
    updatePayloadConfig.getText(settingsAst),
  ].join('\n'),
);

for (const result of ['success', 'warning', 'missing-status', 'error', 'stale']) {
  const controller = new AbortController();
  const lease = { controller };
  // A newer global save can be visible in the dashboard snapshot before the first receipt arrives.
  const model = { modelVariant: 'pro', configured: true };
  const savedModel = { modelVariant: 'flash', configured: true };
  const postedPayload = { workspace: { key: 'sandbox-a' }, config: { llmStatus: model }, savedLlmStatus: savedModel };
  const context = { userWorkspaceKey: 'user-b', workspaceKey: 'sandbox-b' };
  const latest = { workspace: { key: 'sandbox-b' }, config: { preferenceSettings: { context } } };
  let displayed = latest;
  const saves = [];
  const toast = [];
  const keyEdits = [];
  const busy = [];
  const { submitLlmConfig } = evaluateSettingsHandlers({}, {
    llmApiKey: 'synthetic',
    llmModelVariant: 'flash',
    llmRequest: {
      begin: () => lease,
      isCurrent: (request) => request === lease && result !== 'stale',
      finish: (request) => assert.equal(request, lease),
    },
    saveGlobalLlmConfig: async (apiKey, modelVariant, options) => {
      assert.deepEqual([apiKey, modelVariant, options.signal], ['synthetic', 'flash', controller.signal]);
      if (result === 'error') throw new Error('Synthetic provider failure');
      if (result === 'missing-status') return { ...postedPayload, config: {} };
      if (result === 'warning') return { ...postedPayload, warnings: ['Refresh failed after the save'] };
      return postedPayload;
    },
    setPayload: (update) => {
      assert.equal(typeof update, 'function', 'Global model commits must keep the displayed workspace payload.');
      saves.push(update);
      displayed = update(displayed);
      assert.equal(update(null), null, 'The model receipt must not create a dashboard without a displayed workspace.');
    },
    acceptSettingsReceipt: () => assert.fail('A model save must not apply a workspace preferences receipt.'),
    setLlmApiKey: (value) => keyEdits.push(value),
    setLlmSaving: (value) => busy.push(value),
    Toast: { success: () => toast.push('success'), warning: () => toast.push('warning'), error: () => toast.push('error') },
  });
  await submitLlmConfig();
  const published = result === 'success' || result === 'warning';
  assert.equal(saves.length, Number(published), result);
  assert.deepEqual(busy, result === 'stale' ? [true] : [true, false], result);
  assert.deepEqual(toast, result === 'stale' ? [] : [result === 'missing-status' ? 'success' : result], result);
  assert.deepEqual(keyEdits, published || result === 'missing-status' ? [''] : [], result);
  assert.equal(displayed.workspace, latest.workspace);
  assert.equal(displayed.config.preferenceSettings, latest.config.preferenceSettings);
  assert.equal(displayed.config.llmStatus, published ? model : undefined);
}

const receiptScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
const issuedOverrides = { global: {}, user: {}, workspace: { autoSaveDashboardOnSwitch: false } };
const receiptConfig = {
  preferences: { autoSaveDashboardOnSwitch: false },
  preferenceSettings: { context: receiptScope, overrides: issuedOverrides },
};
for (const scenario of ['partial', 'full', 'userWorkspaceKey', 'workspaceKey']) {
  const changesScope = scenario === 'userWorkspaceKey' || scenario === 'workspaceKey';
  const currentScope = changesScope ? { ...receiptScope, [scenario]: 'other' } : receiptScope;
  const current = {
    tableColumns: { source: ['id'] },
    config: { preferenceSettings: { context: currentScope }, views: [{ viewKey: 'retained' }] },
  };
  const submitted = { scopeKey: '["user-a","sandbox-a"]', baseline: 'submitted', overrides: issuedOverrides };
  let draft = { ...submitted, overrides: { ...issuedOverrides, user: { themeKey: 'L2' } } };
  let displayed = current;
  const { acceptSettingsReceipt: acceptReceipt } = evaluateSettingsHandlers({}, {
    DEFAULT_USER_PREFERENCES: userPreferenceDefaults,
    getPanelSettings: (payload) => payload.config.preferenceSettings,
    getPayloadRequestScope: (payload) => payload.config.preferenceSettings.context,
    hasSameScope: (left, right) => left.userWorkspaceKey === right.userWorkspaceKey && left.workspaceKey === right.workspaceKey,
    setPreviewRequested: (value) => assert.equal(value, false),
    setDraftState: (update) => { draft = update(draft); },
    setPayload: (update) => { displayed = typeof update === 'function' ? update(displayed) : update; },
  });
  const fullReceipt = { tableColumns: { refreshed: ['store'] }, config: receiptConfig };
  acceptReceipt(scenario === 'full' ? fullReceipt : { config: receiptConfig }, submitted);
  if (changesScope) assert.equal(displayed, current, scenario);
  else {
    assert.deepEqual(draft.overrides, { ...issuedOverrides, user: { themeKey: 'L2' } });
    assert.deepEqual(displayed, scenario === 'full' ? fullReceipt : { ...current, config: { ...current.config, ...receiptConfig } });
  }
}

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    systemApi: 'frontend/src/systemApi.ts',
    app: 'frontend/src/App.tsx',
    appPanelBody: 'frontend/src/AppPanelBody.tsx',
    settings: 'frontend/src/SettingsPanel.tsx',
    themeManager: 'frontend/src/ThemeManager.tsx',
    requestHook: 'frontend/src/useLatestRequest.ts',
    server: 'dashboard_server.py',
    cli: 'bi_cli.py',
  },
  signalApiFunctions: ['saveUserPreferences', 'saveGlobalLlmConfig', 'saveThemePalette', 'deleteThemePalette'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
