import type { ReviewReport } from '../apparelApi';
import { reviewGap } from '../apparelResults';

export function SalesBridge({ report }: { report: ReviewReport }) {
  const a = report.previous.metrics;
  const b = report.metrics;
  const gap = reviewGap(report.review);
  if (gap) return <p>{gap}，暂不分解净销售额变化。</p>;
  if (!report.review.hasActivity || !report.review.previousHasActivity || a.netSalesAmount == null || b.netSalesAmount == null
    || a.grossSalesAmount == null || b.grossSalesAmount == null || a.refundAmount == null || b.refundAmount == null) {
    return <p>两期销售或退款数据不完整，暂不分解净销售额变化。</p>;
  }
  const start = a.netSalesAmount;
  const end = b.netSalesAmount;
  const sales = b.grossSalesAmount - a.grossSalesAmount;
  const middle = start + sales;
  if (Math.abs(middle + a.refundAmount - b.refundAmount - end) > 0.02) return <p>两期净额变化与销售、退款变化不一致，请核对指标口径。</p>;
  const high = Math.max(0, start, middle, end);
  const low = Math.min(0, start, middle, end);
  const y = (n: number) => 130 - (n - low) * 98 / (high - low || 1);
  const amounts = [start, sales, end - middle, end];
  const bases = [0, start, middle, 0];
  const labels = ['前期净销售额', '销售变化', '退款影响', '本期净销售额'];
  const { currency = '原币' } = report.definition.units;
  return <section className="su-bridge"><strong>净销售额变化 · {currency}</strong>
    <svg role="img" aria-label={'净销售额变化分解 · ' + currency} viewBox="0 0 720 170">
      <path d={'M0 ' + y(0) + 'h720'} stroke="currentColor" opacity=".25" />
      {amounts.map((value, i) => {
        const change = i === 1 || i === 2;
        const top = Math.min(y(bases[i]), y(bases[i] + value));
        const x = 90 + 180 * i;
        return <g key={i} transform={'translate(' + x + ' 0)'}>
          {i < 3 && <path d={'M52 ' + y(bases[i] + value) + 'h76'} stroke="currentColor" strokeDasharray="4 3" opacity=".5" />}
          <rect x="-52" y={top} width="104" height={Math.abs(y(bases[i]) - y(bases[i] + value))} rx="4"
            fill={change ? value < 0 ? 'var(--su-gold)' : 'var(--su-accent)' : 'var(--su-ink)'} />
          <text textAnchor="middle" y={top - 8}>{value.toLocaleString('zh-CN', { maximumFractionDigits: 2, signDisplay: change ? 'exceptZero' : 'auto' })}</text>
          <text textAnchor="middle" y="157">{labels[i]}</text>
        </g>;
      })}
    </svg>
  </section>;
}
