import { useRef, useState } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  readStoredAgentActionLog,
  writeStoredAgentActionLog,
} from './aiAssistantState';
import {
  getAgentCommandActionKey,
  isAgentCommandWriteForReadOnly,
  normalizeAgentActionForReadOnly,
  type AgentActionExecutionResult,
  type AgentActionLogEntry,
  type AgentCommandAction,
  type AgentCommandCard,
} from './agentActionModel';
import type { WorkspaceRequestScope } from './workspaceClient';

export type AgentActionState = { busy?: boolean; confirming?: boolean; result?: AgentActionExecutionResult };

const ACTION_KIND_FLAGS: Record<string, { logged?: boolean; completed?: boolean }> = {
  'insert-widget': { logged: true, completed: true }, 'insert-recommended-widgets': { logged: true, completed: true },
  'copy-view': { logged: true, completed: true }, 'save-calculated-field': { logged: true, completed: true },
  'save-relationship': { logged: true, completed: true }, 'create-index': { logged: true, completed: true },
  'delete-dashboard': { logged: true },
};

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
  const [actionResult, setActionResult] = useState<AgentActionExecutionResult | null>(null);
  const [actionLog, setActionLog] = useState(() => readStoredAgentActionLog(requestScope));
  const actionLogRef = useRef(actionLog);
  const authorizeAction = (action: AgentCommandAction) => canExecuteWriteActions ? action : normalizeAgentActionForReadOnly(action);

  function resetActions() {
    setActionResult(null);
    setActionStates({});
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
    const commandAction = command.action ?? {};
    const actionKind = String(commandAction.kind ?? '');
    if (!ACTION_KIND_FLAGS[actionKind]?.logged) return;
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

  function adoptTrustedActionResult(
    command: AgentCommandCard,
    stateKey: string,
    commandAction: AgentCommandAction,
    trustedResult: AgentActionExecutionResult,
  ) {
    rememberAction(command, trustedResult);
    if (!isCurrent()) return;
    setActionResult(trustedResult);
    const actionKind = String(commandAction.kind ?? '');
    const completed = Boolean(command.writes || ACTION_KIND_FLAGS[actionKind]?.completed);
    setActionStates((current) => ({ ...current, [stateKey]: completed ? { result: trustedResult } : {} }));
    Toast.success(trustedResult.title ?? '动作已完成');
  }

  function rejectUnverifiedActionResult(stateKey: string, error: unknown) {
    if (!isCurrent()) return;
    setActionResult(null);
    setActionStates((current) => ({ ...current, [stateKey]: {} }));
    const detail = error instanceof Error ? error.message : '请刷新后复核';
    Toast.error(detail.includes('可能已提交') ? detail : `操作可能已提交但验证失败：${detail}`);
  }

  async function recoverAndAdoptTrustedResult(
    command: AgentCommandCard,
    stateKey: string,
    commandAction: AgentCommandAction,
    executionError: Error,
  ) {
    try {
      const trustedResult = await onReportActionResult(command, stateKey, null, executionError);
      adoptTrustedActionResult(command, stateKey, commandAction, trustedResult);
    } catch (verificationError) {
      rejectUnverifiedActionResult(stateKey, verificationError);
    }
  }

  async function runCommandAction(command: AgentCommandCard, stateKey = getAgentCommandActionKey(command)) {
    if (!isCurrent()) return;
    const commandAction = command.action ? authorizeAction(command.action) : undefined;
    if (!commandAction?.kind) {
      Toast.info('这个草案暂时只能复制命令，不能在网页内直接执行');
      return;
    }
    if (!canExecuteWriteActions && isAgentCommandWriteForReadOnly(command)) {
      Toast.warning('查看者不能确认或执行写入动作');
      return;
    }
    if ((command.risk === 'warning' || command.risk === 'danger') && !actionStates[stateKey]?.confirming) {
      setActionStates((current) => ({ ...current, [stateKey]: { ...current[stateKey], confirming: true } }));
      Toast.warning(command.risk === 'danger' ? '这是高风险操作，请再次点击确认执行' : '这是写入类操作，请再次点击确认执行');
      return;
    }
    setActionStates((current) => ({ ...current, [stateKey]: { ...current[stateKey], busy: true, confirming: false } }));
    try {
      await onConfirmAction(command, stateKey);
    } catch (error) {
      if (!isCurrent()) return;
      setActionStates((current) => ({
        ...current,
        [stateKey]: { ...current[stateKey], busy: false },
      }));
      Toast.error(error instanceof Error ? error.message : '操作确认失败');
      return;
    }

    let nextResult: AgentActionExecutionResult | null | void;
    try {
      if (!isCurrent()) throw new Error('工作区已切换，未执行操作');
      nextResult = await onRunAction(commandAction);
    } catch (error) {
      const executionError = error instanceof Error ? error : new Error('操作执行失败');
      await recoverAndAdoptTrustedResult(command, stateKey, commandAction, executionError);
      return;
    }

    if (!nextResult) {
      const missingResult = new Error('操作未返回可验证结果');
      await recoverAndAdoptTrustedResult(command, stateKey, commandAction, missingResult);
      return;
    }

    let trustedResult: AgentActionExecutionResult;
    try {
      trustedResult = await onReportActionResult(command, stateKey, nextResult);
    } catch (error) {
      rejectUnverifiedActionResult(stateKey, error);
      return;
    }
    adoptTrustedActionResult(command, stateKey, commandAction, trustedResult);
  }

  return [actionStates, actionResult, actionLog, resetActions,
    setActionResult, openActionResult, clearActionLog,
    runCommandAction] as const;
}
