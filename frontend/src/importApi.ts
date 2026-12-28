import { checkImportJobReceipt, type PersistentImportJobStatus } from './importJobStatus';
import { parseJsonResponse, postJson, request } from './apiClient';
import type {
  DashboardDataPayload,
  ImportConflictRule,
  ImportJobLog,
  ImportMode,
  ModuleImportPreview,
  ModuleImportResult,
  OperationReceipt,
  ScopedRequestOptions,
} from './types';
import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';
import type { ImportUpdateIntent } from './importUpdateApi';

export type ImportUploadReceipt = {
  uploadToken: string;
  filename: string;
  suffix: string;
  sizeBytes: number;
  sha256: string;
  status: 'ready' | string;
  createdAt: string;
  expiresAt: string;
};

export type { PersistentImportJobStatus, ImportUpdateIntent };
export type { ImportUpdateBatch, ImportUpdateItem } from './importUpdateApi';

export type ImportSchemaChangePreview = {
  kind: 'replace-schema' | string;
  confirmationRequired: boolean;
  targetTableKey: string;
  targetFieldCount: number;
  incomingFieldCount: number;
  addedFields: string[];
  removedFields: string[];
  retainedFields: string[];
  orderChanged?: boolean;
  impact?: {
    fieldConfigs: string[];
    semantics: string[];
    fieldProfiles: string[];
    importPolicies: string[];
    relationships: Array<{ relationKey: string; name: string }>;
    views: Array<{ viewKey: string; name: string }>;
    widgets: Array<{ dashboardKey: string; moduleKey: string; title: string }>;
    dashboardConfigs: Array<{ dashboardKey: string }>;
    calculatedFields: Array<{ fieldKey: string; name: string }>;
    metrics: Array<{ metricKey: string; name: string }>;
  };
  cleanupActions?: Record<keyof NonNullable<ImportSchemaChangePreview['impact']>, string>;
};

export type ImportJobPreview = ModuleImportPreview & {
  schemaChange?: ImportSchemaChangePreview;
};

export type PersistentImportJob = {
  jobKey: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  uploadToken: string;
  execution: 'direct' | 'preview';
  action: Exclude<ImportMode, 'created'>;
  status: PersistentImportJobStatus;
  stage: string;
  progress: number | null;
  message: string;
  tableKey: string;
  uniqueFields?: string[];
  conflictRule?: ImportConflictRule;
  batchKey?: string;
  updateBatch?: ImportUpdateIntent;
  planDigest: string;
  preview?: ImportJobPreview;
  result?: Record<string, unknown>;
  error?: { code?: string; message?: string; details?: Record<string, unknown> } | null;
  createdAt: string;
  updatedAt: string;
  expiresAt: string;
};

export type ImportJobEnvelope = {
  job: PersistentImportJob;
  operation?: OperationReceipt;
  preview?: ImportJobPreview;
  importResult?: ModuleImportResult;
  dashboardData?: DashboardDataPayload;
  recoverySnapshot?: WorkspaceSnapshotInfo;
  audit?: {
    eventKey?: string;
    requestKey?: string;
    replayed?: boolean;
  };
  committed?: boolean;
  warnings?: string[];
};

export type ImportJobSpec = {
  uploadToken: string;
  execution: 'direct' | 'preview';
  action: Exclude<ImportMode, 'created'>;
  tableKey?: string;
  uniqueFields?: string[];
  conflictRule?: ImportConflictRule;
  batchKey?: string;
  updateBatch?: ImportUpdateIntent;
  requestKey?: string;
};

export type FirstImportBatchReceipt = {
  schema: 'abcd.first-import-batch.v1' | string;
  batchKey: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  requestKey: string;
  status: 'reserved' | 'active' | 'completed' | 'canceled' | string;
  createdAt: string;
  updatedAt: string;
};

function normalizeStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : [];
}

function normalizeRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? Object.fromEntries(Object.entries(value)) : {};
}

