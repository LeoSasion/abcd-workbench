import { useState } from 'react';
import type { ReviewReport } from './apparelApi';
import { display } from './apparelResults';
import { downloadCsv } from './fileDownload';
import Button from './Button';
import './styles-decision.css';

type Amount = number | null;
type Item = { name: string; dimension: string; current: Amount; prior: Amount };
type Card = {
  key: string; label: string; unit: string; value: Amount; previous: Amount; delta: Amount;
  adverse: boolean; comparable: boolean; currentDays?: number; priorDays?: number; invalidDates: number;
  noHost?: number; rejected?: number; priorRejected?: number; unmatched?: number; unlinked?: Amount; items: Item[];
};
type Common = Pick<ReviewReport, 'operation' | 'followup' | 'analysisWindow' | 'review' | 'rowCounts'>;
type Platform = Common & { platform: true; previous: Pick<ReviewReport, 'analysisWindow'> };
export type DailyReport = (Platform | (ReviewReport & { platform?: false })) & {
  decision: { cards: Card[]; empty?: { orders: number; sales: number }; invalidFunds?: number; latest?: { orders: string | null; sales: string | null } };
};

const change = (n: Amount) => n == null ? '待核对' : n === 0 ? '持平' : (n > 0 ? '+' : '') + display(n);
const period = ({ start, end }: Common['analysisWindow']) => start === end ? end : start + ' 至 ' + end;
const priority = (c: Card) => !c.comparable ? 0 : c.adverse ? 1 : 2;

function Evidence({ card, platform }: { card: Card; platform: boolean }) {
  const groups = [...new Set(card.items.map(i => i.dimension))];
  const [group, select] = useState(groups.includes('商品') ? '商品' : groups[0]);
  const rows = card.items.filter(i => i.dimension === group);
  const refund = card.key === 'refundAmount';
  if (!groups.length) return <p>两期都缺少可核对的记录，请检查来源表和业务日期。</p>;
  return <>
    <div className="apparel-heading">
      <div className="review-actions">{groups.map(g => <Button size="small" key={g}
        aria-pressed={g === group} onClick={() => select(g)}>按{g}</Button>)}</div>
      <small>{card.label} · {card.unit || '原表单位'} · {refund ? '退款增加' : '降幅'}优先，双期和单期各最多 4 项</small>
    </div>
    <div className="apparel-breakdown"><table aria-label="变化线索">
      <thead><tr><th>{group}{group === '商品' ? platform ? ' ID' : ' SKU' : ''}</th><th>本期</th><th>前期</th><th>变化</th></tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}><th scope="row">{r.name}</th><td>{display(r.current)}</td><td>{display(r.prior)}</td>
        <td>{r.current == null || r.prior == null ? '单期记录' :
          change(card.comparable ? Number((r.current - r.prior).toFixed(6)) : null)}</td></tr>)}</tbody>
    </table></div>
    <small>{group === '主播' ? '按店铺与达人 ID 区分。退款须匹配同店主单、子单、商品、时间和兼容商家编码。缺原单或身份不明时保留未归属。' :
      '单期记录无法证明新增或流失。'}不同角度不可相加，变化线索只用于排查。</small>
  </>;
}

