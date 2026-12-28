import { postJson } from './apiClient';
import type { CalculatedFieldConfig, DashboardDataPayload, MetricDefinitionConfig, ScopedRequestOptions } from './types';

export interface FormulaPreviewResult {
  scope: 'row' | 'metric' | string;
  tableKey: string;
  formulaText: string;
  formulaAst: Record<string, unknown>;
  dependencies: Record<string, unknown>;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  groupColumns?: string[];
  groupRows?: Array<Record<string, unknown>>;
}

export interface FormulaSuggestionResult {
  scope: 'metric' | string;
  tableKey: string;
  metricName: string;
  formulaText: string;
  formulaAst?: Record<string, unknown>;
  dependencies?: Record<string, unknown>;
  explanation?: string;
  warnings?: string[];
  llm?: Record<string, unknown>;
}

export async function updateCalculatedFields(
  tableKey: string,
  fields: CalculatedFieldConfig[],
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { updatedCalculatedFields?: string }> {
  return postJson(`/api/calculated-fields/${encodeURIComponent(tableKey)}`, { fields }, options);
}

export async function previewFormula(payload: {
  scope: 'row' | 'metric';
  tableKey: string;
  name?: string;
  metricName?: string;
  formulaText: string;
  groupField?: string;
  groupAlias?: string;
  filters?: MetricDefinitionConfig['filters'];
}, options: ScopedRequestOptions = {}): Promise<{ formulaPreview: FormulaPreviewResult }> {
  return postJson('/api/formula-preview', payload, options);
}

export async function suggestFormula(payload: {
  scope?: 'metric';
  tableKey: string;
  prompt: string;
  currentFormula?: string;
}, options: ScopedRequestOptions = {}): Promise<{ formulaSuggestion: FormulaSuggestionResult }> {
  return postJson('/api/formula-suggest', payload, options);
}

export async function saveCalculatedFormula(
  tableKey: string,
  field: Partial<CalculatedFieldConfig> & { name: string; formulaText: string },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { savedCalculatedField?: CalculatedFieldConfig }> {
  return postJson(`/api/calculated-fields/${encodeURIComponent(tableKey)}`, { action: 'upsert', field }, options);
}

export async function deleteCalculatedFormula(
  tableKey: string,
  fieldKey: string,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { deletedCalculatedField?: string; references?: string[] }> {
  return postJson(`/api/calculated-fields/${encodeURIComponent(tableKey)}`, { action: 'delete', fieldKey }, options);
}

export async function saveMetricFormula(
  tableKey: string,
  metric: Partial<MetricDefinitionConfig> & { name: string; formulaText: string },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { savedMetricFormula?: MetricDefinitionConfig }> {
  const { metricRevision, ...definition } = metric;
  const expectedMetricRevision = metric.metricKey ? metricRevision ?? '' : undefined;
  return postJson(`/api/metric-formulas/${encodeURIComponent(tableKey)}`, {
    action: 'upsert', metric: definition, expectedMetricRevision,
  }, options);
}

export async function deleteMetricFormula(
  tableKey: string,
  metric: Pick<MetricDefinitionConfig, 'metricKey' | 'metricRevision'>,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { deletedMetricFormula?: string; references?: string[] }> {
  return postJson(`/api/metric-formulas/${encodeURIComponent(tableKey)}`, {
    action: 'delete', metricKey: metric.metricKey, expectedMetricRevision: metric.metricRevision ?? '',
  }, options);
}
