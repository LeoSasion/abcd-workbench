import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { IconAlertCircle, IconInfoCircle, IconTickCircle } from '@douyinfe/semi-icons';

import type { AgentAnalysisDefinition, AgentAnalysisReceipt } from './types';

type AnalysisDefinitionPanelProps = {
  definition?: AgentAnalysisDefinition | null;
  receipt?: AgentAnalysisReceipt | null;
  compact?: boolean;
};

const OPERATOR_LABELS: Record<string, string> = {
  lt: '<', lte: '<=', gt: '>', gte: '>=', equals: '=', 'not-equals': '!=', contains: '包含', in: '属于',
};
const STAGE_LABELS: Record<string, string> = {
  'row-filter': '聚合前行筛选',
  'pre-aggregation-filter': '右表预聚合前',
  'post-aggregation-filter': '聚合后',
  'relationship-filter': '关系限定',
};
const POLICY_LABELS: Record<string, string> = {
  'exclude-condition-miss': '空值不满足条件',
  'safe-divide-null': '零分母返回空值',
  'preserve-source-grain': '保持源表粒度',
  'pre-aggregate-right-before-join': '右表先预聚合再关联',
  'zero-right-measures': '未匹配右表指标按 0',
  'not-applicable': '不适用',
};
const RELATIONSHIP_COMBINATOR_LABELS: Record<string, string> = {
  AND: '全部字段同时满足',
  OR: '任一字段满足',
};
const RELATIONSHIP_JOIN_LABELS: Record<string, string> = {
  left: '左连接',
  inner: '内连接',
  lookup: '查找引用',
};
const RELATIONSHIP_VALIDATION_LABELS: Record<string, string> = {
  validated: '已验证',
  stale: '需重新验证',
  unverified: '待验证',
  failed: '验证失败',
};

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '空';
  return typeof value === 'string' ? value : JSON.stringify(value);
}

function receiptPresentation(receipt?: AgentAnalysisReceipt | null) {
  if (!receipt) return { label: '待执行验证', tone: 'muted' as const, icon: <IconInfoCircle /> };
  if (receipt.status === 'stale') return { label: '口径已变更', tone: 'warning' as const, icon: <IconAlertCircle /> };
  if (receipt.status === 'failed') return { label: '校验失败', tone: 'danger' as const, icon: <IconAlertCircle /> };
  if (receipt.reconciliation?.status === 'passed') return { label: '数值已对账', tone: 'success' as const, icon: <IconTickCircle /> };
  if (receipt.status === 'executed') return { label: '已执行 · 待数值对账', tone: 'warning' as const, icon: <IconInfoCircle /> };
  return { label: '口径已校验', tone: 'success' as const, icon: <IconTickCircle /> };
}

function conditionLabel(condition: AgentAnalysisDefinition['conditions'][number]): string {
  const field = condition.field || [condition.leftField, condition.rightField].filter(Boolean).join(' / ') || '未命名条件';
  const value = condition.displayValue || displayValue(condition.normalizedValue);
  return `${field} ${OPERATOR_LABELS[condition.operator] || condition.operator} ${value}`;
}

