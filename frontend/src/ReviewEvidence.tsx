import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { HeldRecords } from './ReviewHeld';
import { OperationFeedback } from './OperationFeedback';
import { display } from './apparelResults';
import type { DailyReport, DecisionCard } from './DecisionBrief';
import {
  fetchReviewEvidence, type Target, type Result, type Split, type RecordsPage, type Trend,
} from './reviewEvidenceApi';
import { useOperationRequest } from './useOperationRequest';
import { isCurrentWorkspaceRequestScope } from './workspaceClient';
import './styles-review-evidence.css';

const signed = (value: number | null) => (value != null && value > 0 ? '+' : '') + display(value);
type Open = (target: Target) => void;
type SplitTarget = Extract<Target, { action: 'split' }>;

function ByObject({ data, path, open }: { data: Split; path: SplitTarget['path']; open: Open }) {
  if (!data.total) return <p>两期均无匹配记录，请核对日期和来源。</p>;
  return <>
    {path.length === 1 && <small>仅核对单店商品。商品跟进汇总全部店铺，暂不支持店铺与商品组合跟进。</small>}
    {path.length === 2 && <small>仅核对当前店铺和商品。主播跟进按同店达人 ID 汇总全部商品。</small>}
    <p>本期 {display(data.current)}　前期 {display(data.prior)}　共 {data.total} 项，{data.eligible} 项可比。
      {data.gap == null ? '当前范围暂不判断变化。'
        : !data.eligible ? '待核差额 ' + signed(data.gap) + '，暂不分解变化。'
        : '可比项合计变化 ' + signed(data.movement ?? 0) + '，待核差额 ' + signed(data.gap) + '。'}</p>
    <small>按可比性、不利方向、变化绝对值和相对幅度排序。汇总包含所有页，单期记录不能证明新增或流失。</small>
    <div className="apparel-breakdown"><table aria-label={data.dimension + '交叉核对'}>
      <thead><tr><th>{data.dimension}</th><th>本期</th><th>前期</th><th>变化</th><th>核对</th></tr></thead>
      <tbody>{data.rows.map(row => {
        const trail = [...path, { name: row.name, key: row.key }];
        return <tr key={row.key}>
          <th scope="row">{row.name}</th><td>{display(row.current)}</td><td>{display(row.prior)}</td>
          <td>{row.reason || signed(row.delta)}</td>
          <td>{data.next && <Button size="small" onClick={() => open({ action: 'split', path: trail, page: 1 })}>
            {'看' + data.next}</Button>}
            <Button size="small" onClick={() => open({ action: 'records', path: trail, page: 1,
              period: row.current == null && row.prior != null ? 'previous' : 'current' })}>核对原单</Button></td>
        </tr>;
      })}</tbody>
    </table></div>
    {data.dimension === '主播' && <small>主播按同店达人 ID 区分。未能识别身份或匹配原单的记录保留在未归属行。</small>}
  </>;
}

