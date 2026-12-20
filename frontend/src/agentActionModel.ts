import type { AgentActionVerificationReceipt, AgentAnalysisReceipt, AgentAskResponse, AgentRunRecord, DashboardFilterRule, DashboardValueFormat, DashboardWidget, DashboardWidgetRelationshipQuery, DataRelationshipConfig, DataRelationshipJoinType } from './types';
import { WIDGET_NAME } from './chartCapabilities';
import { normalizeFilterRuleArray } from './filterOperators';

export type AgentCommandRisk = 'normal' | 'warning' | 'danger';
export type AgentCommandAction = Record<string, unknown>;
export type AgentMatchTone = 'success' | 'warning' | 'muted';
export type AgentActionExecutionResult = {
  title: string;
  detail: string;
  dashboardKey?: string;
  widgetId?: string;
  tableKey?: string;
  tone?: AgentMatchTone;
  analysisReceipt?: AgentAnalysisReceipt;
  verificationReceipt?: AgentActionVerificationReceipt;
};
export type AiAssistantPhase = 'idle' | 'analyzing' | 'awaiting-match' | 'confirming' | 'ready' | 'completed';

export function describeAssistantPlan(
  result: AgentAskResponse | null,
  { busy, matchConfirmed, matchConfirming, hasConfirmableMatch, actionResult }: {
    busy: boolean;
    matchConfirmed: boolean;
    matchConfirming: boolean;
    hasConfirmableMatch: boolean;
    actionResult: AgentActionExecutionResult | null;
  },
) {
  const awaitingMatchConfirmation = Boolean(result && !matchConfirmed && hasConfirmableMatch && !matchConfirming);
  const showConfirmedAiAssistantPlan = Boolean(result && !busy && (!hasConfirmableMatch || matchConfirmed));
  const agentPhase: AiAssistantPhase = matchConfirming
    ? 'confirming'
    : busy ? 'analyzing'
      : awaitingMatchConfirmation ? 'awaiting-match'
        : actionResult ? 'completed'
          : result ? 'ready' : 'idle';
  const duplicateWidgetAction = (result?.recommendedCommands ?? [])
    .map((command) => command.action)
    .find((action) => action?.kind === 'open-dashboard' && Number(action.duplicateCount ?? 0) > 0);
  const heroSummary = agentPhase === 'confirming'
    ? '正在按确认的对象生成分析计划'
    : awaitingMatchConfirmation
      ? '已识别分析意图，请先确认匹配对象'
      : duplicateWidgetAction
        ? `看板中已有 ${Number(duplicateWidgetAction.duplicateCount)} 个相同口径组件，本次不重复创建`
        : result?.llmPlan?.plan?.summary || '已生成分析建议';
  return { agentPhase, awaitingMatchConfirmation, showConfirmedAiAssistantPlan, heroSummary };
}

export type AgentActionLogEntry = {
  id: string;
  createdAt: string;
  actionKind: string;
  resultTitle: string;
  resultDetail: string;
  dashboardKey?: string;
  widgetId?: string;
  analysisDefinitionDigest?: string;
  analysisReceiptKey?: string;
};
export type AgentCommandCard = AgentAskResponse['recommendedCommands'][number] & {
  title: string;
  subtitle: string;
  risk: AgentCommandRisk;
  action?: AgentCommandAction;
  actionLabel: string;
};
export type AgentSelectionDraft = {
  fieldIds?: string[];
  tableKey?: string;
  dashboardKey?: string;
  businessScopeKey?: string;
  dirty?: boolean;
};

