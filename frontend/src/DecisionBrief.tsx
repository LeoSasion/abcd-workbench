import { lazy, Suspense, useState } from 'react';
import type { ReviewReport } from './apparelApi';
import type { Target } from './reviewEvidenceApi';
import { display, scopeSummary } from './apparelResults';
import { platformReviewCsv, reviewBasis, reviewPriorities, reviewRate } from './reviewPriorities';
import { downloadCsv } from './fileDownload';
import Button from './Button';
import './styles-decision.css';

const ReviewEvidence = lazy(() => import('./ReviewEvidence'));

type Amount = number | null;
type Follow = (objectKey: string, kind: string) => void;
type Item = {
  name: string; dimension: string; current: Amount; prior: Amount;
  objectKey?: string; comparable?: boolean; delta?: Amount; reason?: string;
  day?: string; priorDay?: string; currentDays?: number; priorDays?: number;
};
type Breakdown = {
  comparableCount: number; currentOnly: number; priorOnly: number; excluded: number;
  increases: number; decreases: number; remaining: number; gap: number;
};
export type DecisionCard = {
  key: string; label: string; unit: string; value: Amount; previous: Amount; delta: Amount;
  adverse: boolean; comparable: boolean; items: Item[]; breakdown?: Record<string, Breakdown>;
  currentOnlyShops?: number; priorOnlyShops?: number; invalidDates?: number; rejected?: number; priorRejected?: number;
  pendingRefunds?: number; priorPendingRefunds?: number; unmatched?: number; noHost?: number;
  currentDays?: number; priorDays?: number;
  pauseReason?: string; objectsComparable?: boolean; hostPause?: string; updatePause?: string;
  shopScope?: { count: number; excluded: number; observed: number; change: number; gap: number;
    current: Amount; previous: Amount; rate: Amount };
};
type Card = DecisionCard;
type Common = Pick<ReviewReport, 'operation' | 'followup' | 'analysisWindow' | 'review' | 'rowCounts'>;
type Platform = Common & { platform: true; previous: Pick<ReviewReport, 'analysisWindow'> };
export type DailyReport = (Platform | (ReviewReport & { platform?: false })) & {
  freshness: string;
  bindings: Record<string, string>;
  decision: { cards: Card[]; issues: string[]; notes?: string[]; invalidFunds?: number | null; evidence?: unknown;
    pendingUpdates?: { tableKey: string; jobKey: string; status: string }[];
    empty?: { orders?: number; sales?: number }; latest?: { orders?: string | null; sales?: string | null } };
};

const change = (n: Amount) => n == null ? '待核对' : n === 0 ? '持平' : (n > 0 ? '+' : '') + display(n);
const period = ({ start, end }: Common['analysisWindow']) => start === end ? end : start + ' 至 ' + end;

function Contributions({ card, group, summary }: { card: Card; group: string; summary: Breakdown }) {
  const { increases, decreases, remaining, gap, comparableCount, currentOnly, priorOnly, excluded } = summary;
  const delta = card.delta;
  if (delta == null || !card.comparable) return null;
  if (!comparableCount) return <small>该维度没有可比对象，暂不分解总变化。待核差额 {change(gap)}。仅本期 {currentOnly} 项，仅前期 {priorOnly} 项，其他待核 {excluded} 项。</small>;
  const parts: [string, number][] = delta === 0 ? [['已列上升', increases], ['已列下降', decreases]]
    : [['已列同向变化', delta > 0 ? increases : decreases], ['已列抵消', delta > 0 ? decreases : increases]];
  if (comparableCount > 4) parts.push(['其余可比', remaining]);
  const unverified = currentOnly + priorOnly + excluded;
  if (unverified) parts.push(['待核差额', gap]);
  return <div className="dc-contributions">
    <dl aria-label={group + '变化分解'}>
      {[...parts, ['总变化', delta] as const].map(([label, amount]) =>
        <div key={label}><dt>{label}</dt><dd>{amount === 0 ? '0' : change(amount)}</dd></div>)}
    </dl>
    <small>{group}分组中有 {comparableCount} 项可比{unverified > 0
      ? `，仅本期 ${currentOnly} 项，仅前期 ${priorOnly} 项，其他待核 ${excluded} 项。待核差额是总变化扣除全部可比项变化后的余额。`
      : '。'}</small>
  </div>;
}

