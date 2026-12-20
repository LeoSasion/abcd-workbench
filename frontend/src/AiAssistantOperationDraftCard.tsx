import Button from './Button';
import { IconCopyStroked, IconEyeOpened, IconPlus } from '@douyinfe/semi-icons';
import type {
  AgentActionExecutionResult,
  AgentCommandCard,
} from './agentActionModel';

export function AiAssistantOperationDraftCard({
  command,
  lockReason,
  busy,
  confirming,
  completedResult,
  onRun,
  alternateConfirming,
  alternateLockReason,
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
  alternateConfirming: boolean;
  alternateLockReason: string;
  onRunAlternate?: () => void;
  onOpenResult: (result: AgentActionExecutionResult) => void;
  onCopy: () => void;
}) {
  const hasAction = Boolean(command.action?.kind);
  const hasCompletedResult = completedResult?.verificationReceipt?.status === 'verified';
  const canOpenCompletedResult = Boolean(hasCompletedResult && (completedResult?.dashboardKey || completedResult?.tableKey));
  const requiresExplicitConfirm = command.risk === 'warning' || command.risk === 'danger';
  const canRun = canOpenCompletedResult || (!hasCompletedResult && hasAction && !lockReason && !busy);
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
          <p>点击“确认执行”将写入配置或结构变更。</p>
        )}
        {onRunAlternate && !hasCompletedResult && !lockReason && alternateLockReason && <p>{alternateLockReason}</p>}
        {alternateConfirming && !alternateLockReason && !lockReason && <p>确认后会在看板中添加一个相同口径的组件。</p>}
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
        {onRunAlternate && !hasCompletedResult && (
          <Button
            size="small"
            type="warning"
            disabled={!canRun || Boolean(alternateLockReason)}
            onClick={onRunAlternate}
          >
            {alternateConfirming ? '确认仍要新建' : '仍要再建一个'}
          </Button>
        )}
      </div>
    </article>
  );
}
