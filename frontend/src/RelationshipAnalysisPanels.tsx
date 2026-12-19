import Button from './Button';
import { RelationshipEffectButton } from './RelationshipEffectButton';
import { IconHistogram, IconPlus } from '@douyinfe/semi-icons';

import { formatCompactNumber } from './dashboardModel';
import type { DataRelationshipPreview, DataRelationshipQueryResult, RelationshipAggregation } from './types';

type RelationshipSide = 'left' | 'right';

export function RelationshipAnalysisPanel({
  leftTableName,
  rightTableName,
  dimensionSide,
  dimensionField,
  dimensionColumns,
  measureSide,
  measureField,
  measureColumns,
  aggregation,
  loading,
  result,
  ready,
  onDimensionSideChange,
  onDimensionFieldChange,
  onMeasureSideChange,
  onMeasureFieldChange,
  onAggregationChange,
  onRun,
  onAddToDashboard,
  readOnly = false,
}: {
  leftTableName: string;
  rightTableName: string;
  dimensionSide: RelationshipSide;
  dimensionField: string;
  dimensionColumns: string[];
  measureSide: RelationshipSide;
  measureField: string;
  measureColumns: string[];
  aggregation: RelationshipAggregation;
  loading: boolean;
  result: DataRelationshipQueryResult | null;
  ready: boolean;
  onDimensionSideChange: (side: RelationshipSide) => void;
  onDimensionFieldChange: (field: string) => void;
  onMeasureSideChange: (side: RelationshipSide) => void;
  onMeasureFieldChange: (field: string) => void;
  onAggregationChange: (aggregation: RelationshipAggregation) => void;
  onRun: () => void;
  onAddToDashboard: () => void;
  readOnly?: boolean;
}) {
  return (
    <div className="relationship-analysis">
      <div className="relationship-preview-head">
        <strong>关系试算</strong>
        <span>{ready ? '字段随当前两侧数据源联动' : '完成关系预览验证后开放'}</span>
      </div>
      <div className="relationship-analysis-grid">
        <label className="field-block">
          <span>维度来源</span>
          <select value={dimensionSide} disabled={!ready} onChange={(event) => onDimensionSideChange(event.target.value as RelationshipSide)}>
            <option value="left">左表：{leftTableName}</option>
            <option value="right">右表：{rightTableName}</option>
          </select>
        </label>
        <label className="field-block">
          <span>维度字段</span>
          <select value={dimensionField} disabled={!ready} onChange={(event) => onDimensionFieldChange(event.target.value)}>
            {dimensionColumns.map((column) => <option key={column} value={column}>{column}</option>)}
          </select>
        </label>
        <label className="field-block">
          <span>聚合方式</span>
          <select value={aggregation} disabled={!ready} onChange={(event) => onAggregationChange(event.target.value as RelationshipAggregation)}>
            <option value="sum">求和</option>
            <option value="avg">平均值</option>
            <option value="count">记录计数</option>
            <option value="count-distinct">去重计数</option>
            <option value="max">最大值</option>
            <option value="min">最小值</option>
          </select>
        </label>
        <label className="field-block">
          <span>指标来源</span>
          <select value={measureSide} disabled={!ready || aggregation === 'count'} onChange={(event) => onMeasureSideChange(event.target.value as RelationshipSide)}>
            <option value="left">左表：{leftTableName}</option>
            <option value="right">右表：{rightTableName}</option>
          </select>
        </label>
        <label className="field-block">
          <span>指标字段</span>
          <select value={measureField} disabled={!ready || aggregation === 'count'} onChange={(event) => onMeasureFieldChange(event.target.value)}>
            {measureColumns.map((column) => <option key={column} value={column}>{column}</option>)}
          </select>
        </label>
        <div className="field-block relationship-run-block">
          <span>执行</span>
          <Button icon={<IconHistogram aria-hidden="true" />} loading={loading} disabled={!ready} title={!ready ? '请先预览并通过关系验证' : undefined} onClick={onRun}>运行试算</Button>
        </div>
      </div>
      {result && (
        <div className="relationship-result">
          <div className="relationship-duplicate-note">
            {result.groups.map((item) => item.outputName).join('、') || '全表'} / {result.metricName}
          </div>
          {!readOnly && <Button icon={<IconPlus aria-hidden="true" />} size="small" onClick={onAddToDashboard}>加入仪表盘</Button>}
          <div className="relationship-preview-table">
            <table>
              <thead>
                <tr>{result.columns.map((column) => <th key={column}>{column}</th>)}</tr>
              </thead>
              <tbody>
                {result.rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {result.columns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function RelationshipPreviewPanel({
  preview,
  leftTableName,
  rightTableName,
  validationIssues,
}: {
  preview: DataRelationshipPreview | null;
  leftTableName: string;
  rightTableName: string;
  validationIssues: string[];
}) {
  if (!preview) return null;
  return (
    <div className="relationship-preview">
      <div className="relationship-preview-head">
        <strong>关联预览</strong>
        <RelationshipEffectButton relation={preview} target={leftTableName} source={rightTableName} />
        <span>{leftTableName}{' -> '}{rightTableName}</span>
      </div>
      <div className="relationship-metrics">
        <article><span>左表行数</span><strong>{formatCompactNumber(preview.metrics.leftRows)}</strong></article>
        <article><span>匹配左表行</span><strong>{formatCompactNumber(preview.metrics.matchedLeftRows)}</strong></article>
        <article><span>未匹配左表行</span><strong>{formatCompactNumber(preview.metrics.unmatchedLeftRows)}</strong></article>
        <article><span>复合键匹配率</span><strong>{(preview.metrics.matchRate * 100).toFixed(1)}%</strong></article>
        <article><span>关联后总行</span><strong>{formatCompactNumber(preview.metrics.joinedRows)}</strong></article>
        <article><span>行数膨胀率</span><strong>{preview.metrics.rowInflationRate.toFixed(3)}</strong></article>
        <article><span>右表限定后</span><strong>{formatCompactNumber(preview.metrics.scopedRightRows)}</strong></article>
        <article><span>右表预聚合后</span><strong>{formatCompactNumber(preview.metrics.preAggregatedRightRows)}</strong></article>
        {(preview.metrics.passthroughMeasureCount ?? 0) > 0 && (
          <article>
            <span>原值唯一匹配</span>
            <strong>{(preview.metrics.passthroughDuplicateMatchedKeyGroups ?? 0) > 0 ? `${preview.metrics.passthroughDuplicateMatchedKeyGroups} 组冲突` : '通过'}</strong>
          </article>
        )}
      </div>
      <div className="relationship-duplicate-note">
        空键：左表 {preview.metrics.leftEmptyKeyRows} 行 / 右表 {preview.metrics.rightEmptyKeyRows} 行；复合键重复：左表 {preview.metrics.leftDuplicateKeyGroups} 组 / 右表 {preview.metrics.rightDuplicateKeyGroups} 组
      </div>
      {validationIssues.length > 0 && (
        <div className="relationship-validation-blocker" role="alert">
          <strong>预览完成，但未通过复用验证</strong>
          {validationIssues.map((issue) => <span key={issue}>{issue}</span>)}
          <em>当前只能保存为草案，修正后重新预览才能生成新跨表组件。</em>
        </div>
      )}
      {preview.metrics.refundReconciliation.length > 0 && (
        <div className="relationship-reconciliation-list">
          <strong>关联指标对账</strong>
          {preview.metrics.refundReconciliation.map((item) => (
            <article key={item.field + item.aggregation} className={!item.duplicateAttributionGroups && Math.abs(item.preAggregationDifference) <= 0.000001 && Math.abs(item.joinedDifference) <= 0.000001 ? 'balanced' : 'warning'}>
              <span>{item.field} · {item.aggregation === 'count' ? '计数' : '求和'}</span>
              {([
                ['筛选后来源', item.sourceTotal], ['有效键', item.matchableSourceTotal], ['预聚合', item.preAggregatedTotal],
                ['可归因', item.matchedRightTotal], ['关联结果', item.joinedTotal], ['空键排除', item.excludedEmptyKeyTotal], ['未归因', item.unmatchedRightTotal],
              ] as const).map(([label, value]) => <em key={label}>{label} {value.toFixed(2)}</em>)}
              <strong>安全差额 {item.preAggregationDifference.toFixed(2)} / {item.joinedDifference.toFixed(2)}</strong>
            </article>
          ))}
        </div>
      )}
      <div className="relationship-preview-table">
        <table>
          <thead>
            <tr>{preview.columns.map((column) => <th key={column}>{column}</th>)}</tr>
          </thead>
          <tbody>
            {preview.rows.slice(0, 20).map((row, rowIndex) => (
              <tr key={rowIndex}>
                {preview.columns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
