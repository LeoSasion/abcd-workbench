import { isWorkspaceTableModule } from './workspaceNavigation';
import { Fragment, useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { IconDeleteStroked, IconEyeOpened, IconRefresh, IconUpload } from '@douyinfe/semi-icons';
import { formatCompactNumber } from './dashboardModel';
import { formatJobTime, jobActionLabel, jobChangedRows, jobHasFailureStatus, jobImportResult, jobIsActive, jobIsSuccessful, jobSourceLabel, jobStatusMeta, jobUniqueKeyQuality, normalizeImportConflictRule, normalizeRetryImportMode, type ImportFollowUpTarget, type ImportRetryPreset } from './importJobModel';
import type { DashboardDataPayload, ImportJobLog, ModuleImportResult } from './types';
import { useImportJobPolling } from './useImportJobPolling';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import './styles-import.css';

type JobPanelKind = 'tableImport' | 'tableFields';
export function JobsWorkspace({
  payload,
  readOnly = false,
  openPanel,
  onRetryImport,
  onDeleteJob,
  onOpenTable,
  onOpenDashboardRecommendations,
  onAskImportFollowUp,
  onRefresh,
}: {
  payload: DashboardDataPayload;
  readOnly?: boolean;
  openPanel: (kind: JobPanelKind) => void;
  onRetryImport: (preset: ImportRetryPreset) => void;
  onDeleteJob: (job: ImportJobLog) => void;
  onOpenTable: (target: ImportFollowUpTarget, panel?: JobPanelKind) => void;
  onOpenDashboardRecommendations: (target: ImportFollowUpTarget) => void;
  onAskImportFollowUp: (target: ImportFollowUpTarget) => void;
  onRefresh: (scope: WorkspaceRequestScope) => Promise<unknown>;
}) {
  const jobs = useImportJobPolling(payload.config.importJobs, onRefresh);
  const [jobStatusFilter, setJobStatusFilter] = useState<'all' | 'success' | 'active' | 'preview' | 'failed'>('all');
  const [jobTableFilter, setJobTableFilter] = useState('all');
  const [jobSearch, setJobSearch] = useState('');
  const [expandedJobKey, setExpandedJobKey] = useState('');
  const tableOptions = useMemo(() => [
    { label: '全部数据源', value: 'all' },
    ...payload.config.navigation
      .filter(isWorkspaceTableModule)
      .map((module) => ({ label: module.name, value: module.tableKey })),
  ], [payload.config.navigation]);
  const filteredJobs = useMemo(() => {
    const keyword = jobSearch.trim().toLowerCase();
    return jobs.filter((job) => {
      if (jobStatusFilter === 'success' && !jobIsSuccessful(job)) return false;
      if (jobStatusFilter === 'active' && !jobIsActive(job)) return false;
      if (jobStatusFilter === 'preview' && job.status !== 'preview-ready') return false;
      if (jobStatusFilter === 'failed' && !jobHasFailureStatus(job)) return false;
      if (jobTableFilter !== 'all' && job.tableKey !== jobTableFilter) return false;
      if (!keyword) return true;
      const haystack = [
        job.filename,
        job.tableName,
        job.tableKey,
        job.moduleKey,
        jobActionLabel(job.action),
        jobStatusMeta(job.status).label,
        jobSourceLabel(job.source),
        job.errorMessage,
        job.error?.message,
        ...(job.uniqueFields ?? []),
      ].join(' ').toLowerCase();
      return haystack.includes(keyword);
    });
  }, [jobSearch, jobStatusFilter, jobTableFilter, jobs]);
  const successCount = jobs.filter(jobIsSuccessful).length;
  const activeCount = jobs.filter(jobIsActive).length;
  const failedCount = jobs.filter(jobHasFailureStatus).length;
  const importedRows = jobs.reduce((sum, job) => sum + Number(job.importedRows ?? jobImportResult(job)?.importedRows ?? 0), 0);
  const changedRows = jobs.reduce((sum, job) => sum + jobChangedRows(job), 0);
  const filteredImportedRows = filteredJobs.reduce((sum, job) => sum + Number(job.importedRows ?? jobImportResult(job)?.importedRows ?? 0), 0);
  const latestJob = jobs[0];
  const filterDirty = jobStatusFilter !== 'all' || jobTableFilter !== 'all' || Boolean(jobSearch.trim());
  function refreshNow() {
    const scope = getPayloadRequestScope(payload);
    if (!scope) return;
    void Promise.resolve().then(() => {
      if (isCurrentWorkspaceRequestScope(scope)) return onRefresh(scope);
    }).catch(() => undefined);
  }
  // A newly published payload already carries its task list.
  useEffect(() => {
    refreshNow();
  }, [onRefresh]);
  return (
    <section className="jobs-workspace">
      <div className="workspace-toolbar data-workspace-header jobs-page-header">
        <div className="toolbar-title">
          <span>任务</span>
          <h1>导入记录</h1>
          <p>查看导入结果，优先处理失败或质量异常，再进入数据源继续配置。</p>
        </div>
        <div className="toolbar-actions">
          <Button icon={<IconRefresh aria-hidden="true" />} onClick={refreshNow}>刷新</Button>
          {!readOnly && <Button icon={<IconUpload aria-hidden="true" />} theme="solid" onClick={() => openPanel('tableImport')}>导入数据源</Button>}
        </div>
      </div>
      <div className="data-summary-strip job-summary-strip" aria-label="导入任务概况">
        <div className={failedCount ? 'danger' : 'success'}>
          <span>运行状态</span>
          <strong>{failedCount ? `${formatCompactNumber(failedCount)} 个失败` : activeCount ? `${formatCompactNumber(activeCount)} 个运行中` : '全部正常'}</strong>
          <em>{formatCompactNumber(jobs.length)} 条持久记录</em>
        </div>
        <div><span>成功</span><strong>{formatCompactNumber(successCount)}</strong><em>任务</em></div>
        <div><span>读取</span><strong>{formatCompactNumber(importedRows)}</strong><em>行</em></div>
        <div><span>写入影响</span><strong>{formatCompactNumber(changedRows)}</strong><em>行</em></div>
        <div className="job-latest-context">
          <span>最近任务</span>
          <strong>{latestJob ? formatJobTime(latestJob.createdAt) : '暂无记录'}</strong>
          <em>{latestJob ? `${jobActionLabel(latestJob.action)} · ${latestJob.filename || latestJob.tableName}` : '导入后自动生成记录'}</em>
        </div>
      </div>
      <div className="job-log-filters">
        <div>
          <strong>任务筛选</strong>
          <span>{formatCompactNumber(filteredJobs.length)} / {formatCompactNumber(jobs.length)} 条 · 读取 {formatCompactNumber(filteredImportedRows)} 行</span>
        </div>
        <Select
          className="job-status-filter-control"
          value={jobStatusFilter}
          optionList={[
            { label: '全部状态', value: 'all' },
            { label: '成功', value: 'success' },
            { label: '运行中', value: 'active' },
            { label: '预演就绪', value: 'preview' },
            { label: '失败', value: 'failed' },
          ]}
          onChange={(value) => setJobStatusFilter(String(value) as 'all' | 'success' | 'active' | 'preview' | 'failed')}
        />
        <Select
          className="job-table-filter-control"
          value={jobTableFilter}
          optionList={tableOptions}
          onChange={(value) => setJobTableFilter(String(value))}
        />
        <Input
          value={jobSearch}
          onChange={setJobSearch}
          showClear
          prefix="搜索"
          placeholder="文件、表名、错误原因"
        />
        <Button
          disabled={!filterDirty}
          onClick={() => {
            setJobStatusFilter('all');
            setJobTableFilter('all');
            setJobSearch('');
          }}
        >
          清空条件
        </Button>
      </div>
      {filteredJobs.length ? (
        <div className="job-log-table">
          <div className="job-log-row head">
            <span>时间</span>
            <span>文件 / 数据表</span>
            <span>动作</span>
            <span>结果</span>
            <span>行数变化</span>
            <span>操作</span>
          </div>
          {filteredJobs.map((job) => {
            const status = jobStatusMeta(job.status);
            const durableResult = jobImportResult(job);
            const errorMessage = job.errorMessage || job.error?.message || '';
            const displayFilename = job.filename || durableResult?.filename || '未记录文件名';
            const displayTableName = job.tableName || durableResult?.tableName || job.tableKey || '未绑定数据表';
            const retryMode = normalizeRetryImportMode(job.action);
            const { requestScope } = job;
            const canResumeSealedPreview = job.status === 'preview-ready'
              && Boolean(job.planDigest && requestScope?.userWorkspaceKey && requestScope.workspaceKey);
            const canRetry = retryMode
              && (retryMode === 'create' || job.tableKey)
              && (job.status !== 'preview-ready' || canResumeSealedPreview);
            const uniqueQuality = jobUniqueKeyQuality(job);
            const hasUniqueQualityHint = Boolean(
              job.uniqueFields?.length
              && (uniqueQuality.duplicateRows || uniqueQuality.emptyRows || uniqueQuality.partialEmptyRows),
            );
            const postImport = durableResult?.postImportRecommendations as ModuleImportResult['postImportRecommendations'] | undefined;
            const followUpTarget: ImportFollowUpTarget = {
              tableKey: job.tableKey || durableResult?.tableKey || '',
              moduleKey: job.moduleKey || durableResult?.moduleKey,
              tableName: job.tableName || durableResult?.tableName,
              filename: job.filename,
              postImport,
            };
            const expanded = expandedJobKey === job.jobKey;
            return (
              <Fragment key={job.jobKey}>
                <div className={jobHasFailureStatus(job) ? 'job-log-row failed' : 'job-log-row'}>
                  <span>{formatJobTime(job.createdAt)}</span>
                  <span>
                    <strong title={displayFilename}>{displayFilename}</strong>
                    <em title={`${displayTableName} · ${jobSourceLabel(job.source)}`}>{displayTableName} · {jobSourceLabel(job.source)}</em>
                  </span>
                  <span>
                    <strong>{jobActionLabel(job.action)}</strong>
                    <em>{job.uniqueFields?.length ? `${job.uniqueFields.length} 个唯一键字段` : '未设置唯一键'}</em>
                  </span>
                  <span>
                    <Tag color={status.color}>{status.label}</Tag>
                    {jobIsActive(job) && job.message && <em>{job.message}</em>}
                    {errorMessage && <em className="job-error">{errorMessage}</em>}
                  </span>
                  <span>
                    <strong>导入 {formatCompactNumber(Number(job.importedRows ?? durableResult?.importedRows ?? 0))}</strong>
                    <em>新增 {formatCompactNumber(Number(job.insertedRows ?? durableResult?.insertedRows ?? 0))} · 覆盖 {formatCompactNumber(Number(job.overwrittenRows ?? durableResult?.overwrittenRows ?? 0))} · 跳过 {formatCompactNumber(Number(job.skippedRows ?? durableResult?.skippedRows ?? 0))}</em>
                  </span>
                  <span className="job-log-actions">
                    <Button
                      size="small"
                      theme="borderless"
                      icon={<IconEyeOpened aria-hidden="true" />}
                      type={jobIsSuccessful(job) ? 'tertiary' : 'primary'}
                      aria-expanded={expanded}
                      aria-controls={`job-detail-${job.jobKey}`}
                      onClick={() => setExpandedJobKey((current) => current === job.jobKey ? '' : job.jobKey)}
                    >
                      {expanded ? '收起' : '详情'}
                    </Button>
                    {!readOnly && <>
                    {canRetry && <Button
                      size="small"
                      icon={<IconRefresh aria-hidden="true" />}
                      onClick={() => onRetryImport({
                        source: 'job',
                        jobKey: job.jobKey,
                        requestScope,
                        resumeSealedPreview: canResumeSealedPreview,
                        planDigest: canResumeSealedPreview ? job.planDigest : undefined,
                        filename: job.filename,
                        tableKey: job.tableKey,
                        tableName: job.tableName,
                        mode: retryMode,
                        uniqueFields: job.uniqueFields ?? [],
                        conflictRule: normalizeImportConflictRule(job.conflictRule),
                      })}
                    >
                      {canResumeSealedPreview ? '继续确认' : '重试'}
                    </Button>}
                    <Button
                      size="small"
                      type="danger"
                      theme="borderless"
                      icon={<IconDeleteStroked aria-hidden="true" />}
                      aria-label={`删除任务记录：${job.filename || job.tableName || job.jobKey}`}
                      title="删除任务记录"
                      onClick={() => onDeleteJob(job)}
                    />
                    </>}
                  </span>
                </div>
                {expanded && (
                  <div className="job-log-detail" id={`job-detail-${job.jobKey}`}>
                    <div>
                      <span>唯一键</span>
                      <strong>{job.uniqueFields?.length ? job.uniqueFields.join('、') : '未设置唯一键'}</strong>
                    </div>
                    <div>
                      <span>质量检查</span>
                      <strong className={hasUniqueQualityHint && (uniqueQuality.emptyRows || uniqueQuality.duplicateRows) ? 'warning' : ''}>
                        {hasUniqueQualityHint
                          ? uniqueQuality.legacyStats
                            ? `旧版空键 ${formatCompactNumber(uniqueQuality.emptyRows)} · 重复键 ${formatCompactNumber(uniqueQuality.duplicateRows)}`
                            : `重复键 ${formatCompactNumber(uniqueQuality.duplicateRows)} · 整组空键 ${formatCompactNumber(uniqueQuality.emptyRows)} · 部分空字段 ${formatCompactNumber(uniqueQuality.partialEmptyRows)}`
                          : '未发现已记录的键质量异常'}
                      </strong>
                    </div>
                    <div>
                      <span>导入后识别</span>
                      <strong>{postImport
                        ? `语义 ${formatCompactNumber(postImport.semanticFields)} · 指标 ${formatCompactNumber(postImport.metrics)} · 口径草案 ${formatCompactNumber(postImport.calculatedFieldDrafts?.length ?? 0)} · 索引建议 ${formatCompactNumber(postImport.indexRecommendations?.length ?? 0)} · 字段画像/关系候选按需分析`
                        : '无附加识别结果'}</strong>
                    </div>
                    <div>
                      <span>持久任务</span>
                      <strong>{job.jobKey}{job.stage ? ` · ${jobStatusMeta(job.stage).label}` : ''}</strong>
                    </div>
                    {job.planDigest && <div><span>预演摘要</span><strong>{job.planDigest}</strong></div>}
                    {errorMessage && <div className="danger"><span>失败原因</span><strong>{errorMessage}</strong></div>}
                    {jobIsSuccessful(job) && (job.tableKey || durableResult?.tableKey) && !readOnly && (
                      <div className="job-followup-actions">
                        <span>继续处理</span>
                        <div>
                          <Button size="small" onClick={() => onOpenTable(followUpTarget, 'tableFields')}>字段设置</Button>
                          <Button size="small" onClick={() => onOpenDashboardRecommendations(followUpTarget)}>图表推荐</Button>
                          <Button size="small" theme="solid" onClick={() => onAskImportFollowUp(followUpTarget)}>问 AI</Button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </Fragment>
            );
          })}
        </div>
      ) : (
        <div className="jobs-empty">
          <Empty
            title={jobs.length ? '没有匹配任务' : '暂无导入历史'}
            description={jobs.length ? '请清空条件，或更换状态、数据源和关键词。' : '从“导入数据源”上传 CSV 或 Excel 工作簿后，这里会自动显示导入结果和失败原因。'}
          />
          {jobs.length ? (
            <Button onClick={() => {
              setJobStatusFilter('all');
              setJobTableFilter('all');
              setJobSearch('');
            }}>清空条件</Button>
          ) : !readOnly ? (
            <Button icon={<IconUpload aria-hidden="true" />} theme="solid" onClick={() => openPanel('tableImport')}>导入数据源</Button>
          ) : null}
        </div>
      )}
    </section>
  );
}