export default function DecisionBrief({ report, reconcile }: { report: DailyReport; reconcile: () => void }) {
  const { decision, review, rowCounts } = report;
  const { cards, latest, invalidFunds } = decision;
  const first = [...cards].sort((a, b) => priority(a) - priority(b))[0];
  const [card, select] = useState(first);
  const [expanded, show] = useState(false);
  const { days, lagDays } = review;
  const refund = cards.find(c => c.key === 'refundAmount');
  const current = period(report.analysisWindow);
  const prior = period(report.previous.analysisWindow);
  const issues = cards.flatMap(c => {
    const bad = (c.rejected ?? 0) + (c.priorRejected ?? 0);
    return c.comparable ? [] : [c.label + '有记录 ' + (c.currentDays ?? 0) + '/' + days + ' 天，前期 ' +
      (c.priorDays ?? 0) + '/' + days + ' 天' + (bad ? '，两期排除 ' + bad + ' 行重复、缺键或异常记录' : '') +
      (c.invalidDates ? '，全表日期异常 ' + c.invalidDates + ' 行' : '')];
  });
  const stockGap = !report.platform && (!review.latestSnapshot || review.latestSnapshot < review.asOf);
  const next = lagDays ? '先核对更新日 · 距上海昨日 ' + lagDays + ' 天' : issues.length
    ? '先核对' + first.label + '的来源与日期' : first.adverse ? first.label + (first === refund
      ? '上升，优先检查退款商品' : '下降，优先检查商品和店铺') : '两期可比项未见不利变化';
  function download() {
    downloadCsv('平台交易复盘-' + review.asOf, ['项目', '单位', '本期', '本期值', '前期', '前期值', '变化', '核对提示'],
      cards.map(c => ({ 项目: c.label, 单位: c.unit, 本期: current, 本期值: c.value, 前期: prior, 前期值: c.previous,
        变化: c.delta, 核对提示: [next, ...issues, '按订单提交日、售后申请日，非到账口径'].join('。') })));
  }
  return <section className="decision" aria-label="经营驾驶舱">
    <div className="apparel-heading"><h3>经营驾驶舱</h3><small>{current}　对比 {prior} · 上海时间</small></div>
    <div className="dc-check" data-risk={stockGap || lagDays || issues.length ? 'check' : first.adverse ? 'risk' : 'ok'}>
      <strong>{next}</strong>
      {report.platform && <small>成功退款按申请日归集，近期售后状态可能变化。核对前请确认两期处理进度。</small>}
      {stockGap && <small>库存快照尚未更新至期末，请单独核对库存。</small>}
      {issues.map(line => <small key={line}>{line}</small>)}
      {report.platform && latest?.sales && latest.sales < review.asOf && <small>最近售后申请日 {latest.sales}，请核对售后导出范围。</small>}
      {!!refund?.unmatched && <small>本期 {refund.unmatched} 条成功退款缺少唯一匹配原单，已知金额 {display(refund.unlinked ?? null)} 元，主播未归属。</small>}
      {!!cards[0].noHost && <small>本期有 {cards[0].noHost} 条有效子订单未识别主播，请核对名称冲突和账号缺口。</small>}
      {report.platform && (!rowCounts.funds || !!invalidFunds) && <small>资金表{rowCounts.funds ? '金额异常 ' + invalidFunds + ' 行' : '暂无流水'}，请单独核对。</small>}
    </div>
    <div className="dc-cards">{cards.map(c => <button type="button" key={c.key} aria-pressed={card === c}
      onClick={() => { select(c); show(card !== c || !expanded); }} aria-expanded={expanded && card === c}>
      <span>{c.label} · {c.unit || '原表单位'}</span>
      <strong>{display(c.value)}</strong>
      <span><b data-adverse={c.adverse}>{change(c.delta)}</b>　前期 {display(c.previous)}</span>
    </button>)}</div>
    <div className="apparel-heading"><Button size="small" aria-expanded={expanded} onClick={() => show(!expanded)}>
      {expanded ? '收起线索' : '查看变化线索'} · {card.label}</Button>
      {report.platform && <div className="review-actions">
        <Button size="small" onClick={reconcile}>全量经营核对</Button>
        <Button size="small" onClick={download}>导出复盘 CSV</Button>
      </div>}
      <small>缺记录保留空值 · 有记录的天数不能证明已全量导入</small></div>
    {expanded && <Evidence key={card.key} card={card} platform={!!report.platform} />}
    {report.platform && <details><summary>来源与口径 · 按提交和申请日期统计，不能当作到账或净销售</summary>
      <p>原表行数含业务字段全空的行。订单 {decision.empty?.orders} 行、售后 {decision.empty?.sales} 行为空，已跳过。</p>
      <p>订单 {rowCounts.orders} 行，最近提交日 {latest?.orders ?? '未知'}。店内子订单号须唯一，含未支付和取消订单。</p>
      <p>售后 {rowCounts.sales} 行，最近申请日 {latest?.sales ?? '未知'}。店内售后单号须唯一，按当前退款成功状态汇总退商品金额，后续处理会改变往期值。</p>
      <p>资金 {rowCounts.funds} 行，用于核对主播名称。「全量经营核对」可按售后单核对资金、商品和历史缺单。</p>
      <small>任务 {report.operation.operationKey}</small>
    </details>}
  </section>;
}