export function getVerifiedAgentActionResult(
  runResult: AgentRunRecord['result'],
  actionKey: string,
  actionKind: string,
): AgentActionExecutionResult {
  const executionRecord = runResult.actionExecutions?.[actionKey];
  const verificationReceipt = executionRecord?.verificationReceipt;
  if (
    executionRecord?.status !== 'completed'
    || verificationReceipt?.status !== 'verified'
    || executionRecord.actionKind !== actionKind
    || !executionRecord.result
    || typeof executionRecord.result !== 'object'
    || Array.isArray(executionRecord.result)
  ) {
    const reason = verificationReceipt?.reason || executionRecord?.message || '服务端未返回 verified 回执';
    throw new Error(`操作可能已提交但验证失败：${reason}`);
  }
  const serverResult = executionRecord.result;
  const trustedPayload = { ...serverResult };
  delete trustedPayload.undoAction;
  delete trustedPayload.openAction;
  delete trustedPayload.openLabel;
  return {
    ...trustedPayload,
    title: typeof serverResult.title === 'string' && serverResult.title.trim()
      ? serverResult.title : '操作已通过服务端验证',
    detail: typeof serverResult.detail === 'string' && serverResult.detail.trim()
      ? serverResult.detail : executionRecord.message || verificationReceipt.reason || '已核对持久化状态与审计回执。',
    dashboardKey: typeof serverResult.dashboardKey === 'string' ? serverResult.dashboardKey : undefined,
    widgetId: typeof serverResult.widgetId === 'string' ? serverResult.widgetId : undefined,
    tableKey: typeof serverResult.tableKey === 'string' ? serverResult.tableKey : undefined,
    tone: 'success',
    analysisReceipt: executionRecord.analysisReceipt,
    verificationReceipt,
  };
}

const RECORDED_ACTION_KINDS = new Set([
  'copy-view', 'create-index', 'delete-dashboard', 'insert-recommended-widgets',
  'insert-widget', 'save-calculated-field', 'save-relationship',
]);

export function isRecordedAction(kind: string) {
  return RECORDED_ACTION_KINDS.has(kind);
}

const AGENT_WRITE_ACTION_KINDS = new Set([
  ...RECORDED_ACTION_KINDS, 'delete-calculated-field', 'open-config-code',
  'restore-dashboard-snapshot', 'show-recommendations',
]);

export function isAgentWriteAction(action: AgentCommandAction | null | undefined): boolean {
  const kind = String(action?.kind ?? '');
  return AGENT_WRITE_ACTION_KINDS.has(kind) || (kind === 'open-dashboard' && action?.editMode === true);
}

export function isAgentCommandWrite(command: AgentCommandCard): boolean {
  return Boolean(command.writes || command.destructive || isAgentWriteAction(command.action));
}

export function normalizeAgentActionForReadOnly(action: AgentCommandAction): AgentCommandAction {
  if (String(action.kind ?? '') === 'open-dashboard') return { ...action, editMode: false };
  return action;
}

export function isAgentCommandWriteForReadOnly(command: AgentCommandCard): boolean {
  const action = command.action ? normalizeAgentActionForReadOnly(command.action) : undefined;
  return isAgentCommandWrite({ ...command, action });
}

export function actionConfirmationSignature(command: AgentCommandCard): string {
  return JSON.stringify([command.risk, command.title, command.command, command.action]);
}

export function duplicateCommandFor(command: AgentCommandCard): AgentCommandCard | null {
  const duplicate = command.action?.duplicateAction;
  if (!duplicate || typeof duplicate !== 'object' || Array.isArray(duplicate)) return null;
  return {
    ...command, action: duplicate as AgentCommandAction, writes: true,
    risk: command.risk === 'danger' ? 'danger' : 'warning',
    title: `${command.title}（显式重复创建）`,
  };
}

export function getAgentCommandActionKey(command: AgentCommandCard): string {
  const action = command.action ?? {};
  const serverKey = String(action.id || action.operationKey || '').trim();
  if (serverKey) return serverKey;
  return [
    String(action.kind ?? ''),
    String(action.dashboardKey ?? ''),
    String(action.tableKey ?? ''),
    String(action.field ?? ''),
    String(action.sourceViewKey ?? ''),
    String(action.relationKey ?? ''),
    String(action.name ?? ''),
    command.title,
  ].join(':');
}

const AGENT_MATCH_CONFIDENCE_GREEN_THRESHOLD = 0.85;

export function getAgentMatchConfidence(candidate: Record<string, unknown> | undefined): number | null {
  if (!candidate) return null;
  const confidence = Number(candidate.confidence);
  if (Number.isFinite(confidence)) return confidence;
  const score = Number(candidate.score);
  if (Number.isFinite(score)) return score > 1 ? score / 1000 : score;
  return null;
}

