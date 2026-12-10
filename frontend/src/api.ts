import type { DashboardDataPayload, DataConnectorConfig, JushuitanRpaDryRunResult, JushuitanRpaStatus, ModuleImportResult, DouyinAuthStatus, DouyinBridgeStatus, RequestOptions, ScopedRequestOptions } from './types';
import { parseJsonResponse, postJson, request } from './apiClient';
import type { TalentSourceCleanupCandidate, TalentSyncConflictEnvelope } from './talentApiTypes';
import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';
import type { WorkspaceRequestScope } from './workspaceClient';
export type { TalentSyncConflict } from './talentApiTypes';
export * from './dashboardApi';
export * from './formulaApi';
export * from './importApi';
export * from './relationshipApi';
export * from './sourceApi';
export * from './systemApi';
export * from './workspaceApi';
type ScopedTalentWriteOptions = RequestOptions & { requestScope: WorkspaceRequestScope };
const JSON_HEADERS = { 'Content-Type': 'application/json' };
function talentMutationHeaders(options: RequestOptions): Headers { const headers = new Headers({ 'Content-Type': 'application/json' }); if (options.operationKey) headers.set('X-BI-Operation-Key', options.operationKey); return headers; }
export interface MetadataConfigExport {
  schemaVersion: number;
  kind?: string;
  exportedAt?: string;
  tables: Record<string, Array<Record<string, unknown>>>;
  [key: string]: unknown;
}
export async function exportConfig(options: Pick<ScopedRequestOptions, 'signal' | 'requestScope'> = {}): Promise<MetadataConfigExport> {
  const response = await request('/api/config-export', { signal: options.signal }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function applyConfig(
  config: MetadataConfigExport,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & {
  appliedConfig?: {
    backup?: string;
    restored?: Record<string, number>;
    recoverySnapshot?: WorkspaceSnapshotInfo;
  };
}> {
  const response = await request('/api/config-apply', {
    method: 'POST',
    headers: talentMutationHeaders(options),
    body: JSON.stringify({ confirm: true, config }),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function fetchTalentMap(
  options: Pick<ScopedRequestOptions, 'signal' | 'requestScope'> = {},
): Promise<{ talentMap: Array<Record<string, unknown>> }> {
  const response = await request('/api/talent-map', { signal: options.signal }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function saveTalentMap(
  talentMap: Array<Record<string, unknown>>,
  options: ScopedTalentWriteOptions,
): Promise<{ talentMap: Array<Record<string, unknown>> }> {
  const response = await request('/api/talent-map', {
    method: 'POST',
    headers: talentMutationHeaders(options),
    body: JSON.stringify({ talentMap }),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function syncDouyinTalentMap(
  talentIds: string[],
  options: RequestOptions = {},
): Promise<{
  talentMap: Array<Record<string, unknown>>;
  syncSummary: {
    requested: number;
    processed: number;
    success: number;
    filledBlankNicknames: number;
    failed: number;
  };
  results: Array<Record<string, unknown>>;
} & TalentSyncConflictEnvelope> {
  const response = await request('/api/talent-map/sync-douyin', {
    method: 'POST',
    headers: talentMutationHeaders(options),
    body: JSON.stringify({ talentIds }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function syncTableTalentMap(
  talentMap: Array<Record<string, unknown>>,
  options: ScopedTalentWriteOptions,
): Promise<{
  talentMap: Array<Record<string, unknown>>;
  syncSummary: {
    source: string;
    sourceTableKey: string;
    sourceTableName: string;
    talentIdField: string;
    nicknameField: string;
    videoAccountField?: string;
    timeField: string;
    requested: number;
    scannedRows: number;
    matched: number;
    filledBlankNicknames: number;
    filledBlankVideoAccounts?: number;
    skippedFilledNicknames: number;
    remainingBlankNicknames: number;
    remainingBlankVideoAccounts?: number;
    conflicts?: number;
    insertedTalentIds?: number;
    sources?: Array<{
      relationKey: string;
      relationName: string;
      tableKey: string;
      tableName: string;
      talentIdField: string;
      nicknameField: string;
      videoAccountField?: string;
      timeField: string;
      inserted: number;
      scannedRows: number;
      filledBlankNicknames: number;
      filledBlankVideoAccounts?: number;
      conflicts?: number;
    }>;
  };
  results: Array<Record<string, unknown>>;
} & TalentSyncConflictEnvelope> {
  const response = await request('/api/talent-map/sync-table', {
    method: 'POST',
    headers: talentMutationHeaders(options),
    body: JSON.stringify({ talentMap }),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function resolveTalentSyncConflicts(
  conflictToken: string,
  decision: 'keep' | 'overwrite',
  options: ScopedTalentWriteOptions,
): Promise<{
  talentMap: Array<Record<string, unknown>>;
  resolution: { decision: 'keep' | 'overwrite'; conflictCount: number; overwrittenCount: number };
  sourceCleanupCandidates?: TalentSourceCleanupCandidate[];
}> {
  const response = await request('/api/talent-map/resolve-conflicts', {
    method: 'POST',
    headers: talentMutationHeaders(options),
    body: JSON.stringify({ conflictToken, decision }),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function fetchDouyinAuth(options: { signal?: AbortSignal } = {}): Promise<{ douyinAuth: DouyinAuthStatus }> {
  const response = await request('/api/douyin-auth', { signal: options.signal });
  return parseJsonResponse(response);
}
export async function saveDouyinAuth(cookie: string, options: { signal?: AbortSignal } = {}): Promise<{ douyinAuth: DouyinAuthStatus }> {
  const response = await request('/api/douyin-auth', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ cookie }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function clearDouyinAuth(options: { signal?: AbortSignal } = {}): Promise<{ douyinAuth: DouyinAuthStatus }> {
  const response = await request('/api/douyin-auth', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ action: 'clear' }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function startDouyinQrAuth(keyword?: string, options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/start-qr', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ keyword }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function showDouyinQrAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/show-qr', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function toggleDouyinBrowserAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/toggle-browser', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function submitDouyinPhoneAuth(phone: string, options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/phone', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ phone }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function submitDouyinSmsAuth(code: string, options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/sms', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ code }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function startDouyinRiskSmsAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/risk-sms-start', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function resendDouyinRiskSmsAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/risk-sms-resend', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function fetchDouyinQrStatus(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/qr-status', { signal: options.signal });
  return parseJsonResponse(response);
}
export async function finalizeDouyinAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus; finalized: boolean }> {
  const response = await request('/api/douyin-auth/finalize', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function stopDouyinQrAuth(options: { signal?: AbortSignal } = {}): Promise<{ bridge: DouyinBridgeStatus }> {
  const response = await request('/api/douyin-auth/stop-qr', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
type ConnectorWriteOptions = Pick<ScopedRequestOptions, 'signal' | 'requestScope'>;

export async function saveConnector(payload: {
  connectorKey?: string;
  name: string;
  type: string;
  provider?: string;
  status: string;
  config: Record<string, unknown>;
  schedule: Record<string, unknown>;
  sort?: number;
}, options: ConnectorWriteOptions = {}): Promise<DashboardDataPayload & { savedConnector?: string }> {
  const response = await request('/api/connectors', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function deleteConnector(
  connector: DataConnectorConfig,
  options: ConnectorWriteOptions = {},
): Promise<DashboardDataPayload & { deletedConnector?: string }> {
  const response = await request(`/api/connectors/${encodeURIComponent(connector.connectorKey)}`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ action: 'delete' }),
    signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response);
}
export async function syncConnector(
  connector: DataConnectorConfig,
  options: ScopedRequestOptions = {},
): Promise<DashboardDataPayload & {
  connectorSync?: { importResult: ModuleImportResult; syncedAt: string };
  recoverySnapshot?: WorkspaceSnapshotInfo;
}> {
  return postJson(
    `/api/connectors/${encodeURIComponent(connector.connectorKey)}/sync`,
    { action: 'sync' },
    options,
    '连接器同步失败',
  );
}
export async function fetchJushuitanRpa(options: {
  runId?: string;
  signal?: AbortSignal;
} = {}): Promise<{ jushuitanRpa: JushuitanRpaStatus }> {
  const searchParams = new URLSearchParams();
  if (options.runId) {
    searchParams.set('runId', options.runId);
  }
  const query = searchParams.toString();
  const response = await request('/api/jushuitan-rpa' + (query ? `?${query}` : ''), { signal: options.signal });
  return parseJsonResponse(response);
}
export async function saveJushuitanRpaConfig(
  config: Record<string, unknown>,
  options: { signal?: AbortSignal } = {},
): Promise<{ jushuitanRpa: JushuitanRpaStatus }> {
  const response = await request('/api/jushuitan-rpa/config', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ config }),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function dryRunJushuitanRpa(
  payload: {
    config?: Record<string, unknown>;
    jobs?: string[];
  } = {},
  options: { signal?: AbortSignal } = {},
): Promise<{ jushuitanRpaDryRun: JushuitanRpaDryRunResult; jushuitanRpa?: JushuitanRpaStatus }> {
  const response = await request('/api/jushuitan-rpa/dry-run', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function startJushuitanRpa(
  payload: {
    config?: Record<string, unknown>;
    jobs?: string[];
    login?: boolean;
    headless?: boolean;
    keepOpen?: boolean;
    manualTimeoutMs?: number;
  } = {},
  options: { signal?: AbortSignal } = {},
): Promise<{ jushuitanRpa: JushuitanRpaStatus }> {
  const response = await request('/api/jushuitan-rpa/start', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
export async function continueJushuitanRpa(
  payload: { runId: string; token: string },
  options: { signal?: AbortSignal } = {},
): Promise<{ jushuitanRpa: JushuitanRpaStatus }> {
  const response = await request('/api/jushuitan-rpa/continue', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
    signal: options.signal,
  });
  return parseJsonResponse(response);
}
