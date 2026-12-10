import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const formulaManagementPanelPath = path.join(projectRoot, 'frontend/src/FormulaManagementPanel.tsx');
const configPanelPath = path.join(projectRoot, 'frontend/src/ConfigCodePanel.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const formulaApiPath = path.join(projectRoot, 'frontend/src/formulaApi.ts');
const formulaManagementPanelText = fs.readFileSync(formulaManagementPanelPath, 'utf8');
const configPanelText = fs.readFileSync(configPanelPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const formulaApiText = fs.readFileSync(formulaApiPath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);

requirePattern(
  apiText,
  /export async function applyConfig\([\s\S]*?options:\s*[^=\n]+ = \{\}[\s\S]*?request\('\/api\/config-apply', \{[\s\S]*?headers: talentMutationHeaders\(options\),\s*body: JSON\.stringify\(\{ confirm: true, config \}\),\s*signal: options\.signal,\s*\}, undefined, \{ scope: options\.requestScope \}\)/,
  'applyConfig-api-missing-abort-signal',
  'applyConfig must preserve the exact confirmation body and send AbortSignal, operation key and workspace scope.',
);
requirePattern(
  formulaApiText,
  /export\s+async\s+function\s+updateCalculatedFields\([^;]*?options:\s*[^=\n]+?\s*=\s*\{\}[\s\S]*?postJson\([\s\S]*?,\s*options\);[\s\S]*?\n\}/,
  'updateCalculatedFields-api-missing-abort-signal',
  'updateCalculatedFields should pass its RequestOptions, including AbortSignal, through postJson().',
);

const panelBodySection = formulaManagementPanelText;

requirePattern(
  configPanelText,
  /const applyRequest = useMetadataActionChannel\(setBusy\)/,
  'config-apply-request-channel-missing',
  'ConfigCodePanel should use the shared request channel for applying config JSON.',
);
requirePattern(
  configPanelText,
  /const \[requestScope\] = useState\(\(\) => getPayloadRequestScope\(payload\)\);[\s\S]*?const loadConfig = useCallback[\s\S]*?if \(!requestScope \|\| !isCurrentWorkspaceRequestScope\(requestScope\)\) return;[\s\S]*?const canPublish = \(\) => exportRequest\.isCurrent\(lease\) && isCurrentWorkspaceRequestScope\(requestScope\);[\s\S]*?exportConfig\(\{ signal: lease\.controller\.signal, requestScope \}\);[\s\S]*?if \(!canPublish\(\)\) return;[\s\S]*?setConfigText[\s\S]*?catch \(error\) \{\s*if \(!canPublish\(\)\) return;[\s\S]*?exportRequest\.finish\(lease\)/,
  'config-export-scope-missing',
  'Export requires the original panel scope and suppresses stale text, time, and feedback while cleaning up its own request.',
);
requirePattern(
  configPanelText,
  /function confirmConfigApply\(\)[\s\S]*?return applyRequest\.run\(\s*requestScope,\s*\(options\) => applyConfig\(pendingApply, options\),\s*\(nextPayload\) => \{\s*onApplied\(nextPayload\);[\s\S]*?'应用配置失败',\s*setBusy,\s*false,\s*'config-apply',\s*'current-workspace-config',/,
  'config-apply-missing-stale-guard',
  'Applying metadata config should use AbortSignal and ignore stale success/error/finally work.',
);
requirePattern(
  configPanelText,
  /recoveryReceipt\?\.status === 'ready'[\s\S]*?已创建恢复点/,
  'config-apply-unverified-recovery-toast',
  'Config apply may report an automatic recovery point only when its receipt is ready.',
);
requirePattern(
  configPanelText,
  /applyConfirm\.trim\(\) !== 'APPLY'[\s\S]*?系统会在写入前创建恢复点；恢复时会新建同级沙盒，不会覆盖当前工作区/,
  'config-apply-safety-gates-missing',
  'Applying metadata config should retain exact APPLY confirmation and recovery-point disclosure.',
);
requirePattern(
  panelBodySection,
  /async function submitCalculatedFields\(\)[\s\S]*?isCurrentWorkspaceRequestScope\(requestScope\)[\s\S]*?const lease = begin\(\)[\s\S]*?updateCalculatedFields\(calculatedTableKey, allCurrentFields, requestOptions\(lease\)\)[\s\S]*?canPublish\(lease\)[\s\S]*?onCalculatedFieldsSaved\(nextPayload\)[\s\S]*?catch \(error\) \{[\s\S]*?canPublish\(lease\)[\s\S]*?finally \{\s*finishFormulaRequest\(lease\)/,
  'calculated-fields-bulk-save-missing-stale-guard',
  'Bulk saving calculated fields should use the formula request lifecycle and ignore stale responses.',
);

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    formulaApi: 'frontend/src/formulaApi.ts',
    formulaManagementPanel: 'frontend/src/FormulaManagementPanel.tsx',
    configPanel: 'frontend/src/ConfigCodePanel.tsx',
  },
  signalApiFunctions: ['applyConfig', 'updateCalculatedFields'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
