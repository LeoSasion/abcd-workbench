import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');

const files = [
  'frontend/src/App.tsx',
  'frontend/src/DashboardEditor.tsx',
  'frontend/src/useDashboardCanvasLifecycle.ts',
  'frontend/src/browserPreferences.ts',
  'frontend/src/workspaceClient.ts',
  'frontend/src/aiAssistantState.ts',
  'frontend/src/RelationshipModelCanvas.tsx',
  'frontend/src/theme.ts',
  'frontend/index.html',
  'dashboard_server.py',
];
const allowedKeys = new Set([
  'biThemeBootstrap',
  'biInspectorPanelWidth',
  'biInspectorPanelCollapsed',
  'biAssetPanelWidth',
  'biAssetPanelCollapsed',
  'biAgentAskKeepSession',
  'biAgentActionLog',
  'biWebAgentDurableEventRequests',
  'biActiveWorkspaceKey',
  'biActiveUserWorkspaceKey',
  'biUserWorkspaceToken:*',
  'biRelationshipModelLayout:v1',
  'biRelationshipModelLayout:v2',
]);
const preferenceKeyOwners = new Map([
  ['biInspectorPanelWidth', 'frontend/src/useDashboardCanvasLifecycle.ts'],
  ['biInspectorPanelCollapsed', 'frontend/src/useDashboardCanvasLifecycle.ts'],
  ['biAssetPanelWidth', 'frontend/src/App.tsx'],
  ['biAssetPanelCollapsed', 'frontend/src/App.tsx'],
]);

function lineRecords(relativePath) {
  const fullPath = path.join(projectRoot, relativePath);
  return fs.readFileSync(fullPath, 'utf8').split(/\r?\n/).map((text, index) => ({
    file: relativePath,
    line: index + 1,
    text,
    trimmed: text.trim(),
  }));
}

function collectStringArgs(line, methodName) {
  const args = [];
  const pattern = new RegExp(`\\b${methodName}\\s*\\(\\s*(['"\`])([^'"\`]+)\\1`, 'g');
  for (const match of line.matchAll(pattern)) args.push(match[2]);
  return args;
}

function normalizeStorageKey(key) {
  if (key.startsWith('biUserWorkspaceToken:')) return 'biUserWorkspaceToken:*';
  if (key.startsWith('biThemeBootstrap:')) return 'biThemeBootstrap';
  return key;
}

const findings = [];
const keyUses = new Map();

