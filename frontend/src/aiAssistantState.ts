import type { AgentActionLogEntry } from './agentActionModel';
import type { WorkspaceRequestScope } from './workspaceClient';

const MAX_STORED_AGENT_ACTION_LOG = 20;
const MAX_STORED_DURABLE_WEB_AGENT_EVENTS = 40;
const DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY = 'biWebAgentDurableEventRequests';

export type DurableWebAgentEventType = 'confirm-action' | 'action-result';
export type DurableWebAgentEventIdentity = {
  sessionKey: string;
  workflowKey: string;
  actionKey: string;
  eventType: DurableWebAgentEventType;
};

const durableWebAgentEventRequests = new Map<string, string>();

function encodedScope(scope: WorkspaceRequestScope): string {
  return `${encodeURIComponent(scope.userWorkspaceKey)}:${encodeURIComponent(scope.workspaceKey)}`;
}

function readWebAgentState(baseKey: string, scope?: WorkspaceRequestScope): string | null {
  return typeof window === 'undefined' || !scope ? null : window.localStorage.getItem(`${baseKey}:v2:${encodedScope(scope)}`);
}

function writeWebAgentState(baseKey: string, value: string, scope?: WorkspaceRequestScope) {
  if (typeof window !== 'undefined' && scope) window.localStorage.setItem(`${baseKey}:v2:${encodedScope(scope)}`, value);
}

export function readStoredAgentAskKeepSession(scope?: WorkspaceRequestScope): boolean {
  try {
    return readWebAgentState('biAgentAskKeepSession', scope) === 'true';
  } catch {
    return false;
  }
}

export function writeStoredAgentAskKeepSession(enabled: boolean, scope?: WorkspaceRequestScope) {
  try {
    writeWebAgentState('biAgentAskKeepSession', String(enabled), scope);
  } catch {
  }
}

function normalizedDurableEventIdentity(identity: DurableWebAgentEventIdentity): DurableWebAgentEventIdentity {
  const sessionKey = String(identity.sessionKey || '').trim();
  const workflowKey = String(identity.workflowKey || '').trim();
  const actionKey = String(identity.actionKey || '').trim();
  const eventType = identity.eventType;
  if (!sessionKey || !workflowKey || !actionKey) throw new Error('WebAgent 事件缺少稳定身份');
  if (eventType !== 'confirm-action' && eventType !== 'action-result') throw new Error('WebAgent 事件类型无效');
  return { sessionKey, workflowKey, actionKey, eventType };
}

function readStoredDurableWebAgentEventRequests(scope: WorkspaceRequestScope): Record<string, string> {
  try {
    const stored = readWebAgentState(DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY, scope);
    const parsed = stored ? JSON.parse(stored) as unknown : null;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
    return Object.fromEntries(Object.entries(parsed)
      .filter(([identityKey, requestId]) => (
        identityKey.length <= 1024
        && typeof requestId === 'string'
        && requestId.startsWith('web_agent_event:')
        && requestId.length <= 256
      ))
      .slice(-MAX_STORED_DURABLE_WEB_AGENT_EVENTS));
  } catch {
    return {};
  }
}

function writeStoredDurableWebAgentEventRequests(requests: Record<string, string>, scope: WorkspaceRequestScope) {
  const entries = Object.entries(requests).slice(-MAX_STORED_DURABLE_WEB_AGENT_EVENTS);
  writeWebAgentState(DURABLE_WEB_AGENT_EVENT_REQUESTS_KEY, JSON.stringify(Object.fromEntries(entries)), scope);
}

function newDurableWebAgentEventRequestId(eventType: DurableWebAgentEventType): string {
  const nonce = globalThis.crypto?.randomUUID?.()
    ?? `${Date.now().toString(36)}_${Math.random().toString(16).slice(2)}`;
  return `web_agent_event:${eventType}:${nonce}`;
}

