import type { DashboardDataPayload } from './types';

export function dashboardDataRevision({ config, workspace, summary }: DashboardDataPayload, refresh = 0): string {
  // An older job can finish last and replace data without changing the row count.
  const imports = config.importJobs?.filter(job => job.status === 'success' || job.status === 'succeeded').map(job => job.jobKey);
  const metrics = config.metricDefinitions?.map(m => [m.metricKey, m.tableKey, m.enabled, m.aggregation, m.field,
    m.filters, m.formulaText ?? m.formulaAst, m.updatedAt]);
  const fields = config.calculatedFields?.map(f => [f.fieldKey, f.enabled, f.formulaText ?? f.formulaAst, f.updatedAt]);
  const models = config.relationships?.map(r => r.relationshipRevision);
  return JSON.stringify([workspace?.userWorkspaceKey, workspace?.key, imports, summary.tableCounts, metrics, fields, models, refresh]);
}

// A source can itself contain the literal text “（空值）”. Never filter that text as a blank.
export function blankCategoryLabel(rows: Record<string, unknown>[] | undefined, field: string): string {
  const values = new Set(rows?.map(row => String(row[field] ?? '')));
  let label = '（空值）';
  for (let n = 2; values.has(label); n++) label = '（空值 · ' + n + '）';
  return label;
}

export function categoryLabel(value: unknown, blank: string) {
  const text = String(value ?? '');
  return text.trim() ? text : blank;
}

// A missing aggregate (for example SAFE_DIVIDE by zero) is not a numeric zero.
export function readMetricNumber(value: unknown): number | null {
  if (typeof value === 'string' && value.trim()) value = Number(value);
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}
