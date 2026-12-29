import { useMemo, useState } from 'react';
import type { DailyReport } from './DecisionBrief';
import type { Followup, FollowupRow } from './reviewFollowupApi';
import { lastObservation, queueLabels, queueOf, reviewState } from './reviewActions';
import { actionScope, basisChange, handoffDates, objectLabel, summaryOptions, type Selection } from './reviewHandoff';
import { display, scopeSummary } from './apparelResults';
import { trackingFigures } from './reviewTracking';
import { reviewPriorities } from './reviewPriorities';
import { downloadCsv } from './fileDownload';
import Button from './Button';

const period = ({ start, end }: DailyReport['analysisWindow']) => start === end ? end : start + ' 至 ' + end;
const signed = (delta: number) => (delta > 0 ? '+' : '') + display(delta);
const singleLine = (s: string) => s.replace(/[\r\n\t\u2028\u2029]+/g, ' ').replace(/^\s*[＝＋－＠]/, "'$&");

// A meeting handoff is projected from the result on screen. Never serialize a row or a ticket.
export function actionSummary(report: DailyReport, data: Followup, includeText: boolean, selection?: Selection, title = '全部跟进') {
  const rows: { 分组: string; 内容: string }[] = [];
  const add = (group: string, line: string) => rows.push({ 分组: group, 内容: singleLine(line) });
  const { review, decision } = report;
  const { active, history } = selection ?? data;
  add('范围', title + ' · 进行中 ' + active.length + ' 项 · 最近结束 ' + history.length + ' 项'
    + (selection ? ' · 只含所选跟进' : ' · 含整体经营指标'));
  add('经营复盘', (report.platform ? '平台订单与售后' : '出库与库存') + ' · 上海时间 · ' + period(report.analysisWindow)
    + ' 对比 ' + period(report.previous.analysisWindow));
  if (review.lagDays) add('待确认', '统计期比昨天早 ' + review.lagDays + ' 天，请先核对更新日。');
  if (!selection && !report.platform && (!review.latestSnapshot || review.latestSnapshot < review.asOf)) {
    add('待确认', '库存快照未覆盖期末，请单独核对库存。');
  }
  for (const card of selection ? [] : reviewPriorities(report)) {
    const change = card.comparable && card.delta != null ? '变化 ' + signed(card.delta) : '暂不可比';
    add(card.level === 'check' ? '待确认' : card.level === 'risk' ? '异常' : '指标',
      card.label + '（' + (card.unit || '原表单位') + '）本期 ' + display(card.value) + '，前期 ' + display(card.previous) + '，' + change
      + (card.level === 'ok' ? '' : ' · ' + card.note));
    if (card.shopScope?.excluded) add('店铺范围', scopeSummary(card));
  }
  // Keep counts and recommended checks, not the example order numbers in source diagnostics.
  if (!selection) {
    for (const issue of decision.issues) if (!issue.includes('示例')) add('待确认', issue);
    for (const note of decision.notes ?? []) add('口径', note);
    if (!report.platform) for (const line of trackingFigures(report)?.lines ?? []) add('目标与预警', line);
  }
  function describe(row: FollowupRow, ended: boolean) {
    const state = ended ? '已结案' : queueLabels[queueOf(row)];
    const dates = handoffDates(row);
    const basis = (item: { start: string; end: string; base: string }) =>
      '基准期 ' + period(item) + ' · ' + display(Number(item.base)) + ' ' + row.unit;
    const label = objectLabel(row, [...data.active, ...data.suggestions, ...data.history]);
    const details = [state, label, actionScope(row), (row.method ? '已执行 ' : '待办 ') + row.task, '登记日 ' + row.recorded,
      (row.execution ? '原待办' : '') + basis(row)];
    if (dates.executed) details.push('执行日 ' + dates.executed);
    if (row.execution) details.push('执行' + basis(row.execution));
    if (row.currentObjectName && row.currentObjectName !== row.objectName) details.push('核对时名称 ' + row.currentObjectName);
    if (!ended && dates.scheduled) details.push('下次复查日 ' + dates.scheduled);
    if (ended && row.checked) details.push('结案日 ' + row.checked);
    if (row.method) details.push('已记录 ' + (row.observations?.length ?? 0) + ' 期');
    if (includeText && row.note) details.push('说明 ' + row.note);
    if (includeText && row.goal) details.push('目标 ' + row.goal);
    add(ended ? '最近结束' : '跟进', details.join(' · '));
    const note = basisChange(row, data);
    if (note) add('基准核对', label + ' · ' + note);
    if (row.updatePause) add('暂停比较', label + ' · ' + row.updatePause);
    if (!ended && row.awaitingReview) add('复查计划', label + ' · ' + row.outcome);
    const point = row.awaitingReview || row.updatePause ? lastObservation(row) : row;
    if (point?.outcome) {
      const compared = point.comparable && point.current != null && point.change != null;
      const values = compared ? display(Number(point.current)) + ' ' + row.unit + '，较基准 ' + signed(Number(point.change)) + ' · ' : '';
      const group = point !== row ? '上次已记录' : reviewState(row, ended);
      const window = point.startDate && point.endDate ? period({ start: point.startDate, end: point.endDate }) : '待核实';
      const timing = '复查业务期 ' + window + ' · 核对日 ' + (point.checked || '待核实') + ' · ';
      add(group, label + ' · ' + timing + values + point.outcome);
    }
    if (row.remeasured && !row.updatePause) {
      const { comparable, current, outcome } = row.remeasured;
      add('同日重算', label + ' · ' + (comparable && current != null ? display(Number(current)) + ' ' + row.unit + ' · ' : '')
        + outcome + '。已记录复核保持原值。');
    }
  }
  active.forEach(row => describe(row, false));
  history.forEach(row => describe(row, true));
  if (!active.length) add('跟进', data.saved ? '该范围暂无进行中的跟进。' : '本次试算未读取共享方案的跟进。');
  add('口径', '最近结束取本方案最新 6 项中的匹配项。数值方向不能证明行动效果。');
  add('计算任务', report.operation.operationKey);
  return { rows, text: rows.map(r => '【' + r.分组 + '】' + r.内容).join('\n') };
}

