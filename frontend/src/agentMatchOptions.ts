import type { DashboardDataPayload } from './types';

export function buildCalculatedFieldMatchOptions(
  payload: DashboardDataPayload,
  tableKey: string,
  tableName: string,
): Array<Record<string, unknown>> {
  const configs = (payload.config.calculatedFields ?? []).filter((item) => item.enabled && item.tableKey === tableKey);
  const names = new Set([...(payload.calculatedFields?.[tableKey] ?? []), ...configs.map((item) => item.name)]);
  return Array.from(names, (field) => {
    const config = configs.find((item) => item.name === field);
    const formatType = String(config?.format?.type ?? 'auto');
    return {
      id: `${tableKey}:${field}`,
      label: `${tableName}-${field}`,
      tableKey,
      tableName,
      field,
      aggregation: config?.valueType === 'number' ? 'sum' : 'count',
      valueFormat: ['currency', 'percent'].includes(formatType) ? formatType : 'auto',
      source: 'calculated',
      reason: '已保存的附加字段，可作为筛选、分组或指标口径',
    };
  });
}
