import { postJson } from './apiClient';
import type { OperationScope } from './operationApi';

type Basis = { recorded: string; start: string; end: string; base: string; unit: string; task: string; objectName?: string };
export type Execution = Basis & { due: string; reviewDate?: string; method: string };
export type FollowupAction = 'start' | 'observe' | 'close' | 'execute';
type Ticket = { action: FollowupAction; revision: string; token: string; item: Record<string, unknown> & { execution?: Execution } };
export type Method = { code: string; task: string; ticket: Ticket };
export type Entry = { note?: string; goal?: string; reviewDate?: string };
export type Observation = {
  checked?: string; startDate?: string; endDate?: string; currentObjectName?: string; nextReview?: string;
  comparable?: boolean; current?: string | null; outcome?: string; change?: string | null;
};
export type FollowupRow = Basis & Entry & Observation & {
  kind: string; days: number; source?: string; due?: string; method?: string; options?: Method[];
  objectType?: 'product' | 'shop' | 'host'; objectKey?: string;
  key?: string; shop?: string; lagDays?: number;
  execution?: Execution; pendingTask?: string;
  label: string; reason: string;
  observations?: Observation[]; recordDigest?: string; afterReview?: string; awaitingReview?: boolean;
  remeasured?: Observation; updatePause?: string; changedBase?: string;
  basisIssue?: string; basisVerified?: boolean; revisedComparison?: string;
  ticket?: Ticket | null; observeTicket?: Ticket | null;
};
export type Followup = {
  saved: boolean; suggestions: FollowupRow[]; active: FollowupRow[]; history: FollowupRow[];
  recheck?: Record<string, string>;
  experience?: import('./ReviewExperience').Experience[];
};

export function currentTicket(row: FollowupRow, revision?: string, method?: Method, observe = false) {
  const ticket = observe ? row.observeTicket : method ? method.ticket : row.ticket;
  if (row.updatePause || !ticket?.token || !revision || ticket.revision !== revision || !ticket.item
    || (observe !== (ticket.action === 'observe')) || (observe && (!row.method || row.awaitingReview || !row.afterReview))
    || (method && !row.options?.includes(method))) return;
  const { item } = ticket;
  const event = item.execution;
  if (ticket.action === 'execute') {
    if (!method || !row.key || row.method || row.execution || row.ticket?.action !== 'close'
      || !event || event.method !== method.code || event.task !== method.task || event.unit !== row.unit
      || !event.recorded || event.recorded !== row.checked || !event.start || event.start !== row.startDate
      || !event.end || event.end !== row.endDate || !event.due || !event.base
      || !Number.isFinite(Number(event.base))) return;
  } else {
    if (method && ticket.action !== 'start') return;
    const basis = ['recorded', 'start', 'end', 'due', 'reviewDate', 'base', 'unit', 'method', 'task', 'objectName'] as const;
    if (basis.some(k => event?.[k] !== row.execution?.[k])) return;
  }
  const selected = ticket.action === 'start' ? method : undefined;
  if (item.task !== (selected?.task ?? row.task) || item.method !== (selected?.code ?? row.method)) return;
  const fields = ['key', 'kind', 'shop', 'source', 'objectKey', 'objectType', 'objectName', 'label',
    'basisIssue', 'basisVerified', 'revisedComparison',
    'base', 'unit', 'days', 'start', 'end', 'recorded', 'startDate', 'endDate', 'outcome', 'current', 'change',
    'checked', 'comparable', 'currentObjectName', 'due', 'reviewDate', 'nextReview', 'recordDigest', 'afterReview', 'awaitingReview', 'pendingTask'] as const;
  if (fields.some(k => item[k] !== row[k])) return;
  if (row.method && item.changedBase !== row.changedBase) return;
  return ticket;
}

export function saveFollowup(scope: OperationScope, ticket: Ticket, requestKey: string, signal: AbortSignal, entry?: Entry) {
  const headers = { 'X-BI-User-Workspace-Key': scope.userWorkspaceKey, 'X-BI-Workspace-Key': scope.workspaceKey };
  return postJson<{ committed: boolean; replayed: boolean; audit: { requestKey: string; eventKey: string } }>('/api/apparel-followup',
    { userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.workspaceKey, requestKey, confirm: true, ticket,
      ...(entry ? { entry } : {}) },
    { headers, signal, requestScope: scope });
}
