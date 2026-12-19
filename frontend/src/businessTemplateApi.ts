import { postJson } from './apiClient';
type ScopedOptions = { signal?: AbortSignal; headers: HeadersInit };

export type TemplateIntent = { mode: 'copy' | 'publish'; source: string; version: number; repairSettlement?: true };
export type Report = {
  coverage?: import('./TemplateCoverage').Coverage;
  token: string; version?: number; aliases?: number;
  matches: { source: string; target: string; columns: number; shared: number; reason: string; missing?: string[] }[];
  counts: { formulas: number; relations: number; views: number; boards: number; widgets: number };
  entries: { kind: string; name: string; detail: string; reason: string; rows?: number; hits?: number; joined?: number; partial?: boolean; kept?: boolean; checkFilters?: number }[];
};

export function templateVersions(intent: TemplateIntent, options: ScopedOptions) {
  return postJson<{ head: number }>('/api/business-template/versions', { intent }, options);
}

export function previewBusinessTemplate(intent: TemplateIntent, options: ScopedOptions) {
  return postJson<Report>('/api/business-template/preview', { intent }, options);
}

export function applyBusinessTemplate(intent: TemplateIntent, token: string, requestKey: string, options: ScopedOptions) {
  return postJson<{ committed: boolean; report?: Omit<Report, 'token'> }>('/api/business-template/apply', { intent, requestKey, token, confirm: true }, options);
}