export function acquireDurableWebAgentEventRequestId(identity: DurableWebAgentEventIdentity, scope: WorkspaceRequestScope): string {
  const normalized = normalizedDurableEventIdentity(identity);
  const eventKey = [normalized.sessionKey, normalized.workflowKey, normalized.actionKey, normalized.eventType].map(encodeURIComponent).join(':');
  const identityKey = `${encodedScope(scope)}:${eventKey}`;
  if (identityKey.length > 1024) throw new Error('WebAgent 事件身份过长，已拒绝提交');
  const existing = durableWebAgentEventRequests.get(identityKey);
  if (existing) return existing;
  const storedRequests = readStoredDurableWebAgentEventRequests(scope);
  const storedRequestId = storedRequests[identityKey];
  if (storedRequestId) {
    durableWebAgentEventRequests.set(identityKey, storedRequestId);
    return storedRequestId;
  }
  const requestId = newDurableWebAgentEventRequestId(normalized.eventType);
  durableWebAgentEventRequests.set(identityKey, requestId);
  try {
    writeStoredDurableWebAgentEventRequests({ ...storedRequests, [identityKey]: requestId }, scope);
  } catch (error) {
    durableWebAgentEventRequests.delete(identityKey);
    throw new Error(`无法持久化 WebAgent 幂等键，已拒绝提交：${error instanceof Error ? error.message : String(error)}`);
  }
  return requestId;
}

export function settleDurableWebAgentEventRequest(requestId: string, scope: WorkspaceRequestScope) {
  const normalizedRequestId = String(requestId || '').trim();
  if (!normalizedRequestId) return;
  const prefix = `${encodedScope(scope)}:`;
  for (const [identityKey, storedRequestId] of durableWebAgentEventRequests) {
    if (identityKey.startsWith(prefix) && storedRequestId === normalizedRequestId) durableWebAgentEventRequests.delete(identityKey);
  }
  try {
    const storedRequests = readStoredDurableWebAgentEventRequests(scope);
    const remainingRequests = Object.fromEntries(Object.entries(storedRequests)
      .filter(([, storedRequestId]) => storedRequestId !== normalizedRequestId));
    if (Object.keys(remainingRequests).length !== Object.keys(storedRequests).length) {
      writeStoredDurableWebAgentEventRequests(remainingRequests, scope);
    }
  } catch {
    // Keeping a terminal request ID is fail-closed: a later attempt can only replay the prior event.
  }
}

function readStoredActionLogString(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value.trim() : undefined;
}

function normalizeStoredAgentActionLogEntry(item: unknown): AgentActionLogEntry | null {
  if (!item || typeof item !== 'object') return null;
  const record = item as Partial<AgentActionLogEntry>;
  const id = readStoredActionLogString(record.id);
  const createdAt = readStoredActionLogString(record.createdAt);
  const actionKind = readStoredActionLogString(record.actionKind);
  const resultTitle = readStoredActionLogString(record.resultTitle);
  if (!id || !createdAt || !actionKind || !resultTitle) return null;
  return {
    id,
    createdAt,
    actionKind,
    resultTitle,
    resultDetail: readStoredActionLogString(record.resultDetail) ?? '',
    dashboardKey: readStoredActionLogString(record.dashboardKey),
    widgetId: readStoredActionLogString(record.widgetId),
    analysisDefinitionDigest: readStoredActionLogString(record.analysisDefinitionDigest),
    analysisReceiptKey: readStoredActionLogString(record.analysisReceiptKey),
  };
}

export function readStoredAgentActionLog(scope?: WorkspaceRequestScope): AgentActionLogEntry[] {
  try {
    const stored = readWebAgentState('biAgentActionLog', scope);
    if (!stored) return [];
    const parsed = JSON.parse(stored) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map(normalizeStoredAgentActionLogEntry)
      .filter((item): item is AgentActionLogEntry => Boolean(item))
      .slice(0, MAX_STORED_AGENT_ACTION_LOG);
  } catch {
    return [];
  }
}

export function writeStoredAgentActionLog(entries: AgentActionLogEntry[], scope?: WorkspaceRequestScope) {
  try {
    const safeEntries = entries.map(normalizeStoredAgentActionLogEntry)
      .filter((item): item is AgentActionLogEntry => Boolean(item));
    writeWebAgentState('biAgentActionLog', JSON.stringify(safeEntries.slice(0, MAX_STORED_AGENT_ACTION_LOG)), scope);
  } catch {
  }
}