function Documents({ data, hosts }: { data: RecordsPage; hosts: boolean }) {
  return <>
    <p>{data.start === data.end ? data.start : data.start + ' 至 ' + data.end}　共 {data.total} 行，
      排除 {data.total - data.included} 行，全部页合计 <strong>{display(data.value)}</strong></p>
    {!data.total ? <p>该范围未见记录。缺数不按零处理。</p> : <div className="apparel-breakdown">
      <table aria-label="业务记录"><thead><tr><th>日期 / 店铺</th><th>单号与明细</th>
        <th>商品{hosts ? ' / 主播' : ''}</th><th>计入值</th><th>核对说明</th></tr></thead>
        <tbody>{data.rows.map((r, i) => {
          const order = r.role === 'orders', refund = r.role === 'sales';
          const label = order ? '主单' : refund ? '售后单' : r.role === 'salesOutboundItem' ? '出库单' : '退货单';
          const reason = r.exclusion ? '已排除 · ' + r.exclusion : r.pending ? '状态待核，不计成功退款'
            : r.unmatched ? '原单待核' : r.linked ? '已匹配同店原单' : null;
          return <tr key={i}>
            <th scope="row">{r.day}<small>{r.shop ?? '缺店铺'}</small></th>
            <td>{label} {r.document ?? '—'}<small>{order ? '子单' : refund ? '商品单' : '明细'} {r.detail ?? '—'}</small>
              {r.original && <small>{refund ? '原主单' : '外部订单行'} {r.original}</small>}</td>
            <td>{r.product ?? '未归属'}{hosts && <small>{r.host ?? '主播未归属'}</small>}</td>
            <td>{display(r.amount)}</td><td>{r.status || (order ? '按提交日' : '—')}{reason && <small>{reason}</small>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>}
    <small>仅列核对所需字段。无有效业务日期的记录不计入两期。</small>
  </>;
}

function TrendPlot({ data }: { data: Trend }) {
  const values = data.points.map(p => p.current ?? 0);
  const lo = Math.min(0, ...values), hi = Math.max(0, ...values);
  if (hi === lo) return null;
  const y = (n: number) => 4 + (hi - n) * 82 / (hi - lo);
  const w = 600 / data.days;
  return <figure>
    <figcaption><span>本期每日观察值 · 纵轴 {display(lo)} 至 {display(hi)}</span><small>空白为缺数，圆点为零</small></figcaption>
    <svg viewBox="0 0 600 90" role="img" aria-label="本期每日观察值，数字见下表" preserveAspectRatio="none">
      <line x1="0" x2="600" y1={y(0)} y2={y(0)} stroke="var(--bi-border)" />
      {data.points.map(({ day, current }, i) => current === 0
        ? <circle key={day} cx={(i + 0.5) * w} cy={y(0)} r="3" fill="var(--bi-accent)"><title>{day}　0</title></circle>
        : current != null &&
        <rect key={day} x={(i + 0.2) * w} width={0.6 * w} y={Math.min(y(0), y(current))}
          height={Math.max(1.5, Math.abs(y(current) - y(0)))} fill="var(--bi-accent)">
          <title>{day}　{display(current)}</title>
        </rect>)}
    </svg>
    <small><span>{data.points[0].day}</span><span>{data.points[data.days - 1].day}</span></small>
  </figure>;
}

function ByDate({ data, open }: { data: Trend; open: Open }) {
  function amount(day: string, value: number | null, covered: number) {
    return !covered ? '—' : <Button size="small" aria-label={'核对 ' + day + ' 原单'}
      onClick={() => open({ action: 'records', period: 'day', day, path: [], page: 1 })}>
      {value == null ? '待核' : display(value)}</Button>;
  }
  return <>
    <p>本期 {display(data.current)}（{data.currentDays}/{data.days} 天）　前期 {display(data.prior)}（{data.priorDays}/{data.days} 天）
      　<strong>{data.reason ? '暂不比较 · ' + data.reason : '变化 ' + signed(data.delta)}</strong></p>
    <small>截至复盘期末，对比此前等长期间。全期和逐日分别核对日期、店铺与记录状态。点击数值查看单据。</small>
    <TrendPlot data={data} />
    <div className="apparel-breakdown"><table aria-label="逐日趋势核对">
      <thead><tr><th>本期日期</th><th>本期</th><th>前期日期</th><th>前期</th><th>变化</th></tr></thead>
      <tbody>{[...data.points].reverse().map(p => <tr key={p.day}>
        <th scope="row">{p.day}</th><td>{amount(p.day, p.current, p.currentDays)}</td>
        <td>{p.priorDay}</td><td>{amount(p.priorDay, p.prior, p.priorDays)}</td>
        <td>{p.reason || signed(p.delta)}</td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

type Props = {
  report: DailyReport; card: DecisionCard; basis: { tables: string; rule: string };
  initial: Target; readOnly: boolean; onClose: () => void;
};

export default function ReviewEvidence({ report, card, initial, basis, readOnly, onClose }: Props) {
  const [history, setHistory] = useState([initial]);
  const [loaded, setLoaded] = useState<{ target: Target; result: Result }>();
  const request = useOperationRequest('apparel-metrics', { localCancelOnly: readOnly });
  const target = history[history.length - 1];
  const current = isCurrentWorkspaceRequestScope(report.operation);
  const data = current && loaded?.target === target ? loaded.result : undefined;
  const busy = request.active;
  const open = (next: Target) => setHistory([...history, next]);
  const replace = (next: Target) => setHistory([...history.slice(0, -1), next]);
  const title = { held: '受影响结案', trend: '多周期趋势', split: '逐级核对', records: '原单核对' }[target.action];
  const path = 'path' in target && target.path.flatMap(x => x ? [x.name] : []).join(' › ');
  const window = report.analysisWindow, prior = report.previous.analysisWindow;

  useEffect(() => {
    if (!current) return;
    setLoaded(undefined);
    const { userWorkspaceKey, workspaceKey } = report.operation;
    const requestScope = { userWorkspaceKey, workspaceKey };
    const lease = request.begin(requestScope);
    fetchReviewEvidence(report, card.key, target, {
      requestScope, signal: lease.controller.signal, operationKey: lease.operationKey,
    }).then(result => {
      if (request.canPublish(lease) && request.complete(lease, result.operation)) setLoaded({ target, result });
    }).catch(error => {
      if (request.canPublish(lease)) request.fail(lease, error, '无法核对复盘依据');
    });
    return () => lease.controller.abort();
  }, [current, target, report.operation.operationKey, card.key]);

  return <AppDialogFrame title={card.label + ' · ' + title} ariaLabel="复盘依据" onClose={onClose}
    eyebrow={'复盘期末 ' + report.review.asOf + ' · 上海时间 · ' + (card.unit || '原表单位')}
    modalClassName="review-evidence" actions={<>
      {busy && <Button onClick={() => void request.cancel()}>{readOnly ? '停止等待' : '取消核对'}</Button>}
      {history.length > 1 && <Button disabled={busy} onClick={() => setHistory(history.slice(0, -1))}>返回上一级</Button>}
      <Button onClick={onClose}>返回复盘</Button>
    </>}>
    {!current ? <p role="alert">工作区已切换，请关闭并重新生成复盘。</p> : <>
      {target.action === 'held' ? <b>{basis.tables}</b> : target.action === 'trend' ? <div className="review-actions">{([7, 14, 30] as const).map(days =>
        <Button key={days} size="small" disabled={busy} aria-pressed={days === target.days}
          theme={days === target.days ? 'solid' : 'light'}
          onClick={() => replace({ action: 'trend', days })}>{'近 ' + days + ' 天'}</Button>)}</div>
        : <div className="apparel-heading">
          <strong>{path || '全部对象'}</strong>
          {target.action === 'split' ? <small>{window.start !== window.end && window.start + ' 至 '}{window.end}
           　对比 {prior.start !== prior.end && prior.start + ' 至 '}{prior.end}</small>
            : target.period !== 'day' && <div className="review-actions">{(['current', 'previous'] as const).map(period =>
              <Button key={period} size="small" disabled={busy} aria-pressed={period === target.period}
                theme={period === target.period ? 'solid' : 'light'}
                onClick={() => replace({ ...target, page: 1, period })}>{period === 'current' ? '本期记录' : '前期记录'}</Button>)}</div>}
        </div>}
      {card.updatePause && <p role="status">{card.updatePause}。仅列实录值。</p>}
      {card.hostPause && <p role="status">{card.hostPause}。暂停主播归因。</p>}
      <OperationFeedback {...request} onRetry={() => replace({ ...target })} />
      {request.error && <p role="alert">{request.error}</p>}
      {data && <div className="evidence-result" key={data.operation.operationKey}>
        {data.action === 'held' && <HeldRecords data={data} />}
        {data.action === 'trend' && <ByDate data={data} open={open} />}
        {data.action === 'split' && target.action === 'split' && <ByObject data={data} path={target.path} open={open} />}
        {data.action === 'records' && <Documents data={data}
          hosts={'funds' in report.bindings && !card.updatePause && !card.hostPause} />}
        {data.action !== 'trend' && target.action !== 'trend' && data.total > data.pageSize &&
          <div className="review-actions">
            <span role="status">第 {data.page} / {Math.ceil(data.total / data.pageSize)} 页</span>
            <Button size="small" disabled={data.page <= 1} onClick={() => replace({ ...target, page: data.page - 1 })}>上一页</Button>
            <Button size="small" disabled={data.page * data.pageSize >= data.total}
              onClick={() => replace({ ...target, page: data.page + 1 })}>下一页</Button>
          </div>}
        <details><summary>来源与口径</summary>
          <p>{basis.tables}</p><p>{basis.rule}缺数保留空白，变化不证明因果关系。</p>
          <small>复盘任务 {report.operation.operationKey}　核对任务 {data.operation.operationKey}</small>
        </details>
      </div>}
    </>}
  </AppDialogFrame>;
}
