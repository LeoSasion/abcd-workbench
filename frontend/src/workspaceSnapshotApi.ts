import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import type { ScopedRequestOptions, WorkspaceInfo } from './types';

export type WorkspaceSnapshotStatus = 'ready' | 'invalid' | 'missing';
export type WorkspaceSnapshotOrigin = 'manual' | 'automatic';

export type WorkspaceSnapshotActor = {
  actor?: string;
  role?: string;
  source?: string;
};

export type WorkspaceSnapshotInfo = {
  snapshotKey: string;
  status: WorkspaceSnapshotStatus;
  label: string;
  reason: string;
  sourceWorkspaceKey: string;
  sourceWorkspaceName: string;
  origin: WorkspaceSnapshotOrigin;
  createdAt: string;
  createdBy: string | WorkspaceSnapshotActor;
  sizeBytes: number;
  sha256: string;
  manifestSha256: string;
  reviewCounts?: { tables: number; versions: number; pending: number; closed: number; samples: number };
  error?: string;
};

export type WorkspaceSnapshotRestoreResponse = {
  snapshot: WorkspaceSnapshotInfo;
  workspace: WorkspaceInfo;
  workspaces: WorkspaceInfo[];
  requestKey: string;
};

function snapshotStatus(value: unknown): WorkspaceSnapshotStatus {
  if (value === 'ready' || value === 'missing' || value === 'invalid') return value;
  return 'invalid';
}

function snapshotOrigin(value: unknown, reason: string): WorkspaceSnapshotOrigin {
  if (value === 'automatic') return 'automatic';
  if (value === 'manual') return 'manual';
  return reason === 'manual' ? 'manual' : 'automatic';
}

function parseSnapshot(value: unknown): WorkspaceSnapshotInfo {
  if (!isObject(value)) throw new Error('恢复点回执格式错误');
  const scope = isObject(value.scope) ? value.scope : {};
  const database = isObject(value.database) ? value.database : {};
  const reason = String(value.reason || 'manual');
  const sourceWorkspaceKey = String(value.sourceWorkspaceKey || scope.workspaceKey || '');
  const counts = value.reviewCounts;
  return {
    snapshotKey: String(value.snapshotKey || ''),
    status: snapshotStatus(value.status),
    label: String(value.label || ''),
    reason,
    sourceWorkspaceKey,
    sourceWorkspaceName: String(value.sourceWorkspaceName || scope.workspaceName || sourceWorkspaceKey),
    origin: snapshotOrigin(value.origin, reason),
    createdAt: String(value.createdAt || ''),
    createdBy: typeof value.createdBy === 'string' || isObject(value.createdBy) ? value.createdBy : '',
    sizeBytes: Number(value.sizeBytes ?? database.sizeBytes ?? 0) || 0,
    sha256: String(value.sha256 || database.sha256 || ''),
    manifestSha256: String(value.manifestSha256 || ''),
    ...(isObject(counts) && ['tables','versions','pending','closed','samples'].every(k =>
      typeof counts[k] === 'number' && Number.isSafeInteger(counts[k]) && counts[k] >= 0)
      ? { reviewCounts: counts as WorkspaceSnapshotInfo['reviewCounts'] } : {}),
    error: value.error ? String(value.error) : undefined,
  };
}

function snapshotFromResponse(value: unknown): WorkspaceSnapshotInfo {
  if (!isObject(value)) throw new Error('恢复点回执格式错误');
  return parseSnapshot(isObject(value.snapshot) ? value.snapshot : value);
}

export async function fetchWorkspaceSnapshots(options: ScopedRequestOptions = {}): Promise<WorkspaceSnapshotInfo[]> {
  const response = await request('/api/workspace-snapshots', { signal: options.signal }, '恢复点加载失败', { scope: options.requestScope });
  const payload = await parseJsonResponse<unknown>(response, '恢复点加载失败');
  if (!isObject(payload) || !Array.isArray(payload.snapshots)) throw new Error('恢复点列表回执格式错误');
  return payload.snapshots.map(parseSnapshot);
}

export async function createWorkspaceSnapshot(
  payload: { label?: string; requestKey?: string },
  options: ScopedRequestOptions = {},
): Promise<WorkspaceSnapshotInfo> {
  const response = await postJson<unknown>(
    '/api/workspace-snapshots',
    payload,
    { ...options, operationKey: payload.requestKey },
    '创建恢复点失败',
  );
  return snapshotFromResponse(response);
}

export async function verifyWorkspaceSnapshot(
  snapshotKey: string,
  payload: { sourceWorkspaceKey: string; reviewCounts?: boolean },
  options: ScopedRequestOptions = {},
): Promise<WorkspaceSnapshotInfo> {
  const response = await postJson<unknown>(
    `/api/workspace-snapshots/${encodeURIComponent(snapshotKey)}/verify`,
    payload,
    options,
    '校验恢复点失败',
  );
  return snapshotFromResponse(response);
}

export async function restoreWorkspaceSnapshot(
  snapshotKey: string,
  payload: { sourceWorkspaceKey: string; name: string; expectedManifestSha256?: string; requestKey?: string },
  options: ScopedRequestOptions = {},
): Promise<WorkspaceSnapshotRestoreResponse> {
  const response = await postJson<WorkspaceSnapshotRestoreResponse>(
    `/api/workspace-snapshots/${encodeURIComponent(snapshotKey)}/restore`,
    payload,
    { ...options, operationKey: payload.requestKey },
    '恢复工作区失败',
  );
  if (!response.workspace || !Array.isArray(response.workspaces)) {
    throw new Error('恢复工作区回执格式错误');
  }
  return {
    snapshot: snapshotFromResponse(response),
    workspace: response.workspace,
    workspaces: response.workspaces,
    requestKey: String(response.requestKey || payload.requestKey || ''),
  };
}
