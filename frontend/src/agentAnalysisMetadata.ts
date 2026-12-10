import { normalizeAgentAggregation, type AgentCommandAction } from './agentActionModel';
import type { AgentAnalysisDefinition, AgentAnalysisReceipt, DashboardDataPayload } from './types';

export function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export function normalizeAgentAnalysisMetadata(action: AgentCommandAction) {
  const analysisDefinition = action.analysisDefinition && typeof action.analysisDefinition === 'object'
    ? cloneJson(action.analysisDefinition as AgentAnalysisDefinition)
    : undefined;
  const analysisReceipt = action.analysisReceipt && typeof action.analysisReceipt === 'object'
    ? cloneJson(action.analysisReceipt as AgentAnalysisReceipt)
    : undefined;
  return {
    analysisDefinition,
    analysisDefinitionDigest: String(action.analysisDefinitionDigest ?? analysisDefinition?.definitionDigest ?? '').trim() || undefined,
    analysisReceipt,
    analysisReceiptKey: String(action.analysisReceiptKey ?? analysisReceipt?.receiptKey ?? '').trim() || undefined,
  };
}

export function normalizeAgentChartMetadata(action: AgentCommandAction) {
  const bins = Number(action.histogramBins ?? action.bins);
  return {
    secondaryDimension: String(action.secondaryDimension ?? action.seriesDimension ?? '').trim() || undefined,
    secondaryMeasure: String(action.secondaryMeasure ?? action.yMeasure ?? '').trim() || undefined,
    secondaryAggregation: normalizeAgentAggregation(action.secondaryAggregation),
    histogramBins: Number.isFinite(bins) ? Math.max(2, Math.min(50, Math.floor(bins))) : undefined,
    rankingMode: action.rankingMode === 'ranked' ? 'ranked' as const : undefined,
  };
}

export function findSavedAnalysisReceipt(payload: DashboardDataPayload, moduleKey: string) {
  const receipt = payload.config.dashboardModules.find((module) => module.moduleKey === moduleKey)?.config?.analysisReceipt;
  return receipt && typeof receipt === 'object' ? receipt as AgentAnalysisReceipt : undefined;
}
