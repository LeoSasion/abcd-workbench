import type { CalculatedFieldConfig, NavigationModule } from './types';
import { isDateLikeColumn } from './dashboardModel';
import type { FormulaTemplateKey } from './FormulaEditorDialog';

export function buildFormulaTemplate(template: FormulaTemplateKey, columns: string[]): string {
  const amount = columns.find((column) => /动账金额|金额|费用|GMV|成交|收入|支出/.test(column)) ?? columns[0] ?? '';
  const direction = columns.find((column) => /动账方向|方向|收支/.test(column)) ?? columns[0] ?? '';
  const first = columns.find((column) => column !== amount && column !== direction) ?? columns[0] ?? '';
  const second = columns.find((column) => column !== first && column !== amount && column !== direction) ?? columns[1] ?? first;
  if (template === 'signedAmount') return `IF([${direction}]="出账",-ABS([${amount}]),IF([${direction}]="入账",ABS([${amount}]),[${amount}]))`;
  if (template === 'arithmetic') return `[${amount}] + [${second || amount}]`;
  if (template === 'conditional') return `IF([${first || amount}]="条件","结果","其他")`;
  if (template === 'concat') return `CONCAT([${first || amount}],"-",[${second || first || amount}])`;
  if (template === 'datePart') return `[${columns.find(isDateLikeColumn) ?? first ?? amount}]`;
  return '';
}

const LOOKUP_DEPENDENCY_KEYS = new Set(['lookupTable', 'lookupIdField', 'lookupNicknameField']);
export const LEGACY_TALENT_LOOKUP_FORMULA = 'talent_nickname_lookup';
export const FORMULA_MANAGEMENT_COPY = { boundary: '口径管理只维护本表附加字段和公式；达人跨表规则请到“关联建模”按需配置。', legacy: '条历史达人匹配规则仅供查询兼容，不可在此编辑，请到“关联建模”新建或修改。' };

export function isLegacyTalentLookupField(field: CalculatedFieldConfig): boolean {
  return field.formulaType === LEGACY_TALENT_LOOKUP_FORMULA;
}

export function manageableCalculatedFields(fields: CalculatedFieldConfig[] | undefined): CalculatedFieldConfig[] {
  return (fields ?? []).filter((field) => !isLegacyTalentLookupField(field));
}

export function resolveFormulaCatalogTable(
  tables: NavigationModule[],
  fields: CalculatedFieldConfig[],
  [current, active, context]: [current?: string, active?: string, context?: string],
  followNavigation: boolean,
): string {
  return [!followNavigation && current, active, context].find(
    (key) => key && tables.some((module) => module.tableKey === key),
  )
    || tables.find((module) => fields.some((field) => field.tableKey === module.tableKey))?.tableKey
    || tables[0]?.tableKey || '';
}

export function calculatedFormulaLabel(formulaType: string): string {
  if (formulaType === 'signed_amount') return '方向金额净额';
  if (formulaType === LEGACY_TALENT_LOOKUP_FORMULA) return '历史达人匹配（兼容）';
  if (formulaType === 'expression') return '自定义公式';
  return formulaType || '未知公式';
}

export function calculatedFormulaDescription(field: CalculatedFieldConfig): string {
  if (field.formulaType === 'signed_amount') {
    const directionField = String(field.dependencies?.directionField ?? '动账方向');
    const amountField = String(field.dependencies?.amountField ?? '动账金额');
    return `${directionField}=出账时取 -ABS(${amountField})，${directionField}=入账时取 ABS(${amountField})，其他情况按原金额处理。`;
  }
  if (isLegacyTalentLookupField(field)) {
    const talentIdField = String(field.dependencies?.talentIdField ?? '达人ID');
    const nicknameField = String(field.dependencies?.lookupNicknameField ?? '达人昵称');
    return `历史兼容规则：按当前表的 ${talentIdField} 读取达人映射中的${nicknameField}；新建或修改请改用关联建模。`;
  }
  return field.formulaText || '该公式类型暂未配置可视化说明。';
}

export function calculatedDependencyEntries(field: CalculatedFieldConfig): Array<{ key: string; label: string; value: string }> {
  const formulaFields = field.dependencies?.fields;
  if (Array.isArray(formulaFields) && formulaFields.length) {
    return formulaFields.map((value, index) => ({ key: `field-${index}`, label: '依赖字段', value: String(value ?? '') }));
  }
  if (field.formulaType === 'signed_amount') {
    return [
      { key: 'directionField', label: '方向字段', value: String(field.dependencies?.directionField ?? '动账方向') },
      { key: 'amountField', label: '金额字段', value: String(field.dependencies?.amountField ?? '动账金额') },
    ];
  }
  if (isLegacyTalentLookupField(field)) {
    return [
      { key: 'talentIdField', label: '当前表ID字段', value: String(field.dependencies?.talentIdField ?? '达人ID') },
      { key: 'lookupTable', label: '关系引用源', value: '达人映射' },
      { key: 'lookupNicknameField', label: '映射昵称字段', value: String(field.dependencies?.lookupNicknameField ?? '达人昵称') },
    ];
  }
  return Object.entries(field.dependencies ?? {}).map(([key, value]) => ({ key, label: key, value: String(value ?? '') }));
}

export function missingCalculatedDependencies(field: CalculatedFieldConfig, sourceColumns: string[]) {
  return calculatedDependencyEntries(field)
    .filter((item) => !LOOKUP_DEPENDENCY_KEYS.has(item.key))
    .filter((item) => !sourceColumns.includes(item.value));
}

export function calculatedFormatLabel(format: Record<string, unknown> | undefined): string {
  const type = String(format?.type ?? '');
  if (type === 'currency') return '金额';
  if (type === 'percent') return '百分比';
  if (type === 'number') return '数值';
  if (type === 'text') return '文本';
  if (type === 'date') return '日期';
  if (type === 'boolean') return '布尔';
  return type || '自动';
}

export function calculatedValueTypeLabel(valueType: unknown): string {
  const type = String(valueType ?? 'number').toLowerCase();
  if (type === 'text') return '文本字段';
  if (type === 'date') return '日期字段';
  if (type === 'boolean') return '布尔字段';
  return '数值字段';
}