export default function AnalysisDefinitionPanel({
  definition,
  receipt,
  compact = false,
}: AnalysisDefinitionPanelProps) {
  if (!definition) return null;
  const presentation = receiptPresentation(receipt);
  const tables = definition.scope?.tables ?? [];
  const confidence = Number(definition.confidence?.score);
  const reconciliation = receipt?.reconciliation;
  return (
    <section className={`analysis-definition-panel ${compact ? 'compact' : ''}`} aria-labelledby={`analysis-definition-${definition.definitionKey}`}>
      <div className="analysis-definition-heading">
        <div>
          <span>系统执行口径</span>
          <strong id={`analysis-definition-${definition.definitionKey}`}>本次分析口径</strong>
        </div>
        <Tag className={`analysis-receipt-tag ${presentation.tone}`} prefixIcon={presentation.icon}>{compact && receipt ? '保存时 · ' : ''}{presentation.label}</Tag>
      </div>
      <div className="analysis-definition-summary">
        <div>
          <span>数据范围</span>
          <strong>{tables.map((table) => table.name || table.tableKey).join(' + ') || '待确认'}</strong>
          <em>{definition.scope?.grain || '待确认粒度'}</em>
        </div>
        <div>
          <span>指标</span>
          <strong>{definition.metrics.length} 项</strong>
          <em>{definition.metrics.map((metric) => `${metric.label} · ${metric.unitLabel || metric.unit}`).join('、') || '尚无可执行指标'}</em>
        </div>
        <div>
          <span>筛选</span>
          <strong>{definition.conditions.length} 条</strong>
          <em>{definition.conditions.length ? definition.conditions.map(conditionLabel).join('；') : '无额外筛选'}</em>
        </div>
        <div>
          <span>置信度</span>
          <strong>{Number.isFinite(confidence) ? `${Math.round(confidence * 100)}%` : '未评分'}</strong>
          <em>{definition.confidence?.level === 'high' ? '高' : definition.confidence?.level === 'medium' ? '中' : '低'}</em>
        </div>
      </div>
      {definition.blockingReasons.length > 0 && (
        <div className="analysis-definition-alert" role="alert">
          <IconAlertCircle />
          <div><strong>当前口径不可执行</strong><span>{definition.blockingReasons.join('；')}</span></div>
        </div>
      )}
      <details className="analysis-definition-details">
        <summary>查看完整口径</summary>
        <div className="analysis-definition-detail-grid">
          <section>
            <h4>指标公式</h4>
            {definition.metrics.map((metric) => (
              <div className="analysis-definition-item" key={`${metric.label}-${metric.normalizedFormula}`}>
                <strong>{metric.label}</strong>
                <span>{metric.readableFormula || metric.normalizedFormula}</span>
                <code>{metric.normalizedFormula || '无公式'}</code>
                <em>{(metric.sourceFields ?? []).map((field) => `${field.tableKey}.${field.field}`).join('、') || '无字段依赖'}</em>
              </div>
            ))}
          </section>
          <section>
            <h4>筛选与阶段</h4>
            {definition.conditions.length ? definition.conditions.map((condition, index) => (
              <div className="analysis-definition-item" key={`${conditionLabel(condition)}-${index}`}>
                <strong>{conditionLabel(condition)}</strong>
                <span>{STAGE_LABELS[condition.stage] || condition.stage}</span>
                <em>输入 {displayValue(condition.inputValue)} · 内部值 {displayValue(condition.normalizedValue)}</em>
              </div>
            )) : <p>无额外筛选条件。</p>}
          </section>
          {definition.relationships.length > 0 && (
            <section className="analysis-definition-wide">
              <h4>关系路径</h4>
              {definition.relationships.map((relationship, index) => {
                const mappings = Array.isArray(relationship.fieldMappings) ? relationship.fieldMappings as Array<Record<string, unknown>> : [];
                return (
                  <div className="analysis-definition-item" key={String(relationship.relationKey || index)}>
                    <strong>{String(relationship.name || relationship.relationKey || '复合关联')} · {RELATIONSHIP_COMBINATOR_LABELS[String(relationship.combinator || 'AND')] || '全部字段同时满足'}</strong>
                    <span>{mappings.map((mapping) => `${mapping.leftField} = ${mapping.rightField}`).join('；')}</span>
                    <em>{RELATIONSHIP_JOIN_LABELS[String(relationship.joinType || 'left')] || '左连接'} · {RELATIONSHIP_VALIDATION_LABELS[String(relationship.validationStatus || 'unverified')] || '待验证'}</em>
                  </div>
                );
              })}
            </section>
          )}
          <section>
            <h4>数据策略</h4>
            <dl>
              {Object.entries(definition.policies).map(([key, value]) => (
                <div key={key}><dt>{key}</dt><dd>{POLICY_LABELS[value] || value}</dd></div>
              ))}
            </dl>
          </section>
          <section>
            <h4>执行回执</h4>
            {receipt ? (
              <dl>
                <div><dt>输入 / 匹配 / 输出</dt><dd>{receipt.rowCounts?.input ?? '-'} / {receipt.rowCounts?.matched ?? '-'} / {receipt.rowCounts?.output ?? '-'}</dd></div>
                <div><dt>对账</dt><dd>{reconciliation?.status === 'passed' ? '通过' : reconciliation?.status === 'failed' ? '失败' : '未执行'}</dd></div>
                <div><dt>差额</dt><dd>{reconciliation?.difference ?? '-'}</dd></div>
                <div><dt>回执键</dt><dd><code>{receipt.receiptKey}</code></dd></div>
              </dl>
            ) : <p>当前只完成口径编译，尚未执行组件写入。</p>}
          </section>
        </div>
        <div className="analysis-definition-digest" title={definition.definitionDigest}>
          口径摘要 <code>{definition.definitionDigest.replace('sha256:', '').slice(0, 16)}</code>
        </div>
      </details>
    </section>
  );
}