function normalizeSchemaChange(value: unknown): ImportSchemaChangePreview | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const schemaChange = value as Partial<ImportSchemaChangePreview>;
  const addedFields = normalizeStringList(schemaChange.addedFields);
  const removedFields = normalizeStringList(schemaChange.removedFields);
  const retainedFields = normalizeStringList(schemaChange.retainedFields);
  if (schemaChange.confirmationRequired !== true && !addedFields.length && !removedFields.length) return undefined;
  const targetFieldCount = Number(schemaChange.targetFieldCount);
  const incomingFieldCount = Number(schemaChange.incomingFieldCount);
  const rawImpact = normalizeRecord(schemaChange.impact);
  const rawCleanupActions = normalizeRecord(schemaChange.cleanupActions);
  const normalizeNamedItems = <T extends Record<string, string>>(items: unknown, keys: Array<keyof T>): T[] => (
    Array.isArray(items)
      ? items.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object' && !Array.isArray(item)))
        .map((item) => Object.fromEntries(keys.map((key) => [key, String(item[String(key)] || '')])) as T)
      : []
  );
  return {
    kind: String(schemaChange.kind || 'replace-schema'),
    confirmationRequired: schemaChange.confirmationRequired === true,
    targetTableKey: String(schemaChange.targetTableKey || ''),
    targetFieldCount: Number.isFinite(targetFieldCount)
      ? targetFieldCount
      : removedFields.length + retainedFields.length,
    incomingFieldCount: Number.isFinite(incomingFieldCount)
      ? incomingFieldCount
      : addedFields.length + retainedFields.length,
    addedFields,
    removedFields,
    retainedFields,
    orderChanged: schemaChange.orderChanged === true,
    impact: {
      fieldConfigs: normalizeStringList(rawImpact.fieldConfigs),
      semantics: normalizeStringList(rawImpact.semantics),
      fieldProfiles: normalizeStringList(rawImpact.fieldProfiles),
      importPolicies: normalizeStringList(rawImpact.importPolicies),
      relationships: normalizeNamedItems(rawImpact.relationships, ['relationKey', 'name']),
      views: normalizeNamedItems(rawImpact.views, ['viewKey', 'name']),
      widgets: normalizeNamedItems(rawImpact.widgets, ['dashboardKey', 'moduleKey', 'title']),
      dashboardConfigs: normalizeNamedItems(rawImpact.dashboardConfigs, ['dashboardKey']),
      calculatedFields: normalizeNamedItems(rawImpact.calculatedFields, ['fieldKey', 'name']),
      metrics: normalizeNamedItems(rawImpact.metrics, ['metricKey', 'name']),
    },
    cleanupActions: {
      fieldConfigs: String(rawCleanupActions.fieldConfigs || ''),
      semantics: String(rawCleanupActions.semantics || ''),
      fieldProfiles: String(rawCleanupActions.fieldProfiles || ''),
      importPolicies: String(rawCleanupActions.importPolicies || ''),
      relationships: String(rawCleanupActions.relationships || ''),
      views: String(rawCleanupActions.views || ''),
      widgets: String(rawCleanupActions.widgets || ''),
      dashboardConfigs: String(rawCleanupActions.dashboardConfigs || ''),
      calculatedFields: String(rawCleanupActions.calculatedFields || ''),
      metrics: String(rawCleanupActions.metrics || ''),
    },
  };
}

function normalizeImportPreview(value: unknown): ImportJobPreview | undefined {
  if (!value || typeof value !== 'object') return undefined;
  const preview = value as Partial<ImportJobPreview>;
  if (!Array.isArray(preview.headers) || typeof preview.fieldCount !== 'number') return undefined;
  return {
    ...preview,
    filename: String(preview.filename ?? ''),
    fieldCount: preview.fieldCount,
    rowCount: typeof preview.rowCount === 'number' ? preview.rowCount : null,
    rowCountExact: preview.rowCountExact === true,
    headers: preview.headers.map(String),
    matches: Array.isArray(preview.matches) ? preview.matches : [],
    schemaChange: normalizeSchemaChange(preview.schemaChange),
  } as ImportJobPreview;
}

function jobReceipt(envelope: ImportJobEnvelope, options: ScopedRequestOptions, key?: string): ImportJobEnvelope {
  checkImportJobReceipt(envelope.job, options.requestScope, key);
  return {
    ...envelope,
    job: { ...envelope.job, preview: normalizeImportPreview(envelope.job?.preview) },
    preview: normalizeImportPreview(envelope.preview),
  };
}

export function importUploadHeaders(key?: string, extra?: Record<string, string>) {
  const headers = new Headers({ ...extra, 'Content-Type': 'application/octet-stream' });
  if (key) {
    headers.set('X-BI-Operation-Key', key);
    headers.set('X-BI-Request-Key', key);
  }
  return headers;
}

export async function uploadImportFile(
  file: File,
  options: ScopedRequestOptions & { headers?: Record<string, string> } = {},
): Promise<{ upload: ImportUploadReceipt }> {
  const headers = importUploadHeaders(options.operationKey, {
    ...options.headers, 'X-BI-Filename': encodeURIComponent(file.name),
  });
  const response = await request('/api/import-uploads', {
    method: 'POST',
    headers,
    body: file,
    signal: options.signal,
  }, '文件上传失败', { scope: options.requestScope });
  return parseJsonResponse(response, '文件上传失败');
}

