import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import { isActiveOperationStatus, isOperationReceiptStatus, isTerminalOperationStatus } from './operationStatus';
import type {
  AgentRunEvent,
  AgentRunRecord,
  WebAgentSessionRecord,
  WebAgentWorkflowState,
} from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

export type WebAgentSelection = {
  tableKey?: string;
  fieldIds?: string[];
  businessScopeKey?: string;
  dashboardKey?: string;
  relationship?: Record<string, unknown>;
};

export type WebAgentRequestOptions = { signal?: AbortSignal; requestScope: WorkspaceRequestScope };

export type WebAgentRunRequest = {
  eventType: 'start-request' | 'update-selection' | 'confirm-match' | 'confirm-action' | 'action-result';
  prompt?: string;
  sessionKey?: string;
  previousRunKey?: string;
  requestId: string;
  selection?: WebAgentSelection;
  selectionDigest?: string;
  planDigest?: string;
  actionKey?: string;
  action?: Record<string, unknown>;
  execution?: {
    success: boolean;
    message?: string;
    resumePlanning?: boolean;
    result?: Record<string, unknown>;
  };
  keepSession: boolean;
};

export type WebAgentRunResponse = {
  agentRun: AgentRunRecord;
  workflow: WebAgentWorkflowState;
  session: { sessionKey: string; keep: boolean };
  created: boolean;
};

const WEB_AGENT_EVENT_TYPES = new Set([
  'start-request', 'update-selection', 'confirm-match', 'confirm-action', 'action-result',
]);

const webAgentRunUpdatedAt = (run: AgentRunRecord): number => (
  Date.parse(run.updatedAt || run.createdAt || '') || 0
);

function isRestorableWebAgentRun(run: AgentRunRecord, sessionKey: string): boolean {
  if (!run.runKey || run.sessionKey !== sessionKey || !run.workflowKey) return false;
  if (!isObject(run.result)) return false;
  const request = isObject(run.request) ? run.request : {};
  const eventType = typeof request.eventType === 'string' ? request.eventType : '';
  if (!WEB_AGENT_EVENT_TYPES.has(eventType)) return false;
  if (eventType !== 'start-request'
    && (typeof request.previousRunKey !== 'string' || !request.previousRunKey.trim())) return false;
  const requestWorkflow = isObject(request.workflowState) ? request.workflowState : null;
  if (requestWorkflow && requestWorkflow.workflowKey !== run.workflowKey) return false;
  const resultAgentAsk = isObject(run.result.agentAsk) ? run.result.agentAsk : null;
  const resultWorkflow = run.result.workflow ?? resultAgentAsk?.workflow;
  if (resultWorkflow && resultWorkflow.workflowKey !== run.workflowKey) return false;
  return true;
}

function webAgentRunPreviousKey(run: AgentRunRecord): string {
  return isObject(run.request) && typeof run.request.previousRunKey === 'string'
    ? run.request.previousRunKey.trim()
    : '';
}

function hasCompleteWebAgentAncestry(
  run: AgentRunRecord,
  candidatesByKey: Map<string, AgentRunRecord>,
  anchorRunKey = '',
): boolean {
  const visited = new Set<string>();
  let cursor = run;
  while (!visited.has(cursor.runKey)) {
    if (cursor.runKey === anchorRunKey) return true;
    visited.add(cursor.runKey);
    const request = isObject(cursor.request) ? cursor.request : {};
    const previousRunKey = webAgentRunPreviousKey(cursor);
    if (request.eventType === 'start-request') return !anchorRunKey && !previousRunKey;
    const previousRun = candidatesByKey.get(previousRunKey);
    if (!previousRun || previousRun.sessionKey !== run.sessionKey
      || previousRun.workflowKey !== run.workflowKey) return false;
    cursor = previousRun;
  }
  return false;
}

export function selectWebAgentRunForRestore(
  agentSession: WebAgentSessionRecord,
  recentRuns: AgentRunRecord[],
): AgentRunRecord | null {
  const scopedCandidates = recentRuns
    .filter((run) => isRestorableWebAgentRun(run, agentSession.sessionKey));
  const candidatesByKey = new Map(scopedCandidates.map((run) => [run.runKey, run]));
  const currentRunKey = String(agentSession.currentRunKey || '').trim();
  const rawCurrentRun = currentRunKey
    ? recentRuns.find((run) => run.runKey === currentRunKey)
    : undefined;
  if (rawCurrentRun && rawCurrentRun.sessionKey !== agentSession.sessionKey) return null;
  const currentRun = candidatesByKey.get(currentRunKey);
  if (!currentRun) return null;
  const currentRunAnchored = agentSession.restoreAnchorRunKey === currentRunKey;
  if (!currentRunAnchored && !hasCompleteWebAgentAncestry(currentRun, candidatesByKey)) return null;
  const sessionWorkflowKey = String(agentSession.workflowKey || '').trim();
  const sessionSnapshot = isObject(agentSession.snapshot) ? agentSession.snapshot : {};
  const snapshotWorkflow = isObject(sessionSnapshot.workflow)
    ? String(sessionSnapshot.workflow.workflowKey ?? '').trim()
    : '';
  if (sessionWorkflowKey && rawCurrentRun && rawCurrentRun.workflowKey !== sessionWorkflowKey) return null;
  const currentWorkflowKey = currentRun.workflowKey;
  if (!sessionWorkflowKey && currentWorkflowKey && snapshotWorkflow
    && currentWorkflowKey !== snapshotWorkflow) return null;
  const lineageWorkflowKey = sessionWorkflowKey || currentWorkflowKey || snapshotWorkflow;
  if (!lineageWorkflowKey) return null;
  const lineageRuns = scopedCandidates
    .filter((run) => (
      run.workflowKey === lineageWorkflowKey
      && hasCompleteWebAgentAncestry(run, candidatesByKey, currentRunKey)
    ))
    .sort((left, right) => webAgentRunUpdatedAt(right) - webAgentRunUpdatedAt(left));
  const activeRun = lineageRuns.find((run) => isActiveOperationStatus(run.status));
  if (activeRun) return activeRun;
  const referencedRunKeys = new Set(lineageRuns.map(webAgentRunPreviousKey).filter(Boolean));
  return lineageRuns.find((run) => (
    isTerminalOperationStatus(run.status)
    && !referencedRunKeys.has(run.runKey)
  )) ?? null;
}

