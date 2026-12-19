import type { DataRelationshipJoinType } from './types';
import type { RelationshipGraphEdge } from './metadataImpact';

export function formatRelationshipPercent(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '待预览';
  return `${Math.round(value * 100)}%`;
}

const RELATIONSHIP_QUALITY_LABELS = {
  validated: '已验证',
  stale: '需重新验证',
  draft: '待验证草案',
  strong: '高置信',
  medium: '待确认',
  weak: '低置信',
  unverified: '待核验',
  'review-required': '需复核',
};

export function relationshipQualityClass(edge: RelationshipGraphEdge): keyof typeof RELATIONSHIP_QUALITY_LABELS {
  if (edge.saved) return edge.validationState === 'validated' ? 'validated' : edge.validationState === 'stale' ? 'stale' : 'draft';
  const status = edge.recommendation?.evidenceStatus;
  if (!status || status === 'unverified') return 'unverified';
  if (status === 'review-required') return 'review-required';
  if (status === 'strong') return 'strong';
  if (status === 'supported') return 'medium';
  return 'weak';
}

export function relationshipQualityLabel(edge: RelationshipGraphEdge): string {
  return RELATIONSHIP_QUALITY_LABELS[relationshipQualityClass(edge)];
}

export function relationshipRecommendationSummary(edge: RelationshipGraphEdge): string {
  const quality = relationshipQualityClass(edge);
  if (quality === 'stale') return '关系曾完成验证，但关联数据源已经刷新，需要重新预览后才能用于新组件。';
  if (quality === 'draft') return '关系配置已保存，但尚未通过样本预览，不会作为新跨表组件的默认关系。';
  if (quality === 'validated') return edge.usedWidgets.length ? `已验证，并被 ${edge.usedWidgets.length} 个看板组件复用。` : '已完成样本验证，可被视图和看板复用。';
  if (quality === 'unverified') return '当前为初步样本。字段等价分析完成后，请重新推荐并预览。';
  if (quality === 'review-required') return '请核对字段含义、不同值数量和业务粒度。名称相同也可能无法唯一定位记录。';
  if (quality === 'strong') return '两侧字段值覆盖较好，请预览核对唯一性和金额。';
  if (quality === 'medium') return '字段语义较接近，仍需预览确认。';
  if ((edge.overlapRatio ?? 1) <= 0) return '样本值暂未重合，只适合人工核对，不建议直接保存。';
  return '推荐信号较弱，建议先查看字段含义和预览样本。';
}

export function relationshipJoinTypeLabel(joinType: DataRelationshipJoinType): string {
  if (joinType === 'inner') return '内连接';
  if (joinType === 'lookup') return '查找引用';
  return '左连接';
}

export function relationshipFilterOperatorLabel(operator: string): string {
  const labels: Record<string, string> = {
    contains: '包含',
    equals: '等于',
    in: '属于',
    notEquals: '不等于',
    empty: '为空',
    notEmpty: '不为空',
    gt: '大于',
    gte: '大于或等于',
    lt: '小于',
    lte: '小于或等于',
  };
  return labels[operator] ?? '满足条件';
}

export function relationshipAggregationLabel(aggregation: string): string {
  return ({ none: '不计算（唯一匹配）', sum: '求和', count: '计数', avg: '平均', min: '最小值', max: '最大值' } as Record<string, string>)[aggregation] ?? '汇总';
}

export function relationshipJoinTypeDescription(joinType: DataRelationshipJoinType, leftName: string, rightName: string): string {
  if (joinType === 'inner') return `只保留 ${leftName} 和 ${rightName} 都能匹配到的记录。`;
  if (joinType === 'lookup') return `以 ${leftName} 为主表，从 ${rightName} 查找补充字段。`;
  return `以 ${leftName} 为主表，匹配不到 ${rightName} 时仍保留左表记录。`;
}

export function relationshipModelAdvice(edge: RelationshipGraphEdge): Array<{ tone: string; title: string; body: string }> {
  const items: Array<{ tone: string; title: string; body: string }> = [];
  const overlap = edge.overlapRatio;
  if (!edge.saved) items.push({ tone: 'medium', title: '候选关系', body: '这条线还没有保存。用于看板复用前，需要先预览并保存验证结果。' });
  if (edge.saved && edge.validationState === 'stale') items.push({ tone: 'medium', title: '验证已过期', body: '关联数据源在上次验证后发生刷新。重新预览并保存验证结果后才能用于新组件。' });
  else if (edge.saved && edge.validationState !== 'validated') items.push({ tone: 'medium', title: '待验证草案', body: '关系配置已保存，但没有可追溯的预览指标。完成预览并重新保存后才能用于新组件。' });
  if (typeof overlap !== 'number' || !Number.isFinite(overlap)) items.push({ tone: 'medium', title: '缺少样本重合率', body: '当前只知道字段映射，尚不能判断样本值是否真的能匹配。' });
  else if (overlap <= 0) items.push({ tone: 'weak', title: '样本未重合', body: '字段名可能相似，但抽样值没有匹配。保存前需要确认字段是否同一口径。' });
  else if (overlap < 0.1) items.push({ tone: 'medium', title: '重合率偏低', body: '字段名或语义可能匹配，但样本支持较弱。适合先做临时分析，不宜直接当核心关系。' });
  if (edge.joinType === 'inner') items.push({ tone: 'medium', title: '内连接会丢弃未匹配行', body: '如果要保留左表完整明细，建议改用左连接。' });
  if (edge.saved && !edge.enabled) items.push({ tone: 'weak', title: '关系已停用', body: '停用关系不会作为默认复用对象，启用后再用于看板建模。' });
  if (!items.length) items.push({ tone: 'strong', title: '未发现明显风险', body: '字段语义、样本重合和保存状态没有出现明显冲突。' });
  return items.slice(0, 3);
}

export function enrichmentSubject(target: string, measures: { field: string; outputField?: string }[] = []) {
  const outputs = measures.map((item) => item.outputField?.trim() || item.field).filter(Boolean);
  return outputs.length ? `${target} ← ${outputs.join('、')}` : `${target} · 仅保存匹配`;
}
