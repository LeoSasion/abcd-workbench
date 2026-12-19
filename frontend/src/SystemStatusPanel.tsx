import { useCallback, useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconRefresh } from '@douyinfe/semi-icons';

import { fetchSystemStatus } from './systemApi';
import { previewRelationship, saveRelationship } from './relationshipApi';
import { getWidgetTypeLabel } from './chartCapabilities';
import { findTableModule, formatCompactNumber } from './dashboardModel';
import { getRelationshipValidationIssues } from './relationshipValidation';
import type { DashboardDataPayload, DashboardWidgetRelationshipQuery, SystemStatusReport, WorkspaceMemberRole } from './types';
import { relationshipJoinTypeLabel } from './relationshipModel';
import { useLatestRequest } from './useLatestRequest';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type RelationshipCandidate = {
  moduleKey: string;
  title: string;
  relationship: DashboardWidgetRelationshipQuery;
  existing: boolean;
};

function relationshipMappingKey({
  leftTableKey, rightTableKey, joinType, fieldMappings,
}: Pick<DashboardWidgetRelationshipQuery, 'leftTableKey' | 'rightTableKey' | 'joinType' | 'fieldMappings'>) {
  return JSON.stringify({ leftTableKey, rightTableKey, joinType, fieldMappings });
}

export function SystemStatusPanel({
  payload,
  memberRole,
  onConfigApplied,
}: {
  payload: DashboardDataPayload;
  memberRole: WorkspaceMemberRole;
  onConfigApplied: (data: DashboardDataPayload) => void;
}) {
  const [latestReport, setReport] = useState<SystemStatusReport | null>(null);
  const report = latestReport?.workspace?.userWorkspaceKey === payload.workspace?.userWorkspaceKey
    && latestReport?.workspace?.key === payload.workspace?.key ? latestReport : null;
  const [busy, setBusy] = useState(false);
  const [relationshipSavingKey, setRelationshipSavingKey] = useState('');
  const statusRequest = useLatestRequest();
  const { userWorkspaceKey, workspaceKey } = getPayloadRequestScope(payload) ?? {};
  const relationshipRequest = useMetadataActionChannel(() => setRelationshipSavingKey(''));

  const loadStatus = useCallback(async () => {
    if (!userWorkspaceKey || !workspaceKey) return;
    const lease = statusRequest.begin();
    setBusy(true);
    try {
      const nextReport = await fetchSystemStatus({ signal: lease.controller.signal, requestScope: { userWorkspaceKey, workspaceKey } });
      if (statusRequest.isCurrent(lease)) setReport(nextReport);
    } catch (error) {
      if (statusRequest.isCurrent(lease)) Toast.error(error instanceof Error ? error.message : '系统体检失败');
    } finally {
      if (statusRequest.isCurrent(lease)) setBusy(false);
      statusRequest.finish(lease);
    }
  }, [statusRequest.begin, statusRequest.finish, statusRequest.isCurrent, userWorkspaceKey, workspaceKey]);

  useEffect(() => {
    void loadStatus();
    return statusRequest.cancel;
  }, [loadStatus, statusRequest.cancel, payload.workspace?.userWorkspaceKey, payload.workspace?.key]);

  const { dashboardModules, relationships } = payload.config;
  const showCandidates = Boolean(report);
  const relationCandidates = useMemo(() => {
    if (!showCandidates) return [];
    let saved: Set<string> | undefined;
    const candidates: RelationshipCandidate[] = [];
    for (const module of dashboardModules) {
      const relationship = module.config?.relationship as DashboardWidgetRelationshipQuery | undefined;
      const fieldMappings = Array.isArray(relationship?.fieldMappings) ? relationship.fieldMappings : [];
      if (
        module.config?.dataMode !== 'relationship'
        || !relationship
        || !relationship.leftTableKey
        || !relationship.rightTableKey
        || !fieldMappings.length
      ) continue;
      saved ??= new Set(relationships.map(relationshipMappingKey));
      candidates.push({
        moduleKey: module.moduleKey,
        title: module.title,
        relationship,
        existing: saved.has(relationshipMappingKey(relationship)),
      });
    }
    return candidates;
  }, [dashboardModules, relationships, showCandidates]);

  const summaryItems = report ? [
    { label: '数据源', value: report.summary.tables, hint: `${formatCompactNumber(report.summary.totalRows)} 行` },
    { label: '业务字段', value: report.summary.totalColumns, hint: `${report.summary.views} 个视图` },
    { label: '仪表盘', value: report.summary.dashboards, hint: `${report.summary.widgets} 个组件` },
    { label: '筛选规则', value: report.summary.dashboardFilters, hint: '筛选中心' },
    { label: '关联配置', value: report.summary.savedRelationships, hint: `${report.summary.relationshipWidgets} 个关联组件 · ${report.summary.relationshipRecommendations ?? 0} 个建议` },
    { label: '导入任务', value: report.summary.importJobs, hint: `${report.summary.failedImportJobs} 个失败` },
    { label: '语义字段', value: report.summary.semanticFields ?? 0, hint: `${report.summary.metrics ?? 0} 个指标` },
    { label: '性能准备', value: report.summary.indexRecommendations ?? 0, hint: report.summary.llmConfigured ? 'LLM 已配置' : 'LLM 未配置' },
    { label: '查询诊断', value: report.queryDiagnostics?.recent.length ?? 0, hint: `${report.queryDiagnostics?.slow ?? 0} 慢 · ${(report.queryDiagnostics?.failed ?? 0) + (report.queryDiagnostics?.canceled ?? 0) + (report.queryDiagnostics?.timedOut ?? 0)} 异常` },
    { label: 'AI 任务', value: report.agentRuns?.total ?? 0, hint: `${report.agentRuns?.active ?? 0} 运行中 · ${report.agentRuns?.failed ?? 0} 失败` },
  ] : [];
  const dataModeLabel: Record<string, string> = { table: '数据表', view: '保存视图', relationship: '跨表关系' };
  const roleLabel: Record<string, string> = {
    time: '时间字段', measure: '数值字段', dimension: '分类字段', identifier: '编号字段', status: '状态字段', text: '文本字段',
  };

  function saveRelationshipFromWidget(candidate: RelationshipCandidate) {
    const { leftTableKey, rightTableKey, fieldMappings, relationFilters, preAggregation, joinType } = candidate.relationship;
    const leftName = findTableModule(payload, leftTableKey)?.name ?? leftTableKey;
    const rightName = findTableModule(payload, rightTableKey)?.name ?? rightTableKey;
    const name = `${leftName}-${rightName}关系`;
    const proposed = { name, leftTableKey, rightTableKey, fieldMappings, relationFilters, preAggregation, joinType, enabled: true };
    return relationshipRequest.run(
      getPayloadRequestScope(payload),
      async (options) => {
        const { relationshipPreview } = await previewRelationship({ ...proposed, limit: 20 }, options);
        if (options.signal.aborted || !isCurrentWorkspaceRequestScope(options.requestScope)) return;
        const metrics = relationshipPreview.metrics;
        const previewIssues = getRelationshipValidationIssues(metrics);
        if (previewIssues.length) throw new Error(`关系预览未通过复用验证：${previewIssues.join('；')}`);
        return saveRelationship({
          ...proposed, validation: { status: 'validated', validatedAt: new Date().toISOString(), metrics },
        }, options);
      },
      (nextPayload) => {
        if (!nextPayload) return;
        onConfigApplied(nextPayload);
        const mappings = fieldMappings.map((item) => `${item.leftField} = ${item.rightField}`).join('；');
        Toast.success(`已保存关联“${name}”：${mappings}`);
        void loadStatus();
      },
      '保存关系配置失败',
      (saving) => setRelationshipSavingKey(saving ? candidate.moduleKey : ''),
    );
  }

  return (
    <div className="sheet-stack system-status-panel">
      {busy && !report ? (
        <div className="status-loading"><span>正在读取系统状态...</span></div>
      ) : report ? (
        <>
          <div className={report.health.ok ? 'status-hero ok' : 'status-hero danger'}>
            <div>
              <span>{report.health.ok ? '配置健康' : '发现配置问题'}</span>
              <strong>{report.health.ok ? '当前配置通过检查' : `${report.health.errorCount} 个错误需要处理`}</strong>
              <em>工作区：{report.workspace?.name ?? '当前工作区'} · 生成时间：{report.generatedAt}</em>
            </div>
            <Tag color={report.health.ok ? 'green' : 'red'}>{report.health.ok ? 'OK' : '异常'}</Tag>
          </div>
          <div role="status" className="status-section">
            <div className="status-section-head">
              <strong>当前沙盒待修复变更</strong>
              <Tag color={report.summary.pendingRepairs === 0 ? 'green' : 'orange'}>
                {report.summary.pendingRepairs == null ? '暂时无法读取' : `${report.summary.pendingRepairs} 项`}
              </Tag>
            </div>
            {Boolean(report.summary.pendingRepairs) && (
              <span>正在处理的变更也可能暂时计入。请在操作完成后点击“重新体检”，仍有待修复项时联系工作区所有者核对审计记录。</span>
            )}
          </div>
          <div className="status-summary-grid">
            {summaryItems.map((item) => <article key={item.label}><span>{item.label}</span><strong>{formatCompactNumber(item.value)}</strong><em>{item.hint}</em></article>)}
          </div>
          <section className="status-section">
            <div className="status-section-head"><strong>数据源</strong><span>{report.tables.length} 张表</span></div>
            <div className="status-table-list">
              {report.tables.map((table) => <div key={table.tableKey} className={table.exists ? '' : 'danger'}><strong>{table.name}</strong><span>{formatCompactNumber(table.rows)} 行 · {table.columns} 字段 · {table.tableKey}</span></div>)}
            </div>
          </section>
          <section className="status-section">
            <div className="status-section-head"><strong>仪表盘</strong><span>{report.dashboards.length} 个页面</span></div>
            <div className="status-table-list">
              {report.dashboards.map((dashboard) => <div key={dashboard.key}><strong>{dashboard.name}</strong><span>数据源：{dashboard.sourceCount ? `${dashboard.sourceCount} 张（${dashboard.sourceNames.join('、')}）` : '暂无数据组件'} · {dashboard.widgets} 组件 · {dashboard.filters} 筛选</span></div>)}
            </div>
          </section>
          <section className="status-section">
            <div className="status-section-head"><strong>组件构成</strong><span>按类型和数据模式</span></div>
            <div className="status-chip-grid">
              {Object.entries(report.widgets.byType).map(([key, value]) => <span key={`type-${key}`}>{getWidgetTypeLabel(key)}：{value}</span>)}
              {Object.entries(report.widgets.byDataMode).map(([key, value]) => <span key={`mode-${key}`}>{dataModeLabel[key] ?? key}：{value}</span>)}
            </div>
          </section>
          {relationCandidates.length > 0 && (
            <section className="status-section">
              <div className="status-section-head"><strong>可保存的数据源关联</strong><span>{relationCandidates.filter((item) => !item.existing).length} 条待保存</span></div>
              <div className="status-table-list">
                {relationCandidates.map((candidate) => {
                  const relationship = candidate.relationship;
                  const leftName = findTableModule(payload, relationship.leftTableKey)?.name ?? relationship.leftTableKey;
                  const rightName = findTableModule(payload, relationship.rightTableKey)?.name ?? relationship.rightTableKey;
                  const mappings = relationship.fieldMappings.map((item) => `${leftName}.${item.leftField} = ${rightName}.${item.rightField}`).join('；');
                  return (
                    <div key={candidate.moduleKey} className={candidate.existing ? 'saved' : ''}>
                      <strong>{candidate.title}</strong>
                      <span>{mappings} · {relationshipJoinTypeLabel(relationship.joinType)}</span>
                      {memberRole !== 'viewer' && (
                        <Button size="small" disabled={candidate.existing} loading={relationshipSavingKey === candidate.moduleKey} onClick={() => void saveRelationshipFromWidget(candidate)}>
                          {candidate.existing ? '已保存为关联' : '保存为关联配置'}
                        </Button>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>
          )}
          {Boolean(report.relationships.recommendations?.length) && (
            <section className="status-section">
              <div className="status-section-head"><strong>推荐的数据源关联</strong><span>{report.relationships.recommendations?.length ?? 0} 条候选</span></div>
              <div className="status-table-list">
                {(report.relationships.recommendations ?? []).slice(0, 8).map((item) => {
                  const mappings = item.fieldMappings.map((mapping) => `${mapping.leftField} = ${mapping.rightField}`).join('；');
                  return <div key={`${item.leftTableKey}-${item.rightTableKey}-${mappings}`} className={item.existing ? 'saved' : ''}><strong>{item.leftTableName} → {item.rightTableName}</strong><span>{mappings} · 置信度 {Math.round(item.confidence * 100)}%{item.existing ? ' · 已保存' : ''} · {item.reasons.slice(0, 2).join('、')}</span></div>;
                })}
              </div>
            </section>
          )}
          {(report.semanticLayer || report.metricsLayer || report.llm) && (
            <section className="status-section">
              <div className="status-section-head"><strong>语义层与 AI 助手</strong><span>{report.llm?.configured ? `${report.llm.provider} · ${report.llm.model}` : 'LLM 未配置'}</span></div>
              <div className="status-chip-grid">
                {Object.entries(report.semanticLayer?.byRole ?? {}).map(([key, value]) => <span key={`role-${key}`}>{roleLabel[key] ?? key}：{value}</span>)}
                {Object.entries(report.metricsLayer?.byTable ?? {}).map(([key, value]) => <span key={`metric-${key}`}>{findTableModule(payload, key)?.name ?? key} 指标：{value}</span>)}
                <span>{report.llm?.configured ? 'LLM：已保存本地凭据' : 'LLM：未配置'}</span>
              </div>
            </section>
          )}
          {Boolean(report.performance?.indexRecommendations?.length) && (
            <section className="status-section">
              <div className="status-section-head"><strong>索引建议</strong><span>用于百万级筛选/关联加速</span></div>
              <div className="status-table-list">
                {(report.performance?.indexRecommendations ?? []).slice(0, 8).map((item) => <div key={`${item.tableKey}-${item.field}`}><strong>{findTableModule(payload, item.tableKey)?.name ?? item.tableKey}.{item.field}</strong><span>{item.reasons.join('、')} · 分数 {item.score}</span></div>)}
              </div>
            </section>
          )}
          {report.queryDiagnostics && (
            <section className="status-section" aria-labelledby="query-diagnostics-title">
              <div className="status-section-head"><strong id="query-diagnostics-title">查询诊断</strong><span>近 {report.queryDiagnostics.total} 次 · {report.queryDiagnostics.slow} 慢 · {report.queryDiagnostics.failed} 失败 · {report.queryDiagnostics.canceled ?? 0} 取消 · {report.queryDiagnostics.timedOut ?? 0} 超时</span></div>
              <div className="status-chip-grid">{Object.entries(report.queryDiagnostics.byType).map(([key, value]) => <span key={key}>{key}：{value}</span>)}</div>
              <div className="status-table-list" aria-live="polite">
                {report.queryDiagnostics.recent.slice(0, 12).map((event) => <div key={event.id} className={event.status === 'ok' || event.status === 'success' ? '' : 'danger'}><strong>{event.type} · {event.status}</strong><span>{Math.round(event.durationMs)} ms · {event.createdAt}</span></div>)}
                {!report.queryDiagnostics.recent.length && <div><strong>未发现查询异常</strong><span>最近查询没有超过 1 秒，也没有失败、取消或超时。</span></div>}
              </div>
            </section>
          )}
          {report.agentRuns && (
            <section className="status-section" aria-labelledby="agent-run-monitor-title">
              <div className="status-section-head">
                <strong id="agent-run-monitor-title">AI 任务监控</strong>
                <span>{report.agentRuns.active} 运行中 · {report.agentRuns.failed} 失败</span>
              </div>
              <div className="status-chip-grid">
                {Object.entries(report.agentRuns.byStatus).map(([key, value]) => <span key={key}>{key}：{value}</span>)}
                {report.agentRuns.longestRun && <span>最长任务：{Math.round(report.agentRuns.longestRun.durationMs / 1000)} 秒</span>}
              </div>
              <div className="status-table-list" aria-live="polite">
                {report.agentRuns.recentFailures.map((failure) => (
                  <div key={failure.runKey} className="danger">
                    <strong>{failure.kind} · {failure.stage || '未标记阶段'}</strong>
                    <span>{failure.errorCode || 'AGENT_RUN_FAILED'} · {failure.message || '任务执行失败'} · {failure.updatedAt}</span>
                  </div>
                ))}
                {!report.agentRuns.recentFailures.length && <div><strong>近期无失败任务</strong><span>AI 任务执行状态正常。</span></div>}
              </div>
            </section>
          )}
          {Boolean(report.audit?.recent.length) && (
            <section className="status-section" aria-labelledby="audit-log-title">
              <div className="status-section-head"><strong id="audit-log-title">操作审计</strong><span>最近 {report.audit?.recent.length ?? 0} 条写操作</span></div>
              <div className="status-table-list">{(report.audit?.recent ?? []).slice(0, 12).map((event) => <div key={event.id} className={event.status === 'success' ? '' : 'danger'}><strong>{event.action} · {event.objectType}</strong><span>{event.actor} ({event.role}) · {event.objectKey || '-'} · {event.createdAt}</span></div>)}</div>
            </section>
          )}
          {(report.health.errors.length > 0 || report.health.warnings.length > 0 || report.notes.length > 0) && (
            <section className="status-section">
              <div className="status-section-head"><strong>注意事项</strong><span>{report.health.errorCount} 错误 · {report.health.warningCount} 警告 · {report.notes.length} 提醒</span></div>
              <div className="status-note-list">
                {report.health.errors.map((item) => <div key={`error-${item}`} className="danger">{item}</div>)}
                {report.health.warnings.map((item) => <div key={`warning-${item}`} className="warning">{item}</div>)}
                {report.notes.map((item) => <div key={`note-${item}`}>{item}</div>)}
              </div>
            </section>
          )}
          <section className="status-section">
            <div className="status-section-head"><strong>CLIAgent 命令参考</strong><span>只读检查</span></div>
            <div className="status-command-list">{report.recommendedCommands.map((command) => <code key={command}>{command}</code>)}</div>
          </section>
          <div className="status-actions"><Button loading={busy} icon={<IconRefresh />} onClick={() => void loadStatus()}>重新体检</Button></div>
        </>
      ) : (
        <Empty title="暂未读取到系统状态" description="请稍后重试，或检查本地服务是否正常运行。" />
      )}
    </div>
  );
}
