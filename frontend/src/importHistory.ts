import { jobIsSuccessful } from './importJobModel';
import { IMPORT_CONFLICT_OPTIONS } from './importOptions';
import { getPayloadRequestScope, hasSameScope } from './workspaceClient';
import type { DashboardDataPayload, ImportConflictRule, ImportJobLog, ImportMode, NavigationModule } from './types';

export type UpdateRule = {
  tableKey: string;
  action: Exclude<ImportMode, 'created' | 'create'>;
  uniqueFields: string[];
  conflictRule: ImportConflictRule;
};

// Compare labels only. Reading the file and validating its fields belong to the import task.
function seriesName(name: string) {
  return name.trim().toLowerCase().replace(/\.(csv|xls[xmb]?)$/, '')
    .replace(/[-_ .]*(?:19|20)\d{2}[-_.年]?(?:0[1-9]|1[0-2])(?:[-_.月]?(?:0[1-9]|[12]\d|3[01])日?)?月?$/, '').trim();
}

export function updateHistory(payload: DashboardDataPayload, tables: NavigationModule[], filename: string): {
  candidates: NavigationModule[]; matches: ImportJobLog[]; rule?: UpdateRule;
} {
  const name = seriesName(filename);
  const scope = getPayloadRequestScope(payload);
  const matches = (payload.config.importJobs ?? []).filter(job => jobIsSuccessful(job)
    && (!job.requestScope || (scope && hasSameScope(scope, job.requestScope)))
    && (job.filename === filename || (name && seriesName(job.filename || '') === name)));
  const candidates = tables.filter(table => (name && seriesName(table.name) === name)
    || matches.some(job => job.tableKey === table.tableKey));
  const history = { candidates, matches };
  // A file name is never proof of identity. Only offer to fill in the form when the
  // previous committed Web task and the current table agree, with no alternative target.
  if (!scope || candidates.length !== 1 || !matches.length) return history;
  const table = candidates[0];
  if (matches.some(job => job.tableKey !== table.tableKey)) return history;
  const time = (job: ImportJobLog) => job.committedAt || job.createdAt || '';
  matches.sort((a, b) => time(b).localeCompare(time(a)));
  const previous = matches[0];
  if (!previous.requestScope || previous.status !== 'succeeded' || !previous.committedAt
    || !table.moduleKey || previous.moduleKey !== table.moduleKey) return history;
  const { action, tableKey, uniqueFields, conflictRule, committedAt } = previous;
  if (action !== 'merge' && action !== 'append' && action !== 'replace') return history;
  if (matches.some(job => time(job) === committedAt && (job.action !== action
    || (action === 'merge' && (job.conflictRule !== conflictRule
      || JSON.stringify(job.uniqueFields) !== JSON.stringify(uniqueFields)))))) return history;
  const rule: UpdateRule = { action, tableKey, uniqueFields: [], conflictRule: 'abort' };
  if (action === 'merge') {
    const policy = payload.config.tableImportPolicies.find(item => item.tableKey === tableKey);
    if (!policy || policy.conflictRule !== conflictRule || !IMPORT_CONFLICT_OPTIONS.some(option => option.value === conflictRule)
      || !uniqueFields?.length || new Set(uniqueFields).size !== uniqueFields.length
      || !uniqueFields.every(key => payload.tableColumns[tableKey]?.includes(key))
      || JSON.stringify(policy.uniqueFields) !== JSON.stringify(uniqueFields)) return history;
    rule.uniqueFields = uniqueFields;
    rule.conflictRule = policy.conflictRule;
  }
  return { ...history, rule };
}
