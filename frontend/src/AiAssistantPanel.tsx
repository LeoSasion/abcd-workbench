import { isWorkspaceTableModule } from './workspaceNavigation';
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { AiAssistantAnalysisStatus } from './AiAssistantAnalysisStatus';
import { AiAssistantMatchSection } from './AiAssistantMatchSection';
import { AiAssistantPlanSections } from './AiAssistantPlanSections';
import { AiAssistantPromptComposer } from './AiAssistantPromptComposer';
import { buildCalculatedFieldMatchOptions } from './agentMatchOptions';
import {
  buildAgentCommandCards,
  getAgentCommandActionKey,
  getAgentMatchTone,
  getVerifiedAgentActionResult,
  isAgentCommandWriteForReadOnly,
  type AgentActionExecutionResult,
  type AgentCommandAction,
  type AgentCommandCard,
  type AgentMatchTone,
  type AgentSelectionDraft,
} from './agentActionModel';
import {
  readStoredAgentAskKeepSession,
  settleDurableWebAgentEventRequest,
  writeStoredAgentAskKeepSession,
} from './aiAssistantState';
import {
  clearWebAgentSession,
  fetchWebAgentSession,
  saveWebAgentSession,
  selectWebAgentRunForRestore,
  type WebAgentSelection,
} from './webAgentApi';
import { getUserPreferences } from './theme';
import { isTerminalOperationStatus } from './operationStatus';
import type { AgentAskResponse, DashboardDataPayload, DashboardPageConfig, UserPreferencesConfig } from './types';
import { useAgentActionController } from './useAgentActionController';
import { useLatestRequest } from './useLatestRequest';
import { useWebAgentRuns, type WebAgentRunOutcome } from './useWebAgentRuns';
import type { DashboardCreatePreset } from './dashboardCreateModel';
import { buildAgentAskExamples, pickAgentAskExamples } from './agentPromptExamples';
import { getPayloadRequestScope, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

const LazyAiAssistantActionHistoryPanel = lazy(async () => {
  const module = await import('./AiAssistantActionHistoryPanel');
  return { default: module.AiAssistantActionHistoryPanel };
});

export type AiAssistantPreset = {
  key: string;
  prompt: string;
  autoRun?: boolean;
  scope: WorkspaceRequestScope;
};

type AiAssistantPanelProps = {
  payload: DashboardDataPayload;
  memberRole: 'owner' | 'editor' | 'viewer';
  askPreset: AiAssistantPreset | null;
  historyOpen: boolean;
  setHistoryOpen: Dispatch<SetStateAction<boolean>>;
  onBusyChange: (busy: boolean) => void;
  onCreateDashboard: (preset?: DashboardCreatePreset) => void;
  onRunAction: (action: AgentCommandAction) => Promise<AgentActionExecutionResult | null | void>;
};

const SEMANTIC_GATED_ACTION_KINDS = new Set(['insert-widget', 'insert-recommended-widgets', 'save-calculated-field']);
const FAILED_AGENT_RUN_STATUSES = new Set(['failed', 'timed-out']);
const asRecords = (value: unknown) => Array.isArray(value) ? value as Array<Record<string, unknown>> : [];
const isAbortError = (error: unknown) => error instanceof Error && error.name === 'AbortError';
const createAgentRequestId = () => globalThis.crypto?.randomUUID?.()
  ?? `request_${Date.now()}_${Math.random().toString(16).slice(2)}`;

function getDashboardManageLockReason(
  dashboard: DashboardPageConfig | undefined,
  preferences: UserPreferencesConfig,
  actionKind = '',
): string {
  if (!dashboard) return '无法确认目标仪表盘，已锁定执行按钮。';
  const isAgentAsset = dashboard.createdBy === 'agent';
  if (isAgentAsset) {
    if (!dashboard.agentManaged) return 'AI 尚未获得该仪表盘的管理权限。';
    if (!preferences.agentCanManageGeneratedAssets) return '设置中未允许 AI 管理 AI 创建资产。';
    return '';
  }
  if (actionKind === 'insert-widget' || actionKind === 'insert-recommended-widgets') return '';
  if (!preferences.agentCanManageManualAssets) return 'AI 可添加组件，但尚未获得删除人工创建仪表盘内容的权限。';
  return '';
}

export function AiAssistantPanel({
  payload,
  memberRole,
  askPreset,
  historyOpen,
  setHistoryOpen,
  onBusyChange,
  onCreateDashboard,
  onRunAction,
}: AiAssistantPanelProps) {
  const requestScope = useRef(getPayloadRequestScope(payload)).current;
  const mounted = useRef(true);
  const isCurrent = () => mounted.current && !!requestScope && isCurrentWorkspaceRequestScope(requestScope);
  const [keepSession, setKeepSession] = useState(() => readStoredAgentAskKeepSession(requestScope));
  const [exampleVersion, setExampleVersion] = useState(0);
  const examples = useMemo(
    () => pickAgentAskExamples(buildAgentAskExamples(payload)),
    [exampleVersion, payload],
  );
  const [prompt, setPrompt] = useState('');
  const [promptExpanded, setPromptExpanded] = useState(true);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [result, setResult] = useState<AgentAskResponse | null>(null);
  const semanticQueryPlan = result?.semanticQueryPlan;
  const [selectionDraft, setSelectionDraft] = useState<AgentSelectionDraft>({});
  const [matchHidden, setMatchHidden] = useState(false);
  const [matchConfirming, setMatchConfirming] = useState(false);
  const [matchConfirmed, setMatchConfirmed] = useState(false);
  const currentStepRef = useRef<HTMLElement | null>(null);
  const appliedPresetRef = useRef('');
  const sessionRead = useLatestRequest();
  const sessionKeyRef = useRef('');
  const sessionVersionRef = useRef(0);
  const webAgentRunKeyRef = useRef('');
  const selectionUpdatePromiseRef = useRef<Promise<void>>(Promise.resolve());
  const webAgentRuns = useWebAgentRuns(requestScope);
  const busy = webAgentRuns.busy;
  const [actionStates, actionResult, actionLog, resetActions,
    setActionResult, openActionResult, clearActionLog,
    runCommandAction] = useAgentActionController({
    onRunAction, requestScope, isCurrent,
    onConfirmAction: confirmWebAgentAction,
    onReportActionResult: reportWebAgentActionResult,
    canExecuteWriteActions: memberRole !== 'viewer',
  });

  useEffect(() => {
    if (!keepSession || !requestScope || !isCurrent()) return;
    const lease = sessionRead.begin();
    const active = () => sessionRead.isCurrent(lease) && isCurrent();
    const hydrateSessionDraft = (snapshot: Record<string, unknown>) => {
      const restoredPrompt = typeof snapshot.prompt === 'string' ? snapshot.prompt : '';
      setPrompt(restoredPrompt);
      setSelectionDraft(snapshot.selection && typeof snapshot.selection === 'object'
        ? snapshot.selection as AgentSelectionDraft
        : {});
      setResult(null);
      setMatchConfirmed(false);
      setMatchHidden(false);
      setPromptExpanded(true);
      resetActions();
    };
    const hydrateSnapshot = (snapshot: Record<string, unknown>) => {
      const restoredResult = snapshot.result && typeof snapshot.result === 'object'
        ? snapshot.result as AgentAskResponse
        : null;
      setResult(restoredResult);
      setMatchConfirmed(snapshot.matchConfirmed === true);
      setMatchHidden(snapshot.matchHidden === true);
      setPromptExpanded(!restoredResult);
    };
    void fetchWebAgentSession({ requestScope, signal: lease.controller.signal }).then(async ({ agentSession, recentRuns }) => {
      if (!active() || !agentSession) return;
      sessionKeyRef.current = agentSession.sessionKey;
      sessionVersionRef.current = agentSession.version;
      const snapshot = agentSession.snapshot ?? {};
      hydrateSessionDraft(snapshot);
      recentRuns.forEach((item) => {
        if (isTerminalOperationStatus(item.status)) {
          settleDurableWebAgentEventRequest(item.requestId, requestScope);
        }
      });
      const activeRun = selectWebAgentRunForRestore(agentSession, recentRuns);
      if (!activeRun) return;
      hydrateSnapshot(snapshot);
      const outcome = await webAgentRuns.restore(activeRun);
      if (!active()) return;
      adoptWebAgentOutcome(outcome, outcome.workflow?.stage !== 'awaiting_match_confirmation');
      const { request, status } = outcome.run;
      if (status === 'succeeded' && request.eventType === 'action-result') {
        try {
          setActionResult(getVerifiedAgentActionResult(outcome.run.result,
            String(request.actionKey ?? ''), String((request.action as AgentCommandAction)?.kind ?? '')));
        } catch {
          // Unverified outcomes retain the existing failure view.
        }
      }
    }).catch((error) => {
      if (active()) Toast.warning(error instanceof Error ? error.message : '恢复 AI 会话失败');
    }).finally(() => sessionRead.finish(lease));
  }, []);

  useEffect(() => {
    if (!busy) return undefined;
    const timer = window.setInterval(() => setElapsedSeconds((seconds) => seconds + 1), 1000);
    return () => window.clearInterval(timer);
  }, [busy]);

  useEffect(() => {
    onBusyChange(busy);
    return () => onBusyChange(false);
  }, [busy, onBusyChange]);

  useEffect(() => {
    if (!busy && !result) return undefined;
    const frame = window.requestAnimationFrame(() => {
      currentStepRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [busy, matchConfirming, result]);

  useEffect(() => {
    if (!requestScope || !askPreset?.prompt || !hasSameScope(requestScope, askPreset.scope) || appliedPresetRef.current === askPreset.key) return;
    appliedPresetRef.current = askPreset.key;
    setPrompt(askPreset.prompt);
    setPromptExpanded(true);
    if (askPreset.autoRun) void runAsk({ prompt: askPreset.prompt });
  }, [askPreset]);

  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  async function clearStoredSession(scope: WorkspaceRequestScope) {
    await clearWebAgentSession(sessionKeyRef.current, { requestScope: scope });
    sessionKeyRef.current = '';
    sessionVersionRef.current = 0;
  }

  function setSessionPersistence(enabled: boolean) {
    if (!requestScope || !isCurrent()) return;
    sessionRead.cancel();
    setKeepSession(enabled);
    writeStoredAgentAskKeepSession(enabled, requestScope);
    if (enabled) {
      void persistSessionState({ forceKeep: true });
    } else {
      void clearStoredSession(requestScope).catch((error) => {
        if (isCurrent()) Toast.warning(error instanceof Error ? error.message : '关闭会话保持失败');
      });
    }
  }

  function buildSessionSnapshot(overrides: Partial<{
    prompt: string;
    result: AgentAskResponse | null;
    matchConfirmed: boolean;
    matchHidden: boolean;
  }> = {}) {
    return {
      prompt: overrides.prompt ?? prompt,
      result: overrides.result === undefined ? result : overrides.result,
      workflow: webAgentRuns.workflow ?? result?.workflow ?? null,
      selection: selectionDraft,
      matchConfirmed: overrides.matchConfirmed ?? matchConfirmed,
      matchHidden: overrides.matchHidden ?? matchHidden,
    };
  }

  async function persistSessionState(options: {
    forceKeep?: boolean;
    runKey?: string;
    workflowKey?: string;
    snapshot?: ReturnType<typeof buildSessionSnapshot>;
  } = {}) {
    if (!requestScope || (!keepSession && !options.forceKeep)) return;
    const saved = await saveWebAgentSession({
      sessionKey: sessionKeyRef.current,
      keep: true,
      expectedVersion: sessionVersionRef.current || undefined,
      workflowKey: options.workflowKey ?? webAgentRuns.workflow?.workflowKey ?? '',
      currentRunKey: options.runKey ?? webAgentRuns.run?.runKey ?? '',
      snapshot: options.snapshot ?? buildSessionSnapshot(),
    }, { requestScope });
    if (!saved) return;
    sessionKeyRef.current = saved.sessionKey;
    sessionVersionRef.current = saved.version;
  }

  function adoptWebAgentOutcome(outcome: WebAgentRunOutcome, confirmed: boolean): AgentAskResponse | null {
    sessionKeyRef.current = outcome.run.sessionKey;
    webAgentRunKeyRef.current = outcome.run.runKey;
    const runResult = outcome.run.result.agentAsk ?? null;
    const nextResult = runResult && outcome.run.result.webAgentContextReceipt && !runResult.webAgentContextReceipt
      ? { ...runResult, webAgentContextReceipt: outcome.run.result.webAgentContextReceipt }
      : runResult;
    if (!nextResult) return null;
    const needsMatch = outcome.workflow?.stage === 'awaiting_match_confirmation';
    const nextConfirmed = confirmed && !needsMatch;
    setResult(nextResult);
    setPromptExpanded(false);
    setMatchConfirmed(nextConfirmed);
    setMatchHidden(nextConfirmed);
    return nextResult;
  }

  async function runAsk(options: {
    eventType?: 'start-request' | 'confirm-match';
    selection?: WebAgentSelection;
    prompt?: string;
  } = {}) {
    if (!isCurrent()) return null;
    const nextPrompt = (options.prompt ?? prompt).trim();
    if (!nextPrompt) {
      Toast.warning('请输入分析需求');
      return null;
    }
    sessionRead.cancel();
    const eventType = options.eventType ?? 'start-request';
    const confirmingMatch = eventType === 'confirm-match';
    setElapsedSeconds(0);
    setPromptExpanded(false);
    setMatchHidden(true);
    if (!confirmingMatch) {
      setMatchConfirmed(false);
      setSelectionDraft({});
    }
    resetActions();
    try {
      const outcome = await webAgentRuns.start({
        eventType,
        prompt: eventType === 'start-request' ? nextPrompt : undefined,
        sessionKey: sessionKeyRef.current || webAgentRuns.run?.sessionKey,
        previousRunKey: eventType === 'confirm-match' ? webAgentRunKeyRef.current : undefined,
        requestId: createAgentRequestId(),
        selection: options.selection,
        keepSession,
      });
      if (!isCurrent()) return null;
      if (FAILED_AGENT_RUN_STATUSES.has(outcome.run.status)) {
        throw new Error(outcome.run.error.message || 'AI 分析任务失败');
      }
      if (outcome.run.status === 'canceled') {
        Toast.info('本次 AI 分析已取消');
        return null;
      }
      const nextResult = adoptWebAgentOutcome(outcome, confirmingMatch);
      if (!nextResult) throw new Error('AI 分析结果不完整');
      const nextConfirmed = confirmingMatch && outcome.workflow?.stage !== 'awaiting_match_confirmation';
      if (keepSession) {
        await persistSessionState({
          runKey: outcome.run.runKey,
          workflowKey: outcome.workflow?.workflowKey,
          snapshot: buildSessionSnapshot({
            prompt: nextPrompt,
            result: nextResult,
            matchConfirmed: nextConfirmed,
            matchHidden: nextConfirmed,
          }),
        });
      }
      if (!isCurrent()) return null;
      if (confirmingMatch && nextConfirmed) {
        Toast.success('匹配已确认，分析计划已生成');
      } else if (nextResult.llmPlan?.enabled === false) {
        Toast.info('已生成规则建议；本地 LLM 未启用');
      } else {
        Toast.success('已完成意图识别，请确认匹配对象');
      }
      return nextResult;
    } catch (error) {
      if (isAbortError(error) || !isCurrent()) return null;
      if (!confirmingMatch) setMatchConfirmed(false);
      setMatchHidden(false);
      if (!result) setPromptExpanded(true);
      Toast.error(error instanceof Error ? error.message : 'AI 分析失败');
      return null;
    }
  }

  function cancelAsk() {
    if (!isCurrent()) return;
    void webAgentRuns.cancel().then(() => {
      if (!isCurrent()) return;
      setMatchConfirming(false);
      Toast.info('正在取消本次 AI 分析');
    }).catch((error) => { if (isCurrent()) Toast.error(error instanceof Error ? error.message : '取消 AI 分析失败'); });
  }

  function clearSession() {
    if (!requestScope || !isCurrent()) return;
    sessionRead.cancel();
    if (busy) void webAgentRuns.cancel();
    webAgentRuns.reset();
    setMatchHidden(false);
    setMatchConfirming(false);
    setMatchConfirmed(false);
    setResult(null);
    resetActions();
    setSelectionDraft({});
    setPrompt('');
    setPromptExpanded(true);
    setExampleVersion((current) => current + 1);
    void clearStoredSession(requestScope).then(() => {
      if (isCurrent()) Toast.success('已清空 AI 会话');
    }).catch((error) => { if (isCurrent()) Toast.error(error instanceof Error ? error.message : '清空 AI 会话失败'); });
  }

  async function copyCommand(command: string) {
    try {
      await navigator.clipboard.writeText(command);
      Toast.success('命令已复制');
    } catch {
      Toast.warning('浏览器不允许直接复制，可以手动选中命令');
    }
  }

  function actionRunContext(command: AgentCommandCard, actionKey: string) {
    return {
      sessionKey: sessionKeyRef.current || webAgentRuns.run?.sessionKey || '',
      workflowKey: webAgentRuns.workflow?.workflowKey || result?.workflow?.workflowKey || '',
      previousRunKey: webAgentRunKeyRef.current,
      action: command.action,
      actionKey,
      keepSession,
    };
  }

  async function confirmWebAgentAction(command: AgentCommandCard, actionKey: string) {
    if (!command.action?.kind) throw new Error('操作草案缺少可执行动作');
    const planDigest = webAgentRuns.workflow?.planDigest || result?.workflow?.planDigest || '';
    if (!webAgentRunKeyRef.current || !planDigest) throw new Error('分析计划状态已失效，请重新确认匹配');
    const outcome = await webAgentRuns.startDurable({
      ...actionRunContext(command, actionKey),
      eventType: 'confirm-action',
      planDigest,
    });
    if (outcome.run.status !== 'succeeded' || outcome.workflow?.stage !== 'executing') {
      throw new Error(outcome.run.error.message || '操作确认未通过');
    }
    adoptWebAgentOutcome(outcome, true);
  }

  async function reportWebAgentActionResult(
    command: AgentCommandCard,
    actionKey: string,
    nextActionResult: AgentActionExecutionResult | null,
    error?: Error,
  ) {
    if (!command.action?.kind || !webAgentRunKeyRef.current) {
      throw new Error('操作可能已提交但验证失败：缺少可验证的 WebAgent 上下文');
    }
    const actionKind = String(command.action.kind);
    const resumePlanning = Boolean(
      semanticQueryPlan?.executionGate?.resumeAfterActionKinds?.includes(actionKind),
    );
    const outcome = await webAgentRuns.startDurable({
      ...actionRunContext(command, actionKey),
      eventType: 'action-result',
      execution: {
        success: Boolean(nextActionResult) && !error,
        message: error?.message || nextActionResult?.detail || nextActionResult?.title || '',
        resumePlanning,
        result: nextActionResult ? { ...nextActionResult } : {},
      },
    });
    if (outcome.run.status !== 'succeeded') {
      throw new Error(outcome.run.error.message || '操作可能已提交但验证失败，请刷新后复核');
    }
    const trustedActionResult = getVerifiedAgentActionResult(outcome.run.result, actionKey, actionKind);
    const nextResult = adoptWebAgentOutcome(outcome, true);
    if (keepSession && nextResult) {
      await persistSessionState({
        runKey: outcome.run.runKey,
        workflowKey: outcome.workflow?.workflowKey,
        snapshot: buildSessionSnapshot({ result: nextResult, matchConfirmed: true, matchHidden: true }),
      });
    }
    return trustedActionResult;
  }

  const llmPlan = result?.llmPlan;
  const plan = llmPlan?.plan ?? {};
  const analysisSteps = Array.isArray(plan.analysisPlan) ? plan.analysisPlan : [];
  const suggestedCharts = Array.isArray(plan.suggestedCharts) ? plan.suggestedCharts : [];
  const safeCommands = Array.isArray(plan.safeCommands) ? plan.safeCommands : [];
  const risks = Array.isArray(plan.risks) ? plan.risks : [];
  const notes = Array.isArray(result?.notes) ? result.notes : [];
  const matchedTable = result?.matched?.table ?? {};
  const matchedDashboard = result?.matched?.dashboard ?? {};
  const dashboardCandidates = asRecords(result?.matched?.dashboardCandidates);
  const fieldCandidates = asRecords(result?.matched?.fieldCandidates);
  const businessScopeCandidates = asRecords(result?.matched?.businessScopeCandidates);
  const profileMatches = asRecords(result?.matched?.profileMatches);
  const tableCandidates = asRecords(result?.matched?.tableCandidates);
  const semanticMatch = result?.matched?.semanticMatch ?? {};
  const relationshipMatch = result?.matched?.relationshipMatch ?? {};
  const relationshipMatchMappings = asRecords(relationshipMatch.fieldMappings);
  const hasCompositeRelationshipMatch = Boolean(
    relationshipMatch.leftTable
    && relationshipMatch.rightTable
    && relationshipMatchMappings.length > 1,
  );
  const newDashboardOptionValue = '__agent_create_dashboard__';
  const dashboardOptionMap = new Map<string, Record<string, unknown>>();
  [...dashboardCandidates, ...(payload.config.dashboards ?? [])].forEach((dashboard) => {
    const dashboardRecord = dashboard as Record<string, unknown>;
    const key = String(dashboardRecord.key ?? '');
    if (!key || dashboardOptionMap.has(key)) return;
    dashboardOptionMap.set(key, dashboardRecord);
  });
  const dashboardOptions = Array.from(dashboardOptionMap.values()).sort((left, right) => {
    const leftKey = String(left.key ?? '');
    const rightKey = String(right.key ?? '');
    if (leftKey === 'default') return -1;
    if (rightKey === 'default') return 1;
    return 0;
  });
  const tableOptionMap = new Map<string, Record<string, unknown>>();
  [
    ...tableCandidates,
    ...(result?.availableTables ?? []),
    ...payload.config.navigation
      .filter(isWorkspaceTableModule)
      .map((module) => ({ name: module.name, tableKey: module.tableKey })),
  ].forEach((table) => {
    const key = String(table.tableKey ?? '');
    if (!key || tableOptionMap.has(key)) return;
    tableOptionMap.set(key, table);
  });
  const tableOptions = Array.from(tableOptionMap.values());
  const fallbackDashboardKey = String(dashboardOptions[0]?.key ?? '');
  const referencedFields = Array.from(new Set(
    (result?.matched?.referencedFields ?? [])
      .map((field) => String(field ?? '').trim())
      .filter(Boolean),
  ));
  const matchedDashboardKey = String(matchedDashboard.key ?? '').trim();
  const defaultDashboardValue = matchedDashboardKey || fallbackDashboardKey || String(dashboardCandidates[0]?.key ?? '');
  const defaultTableValue = String(matchedTable.tableKey ?? tableOptions[0]?.tableKey ?? '');
  const currentDashboardValue = selectionDraft.dashboardKey ?? defaultDashboardValue;
  const currentTableValue = selectionDraft.tableKey ?? defaultTableValue;
  const selectedTableCandidate = tableOptionMap.get(currentTableValue);
  const currentTableName = String(selectedTableCandidate?.name ?? currentTableValue);
  const defaultBusinessScopeKey = String(result?.matched?.selectedBusinessScope?.key ?? businessScopeCandidates[0]?.key ?? '');
  const currentBusinessScopeKey = selectionDraft.businessScopeKey ?? defaultBusinessScopeKey;
  const selectedBusinessScope = businessScopeCandidates.find((scope) => String(scope.key ?? '') === currentBusinessScopeKey) ?? businessScopeCandidates[0];
  const fieldOptionMap = new Map<string, Record<string, unknown>>();
  fieldCandidates.filter((candidate) => (
    !currentTableValue || String(candidate.tableKey ?? '') === currentTableValue
  )).forEach((candidate) => {
    const field = String(candidate.field ?? '').trim();
    const tableKey = String(candidate.tableKey ?? currentTableValue).trim();
    const id = field && tableKey ? `${tableKey}:${field}` : String(candidate.id ?? '').trim();
    if (id) fieldOptionMap.set(id, { ...candidate, id });
  });
  (payload.tableColumns[currentTableValue] ?? []).forEach((field) => {
    const id = `${currentTableValue}:${field}`;
    if (fieldOptionMap.has(id)) return;
    fieldOptionMap.set(id, {
      id,
      label: `${currentTableName}-${field}`,
      tableKey: currentTableValue,
      tableName: currentTableName,
      field,
      source: 'manual',
      reason: '手动选择字段口径',
    });
  });
  buildCalculatedFieldMatchOptions(payload, currentTableValue, currentTableName).forEach((option) => {
    const id = String(option.id ?? '');
    if (id && !fieldOptionMap.has(id)) fieldOptionMap.set(id, option);
  });
  const fieldOptions = Array.from(fieldOptionMap.values());
  const multiField = referencedFields.length > 1;
  const defaultFieldValues = (multiField
    ? referencedFields.map((field) => String(fieldOptions.find((item) => String(item.field ?? '') === field)?.id ?? ''))
    : [String(fieldOptions[0]?.id ?? '')]).filter(Boolean);
  const currentFieldValues = (selectionDraft.fieldIds ?? defaultFieldValues).filter((value) => fieldOptionMap.has(value));
  const selectedFieldCandidate = fieldOptions.find((item) => currentFieldValues.includes(String(item.id ?? '')));
  const selectedDashboardCandidate = dashboardOptions.find((item) => String(item.key ?? '') === currentDashboardValue);
  const leftCandidateCount = hasCompositeRelationshipMatch ? 1 : businessScopeCandidates.length || fieldOptions.length || tableOptions.length;
  const rightCandidateCount = dashboardOptions.length;
  const dashboardChoiceUseful = Boolean(
    suggestedCharts.length
    || String(result?.intent ?? '').includes('dashboard')
    || /仪表盘|看板|图表|组件|饼图|饼状图|环形图|柱状图|折线图/.test(String(result?.question || prompt)),
  );
  const dashboardNeedsConfirmation = dashboardChoiceUseful
    && !String(matchedDashboardKey || (matchedDashboard.name ?? '')).trim()
    && !String(selectionDraft.dashboardKey ?? '').trim();
  const isNewDashboardSelection = currentDashboardValue === newDashboardOptionValue;
  const leftHasMatch = hasCompositeRelationshipMatch || Boolean(selectedBusinessScope || selectedFieldCandidate || selectedTableCandidate || matchedTable.name || matchedTable.tableKey);
  const rightHasMatch = !dashboardChoiceUseful || Boolean(!dashboardNeedsConfirmation && (selectedDashboardCandidate || matchedDashboard.name || matchedDashboard.key));
  const leftMatchTone = hasCompositeRelationshipMatch ? 'success' : getAgentMatchTone(leftCandidateCount, leftHasMatch, selectedBusinessScope ?? selectedFieldCandidate ?? selectedTableCandidate);
  const rightMatchTone = dashboardNeedsConfirmation ? 'warning' : getAgentMatchTone(rightCandidateCount, rightHasMatch, selectedDashboardCandidate);
  const sectionMatchTone: AgentMatchTone = leftMatchTone === 'muted' || rightMatchTone === 'muted'
    ? 'muted'
    : leftMatchTone === 'warning' || rightMatchTone === 'warning' ? 'warning' : 'success';
  const hasConfirmableMatch = Boolean(hasCompositeRelationshipMatch || selectedBusinessScope || selectedFieldCandidate || selectedTableCandidate || selectedDashboardCandidate || isNewDashboardSelection || leftHasMatch || rightHasMatch);
  const awaitingMatchConfirmation = Boolean(result && !matchConfirmed && hasConfirmableMatch && !matchConfirming);
  const showConfirmedAiAssistantPlan = Boolean(result && !busy && (!hasConfirmableMatch || matchConfirmed));
  const agentPhase = matchConfirming
    ? 'confirming'
    : busy ? 'analyzing'
      : awaitingMatchConfirmation ? 'awaiting-match'
        : actionResult ? 'completed'
          : result ? 'ready' : 'idle';
  const duplicateWidgetAction = (result?.recommendedCommands ?? [])
    .map((command) => command.action)
    .find((action) => action?.kind === 'open-dashboard' && Number(action.duplicateCount ?? 0) > 0);
  const heroSummary = agentPhase === 'confirming'
    ? '正在按确认的对象生成分析计划'
    : awaitingMatchConfirmation
      ? '已识别分析意图，请先确认匹配对象'
      : duplicateWidgetAction
        ? `看板中已有 ${Number(duplicateWidgetAction.duplicateCount)} 个相同口径组件，本次不重复创建`
        : plan.summary || '已生成分析建议';
  const selectedDashboardLabel = isNewDashboardSelection
    ? '+ 新建仪表盘'
    : dashboardNeedsConfirmation
      ? '未指定，请进一步确认'
      : String(selectedDashboardCandidate?.name ?? selectedDashboardCandidate?.key ?? matchedDashboard.name ?? matchedDashboard.key ?? '未明确');
  const suggestedNewDashboardName = (() => {
    if (hasCompositeRelationshipMatch) return '订单退款口径验收看板';
    const fieldName = String(selectedFieldCandidate?.field ?? '').trim();
    if (fieldName) return `${fieldName}分析看板`;
    const tableName = String(selectedFieldCandidate?.tableName ?? selectedTableCandidate?.name ?? matchedTable.name ?? '').trim();
    if (tableName) return `${tableName}分析看板`;
    return 'AI 建议看板';
  })();
  const dashboardHint = dashboardNeedsConfirmation
    ? '未指定，请进一步确认'
    : dashboardOptions.length
      ? String(selectedDashboardCandidate?.reason ?? matchedDashboard.reason ?? '按问题自动匹配')
      : result?.matched?.allTables ? '已要求全部数据源' : '按问题自动匹配';

  function buildWebAgentSelection(overrides: Partial<WebAgentSelection> = {}): WebAgentSelection {
    const leftTable = relationshipMatch.leftTable && typeof relationshipMatch.leftTable === 'object'
      ? relationshipMatch.leftTable as Record<string, unknown>
      : {};
    const rightTable = relationshipMatch.rightTable && typeof relationshipMatch.rightTable === 'object'
      ? relationshipMatch.rightTable as Record<string, unknown>
      : {};
    const relationship: Record<string, unknown> | undefined = hasCompositeRelationshipMatch ? {
      relationKey: String(relationshipMatch.relationKey ?? ''),
      leftTableKey: String(leftTable.tableKey ?? leftTable.key ?? ''),
      rightTableKey: String(rightTable.tableKey ?? rightTable.key ?? ''),
      fieldMappings: relationshipMatchMappings,
      relationFilters: Array.isArray(relationshipMatch.relationFilters)
        ? relationshipMatch.relationFilters
        : Array.isArray(relationshipMatch.filters) ? relationshipMatch.filters : [],
      preAggregation: relationshipMatch.preAggregation && typeof relationshipMatch.preAggregation === 'object'
        ? relationshipMatch.preAggregation
        : undefined,
    } : undefined;
    return {
      tableKey: currentTableValue,
      fieldIds: currentFieldValues,
      businessScopeKey: currentBusinessScopeKey,
      dashboardKey: dashboardChoiceUseful && currentDashboardValue !== newDashboardOptionValue
        ? currentDashboardValue
        : '',
      relationship,
      ...overrides,
    };
  }

  function invalidateSelection(nextSelection: WebAgentSelection) {
    setMatchConfirmed(false);
    setMatchHidden(false);
    resetActions();
    if (!webAgentRunKeyRef.current) return;
    const previous = selectionUpdatePromiseRef.current.catch(() => undefined);
    selectionUpdatePromiseRef.current = previous.then(async () => {
      if (!isCurrent()) return;
      setMatchConfirming(true);
      const outcome = await webAgentRuns.start({
        eventType: 'update-selection',
        sessionKey: sessionKeyRef.current || webAgentRuns.run?.sessionKey,
        previousRunKey: webAgentRunKeyRef.current,
        requestId: createAgentRequestId(),
        selection: nextSelection,
        keepSession,
      });
      if (FAILED_AGENT_RUN_STATUSES.has(outcome.run.status)) throw new Error(outcome.run.error.message || '更新匹配对象失败');
      if (isCurrent()) adoptWebAgentOutcome(outcome, false);
    }).catch((error) => {
      if (isAbortError(error) || !isCurrent()) return;
      Toast.error(error instanceof Error ? error.message : '更新匹配对象失败');
    }).finally(() => {
      setMatchConfirming(false);
    });
  }

  function selectDashboard(nextValue: string) {
    if (!isCurrent()) return;
    const candidate = dashboardOptions.find((item) => String(item.key ?? '') === nextValue);
    setSelectionDraft((draft) => ({
      ...draft,
      dashboardKey: candidate ? String(candidate.key ?? '') : nextValue,
      dirty: true,
    }));
    if (nextValue !== newDashboardOptionValue) {
      invalidateSelection(buildWebAgentSelection({ dashboardKey: nextValue }));
      return;
    }
    if (memberRole === 'viewer') {
      Toast.warning('查看者不能新建仪表盘');
      return;
    }
    onCreateDashboard({
      name: suggestedNewDashboardName,
      createdBy: 'agent',
      agentManaged: true,
      onCreated: (dashboardKey) => {
        if (!isCurrent()) return;
        setSelectionDraft((draft) => ({ ...draft, dashboardKey, dirty: true }));
        invalidateSelection(buildWebAgentSelection({ dashboardKey }));
      },
    });
  }

  async function confirmSelection() {
    if (!isCurrent() || busy || matchConfirming) return;
    if (!hasConfirmableMatch) {
      Toast.info('当前没有可确认的匹配对象');
      return;
    }
    const structuredSelection = buildWebAgentSelection();
    setSelectionDraft((draft) => ({ ...draft, dirty: false }));
    setMatchConfirming(true);
    setMatchHidden(true);
    await selectionUpdatePromiseRef.current;
    await runAsk({ eventType: 'confirm-match', selection: structuredSelection }).finally(() => {
      setMatchConfirming(false);
    });
  }

  const commandCards = buildAgentCommandCards(result?.recommendedCommands ?? [], safeCommands);
  const preferences = getUserPreferences(payload);
  const dashboardByKey = new Map((payload.config.dashboards ?? []).map((dashboard) => [dashboard.key, dashboard]));
  const commandLockReason = (card: AgentCommandCard): string => {
    if (!card.action?.kind) return '';
    if (memberRole === 'viewer' && isAgentCommandWriteForReadOnly(card)) return '查看者不能确认或执行写入动作。';
    const actionKind = String(card.action?.kind ?? '');
    const stateKey = getAgentCommandActionKey(card);
    if (selectionDraft.dirty && !actionStates[stateKey]?.result) return '匹配对象已修改，请重新确认后生成计划。';
    if (webAgentRuns.workflow && !webAgentRuns.workflow.allowedCapabilities.includes('confirm-action') && !actionStates[stateKey]?.result) {
      return `当前处于“${webAgentRuns.workflow.stageLabel}”，不能执行新的操作。`;
    }
    if (semanticQueryPlan && !semanticQueryPlan.autoExecutable && SEMANTIC_GATED_ACTION_KINDS.has(actionKind)) {
      return '待确认';
    }
    const dashboardScopedActions = new Set(['insert-widget', 'insert-recommended-widgets', 'delete-dashboard']);
    if (!dashboardScopedActions.has(actionKind)) return '';
    if (!(card.writes || card.destructive || card.requiresConfirmation || card.risk !== 'normal')) return '';
    const dashboardKey = String(card.action?.dashboardKey ?? matchedDashboard.key ?? '');
    if (!dashboardKey) return '无法确认目标仪表盘，已锁定执行按钮。';
    return getDashboardManageLockReason(dashboardByKey.get(dashboardKey), preferences, actionKind);
  };

  if (historyOpen) {
    return (
      <Suspense fallback={<div className="loading-feedback">正在加载操作记录</div>}>
        <LazyAiAssistantActionHistoryPanel
          entries={actionLog}
          onClear={clearActionLog}
        />
      </Suspense>
    );
  }

  return (
    <div className="sheet-stack agent-ask-panel">
      <div className="sheet-banner">AI 会先给出待确认的计划与草案；写入和高风险动作需再次确认。</div>
      <AiAssistantPromptComposer
        prompt={prompt}
        expanded={promptExpanded}
        keepSession={keepSession}
        examples={examples}
        placeholder={examples[0] ? `例如：${examples[0]}` : '描述你想分析的问题、目标数据源和期望输出'}
        busy={busy}
        matchConfirming={matchConfirming}
        actionLogCount={actionLog.length}
        onPromptChange={setPrompt}
        onExpandedChange={setPromptExpanded}
        onKeepSessionChange={setSessionPersistence}
        onOpenHistory={() => setHistoryOpen(true)}
        onClear={clearSession}
        onSubmit={() => void runAsk()}
      />
      <AiAssistantAnalysisStatus
        result={result}
        busy={busy}
        matchConfirming={matchConfirming}
        matchConfirmed={matchConfirmed}
        awaitingMatchConfirmation={awaitingMatchConfirmation}
        elapsedSeconds={elapsedSeconds}
        phase={agentPhase}
        heroSummary={heroSummary}
        actionResult={actionResult}
        webAgentRun={webAgentRuns.run}
        webAgentWorkflow={webAgentRuns.workflow}
        webAgentEvents={webAgentRuns.events}
        onCurrentStepNode={(node) => { currentStepRef.current = node; }}
        onCancel={cancelAsk}
        onModifyMatch={() => {
          setMatchConfirmed(false);
          setMatchHidden(false);
        }}
        onOpenResult={(nextResult) => void openActionResult(nextResult)}
        onDismissResult={() => setActionResult(null)}
        onRetry={() => void runAsk()}
      />
      {result ? (
        <>
          <AiAssistantMatchSection
            visible={!matchHidden}
            result={result}
            sectionTone={sectionMatchTone}
            leftTone={leftMatchTone}
            rightTone={rightMatchTone}
            compositeRelationship={hasCompositeRelationshipMatch}
            relationshipMatch={relationshipMatch}
            relationshipMappings={relationshipMatchMappings}
            tableOptions={tableOptions}
            fieldOptions={fieldOptions}
            businessScopeCandidates={businessScopeCandidates}
            currentTableValue={currentTableValue}
            currentFieldValues={currentFieldValues}
            currentBusinessScopeKey={currentBusinessScopeKey}
            multiField={multiField}
            dataMatchReason={String(selectedBusinessScope?.reason ?? selectedFieldCandidate?.reason ?? selectedTableCandidate?.reason ?? '按问题自动匹配数据口径')}
            dashboardChoiceUseful={dashboardChoiceUseful}
            dashboardOptions={dashboardOptions}
            currentDashboardValue={currentDashboardValue}
            newDashboardOptionValue={newDashboardOptionValue}
            newDashboardSelected={isNewDashboardSelection}
            dashboardNeedsConfirmation={dashboardNeedsConfirmation}
            dashboardCandidatesCount={dashboardCandidates.length}
            selectedDashboardLabel={selectedDashboardLabel}
            matchedDashboard={matchedDashboard}
            dashboardHint={dashboardHint}
            semanticMatch={semanticMatch}
            selectionDirty={selectionDraft.dirty === true}
            hasConfirmableMatch={hasConfirmableMatch}
            busy={busy}
            matchConfirming={matchConfirming}
            awaitingConfirmation={awaitingMatchConfirmation}
            onTableChange={(value) => {
              setSelectionDraft((draft) => ({ ...draft, tableKey: value, fieldIds: undefined, dirty: true }));
              invalidateSelection(buildWebAgentSelection({ tableKey: value, fieldIds: [] }));
            }}
            onFieldChange={(fieldIds) => {
              setSelectionDraft((draft) => ({ ...draft, fieldIds, dirty: true }));
              invalidateSelection(buildWebAgentSelection({ fieldIds }));
            }}
            onBusinessScopeChange={(businessScopeKey) => {
              setSelectionDraft((draft) => ({ ...draft, businessScopeKey, dirty: true }));
              invalidateSelection(buildWebAgentSelection({ businessScopeKey }));
            }}
            onDashboardChange={selectDashboard}
            onConfirm={confirmSelection}
          />
          <AiAssistantPlanSections
            visible={showConfirmedAiAssistantPlan}
            compositeRelationship={hasCompositeRelationshipMatch}
            profileMatches={profileMatches}
            semanticPlan={semanticQueryPlan}
            analysisSteps={analysisSteps}
            suggestedCharts={suggestedCharts}
            risks={risks}
            notes={notes}
            llmError={llmPlan?.error}
            commands={commandCards}
            actionStates={actionStates}
            getLockReason={commandLockReason}
            onRun={(command) => void runCommandAction(command)}
            onRunAlternate={(command, alternateAction) => void runCommandAction({
              ...command,
              action: alternateAction,
              risk: 'normal',
              title: `${command.title}（显式重复创建）`,
            }, getAgentCommandActionKey(command))}
            onOpenResult={(nextResult) => void openActionResult(nextResult)}
            onCopy={(command) => void copyCommand(command)}
          />
        </>
      ) : !busy ? (
        <Empty title="还没有分析计划" description="输入问题后生成，系统会先匹配数据口径。" />
      ) : null}
    </div>
  );
}
