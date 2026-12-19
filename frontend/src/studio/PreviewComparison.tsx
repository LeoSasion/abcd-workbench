import { useState } from 'react';
import Button from '../Button';
import type { DataRelationshipPreview } from '../types';

export function PreviewComparison({ preview }: { preview?: DataRelationshipPreview | null }) {
  const [baseline, setBaseline] = useState<DataRelationshipPreview>();
  if (!baseline && !preview) return null;
  function result(item: DataRelationshipPreview, title: string) {
    const m = item.metrics;
    return <div><strong>{title} · {item.fieldMappings.map(pair => pair.leftField + ' = ' + pair.rightField).join(' 且 ')}</strong>
      <span>命中 {m.matchedLeftRows.toLocaleString()} / {m.leftRows.toLocaleString()} 行</span>
      <span>未匹配 {m.unmatchedLeftRows.toLocaleString()} 行</span>
      <span>关联后 {m.joinedRows.toLocaleString()} 行 · {m.rowInflationRate.toFixed(3)}×</span>
    </div>;
  }
  return <section className="su-compare" aria-label="两次预览对比">
    {baseline && result(baseline, '基准')}
    {preview && result(preview, '当前')}
    <footer className="su-actions">
      {!baseline && <span>固定本次结果，调整条件并重新预览即可比较。</span>}
      {baseline && !preview && <span>基准已保留，请重新预览当前条件。</span>}
      {baseline && preview && <strong>较基准 · 未匹配 {(preview.metrics.unmatchedLeftRows - baseline.metrics.unmatchedLeftRows).toLocaleString('zh-CN', { signDisplay: 'exceptZero' })} 行，关联后 {(preview.metrics.joinedRows - baseline.metrics.joinedRows).toLocaleString('zh-CN', { signDisplay: 'exceptZero' })} 行</strong>}
      {baseline && <Button size="small" onClick={() => setBaseline(undefined)}>清除基准</Button>}
      {preview && <Button size="small" onClick={() => setBaseline(preview)}>{baseline ? '更新基准' : '固定为基准'}</Button>}
    </footer>
  </section>;
}