function nextCheck(card: Card, rows: Item[], platform: boolean) {
  const group = rows[0].dimension;
  const adverse = card.key === 'refundAmount' ? 1 : -1;
  const target = rows.find(r => r.comparable && r.delta && Math.sign(r.delta) === adverse)
    ?? rows.find(r => r.comparable && r.delta);
  const uncertain = rows.find(r => r.reason);
  if (!card.comparable) return '请先核对上方提示的来源范围和记录状态，核实后再比较。';
  if (!target && uncertain) {
    const check = uncertain.reason?.includes('未归属') ? group === '主播' ? '同店原单和达人 ID' : group + '标识'
      : uncertain.reason === '店铺范围不同' ? '两期导出的店铺清单' : '两期交易日期与导出范围';
    return `先核对「${uncertain.name}」的${check}。该组记录暂不参与变化分解。`;
  }
  if (!target) return '';
  const check = group === '主播' ? '同店子订单与达人 ID 对应关系，再核对' : '';
  const source = platform ? card.key === 'refundAmount' ? '申请日、成功状态及退商品金额' : '子订单编号和提交日期'
    : card.key === 'refundAmount' ? '确认退货的明细和实际退款金额'
      : card.key === 'netSalesQty' ? '已发货件数和确认退货件数' : '已发货金额和确认退款金额';
  return `先核对${group}「${target.name}」两期的${check}${source}。`;
}

function rawRecords(row: Item): Target {
  const key = row.objectKey || 'missing';
  const member = { key, name: row.name };
  const period = row.current == null && row.prior != null ? 'previous' : 'current';
  if (row.dimension === '日期') {
    return { action: 'records', period: 'day', day: period === 'current' ? row.day : row.priorDay, page: 1, path: [] };
  }
  const path = row.dimension === '店铺' ? [member] : row.dimension === '商品' ? [null, member] : [null, null, member];
  return { action: 'records', period, path, page: 1 };
}

