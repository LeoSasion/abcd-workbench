import { postJson } from './apiClient';
import type { OperationScope } from './operationApi';

type Ticket = { action: 'start' | 'close'; revision: string; token: string; item: Record<string, unknown> };
export type Method = { code: string; task: string; ticket: Ticket };
export type FollowupRow = {
  kind: string; days: number; source?: string; due?: string; method?: string; options?: Method[]; comparable?: boolean;
  label: string; base: string; unit: string; recorded: string; task: string; start: string; end: string; reason: string;
  current?: string | null; outcome?: string; change?: string | null; checked?: string; endDate?: string; lagDays?: number;
  ticket?: Ticket | null;
};
export type Followup = { saved: boolean; suggestions: FollowupRow[]; active: FollowupRow[]; history: FollowupRow[] };

export function saveFollowup(scope: OperationScope, ticket: Ticket, requestKey: string, signal: AbortSignal) {
  const headers = { 'X-BI-User-Workspace-Key': scope.userWorkspaceKey, 'X-BI-Workspace-Key': scope.workspaceKey };
  return postJson<{ committed: boolean; replayed: boolean }>('/api/apparel-followup',
    { userWorkspaceKey: scope.userWorkspaceKey, workspaceKey: scope.workspaceKey, requestKey, confirm: true, ticket },
    { headers, signal });
}