export function getAgentMatchTone(
  candidateCount: number,
  hasMatch: boolean,
  candidate: Record<string, unknown> | undefined,
): AgentMatchTone {
  if (!hasMatch) return 'muted';
  const confidence = getAgentMatchConfidence(candidate);
  if (confidence !== null && confidence >= AGENT_MATCH_CONFIDENCE_GREEN_THRESHOLD) return 'success';
  if (candidateCount > 1) return 'warning';
  if (confidence !== null && confidence < AGENT_MATCH_CONFIDENCE_GREEN_THRESHOLD) return 'warning';
  return 'success';
}

export function deriveAgentCommandAction(command: AgentAskResponse['recommendedCommands'][number]): AgentCommandAction | undefined {
  if (command.executable === false) return undefined;
  return command.action?.kind ? command.action : undefined;
}

function describeAgentAggregation(action: AgentCommandAction | undefined): string {
  const aggregation = String(action?.aggregation ?? '').toLowerCase();
  if (aggregation === 'sum') return '求和';
  if (aggregation === 'avg') return '平均';
  if (aggregation === 'count') return '计数';
  if (aggregation === 'count-distinct') return '去重计数';
  if (aggregation === 'min') return '最小值';
  if (aggregation === 'max') return '最大值';
  return aggregation || '聚合';
}

function describeAgentActionFilters(action: AgentCommandAction | undefined): string[] {
  const filters = Array.isArray(action?.filters) ? action.filters : [];
  return filters
    .map((filter) => {
      if (!filter || typeof filter !== 'object') return '';
      const item = filter as Record<string, unknown>;
      const field = String(item.field ?? '').trim();
      const operator = String(item.operator ?? 'equals').trim();
      const value = String(item.value ?? '').trim();
      if (!field || !value) return '';
      return operator === 'equals' ? `${field}=${value}` : `${field} ${operator} ${value}`;
    })
    .filter(Boolean);
}

