import { useEffect, useMemo, useState } from 'react';
import Button from './Button';
import type { DashboardDataPayload } from './types';
import { fetchReviewPlan } from './apparelApi';
import type { DailyReport } from './DecisionBrief';
import { reviewPriorities } from './reviewPriorities';
import { followupCounts } from './reviewActions';
import { sourceChecks, type SourceCheck } from './reviewReadiness';
import { useShanghaiDay } from './useRollingFilters';
import { display } from './apparelResults';
import './styles-daily-workbench.css';

type Controls = { onSource: (table: string) => void; onJobs: (table: string, job: string) => void; onImport?: () => void };
export type ReviewFocus = { target: 'priority' | 'tasks'; revision?: string };
const order = ['异常', '缺失', '过期', '待确认', '业务待核', '已更新'];

export function SourceReadiness({ checks, result, busy, error, onSource, onJobs, onImport, compact }: Controls & {
  checks: SourceCheck[]; result?: boolean; busy?: boolean; error?: string; compact?: boolean;
}) {
  const [limit, show] = useState(10);
  const rows = [...checks].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));
  const written = result && checks.length > 0 && checks.every(row => row.receipt);
  const counts = order.map(label => [label, checks.filter(item => item.status === label).length] as const);
  return <details className="daily-sources" open={!!error || (!!result && !compact && rows.some(row => row.jobs?.length))}>
    <summary>{result ? '本次复盘来源' : '数据就绪检查'} · {checks.length} 张表
      {written && <span data-state="已更新">已写入 {checks.length}</span>}
      {counts.filter(([label, n]) => n && (!written || label !== '已更新')).map(([label, n]) => <span key={label} data-state={label}>{label} {n}</span>)}
    </summary>
    {error && <p role="alert">复盘未完成。{error}</p>}
    <p>{result ? '按本次计算和导入回执核对。' : '按已加载的表和近期导入回执核对，生成复盘后再看业务日期。'}
      导入成功不能证明两期完整。{!onImport && '更新文件请联系编辑者。'}</p>
    <ul>{rows.slice(0, limit).map(({ name, table, status, note, count, jobs, receipt }, index) =>
      <li key={index}>
        <div><b>{name}</b>
          <small>{count != null && count.toLocaleString() + ' 行'}{receipt && '　导入 ' + receipt}</small>
        </div>
        <div><span data-state={status}>{status}</span>{note}</div>
        {table && jobs?.length ? <div>{jobs.map((key, i) => <Button key={key} disabled={busy} size="small"
          aria-label={'核对导入任务 · ' + name + ' · ' + key} onClick={() => onJobs(table, key)}>
          核对导入任务{jobs.length > 1 && ' ' + (i + 1)}</Button>)}</div>
          : table ? <Button disabled={busy} size="small" aria-label={'核对数据源 · ' + name} onClick={() => onSource(table)}>核对数据源</Button>
          : status === '缺失' && onImport && <Button disabled={busy} size="small" aria-label={'补充文件 · ' + name} onClick={onImport}>补充文件</Button>}
      </li>)}</ul>
    {limit < rows.length && <Button size="small" onClick={() => show(n => n + 20)}>显示更多来源</Button>}
    {onImport && !compact && (result || error) && <Button disabled={busy} size="small" onClick={onImport}>更新来源文件</Button>}
  </details>;
}

// This projection belongs to the rendered workflow only. It contains no
// follow-up tickets, raw rows, exported method file or model of a past request.
export function workbenchSnapshot(report: DailyReport, checks: SourceCheck[], revision: string | undefined,
  day: number, dataRevision: string, followup: DailyReport['followup']) {
  const ordered = reviewPriorities(report);
  const { key, note } = ordered[0];
  const period = ({ start, end }: DailyReport['analysisWindow']) => start === end ? end : start + ' 至 ' + end;
  return {
    dataRevision, checks, day, revision,
    period: period(report.analysisWindow), prior: period(report.previous.analysisWindow),
    top: { key, note },
    figures: ordered.map(({ key, label, unit, previous, value, comparable, delta }) =>
      ({ key, label, unit, previous, value, delta: comparable ? delta : null })),
    tasks: revision && followup?.saved ? followupCounts(followup) : undefined,
  };
}
export type ReviewSnapshot = ReturnType<typeof workbenchSnapshot>;

export function taskSummary(counts: ReviewSnapshot['tasks']) {
  return counts ? '待处理 ' + counts.pending + ' · 今日可复查 ' + counts.review + ' · 未到期 ' + counts.waiting
    + ' · 已逾期 ' + counts.overdue + ' · 暂停比较 ' + counts.paused : '请重新计算后核对待办';
}

