import { isDateLikeColumn } from './dashboardModel';
import type { DashboardDataPayload, FieldProfileConfig, FieldSemanticConfig } from './types';

export type FieldValueProfile = FieldProfileConfig;
export type RelationshipPreAggregationFieldCapability = {
  numeric: boolean;
  typeLabel: string;
  reason: string;
};

const RELATIONSHIP_NUMERIC_CONFIGURED_TYPES = new Set(['number', 'numeric', 'currency', 'percent']);

export function getFieldValueProfile(
  rows: Array<Record<string, unknown>>,
  field: string,
  maxDistinct = 15,
  valueLimit = 5,
): FieldValueProfile {
  const counts = new Map<string, number>();
  for (let index = 0; index < rows.length && index < 1000; index++) {
    const value = String(rows[index][field] ?? '').trim();
    if (!value) continue;
    counts.set(value, (counts.get(value) ?? 0) + 1);
    if (counts.size > maxDistinct) break;
  }
  const truncated = counts.size > maxDistinct;
  const values = valueLimit === 0 ? [] : [...counts.entries()]
    .sort((left, right) => right[1] - left[1] || left[0].localeCompare(right[0], 'zh-Hans-CN'))
    .slice(0, valueLimit)
    .map(([value, count]) => ({ value, count }));
  const nonEmptyCount = values.reduce((total, item) => total + item.count, 0);
  const emptyCount = Math.max(rows.length - nonEmptyCount, 0);
  return {
    tableKey: '',
    field,
    rowCount: rows.length,
    nonEmptyCount,
    emptyCount,
    emptyRate: rows.length ? emptyCount / rows.length : 0,
    distinctCount: counts.size,
    truncated,
    groupable: counts.size > 1 && !truncated,
    numericRatio: 0,
    valueType: 'text',
    values,
    samples: values.map((item) => item.value).slice(0, 6),
  };
}

export function getFieldProfilesForTable(payload: DashboardDataPayload, tableKey: string): Map<string, FieldValueProfile> {
  const profiles = payload.fieldProfiles?.[tableKey] ?? [];
  return new Map(profiles.map((profile) => [profile.field, profile]));
}

export function relationshipFieldSemantic(payload: DashboardDataPayload, tableKey: string, field: string): FieldSemanticConfig | undefined {
  return payload.config.fieldSemantics?.find((item) => item.tableKey === tableKey && item.field === field);
}

export function getFieldSemanticsForTable(payload: DashboardDataPayload, tableKey: string) {
  const fields = new Map<string, FieldSemanticConfig>();
  for (const item of payload.config.fieldSemantics ?? []) {
    if (item.tableKey === tableKey && !fields.has(item.field)) fields.set(item.field, item);
  }
  return fields;
}

export function sourceRole(semantic: FieldSemanticConfig | undefined, column: string) {
  if ((!semantic || semantic.source === 'auto' && semantic.role === 'text')
    && /(渠道|类目|类别|来源|城市|省份)$/.test(column)) return 'dimension';
  return semantic?.role;
}

export function fieldSemanticRoleLabel(role: string | undefined): string {
  if (role === 'time') return '日期时间';
  if (role === 'measure') return '数值';
  if (role === 'dimension') return '分类';
  if (role === 'identifier') return '编号';
  if (role === 'status') return '状态';
  if (role === 'text') return '文本';
  return '未识别';
}

export function formatProfilePercent(value: number | undefined): string {
  const normalized = Number(value ?? 0);
  if (!Number.isFinite(normalized)) return '0%';
  return `${Math.round(normalized * 100)}%`;
}

