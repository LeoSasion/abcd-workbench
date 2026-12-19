import { hasNumbers, isObject, parseJsonResponse, postJson, request } from './apiClient';
import type {
  DashboardDataPayload, DomainEnhancementSource, FieldProfileConfig,
  OperationReceipt, ScopedRequestOptions, TableFieldConfig,
  TableQueryRequest, TableQueryResult, TableViewConfig,
} from './types';
import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';
const isTableQueryEnvelope = (value: unknown) => {
  const query = isObject(value) && value.tableQuery;
  return isObject(query) && [query.rows, query.filters, query.sort].every(Array.isArray)
    && hasNumbers(query, ['totalRows', 'filteredRows', 'limit']);
};

export async function queryTable(
  payload: TableQueryRequest,
  options: ScopedRequestOptions = {},
): Promise<{ tableQuery: TableQueryResult; operation: OperationReceipt }> {
  const headers = new Headers({ 'Content-Type': 'application/json' });
  if (options.operationKey) headers.set('X-BI-Operation-Key', options.operationKey);
  const response = await request('/api/table-query', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response, '数据查询失败', isTableQueryEnvelope);
}

export async function analyzeFieldProfiles(
  payload: { tableKey: string; fields: string[]; requestedOnly?: boolean },
  options: ScopedRequestOptions = {},
): Promise<{
  tableKey: string;
  analyzedFields: string[];
  fieldProfiles: FieldProfileConfig[];
  analyzedAt: string;
  operation: OperationReceipt;
}> {
  if (!payload.fields.length) throw new Error('请先选择字段');
  return postJson('/api/field-profiles/analyze', payload, options);
}

export type TableDuplicateGroup = {
  values: Record<string, string | null>;
  duplicateCount: number;
};

export type TableDuplicateReport = {
  tableKey: string;
  fields: string[];
  totalRows: number;
  distinctKeyCount: number;
  duplicateGroupCount: number;
  duplicateRowCount: number;
  excessDuplicateRows: number;
  sampleLimit: number;
  sampledGroups: TableDuplicateGroup[];
  analyzedAt: string;
  operation: OperationReceipt;
};

export async function analyzeTableDuplicates(
  payload: { tableKey: string; fields: string[]; sampleLimit?: number },
  options: ScopedRequestOptions = {},
): Promise<TableDuplicateReport> {
  return postJson('/api/table-duplicates/analyze', payload, options);
}

export function createRecommendedIndex(
  payload: { tableKey: string; field: string; dryRun?: boolean },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & {
  createdIndex?: { tableKey: string; field: string; indexName: string; created?: boolean };
  indexPlan?: { tableKey: string; field: string; indexName: string; exists: boolean; willCreate: boolean; sql: string };
  dryRun?: boolean;
}> {
  return postJson('/api/indexes', payload, options);
}

export async function updateNavigationModule(
  moduleKey: string,
  payload: { action?: 'update' | 'delete'; name?: string },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & {
  updatedModuleKey?: string;
  navigationAction?: string;
  recoverySnapshot?: WorkspaceSnapshotInfo;
}> {
  return postJson(`/api/navigation/${encodeURIComponent(moduleKey)}`, payload, options);
}

export async function updateTableFields(
  tableKey: string,
  fields: TableFieldConfig[],
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { updatedTableFields?: string }> {
  return postJson(`/api/table-fields/${encodeURIComponent(tableKey)}`, { fields }, options);
}

export function createTableView(payload: {
  expectedSourceRevision?: string;
  moduleKey: string;
  tableKey: string;
  name: string;
  tagName?: string;
  config: Record<string, unknown>;
  createdBy?: 'manual' | 'agent' | string;
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Promise<DashboardDataPayload & { createdViewKey?: string }> {
  return postJson('/api/table-views', payload, options);
}

export async function updateTableView(
  view: TableViewConfig,
  payload: { action?: 'update' | 'delete'; name?: string; tagName?: string; config?: Record<string, unknown>; domainEnhancementSource?: DomainEnhancementSource },
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { updatedViewKey?: string; deletedViewKey?: string }> {
  const guarded = { ...payload, expectedViewRevision: view.viewRevision ?? '' };
  return postJson(`/api/table-views/${encodeURIComponent(view.viewKey)}`, guarded, options);
}
