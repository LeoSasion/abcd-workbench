import { useEffect, useRef, useState } from 'react';
import { saveFollowup, type Followup, type FollowupRow, type Method } from './reviewFollowupApi';
import { AppDialogFrame } from './AppDialogFrame';
import type { OperationScope } from './operationApi';
import Button from './Button';
import { display } from './apparelResults';
import { downloadCsv, downloadJson } from './fileDownload';
import './styles-review-followup.css';

function recipe(row: FollowupRow, method: string) {
  return { format: 'abcd-method-v1', source: row.source, days: row.days, metric: row.kind, method };
}

function value(x: FollowupRow) {
  return display(Number(x.base)) + ' ' + x.unit;
}

export default function ReviewFollowup({ data, scope, name, readOnly }: {
  data: Followup; scope: OperationScope; name: string; readOnly: boolean;
}) {
  const [changed, update] = useState<Map<FollowupRow, string>>(new Map());
  const [choice, choose] = useState<{ row: FollowupRow; key: string; method?: Method; imported?: boolean }>();
  const [notice, notify] = useState('');
  const picker = useRef<HTMLInputElement>(null);
  const [error, warn] = useState('');
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController>();
  useEffect(() => () => abort.current?.abort(), [scope.workspaceKey, scope.userWorkspaceKey]);
  const { active, history, suggestions } = data;
  const closing = choice?.row.ticket?.action === 'close';
  const verb = closing ? '结束跟进' : '登记跟进';
  const status = (row: FollowupRow) => changed.has(row)
    ? row.ticket?.action === 'close' ? '已结束' : '已登记'
    : history.includes(row) ? '已结束' : active.includes(row) ? '跟进中' : '建议';
  async function preview(file: File) {
    notify('');
    try {
      if (file.size > 4096) throw Error();
      const data = JSON.parse(await file.text());
      if (!data || typeof data !== 'object' || Object.keys(data).sort().join() !== 'days,format,method,metric,source') throw Error();
      for (const row of suggestions) {
        if (changed.has(row)) continue;
        for (const method of row.options ?? []) {
          if (Object.entries(recipe(row, method.code)).every(([k, v]) => data[k] === v)) {
            warn(''); choose({ row, method, imported: true, key: crypto.randomUUID() }); return;
          }
        }
      }
      notify('未匹配到可用建议。请核对业务来源、周期、数据时效与跟进状态。');
    } catch { notify('请选择 4 KB 以内、仅含经营方法的 JSON 文件。'); }
  }
  async function apply() {
    if (busy || !choice?.row.ticket || readOnly || !data.saved) return;
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true); warn('');
    try {
      const result = await saveFollowup(scope, choice.method?.ticket ?? choice.row.ticket, choice.key, controller.signal);
      if (!result.committed) throw Error('未取得保存回执，请重新计算核实。');
      if (!controller.signal.aborted) {
        update(prev => new Map(prev).set(choice.row, choice.method?.task ?? choice.row.task));
        choose(undefined);
      }
    } catch (e) {
      if (!controller.signal.aborted) warn(e instanceof Error ? e.message : '请重新计算后核实状态。');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  function download() {
    const columns = ['状态', '对象', '建议', '依据', '登记日', '复查日', '基准开始', '基准结束', '基准值', '单位', '核对截至', '核对值', '变化', '判断'];
    downloadCsv('经营跟进', columns, [...active, ...suggestions, ...history].map(row => ({
      状态: status(row), 对象: row.label, 建议: changed.get(row) ?? row.task, 依据: row.reason, 复查日: row.due, 登记日: status(row) === '建议' ? '' : row.recorded,
      基准开始: row.start, 基准结束: row.end, 基准值: Number(row.base), 单位: row.unit, 核对截至: row.endDate,
      核对值: row.current == null ? null : Number(row.current), 变化: row.change == null ? null : Number(row.change), 判断: row.outcome,
    })));
  }
  function entry(row: FollowupRow, index: number) {
    const badge = row.outcome ?? row.reason;
    const reusable = history.includes(row) && row.comparable && row.outcome === '改善' && row.method && row.source;
    return <div className="rf-entry" key={index}>
      <div><b>{row.label}</b><small>截至 {row.end} · {value(row)}</small>
        {row.due && !row.lagDays && <small>最早复查 {row.due}</small>}</div>
      <div><strong data-state={row.outcome ?? 'new'}>{badge}</strong>
        <small>{changed.get(row) ?? row.task}</small>
        {row.current != null && <small>截至 {row.endDate} 为 {display(Number(row.current))}，变化 {display(Number(row.change))} {row.unit}</small>}
        {reusable && <Button size="small" onClick={() => downloadJson('经营方法', JSON.stringify(recipe(row, row.method!)))}>导出方法</Button>}</div>
      {data.saved && !readOnly && row.ticket && !changed.has(row)
        ? <Button size="small" onClick={() => { warn(''); choose({ row, key: crypto.randomUUID() }); }}>
            {row.ticket.action === 'close' ? '结束跟进' : '登记跟进'}</Button>
        : <small role="status">{status(row)}</small>}
    </div>;
  }
  const openCount = active.length + [...changed.keys()].reduce((n, item) => n + (item.ticket?.action === 'start' ? 1 : -1), 0);
  return <section aria-label="经营跟进" className="apparel-dates rf-list">
    <div className="apparel-heading">
      <strong>经营跟进{data.saved ? ' · ' + openCount + ' 项进行中' : ' · 本次建议'}</strong>
      <div className="review-actions">
        {data.saved && !readOnly && <>
          <input hidden ref={picker} type="file" aria-label="经营方法文件" accept=".json" onChange={e => {
            const file = e.target.files?.[0]; e.target.value = ''; if (file) void preview(file);
          }} />
          <Button size="small" onClick={() => picker.current?.click()}>试用其他店的方法</Button>
        </>}
      <Button size="small" onClick={download} disabled={!suggestions.length && !active.length && !history.length}>导出跟进清单</Button></div>
    </div>
    {notice && <small role="status">{notice}</small>}
    {!data.saved && <small>使用已保存的方案和日期规则后可登记跟进。临时试算和历史回看不改变跟进记录。</small>}
    {active.map(entry)}
    {suggestions.length > 0 ? <details open={!active.length}><summary>建议核对 · {suggestions.length} 项</summary>
      {suggestions.map(entry)}</details> : !active.length && <p>暂无建议，先核对交易和数据时效。</p>}
    {history.length > 0 && <details><summary>最近结束 · {history.length} 项</summary>{history.map(entry)}</details>}
    {openCount >= 20 && <small>已达 20 项，请结束已处理事项并重新计算。</small>}
    <small>比较登记后完整统计期，退款减少或其他数值上升记为改善，无法证明因果。已执行且改善的跟进结束后可导出方法，不含店名和数值。更新方案会另起记录。</small>
    {!!changed.size && <p role="status">已保存。再次打开或重新计算后更新分组与判断。</p>}
    {choice && <AppDialogFrame ariaLabel={verb} title={verb} modalClassName="review-confirm"
      eyebrow={name} busy={busy} onClose={() => choose(undefined)} actions={<>
        <Button disabled={busy} onClick={() => choose(undefined)}>取消</Button>
        <Button theme="solid" loading={busy} onClick={() => void apply()}>确认{verb}</Button>
      </>}>
      <p>{choice.row.label} · {choice.row.reason}</p>
      {choice.imported && <p className="apparel-alert">已匹配本店 {choice.row.days} 天口径。外部方法仅供参考，今天在本店实际执行后再确认。</p>}
      {!closing && !!choice.row.options?.length ? <div className="apparel-inputs"><label>今日行动
        <select value={choice.method?.code ?? ''} disabled={busy} onChange={e => choose({ row: choice.row, key: crypto.randomUUID(),
          method: choice.row.options?.find(o => o.code === e.target.value) })}>
          <option value="">只登记待办 · {choice.row.task}</option>
          {choice.row.options.map(o => <option key={o.code} value={o.code}>已执行 · {o.task}</option>)}
        </select></label></div> : <p>{choice.row.task}</p>}
      {choice.row.due && !choice.row.lagDays && <p>最早复查 {choice.row.due} · 仅记录本店行动，不自动修改商品或排期。</p>}
      <p>基准 {choice.row.start} 至 {choice.row.end} · {value(choice.row)}</p>
      {!closing && !!choice.row.lagDays && <p className="apparel-alert">基准比昨天早 {choice.row.lagDays} 天。仅作记录，无法判断改善。</p>}
      <p>{closing ? '保存当前判断「' + choice.row.outcome + '」，停止继续对比。' :
        '以本次结果为基准，登记到当前方案。下次复盘自动对比，当前工作区成员可见。'}</p>
      {error && <p role="alert">{error}</p>}
    </AppDialogFrame>}
  </section>;
}
