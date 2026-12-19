import type { AgentAskResponse } from './types';

function shortenDigest(value: string | undefined) {
  const digest = String(value ?? '').trim();
  if (digest.length <= 20) return digest;
  const separator = digest.indexOf(':');
  const prefix = separator >= 0 ? digest.slice(0, separator + 1) : '';
  const body = separator >= 0 ? digest.slice(separator + 1) : digest;
  return `${prefix}${body.slice(0, 12)}…`;
}

function describeSource(sourceType: string | undefined, readOnly: boolean | undefined) {
  if (sourceType === 'builtin') return readOnly ? '内置只读' : '内置';
  if (sourceType === 'workspace') return readOnly ? '工作区只读' : '工作区';
  if (sourceType) return readOnly ? `${sourceType}（只读）` : sourceType;
  return readOnly ? '只读资源' : '来源未标注';
}

export default function AiAssistantContextEvidence({ result }: { result: AgentAskResponse }) {
  const businessContextReceipt = result.businessContextReceipt;
  const knowledgeReferences = (businessContextReceipt?.references ?? []).filter((item) => (
    item.sourceType === 'business-knowledge' && item.name
  ));
  const webAgentContextReceipt = result.webAgentContextReceipt;
  const domainPack = webAgentContextReceipt?.domainPack;
  const domainPackKey = String(domainPack?.packKey ?? '').trim();
  const hasDomainPack = Boolean(domainPack && domainPackKey && domainPackKey !== 'none');
  const contextDigest = shortenDigest(webAgentContextReceipt?.contextDigest);
  const webAgentContextEvidence = webAgentContextReceipt
    ? hasDomainPack
      ? [
        `领域包 ${String(domainPack?.name ?? domainPackKey)}`,
        domainPack?.version ? `版本 ${domainPack.version}` : '',
        domainPack?.providerKey ? `提供方 ${domainPack.providerKey}` : '',
        `来源 ${describeSource(domainPack?.sourceType, domainPack?.readOnly)}`,
        contextDigest ? `上下文摘要 ${contextDigest}` : '',
      ].filter(Boolean).join(' · ')
      : [
        '公共语义（未启用领域增强包）',
        `来源 ${describeSource(
          webAgentContextReceipt.coreSemantics?.sourceType,
          webAgentContextReceipt.coreSemantics?.readOnly,
        )}`,
        contextDigest ? `上下文摘要 ${contextDigest}` : '',
      ].filter(Boolean).join(' · ')
    : '';
  const chartReceipt = result.chartRecommendationReceipt;
  const chartAction = chartReceipt?.action;
  const chartFallback = chartAction?.fallback && typeof chartAction.fallback === 'object' ? chartAction.fallback : null;
  const fallbackReasons = Array.isArray(chartFallback?.reasons)
    ? chartFallback.reasons.map((item) => String(item)).filter(Boolean)
    : [];
  const chartLabel = (type: string) => {
    const candidate = [...(chartReceipt?.recommendations ?? []), ...(chartReceipt?.rejected ?? [])]
      .find((item) => String(item.chartType ?? '') === type);
    return String(candidate?.label ?? type);
  };
  const requestedChartType = String(chartAction?.requestedType ?? '');
  const effectiveChartType = String(chartAction?.effectiveType ?? '');
  const cost = result.efficiency;
  if (!cost && !webAgentContextReceipt && !knowledgeReferences.length && !effectiveChartType && !fallbackReasons.length) return null;
  return (
    <section
      className="status-section agent-context-evidence"
      aria-label={webAgentContextReceipt ? 'WebAgent 上下文' : '分析依据'}
    >
      <div className="status-section-head">
        <strong>{webAgentContextReceipt ? 'WebAgent 上下文' : '分析依据'}</strong>
        <span>
          {webAgentContextReceipt
            ? `回执身份 ${webAgentContextReceipt.agentIdentity || 'web-agent'}`
            : businessContextReceipt?.matchedCount
              ? `已读取 ${businessContextReceipt.matchedCount} 项上下文`
              : '能力约束已校验'}
        </span>
      </div>
      {webAgentContextEvidence && <p>上下文回执记录：{webAgentContextEvidence}</p>}
      {knowledgeReferences.length > 0 && <p>业务知识：{knowledgeReferences.map((item) => item.name).join('、')}</p>}
      {cost && Array.isArray(cost.calls) && <details>
        <summary>本次规划用时 {cost.elapsedMs} 毫秒 · {cost.calls.length ? '模型调用 ' + cost.calls.length + ' 次' : '本地处理'}</summary>
        <p>检查 {cost.profileColumns} 列取值，其中 {cost.groupedColumns} 列做了全列分组。耗时不含排队和后续操作。</p>
        {cost.calls.map((call, i) => <p key={i}>
          {{ brief: '简要规划', match: '匹配对象', plan: '分析规划' }[call.stage]}
          {call.ok ? '' : '（未取得有效结果）'} · {call.ms} 毫秒 · 输入 {call.inputChars} 字符 ·
          {call.inputTokens == null || call.outputTokens == null ? ' 未返回完整用量' :
            ' 输入 ' + call.inputTokens + ' / 输出 ' + call.outputTokens + ' Token'}
          {call.cacheHits != null && ' · 缓存命中 ' + call.cacheHits + ' Token'}
        </p>)}
      </details>}
      {effectiveChartType && (
        <p>
          图表能力：{requestedChartType && requestedChartType !== effectiveChartType
            ? `${chartLabel(requestedChartType)}已降级为${chartLabel(effectiveChartType)}`
            : chartLabel(effectiveChartType)}
          {fallbackReasons.length ? `；${fallbackReasons.join('；')}` : ''}
        </p>
      )}
    </section>
  );
}
