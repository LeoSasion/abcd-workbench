import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { currentTicket, saveFollowup, type Followup, type FollowupRow, type FollowupAction, type Method } from './reviewFollowupApi';
import { applyReceipt, followupCounts, normalizeEntry, queueLabels, queueOf, reviewState, type Choice, type Queue } from './reviewActions';
import { actionList, actionScope, basisChange, dimension, dimensions } from './reviewHandoff';
import { lookupReceipt } from './reviewRecoveryApi';
import { ActionNotes, ActionTimeline, EntryFields } from './ReviewActionDetails';
import ReviewExecution from './ReviewExecution';
import ReviewActionSummary from './ReviewActionSummary';
import ReviewExperience from './ReviewExperience';
import type { DailyReport } from './DecisionBrief';
import { AppDialogFrame } from './AppDialogFrame';
import type { OperationScope } from './operationApi';
import { isCurrentWorkspaceRequestScope } from './workspaceClient';
import { ApiResponseError } from './apiErrors';
import Button from './Button';
import { display } from './apparelResults';
import { downloadCsv, downloadJson } from './fileDownload';
import './styles-review-followup.css';

const ReviewClosed = lazy(() => import('./ReviewClosed'));
const units = new Set(['单', '件', '个', '双', '套', '箱', '元', 'CNY', 'RMB', 'USD', 'EUR', 'HKD']);
type Target = { objectKey: string; kind: string };
type Offer = { row: FollowupRow; method: Method };

function recipe(row: FollowupRow, method: string) {
  const fields = { source: row.source, days: row.days, metric: row.kind, method };
  if (!row.objectType) return { format: 'abcd-method-v1', ...fields };
  return units.has(row.unit) ? { format: 'abcd-method-v2', ...fields, objectType: row.objectType, unit: row.unit } : undefined;
}

function value(x: FollowupRow) {
  return display(Number(x.base)) + ' ' + x.unit;
}

function comparison(row: FollowupRow) {
  if (!row.endDate) return '';
  if (row.awaitingReview) return '下次复查日 ' + row.nextReview + ' · 暂无判断';
  const range = row.startDate ? row.startDate + ' 至 ' + row.endDate : '截至 ' + row.endDate;
  const checked = ' · 核对日 ' + (row.checked || '待核实');
  if (!row.comparable || row.current == null || row.change == null) return '复查业务期 ' + range + ' · 暂停比较' + checked;
  const delta = Number(row.change);
  return '复查业务期 ' + range + ' · ' + display(Number(row.current)) + ' ' + row.unit
    + ' · 变化 ' + (delta > 0 ? '+' : '') + display(delta) + ' ' + row.unit + checked;
}

