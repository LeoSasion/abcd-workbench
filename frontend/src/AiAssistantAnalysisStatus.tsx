import { lazy, Suspense } from 'react';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { IconEyeOpened } from '@douyinfe/semi-icons';
import type { AgentActionExecutionResult, AiAssistantPhase } from './agentActionModel';
import { WebAgentFailure } from './WebAgentFailure';
import type { AgentAskResponse, AgentRunEvent, AgentRunRecord, WebAgentWorkflowState } from './types';
const AiAssistantContextEvidence = lazy(() => import('./AiAssistantContextEvidence'));
const AnalysisDefinitionPanel = lazy(() => import('./AnalysisDefinitionPanel'));
type AiAssistantAnalysisStatusProps = {
  result: AgentAskResponse | null;
  busy: boolean;
  matchConfirming: boolean;
  matchConfirmed: boolean;
  awaitingMatchConfirmation: boolean;
  elapsedSeconds: number;
  phase: AiAssistantPhase;
  heroSummary: string;
  actionResult: AgentActionExecutionResult | null;
  webAgentRun?: AgentRunRecord | null;
  progressHint?: string;
  webAgentWorkflow?: WebAgentWorkflowState | null;
  webAgentEvents?: AgentRunEvent[];
  onCurrentStepNode: (node: HTMLElement | null) => void;
  onCancel?: () => void;
  onReconnect?: () => void;
  onModifyMatch: () => void;
  onOpenResult: (result: AgentActionExecutionResult) => void;
  onDismissResult: () => void;
  onRetry: () => void;
};
export function AiAssistantAnalysisStatus({
  result,
  busy,
  matchConfirming,
  matchConfirmed,
  awaitingMatchConfirmation,
  elapsedSeconds,
  phase,
  heroSummary,
  actionResult,
  webAgentRun,
  progressHint,
  webAgentWorkflow,
  webAgentEvents = [],
  onCurrentStepNode,
  onCancel,
  onReconnect,
  onModifyMatch,
  onOpenResult,
  onDismissResult,
  onRetry,
}: AiAssistantAnalysisStatusProps) {
  const latestEvent = webAgentEvents[webAgentEvents.length - 1];
  const webAgentStep = progressHint || webAgentRun?.currentStep || latestEvent?.message || webAgentWorkflow?.transitionReason || '';
  const progress = webAgentRun?.progress ?? latestEvent?.progress ?? null;
  const cancel = onCancel && <Button size="small" onClick={onCancel}>取消</Button>;
  const failurePanel = !busy
    ? <WebAgentFailure run={webAgentRun} workflow={webAgentWorkflow} onRetry={onRetry} onReconnect={onReconnect} />
    : null;
  if (busy && !result) {
    return (
      <div className="status-loading" role="status" ref={onCurrentStepNode}>
        <span>
          <strong>{webAgentWorkflow?.stageLabel || '正在识别需求'}</strong>
          <em>{webAgentStep || `已运行 ${elapsedSeconds} 秒`}</em>
        </span>
        {cancel}
        {progress !== null && <progress max="100" value={progress} aria-label={`进度 ${progress}%`} />}
      </div>
    );
  }
  if (onReconnect) return failurePanel;
  if (!result) return failurePanel;
  const llmPlan = result.llmPlan;
  return (
    <>
      <section className="agent-result-hero" ref={onCurrentStepNode}>
        <div>
          <span>{llmPlan?.ok ? `${llmPlan.provider ?? 'LLM'} · ${llmPlan.model ?? ''}` : '规则建议'}</span>
          <strong>{heroSummary}</strong>
          <em>
            意图：{result.intent || 'general'} ·
            {phase === 'confirming'
              ? ' 正在按确认对象生成'
              : awaitingMatchConfirmation
                ? ' 等待确认数据、字段或目标看板'
                : result.requiresConfirmation ? ' 含需确认的高影响操作' : ' 当前为只读或低风险'}
          </em>
        </div>
        <div className="agent-result-hero-actions">
          {phase === 'confirming'
            ? <Tag className="bi-info-tag">确认中</Tag>
            : awaitingMatchConfirmation
              ? <Tag color="orange">待确认</Tag>
              : result.requiresConfirmation ? <Tag color="orange">需确认</Tag> : <Tag className="bi-info-tag">计划已就绪</Tag>}
          {matchConfirmed && !busy && <Button size="small" onClick={onModifyMatch}>修改匹配</Button>}
        </div>
      </section>
      <Suspense fallback={null}><AiAssistantContextEvidence result={result} /></Suspense>
      {result.analysisDefinition && (
        <Suspense fallback={null}>
          <AnalysisDefinitionPanel definition={result.analysisDefinition} receipt={actionResult?.analysisReceipt ?? result.analysisReceipt} />
        </Suspense>
      )}
      {busy && (
        <section className="status-section agent-ask-progress" role="status" aria-live="polite">
          <div className="status-section-head">
            <strong>{webAgentWorkflow?.stageLabel || (matchConfirming ? '正在校验口径并更新计划' : '正在更新分析计划')}</strong>
            <span>{progress !== null ? `${progress}%` : `${elapsedSeconds} 秒`}</span>
          </div>
          <p>{webAgentStep || (matchConfirming ? '正在校验匹配与关系，随后生成动作草案。' : '正在根据当前问题更新分析计划。')}</p>
          {progress !== null && <progress max="100" value={progress} aria-label={`进度 ${progress}%`} />}
          {cancel && <div className="status-actions">{cancel}</div>}
        </section>
      )}
      {failurePanel}
      {actionResult && (
        <section className={`status-section agent-execution-result ${actionResult.tone ?? 'success'}`}>
          <div className="status-section-head"><strong>执行结果</strong><span>已完成</span></div>
          <div className="agent-execution-body">
            <div><strong>{actionResult.title}</strong><em>{actionResult.detail}</em></div>
            <div className="agent-execution-actions">
              {actionResult.dashboardKey && (
                <Button size="small" icon={<IconEyeOpened />} onClick={() => onOpenResult(actionResult)}>打开看板</Button>
              )}
              <Button size="small" onClick={onDismissResult}>收起</Button>
            </div>
          </div>
        </section>
      )}
    </>
  );
}
