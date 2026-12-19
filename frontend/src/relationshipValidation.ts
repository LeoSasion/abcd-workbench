import type { DataRelationshipPreview, DataRelationshipValidation } from './types';

const RECONCILIATION_TOLERANCE = 0.000001;

export function getRelationshipValidationIssues(metrics: DataRelationshipPreview['metrics']): string[] {
  const issues: string[] = [];
  if (metrics.leftRows <= 0) {
    issues.push('左表暂无可验证记录，不能将关系标记为已验证');
  } else if (metrics.matchedLeftRows <= 0) {
    issues.push('关联字段没有匹配到任何左表记录，请检查字段类型、格式或关联键');
  }
  const passthroughConflicts = metrics.passthroughDuplicateMatchedKeyGroups ?? 0;
  if (passthroughConflicts > 0) {
    issues.push(`“不计算（唯一匹配）”发现 ${passthroughConflicts} 组右表关联键匹配多行，请补充关联键或改用聚合`);
  }
  if (passthroughConflicts === 0 && metrics.rowInflationRate > 1) {
    issues.push(`关联后行数膨胀率为 ${metrics.rowInflationRate}，需要先去重或预聚合`);
  }
  const reconciliationFailures = metrics.refundReconciliation.filter((item) => (
    Math.abs(item.preAggregationDifference) > RECONCILIATION_TOLERANCE
    || Math.abs(item.joinedDifference) > RECONCILIATION_TOLERANCE
  ));
  if (reconciliationFailures.length) {
    issues.push(`指标对账存在差额：${reconciliationFailures.map((item) => item.field).join('、')}`);
  }
  for (const item of metrics.refundReconciliation) {
    if (item.duplicateAttributionGroups) {
      issues.push(`${item.field} 有 ${item.duplicateAttributionGroups} 组键重复归因，多计绝对值合计 ${item.duplicateAttributionTotal}。请补充关联键或先汇总左表。`);
    }
  }
  return issues;
}

export function createRelationshipValidation(preview: DataRelationshipPreview): DataRelationshipValidation {
  const issues = getRelationshipValidationIssues(preview.metrics);
  if (issues.length) return { status: 'draft' };
  return {
    status: 'validated',
    validatedAt: new Date().toISOString(),
    metrics: preview.metrics,
  };
}
