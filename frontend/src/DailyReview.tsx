import { useStudio } from './InterfaceMode';
import DecisionBrief, { type DailyReport } from './DecisionBrief';
import { SalesBridge } from './studio/SalesBridge';
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { ApparelResults, ApparelSources } from './ApparelReport';
import { calculateReview, describeApparelMetrics, fetchReviewPlan, saveReviewPlan,
  type Binding, type ReviewMode, type ReviewPlan, type ReviewReport, type Role, type SavedPlan } from './apparelApi';
import { matchReportSources } from './apparelModel';
import { modes, reviewCsv, reviewFigures } from './apparelReview';
import { parseRules, ruleInputs, type RuleInputs } from './reviewTracking';
import { RuleFields, ReviewTrackingPanel } from './ReviewTrackingPanel';
import type { ReportSource } from './apparelResults';
import { downloadCsv } from './fileDownload';
import { OperationFeedback } from './OperationFeedback';
import { createOperationKey } from './operationApi';
import { useOperationRequest } from './useOperationRequest';
import { shanghaiDay } from './dashboardRollingDates';
import { useShanghaiDay } from './useRollingFilters';
import type { DashboardDataPayload } from './types';

const TradeReview = lazy(() => import('./TradeReview'));
const ReviewFollowup = lazy(() => import('./ReviewFollowup'));
const ShopReviewDialog = lazy(() => import('./ShopReviewDialog'));

function ReviewResults({ report, sources }: { report: ReviewReport; sources: ReportSource[] }) {
  const studio = useStudio();
  const { notes, rows, diagnostics, summary, current, compare, prior, tracking } = useMemo(() => reviewFigures(report), [report]);
  const [shops, setShops] = useState(false);
  const [copy, setCopy] = useState<'ok' | 'manual'>();
  const [detail, setDetail] = useState<'current' | 'prior'>();
  async function copySummary() {
    try { await navigator.clipboard.writeText(summary); setCopy('ok'); }
    catch { setCopy('manual'); }
  }
  function download() {
    const csv = reviewCsv(report, sources);
    downloadCsv(csv.filename, csv.columns, csv.rows);
  }
  return <>
    <section className="apparel-dates" aria-label="复盘摘要">
      <div className="apparel-heading">
        <strong>{current}　<small>对比 {compare}</small></strong>
        <small>上海时间 · 昨天及以前的最新快照 {report.review.latestSnapshot ?? '暂无'}</small>
      </div>
      {notes.map((text, i) => <p key={i}>{text}</p>)}
      <div className="apparel-heading">
        <div className="review-actions">
          <Button size="small" onClick={() => void copySummary()}>复制摘要</Button>
          <Button size="small" onClick={() => setShops(true)}>核对全部店铺</Button>
          <Button size="small" onClick={download}>导出复盘 CSV</Button>
          {copy === 'ok' && <small role="status">摘要已复制</small>}
        </div>
        <small>任务 {report.operation.operationKey}</small>
      </div>
      {copy === 'manual' && <label>无法访问剪贴板，请手动复制
        <textarea readOnly rows={5} value={summary} onFocus={e => e.target.select()} /></label>}
    </section>
    {shops && <Suspense fallback={<span role="status">正在打开店铺明细…</span>}>
      <ShopReviewDialog report={report} current={current} compare={compare} onClose={() => setShops(false)} />
    </Suspense>}
    {diagnostics.length > 0 && <details className="apparel-alert">
      <summary>展开核对数据提示 · 本期 {report.diagnostics.length} 项，前期 {prior.diagnostics.length} 项</summary>
      {diagnostics.map((d, i) => <p key={i}>{d}</p>)}
    </details>}
    {studio && <SalesBridge report={report} />}
    <ReviewTrackingPanel data={tracking} />
    {!tracking && <small>可在「调整方案」中设置销售目标和降幅预警。</small>}
    <div className="apparel-breakdown review-compare">
      <table aria-label="两期经营指标"><thead><tr><th>指标</th><th>本期</th><th>前期</th><th>变化</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.label}>
          <th scope="row">{row.label} <small>{row.units}</small></th><td><strong>{row.current}</strong></td>
          <td>{row.previous}</td><td>{row.delta}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <div className="apparel-heading">
      <div className="review-actions">{(['current', 'prior'] as const).map(key =>
        <Button key={key} size="small" aria-pressed={detail === key}
          onClick={() => setDetail(detail === key ? undefined : key)}>{detail === key ? '收起' : '查看'}{key === 'current' ? '本期' : '前期'}明细</Button>)}</div>
      <small>变化为本期减前期。任一期缺少依据时标为不可比。</small>
    </div>
    {detail && <ApparelResults key={detail} report={detail === 'current' ? report : prior} sources={sources} />}
  </>;
}

