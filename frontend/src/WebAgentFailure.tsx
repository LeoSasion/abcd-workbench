import Button from './Button';

import type { AgentRunRecord, WebAgentWorkflowState } from './types';

type WebAgentFailureProps = {
  run?: AgentRunRecord | null;
  workflow?: WebAgentWorkflowState | null;
  onRetry: () => void;
  onReconnect?: () => void;
};

export function WebAgentFailure({ run, workflow, onRetry, onReconnect }: WebAgentFailureProps) {
  if (onReconnect && run) {
    return (
      <section className="status-section agent-execution-result" role="alert">
        <div className="status-section-head"><strong>分析进度更新中断</strong></div>
        <p>任务可能仍在运行。重新连接只会查询原任务，不会重复提交。</p>
        <details><summary>任务编号</summary><code>{run.runKey}</code></details>
        <div className="status-actions"><Button size="small" onClick={onReconnect}>重新连接原任务</Button></div>
      </section>
    );
  }
  const timedOut = run?.status === 'timed-out';
  if (!timedOut && run?.status !== 'failed') return null;
  return (
    <section className="status-section agent-execution-result danger" role="alert">
      <div className="status-section-head">
        <strong>{run.error.requiresReview ? '执行结果待核对' : '分析未完成'}</strong>
        <span>{workflow?.stageLabel || (timedOut ? '超时' : '失败')}</span>
      </div>
      <p>{run.error.message || (run.error.requiresReview ? '暂时无法确认执行结果。' : timedOut ? '任务执行超时，请重试。' : '任务失败，请检查后重试。')}</p>
      {run.error.requiresReview ? (
        <p>请先核对原任务和操作记录，避免重复执行。任务编号 <code>{run.runKey}</code></p>
      ) : run.error.retryable && <div className="status-actions"><Button size="small" onClick={onRetry}>重新分析</Button></div>}
    </section>
  );
}
