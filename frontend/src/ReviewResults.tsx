import { lazy, Suspense, useMemo, useState } from 'react';
import { useStudio } from './InterfaceMode';
import Button from './Button';
import { SalesBridge } from './studio/SalesBridge';
import { ApparelResults } from './ApparelReport';
import { ReviewTrackingPanel } from './ReviewTrackingPanel';
import { reviewCsv, reviewFigures } from './apparelReview';
import { downloadCsv } from './fileDownload';
import type { ReportSource } from './apparelResults';
import type { ReviewReport } from './apparelApi';

const ShopReviewDialog = lazy(() => import('./ShopReviewDialog'));

export default function ReviewResults({ report, sources }: { report: ReviewReport; sources: ReportSource[] }) {
  const studio = useStudio();
  const { notes, rows, diagnostics, summary, current, compare, prior, tracking } = useMemo(() => reviewFigures(report), [report]);
  const [shops, setShops] = useState(false);
  const [copy, setCopy] = useState<'ok' | 'manual'>();
  const [detail, setDetail] = useState<'current' | 'prior'>();
  async function copySummary() {
    try { await navigator.clipboard.writeText(summary); setCopy('ok'); }
    catch { setCopy('manual'); }
  }
  function download() {
    const csv = reviewCsv(report, sources);
    downloadCsv(csv.filename, csv.columns, csv.rows);
  }
  return <>
    <section className="apparel-dates" aria-label="复盘摘要">
      <div className="apparel-heading">
        <strong>{current}　<small>对比 {compare}</small></strong>
        <small>上海时间 · 昨天及以前的最新快照 {report.review.latestSnapshot ?? '暂无'}</small>
      </div>
      {notes.map((text, i) => <p key={i}>{text}</p>)}
      <div className="apparel-heading">
        <div className="review-actions">
          <Button size="small" onClick={() => void copySummary()}>复制摘要</Button>
          <Button size="small" onClick={() => setShops(true)}>核对全部店铺</Button>
          <Button size="small" onClick={download}>导出复盘 CSV</Button>
          {copy === 'ok' && <small role="status">摘要已复制</small>}
        </div>
        <small>任务 {report.operation.operationKey}</small>
      </div>
      {copy === 'manual' && <label>无法访问剪贴板，请手动复制
        <textarea readOnly rows={5} value={summary} onFocus={e => e.target.select()} /></label>}
    </section>
    {shops && <Suspense fallback={<span role="status">正在打开店铺明细…</span>}>
      <ShopReviewDialog report={report} current={current} compare={compare} onClose={() => setShops(false)} />
    </Suspense>}
    {diagnostics.length > 0 && <details className="apparel-alert">
      <summary>展开核对数据提示 · 本期 {report.diagnostics.length} 项，前期 {prior.diagnostics.length} 项</summary>
      {diagnostics.map((d, i) => <p key={i}>{d}</p>)}
    </details>}
    {studio && <SalesBridge report={report} />}
    <ReviewTrackingPanel data={tracking} />
    {!tracking && <small>可在「调整方案」中设置销售目标和降幅预警。</small>}
    <div className="apparel-breakdown review-compare">
      <table aria-label="两期经营指标"><thead><tr><th>指标</th><th>本期</th><th>前期</th><th>变化</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.label}>
          <th scope="row">{row.label} <small>{row.units}</small></th><td><strong>{row.current}</strong></td>
          <td>{row.previous}</td><td>{row.delta}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <div className="apparel-heading">
      <div className="review-actions">{(['current', 'prior'] as const).map(key =>
        <Button key={key} size="small" aria-pressed={detail === key}
          onClick={() => setDetail(detail === key ? undefined : key)}>{detail === key ? '收起' : '查看'}{key === 'current' ? '本期' : '前期'}明细</Button>)}</div>
      <small>变化为本期减前期。任一期缺少依据时标为不可比。</small>
    </div>
    {detail && <ApparelResults key={detail} report={detail === 'current' ? report : prior} sources={sources} />}
  </>;
}
