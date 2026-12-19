import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import type { WorkspaceRequestScope } from './workspaceClient';
import type {
  DashboardCopyIntent, DashboardDataPayload, DashboardFilterRule, DashboardRestorePreview,
  DashboardTemplateIntent, DashboardVersionInfo, DashboardWidget,
  DomainEnhancementSource, RequestOptions, ScopedRequestOptions,
} from './types';

type Result<T> = Promise<DashboardDataPayload & T>;

function isDashboardPayload(value: unknown): boolean {
  if (!isObject(value) || typeof value.generatedAt !== 'string' || !isObject(value.config) || !isObject(value.tableData) || !isObject(value.tableColumns)) return false;
  const config = value.config;
  return ['navigation', 'tableViews', 'dashboards', 'dashboardModules', 'tableFields', 'relationships', 'connectors', 'importJobs']
    .every((key) => Array.isArray(config[key]));
}

export async function fetchDashboardData(options: RequestOptions & { scope?: WorkspaceRequestScope } = {}): Promise<DashboardDataPayload> {
  return parseJsonResponse(await request('/api/dashboard-data', { signal: options.signal }, '数据加载失败', { scope: options.scope }), '数据加载失败');
}

export async function fetchDashboardVersions(
  key: string,
  options: ScopedRequestOptions = {},
): Promise<{ dashboardKey: string; versions: DashboardVersionInfo[]; count: number; canRestore: boolean }> {
  return parseJsonResponse(await request(`/api/dashboard-versions?dashboardKey=${encodeURIComponent(key)}`, { signal: options.signal }, undefined, { scope: options.requestScope }));
}

export async function previewDashboardRestore(key: string, versionId: number, options: ScopedRequestOptions = {}): Promise<DashboardRestorePreview> {
  return parseJsonResponse(await request(`/api/dashboard-versions?dashboardKey=${encodeURIComponent(key)}&previewVersionId=${versionId}`, { signal: options.signal }, undefined, { scope: options.requestScope }), '无法读取恢复影响');
}

export function restoreDashboardVersion(
  dashboardKey: string,
  versionId: number,
  expectedCurrentSignature: string,
  options: ScopedRequestOptions = {},
): Result<{ dashboardVersionRestore: { restoredVersion: number; newVersion: number; dashboardKey: string } }> {
  return postJson('/api/dashboard-versions/restore', { dashboardKey, versionId, expectedCurrentSignature }, options);
}

export function saveDashboardModules(payload: {
  dashboardKey: string;
  expectedDashboardRevision?: string;
  copyIntent?: DashboardCopyIntent;
  templateIntent?: DashboardTemplateIntent;
  preserveWidgetIds?: string[];
  dashboardName?: string;
  widgets: DashboardWidget[];
  layout: Array<Record<string, unknown>>;
  filters: DashboardFilterRule[];
  canvasWidthMode?: 'stretch' | 'center';
  changeSource?: 'human' | 'ai' | 'system';
  actionLogKey?: string;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Result<{ savedDashboardKey?: string; savedDashboardModules?: number; savedDashboardFilters?: number; dashboardVersion?: { created: boolean; version: number } }> {
  return postJson('/api/dashboard-modules', payload, {
    ...options, headers: payload.copyIntent ? { 'X-BI-Request-Key': payload.dashboardKey } : undefined,
  }, '保存失败', isDashboardPayload);
}

export function createDashboard(payload: {
  name: string;
  createdBy?: 'manual' | 'agent';
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Result<{ createdDashboardKey?: string }> {
  return postJson('/api/dashboards', payload, options);
}

export function updateDashboard(
  dashboardKey: string,
  payload: { action?: 'update' | 'delete'; name?: string; expectedDashboardRevision?: string; domainEnhancementSource?: DomainEnhancementSource },
  options: ScopedRequestOptions = {},
): Result<{ updatedDashboardKey?: string; deletedDashboardKey?: string }> {
  return postJson(`/api/dashboards/${encodeURIComponent(dashboardKey)}`, payload, options);
}
