import { useStudio } from './InterfaceMode';
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { formatCompactNumber } from './dashboardModel';
import { manageableCalculatedFields } from './formulaManagementModel';
import { jobImportResult, jobIsSuccessful, type BatchTarget, type ImportFollowUpTarget } from './importJobModel';
import { buildRelationshipGraphEdges } from './metadataImpact';
import type { DashboardDataPayload } from './types';
import { WorkspaceContextStrip } from './WorkspaceContextStrip';
import type { LastReport } from './apparelApi';
import type { ReviewQuestion } from './ReviewQuestions';
import type { ReviewDraft } from './DailyReview';
import type { Lookup } from './ReviewLookup';
import { DailyWorkbench, type ReviewFocus, type ReviewSnapshot } from './DailyWorkbench';
import { dashboardDataRevision } from './dashboardMetricValue';
import { isWorkspaceTableModule, type Area, type OpenAsset, type PanelKind } from './workspaceNavigation';

const StudioWorkflow = lazy(() => import('./studio/StudioWorkflow'));
const ApparelReport = lazy(() => import('./ApparelReport'));
const DailyReview = lazy(() => import('./DailyReview'));
const ReviewLookup = lazy(() => import('./ReviewLookup'));
const ReviewReceipts = lazy(() => import('./ReviewReceipts'));
type UpdateRequest = { userWorkspaceKey: string; workspaceKey: string; tableKeys: string[] };
type ReportKind = 'manual' | 'daily' | ReviewQuestion;