export function DailyWorkbench({ payload, snapshot, dataRevision, onReview, ...controls }: Controls & {
  payload: DashboardDataPayload; snapshot?: ReviewSnapshot; dataRevision: string;
  onReview: (focus?: ReviewFocus) => void;
}) {
  const checks = useMemo(() => sourceChecks(payload), [payload]);
  const today = useShanghaiDay(!!snapshot);
  const [outdated, mark] = useState<ReviewSnapshot>();
  const revision = snapshot?.revision;
  const current = snapshot && snapshot.day === today && snapshot !== outdated && snapshot.dataRevision === dataRevision
    ? snapshot : undefined;
  const { userWorkspaceKey: user, key: sandbox } = payload.workspace ?? {};
  // A different tab can replace the shared plan. Only revalidate the metadata
  // on return, never scan business tables or trigger a new calculation here.
  useEffect(() => {
    if (!user || !sandbox || !revision || !current) return;
    let controller: AbortController | undefined;
    function verify() {
      if (document.hidden) return;
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      fetchReviewPlan({ headers, signal }).then(next => {
        if (!signal.aborted && (!next.plan || next.invalidReason || next.revision !== revision)) mark(current);
      }).catch(() => { if (!signal.aborted) mark(current); });
    }
    const headers = { 'X-BI-User-Workspace-Key': user, 'X-BI-Workspace-Key': sandbox };
    window.addEventListener('focus', verify);
    return () => { window.removeEventListener('focus', verify); controller?.abort(); };
  }, [user, sandbox, revision, current]);
  if (!checks.length) return <section className="daily-workbench" aria-label="首次经营复盘">
    <div className="daily-steps">
      <div><b>1　准备业务表</b><p>从一张订单表开始。保留店铺编号或店铺标记、子订单编号和订单提交时间，覆盖昨天和前天。</p></div>
      <div><b>2　核对订单变化</b><p>打开日常复盘，确认订单表和日期后生成复盘。缺少记录时先检查导出范围。</p></div>
      <div><b>3　跟进具体商品</b><p>补齐平台订单、售后和资金三表，确认保存方案后可从变化线索登记行动。</p></div>
    </div>
    {controls.onImport ? <Button theme="solid" onClick={controls.onImport}>导入首份业务表</Button>
      : <small>请联系编辑者导入业务表，随后可在这里查看复盘。</small>}
  </section>;
  const top = current?.top;
  return <section className="daily-workbench" aria-label="每日经营工作台">
    <div className="daily-head">
      <b>{current ? (current.revision ? '已保存方案' : '临时复盘') + ' · 本页上次计算 ' + current.period + '　对比 ' + current.prior :
        snapshot ? '上次复盘 ' + snapshot.period + '，数据、日期或方案需重新核对' : '每日经营工作台'}</b>
      <div>
        {controls.onImport && <Button size="small" onClick={controls.onImport}>更新业务文件</Button>}
        {!current?.revision && <Button size="small" onClick={() => onReview({ target: 'tasks' })}>重新计算并查看待办</Button>}
        <Button size="small" onClick={() => onReview()}>{snapshot ? '重新核对复盘' : '核对来源和日期'}</Button>
      </div>
    </div>
    {current && top ? <div className="daily-steps">
      <table aria-label="本页上次经营变化">
        <thead><tr><th>经营指标</th><th>前期</th><th>本期</th><th>变化</th></tr></thead>
        <tbody>{current.figures.map(row => <tr key={row.key}>
          <th scope="row">{row.label} <small>{row.unit || '原表单位'}</small></th>
          <td>{display(row.previous)}</td><td><b>{display(row.value)}</b></td>
          <td>{row.delta == null ? '待核对' : row.delta === 0 ? '持平' :
            (row.delta > 0 ? '+' : '') + display(row.delta)}</td>
        </tr>)}</tbody>
      </table>
      <div><b>优先核对</b><p>{top.note}</p>
        {revision && <Button size="small" onClick={() => onReview({ target: 'priority', revision })}>
          核对首要线索</Button>}</div>
      <div><b>今日待办</b>{revision ? <>
        <p>{taskSummary(current.tasks)}</p>
        <Button size="small" onClick={() => onReview({ target: 'tasks', revision })}>打开待办中心</Button>
      </> : <p>请用已保存的三表或七表方案复核行动。</p>}</div>
    </div> : <p>日常复盘可按已保存方案重算变化、异常和待办。首次使用时先核对来源与日期，单张订单或售后表也能试算。</p>}
    <SourceReadiness checks={current?.checks ?? checks} result={!!current} compact {...controls} />
  </section>;
}
