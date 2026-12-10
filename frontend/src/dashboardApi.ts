import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import type { WorkspaceRequestScope } from './workspaceClient';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DashboardVersionInfo,
  DashboardWidget,
  RequestOptions,
  ScopedRequestOptions,
  DomainEnhancementSource,
} from './types';

const hasArrays = (value: Record<string, unknown>, keys: string[]) => keys.every((key) => Array.isArray(value[key]));

function isDashboardPayload(value: unknown): boolean {
  if (!isObject(value) || typeof value.generatedAt !== 'string' || !isObject(value.config) || !isObject(value.tableData) || !isObject(value.tableColumns)) return false;
  return hasArrays(value.config, ['navigation', 'tableViews', 'dashboards', 'dashboardModules', 'tableFields', 'relationships', 'connectors', 'importJobs']);
}

export async function fetchDashboardData(options: RequestOptions & { scope?: WorkspaceRequestScope } = {}): Promise<DashboardDataPayload> {
  const response = await request('/api/dashboard-data', { signal: options.signal }, '数据加载失败', { scope: options.scope });
  return parseJsonResponse(response, '数据加载失败');
}

export async function fetchDashboardVersions(
  dashboardKey: string,
  options: ScopedRequestOptions = {},
): Promise<{ dashboardKey: string; versions: DashboardVersionInfo[]; count: number }> {
  const response = await request(`/api/dashboard-versions?dashboardKey=${encodeURIComponent(dashboardKey)}`, { signal: options.signal }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}

export async function restoreDashboardVersion(
  dashboardKey: string,
  versionId: number,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { dashboardVersionRestore: { restoredVersion: number; newVersion: number; dashboardKey: string } }> {
  return postJson('/api/dashboard-versions/restore', { dashboardKey, versionId }, options);
}

export async function saveDashboardModules(payload: {
  dashboardKey: string;
  dashboardName?: string;
  widgets: DashboardWidget[];
  layout: Array<Record<string, unknown>>;
  filters: DashboardFilterRule[];
  canvasWidthMode?: 'stretch' | 'center';
  changeSource?: 'human' | 'ai' | 'system';
  actionLogKey?: string;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Promise<DashboardDataPayload & { savedDashboardModules?: number; savedDashboardFilters?: number; dashboardVersion?: { created: boolean; version: number } }> {
  return postJson('/api/dashboard-modules', payload, options, '保存失败', isDashboardPayload);
}

export async function createDashboard(payload: {
  name: string;
  createdBy?: 'manual' | 'agent';
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Promise<DashboardDataPayload & { createdDashboardKey?: string }> {
  return postJson('/api/dashboards', payload, options);
}

export async function updateDashboard(
  dashboardKey: string,
  payload: { action?: 'update' | 'delete'; name?: string; domainEnhancementSource?: DomainEnhancementSource },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { updatedDashboardKey?: string; deletedDashboardKey?: string }> {
  return postJson(`/api/dashboards/${encodeURIComponent(dashboardKey)}`, payload, options);
}