export function fieldProfileTypeLabel(profile: FieldValueProfile | undefined, semantic: FieldSemanticConfig | undefined, sampleGroupable?: () => boolean): string {
  const kind = profile?.analysis?.kind ?? profile?.analysisKind;
  if (kind) return { number: '数值字段', time: '时间字段', category: '分类字段', identifier: '编号字段', text: '文本字段' }[kind];
  if (profile?.analysis?.label) return profile.analysis.label;
  if (semantic?.role === 'time') return '时间字段';
  if (semantic?.role === 'identifier') return '编号字段';
  if (semantic?.role === 'dimension' || semantic?.role === 'status') return '分类字段';
  if (semantic?.role === 'measure' || profile?.valueType === 'number' || (profile?.numericRatio ?? 0) >= 0.75) return '数值字段';
  if (profile ? profile.groupable : sampleGroupable?.()) return '分类字段';
  return '文本字段';
}

function isRelationshipIdentifierField(field: string): boolean {
  const normalized = field.trim().toLowerCase();
  if (!normalized) return false;
  if (/^(?:id|uuid|sku|spu)$|(?:_|-|\s)id$/.test(normalized)) return true;
  if (normalized.endsWith('id') && /[\u4e00-\u9fff]/.test(normalized)) return true;
  return /编号|编码|号码|单号/.test(normalized);
}

function isStrictNumericSample(value: unknown): boolean {
  if (typeof value === 'number') return Number.isFinite(value);
  const text = String(value ?? '').trim().replace(/,/g, '');
  if (!text) return false;
  const parsed = Number(text);
  return Number.isFinite(parsed);
}

export function relationshipPreAggregationFieldCapabilities(
  payload: DashboardDataPayload,
  tableKey: string,
  fields = payload.tableColumns[tableKey] ?? [],
): Record<string, RelationshipPreAggregationFieldCapability> {
  if (!fields.length) return {};
  const columns = new Set(payload.tableColumns[tableKey]);
  const configuredTypes = new Map(payload.config.tableFields
    .filter((item) => item.tableKey === tableKey).reverse().map((item) => [item.name, item.type]));
  const semantics = getFieldSemanticsForTable(payload, tableKey);
  const profiles = getFieldProfilesForTable(payload, tableKey);
  return Object.fromEntries(fields.map((field) => [field, capability(field)]));

  function capability(field: string): RelationshipPreAggregationFieldCapability {
    if (!field || !columns.has(field)) {
      return { numeric: false, typeLabel: '未知字段', reason: '字段不存在或尚未完成字段识别' };
    }
    const configuredType = String(configuredTypes.get(field) ?? '').trim().toLowerCase();
    if (configuredType && !RELATIONSHIP_NUMERIC_CONFIGURED_TYPES.has(configuredType)) {
      return configuredType === 'date' || configuredType === 'datetime' || configuredType === 'time'
        ? { numeric: false, typeLabel: '日期字段', reason: `字段配置类型为 ${configuredType}，只允许透传原值` }
        : { numeric: false, typeLabel: '文本字段', reason: `字段配置类型为 ${configuredType}，只允许透传原值` };
    }

    const semantic = semantics.get(field);
    const role = String(semantic?.role ?? '').trim().toLowerCase();
    const blockedRoleLabels: Record<string, string> = {
      time: '日期字段',
      dimension: '分类字段',
      identifier: '编号字段',
      status: '状态字段',
      text: '文本字段',
    };
    if (blockedRoleLabels[role]) {
      return { numeric: false, typeLabel: blockedRoleLabels[role], reason: `字段用途为${fieldSemanticRoleLabel(role)}，只允许透传原值` };
    }
    if ((semantic?.usage as Record<string, unknown> | undefined)?.aggregatable === false) {
      return { numeric: false, typeLabel: '非计算字段', reason: '字段语义明确标记为不可聚合，只允许透传原值' };
    }
    if (isDateLikeColumn(field)) {
      return { numeric: false, typeLabel: '日期字段', reason: '日期和时间字段只允许透传原值' };
    }
    if (isRelationshipIdentifierField(field)) {
      return { numeric: false, typeLabel: '编号字段', reason: '编号或 ID 只用于匹配，只允许透传原值' };
    }

    const profile = profiles.get(field);
    if (profile) {
      if (profile.nonEmptyCount > 0 && profile.numericRatio === 1) {
        return { numeric: true, typeLabel: '数值字段', reason: '字段配置、语义和非空样本均支持数值计算' };
      }
      if (profile.numericRatio > 0) {
        return { numeric: false, typeLabel: '混合字段', reason: '样本同时包含数值和非数值内容，只允许透传原值' };
      }
      return {
        numeric: false,
        typeLabel: profile.groupable ? '分类字段' : '文本字段',
        reason: '非空样本不是数值，只允许透传原值',
      };
    }

    const samples = (payload.tableData[tableKey] ?? [])
      .slice(0, 80)
      .map((row) => row[field])
      .filter((value) => value !== null && value !== undefined && String(value).trim() !== '');
    if (samples.length && samples.every(isStrictNumericSample)) {
      return { numeric: true, typeLabel: '数值字段', reason: '当前非空样本均可安全转换为数值' };
    }
    return {
      numeric: false,
      typeLabel: samples.length ? '文本或混合字段' : '空字段',
      reason: samples.length ? '样本中存在不可转换为数值的内容，只允许透传原值' : '没有非空样本可证明该字段可安全计算',
    };
  }
}

