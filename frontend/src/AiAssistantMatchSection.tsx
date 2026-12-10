import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { AiAssistantDataMatchControl } from './AiAssistantDataMatchControl';
import type { AgentMatchTone } from './agentActionModel';
import type { AgentAskResponse } from './types';

type MatchRecord = Record<string, unknown>;
type AiAssistantMatchSectionProps = Record<
  'visible' | 'compositeRelationship' | 'dashboardChoiceUseful' | 'newDashboardSelected' | 'dashboardNeedsConfirmation' | 'selectionDirty' | 'hasConfirmableMatch' | 'busy' | 'matchConfirming' | 'awaitingConfirmation', boolean
> & Record<
  'currentTableValue' | 'currentBusinessScopeKey' | 'dataMatchReason' | 'currentDashboardValue' | 'newDashboardOptionValue' | 'selectedDashboardLabel' | 'dashboardHint', string
> & {
  result: AgentAskResponse;
  sectionTone: AgentMatchTone;
  leftTone: AgentMatchTone;
  rightTone: AgentMatchTone;
  relationshipMatch: MatchRecord;
  relationshipMappings: MatchRecord[];
  tableOptions: MatchRecord[];
  fieldOptions: MatchRecord[];
  businessScopeCandidates: MatchRecord[];
  currentFieldValues: string[];
  multiField: boolean;
  dashboardOptions: MatchRecord[];
  dashboardCandidatesCount: number;
  matchedDashboard: MatchRecord;
  semanticMatch: MatchRecord;
  onTableChange: (tableKey: string) => void;
  onFieldChange: (fieldIds: string[]) => void;
  onBusinessScopeChange: (scopeKey: string) => void;
  onDashboardChange: (dashboardKey: string) => void;
  onConfirm: () => void;
};

export function AiAssistantMatchSection({
  visible,
  result,
  sectionTone,
  leftTone,
  rightTone,
  compositeRelationship,
  relationshipMatch,
  relationshipMappings,
  tableOptions,
  fieldOptions,
  businessScopeCandidates,
  currentTableValue,
  currentFieldValues,
  currentBusinessScopeKey,
  multiField,
  dataMatchReason,
  dashboardChoiceUseful,
  dashboardOptions,
  currentDashboardValue,
  newDashboardOptionValue,
  newDashboardSelected,
  dashboardNeedsConfirmation,
  dashboardCandidatesCount,
  selectedDashboardLabel,
  matchedDashboard,
  dashboardHint,
  semanticMatch,
  selectionDirty,
  hasConfirmableMatch,
  busy,
  matchConfirming,
  awaitingConfirmation,
  onTableChange,
  onFieldChange,
  onBusinessScopeChange,
  onDashboardChange,
  onConfirm,
}: AiAssistantMatchSectionProps) {
  if (!visible) return null;
  return (
    <>
      <section className={`status-section agent-match-section ${sectionTone}`}>
        <div className="status-section-head">
          <strong>匹配对象</strong>
          <span>{result.matched?.selectionConfidence || '-'}</span>
        </div>
        <div className="agent-match-grid">
          <article className={leftTone}>
            <span>{compositeRelationship ? '复合关联 / 字段映射' : '数据表 / 字段'}</span>
            {compositeRelationship ? (
              <div className="agent-relationship-match">
                <div className="agent-relationship-tables">
                  <strong>{String((relationshipMatch.leftTable as Record<string, unknown>)?.name ?? '左侧数据表')}</strong>
                  <b>左连接</b>
                  <strong>{String((relationshipMatch.rightTable as Record<string, unknown>)?.name ?? '右侧数据表')}</strong>
                </div>
                <div className="agent-relationship-combinator"><span>字段规则</span><strong>全部字段同时满足</strong><em>{relationshipMappings.length} 组字段</em></div>
                <div className="agent-relationship-mappings">
                  {relationshipMappings.map((mapping, index) => (
                    <div key={`${String(mapping.leftField)}-${String(mapping.rightField)}-${index}`}>
                      <span>{String(mapping.leftField ?? '')}</span><b>=</b><span>{String(mapping.rightField ?? '')}</span>
                    </div>
                  ))}
                </div>
                {Array.isArray(relationshipMatch.relationFilters) && relationshipMatch.relationFilters.map((filter, index) => {
                  const item = filter as Record<string, unknown>;
                  return <Tag key={`${String(item.field)}-${index}`}>右表限定：{String(item.field)} 包含 {String(item.value)}</Tag>;
                })}
                <em>{String(relationshipMatch.reason ?? '按问题明确口径自动匹配')}</em>
              </div>
            ) : (
              <AiAssistantDataMatchControl
                tableOptions={tableOptions}
                fieldOptions={fieldOptions}
                businessScopeCandidates={businessScopeCandidates}
                currentTableValue={currentTableValue}
                currentFieldValues={currentFieldValues}
                currentBusinessScopeKey={currentBusinessScopeKey}
                multiField={multiField}
                reason={dataMatchReason}
                onTableChange={onTableChange}
                onFieldChange={onFieldChange}
                onBusinessScopeChange={onBusinessScopeChange}
              />
            )}
          </article>
          {dashboardChoiceUseful && (
            <article className={rightTone}>
              <span>仪表盘</span>
              {dashboardOptions.length > 0 ? (
                <select className="agent-match-select" value={currentDashboardValue} onChange={(event) => onDashboardChange(event.currentTarget.value)}>
                  {dashboardOptions.map((candidate) => (
                    <option key={String(candidate.key ?? candidate.name)} value={String(candidate.key ?? '')}>
                      {String(candidate.name ?? candidate.key ?? '未命名仪表盘')}
                    </option>
                  ))}
                  <option value={newDashboardOptionValue}>+ 新建仪表盘</option>
                </select>
              ) : newDashboardSelected ? (
                <strong>+ 新建仪表盘</strong>
              ) : dashboardCandidatesCount === 1 && !dashboardNeedsConfirmation ? (
                <strong>{selectedDashboardLabel}</strong>
              ) : (
                <strong>{String(matchedDashboard.name ?? matchedDashboard.key ?? '未明确')}</strong>
              )}
              <em>{dashboardHint}</em>
            </article>
          )}
        </div>
        <div className="agent-match-foot">
          <span>
            {semanticMatch.enabled
              ? semanticMatch.ok ? `语义匹配：${String(semanticMatch.model ?? 'LLM')}` : `语义匹配不可用：${String(semanticMatch.error ?? '已使用离线兜底')}`
              : '按当前规则匹配'}
            {selectionDirty ? ' · 待确认选择' : ''}
          </span>
          <Button size="small" theme="solid" disabled={!hasConfirmableMatch || busy || matchConfirming} loading={busy || matchConfirming} onClick={onConfirm}>
            {matchConfirming ? '确认中...' : '确认匹配并继续'}
          </Button>
        </div>
      </section>
      {!busy && awaitingConfirmation && (
        <section className="status-section agent-confirmation-gate">
          <div className="status-section-head"><strong>等待确认匹配</strong><span>未生成动作</span></div>
          <p>确认上面的{dashboardChoiceUseful ? '数据口径和目标仪表盘' : '数据口径'}后，再生成计划与操作草案。</p>
        </section>
      )}
    </>
  );
}