function Evidence({ card, report, onFollow, open }: {
  card: Card; report: DailyReport; onFollow?: Follow; open?: (target: Target) => void;
}) {
  const { platform, followup } = report;
  const groups = [...new Set(card.items.map(i => i.dimension))];
  const [group, select] = useState(card.objectsComparable ? '店铺' : card.key === 'orderLines' && card.items.filter(i => i.dimension === '日期').length > 1
    ? '日期' : groups.includes('商品') ? '商品' : groups[0]);
  const rows = card.items.filter(i => i.dimension === group);
  const refund = card.key === 'refundAmount';
  if (!groups.length) return <p>两期都缺少可核对的记录，请检查来源表和业务日期。</p>;
  const summary = card.breakdown?.[group];
  const next = group !== '日期' && nextCheck(card, rows, !!platform);
  const links = followup && onFollow ? [...followup.suggestions, ...followup.active]
    .filter(f => f.objectKey && f.kind === card.key).map(f => f.objectKey) : [];
  const canLocate = rows.some(r => links.includes(r.objectKey));
  function movement(r: Item) {
    if (r.current == null && r.prior == null) return '无有效记录';
    if (r.reason) return r.reason === '日期覆盖不全' ? r.reason + '（本期 ' + r.currentDays + '/' + report.review.days
      + ' 天，前期 ' + r.priorDays + '/' + report.review.days + ' 天）' : r.reason;
    if (r.current == null || r.prior == null) return '单期记录';
    if (!card.comparable && !card.objectsComparable) return '待核对';
    if (group === '日期') return change(r.delta ?? null);
    if (!r.comparable || r.delta == null) return '待核对';
    const adverse = refund ? r.delta > 0 : r.delta < 0;
    const direction = r.delta && card.delta ? Math.sign(r.delta) === Math.sign(card.delta) ? '同向' : '抵消' : '';
    return <>{direction && <small>{direction} </small>}<b data-adverse={adverse}>{change(r.delta)}</b></>;
  }
  return <>
    <div className="apparel-heading">
      <div className="review-actions">{groups.map(g => <Button size="small" key={g} theme={g === group ? 'solid' : 'light'}
        aria-pressed={g === group} onClick={() => select(g)}>按{g}</Button>)}</div>
      <small>{card.label} · {card.unit || '原表单位'} · {group === '日期' ? '按本期和前期的日期顺序对齐'
        : card.objectsComparable ? '仅比较覆盖完整的对象' : card.comparable ? (refund ? '退款增加优先' : '降幅优先') + '，可比与待核各最多 4 项' : '暂不比较，仅列观察值'}</small>
    </div>
    {summary && <Contributions card={card} group={group} summary={summary} />}
    {group === '商品' && <small>商品按全部店铺汇总，跟进沿用这一范围。查看单店商品请逐级核对店铺。</small>}
    <div className="apparel-breakdown"><table aria-label="变化线索">
      <thead><tr><th>{group}{group === '商品' ? platform ? ' ID' : ' SKU' : ''}</th>
        <th>本期</th><th>前期</th><th>变化</th>{open && <th>依据</th>}{canLocate && <th>跟进</th>}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}><th scope="row">{r.name}</th><td>{display(r.current)}</td><td>{display(r.prior)}</td>
        <td>{movement(r)}</td>{open && <td><Button size="small" onClick={() => open(rawRecords(r))}>核对原单</Button></td>}
        {canLocate && <td>{r.objectKey && links.includes(r.objectKey) &&
          <Button size="small" onClick={() => r.objectKey && onFollow?.(r.objectKey, card.key)}>定位跟进</Button>}</td>}</tr>)}</tbody>
    </table></div>
    {next && <p className="dc-next">{next}</p>}
    <small>{group === '主播' ? '按店铺与达人 ID 区分。退款须匹配同店主单、子单、商品、时间和兼容商家编码。缺原单或身份不明时保留未归属。' :
      '单期记录无法证明新增或流失。'}各维度不可相加，变化分解不能证明因果关系。</small>
  </>;
}