export async function createImportJob(
  payload: ImportJobSpec,
  options: ScopedRequestOptions = {},
): Promise<ImportJobEnvelope> {
  return jobReceipt(await postJson('/api/import-jobs', payload, options, payload.execution === 'preview' ? '导入预演失败' : '导入任务创建失败'), options);
}

export async function reserveFirstImportBatch(
  payload: { batchKey: string; requestKey: string },
  options: ScopedRequestOptions = {},
): Promise<{ batch: FirstImportBatchReceipt }> {
  return postJson('/api/import-batches', payload, options, '批量首次导入预留失败');
}

export async function completeFirstImportBatch(
  batchKey: string,
  options: ScopedRequestOptions = {},
): Promise<{ batch: FirstImportBatchReceipt }> {
  return postJson(
    `/api/import-batches/${encodeURIComponent(batchKey)}/complete`,
    {},
    options,
    '批量首次导入收口失败',
  );
}

export async function cancelFirstImportBatch(
  batchKey: string,
  options: ScopedRequestOptions = {},
  expectedRevision?: string,
): Promise<{ batch: FirstImportBatchReceipt }> {
  return postJson(
    `/api/import-batches/${encodeURIComponent(batchKey)}/cancel`,
    { expectedRevision },
    options,
    '批量首次导入预留释放失败',
  );
}

export async function readReservation(options: ScopedRequestOptions = {}) {
  return parseJsonResponse<{ batch: null | {
    batchKey: string; revision: string; activeJobs: number; succeededFiles: number; createdAt: string;
  } }>(await request('/api/import-batches', { signal: options.signal }, undefined, { scope: options.requestScope }), '读取导入预留失败');
}

export async function fetchImportJob(
  jobKey: string,
  options: ScopedRequestOptions = {},
): Promise<ImportJobEnvelope> {
  const response = await request(`/api/import-jobs/${encodeURIComponent(jobKey)}`, {
    signal: options.signal,
  }, '导入任务状态加载失败', { scope: options.requestScope });
  return jobReceipt(await parseJsonResponse(response, '导入任务状态加载失败'), options, jobKey);
}

export type ImportMergeSample = {
  rowNumber: number;
  action: 'insert' | 'overwrite' | 'fillEmpty' | 'keepExisting' | 'unchanged' | 'abort';
  keys: { field: string; value: string | null }[];
  changes: { field: string; before: string | null; after: string | null }[];
  moreChanges: number;
};

export async function fetchMergeReview(
  jobKey: string,
  planDigest: string,
  options: ScopedRequestOptions,
): Promise<ImportMergeSample[]> {
  const response = await request(`/api/import-jobs/${encodeURIComponent(jobKey)}?mergeReview=${encodeURIComponent(planDigest)}`, {
    signal: options.signal,
  }, '合并差异加载失败', { scope: options.requestScope });
  const review = await parseJsonResponse<Pick<PersistentImportJob, 'jobKey' | 'planDigest' | 'workspaceKey' | 'userWorkspaceKey'>
    & { rows: ImportMergeSample[] }>(response, '合并差异加载失败');
  if (!options.requestScope || review.jobKey !== jobKey || review.planDigest !== planDigest
    || review.userWorkspaceKey !== options.requestScope.userWorkspaceKey || review.workspaceKey !== options.requestScope.workspaceKey
    || !Array.isArray(review.rows)) throw new Error('差异与当前合并预演不一致，请重新预演。');
  return review.rows;
}

export async function commitImportJob(
  jobKey: string,
  payload: { planDigest: string; requestKey?: string; confirmReplaceSchema?: boolean },
  options: ScopedRequestOptions = {},
): Promise<ImportJobEnvelope> {
  return jobReceipt(await postJson(`/api/import-jobs/${encodeURIComponent(jobKey)}/commit`, payload, options, '预演结果提交失败'), options, jobKey);
}

export async function cancelImportJob(
  jobKey: string,
  options: ScopedRequestOptions = {},
): Promise<ImportJobEnvelope> {
  return jobReceipt(await postJson(`/api/import-jobs/${encodeURIComponent(jobKey)}/cancel`, {}, options, '导入任务取消失败'), options, jobKey);
}

export async function deleteImportJob(
  jobKey: string,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & { deletedImportJob?: ImportJobLog }> {
  return postJson(`/api/import-jobs/${encodeURIComponent(jobKey)}`, { action: 'delete' }, options);
}