export default function ReviewActionSummary({ report, data, disabled, selection }: {
  report: DailyReport; data: Followup; disabled: boolean; selection?: Selection;
}) {
  const options = useMemo(() => summaryOptions(data, selection), [data, selection]);
  const [scope, setScope] = useState<{ source: Followup; value: string }>();
  const option = options.find(o => scope?.source === data && scope.value === o.value) ?? options[0];
  const { active, history } = option.rows ?? data;
  const [sharing, setSharing] = useState<Followup>();
  const include = sharing === data;
  const [copy, setCopy] = useState<{ text: string; ok: boolean }>();
  const canInclude = [...active, ...history].some(row => row.note || row.goal);
  const { rows, text } = useMemo(() => actionSummary(report, data, include, option.rows, option.label), [report, data, include, option]);
  const unavailable = disabled || (!!option.rows && !active.length && !history.length);
  async function copyText() {
    if (unavailable) return;
    try { await navigator.clipboard.writeText(text); setCopy({ text, ok: true }); }
    catch { setCopy({ text, ok: false }); }
  }
  return <details className="rf-summary">
    <summary>经营行动摘要</summary>
    <div className="apparel-inputs"><label>摘要范围
      <select value={option.value} disabled={disabled} onChange={e => {
        setScope({ source: data, value: e.target.value }); setSharing(undefined); setCopy(undefined);
      }}>{options.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}</select>
    </label>
      <small>进行中 {active.length} 项 · 最近结束 {history.length} 项 · {option.rows ? '只含所选跟进' : '含整体经营指标'}，不含建议。</small>
    </div>
    {canInclude && <label><input type="checkbox" checked={include} disabled={disabled}
      onChange={e => { setSharing(e.target.checked ? data : undefined); setCopy(undefined); }} />附上行动说明与预期目标（可能含内部信息）</label>}
    <textarea aria-label="经营行动摘要预览" rows={8} readOnly value={text} onFocus={e => e.target.select()} />
    <div className="review-actions">
      <Button size="small" disabled={unavailable} onClick={() => void copyText()}>复制行动摘要</Button>
      <Button size="small" disabled={unavailable} onClick={() => downloadCsv('经营行动摘要_' + report.analysisWindow.end,
        ['分组', '内容'], rows)}>导出行动摘要</Button>
      {copy?.text === text && <small role="status">{copy.ok ? '行动摘要已复制' : '剪贴板不可用，请手动复制上方内容。'}</small>}
    </div>
  </details>;
}
