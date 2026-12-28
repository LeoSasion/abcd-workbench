import type { Ledger, Review } from './tradeReviewApi';
import type { Evidence } from './tradeSupportApi';

export const n = (v: number) => v.toLocaleString('zh-CN');
export const pct = (v: number, all: number) => !all ? '—' : v>0 && v/all<0.0001 ? '<0.01%' : (100*v/all).toFixed(2)+'%';
export const money = (fen: number) => (fen/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});

export function LedgerTable({ data, labels, title }: {data: Ledger; labels: Record<string,string>; title:string}) {
  return <>{data.invalid > 0 && <p role="alert">{n(data.invalid)} 行金额无效，金额列仅汇总有效值，不能判定对账完成。</p>}
    <table><thead><tr><th>核对结果</th><th>行数</th><th>行数占比</th><th>{title}（元）</th></tr></thead>
    <tbody>{Object.keys(labels).map(k => {
      const r = data.groups.find(g => g.reason === k);
      return r && <tr key={k}><td>{labels[k]}{r.invalid ? ' · 无效 '+n(r.invalid)+' 行' : ''}</td>
        <td>{n(r.rows)}</td><td>{pct(r.rows,data.rows)}</td><td>{money(r.fen)}</td></tr>;
    })}</tbody></table></>;
}

export function RefundBalance({refunds:r}:{refunds:NonNullable<Review['refunds']>}) {
  const missing=r.groups.find(g=>g.reason==='noParent')?.fen??0;
  return <div>
    全量待核退款 <b>{money(r.unassigned)} 元</b>，其中缺主单 {money(missing)} 元，其他原因 {money(r.unassigned-missing)} 元。详见「退款归因」。
    {r.invalid>0 && <p role="alert">有 {n(r.invalid)} 笔退款金额无效，金额仅汇总有效值。</p>}
  </div>;
}

export function GapCounts({data:d}:{data:Extract<Evidence,{kind:'gaps'}>}) {
  return <>
    <div className="ts-count" role="status"><span>当前筛选待补主单 <b>{n(d.orders)}</b> 张</span>
      <span>涉及退款 <b>{n(d.rows)}</b> 笔</span><span>有效退款 <b>{money(d.fen)}</b> 元</span></div>
    {(d.invalid>0 || d.noLine>0) && <p role="alert">当前筛选中金额无效 {n(d.invalid)} 笔，缺子单号 {n(d.noLine)} 笔，请核对原始售后。</p>}
  </>;
}