export function describeAgentCommand(command: AgentAskResponse['recommendedCommands'][number]): AgentCommandCard {
  const action = deriveAgentCommandAction(command);
  const kind = String(action?.kind ?? '');
  const risk: AgentCommandRisk = command.risk === 'warning' || command.risk === 'danger'
    ? command.risk
    : 'normal';
  if (kind === 'insert-widget') {
    const filters = describeAgentActionFilters(action);
    const dimension = String(action?.dimension ?? '').trim();
    const measure = String(action?.measure ?? '').trim();
    const metricFormulaText = String(action?.metricFormulaText ?? '').trim();
    const metricFormulaName = String(action?.metricFormulaName ?? '').trim();
    const aggregation = metricFormulaText ? '自定义公式' : describeAgentAggregation(action);
    const metricText = metricFormulaName || measure || (String(action?.aggregation ?? '').trim() === 'count' ? '记录数' : '指标');
    const subtitle = dimension
      ? filters.length
        ? `按 ${filters.join('、')} 过滤后，按 ${dimension} 统计${metricText}并插入目标仪表盘。`
        : `按 ${dimension} 统计${metricText}并插入目标仪表盘。`
      : filters.length
        ? `按 ${filters.join('、')} 过滤后，对 ${metricText} 做${aggregation}并插入指标卡。`
        : `对 ${metricText} 做${aggregation}并插入目标仪表盘。`;
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle,
      actionLabel: '插入到看板',
    };
  }
  if (kind === 'insert-recommended-widgets') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '按推荐模板批量加入组件，适合快速搭初始分析区。',
      actionLabel: '批量加入',
    };
  }
  if (kind === 'copy-view') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '复制已有表格视图的字段、筛选、排序和搜索配置，生成一个可继续调整的新视图。',
      actionLabel: '创建视图',
    };
  }
  if (kind === 'save-calculated-field') {
    const name = String(action?.name ?? '新附加字段').trim();
    const formulaText = String(action?.formulaText ?? '').trim();
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: `在目标数据源保存附加字段“${name}”：${formulaText}。只写入口径元数据，不修改原始明细列。`,
      actionLabel: '保存口径',
    };
  }
  if (kind === 'save-relationship') {
    const mappings = Array.isArray(action?.fieldMappings) ? action.fieldMappings as Array<Record<string, unknown>> : [];
    const mappingText = mappings
      .map((mapping) => `${String(mapping.leftField ?? '')}=${String(mapping.rightField ?? '')}`)
      .filter((item) => item !== '=')
      .join('、');
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: mappingText ? `保存跨表关联：${mappingText}。后续看板和跨表组件可以复用这条关联。` : '保存跨表关联，后续看板和跨表组件可以复用。',
      actionLabel: '保存关系',
    };
  }
  if (kind === 'create-index') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '为高频筛选、排序或关联字段创建查询索引；不改业务数据，但会更新内部存储结构。',
      actionLabel: '创建索引',
    };
  }
  if (kind === 'delete-dashboard') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '删除仪表盘页面及其组件配置，不删除源数据；执行前需要二次确认。',
      actionLabel: '删除看板',
    };
  }
  if (kind === 'open-config-code') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '配置覆盖必须在配置代码面板内粘贴 JSON 并输入 APPLY，网页草案只负责打开入口。',
      actionLabel: '打开配置',
    };
  }
  if (kind === 'open-dashboard') {
    const duplicateCount = Number(action?.duplicateCount ?? 0);
    const existingWidgetTitle = String(action?.existingWidgetTitle ?? '').trim();
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: duplicateCount > 0
        ? `目标看板已有 ${duplicateCount} 个相同口径组件${existingWidgetTitle ? `“${existingWidgetTitle}”` : ''}，本次不会重复写入。`
        : '切到目标仪表盘，先确认已有组件。',
      actionLabel: duplicateCount > 0 ? '定位已有组件' : '打开看板',
    };
  }
  if (kind === 'show-recommendations') {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '切到对应数据源和看板，查看可加入的图表建议。',
      actionLabel: '查看推荐',
    };
  }
  const navigationActions: Record<string, [string, string]> = {
    'open-source': ['打开数据源', '切到对应数据源，查看字段画像和字段配置。'],
    'open-sources': ['打开数据源', '切到数据源列表，查看表和字段配置。'],
    'open-views': ['打开视图', '切到分析视图，查看已保存的字段、筛选和排序。'],
    'open-jobs': ['打开任务', '切到导入任务，查看导入记录和失败原因。'],
    'open-connectors': ['打开关联', '切到关联建模，查看关系图、候选关系和连接器。'],
    'open-system-status': ['打开体检', '打开系统体检面板；命令可复制后交由 CLIAgent 按受控流程执行。'],
  };
  if (navigationActions[kind]) {
    const [actionLabel, subtitle] = navigationActions[kind];
    return { ...command, action, risk, title: command.purpose, subtitle, actionLabel };
  }
  if (/\bvalidate-config\b/.test(command.command)) {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: '只检查配置引用是否完整，适合写入前确认系统状态。',
      actionLabel: '复制命令',
    };
  }
  if (/run_preflight_checks\.ps1/.test(command.command)) {
    return {
      ...command,
      action,
      risk,
      title: command.purpose,
      subtitle: command.command.includes('-PlanOnly')
        ? '只预览本轮应该跑哪一层质量检查，不会执行构建、重启或视觉检查。'
        : '按当前改动自动选择并执行质量检查，可能包含构建、部署、回归或视觉审查，但不修改业务数据。',
      actionLabel: '复制命令',
    };
  }
  return {
    ...command,
    action,
    risk,
    title: command.purpose,
    subtitle: command.destructive
      ? '这是高风险操作，网页端暂不直接执行。请先确认影响范围。'
      : command.writes
        ? '这是写入类操作，当前网页端还没有对应的结构化执行器。'
        : '这是只读检查命令，当前保留为操作日志；复制后请交由 CLIAgent 按认证与作用域约束执行。',
    actionLabel: '复制命令',
  };
}

function commandCardKey(command: Pick<AgentCommandCard, 'command'>): string {
  return command.command.replace(/\s+/g, ' ').trim();
}