export default function ReviewFollowup({ data, report, scope, name, readOnly, revision, focus, focusCenter, onChange, onHold, onRefresh, onRequest }: {
  data: Followup; scope: OperationScope; name: string; readOnly: boolean; revision?: string; focus?: Target;
  report: DailyReport; focusCenter?: number; onChange?: (data: Followup | undefined) => void;
  onHold?: (hold: boolean) => void; onRefresh?: () => void;
  onRequest?: (requestKey: string, status: 'sending' | 'committed' | 'rejected' | 'unknown', action: FollowupAction) => void;
}) {
  const [snapshot, update] = useState<{ source: Followup; result: Followup }>();
  const [choice, choose] = useState<Choice>();
  const [queue, setQueue] = useState<Queue>();
  const [archive, showArchive] = useState<string>();
  const [notice, notify] = useState('');
  const [matches, setMatches] = useState<Offer[]>([]);
  const [target, setTarget] = useState<Target>();
  const [filter, setFilter] = useState('');
  const [query, setQuery] = useState('');
  const [recovery, setRecovery] = useState<{ kind: 'unknown' | 'stale'; attempt: Choice }>();
  const heading = useRef<HTMLDivElement>(null);
  const reading = useRef(0);
  const picker = useRef<HTMLInputElement>(null);
  const [error, warn] = useState('');
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController>();
  const pending = useRef(choice);
  useEffect(() => () => {
    abort.current?.abort(); reading.current++; pending.current = undefined;
  }, [scope.workspaceKey, scope.userWorkspaceKey, data, readOnly, revision]);
  function resetFilters(selected?: Target) {
    setTarget(selected); setFilter(''); setQuery(''); setQueue(undefined);
  }
  useEffect(() => { if (focus) resetFilters(focus); }, [focus]);
  useEffect(() => { if (focusCenter) { resetFilters(); heading.current?.focus(); } }, [focusCenter]);
  useEffect(() => { if (target) heading.current?.focus(); }, [target]);
  const current = snapshot?.source === data ? snapshot.result : data;
  const { active, history, suggestions } = current;
  const all = [...active, ...suggestions, ...history];
  const counts = followupCounts(current);
  const editable = data.saved && !readOnly && !!revision && isCurrentWorkspaceRequestScope(scope);
  const openCount = active.length;
  const uncertain = recovery?.kind === 'unknown', stale = recovery?.kind === 'stale';
  const held = busy || !!choice || uncertain;
  const locked = held || stale;
  useEffect(() => {
    if (!held || !onHold) return;
    onHold(true);
    return () => onHold(false);
  }, [held, onHold]);
  function label(row: FollowupRow) {
    const ambiguous = row.objectKey && all.some(item => item.objectKey && item.objectKey !== row.objectKey
      && item.objectType === row.objectType && item.objectName === row.objectName);
    return row.label + (ambiguous ? ' · 标识 ' + row.objectKey?.slice(-8) : '');
  }
  function eligible(row: FollowupRow, method?: Method, observe = false) {
    if (!editable) return false;
    const ticket = currentTicket(row, revision, method, observe);
    return ticket?.action === 'close' || ticket?.action === 'observe' || ticket?.action === 'execute' ? active.includes(row)
      : ticket?.action === 'start' && suggestions.includes(row) && openCount < 20;
  }
  const invalid = choice?.entry?.reviewDate !== undefined && (!choice.entry.reviewDate
    || choice.entry.reviewDate < (choice.row.due ?? '') || choice.entry.reviewDate.length !== 10);
  pending.current = choice && !invalid && !stale && eligible(choice.row, choice.method, choice.observe) ? choice : undefined;
  function select(row: FollowupRow, method?: Method, imported = false, observe = false) {
    if (busy || recovery || !eligible(row, method, observe)) return;
    reading.current++;
    pending.current = undefined;
    setMatches([]); notify(''); warn('');
    choose({ row, method, imported, observe, key: crypto.randomUUID(), entry: choice?.row === row ? choice.entry : undefined });
  }
  function dismiss() {
    pending.current = undefined;
    choose(undefined);
  }
  function refresh() {
    if (busy || !isCurrentWorkspaceRequestScope(scope)) return;
    dismiss();
    onRefresh?.();
  }
  const registering = choice?.row.ticket?.action === 'start';
  const executing = choice?.method?.ticket.action === 'execute';
  const verb = registering ? '登记跟进' : executing ? '记录今天已执行' : choice?.observe ? '记录复核' : '结束跟进';
  const status = (row: FollowupRow) => history.includes(row) ? '已结束' : active.includes(row) ? '跟进中' : '建议';
  async function preview(file: File) {
    if (!editable || locked) return;
    const sequence = ++reading.current;
    notify(''); setMatches([]);
    try {
      if (file.size > 4096) throw Error();
      const parsed = JSON.parse(await file.text());
      if (sequence !== reading.current || !isCurrentWorkspaceRequestScope(scope)) return;
      const keys = parsed?.format === 'abcd-method-v2' ? 'days,format,method,metric,objectType,source,unit'
        : parsed?.format === 'abcd-method-v1' ? 'days,format,method,metric,source' : '';
      if (!keys || Object.keys(parsed).sort().join() !== keys) throw Error();
      const offers: Offer[] = [];
      for (const row of suggestions) {
        if (!eligible(row)) continue;
        for (const method of row.options ?? []) {
          const local = recipe(row, method.code);
          if (local && eligible(row, method) && Object.entries(local).every(([k, v]) => parsed[k] === v)) {
            offers.push({ row, method });
          }
        }
      }
      if (offers.length === 1 && dimension(offers[0].row) === 'all') select(offers[0].row, offers[0].method, true);
      else if (offers.length) setMatches(offers);
      else notify('未匹配到可用建议。请核对业务来源、对象类型、单位、周期与跟进状态。');
    } catch { if (sequence === reading.current) notify('请选择 4 KB 以内、仅含经营方法的 JSON 文件。'); }
  }
  async function checkReceipt() {
    if (!uncertain || busy || abort.current || !choice || !isCurrentWorkspaceRequestScope(scope)) return;
    const action = currentTicket(choice.row, revision, choice.method, choice.observe)?.action;
    if (!action) return;
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true); warn('');
    try {
      const event = await lookupReceipt({ requestKey: choice.key, action }, { requestScope: scope, signal: controller.signal });
      if (controller.signal.aborted || !isCurrentWorkspaceRequestScope(scope)) return;
      if (!event) {
        warn('结果仍未知。未查到回执不能证明未提交，请稍后核对，勿重复登记。');
        return;
      }
      onRequest?.(choice.key, 'committed', action);
      dismiss(); setRecovery(undefined); onChange?.(undefined); onRefresh?.();
    } catch {
      if (!controller.signal.aborted) warn('暂时无法核对，原请求号已保留。');
    } finally {
      if (abort.current === controller) abort.current = undefined;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  async function apply() {
    if (abort.current || busy || !choice || pending.current !== choice || !isCurrentWorkspaceRequestScope(scope)) return;
    const ticket = currentTicket(choice.row, revision, choice.method, choice.observe);
    if (!ticket) return;
    try {
      onRequest?.(choice.key, 'sending', ticket.action);
    } catch (e) {
      warn(e instanceof Error ? e.message : '未能保存原请求号，本次未发送。');
      return;
    }
    const controller = new AbortController();
    abort.current = controller;
    setBusy(true); warn('');
    try {
      const result = await saveFollowup(scope, ticket, choice.key, controller.signal, normalizeEntry(choice.entry));
      if (result.committed === false) throw new ApiResponseError('本次请求未提交，请重新核对。', '', null, 0, false);
      if (result.committed !== true || !result.audit?.eventKey || result.audit.requestKey !== choice.key) {
        throw Error('未取得与本次请求一致的保存回执，请核对原请求或重新计算。');
      }
      if (!controller.signal.aborted && isCurrentWorkspaceRequestScope(scope)) {
        onRequest?.(choice.key, 'committed', ticket.action);
        dismiss();
        setRecovery(undefined);
        // Fetch execution offers for a new pending task.
        if ((result.replayed || executing || (registering && !choice.method)) && onRefresh) {
          onChange?.(undefined);
          onRefresh();
        } else {
          const next = applyReceipt(current, choice);
          update({ source: data, result: next });
          onChange?.(next);
        }
      }
    } catch (e) {
      if (!controller.signal.aborted && isCurrentWorkspaceRequestScope(scope)) {
        // A rejected retry might already have committed.
        const rejected = !uncertain && e instanceof ApiResponseError && e.committed === false;
        onRequest?.(choice.key, rejected ? 'rejected' : 'unknown', ticket.action);
        if (!rejected || e.code !== 'APPAREL_FOLLOWUP_ENTRY_INVALID') {
          pending.current = undefined;
          setRecovery({ kind: rejected ? 'stale' : 'unknown', attempt: choice });
          onChange?.(undefined);
        }
        warn(e instanceof Error ? e.message : '请重新计算后核实状态。');
      }
    } finally {
      if (abort.current === controller) abort.current = undefined;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  function download() {
    const rows = actionList(listed, current, label, status);
    if (rows.length && !locked) downloadCsv('经营跟进', Object.keys(rows[0]), rows);
  }
  function entry(row: FollowupRow, index: number) {
    const opened = active.includes(row), ended = history.includes(row);
    const check = row.key && current.recheck?.[row.key];
    const badge = check ? '结案时' + row.outcome + ' · 本次待核' : row.updatePause ?? row.outcome ?? row.reason;
    const note = basisChange(row, current);
    const reusable = ended && row.key && check === ''
      && row.basisVerified && row.comparable && row.outcome === '改善' && row.method && row.source;
    const method = reusable && recipe(row, row.method!);
    const execution = opened && !row.method && row.options?.find(o => eligible(row, o));
    return <div className="rf-entry" key={row.key ?? [row.kind, row.objectKey, row.shop, index].join('-')}>
      <div><b>{label(row)}</b>
        <small>{actionScope(row)}{row.method && !row.execution && ' · 执行日 ' + row.recorded}</small>
        {row.currentObjectName && row.currentObjectName !== row.objectName && <small>复核时名称 · {row.currentObjectName}</small>}
        <small>{row.execution && '原待办'}基准 {row.start} 至 {row.end} · {value(row)}</small>
        {row.execution && <ReviewExecution row={row} event={row.execution} />}
        {note && <small>{note}</small>}
        {row.endDate && !row.awaitingReview && <small>{comparison(row)}</small>}
        {opened && <small>{queueLabels[queueOf(row)]}{row.nextReview && (!row.lagDays || row.execution) && ' · 下次复查日 ' + row.nextReview}</small>}
        {!opened && row.due && !row.lagDays && !ended && <small>最早复查 {row.due}</small>}</div>
      <div>{(opened && row.method || ended) && <small>{reviewState(row, ended)}
        {!opened && row.checked && ' · 结案日 ' + row.checked}
        {row.method && !row.observations?.length && ' · 已记录 0 期'}</small>}
        <strong data-state={row.updatePause || check ? 'paused' : row.outcome ?? 'new'}>{badge}</strong>
        {row.remeasured && !row.updatePause && <small>同日重算 · {row.remeasured.comparable && row.remeasured.current != null
          && display(Number(row.remeasured.current)) + ' ' + row.unit + ' · '}{row.remeasured.outcome}。已记录复核保持原值。</small>}
        <small>{row.method ? '已执行 · ' : suggestions.includes(row) ? '' : '仅待办 · '}{row.task}</small>
        <ActionNotes row={row} />
        {method && <Button size="small" onClick={() => downloadJson('经营方法', JSON.stringify(method))}>导出方法</Button>}
        {reusable && !method && <small>单位未列入可分享范围，方法仅供本方案复用。</small>}</div>
      {eligible(row) ? <div>
        {execution && <Button size="small" disabled={locked} onClick={() => select(row, execution)}>记录今天已执行</Button>}
        {opened && !row.method && !execution && <small>暂无可核对的执行基准，请核对业务日期、对象范围与单位后重算。</small>}
        {row.method && eligible(row, undefined, true) && <Button size="small" disabled={locked}
          onClick={() => select(row, undefined, false, true)}>记录复核</Button>}
        <Button size="small" disabled={locked} onClick={() => select(row)}>
          {row.ticket?.action === 'close' ? '结束跟进' : '登记跟进'}</Button>
      </div> : <small role="status">{status(row)}</small>}
      <ActionTimeline row={row} />
    </div>;
  }
  const term = query.trim().toLowerCase();
  const visible = (row: FollowupRow) => target ? row.objectKey === target.objectKey && row.kind === target.kind
    : (!filter || filter === dimension(row)) && [label(row), row.currentObjectName, row.objectName].join(' ').toLowerCase().includes(term);
  const opened = active.filter(row => (!queue || queueOf(row) === queue) && visible(row));
  const available = queue ? [] : suggestions.filter(visible), ended = queue ? [] : history.filter(visible);
  const filtered = !!(target || filter || term || queue);
  const listed = [...opened, ...available, ...ended];
  return <section aria-label="经营跟进" className="apparel-dates rf-list">
    <div className="apparel-heading" ref={heading} tabIndex={-1}>
      <strong>经营跟进{uncertain ? ' · 保存结果待确认' : stale ? ' · 需要刷新' : data.saved ? ' · ' + openCount + ' 项进行中' : ' · 本次建议'}</strong>
      <div className="review-actions">
        {editable && suggestions.some(row => eligible(row) && row.options?.some(method => eligible(row, method))) && <>
          <input hidden disabled={locked} ref={picker} type="file" aria-label="经营方法文件" accept=".json" onChange={e => {
            const file = e.target.files?.[0]; e.target.value = ''; if (file) void preview(file);
          }} />
          <Button size="small" disabled={locked} onClick={() => picker.current?.click()}>试用其他店的方法</Button>
        </>}
      <small>{filtered ? '当前筛选' : '全部'} {listed.length} 项{!queue && '，含建议'}</small>
      <Button size="small" onClick={download} disabled={locked || !listed.length}
        title="含范围内建议、进行中和最近结束的最多 6 项，不含说明和目标">导出跟进清单</Button></div>
    </div>
    {data.saved && !recovery && <div className="review-actions rf-center" role="group" aria-label="今日待办中心">
      <b>今日待办中心</b>
      {(Object.keys(queueLabels) as Queue[]).map(key => <Button key={key} size="small"
        aria-pressed={queue === key} onClick={() => { resetFilters(); setQueue(key === queue ? undefined : key); }}>
        {queueLabels[key]} {counts[key]}</Button>)}
      {queue && <Button size="small" onClick={() => resetFilters()}>查看全部跟进</Button>}
    </div>}
    {report && !recovery && <ReviewActionSummary key={JSON.stringify([target, filter, term, queue])}
      report={report} data={current} disabled={locked} selection={filtered ? { active: opened, history: ended } : undefined} />}
    {notice && <small role="status">{notice}</small>}
    {!!matches.length && editable && <div className="apparel-inputs">
      <label>选择本店对象 · {matches[0].method.task}
        <select value="" disabled={locked} onChange={e => {
          const offer = e.target.value && matches[Number(e.target.value)];
          if (offer) select(offer.row, offer.method, true);
        }}>
          <option value="">选择要核对的对象</option>
          {matches.map(({ row }, i) => <option key={i} value={i}>{label(row)}</option>)}
        </select>
      </label>
      <Button onClick={() => setMatches([])}>取消试用</Button>
    </div>}
    {!data.saved && <small>使用已保存的方案和日期规则后可登记跟进。临时试算和历史回看不改变跟进记录。</small>}
    {recovery && !choice && <div className="review-actions" role="alert">
      {uncertain ? '上次保存结果未确认，请先按原请求核对，避免重复登记。' : '上次请求未提交，请刷新后核对。'}
      {uncertain && eligible(recovery.attempt.row, recovery.attempt.method, recovery.attempt.observe)
        && <Button size="small" onClick={() => choose(recovery.attempt)}>查看原请求</Button>}
      {onRefresh && <Button size="small" onClick={refresh}>重新读取方案</Button>}</div>}
    {all.some(row => dimension(row) !== 'all') && <div className="apparel-inputs rf-filter">
      <label>跟进范围<select value={filter} onChange={e => { setTarget(undefined); setFilter(e.target.value); }}>
        <option value="">全部对象</option>
        {Object.entries(dimensions).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
      </select></label>
      <label>查找对象或指标<input type="search" value={query} placeholder="名称、编号或指标"
        onChange={e => { setTarget(undefined); setQuery(e.target.value); }} /></label>
      {(target || filter || term) && <Button onClick={() => resetFilters()}>查看全部</Button>}
    </div>}
    {target && <small role="status">仅显示所选线索对应的对象和指标。</small>}
    {opened.map(entry)}
    {available.length > 0 && <details open={filtered || !opened.length}><summary>建议核对 · {available.length} 项</summary>
      {available.map(entry)}</details>}
    {ended.length > 0 && <details open={filtered}><summary>最近结束 · {ended.length} 项</summary>{ended.map(entry)}</details>}
    {!listed.length && <p>{queue ? '该待办分类中暂无匹配记录。'
      : filtered ? '进行中、建议和最近 6 项结案中未找到匹配记录。' : '暂无建议，先核对交易和数据时效。'}</p>}
    {data.saved && revision && !queue && !recovery && <div>
      <Button size="small" disabled={locked} aria-expanded={archive !== undefined}
        onClick={() => showArchive(archive === undefined ? query.trim().slice(0, 120) : undefined)}>
        {archive === undefined ? '查找本方案全部结案' : '收起全部结案'}</Button>
      {archive !== undefined && <Suspense fallback={<span role="status">正在打开结案记录…</span>}>
        <ReviewClosed key={JSON.stringify([scope.userWorkspaceKey, scope.workspaceKey, revision,
          history[0]?.key, history.length])} scope={scope} revision={revision} initial={archive} />
      </Suspense>}
    </div>}
    {!queue && data.saved && !!data.experience?.length && <ReviewExperience items={data.experience}
      suggestions={editable && data.recheck ? suggestions.filter(row => eligible(row)) : []} disabled={locked}
      onUse={(row, method) => select(row, method)} />}
    {openCount >= 20 && <small>已达 20 项，请结束已处理事项并重新计算。</small>}
    <small>执行后可在复查日记录判断。与执行时基准相比，退款减少或其他数值上升记为改善，无法证明因果。结案重算仍改善时可导出方法，不含店名、数值和说明。更新方案会另起记录。</small>
    {current !== data && !recovery && <p role="status">已保存。重新计算后更新经验库与可用操作。</p>}
    {choice && eligible(choice.row, choice.method, choice.observe) && <AppDialogFrame ariaLabel={verb} title={verb} modalClassName="review-confirm"
      eyebrow={name} busy={busy} onClose={dismiss} actions={<>
        <Button disabled={busy} onClick={dismiss}>{uncertain ? '稍后核对' : '取消'}</Button>
        {stale ? onRefresh && <Button theme="solid" onClick={refresh}>重新读取方案</Button>
          : <Button theme={uncertain ? undefined : 'solid'} loading={busy} disabled={invalid} onClick={() => void apply()}>{uncertain ? '按原请求重新提交' : '确认' + verb}</Button>}
        {uncertain && <Button theme="solid" disabled={busy} onClick={() => void checkReceipt()}>只读核对回执</Button>}
      </>}>
      <p>用户工作区 {scope.userWorkspaceKey} · 沙盒 {scope.workspaceKey} · 当前复盘方案</p>
      <p><strong>{label(choice.row)}</strong> · {actionScope(choice.row)} · {choice.row.reason}</p>
      {choice.row.currentObjectName && choice.row.currentObjectName !== choice.row.objectName && <p>复核时名称 · {choice.row.currentObjectName}</p>}
      {choice.imported && <p className="apparel-alert">已匹配本店 {choice.row.days} 天口径。外部方法仅供参考，今天在本店实际执行后再确认。</p>}
      {(registering || executing) && !!choice.row.options?.length ? <div className="apparel-inputs"><label>今日行动
        <select value={choice.method?.code ?? ''} disabled={busy || !!recovery} onChange={e => {
          const method = choice.row.options?.find(o => o.code === e.target.value);
          if ((registering && !e.target.value) || method) select(choice.row, method);
        }}>
          {registering && <option value="">只登记待办 · {choice.row.task}</option>}
          {choice.row.options.filter(o => eligible(choice.row, o)).map(o => <option key={o.code} value={o.code}>已执行 · {o.task}</option>)}
        </select></label></div> : <p>{choice.row.task}</p>}
      {registering ? <EntryFields row={choice.row} entry={choice.entry} disabled={busy || !!recovery} invalid={invalid}
        onChange={entry => {
          if (busy || recovery) return;
          pending.current = undefined;
          warn(''); choose({ ...choice, key: crypto.randomUUID(), entry });
        }} /> : <ActionNotes row={choice.row} />}
      {registering && choice.row.due && !choice.row.lagDays && <p>最早复查 {choice.row.due} · 仅记录本店行动，不自动修改商品或排期。</p>}
      <p>{(executing || choice.row.execution) && '原待办'}基准 {choice.row.start} 至 {choice.row.end} · {value(choice.row)}</p>
      {executing && choice.method?.ticket.item.execution && <ReviewExecution row={choice.row} event={choice.method.ticket.item.execution} confirming />}
      {choice.row.execution && <ReviewExecution row={choice.row} event={choice.row.execution} />}
      {basisChange(choice.row, current) && <p>{basisChange(choice.row, current)}</p>}
      {!registering && !executing && <p>{comparison(choice.row)}</p>}
      {!registering && !executing && choice.row.remeasured && <p>同日重算结果已变化，结案保留今天已确认的复核记录。</p>}
      {!registering && !executing && !choice.row.method && <p>未登记实际行动，结束后不计入经验库。</p>}
      {choice.row.awaitingReview && choice.row.method && <p className="apparel-alert">尚未到复查日，提前结束将计入无法比较。已记录的各期判断保留。</p>}
      {registering && !!choice.row.lagDays && <p className="apparel-alert">基准比昨天早 {choice.row.lagDays} 天。仅作记录，无法判断改善。</p>}
      {!executing && <p>{registering ? '以本次结果为基准，登记到当前方案。下次复盘自动对比，当前工作区成员可见。'
        : choice.observe ? '保存本期判断「' + choice.row.outcome + '」，保留原基准，下一次可在 ' + choice.row.afterReview + ' 复查。'
          : '保存当前判断「' + choice.row.outcome + '」，停止继续对比。'}</p>}
      {error && <p role="alert">{error}</p>}
      {stale && <p>本次未提交。刷新会关闭当前确认并清空草稿，请先保留需要的说明和目标。</p>}
      {uncertain && <p>原请求号 {choice.key}。只读核对不会提交。按原请求重新提交会沿用原号，尚未提交的操作可能生效。</p>}
    </AppDialogFrame>}
  </section>;
}
