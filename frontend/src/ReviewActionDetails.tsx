import { useState } from 'react';
import { display } from './apparelResults';
import type { Entry, FollowupRow } from './reviewFollowupApi';

export function EntryFields({ row, entry = {}, disabled, invalid, onChange }: {
  row: FollowupRow; entry?: Entry; disabled: boolean; invalid: boolean; onChange: (value: Entry) => void;
}) {
  return <>
    <div className="apparel-inputs rf-notes">
      <label>行动说明<input type="text" maxLength={240} placeholder="选填，写下具体做法" value={entry.note ?? ''}
        disabled={disabled} onChange={e => onChange({ ...entry, note: e.target.value })} /></label>
      <label>预期目标<input type="text" maxLength={100} placeholder="选填，如日订单恢复到 4 单" value={entry.goal ?? ''}
        disabled={disabled} onChange={e => onChange({ ...entry, goal: e.target.value })} /></label>
      {row.due && !row.lagDays && <label>计划复查日<input type="date" min={row.due} max="9999-12-31"
        value={entry.reviewDate ?? row.due} disabled={disabled} aria-invalid={invalid}
        onChange={e => onChange({ ...entry, reviewDate: e.target.value })} /></label>}
    </div>
    {invalid && <p role="alert">请选择 {row.due} 或以后的复查日。</p>}
    <small>说明与目标对当前沙盒成员可见，请勿填写个人信息或密钥。待办只观察，执行后按执行时基准复查。</small>
  </>;
}

export function ActionNotes({ row }: { row: FollowupRow }) {
  return <>
    {row.note && <small>行动说明　{row.note}</small>}
    {row.goal && <small>预期目标　{row.goal}</small>}
  </>;
}

export function ActionTimeline({ row }: { row: FollowupRow }) {
  const [open, setOpen] = useState(false);
  const points = row.observations;
  const basis = row.execution ?? row;
  if (!points?.length) return null;
  const extent = open ? points.reduce((max, p) => p.comparable ? Math.max(max, Math.abs(Number(p.change))) : max, 0) : 0;
  return <details className="rf-timeline" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>历次复核 · 已记录 {points.length} 期</summary>
    <small>每期与{row.execution ? '执行' : '原'}基准 {display(Number(basis.base))} {basis.unit} 比较，左减右增。已确认的记录不随补录数据改写。</small>
    {open && <div className="apparel-breakdown">
      <table aria-label={row.label + '历次复核'}>
        <thead><tr><th>核对日</th><th>计划复查日</th><th>复查业务期</th><th>复核值（{row.unit}）</th><th>较基准</th><th>当时判断</th></tr></thead>
        <tbody>{points.map((point, index) => {
          const value = point.comparable && point.current != null ? Number(point.current) : null;
          const delta = point.comparable && point.change != null ? Number(point.change) : null;
          return <tr key={point.checked}>
            <th scope="row">{point.checked}</th>
            <td>{index ? points[index - 1].nextReview : basis.reviewDate ?? basis.due}</td>
            <td>{point.startDate === point.endDate ? point.endDate : point.startDate + ' 至 ' + point.endDate}</td>
            <td>{display(value)}</td>
            <td>{delta != null && extent > 0 && <svg aria-hidden="true" width="84" height="12" viewBox="0 0 84 12">
              <line x1="42" x2="42" y1="0" y2="12" stroke="var(--bi-muted)" />
              <line x1="42" x2={42 + 40 * delta / extent} y1="6" y2="6" stroke="var(--bi-accent)" strokeWidth="5" />
            </svg>} {delta != null && delta > 0 ? '+' : ''}{display(delta)}</td>
            <td><span data-state={point.outcome}>{point.outcome}</span>
              {point.currentObjectName && <small>{point.currentObjectName}</small>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>}
  </details>;
}
