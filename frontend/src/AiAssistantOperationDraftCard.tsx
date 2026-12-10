import { useState } from 'react';
import Button from './Button';
import { IconCopyStroked, IconEyeOpened, IconPlus } from '@douyinfe/semi-icons';
import type {
  AgentActionExecutionResult,
  AgentCommandAction,
  AgentCommandCard,
} from './agentActionModel';

export function AiAssistantOperationDraftCard({
  command,
  lockReason,
  busy,
  confirming,
  completedResult,
  onRun,
  onRunAlternate,
  onOpenResult,
  onCopy,
}: {
  command: AgentCommandCard;
  lockReason: string;
  busy: boolean;
  confirming: boolean;
  completedResult?: AgentActionExecutionResult | null;
  onRun: () => void;
  onRunAlternate: (action: AgentCommandAction) => void;
  onOpenResult: (result: AgentActionExecutionResult) => void;
  onCopy: () => void;
}) {
  const [alternateConfirming, setAlternateConfirming] = useState(false);
  const hasAction = Boolean(command.action?.kind);
  const duplicateAction = command.action?.duplicateAction && typeof command.action.duplicateAction === 'object'
    ? command.action.duplicateAction as AgentCommandAction
    : null;
  const hasCompletedResult = completedResult?.verificationReceipt?.status === 'verified';
  const canOpenCompletedResult = Boolean(hasCompletedResult && (completedResult?.dashboardKey || completedResult?.tableKey));
  const requiresExplicitConfirm = command.risk === 'warning' || command.risk === 'danger';
  const canRun = canOpenCompletedResult || (!hasCompletedResult && hasAction && !lockReason);
  const riskLabel = hasCompletedResult
    ? '已执行'
    : command.risk === 'danger' ? '高风险' : command.risk === 'warning' ? '需确认' : '低风险';
  const buttonText = hasCompletedResult
    ? canOpenCompletedResult ? completedResult?.dashboardKey ? '打开看板' : '打开数据源' : '已完成'
    : canRun && requiresExplicitConfirm && confirming ? '确认执行' : command.actionLabel;
  const handleRunClick = () => {
    if (hasCompletedResult && completedResult) {
      if (canOpenCompletedResult) onOpenResult(completedResult);
      return;
    }
    onRun();
  };
  return (
    <article className={`agent-command-card agent-operation-draft-card ${command.risk}${hasCompletedResult ? ' completed' : ''}${lockReason ? ' locked' : ''}${confirming && !hasCompletedResult ? ' confirming' : ''}`}>
      <div className="agent-operation-main">
        <div className="agent-operation-title-row">
          <strong>{command.title}</strong>
          <span>{riskLabel}</span>
        </div>
        <em>{lockReason || command.subtitle}</em>
        {!hasCompletedResult && canRun && requiresExplicitConfirm && confirming && (
          <p>再次点击“{command.actionLabel}”会写入配置或结构变更；执行后仍会保留命令日志。</p>
        )}
        <details className="agent-technical-details">
          <summary>技术详情</summary>
          <code>{command.command}</code>
          <Button size="small" icon={<IconCopyStroked />} onClick={onCopy}>复制命令</Button>
        </details>
      </div>
      <div className="agent-command-actions">
        {(hasAction || hasCompletedResult) && (
          <Button
            size="small"
            theme="solid"
            className={`agent-run-button ${hasCompletedResult ? 'completed' : command.risk}`}
            icon={canOpenCompletedResult ? <IconEyeOpened /> : <IconPlus />}
            disabled={!canRun}
            loading={!hasCompletedResult && busy}
            onClick={handleRunClick}
          >
            {buttonText}
          </Button>
        )}
        {duplicateAction && !hasCompletedResult && (
          <Button
            size="small"
            type="warning"
            onClick={() => {
              if (!alternateConfirming) {
                setAlternateConfirming(true);
                return;
              }
              setAlternateConfirming(false);
              onRunAlternate(duplicateAction);
            }}
          >
            {alternateConfirming ? '确认仍要新建' : '仍要再建一个'}
          </Button>
        )}
      </div>
    </article>
  );
}