type Props = { payload: DashboardDataPayload; readOnly: boolean; onClose: () => void; onImport?: () => void };
const message = (e: unknown) => e instanceof Error ? e.message : '无法读取复盘方案';

export default function DailyReview({ payload, readOnly, onClose, onImport }: Props) {
  const userWorkspaceKey = payload.workspace?.userWorkspaceKey ?? '';
  const workspaceKey = payload.workspace?.key ?? '';
  const headers = { 'X-BI-User-Workspace-Key': userWorkspaceKey, 'X-BI-Workspace-Key': workspaceKey };
  const [roles, setRoles] = useState<Role[]>([]);
  const [reconcile, openTrade] = useState(false);
  const [catalog, setCatalog] = useState<{ roles: Role[]; platformRoles: Role[] }>();
  const platform = roles.some(role => role.key === 'orders');
  const periods = platform ? { ...modes, latest: '最近订单日' } : modes;
  const [state, setState] = useState<SavedPlan>();
  const [binding, setBinding] = useState<Binding>({});
  const [mode, setMode] = useState<ReviewMode>('latest');
  const [asOf, setAsOf] = useState('');
  const [inputs, setInputs] = useState<RuleInputs>({});
  const [report, setReport] = useState<DailyReport>();
  const [attempt, reload] = useState(0);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<'save' | 'clear'>();
  const [saving, setSaving] = useState(false);
  const mutation = useRef<AbortController>();
  const heading = useRef<HTMLDivElement>(null);
  const request = useOperationRequest('apparel-metrics', { localCancelOnly: readOnly });
  const running = request.status === 'running' || request.status === 'canceling';
  const busy = running || saving;
  const match = useMemo(() => matchReportSources(payload, roles, binding), [payload, roles, binding]);
  const saved = state?.plan;
  const sameTables = saved && !state.invalidReason && match.ready && roles.every(r => saved.bindings[r.key] === match.bindings[r.key]);
  const { rules, changes, valid, errors } = parseRules(inputs, saved?.rules);
  const automatic = sameTables && mode === saved?.review && !asOf && valid && !changes.length;
  const draft = { review: mode, bindings: match.bindings, rules };
  const autoRefresh = Boolean(report && automatic && !busy && !confirm && !reconcile && !error);
  const today = useShanghaiDay(autoRefresh);
  const requestedDay = useRef(today);

  async function run(plan: ReviewPlan, revision?: string, day?: string) {
    requestedDay.current = shanghaiDay();
    setReport(undefined);
    const lease = request.begin();
    try {
      if (lease.userWorkspaceKey !== userWorkspaceKey || lease.workspaceKey !== workspaceKey) throw Error('工作区已切换，请关闭并重新打开复盘');
      const result = await calculateReview({ ...plan, reviewRevision: revision, asOf: day || undefined },
        { signal: lease.controller.signal, operationKey: lease.operationKey, headers });
      if (request.complete(lease, result.operation)) setReport(result);
    } catch (e) { request.fail(lease, e, '复盘失败'); }
  }
  useEffect(() => {
    if (!userWorkspaceKey || !workspaceKey) { setError('请选择用户工作区和沙盒'); return; }
    const controller = new AbortController();
    const options = { headers, signal: controller.signal };
    setError(''); setReport(undefined); setState(undefined); setAsOf(''); request.reset();
    Promise.all([describeApparelMetrics(options), fetchReviewPlan(options)]).then(([spec, loaded]) => {
      if (options.signal.aborted) return;
      const preferPlatform = loaded.plan ? 'orders' in loaded.plan.bindings :
        !matchReportSources(payload, spec.roles, {}).ready &&
        matchReportSources(payload, spec.platformRoles, {}).inputs.some(i => i.choices.length);
      const selected = preferPlatform ? spec.platformRoles : spec.roles;
      const bindings = loaded.invalidReason ? Object.fromEntries(selected.map(r => [r.key, ''])) : loaded.plan?.bindings ?? {};
      setCatalog(spec); setState(loaded); setRoles(selected); setBinding(bindings); setMode(loaded.plan?.review ?? 'latest');
      setInputs(ruleInputs(loaded.plan?.rules));
      if (loaded.plan && !loaded.invalidReason && matchReportSources(payload, selected, bindings).ready) {
        void run(loaded.plan, loaded.revision);
      }
    }).catch(e => { if (!options.signal.aborted) setError(message(e)); });
    return () => { controller.abort(); mutation.current?.abort(); };
  }, [userWorkspaceKey, workspaceKey, attempt]);

  useEffect(() => {
    if (heading.current) {
      heading.current.focus({ preventScroll: true });
      heading.current.closest('.app-modal-body')?.scrollTo(0, 0);
    }
  }, [report, error, state, running]);
  useEffect(() => {
    if (autoRefresh && requestedDay.current !== today) reload(n => n + 1);
  }, [autoRefresh, today]);

  async function apply() {
    if (!state || !confirm || busy || readOnly) return;
    const controller = new AbortController();
    mutation.current = controller;
    setSaving(true);
    try {
      const updated = await saveReviewPlan({
        userWorkspaceKey, workspaceKey, revision: state.revision, plan: confirm === 'clear' ? null : draft,
      }, { signal: controller.signal, headers: { ...headers, 'X-BI-Request-Key': createOperationKey('review-plan') } });
      if (controller.signal.aborted) return;
      setState(updated);
      if (updated.plan) void run(updated.plan, updated.revision);
      else { setInputs({}); setReport(undefined); request.reset(); }
    } catch (e) {
      if (!controller.signal.aborted) setError(message(e));
    } finally {
      if (!controller.signal.aborted) { setSaving(false); setConfirm(undefined); }
    }
  }

  const recalculate = () => void run(draft, sameTables ? state?.revision : undefined, asOf);
  const canRun = Boolean(state && match.ready && valid && !busy && !error);
  const canSave = !readOnly && !asOf && !automatic && canRun;
  const identity = payload.workspace?.name || workspaceKey;
  const title = confirm === 'clear' ? '清除复盘方案' : saved ? '更新复盘方案' : '保存复盘方案';
  return <AppDialogFrame ariaLabel="日常复盘" title="日常复盘" eyebrow={(platform ? '平台交易 · ' : '出库与库存 · ') + identity}
    modalClassName="apparel-report" onClose={onClose} busy={busy} actions={<>
      {running ? <Button title={readOnly ? '停止等待后，服务器可能仍在计算' : undefined} onClick={() => void request.cancel()}>
        {readOnly ? '停止等待' : '取消计算'}</Button> :
        <Button onClick={onClose} disabled={saving}>关闭</Button>}
      {report && !error && <Button onClick={() => { setReport(undefined); request.reset(); }}>调整方案</Button>}
      {canSave && <Button onClick={() => setConfirm('save')}>{saved ? '更新方案' : '保存方案'}</Button>}
      {!error && <Button theme="solid" loading={running} disabled={!canRun} onClick={recalculate}>
        {report ? '重新计算' : '生成复盘'}
      </Button>}
    </>}>
    {error ? <div role="alert" className="apparel-alert">
      <p>{error}</p><Button onClick={() => reload(n => n + 1)}>重新读取方案</Button></div>
      : !state ? <p role="status">正在读取复盘方案…</p> : <>
        <div className="apparel-heading" tabIndex={-1} ref={heading}>
          <strong>{report ? (asOf ? '指定快照日' : periods[mode]) : '复盘期间'}</strong>
          <small>{automatic ? '已保存 · 打开时自动计算，跨日后自动更新'
            : asOf ? '仅本次回看，不修改已保存的日期规则' : '临时复盘 · 本次选择尚未保存'}</small>
        </div>
        {report ? <>
          <DecisionBrief report={report} key={report.operation.operationKey} reconcile={() => openTrade(true)} />
          {report.platform && reconcile && payload.workspace && <Suspense fallback={<p role="status">正在打开经营核对…</p>}>
            <TradeReview payload={payload} workspace={payload.workspace} readOnly={readOnly}
              initial={match.bindings} close={() => openTrade(false)} />
          </Suspense>}
          {report.followup && <Suspense fallback={null}><ReviewFollowup key={report.operation.operationKey}
            scope={{ userWorkspaceKey, workspaceKey }} name={identity} data={report.followup} readOnly={readOnly} /></Suspense>}
          {!report.platform && <ReviewResults report={report} sources={match.inputs.map(i => [i.name, i.selected?.name ?? '', report.rowCounts[i.key]])} />}
        </>
          : <>
            <OperationFeedback {...request} delayMs={0} onRetry={canRun ? recalculate : undefined} />
            {state.invalidReason && <p role="alert" className="apparel-alert">{state.invalidReason}。已暂停自动复盘，请重新选择来源。</p>}
            <div className="apparel-inputs">
              {catalog && <label>业务来源
                <select disabled={busy} value={platform ? 'platform' : 'apparel'} onChange={e => {
                  const trade = e.target.value === 'platform';
                  setRoles(trade ? catalog.platformRoles : catalog.roles);
                  const reuse = saved && !state.invalidReason && trade === ('orders' in saved.bindings);
                  setBinding(reuse ? saved.bindings : {}); setAsOf('');
                  setInputs(ruleInputs(reuse ? saved.rules : undefined)); request.reset();
                }}>
                  <option value="apparel">出库与库存 · 七表</option>
                  <option value="platform">平台订单与售后 · 三表</option>
                </select>
              </label>}
              <label>日期规则
                <select disabled={busy} value={mode} onChange={e => { setMode(e.target.value as ReviewMode); setAsOf(''); request.reset(); }}>
                  {Object.entries(periods).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
                </select>
              </label>
              {!platform && mode === 'latest' && <label>回看指定快照日（可选）
                <input type="date" disabled={busy} value={asOf} onChange={e => { setAsOf(e.target.value); request.reset(); }} />
              </label>}
            </div>
            <small>按上海时间，{mode === 'last7' ? '截至昨天的 7 天对比此前 7 天' :
              mode === 'yesterday' ? '昨天对比前天' : platform ? '选取昨天或更早的订单提交日，对比前一天' : '选取昨天或更早的库存快照日，对比前一天'}。两期在同一次查询中计算。</small>
            {platform ? <small>按提交日数子订单，按申请日汇总成功退款的商品金额。资金流水供主播核对，不计算销售收入。</small> :
              <RuleFields inputs={inputs} errors={errors} days={mode === 'last7' ? 7 : 1} disabled={busy}
              onChange={next => { setInputs(next); request.reset(); }} />}
            <ApparelSources match={match} busy={busy} onImport={onImport}
              hint={saved && !state.invalidReason ? '已带入沙盒方案，请核对来源' : undefined}
              onSelect={(key, value) => { setBinding({ ...binding, [key]: value }); request.reset(); }} />
            <div className="apparel-heading">
              <small>{readOnly ? '查看者可以临时调整和导出复盘。' : '保存后，沙盒成员将共享选表和日期规则。'}</small>
              <div className="review-actions">
                {saved && <Button size="small" disabled={busy} onClick={() => reload(n => n + 1)}>重新读取方案</Button>}
                {(saved || state.invalidReason) && !readOnly && <Button type="danger" size="small" disabled={busy} onClick={() => setConfirm('clear')}>清除方案</Button>}
              </div>
            </div>
          </>}
      </>}
    {confirm && <AppDialogFrame title={title} ariaLabel={title} modalClassName="review-confirm" eyebrow={'当前沙盒 · ' + identity} busy={saving}
      onClose={() => setConfirm(undefined)} actions={<>
        <Button disabled={saving} onClick={() => setConfirm(undefined)}>取消</Button>
        <Button theme="solid" type={confirm === 'clear' ? 'danger' : 'primary'} loading={saving} onClick={() => void apply()}>
          {confirm === 'clear' ? '确认清除' : '确认保存并计算'}
        </Button>
      </>}>
      <p>用户工作区 {userWorkspaceKey} · 沙盒 {workspaceKey}</p>
      {confirm === 'clear' ? <p>将停止当前方案的跟进，同时清除目标和预警规则。此沙盒的所有成员打开日常复盘时将停止自动计算。数据表和仪表盘会保留。</p>
        : <>
          <p>{saved ? '替换原方案并另起跟进记录' : '启用自动复盘'}后，所有成员每次打开日常复盘都将使用「{periods[mode]}」和以下来源。</p>
          {!!changes.length && <div className="apparel-alert"><strong>目标与预警变更</strong>
            {changes.map(line => <p key={line}>{line}</p>)}</div>}
          {!!Object.keys(rules).length && <p>沿用来源表的币种和数量单位。{mode === 'last7' ? '本期目标按日目标的 7 倍计算。' : '本期目标为日目标。'}降幅达到阈值时预警。</p>}
          <div className="apparel-breakdown"><table aria-label="确认复盘来源"><tbody>
            {match.inputs.map(i => <tr key={i.key}><th scope="row">{i.name}</th><td>{i.selected?.name} · {i.selected?.key}</td></tr>)}
          </tbody></table></div>
        </>}
    </AppDialogFrame>}
  </AppDialogFrame>;
}