export function buildAgentCommandCards(
  commands: AgentAskResponse['recommendedCommands'],
  safeCommands: string[],
): AgentCommandCard[] {
  const cards = commands.map(describeAgentCommand);
  const seen = new Set(cards.map(commandCardKey));
  for (const command of safeCommands) {
    const normalized = command.replace(/\s+/g, ' ').trim();
    if (!normalized || seen.has(normalized)) continue;
    const card = describeAgentCommand({
      purpose: 'LLM 建议先执行的只读检查',
      command,
      writes: false,
      destructive: false,
      requiresConfirmation: false,
    });
    cards.push(card);
    seen.add(normalized);
  }
  const actionableCards = cards.filter((card) => Boolean(card.action?.kind));
  const focusedTaskCards = actionableCards.filter((card) => {
    const kind = String(card.action?.kind ?? '');
    return isRecordedAction(kind)
      || (kind === 'open-dashboard' && Boolean(card.action?.widgetId));
  });
  if (focusedTaskCards.length) return focusedTaskCards;
  return actionableCards.length ? actionableCards : cards;
}

export function normalizeAgentWidgetType(value: unknown, allowedTypes?: Iterable<string>): DashboardWidget['type'] {
  const type = String(value ?? 'metric');
  const allowed = new Set(allowedTypes ?? Object.keys(WIDGET_NAME));
  return allowed.has(type)
    ? type as DashboardWidget['type']
    : 'metric';
}

export function normalizeAgentAggregation(value: unknown): DashboardWidget['aggregation'] {
  const aggregation = String(value ?? 'sum').replace('_', '-');
  return (['count', 'count-distinct', 'sum', 'avg', 'max', 'min'] as NonNullable<DashboardWidget['aggregation']>[]).includes(aggregation as NonNullable<DashboardWidget['aggregation']>)
    ? aggregation as DashboardWidget['aggregation']
    : 'sum';
}

export function normalizeAgentRelationshipAggregation(value: unknown): DashboardWidgetRelationshipQuery['aggregation'] {
  return String(value ?? '') === 'match-rate' ? 'match-rate' : normalizeAgentAggregation(value) ?? 'sum';
}

export type AgentRelationshipDefinition = Pick<
  DataRelationshipConfig,
  'leftTableKey' | 'rightTableKey' | 'fieldMappings' | 'relationFilters' | 'preAggregation' | 'joinType'
>;

export function normalizeAgentRelationshipDefinition(value: unknown): AgentRelationshipDefinition {
  const raw = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  const fieldMappings = Array.isArray(raw.fieldMappings)
    ? raw.fieldMappings
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
      .map((item) => ({ leftField: String(item.leftField ?? '').trim(), rightField: String(item.rightField ?? '').trim() }))
      .filter((item) => item.leftField && item.rightField)
    : [];
  const relationFilters = Array.isArray(raw.relationFilters)
    ? raw.relationFilters
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
      .map((item) => ({
        side: 'right' as const,
        field: String(item.field ?? '').trim(),
        operator: String(item.operator ?? 'contains') as DataRelationshipConfig['relationFilters'][number]['operator'],
        value: String(item.value ?? ''),
        enabled: item.enabled !== false,
      }))
      .filter((item) => item.field)
    : [];
  const joinTypeValue = String(raw.joinType ?? 'left');
  const joinType = (joinTypeValue === 'inner' || joinTypeValue === 'lookup' ? joinTypeValue : 'left') as DataRelationshipJoinType;
  return {
    leftTableKey: String(raw.leftTableKey ?? '').trim(),
    rightTableKey: String(raw.rightTableKey ?? '').trim(),
    fieldMappings,
    relationFilters,
    preAggregation: raw.preAggregation && typeof raw.preAggregation === 'object'
      ? raw.preAggregation as DataRelationshipConfig['preAggregation']
      : null,
    joinType,
  };
}

export function normalizeAgentValueFormat(value: unknown): DashboardValueFormat {
  const format = String(value ?? 'auto');
  return (['auto', 'plain', 'compact', 'currency', 'percent'] as DashboardValueFormat[]).includes(format as DashboardValueFormat)
    ? format as DashboardValueFormat
    : 'auto';
}

export function normalizeAgentActionFilters(filters: unknown, columns: string[] = []): DashboardFilterRule[] {
  return normalizeFilterRuleArray(filters, columns.length ? columns : null, 'equals',
    (_field, index) => `agent-filter-${Date.now()}-${index}`);
}
