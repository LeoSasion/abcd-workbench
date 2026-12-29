import { Suspense, useState, type LazyExoticComponent } from 'react';
import Button from './Button';
import type { DailyReport } from './DecisionBrief';
import type { Experience } from './ReviewExperience';
import { dimensions } from './reviewHandoff';

type Dialog = LazyExoticComponent<typeof import('./ReviewEvidence').default>;

export type HeldPage = {
  action: 'held'; group: string; page: number; pageSize: number; total: number;
  rows: {
    key: string; label: string; checked: string; outcome: string; issue: string;
    start: string; end: string; startDate: string; endDate: string;
  }[];
};

export type Context = { report: DailyReport; readOnly: boolean; disabled: boolean };

export default function ReviewHeld({ item, report, readOnly, disabled, Evidence }: Context & { item: Experience; Evidence: Dialog }) {
  const [open, setOpen] = useState(false);
  const group = item.heldKey;
  const card = report.decision.cards.find(c => c.key === (item.kind === 'shop' ? 'netSalesQty' : item.kind));
  if (!group || !card) return null;
  const title = [item.task, dimensions[item.objectType], item.days + ' 天', item.unit].join(' · ');
  return <>
    <Button size="small" disabled={disabled} onClick={() => setOpen(true)}>查看受影响结案</Button>
    {open && !disabled && <Suspense fallback={<small role="status">正在打开结案记录…</small>}>
      <Evidence report={report} readOnly={readOnly} card={card} onClose={() => setOpen(false)}
        initial={{ action: 'held', group, page: 1 }}
        basis={{ tables: title, rule: '按结案时保存的判断列示。' }} />
    </Suspense>}
  </>;
}

export function HeldRecords({ data }: { data: HeldPage }) {
  return <>
    <p>本组有 {data.total} 笔结案暂不计入可比经验。下列判断来自结案时的记录。</p>
    {data.rows.map(row => <div className="rf-entry" key={row.key}>
      <div><b>{row.label}</b><small>结案日 {row.checked} · 编号 {row.key.slice(-8)}</small></div>
      <div>原判断 {row.outcome} · {row.issue}
        <small>基准期 {row.start} 至 {row.end}，复核期 {row.startDate} 至 {row.endDate}</small>
      </div>
    </div>)}
  </>;
}
