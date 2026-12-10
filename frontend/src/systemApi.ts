import { parseJsonResponse, postJson, request } from './apiClient';
import type {
  AuditEvent,
  DashboardDataPayload,
  QueryDiagnosticSummary,
  SettingsScope,
  SystemStatusReport,
  ThemePaletteConfig,
  UserPreferencesConfig,
  UserPreferencesOverride,
  PreferenceSaveReceipt,
  RequestOptions,
  ScopedRequestOptions,
  DomainEnhancementImpact,
  LlmStatusConfig,
} from './types';

export async function fetchSystemStatus(options: ScopedRequestOptions = {}): Promise<SystemStatusReport> {
  const response = await request('/api/system-status', { signal: options.signal }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}

export async function fetchQueryDiagnostics(options: RequestOptions = {}): Promise<QueryDiagnosticSummary> {
  const response = await request('/api/query-diagnostics', { signal: options.signal });
  return parseJsonResponse(response);
}

export async function fetchAuditEvents(options: RequestOptions = {}): Promise<{ events: AuditEvent[]; count: number }> {
  const response = await request('/api/audit-events', { signal: options.signal });
  return parseJsonResponse(response);
}

export async function fetchDomainEnhancementImpact(
  packKey: string,
  targetPackKey: string,
  options: ScopedRequestOptions = {},
): Promise<{ domainEnhancementImpact: DomainEnhancementImpact }> {
  const query = new URLSearchParams({ packKey, targetPackKey });
  const response = await request(`/api/domain-enhancement-impact?${query.toString()}`, { signal: options.signal }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}

export async function saveUserPreferences(
  preferences: UserPreferencesConfig | UserPreferencesOverride,
  options: { signal?: AbortSignal; scope?: SettingsScope; clear?: boolean } = {},
): Promise<PreferenceSaveReceipt> {
  return postJson('/api/preferences', {
    scope: options.scope ?? 'workspace',
    action: options.clear ? 'clear' : 'save',
    preferences,
  }, options);
}

export async function saveGlobalLlmConfig(
  apiKey: string,
  modelVariant: 'flash' | 'pro',
  options: RequestOptions = {},
): Promise<{
  config: { llmStatus?: LlmStatusConfig };
  savedLlmStatus?: LlmStatusConfig;
  llmTest?: { ok: boolean; provider: string; model: string; responsePreview?: string };
  warnings?: string[];
}> {
  return postJson('/api/llm-config', { apiKey, modelVariant }, options);
}

export async function saveThemePalette(
  theme: Pick<ThemePaletteConfig, 'themeKey' | 'name' | 'mode' | 'tokens'> & { sort?: number },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { savedThemePalette?: ThemePaletteConfig }> {
  return postJson('/api/theme-palettes', { action: 'upsert', theme }, options);
}

export async function deleteThemePalette(
  themeKey: string,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { deletedThemePalette?: { themeKey: string; name: string } }> {
  return postJson('/api/theme-palettes', { action: 'delete', themeKey }, options);
}