export function WorkflowWorkspace({
  payload, openAsset, onBatch,
  lastReport, onReport, reviewRequest, onReviewHandled, reviewMember,
  readOnly = false,
  onNavigate,
  openPanel,
  onOpenTable,
  onOpenRelationshipsForTable,
  onOpenDashboardRecommendations,
  onAskImportFollowUp,
}: {
  payload: DashboardDataPayload;
  openAsset: OpenAsset;
  onBatch: (target: BatchTarget) => void;
  lastReport?: LastReport;
  reviewRequest?: UpdateRequest;
  reviewMember: string;
  onReviewHandled?: () => void;
  onReport: (input: LastReport) => void;
  readOnly?: boolean;
  onNavigate: (area: Area) => void;
  openPanel: (kind: Exclude<PanelKind, null>) => void;
  onOpenTable: (target: ImportFollowUpTarget, panel?: Exclude<PanelKind, null>) => void;
  onOpenRelationshipsForTable: (target: ImportFollowUpTarget) => void;
  onOpenDashboardRecommendations: (target: ImportFollowUpTarget) => void;
  onAskImportFollowUp: (target: ImportFollowUpTarget) => void;
}) {
  const studio = useStudio();
  const tableModules = payload.config.navigation.filter(isWorkspaceTableModule);
  const semanticCount = payload.config.fieldSemantics?.length ?? 0;
  const metricCount = payload.config.metricDefinitions?.length ?? 0;
  const calculatedCount = manageableCalculatedFields(payload.config.calculatedFields).filter((item) => item.enabled !== false).length;
  const relationCount = payload.config.relationships?.length ?? 0;
  const relationRecommendationCount = payload.summary.relationshipRecommendations
    ?? buildRelationshipGraphEdges(payload).filter((edge) => !edge.saved).length;
  const viewCount = payload.config.tableViews.length;
  const dashboardCount = payload.config.dashboards.length;
  const widgetCount = payload.config.dashboardModules.length;
  const revision = useMemo(() => dashboardDataRevision(payload), [payload]);
  const [snapshot, setSnapshot] = useState<ReviewSnapshot>();
  const [stale, markStale] = useState<string>();
  const [screen, open] = useState<{ kind: ReportKind; focus?: ReviewFocus; updated?: string[];
    resume?: ReviewDraft; paused?: boolean }>();
  const [lookup, inspectOriginal] = useState<Lookup>();
  const report = screen?.paused ? undefined : screen?.kind;
  const setReport = (kind: ReportKind) => open({ kind });
  const handled = useRef<UpdateRequest>();
  useEffect(() => {
    if (!reviewRequest || handled.current === reviewRequest) return;
    handled.current = reviewRequest;
    const { userWorkspaceKey, workspaceKey, tableKeys } = reviewRequest;
    if (userWorkspaceKey && workspaceKey && userWorkspaceKey === payload.workspace?.userWorkspaceKey
      && workspaceKey === payload.workspace.key && tableKeys.length) {
      const updated = [...new Set(tableKeys)];
      open(current => current?.paused ? { ...current, paused: false, updated } : { kind: 'daily', updated });
    }
    onReviewHandled?.();
  }, [reviewRequest, payload.workspace, onReviewHandled]);
  const closeReport = () => open(undefined);
  const checkJobs = (table: string, job: string, batch?: boolean, resume?: ReviewDraft) =>
    inspectOriginal({ table, job, locate: batch && !readOnly && reviewMember ? batchKey => {
      inspectOriginal(undefined);
      if (report) open({ kind: report, resume, paused: true });
      onBatch({ table, job, batchKey, member: reviewMember });
    } : undefined });
  const importSource = readOnly ? undefined : () => { closeReport(); openPanel('tableImport'); };
  const inspect = (key: string) => {
    const table = tableModules.find(t => t.tableKey === key);
    if (!table) return;
    closeReport();
    onOpenTable({ tableKey: key, moduleKey: table.moduleKey, tableName: table.name }, readOnly ? undefined : 'tableFields');
  };
  const latestJob = payload.config.importJobs?.find(job =>
    jobIsSuccessful(job) && tableModules.some(item => item.tableKey === job.tableKey));
  const latestPostImport = latestJob ? jobImportResult(latestJob)?.postImportRecommendations : undefined;
  const latestJobModule = tableModules.find(module => module.tableKey === latestJob?.tableKey);
  const latestFollowUpTarget: ImportFollowUpTarget | null = latestJob && latestJobModule
    ? {
        tableKey: latestJob.tableKey,
        moduleKey: latestJobModule.moduleKey,
        tableName: latestJobModule.name,
        filename: latestJob.filename,
        postImport: latestPostImport,
      }
    : null;
  const steps = [
    {
      title: '导入数据',
      status: tableModules.length ? `${tableModules.length} 个数据源` : '未导入',
      description: latestJob
        ? `最近导入：${latestJob.tableName || latestJob.filename || latestJob.tableKey || '导入任务'}`
        : '从 CSV 或 Excel 工作簿建立本地数据源。',
      primary: '导入数据',
      onPrimary: () => openPanel('tableImport'),
      tone: tableModules.length ? 'done' : 'next',
      writePrimary: true,
    },
    {
      title: '理解字段',
      status: semanticCount ? `${semanticCount} 个字段语义` : '待识别',
      description: '识别时间、金额、分类、编号和状态字段，让后续推荐更准确。',
      primary: '查看字段',
      onPrimary: () => openPanel('tableFields'),
      tone: semanticCount ? 'done' : 'next',
      writePrimary: true,
    },
    {
      title: '建立口径',
      status: `${calculatedCount} 个附加字段 · ${metricCount} 个指标`,
      description: '把派生字段、业务指标和命名规则沉淀为可复用口径。',
      primary: '口径管理',
      onPrimary: () => openPanel('extensionFields'),
      tone: calculatedCount || metricCount ? 'done' : 'next',
      writePrimary: true,
    },
    {
      title: '建立关联',
      status: relationCount ? `${relationCount} 条已保存关系` : relationRecommendationCount ? `${relationRecommendationCount} 条候选` : '待手动推荐',
      description: '按需点击推荐关系，排除已保存映射后再确认跨表关系和重合质量。',
      primary: '打开关联图',
      onPrimary: () => onNavigate('connectors'),
      tone: relationCount ? 'done' : relationRecommendationCount ? 'next' : 'quiet',
    },
    {
      title: '保存视图',
      status: `${viewCount} 个视图`,
      description: '把常用字段、筛选、排序和搜索条件保存成可复用分析视图。',
      primary: '查看视图',
      onPrimary: () => onNavigate('views'),
      tone: viewCount ? 'done' : 'quiet',
    },
    {
      title: '生成看板',
      status: `${dashboardCount} 个仪表盘 · ${widgetCount} 个组件`,
      description: '把指标卡、趋势图、排行榜和文本结论组合成经营看板。',
      primary: '打开仪表盘',
      onPrimary: () => onNavigate('dashboards'),
      tone: widgetCount ? 'done' : 'next',
    },
    {
      title: 'AI 辅助优化',
      status: payload.config.llmStatus?.configured ? '已配置模型' : '未配置模型',
      description: '让 AI 根据问题生成可确认的看板、关系和口径草案。',
      primary: '打开 AI 助手',
      onPrimary: () => openPanel('agentAsk'),
      tone: payload.config.llmStatus?.configured ? 'done' : 'quiet',
    },
  ];
  const nextStep = steps.find((step) => step.tone === 'next' && (!readOnly || !step.writePrimary));
  const guidance = (
    <div className="workflow-hero">
      <div>
        <strong>{nextStep?.title ?? '继续使用已有资产'}</strong>
        <p>{nextStep?.description ?? '打开看板继续分析，或从完整流程进入需要维护的资产。'}</p>
      </div>
      <div className="workflow-hero-actions">
        <Button theme="solid" onClick={nextStep?.onPrimary ?? (() => onNavigate(widgetCount ? 'dashboards' : 'sources'))}>{nextStep?.primary ?? (widgetCount ? '打开仪表盘' : '查看数据源')}</Button>
      </div>
    </div>
  );
  return (
    <section className="workflow-workspace">
      <div className="workspace-toolbar">
        <div className="toolbar-title">
          <span>工作流</span>
          <h1>经营工作台</h1>
        </div>
        <div className="toolbar-actions">
          {screen?.paused && <Button onClick={() => open({ ...screen, paused: false })}>返回原复盘</Button>}
          <Button onClick={() => setReport('manual')}>服装经营分析</Button>
          <Button theme={tableModules.length ? 'solid' : undefined} onClick={() => setReport('daily')}>日常复盘</Button>
        </div>
      </div>
      {report && <Suspense fallback={<span role="status">正在加载经营分析…</span>}>
        {report !== 'manual'
          ? <DailyReview stale={stale} key={revision} payload={payload} readOnly={readOnly} onClose={closeReport} member={reviewMember}
            dataRevision={revision} onSnapshot={setSnapshot} focus={screen?.focus} updated={screen?.updated} onJobs={checkJobs}
            question={report === 'daily' ? undefined : report} onSource={table => inspectOriginal({ table })}
            resume={screen?.resume}
            onResumeHandled={draft => open(current => current?.resume === draft ? { ...current, resume: undefined } : current)}
            onImport={readOnly ? undefined : resume => {
              open({ kind: report, resume, paused: true });
              openPanel('tableImport');
            }} />
          : <ApparelReport key={revision} payload={payload} readOnly={readOnly}
            onImport={importSource} lastReport={lastReport} onReport={onReport} onClose={closeReport} />}
      </Suspense>}
      {lookup && <Suspense fallback={<span role="status">正在核对原始记录…</span>}>
        <ReviewLookup payload={payload} lookup={lookup} close={() => inspectOriginal(undefined)} inReview={!!report} />
      </Suspense>}
      <WorkspaceContextStrip
        className="workflow-context-strip"
        ariaLabel="工作流摘要"
        summary={[
          { label: '数据源', value: tableModules.length },
          { label: '已保存关系', value: relationCount },
          { label: '关联建议', value: relationRecommendationCount },
          { label: '保存视图', value: viewCount },
          { label: '仪表盘', value: dashboardCount },
        ]}
      >
        <div className="workflow-hero-actions" role="group" aria-label="从经营问题开始">
          <Button size="small" onClick={() => setReport('orders')}>订单量怎么变了？</Button>
          <Button size="small" onClick={() => setReport('sales')}>哪些商品在退款？</Button>
          <Button size="small" onClick={() => setReport('apparel')}>净销售额为什么变了？</Button>
        </div>
      </WorkspaceContextStrip>
      {!report && !readOnly && reviewMember && payload.workspace && <Suspense fallback={null}>
        <ReviewReceipts member={reviewMember} scope={{ userWorkspaceKey: payload.workspace.userWorkspaceKey, workspaceKey: payload.workspace.key }} />
      </Suspense>}
      <DailyWorkbench onStale={markStale} payload={payload} dataRevision={revision} snapshot={snapshot}
        onSource={inspect} onImport={importSource} onJobs={checkJobs} onReview={focus => open({ kind: 'daily', focus })} />
      {studio && <Suspense fallback={null}>
        <StudioWorkflow payload={payload} openAsset={openAsset} openTable={onOpenTable}
          onReview={() => setReport('daily')} navigate={onNavigate} />
      </Suspense>}
      {latestFollowUpTarget && (
        <div className="workflow-followup-card">
          <div className="workflow-followup-copy">
            <span>导入后跟进</span>
            <strong>{latestFollowUpTarget.tableName || latestFollowUpTarget.filename || latestFollowUpTarget.tableKey}</strong>
            <p>最近成功导入 {formatCompactNumber(latestJob?.importedRows ?? 0)} 行，可检查字段或继续维护关联资产。</p>
          </div>
          <div className="workflow-followup-stats">
            <Tag className="bi-info-tag">语义 {formatCompactNumber(latestPostImport?.semanticFields ?? semanticCount)}</Tag>
            <Tag className="bi-info-tag">指标 {formatCompactNumber(latestPostImport?.metrics ?? metricCount)}</Tag>
            <Tag className="bi-info-tag">索引建议 {formatCompactNumber(latestPostImport?.indexRecommendations?.length ?? 0)}</Tag>
            <Tag className="bi-info-tag">关系建议 {formatCompactNumber(relationRecommendationCount)}</Tag>
          </div>
          <div className="workflow-followup-actions">
            <Button size="small" onClick={() => onOpenTable(latestFollowUpTarget, readOnly ? undefined : 'tableFields')}>{readOnly ? '查看数据源' : '检查字段'}</Button>
            <Button size="small" onClick={() => onOpenRelationshipsForTable(latestFollowUpTarget)}>查看关联</Button>
            {!readOnly && <Button size="small" onClick={() => onOpenDashboardRecommendations(latestFollowUpTarget)}>推荐看板</Button>}
            <Button size="small" theme="solid" onClick={() => onAskImportFollowUp(latestFollowUpTarget)}>让 AI 继续</Button>
          </div>
        </div>
      )}
      <details className="workflow-process-disclosure">
        <summary>完整分析流程 · 7 个阶段</summary>
      {guidance}
      <div className="workflow-steps">
        {steps.map((step, index) => (
          <article key={step.title} className={`workflow-step ${step.tone}`}>
            <div className="workflow-step-head">
              <span>0{index + 1}</span>
              <Tag className="bi-info-tag">{step.status}</Tag>
            </div>
            <strong>{step.title}</strong>
            <p>{step.description}</p>
            <div className="workflow-step-actions">
              <Button size="small" onClick={readOnly && step.writePrimary ? () => onNavigate('sources') : step.onPrimary}>{readOnly && step.writePrimary ? '查看数据源' : step.primary}</Button>
            </div>
          </article>
        ))}
      </div>
      </details>
    </section>
  );
}
