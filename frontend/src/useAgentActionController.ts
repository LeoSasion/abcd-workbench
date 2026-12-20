import { useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  readStoredAgentActionLog,
  writeStoredAgentActionLog,
} from './aiAssistantState';
import {
  actionConfirmationSignature,
  isRecordedAction,
  getAgentCommandActionKey,
  isAgentCommandWriteForReadOnly,
  normalizeAgentActionForReadOnly,
  type AgentActionExecutionResult,
  type AgentActionLogEntry,
  type AgentCommandAction,
  type AgentCommandCard,
} from './agentActionModel';
import type { WorkspaceRequestScope } from './workspaceClient';

export type AgentActionState =
  | { phase: 'idle' | 'working' | 'review'; signature?: never; result?: never }
  | { phase: 'confirming'; signature: string; result?: never }
  | { phase: 'completed'; result: AgentActionExecutionResult; signature?: never };

export function useAgentActionController({
  onRunAction,
  onConfirmAction,
  onReportActionResult,
  requestScope,
  isCurrent,
  canExecuteWriteActions = true,
}: {
  onRunAction: (action: AgentCommandAction) => Promise<AgentActionExecutionResult | null | void>;
  onConfirmAction: (command: AgentCommandCard, actionKey: string) => Promise<void>;
  onReportActionResult: (
    command: AgentCommandCard,
    actionKey: string,
    result: AgentActionExecutionResult | null,
    error?: Error,
  ) => Promise<AgentActionExecutionResult>;
  requestScope?: WorkspaceRequestScope;
  isCurrent: () => boolean;
  canExecuteWriteActions?: boolean;
}) {
  const [actionStates, setActionStates] = useState<Record<string, AgentActionState>>({});
  const statesRef = useRef(actionStates);
  const actionBusy = Object.values(actionStates).some((state) => state.phase === 'working');
  const [actionResult, publishResult] = useState<AgentActionExecutionResult | null>(null);
  const [actionLog, setActionLog] = useState(() => readStoredAgentActionLog(requestScope));
  const actionLogRef = useRef(actionLog);
  const authorizeAction = (action: AgentCommandAction) => canExecuteWriteActions ? action : normalizeAgentActionForReadOnly(action);

  function transition(key: string, next: AgentActionState) {
    statesRef.current = { ...statesRef.current, [key]: next };
    setActionStates(statesRef.current);
  }

  function setActionResult(result: AgentActionExecutionResult | null, key?: string) {
    if (result && result.verificationReceipt?.status !== 'verified') return;
    if (key && result) transition(key, { phase: 'completed', result });
    publishResult(result);
  }

  function resetActions() {
    setActionResult(null);
    statesRef.current = {};
    setActionStates(statesRef.current);
  }

  async function openActionResult(nextResult: AgentActionExecutionResult) {
    if (!isCurrent()) return;
    if (nextResult.verificationReceipt?.status !== 'verified') {
      Toast.warning('结果尚未通过服务端验证，不能据此导航');
      return;
    }
    const openAction: AgentCommandAction | null = nextResult.dashboardKey
      ? { kind: 'open-dashboard', dashboardKey: nextResult.dashboardKey, widgetId: nextResult.widgetId, editMode: false }
      : nextResult.tableKey ? { kind: 'open-source', tableKey: nextResult.tableKey } : null;
    if (!openAction) return;
    try {
      await onRunAction(normalizeAgentActionForReadOnly(openAction));
    } catch (error) {
      if (isCurrent()) Toast.error(error instanceof Error ? error.message : '定位结果失败');
    }
  }

  function patchActionLog(updater: (entries: AgentActionLogEntry[]) => AgentActionLogEntry[]) {
    const current = isCurrent();
    const nextLog = updater(current ? actionLogRef.current : readStoredAgentActionLog(requestScope)).slice(0, 20);
    actionLogRef.current = nextLog;
    writeStoredAgentActionLog(nextLog, requestScope);
    if (current) setActionLog(nextLog);
  }

  function clearActionLog() {
    if (!isCurrent()) return;
    patchActionLog(() => []);
    Toast.success('已清空 AI 操作记录');
  }

  function rememberAction(command: AgentCommandCard, nextResult: AgentActionExecutionResult) {
    const actionKind = String(command.action?.kind ?? '');
    if (!isRecordedAction(actionKind)) return;
    const createdAt = new Date().toISOString();
    patchActionLog((current) => [{
      id: `${createdAt}-${Math.random().toString(16).slice(2)}`,
      createdAt,
      actionKind,
      resultTitle: nextResult.title,
      resultDetail: nextResult.detail,
      dashboardKey: nextResult.dashboardKey,
      widgetId: nextResult.widgetId,
      analysisDefinitionDigest: nextResult.analysisReceipt?.definitionDigest,
      analysisReceiptKey: nextResult.analysisReceipt?.receiptKey,
    }, ...current]);
  }

  async function runCommandAction(command: AgentCommandCard, stateKey = getAgentCommandActionKey(command)) {
    // A second click must come from a render that actually displayed this decision.
    if (!isCurrent() || statesRef.current !== actionStates || actionBusy) return;
    const previous = actionStates[stateKey];
    if (previous?.phase === 'completed' || previous?.phase === 'review') return;
    const commandAction = command.action ? authorizeAction(command.action) : undefined;
    if (!commandAction?.kind) {
      Toast.info('这个草案暂时只能复制命令，不能在网页内直接执行');
      return;
    }
    if (!canExecuteWriteActions && isAgentCommandWriteForReadOnly(command)) {
      Toast.warning('查看者不能确认或执行写入动作');
      return;
    }
    const signature = actionConfirmationSignature(command);
    if ((command.risk === 'warning' || command.risk === 'danger') && previous?.signature !== signature) {
      transition(stateKey, { phase: 'confirming', signature });
      Toast.warning(command.risk === 'danger' ? '这是高风险操作，请再次点击确认执行' : '这是写入类操作，请再次点击确认执行');
      return;
    }
    const ticket = { phase: 'working' } as const;
    const current = () => statesRef.current[stateKey] === ticket && isCurrent();
    transition(stateKey, ticket);
    try {
      await onConfirmAction(command, stateKey);
    } catch (error) {
      if (!current()) return;
      transition(stateKey, { phase: 'idle' });
      Toast.error(error instanceof Error ? error.message : '操作确认失败');
      return;
    }
    if (statesRef.current[stateKey] !== ticket) return;
    let nextResult: AgentActionExecutionResult | null = null;
    let executionError: Error | undefined;
    try {
      if (!isCurrent()) throw new Error('工作区已切换，未执行操作');
      nextResult = await onRunAction(commandAction) || null;
      if (!nextResult) executionError = new Error('操作未返回可验证结果');
    } catch (error) {
      executionError = error instanceof Error ? error : new Error('操作执行失败');
    }

    // A lost business response may follow a successful commit. Verify once, never replay it.
    let trustedResult: AgentActionExecutionResult;
    try {
      trustedResult = await onReportActionResult(command, stateKey, nextResult, executionError);
      if (trustedResult.verificationReceipt?.status !== 'verified') throw new Error('服务端结果尚未核实');
    } catch (error) {
      if (!current()) return;
      setActionResult(null);
      transition(stateKey, { phase: isAgentCommandWriteForReadOnly(command) ? 'review' : 'idle' });
      const detail = error instanceof Error ? error.message : '请刷新后复核';
      Toast.error(detail.includes('可能已提交') ? detail : `操作可能已提交但验证失败：${detail}`);
      return;
    }
    rememberAction(command, trustedResult);
    if (!current()) return;
    const kind = String(commandAction.kind);
    const completed = command.writes || (kind !== 'delete-dashboard' && isRecordedAction(kind));
    setActionResult(trustedResult, completed ? stateKey : undefined);
    if (!completed) transition(stateKey, { phase: 'idle' });
    Toast.success(trustedResult.title ?? '动作已完成');
  }

  return [actionStates, actionResult, actionLog, resetActions,
    setActionResult, openActionResult, clearActionLog,
    runCommandAction, actionBusy] as const;
}