for (const file of files) {
  for (const record of lineRecords(file)) {
    const allowedWorkspaceSessionToken = file === 'frontend/src/workspaceClient.ts'
      && record.text.includes('biUserWorkspaceToken:');
    if (/\bsessionStorage\b/.test(record.text) && !allowedWorkspaceSessionToken) {
      findings.push({
        rule: 'session-storage-disallowed',
        file: record.file,
        line: record.line,
        text: record.trimmed,
      });
    }

    const localStorageReference = /\blocalStorage\b/.test(record.text);
    if (localStorageReference) {
      const allowedScopedThemeBootstrap = ['frontend/index.html', 'dashboard_server.py'].includes(file) && (
        /localStorage\.getItem\('biActive(?:User)?WorkspaceKey'\)/.test(record.text)
        || record.text.includes("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)")
      );
      const allowedAvailabilityGuard = /\bwindow\.localStorage\b/.test(record.text)
        && !/\.(?:getItem|setItem|removeItem)\s*\(/.test(record.text);
      const allowedHelperBody = file === 'frontend/src/browserPreferences.ts' && (
        /window\.localStorage\.getItem\(key\)/.test(record.text)
        || /window\.localStorage\.setItem\(key, String\(value\)\)/.test(record.text)
      );
      const allowedWorkspaceStorageHelper = file === 'frontend/src/workspaceClient.ts'
        && /window\.localStorage\.(?:getItem|setItem|removeItem)\(/.test(record.text);
      const allowedWebAgentStateHelper = file === 'frontend/src/aiAssistantState.ts'
        && /window\.localStorage\.(?:getItem|setItem)\(`\$\{baseKey\}:v2:\$\{encodedScope\(scope\)\}`/.test(record.text);
      if (!allowedScopedThemeBootstrap && !allowedAvailabilityGuard && !allowedHelperBody && !allowedWorkspaceStorageHelper && !allowedWebAgentStateHelper) {
        findings.push({
          rule: 'direct-local-storage-without-whitelisted-key',
          file: record.file,
          line: record.line,
          text: record.trimmed,
        });
      }
    }

    for (const methodName of ['getItem', 'setItem', 'removeItem', 'readStoredInteger', 'readStoredBoolean', 'writeStoredPreference', 'readWorkspaceStorage', 'writeWorkspaceStorage', 'removeWorkspaceStorage', 'readWebAgentState', 'writeWebAgentState']) {
      for (const key of collectStringArgs(record.text, methodName)) {
        if (file === 'frontend/src/aiAssistantState.ts' && ['getItem', 'setItem'].includes(methodName)
          && key === '${baseKey}:v2:${encodedScope(scope)}') continue;
        const normalizedKey = normalizeStorageKey(key);
        if (!allowedKeys.has(normalizedKey)) {
          findings.push({
            rule: 'unknown-storage-key',
            storageMethod: methodName,
            key,
            file: record.file,
            line: record.line,
            text: record.trimmed,
          });
        }
        if (!keyUses.has(normalizedKey)) keyUses.set(normalizedKey, []);
        keyUses.get(normalizedKey).push({ file: record.file, line: record.line, methodName });
      }
    }
  }
}

const themeText = fs.readFileSync(path.join(projectRoot, 'frontend/src/theme.ts'), 'utf8');
const indexText = fs.readFileSync(path.join(projectRoot, 'frontend/index.html'), 'utf8');
const serverText = fs.readFileSync(path.join(projectRoot, 'dashboard_server.py'), 'utf8');
const aiAssistantStateText = fs.readFileSync(path.join(projectRoot, 'frontend/src/aiAssistantState.ts'), 'utf8');
const aiAssistantPanelText = fs.readFileSync(path.join(projectRoot, 'frontend/src/AiAssistantPanel.tsx'), 'utf8');

if (
  /const DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY = ['"]biWebAgentDurableEventRequests['"]/.test(aiAssistantStateText)
  && /readWebAgentState\(DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY, scope\)/.test(aiAssistantStateText)
  && /writeWebAgentState\(DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY,/.test(aiAssistantStateText)
) {
  keyUses.set('biWebAgentDurableEventRequests', [{
    file: 'frontend/src/aiAssistantState.ts',
    line: 0,
    methodName: 'dual-scoped durable state helper',
  }]);
}

for (const key of allowedKeys) {
  if (!keyUses.has(key)) {
    findings.push({
      rule: 'allowed-storage-key-unused',
      key,
      detail: 'Remove this key from the allowlist if it is no longer used.',
    });
  }
}

for (const [key, owner] of preferenceKeyOwners) {
  const ownerText = fs.readFileSync(path.join(projectRoot, owner), 'utf8');
  if (!new RegExp(`readStored(?:Integer|Boolean)\\(\\s*['"]${key}['"]`).test(ownerText)) {
    findings.push({
      rule: 'preference-key-not-read-through-helper',
      key,
      file: owner,
    });
  }
  if (!new RegExp(`writeStoredPreference\\('${key}'`).test(ownerText)) {
    findings.push({
      rule: 'preference-key-not-written-through-helper',
      key,
      file: owner,
    });
  }
}

for (const [file, text] of [
  ['frontend/src/theme.ts', themeText],
  ['frontend/index.html', indexText],
  ['dashboard_server.py', serverText],
]) {
  if (!text.includes('biThemeBootstrap')) {
    findings.push({
      rule: 'theme-bootstrap-cache-missing',
      key: 'biThemeBootstrap',
      file,
    });
  }
}

if (
  !themeText.includes("import { removeWorkspaceStorage, writeWorkspaceStorage } from './workspaceClient';")
  || !themeText.includes("removeWorkspaceStorage('biThemeBootstrap')")
  || !themeText.includes("writeWorkspaceStorage('biThemeBootstrap', JSON.stringify(theme))")
) {
  findings.push({ rule: 'theme-bootstrap-cache-dual-scope-helper-missing' });
}
for (const [file, text] of [
  ['frontend/index.html', indexText],
  ['dashboard_server.py', serverText],
]) {
  if (
    !text.includes("localStorage.getItem('biActiveUserWorkspaceKey')")
    || !text.includes("localStorage.getItem('biActiveWorkspaceKey')")
    || !text.includes("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)")
  ) {
    findings.push({ rule: 'theme-bootstrap-cache-dual-scope-inline-missing', file });
  }
  if (/localStorage\.(?:getItem|setItem|removeItem)\(['"]biThemeBootstrap['"]/.test(text)) {
    findings.push({ rule: 'theme-bootstrap-global-cache-disallowed', file });
  }
}
if (serverText.includes('load_initial_theme_payload') || serverText.includes('inject_initial_theme_html_attributes')) {
  findings.push({ rule: 'theme-bootstrap-default-workspace-server-authority-disallowed' });
}

if (aiAssistantStateText.includes('biAgentAskSession') || !aiAssistantPanelText.includes("fetchWebAgentSession({ requestScope, signal: lease.controller.signal })")) {
  findings.push({ rule: 'web-agent-session-server-authority-missing' });
}
if (!/function encodedScope\(scope: WorkspaceRequestScope\)[\s\S]*?encodeURIComponent\(scope\.userWorkspaceKey\)[\s\S]*?encodeURIComponent\(scope\.workspaceKey\)[\s\S]*?\$\{baseKey\}:v2:\$\{encodedScope\(scope\)\}/.test(aiAssistantStateText)
  || /getActive(?:User)?WorkspaceKey/.test(aiAssistantStateText)) {
  findings.push({ rule: 'web-agent-browser-state-dual-scope-missing' });
}

const payload = {
  ok: findings.length === 0,
  files,
  allowedKeys: Array.from(allowedKeys).sort(),
  keyUses: Object.fromEntries(Array.from(keyUses.entries()).map(([key, uses]) => [key, uses])),
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
