import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createPatternRequirement } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const metadataActionsFile = 'frontend/src/useMetadataActions.ts';
const metadataActionsText = fs.readFileSync(path.join(projectRoot, metadataActionsFile), 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);

// The TypeScript API usage regression owns signal and workspace option forwarding.
requirePattern(
  metadataActionsText,
  /begin: beginConfigActionRequest,\s*cancel: cancelConfigActions,\s*run: runConfigAction,[\s\S]*?\} = useMetadataActionChannel\(resetMetadataBusyStates\)/,
  'config-action-request-channel-missing',
  'useMetadataActions should own the shared request channel for connector, relationship, and job-log actions.',
);
requirePattern(
  metadataActionsText,
  /const resetMetadataBusyStates = useCallback\([\s\S]*?setConnectorActionBusy\(false\)[\s\S]*?setRelationshipDeleteBusy\(false\)[\s\S]*?setImportJobDeleteBusy\(false\)[\s\S]*?const beginDashboardDataRequest = useCallback\([\s\S]*?cancelConfigActions\(\)/,
  'config-action-data-refresh-cleanup-missing',
  'Reloading dashboard data should abort config writes and clear stale busy states.',
);
requirePattern(
  metadataActionsText,
  /function saveRelationship\([\s\S]*?return runConfigAction\(\s*requestScope,\s*\(options\) => saveRelationshipConfig\(relationship, options\)[\s\S]*?setPayload\(nextPayload\)/,
  'save-relationship-missing-stale-guard',
  'Saving relationships should use config action request lifecycle and ignore stale responses.',
);
requirePattern(
  metadataActionsText,
  /function confirmDeleteImportJob\(\)[\s\S]*?runConfigAction\(\s*importJobDeleteDialog\.requestScope,\s*\(options\) => deleteImportJobConfig\(job\.jobKey, options\)[\s\S]*?setPayload\(nextPayload\)[\s\S]*?setImportJobDeleteBusy/,
  'delete-import-job-missing-stale-guard',
  'Deleting import job logs should use config action request lifecycle and ignore stale responses.',
);
requirePattern(
  metadataActionsText,
  /function saveConnector\([\s\S]*?runConfigAction\(\s*requestScope,\s*\(options\) => saveConnectorConfig\(connector, options\)[\s\S]*?setPayload\(nextPayload\)/,
  'save-connector-missing-stale-guard',
  'Saving connectors should use config action request lifecycle and ignore stale responses.',
);
requirePattern(
  metadataActionsText,
  /function confirmConnectorAction\(\)[\s\S]*?runConfigAction\(\s*connectorActionDialog\.requestScope,[\s\S]*?syncConnectorConfig\(connector, options\)[\s\S]*?deleteConnectorConfig\(connector, options\)[\s\S]*?setConnectorActionBusy[\s\S]*?['"]connector-sync['"]/,
  'connector-action-missing-stale-guard',
  'Syncing or deleting connectors should use config action request lifecycle and ignore stale responses.',
);

const payload = {
  ok: findings.length === 0,
  checked: {
    metadataActions: metadataActionsFile,
  },
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
