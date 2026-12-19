const OPERATOR_LABELS = {
  contains: '包含',
  equals: '等于',
  in: '属于',
  between: '介于',
  notEquals: '不等于',
  gt: '大于',
  gte: '大于等于',
  lt: '小于',
  lte: '小于等于',
  empty: '为空',
  notEmpty: '不为空',
};

export type DashboardFilterOperator = keyof typeof OPERATOR_LABELS;

export const FILTER_OPERATOR_OPTIONS = Object.entries(OPERATOR_LABELS).map(([value, label]) => ({
  value: value as DashboardFilterOperator,
  label,
}));

export function normalizeFilterOperator(value: unknown, fallback: DashboardFilterOperator): DashboardFilterOperator {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(OPERATOR_LABELS, value)
    ? value as DashboardFilterOperator
    : fallback;
}

export function normalizeFilterRuleArray(
  filters: unknown,
  columns: string[] | null,
  fallback: DashboardFilterOperator,
  fallbackId: (field: string, index: number) => string,
) {
  if (!Array.isArray(filters)) return [];
  const generatedIds = new Set<string>();
  return filters
    .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
    .map((item, index) => {
      const field = String(item.field ?? '').trim();
      let id = String(item.id ?? fallbackId(field, index));
      if (item.id == null) {
        if (generatedIds.has(id)) id += `-${index}`;
        generatedIds.add(id);
      }
      return {
        id,
        field,
        operator: normalizeFilterOperator(item.operator, fallback),
        value: Array.isArray(item.value) ? JSON.stringify(item.value) : String(item.value ?? ''),
        enabled: item.enabled !== false,
      };
    })
    .filter((item) => item.field && (columns === null || columns.includes(item.field)));
}
