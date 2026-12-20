import type { AgentSemanticQueryPlan } from './types';
import type { AgentActionExecutionResult, AgentCommandCard } from './agentActionModel';
import { actionConfirmationSignature, duplicateCommandFor, getAgentCommandActionKey } from './agentActionModel';
import { AiAssistantOperationDraftCard } from './AiAssistantOperationDraftCard';
import type { AgentActionState } from './useAgentActionController';

export function AiAssistantPlanSections({
  compositeRelationship,
  profileMatches,
  semanticPlan,
  analysisSteps,
  suggestedCharts,
  risks,
  notes,
  llmError,
  commands,
  actionStates,
  getLockReason,
  onRun,
  onOpenResult,
  onCopy,
}: {
  compositeRelationship: boolean;
  profileMatches: Array<Record<string, unknown>>;
  semanticPlan?: AgentSemanticQueryPlan;
  analysisSteps: string[];
  suggestedCharts: Array<{ title?: string; why?: string }>;
  risks: string[];
  notes: string[];
  llmError?: string;
  commands: AgentCommandCard[];
  actionStates: Record<string, AgentActionState>;
  getLockReason: (command: AgentCommandCard) => string;
  onRun: (command: AgentCommandCard, key: string) => void;
  onOpenResult: (result: AgentActionExecutionResult) => void;
  onCopy: (command: string) => void;
}) {
  const semanticStatus = ({
    ready: ['语义与关系已校验', '可进入受控执行'],
    'needs-clarification': ['字段仍有歧义', '需要选择字段'],
    'needs-relationship': ['缺少可用关系', '需要建立并预览关系'],
    'needs-validation': ['关系尚未验证', '需要核对匹配与膨胀风险'],
    'needs-executor': ['需拆分', '仅支持单表或一跳'],
  } as const)[semanticPlan?.status ?? 'ready'] ?? ['待确认', '请核对字段与关系'];
  const semanticBindings = semanticPlan?.fieldResolution?.bindings ?? [];
  const semanticTargets = semanticPlan?.joinPlan?.targets ?? [];
  return (
    <>
      {semanticPlan && (
        <section className="status-section agent-semantic-plan" data-testid="agent-semantic-query-plan">
          <div className="status-section-head"><strong>语义校验</strong><span>{semanticStatus[0]}</span></div>
          <div className={semanticPlan.autoExecutable ? 'status-note-list' : 'status-note-list warning'}>{semanticStatus[1]}</div>
          {(semanticBindings.length > 0 || semanticTargets.length > 0) && (
            <details>
              <summary>查看字段与关系依据</summary>
              <div className="status-note-list">
                <div>字段 {semanticBindings.length} 组 · 跨表 {semanticTargets.length} 个 · 最多规划 {semanticPlan.joinPlan?.maxHops ?? 3} 跳</div>
                {semanticBindings.filter((item) => item.status !== 'resolved').slice(0, 3).map((item, index) => (
                  <div className="warning" key={`semantic-binding-${index}`}>候选“{String(item.mention || '未命名字段')}”需要确认</div>
                ))}
                {semanticTargets.filter((item) => !item.selectedPath || (item.selectedPath as Record<string, unknown>).safe !== true).slice(0, 3).map((item, index) => (
                  <div className="warning" key={`semantic-target-${index}`}>到 {String(item.targetTable || '目标表')} 的关系路径不可直接执行</div>
                ))}
              </div>
            </details>
          )}
        </section>
      )}
      {!compositeRelationship && profileMatches.length > 0 && (
        <section className="status-section">
          <div className="status-section-head"><strong>字段画像命中</strong><span>{profileMatches.length} 个筛选值</span></div>
          <div className="agent-chart-grid">
            {profileMatches.slice(0, 4).map((match, index) => {
              const tableName = String(match.tableName ?? match.table ?? match.tableKey ?? '数据源');
              const field = String(match.field ?? '字段');
              const value = String(match.value ?? '');
              const count = match.count === undefined || match.count === null ? '' : `${String(match.count)} 行`;
              const distinct = match.distinctCount === undefined || match.distinctCount === null ? '' : `${String(match.distinctCount)} 组`;
              const summary = [count, distinct].filter(Boolean).join(' · ');
              return <article key={`${tableName}-${field}-${value}-${index}`}><strong>{tableName}-{field} = {value}</strong><span>{summary || String(match.reason ?? '已识别为字段内的分类取值，会作为局部筛选使用。')}</span></article>;
            })}
          </div>
        </section>
      )}
      {analysisSteps.length > 0 && (
        <section className="status-section">
          <div className="status-section-head"><strong>分析步骤</strong><span>{analysisSteps.length} 步</span></div>
          <ol className="agent-step-list">{analysisSteps.map((step, index) => <li key={`${step}-${index}`}>{step}</li>)}</ol>
        </section>
      )}
      {suggestedCharts.length > 0 && (
        <section className="status-section">
          <div className="status-section-head"><strong>图表建议</strong><span>{suggestedCharts.length} 个</span></div>
          <div className="agent-chart-grid">{suggestedCharts.map((chart, index) => <article key={`${chart.title ?? 'chart'}-${index}`}><strong>{chart.title || `图表 ${index + 1}`}</strong><span>{chart.why || '用于辅助理解数据结构和趋势。'}</span></article>)}</div>
        </section>
      )}
      {(risks.length > 0 || notes.length > 0 || llmError) && (
        <section className="status-section">
          <div className="status-section-head"><strong>注意事项</strong><span>{risks.length + notes.length + (llmError ? 1 : 0)} 条</span></div>
          <div className="status-note-list">
            {llmError && <div className="warning">{llmError}</div>}
            {risks.map((risk, index) => <div key={`risk-${index}`} className="warning">{risk}</div>)}
            {notes.map((note, index) => <div key={`note-${index}`}>{note}</div>)}
          </div>
        </section>
      )}
      {commands.length > 0 && (
        <section className="status-section">
          <div className="status-section-head"><strong>推荐动作</strong><span>{commands.length} 条建议</span></div>
          <div className="agent-command-list agent-action-list">
            {commands.map((command, index) => {
              const actionKey = getAgentCommandActionKey(command);
              const actionState = actionStates[actionKey];
              const alternate = duplicateCommandFor(command);
              const review = actionState?.phase === 'review' ? '执行结果待核对，请先检查目标和操作记录，避免重复写入。' : '';
              return (
                <AiAssistantOperationDraftCard
                  key={`${command.command}-${index}`}
                  command={command}
                  lockReason={review || getLockReason(command)}
                  busy={actionState?.phase === 'working'}
                  confirming={actionState?.signature === actionConfirmationSignature(command)}
                  completedResult={actionState?.result}
                  onRun={() => onRun(command, actionKey)}
                  alternateConfirming={Boolean(alternate && actionState?.signature === actionConfirmationSignature(alternate))}
                  alternateLockReason={alternate ? review || getLockReason(alternate) : ''}
                  onRunAlternate={alternate ? () => onRun(alternate, actionKey) : undefined}
                  onOpenResult={onOpenResult}
                  onCopy={() => onCopy(command.command)}
                />
              );
            })}
          </div>
        </section>
      )}
    </>
  );
}
