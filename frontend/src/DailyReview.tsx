import { useStudio } from './InterfaceMode';
import DecisionBrief, { type DailyReport } from './DecisionBrief';
import { SalesBridge } from './studio/SalesBridge';
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { ApparelResults, ApparelSources } from './ApparelReport';
import { calculateReview, describeApparelMetrics, fetchReviewPlan, saveReviewPlan,
  type Binding, type ReviewMode, type ReviewPlan, type ReviewReport, type ReviewCatalog, type SavedPlan } from './apparelApi';
import { matchReportSources } from './apparelModel';
import { afterUpdate, carrySources, initialSource, rolesFor, sourceLabels, temporary, ReviewRequirements, UpdatedTables,
  type Source, type ReviewQuestion } from './ReviewQuestions';
import { rememberRequest } from './reviewRecovery';
import { readPlanAccess } from './reviewRecoveryApi';
import ReviewPlanChanges, { PlanDiff } from './ReviewPlanChanges';
import { SourceReadiness, taskSummary, workbenchSnapshot, type ReviewFocus, type ReviewSnapshot } from './DailyWorkbench';
import { sourceChecks } from './reviewReadiness';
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
const ReviewArchive = lazy(() => import('./ReviewArchive'));
const ReviewReceipts = lazy(() => import('./ReviewReceipts'));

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

export type ReviewDraft = { source: Source; binding: Binding; mode: ReviewMode; asOf: string;
  inputs: RuleInputs; revision?: string; entered?: { from: Source; saved?: boolean } };
type Props = { payload: DashboardDataPayload; member: string; readOnly: boolean; onClose: () => void;
  onImport?: (draft: ReviewDraft) => void; resume?: ReviewDraft;
  onResumeHandled?: (draft: ReviewDraft) => void;
  question?: ReviewQuestion; onSource: (key: string) => void; onJobs: (table: string, job: string) => void;
  dataRevision: string; onSnapshot: (value?: ReviewSnapshot) => void; updated?: string[]; focus?: ReviewFocus };
type Trial = { plan: null; revision?: never; invalidReason?: never };
const message = (e: unknown) => e instanceof Error ? e.message : '无法读取复盘方案';

