import { postJson } from './apiClient';

export type AuxiliaryTable = { key: string; name: string; rows: number; columns: string[]; talent: boolean };
export type AuxiliaryIntent = { source: string; tables: string[]; talent: string };
export function auxiliaryOptions(source: string, headers: HeadersInit, signal: AbortSignal) {
  return postJson<{ tables: AuxiliaryTable[] }>('/api/auxiliary-tables/options', { intent: { source } }, { headers, signal });
}
export function previewAuxiliaryTables(intent: AuxiliaryIntent, headers: HeadersInit, signal?: AbortSignal) {
  return postJson<{ token: string; items: AuxiliaryTable[] }>('/api/auxiliary-tables/preview', { intent }, { headers, signal });
}
export function copyAuxiliaryTables(intent: AuxiliaryIntent, token: string, requestKey: string, headers: HeadersInit, signal?: AbortSignal) {
  return postJson<{ committed: boolean }>('/api/auxiliary-tables/apply', { intent, token, confirm: true, requestKey }, { headers, signal });
}
