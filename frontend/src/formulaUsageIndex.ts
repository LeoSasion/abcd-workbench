import type { CalculatedFieldConfig, DashboardDataPayload, MetricDefinitionConfig } from './types';

export type FormulaUsageIndex = {
  fields: ReadonlyMap<string, ReadonlyMap<string, string[]>>;
  metrics: ReadonlyMap<string, ReadonlyMap<string, string[]>>;
};

function usageTable(index: Map<string, Map<string, string[]>>, tableKey: string) {
  const tableUsage = index.get(tableKey) ?? new Map<string, string[]>();
  index.set(tableKey, tableUsage);
  return tableUsage;
}

export function buildFormulaUsageIndex(payload: DashboardDataPayload): FormulaUsageIndex {
  const calculatedFields = new Map<string, Map<string, string[]>>();
  const metricFormulas = new Map<string, Map<string, string[]>>();
  (payload.config.calculatedFields ?? []).forEach((field) => {
    usageTable(calculatedFields, field.tableKey).set(field.name, []);
  });
  (payload.config.metricDefinitions ?? []).forEach((metric) => {
    usageTable(metricFormulas, metric.tableKey).set(metric.metricKey, []);
    if (metric.enabled === false) return;
    const tableUsage = calculatedFields.get(metric.tableKey);
    if (!tableUsage) return;
    const fields = new Set(Array.isArray(metric.dependencies?.fields) ? metric.dependencies.fields.map(String) : []);
    fields.add(metric.field);
    fields.forEach((fieldName) => tableUsage.get(fieldName)?.push(`指标：${metric.name}`));
  });
  (payload.config.dashboardModules ?? []).forEach((module) => {
    const usageItem = `组件：${module.title}`;
    const metricKey = module.config?.metricKey;
    if (typeof metricKey === 'string') metricFormulas.get(module.sourceKey)?.get(metricKey)?.push(usageItem);
    const tableUsage = calculatedFields.get(module.sourceKey);
    if (!tableUsage) return;
    const config = module.config ?? {};
    const serializedConfig = JSON.stringify(config);
    const formulaText = String(config.metricFormulaText ?? '');
    tableUsage.forEach((usage, fieldName) => {
      if (serializedConfig.includes(`"${fieldName}"`) || formulaText.includes(`[${fieldName}]`)) usage.push(usageItem);
    });
  });
  return { fields: calculatedFields, metrics: metricFormulas };
}

export function getCalculatedFieldUsage(index: FormulaUsageIndex, field: CalculatedFieldConfig) {
  return index.fields.get(field.tableKey)?.get(field.name) ?? [];
}

export function getMetricFormulaUsage(index: FormulaUsageIndex, metric: MetricDefinitionConfig) {
  return index.metrics.get(metric.tableKey)?.get(metric.metricKey) ?? [];
}
