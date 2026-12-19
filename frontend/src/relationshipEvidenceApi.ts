import { parseJsonResponse, postJson, request } from './apiClient';
import type { DataRelationshipFieldMapping, RequestOptions } from './types';
type Endpoint = { tableKey: string; table: string; field: string; kind: string; grain: string };
export type Pair = { key: string; revision: string; left: Endpoint; right: Endpoint; confidence: number; reasons: string[]; nameScore: number; shared: number; distinct: number[]; coverage: number[]; rows: number[]; nonempty: number[]; sampled: boolean; status: string; eligible: boolean };
export type Rule = { platform: string; meaning: string; grain: string; kind: string; roles: string[]; aliases: string[] };
export type Result = { pairs: Pair[]; progress: { done: number; total: number; dirty: boolean; status: string; checkpoint?: { table: string; field: string; batches: number; rows: number } }; template: { revision: number; rules: Rule[] }; history: { key: string; label: string; action: string; time: string; undone?: boolean; fields?: { tableKey: string; field: string }[] }[] };
export type Intent = { action: string; key?: string; revision?: string; rule?: Rule; fields?: { tableKey: string; field: string }[]; files?: unknown };
export type Preview = { token: string; revision: number; nextRevision: number; rules: Rule[] };
export type Match = { left: { tableKey: string; field: string }; right: { tableKey: string; field: string }; confidence: number; status: string };
export type Group = 'unique' | 'missing' | 'multiple';
type Side = 'targetKey' | 'sourceKey' | 'original' | 'passthrough' | 'aggregate' | 'candidate' | 'sourceRow' | 'reason';
export type Effect = {
  counts: Record<Group, number>;
  candidateRows: number; maxMatches: number;
  columns: { side: Side; field: string }[];
  hasTargetId: boolean;
  rows: { target: number; targetId: string | null; matches: number; values: (string | null)[] }[];
  hasMore: boolean; pageSize: number;
};
export type MappingComparison = {
  before: Record<Group, number>;
  after: Record<Group, number>;
  fields: string[];
  changes: {
    before: Group; after: Group; count: number;
    examples: { id: string | null; oldMatches: number; newMatches: number; values: (string | null)[] }[];
  }[];
};
export async function compareMapping(
  relationKey: string, expectedRelationshipRevision: string, additionalMapping: DataRelationshipFieldMapping,
  options: RequestOptions,
): Promise<{ comparison: MappingComparison }> {
  return postJson('/api/relationship-preview', { relationKey, expectedRelationshipRevision, additionalMapping }, options, '条件试算失败');
}
type ScopedOptions = { signal?: AbortSignal; headers: HeadersInit };
export async function fetchEquivalences(options: ScopedOptions): Promise<Result> {
  return parseJsonResponse(await request('/api/field-equivalences', { ...options, method: 'GET' }));
}
export async function previewEquivalence(intent: Intent, options: ScopedOptions): Promise<Preview> {
  return postJson('/api/field-equivalences/preview', { intent }, options);
}
export async function applyEquivalence(payload: { intent: Intent; token: string; requestKey: string }, options: ScopedOptions) {
  return postJson('/api/field-equivalences/apply', payload, options);
}
export async function exportEquivalence(revision: number, options: ScopedOptions) {
  return parseJsonResponse(await request(`/api/field-equivalences/export?revision=${revision}`, { ...options, method: 'GET' }));
}
export async function fetchFieldMatches(target: string, source: string, options: RequestOptions): Promise<{ matches: Match[] }> {
  return parseJsonResponse(await request(`/api/field-equivalences/matches?${new URLSearchParams({ target, source })}`, { ...options, method: 'GET' }));
}
export async function previewEffect(payload: { effectGroup: Group; offset: number }, options: RequestOptions): Promise<{ effect: Effect }> {
  return postJson('/api/relationship-preview', payload, options, '补字段预览失败');
}