export function semanticHasUsageFlag(semantic: FieldSemanticConfig | undefined, key: string): boolean {
  return Boolean(semantic?.usage && (semantic.usage as Record<string, unknown>)[key]);
}

export function inferRelationshipCardinality(
  leftSemantic: FieldSemanticConfig | undefined,
  rightSemantic: FieldSemanticConfig | undefined,
) {
  const leftUnique = semanticHasUsageFlag(leftSemantic, 'uniqueKeyCandidate');
  const rightUnique = semanticHasUsageFlag(rightSemantic, 'uniqueKeyCandidate');
  if (leftUnique && rightUnique) return { label: '一对一推断', shortLabel: '1:1', description: '两侧字段都像唯一键，适合做主档或明细一一核对。' };
  if (leftUnique) return { label: '一对多推断', shortLabel: '1:*', description: '左侧字段更像唯一键，右侧可能有多条明细匹配同一左表记录。' };
  if (rightUnique) return { label: '多对一推断', shortLabel: '*:1', description: '右侧字段更像唯一键，适合从右表给左表补充维度信息。' };
  return { label: '多对多或未定', shortLabel: '*:*', description: '还没有足够唯一性信号，保存前建议先预览重复键和匹配样本。' };
}

export function relationshipFieldProfilePurpose(
  field: string,
  semantic: FieldSemanticConfig | undefined,
  profile: FieldValueProfile,
): { tone: string; title: string; body: string } {
  const role = semantic?.role;
  if (semanticHasUsageFlag(semantic, 'uniqueKeyCandidate') || role === 'identifier') {
    return { tone: 'joinable', title: '适合关联键', body: '字段像编号或 ID，适合用于表与表之间的匹配；保存前仍要看样本重合率。' };
  }
  if (profile.groupable && (role === 'dimension' || role === 'status' || role === 'text')) {
    return { tone: 'groupable', title: '适合分组/筛选', body: '样本里有少量重复取值，适合做图表维度、筛选器或字段取值画像。' };
  }
  if (role === 'measure') return { tone: 'measure', title: '适合汇总数值', body: '字段更像金额或数量，通常用于求和、均值等聚合，不建议直接当关联字段。' };
  if (role === 'time' || isDateLikeColumn(field)) return { tone: 'time', title: '适合时间口径', body: '字段更适合做时间筛选、趋势分组或排序，不适合用作跨表主键。' };
  if (profile.truncated || profile.distinctCount > 15) return { tone: 'detail', title: '高基数字段', body: '取值种类较多，更适合明细搜索或标识参考；是否能关联要依赖样本重合。' };
  return { tone: 'detail', title: '适合明细查看', body: '当前样本没有明显分类特征，建议结合字段含义和预览结果判断用途。' };
}

export function relationshipProfileCountLabel(profile: FieldValueProfile): string {
  if (profile.truncated || profile.distinctCount > 15) return '超过 15 组';
  if (profile.distinctCount > 1) return `${profile.distinctCount} 组`;
  return '未形成分组';
}
