import fs from 'node:fs';
import path from 'node:path';
import { createPatternRequirement } from './lib/regression_assertions.mjs';

const root = path.resolve(import.meta.dirname, '..');
const app = fs.readFileSync(path.join(root, 'frontend/src/App.tsx'), 'utf8');
const actionExecutor = fs.readFileSync(path.join(root, 'frontend/src/agentActionExecutor.ts'), 'utf8');
const appPanelBody = fs.readFileSync(path.join(root, 'frontend/src/AppPanelBody.tsx'), 'utf8');
const panel = fs.readFileSync(path.join(root, 'frontend/src/AiAssistantPanel.tsx'), 'utf8');
const matchOptions = fs.readFileSync(path.join(root, 'frontend/src/agentMatchOptions.ts'), 'utf8');
const actionModel = fs.readFileSync(path.join(root, 'frontend/src/agentActionModel.ts'), 'utf8');
const card = fs.readFileSync(path.join(root, 'frontend/src/AiAssistantOperationDraftCard.tsx'), 'utf8');

const requirePattern = createPatternRequirement();

requirePattern(
  app,
  /await import\('\.\/agentActionExecutor'\)[\s\S]*?executeAgentAction\(action, \{[\s\S]*?readOnly: isViewer/,
  'ai-assistant-calculated-field-lazy-executor-missing',
  'Agent actions must lazy-load the role-gated executor with the current viewer authority.',
);
requirePattern(actionExecutor, /kind === 'save-calculated-field'[\s\S]*?runMutation\(configRequest, \(options\) => saveCalculatedFormula\([\s\S]*?\}, options\), setPayload\)[\s\S]*?tone: 'success'/, 'ai-assistant-calculated-field-executor-missing');
requirePattern(actionExecutor, /kind === 'delete-calculated-field'[\s\S]*?runMutation\(configRequest, \(options\) => deleteCalculatedFormula\(tableKey, fieldKey, options\), setPayload\)/, 'ai-assistant-calculated-field-delete-executor-missing');
requirePattern(actionModel, /delete trustedPayload\.undoAction;[\s\S]*?delete trustedPayload\.openAction;/, 'ai-assistant-unverified-follow-up-controls-not-stripped');
requirePattern(
  `${panel}\n${matchOptions}`,
  /dashboardKey: dashboardChoiceUseful && currentDashboardValue !== newDashboardOptionValue[\s\S]*?\? currentDashboardValue[\s\S]*?: ''/,
  'non-dashboard-ai-assistant-confirmation-still-includes-dashboard',
);
requirePattern(
  matchOptions,
  /payload\.config\.calculatedFields[\s\S]*?payload\.calculatedFields\?\.\[tableKey\][\s\S]*?source: 'calculated'/,
  'ai-assistant-calculated-field-match-options-missing',
  'Saved calculated fields must be selectable during AI object matching.',
);
requirePattern(appPanelBody, /<LazyFormulaManagementPanel[\s\S]*?activeTableKey=\{activeModule\?\.tableKey\}/, 'calculated-field-panel-delegation-missing');
requirePattern(actionModel, /kind === 'save-calculated-field'[\s\S]*?actionLabel: '保存口径'/, 'ai-assistant-calculated-field-card-missing');
requirePattern(card, /completedResult\?\.verificationReceipt\?\.status === 'verified'[\s\S]*?completedResult\?\.dashboardKey \|\| completedResult\?\.tableKey/, 'ai-assistant-calculated-field-verified-result-navigation-missing');

console.log('AI assistant calculated-field frontend contract regression: ok');