export default function DailyReview({ payload, member, readOnly, onClose, onImport: leave, resume, onResumeHandled, question, onSource, onJobs,
  dataRevision, onSnapshot, updated, focus }: Props) {
  const userWorkspaceKey = payload.workspace?.userWorkspaceKey ?? '';
  const workspaceKey = payload.workspace?.key ?? '';
  const scope = { userWorkspaceKey, workspaceKey };
  const headers = { 'X-BI-User-Workspace-Key': userWorkspaceKey, 'X-BI-Workspace-Key': workspaceKey };
  const [source, setSource] = useState<Source>('apparel');
  const [reconcile, openTrade] = useState(false);
  const [catalog, setCatalog] = useState<ReviewCatalog>();
  const roles = useMemo(() => catalog ? rolesFor(catalog, source) : [], [catalog, source]);
  const platform = source !== 'apparel';
  const [entered, enter] = useState(resume?.entered);
  const [returned, markReturned] = useState(false);
  const [archive, showArchive] = useState(false);
  const [transferError, transferFailed] = useState('');
  const trial = (!!question && !entered) || temporary(source);
  const origin = trial ? source : entered && platform === (entered.from !== 'apparel') ? entered.from : undefined;
  const periods = platform ? { ...modes, latest: source === 'sales' ? '最近售后申请日' : '最近订单日' } : modes;
  const [state, setState] = useState<SavedPlan | Trial>();
  const [binding, setBinding] = useState<Binding>({});
  const [mode, setMode] = useState<ReviewMode>('latest');
  const [asOf, setAsOf] = useState('');
  const [inputs, setInputs] = useState<RuleInputs>({});
  const [result, setReport] = useState<DailyReport>();
  const report = result?.operation.userWorkspaceKey === userWorkspaceKey && result.operation.workspaceKey === workspaceKey
    ? result : undefined;
  const [follow, setFollow] = useState<{ objectKey: string; kind: string }>();
  const [followup, updateFollowup] = useState<DailyReport['followup']>();
  const [holdFollowup, setHoldFollowup] = useState(false);
  const [center, showCenter] = useState(0);
  const handledUpdate = useRef<string[]>();
  const [attempt, reload] = useState(0);
  const [error, setError] = useState('');
  const [confirm, setConfirm] = useState<'save' | 'clear'>();
  const [saving, setSaving] = useState(false);
  const mutation = useRef<AbortController>();
  const heading = useRef<HTMLDivElement>(null);
  const request = useOperationRequest('apparel-metrics', { localCancelOnly: readOnly });
  const running = request.active;
  const busy = running || saving;
  const match = useMemo(() => matchReportSources(payload, roles, binding), [payload, roles, binding]);
  const quick = useMemo(() => catalog && !match.ready ? (['orders', 'sales', 'pair'] as Source[])
    .filter(s => s !== source && matchReportSources(payload, rolesFor(catalog, s), binding).ready) : [],
    [payload, catalog, match.ready, source, binding]);
  const saved = trial ? null : state?.plan;
  const sameTables = saved && !state?.invalidReason && match.ready && roles.every(r => saved.bindings[r.key] === match.bindings[r.key]);
  const { rules, changes, valid, errors } = parseRules(inputs, saved?.rules);
  const automatic = sameTables && mode === saved?.review && !asOf && valid && !changes.length;
  const draft = { review: mode, bindings: match.bindings, rules };
  const onImport = leave && (() => leave({ source, binding: { ...match.bindings, ...binding },
    mode, asOf, inputs, entered, revision: state?.revision }));
  const names = useMemo(() => Object.fromEntries(payload.config.navigation.flatMap(t =>
    t.type === 'table' && t.tableKey ? [[t.tableKey, t.name]] : [])), [payload.config.navigation]);
  const autoRefresh = Boolean(report && automatic && !busy && !confirm && !reconcile && !archive && !error && !holdFollowup);
  const today = useShanghaiDay(autoRefresh);
  const requestedDay = useRef(today);
  const checks = useMemo(() => sourceChecks(payload, match, report), [payload, match, report]);
  const planRevision = automatic && report?.followup?.saved ? state?.revision : undefined;
  const snapshot = useMemo(() => report && workbenchSnapshot(report, checks, planRevision, requestedDay.current,
    dataRevision, followup), [report, checks, planRevision, dataRevision, followup]);
  useEffect(() => { if (snapshot) onSnapshot(snapshot); }, [snapshot, onSnapshot]);

  async function run(plan: ReviewPlan, revision?: string, day?: string) {
    requestedDay.current = shanghaiDay();
    // Preserve the originating button for keyboard focus while the same
    // plan recalculates. A failed current request invalidates that summary.
    if (!focus || focus.revision !== revision) onSnapshot();
    setReport(undefined);
    setFollow(undefined);
    setHoldFollowup(false);
    showCenter(0);
    const lease = request.begin();
    try {
      if (lease.userWorkspaceKey !== userWorkspaceKey || lease.workspaceKey !== workspaceKey) throw Error('工作区已切换，请关闭并重新打开复盘');
      const result = await calculateReview({ ...plan, reviewRevision: revision, asOf: day || undefined },
        { signal: lease.controller.signal, operationKey: lease.operationKey, headers });
      if (result.operation?.operationKey !== lease.operationKey || result.operation.userWorkspaceKey !== userWorkspaceKey
        || result.operation.workspaceKey !== workspaceKey) throw Error('复盘回执与当前请求或工作区不符，请重新计算。');
      if (result.review?.mode !== plan.review || (day && result.review.asOf !== day)
        || Object.keys(result.bindings ?? {}).length !== Object.keys(plan.bindings).length
        || Object.entries(plan.bindings).some(([role, key]) => result.bindings[role] !== key)) {
        throw Error('复盘回执与所选来源或日期不符，请核对方案后重新计算。');
      }
      if (!result.decision?.cards?.length) throw Error('没有返回经营指标，请核对数据源和日期后重新计算。');
      if (request.complete(lease, result.operation)) {
        setReport(result); updateFollowup(result.followup);
        if (focus?.target === 'tasks' && (!focus.revision || focus.revision === revision) && result.followup?.saved) showCenter(1);
      }
    } catch (e) {
      if (request.fail(lease, e, '复盘失败')) onSnapshot();
    }
  }
  useEffect(() => {
    if (!userWorkspaceKey || !workspaceKey) { setError('请选择用户工作区和沙盒'); return; }
    const controller = new AbortController();
    const options = { headers, signal: controller.signal };
    setError(''); setReport(undefined); setState(undefined); setAsOf(''); request.reset();
    const task = entered ? undefined : question;
    if (entered && !entered.saved) enter({ ...entered, saved: true });
    const plan = task ? Promise.resolve<Trial>({ plan: null }) : fetchReviewPlan(options);
    Promise.all([describeApparelMetrics(options), plan]).then(([spec, loaded]) => {
      if (options.signal.aborted) return;
      if (resume && !attempt) {
        onResumeHandled?.(resume);
        handledUpdate.current = updated;
        onSnapshot();
        if (loaded.invalidReason || loaded.revision !== resume.revision) {
          setError('共享方案已变化，请重新读取方案并核对来源。');
          return;
        }
        setCatalog(spec); setState(loaded); setSource(resume.source); setBinding(resume.binding);
        setMode(resume.mode); setAsOf(resume.asOf); setInputs(resume.inputs); markReturned(true);
        return;
      }
      const handoff = updated && !loaded.invalidReason && handledUpdate.current !== updated
        ? afterUpdate(payload, spec, updated, loaded.plan) : undefined;
      handledUpdate.current = updated;
      const initial = handoff?.source ?? initialSource(payload, spec, task, loaded.plan);
      const selected = rolesFor(spec, initial);
      const preset = handoff && !handoff.reuse ? null : loaded.plan;
      const bindings = loaded.invalidReason || handoff?.clear ? Object.fromEntries(selected.map(r => [r.key, ''])) : preset?.bindings ?? {};
      setCatalog(spec); setState(loaded); setSource(initial); setBinding(bindings); setMode(preset?.review ?? 'latest');
      setInputs(ruleInputs(preset?.rules));
      if (loaded.plan && !loaded.invalidReason && (!handoff || handoff.auto) && matchReportSources(payload, selected, bindings).ready) {
        void run(loaded.plan, loaded.revision);
      } else if (!task) onSnapshot();
    }).catch(e => {
      if (options.signal.aborted) return;
      if (!task) onSnapshot();
      setError(message(e));
    });
    return () => { controller.abort(); mutation.current?.abort(); };
  }, [userWorkspaceKey, workspaceKey, attempt, question, updated]);

  useEffect(() => {
    if (heading.current && !(center && report?.followup?.saved)) {
      heading.current.focus({ preventScroll: true });
      heading.current.closest('.app-modal-body')?.scrollTo(0, 0);
    }
  }, [report, error, state, running]);
  useEffect(() => {
    if (autoRefresh && requestedDay.current !== today) reload(n => n + 1);
  }, [autoRefresh, today]);

  async function promote() {
    if (!trial || !report || busy) return;
    const controller = new AbortController();
    mutation.current = controller;
    setSaving(true); transferFailed('');
    try {
      const [spec, current] = await Promise.all([
        describeApparelMetrics({ headers, signal: controller.signal }),
        readPlanAccess({ requestScope: scope, signal: controller.signal }),
      ]);
      if (controller.signal.aborted) return;
      if (!current.revision || member !== JSON.stringify([userWorkspaceKey, workspaceKey, current.memberKey, current.role])) {
        throw Error('成员或权限已变化，请刷新工作区后重新核对。');
      }
      const { next, binding: carried } = carrySources(payload, spec, source, binding, match.bindings);
      setCatalog(spec); setState(current); setSource(next); setBinding(carried);
      enter({ from: source }); setReport(undefined); setFollow(undefined); request.reset();
    } catch (e) { if (!controller.signal.aborted) transferFailed(message(e)); }
    finally { if (!controller.signal.aborted) setSaving(false); }
  }

  async function apply(impactKey: string) {
    if (!state?.revision || !confirm || busy || readOnly || trial) return;
    const controller = new AbortController();
    mutation.current = controller;
    setSaving(true);
    try {
      const updated = await saveReviewPlan({
        userWorkspaceKey, workspaceKey, revision: state.revision, plan: confirm === 'clear' ? null : draft, impactKey,
      }, { signal: controller.signal, headers: { ...headers, 'X-BI-Request-Key': createOperationKey('review-plan') } });
      if (controller.signal.aborted) return;
      setState(updated);
      if (entered) enter({ ...entered, saved: true });
      if (updated.plan) void run(updated.plan, updated.revision);
      else { setInputs({}); setReport(undefined); onSnapshot(); request.reset(); }
    } catch (e) {
      if (!controller.signal.aborted) { onSnapshot(); setError(message(e)); }
    } finally {
      if (!controller.signal.aborted) { setSaving(false); setConfirm(undefined); }
    }
  }

  const recalculate = () => void run(draft, sameTables ? state?.revision : undefined, asOf);
  const canRun = Boolean(state && match.ready && valid && !busy && !error);
  const canSave = !readOnly && !trial && !asOf && !automatic && canRun;
  const identity = payload.workspace?.name || workspaceKey;
  return <AppDialogFrame ariaLabel="日常复盘" title="日常复盘" eyebrow={(platform ? '平台交易 · ' : '出库与库存 · ') + identity}
    modalClassName="apparel-report" onClose={onClose} busy={busy} actions={<>
      {running ? <Button title={readOnly ? '停止等待后，服务器可能仍在计算' : undefined} onClick={() => void request.cancel()}>
        {readOnly ? '停止等待' : '取消计算'}</Button> :
        <Button onClick={onClose} disabled={saving}>关闭</Button>}
      {report && !error && <Button disabled={busy} onClick={() => { setReport(undefined); transferFailed(''); request.reset(); }}>调整方案</Button>}
      {report && !error && trial && <Button disabled={busy} onClick={() => void promote()}>带入日常复盘</Button>}
      {canSave && <Button onClick={() => setConfirm('save')}>{saved ? '更新方案' : '保存方案'}</Button>}
      {!error && <Button theme="solid" loading={running} disabled={!canRun} onClick={recalculate}>
        {report ? '重新计算' : '生成复盘'}
      </Button>}
    </>}>
    {!readOnly && member && <Suspense fallback={null}><ReviewReceipts member={member} scope={scope} /></Suspense>}
    {transferError && <p role="alert">{transferError}</p>}
    {error ? <div role="alert" className="apparel-alert">
      <p>{error}</p><Button onClick={() => reload(n => n + 1)}>重新读取方案</Button></div>
      : !state ? <p role="status">正在读取复盘方案…</p> : <>
        <div className="apparel-heading" tabIndex={-1} ref={heading}>
          <strong>{report ? (asOf ? '指定快照日' : periods[mode]) : '复盘期间'}</strong>
          <small>{automatic ? '已保存 · 打开时自动计算，跨日后自动更新'
            : asOf ? '仅本次回看，不修改已保存的日期规则' : '临时复盘 · 本次选择尚未保存'}</small>
        </div>
        {updated && <UpdatedTables payload={payload} keys={updated} bindings={match.bindings} />}
        {returned && !attempt && !report && <small role="status">已返回原复盘。请核对表名、原始列和两期日期，再生成复盘。</small>}
        {focus?.revision && focus.revision !== state.revision && <p role="status">复盘方案已变化，请按当前方案重新核对。</p>}
        {focus?.target === 'tasks' && !state.plan && <p role="status">当前没有已保存的复盘方案。可在「查看旧版方案」中核对历史待办。</p>}
        {(!question || entered) && <div className="review-actions"><Button size="small" disabled={busy || holdFollowup}
          onClick={() => showArchive(true)}>查看旧版方案</Button></div>}
        {report ? <>
          <SourceReadiness checks={checks} result onSource={onSource} onJobs={onJobs} onImport={onImport} />
          {planRevision && <div className="apparel-heading">
            <small>{taskSummary(snapshot?.tasks)}</small>
            <Button size="small" onClick={() => showCenter(n => n + 1)}>查看今日待办</Button>
          </div>}
          <DecisionBrief report={report} key={report.operation.operationKey} reconcile={() => openTrade(true)}
            readOnly={readOnly} sourceNames={Object.fromEntries(match.inputs.map(i => [i.key, i.selected?.name ?? '']))}
            onFollow={!trial && report.followup ? (objectKey, kind) => setFollow({ objectKey, kind }) : undefined}
            focus={origin ? (origin === 'orders' ? 'orderLines' : platform ? 'refundAmount' : 'netSalesAmount')
              : focus?.target === 'priority' && focus.revision === planRevision ? snapshot?.top.key : undefined} />
          {report.platform && <div className="review-actions">
            {match.inputs.map(i => <Button key={i.key} size="small" onClick={() => onSource(match.bindings[i.key])}>
              查看{i.name} · {i.selected?.name}
            </Button>)}
          </div>}
          {report.platform && reconcile && payload.workspace && <Suspense fallback={<p role="status">正在打开经营核对…</p>}>
            <TradeReview payload={payload} workspace={payload.workspace} readOnly={readOnly}
              initial={match.bindings} close={() => openTrade(false)} />
          </Suspense>}
          {!trial && report.followup && <Suspense fallback={null}><ReviewFollowup
            key={JSON.stringify([userWorkspaceKey, workspaceKey, report.operation.operationKey, readOnly])}
            scope={scope} name={identity} data={report.followup}
            onRequest={(key, status, action) => rememberRequest(member, key, status, action)}
            report={report} focusCenter={center} onChange={updateFollowup}
            onRefresh={() => reload(n => n + 1)} onHold={setHoldFollowup}
            revision={automatic ? state.revision : undefined} focus={follow} readOnly={readOnly || !automatic} /></Suspense>}
          {!report.platform && <ReviewResults report={report} sources={match.inputs.map(i => [i.name, i.selected?.name ?? '', report.rowCounts[i.key]])} />}
        </>
          : <>
            <OperationFeedback {...request} delayMs={0} onRetry={canRun ? recalculate : undefined} />
            {entered && !entered.saved && !trial && origin && catalog && <section className="apparel-dates" aria-label="试算转入核对">
              <strong>已带入「{sourceLabels[origin]}」的选择，尚未修改共享方案。</strong>
              {origin === 'sales' && mode === 'latest' && <p>三表按最近订单日取数，可能与试算的最近售后申请日不同。</p>}
              <p>{readOnly ? '查看者仅可临时计算。' : automatic ? '已与共享方案一致，可直接生成复盘。'
                : asOf ? '指定快照日仅供回看。清空指定日期后才可保存日期规则。' : '请核对来源、日期和规则，确认保存后才会生效。'}</p>
              {saved && <PlanDiff saved={saved} draft={draft} catalog={catalog} names={names} changes={changes} />}
            </section>}
            {!trial && state.invalidReason && <p role="alert" className="apparel-alert">{state.invalidReason}。已暂停自动复盘，请重新选择来源。</p>}
            <div className="apparel-inputs">
              {catalog && <label>业务来源
                <select disabled={busy} value={source} onChange={e => {
                  const next = e.target.value as Source;
                  setSource(next); setBinding({ ...binding, ...match.bindings }); setAsOf('');
                  if ((source === 'apparel') !== (next === 'apparel')) setInputs(ruleInputs(
                    next === 'apparel' && !state.invalidReason ? state.plan?.rules : undefined));
                  request.reset();
                }}>
                  {Object.entries(sourceLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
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
              mode === 'yesterday' ? '昨天对比前天' : '选取截至昨天的' + periods.latest + '，对比前一天'}。两期在同一次查询中计算。</small>
            <ReviewRequirements source={source} match={match} busy={busy} onSource={onSource} quick={quick} />
            <SourceReadiness checks={checks} busy={busy} error={request.status === 'failed' ? request.error : undefined}
              onSource={onSource} onJobs={onJobs} onImport={onImport} />
            {!platform && <RuleFields inputs={inputs} errors={errors} days={mode === 'last7' ? 7 : 1} disabled={busy}
              onChange={next => { setInputs(next); request.reset(); }} />}
            <ApparelSources match={match} busy={busy} onImport={onImport}
              hint={sameTables ? '已带入沙盒方案，请核对来源' : undefined}
              onSelect={(key, value) => { setBinding({ ...binding, [key]: value }); request.reset(); }} />
            <div className="apparel-heading">
              <small>{trial ? '本次分析不会修改沙盒的共享方案或跟进。' : readOnly ? '查看者可以临时调整和导出复盘。' : '保存后，沙盒成员将共享选表和日期规则。'}</small>
              <div className="review-actions">
                {saved && <Button size="small" disabled={busy} onClick={() => reload(n => n + 1)}>重新读取方案</Button>}
                {!trial && (saved || state.invalidReason) && !readOnly && <Button type="danger" size="small" disabled={busy} onClick={() => setConfirm('clear')}>清除方案</Button>}
              </div>
            </div>
          </>}
      </>}
    {confirm && state?.revision && catalog && <ReviewPlanChanges scope={scope} identity={identity}
      revision={state.revision} clear={confirm === 'clear'} saving={saving} cancel={() => setConfirm(undefined)}
      apply={key => void apply(key)} saved={saved} draft={draft} catalog={catalog} names={names} changes={changes} />}
    {archive && catalog && <Suspense fallback={<p role="status">正在打开旧版方案…</p>}>
      <ReviewArchive scope={scope} catalog={catalog} close={() => showArchive(false)} />
    </Suspense>}
  </AppDialogFrame>;
}
