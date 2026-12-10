import Button from './Button';

import type { AgentRunRecord, WebAgentWorkflowState } from './types';

type WebAgentFailureProps = {
  run?: AgentRunRecord | null;
  workflow?: WebAgentWorkflowState | null;
  onRetry: () => void;
};

export function WebAgentFailure({ run, workflow, onRetry }: WebAgentFailureProps) {
  const timedOut = run?.status === 'timed-out';
  if (!timedOut && run?.status !== 'failed') return null;
  return (
    <section className="status-section agent-execution-result danger" role="alert">
      <div className="status-section-head">
        <strong>分析未完成</strong>
        <span>{workflow?.stageLabel || (timedOut ? '超时' : '失败')}</span>
      </div>
      <p>{run.error.message || (timedOut ? '任务执行超时，请重试。' : '任务失败，请检查后重试。')}</p>
      {run.error.retryable && <div className="status-actions"><Button size="small" onClick={onRetry}>重新分析</Button></div>}
    </section>
  );
}