function ownedWebAgentRecord(value: unknown, scope: WebAgentRequestOptions['requestScope']): value is Record<string, unknown> {
  return isObject(value) && value.userWorkspaceKey === scope.userWorkspaceKey && value.workspaceKey === scope.workspaceKey;
}

function ownedSession(value: unknown, scope: WorkspaceRequestScope): boolean {
  return value === null || (ownedWebAgentRecord(value, scope) && typeof value.sessionKey === 'string'
    && !!value.sessionKey.trim() && Number.isSafeInteger(value.version) && Number(value.version) > 0);
}

function ownedRun(value: unknown, scope: WorkspaceRequestScope, runKey?: string): value is AgentRunRecord {
  return ownedWebAgentRecord(value, scope) && typeof value.runKey === 'string' && Boolean(value.runKey.trim())
    && (runKey === undefined || value.runKey === runKey) && isOperationReceiptStatus(value.status)
    && isObject(value.result) && isObject(value.request) && isObject(value.error);
}

export async function createWebAgentRun(
  payload: WebAgentRunRequest,
  requestOptions: WebAgentRequestOptions,
): Promise<WebAgentRunResponse> {
  return postJson<WebAgentRunResponse>(
    '/api/web-agent/runs',
    payload,
    requestOptions,
    '启动 AI 分析失败',
    (value) => isObject(value) && ownedRun(value.agentRun, requestOptions.requestScope)
      && value.agentRun.requestId === payload.requestId
      && isObject(value.workflow) && typeof value.workflow.stage === 'string'
      && isObject(value.session) && typeof value.session.sessionKey === 'string',
  );
}

export async function fetchWebAgentRun(
  runKey: string,
  afterSequence: number,
  { signal, requestScope }: WebAgentRequestOptions,
): Promise<{ agentRun: AgentRunRecord; events: AgentRunEvent[] }> {
  const response = await request(
    `/api/web-agent/runs/${encodeURIComponent(runKey)}?afterSequence=${afterSequence}`,
    { signal }, undefined, { scope: requestScope },
  );
  return parseJsonResponse(response, '读取 AI 分析进度失败', (value) => (
    isObject(value) && ownedRun(value.agentRun, requestScope, runKey) && Array.isArray(value.events)
      && value.events.every((event) => isObject(event) && event.runKey === runKey && Number.isInteger(event.sequence))
  ));
}

export async function cancelWebAgentRun(
  runKey: string,
  requestOptions: WebAgentRequestOptions,
): Promise<AgentRunRecord> {
  const result = await postJson<{ agentRun: AgentRunRecord }>(
    `/api/web-agent/runs/${encodeURIComponent(runKey)}/cancel`,
    {},
    requestOptions,
    '取消 AI 分析失败',
    (value) => isObject(value) && ownedRun(value.agentRun, requestOptions.requestScope, runKey),
  );
  return result.agentRun;
}

export async function fetchWebAgentSession({ signal, requestScope }: WebAgentRequestOptions): Promise<{
  agentSession: WebAgentSessionRecord | null;
  recentRuns: AgentRunRecord[];
}> {
  const response = await request('/api/web-agent/session', { signal }, undefined, { scope: requestScope });
  return parseJsonResponse(response, '读取 AI 会话失败', (value) => (
    isObject(value) && ownedSession(value.agentSession, requestScope)
      && Array.isArray(value.recentRuns) && value.recentRuns.every((run: unknown) => ownedRun(run, requestScope))
  ));
}

export async function saveWebAgentSession(payload: {
  sessionKey?: string;
  keep: boolean;
  expectedVersion?: number;
  workflowKey?: string;
  currentRunKey?: string;
  snapshot: Record<string, unknown>;
}, requestOptions: WebAgentRequestOptions): Promise<WebAgentSessionRecord | null> {
  const result = await postJson<{ agentSession: WebAgentSessionRecord | null }>(
    '/api/web-agent/session', payload, requestOptions, '保存 AI 会话失败',
    (value) => isObject(value) && ownedSession(value.agentSession, requestOptions.requestScope),
  );
  return result.agentSession;
}

export async function clearWebAgentSession(sessionKey: string, requestOptions: WebAgentRequestOptions): Promise<number> {
  const result = await postJson<{ agentSession: null; cleared: number }>(
    '/api/web-agent/session', { action: 'clear', sessionKey }, requestOptions, '清空 AI 会话失败',
    (value) => isObject(value) && typeof value.cleared === 'number',
  );
  return result.cleared;
}