export default function DecisionBrief({ report, reconcile, focus, onFollow, readOnly, sourceNames = {} }: {
  report: DailyReport; reconcile: () => void; focus?: string; onFollow?: Follow; readOnly: boolean;
  sourceNames?: Record<string, string>;
}) {
  const { decision, review, rowCounts } = report;
  const { cards, issues, latest, notes = [] } = decision;
  const sorted = reviewPriorities(report);
  const first = sorted[0];
  const [key, select] = useState(focus ?? first.key);
  const card = sorted.find(c => c.key === key) ?? first;
  const [expanded, show] = useState(!!focus);
  const [target, open] = useState<Target>();
  const basis = decision.evidence && report.bindings ? reviewBasis(report, card, sourceNames) : undefined;
  const { lagDays } = review;
  const current = period(report.analysisWindow);
  const prior = period(report.previous.analysisWindow);
  const stockGap = !report.platform && (!review.latestSnapshot || review.latestSnapshot < review.asOf);
  const next = first.note;
  function download() {
    const { columns, rows } = platformReviewCsv(report, sourceNames, current, prior);
    downloadCsv('平台交易复盘-' + review.asOf, columns, rows);
  }
  return <section className="decision" aria-label="经营驾驶舱">
    <div className="apparel-heading"><h3>经营驾驶舱</h3><small>{current}　对比 {prior} · 上海时间</small></div>
    <div className="dc-check" data-risk={stockGap || lagDays || !first.comparable ? 'check' : first.adverse ? 'risk' : 'ok'}>
      <strong>{next}</strong>
      {report.platform && 'sales' in rowCounts && <small>成功退款按申请日归集，请确认两期售后处理进度。</small>}
      {stockGap && <small>库存快照尚未更新至期末，请单独核对库存。</small>}
      {issues.map(line => <small key={line}>{line}</small>)}
    </div>
    {notes.map(line => <small key={line}>{line}</small>)}
    {cards.length > 1 && <small>先核对数据缺口，再看不利变化。金额和数量分开排列，同类先看变化绝对值，再看相对幅度。前期非正不算变化率。</small>}
    <div className="dc-cards">{sorted.map(c => <button type="button" key={c.key} aria-pressed={card === c}
      onClick={() => { select(c.key); show(card !== c || !expanded); }} aria-expanded={expanded && card === c}>
      <span>{c.label} · {c.unit || '原表单位'}</span>
      <strong>{c.pauseReason && '实录 '}{display(c.value)}</strong>
      <span><b data-adverse={c.adverse}>{change(c.delta)}</b>
        {reviewRate(c) != null && '（' + display(reviewRate(c), '比例（1=100%）') + '）'}　前期 {display(c.previous)}</span>
      {!!c.shopScope?.excluded && <small>{scopeSummary(c)}</small>}
    </button>)}</div>
    <div className="apparel-heading"><Button size="small" aria-expanded={expanded} onClick={() => show(!expanded)}>
      {expanded ? '收起线索' : '查看变化线索'} · {card.label}</Button>
      {report.platform && <div className="review-actions">
        {'funds' in rowCounts && <Button size="small" onClick={reconcile}>全量经营核对</Button>}
        <Button size="small" onClick={download}>导出复盘 CSV</Button>
      </div>}
      <small>缺记录保留空值 · 有记录的天数不能证明已全量导入</small></div>
    {expanded && basis && <>
      <div className="review-actions">
        <Button size="small" onClick={() => open({ action: 'split', page: 1, path: [] })}>逐级核对店铺</Button>
        <Button size="small" onClick={() => open({ action: 'records', period: 'current', path: [], page: 1 })}>本期原单</Button>
        <Button size="small" onClick={() => open({ action: 'records', period: 'previous', path: [], page: 1 })}>前期原单</Button>
        <Button size="small" onClick={() => open({ action: 'trend', days: 7 })}>查看多周期趋势</Button>
      </div>
      <details><summary>{card.label}依据 · 本期 {card.currentDays ?? 0}/{review.days} 天，前期 {card.priorDays ?? 0}/{review.days} 天</summary>
        <p>来源表　{basis.tables}</p><p>{basis.rule}仅核对业务记录，不能证明已全量导入或推断经营原因。</p>
        <small>两期排除 {(card.rejected ?? 0) + (card.priorRejected ?? 0)} 行异常记录 · 全表日期异常 {card.invalidDates ?? 0} 行 · 任务 {report.operation.operationKey}</small>
      </details>
    </>}
    {expanded && <Evidence key={card.key} card={card} report={report} onFollow={onFollow} open={basis ? open : undefined} />}
    {target && basis && <Suspense fallback={null}><ReviewEvidence report={report} card={card} basis={basis}
      initial={target} readOnly={readOnly} onClose={() => open(undefined)} /></Suspense>}
    {report.platform && <details><summary>来源与口径 · 按提交和申请日期统计，不能当作到账或净销售</summary>
      {'orders' in rowCounts && <p>订单 {rowCounts.orders} 行，跳过空行 {decision.empty?.orders} 条，最近提交日 {latest?.orders ?? '未知'}。店内子订单号须唯一，含未支付和取消订单。</p>}
      {'sales' in rowCounts && <p>售后 {rowCounts.sales} 行，跳过空行 {decision.empty?.sales} 条，最近申请日 {latest?.sales ?? '未知'}。店内售后单号须唯一，仅汇总末项状态为“退款成功”的退商品金额，后续处理会改变往期值。</p>}
      {'funds' in rowCounts && <p>资金 {rowCounts.funds} 行，用于核对主播名称。「全量经营核对」可按售后单核对资金、商品和历史缺单。</p>}
      <small>任务 {report.operation.operationKey}</small>
    </details>}
  </section>;
}
