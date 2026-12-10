import { abortableDelay } from './abortableDelay';
import { IMPORT_ACTION_LABELS, IMPORT_CONFLICT_OPTIONS, IMPORT_MODE_OPTIONS, IMPORT_SOURCE_LABELS, IMPORT_STATUS_META } from './importOptions';
import { fetchImportJob, importJobIsTerminal, type ImportJobEnvelope, type ImportUploadReceipt, type PersistentImportJobStatus } from './importApi';
import type { ImportConflictRule, ImportJobLog, ImportMode, ImportUniqueKeyProfile, ModuleImportResult } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

export type ImportTaskPhase = 'idle' | 'uploading' | 'planning' | 'preview-ready' | 'committing' | 'succeeded' | 'failed' | 'outcome-unknown' | 'canceled' | 'preview-stale';
export type ImportTaskState = {
  phase: ImportTaskPhase;
  intent: '' | 'preview' | 'direct' | 'commit';
  envelope: ImportJobEnvelope | null;
  upload: ImportUploadReceipt | null;
  error: string;
  startedAt: number;
  elapsedMs: number;
  previewSpecSignature: string;
  uncertainSpecSignature: string;
};

export const INITIAL_STATE: ImportTaskState = {
  phase: 'idle', intent: '', envelope: null, upload: null, error: '', startedAt: 0, elapsedMs: 0,
  previewSpecSignature: '', uncertainSpecSignature: '',
};

export function fileSignature(file: File): string {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

export function phaseFromStatus(status: PersistentImportJobStatus): ImportTaskPhase {
  return status === 'staging' || status === 'planning' ? 'planning' : status;
}

export function jobError(envelope: ImportJobEnvelope, fallback: string): string {
  const error = envelope.job.error;
  const message = error?.message || envelope.operation?.error?.message || fallback;
  const details = error?.details;
  const sourceRow = Number(details?.sourceRow ?? 0);
  const expectedColumns = Number(details?.expectedColumns ?? 0);
  const actualColumns = Number(details?.actualColumns ?? 0);
  if (sourceRow > 0 && expectedColumns > 0 && actualColumns >= 0) {
    return `${message}（第 ${sourceRow} 行：期望 ${expectedColumns} 列，实际 ${actualColumns} 列；整批未导入）`;
  }
  return message;
}

export function isActivePhase(phase: ImportTaskPhase): boolean {
  return phase === 'uploading' || phase === 'planning' || phase === 'committing';
}

export async function settleImportJob(
  initial: ImportJobEnvelope,
  signal: AbortSignal,
  onUpdate: (envelope: ImportJobEnvelope) => void,
): Promise<ImportJobEnvelope> {
  const options = { signal, requestScope: initial.job };
  const alreadyTerminal = importJobIsTerminal(initial.job.status);
  let current = initial;
  if (!alreadyTerminal) onUpdate(current);
  do {
    if (!alreadyTerminal) await abortableDelay(signal, 650, '请求已取消');
    current = await fetchImportJob(current.job.jobKey, options);
    onUpdate(current);
  } while (!alreadyTerminal && !importJobIsTerminal(current.job.status));
  return current;
}

export type ImportRetryPreset = {
  source: 'job';
  jobKey: string;
  requestScope?: WorkspaceRequestScope;
  resumeSealedPreview?: boolean;
  planDigest?: string;
  filename: string;
  tableKey: string;
  tableName: string;
  mode: Exclude<ImportMode, 'created'>;
  uniqueFields: string[];
  conflictRule: ImportConflictRule;
};

export type ImportFollowUpTarget = {
  tableKey: string;
  moduleKey?: string;
  tableName?: string;
  filename?: string;
  postImport?: ModuleImportResult['postImportRecommendations'];
};

export function formatJobTime(value: string | undefined): string {
  if (!value) return '未记录';
  return value.replace('T', ' ').slice(0, 19);
}

export function jobActionLabel(action: string): string {
  return IMPORT_ACTION_LABELS[action] ?? (action || '导入');
}

export function jobStatusMeta(status: string): { label: string; color: 'green' | 'red' | 'blue' | 'grey' } {
  return IMPORT_STATUS_META[status] ?? { label: status || '未知', color: 'grey' };
}

export function normalizeRetryImportMode(action: string): Exclude<ImportMode, 'created'> | null {
  if (action === 'created') return 'create';
  return IMPORT_MODE_OPTIONS.some((option) => option.value === action)
    ? action as Exclude<ImportMode, 'created'>
    : null;
}

export function normalizeImportConflictRule(value: string): ImportConflictRule {
  return IMPORT_CONFLICT_OPTIONS.some((option) => option.value === value)
    ? value as ImportConflictRule
    : 'overwrite';
}

export function jobSourceLabel(source = ''): string {
  if (source.startsWith('connector:')) return `连接器：${source.replace('connector:', '')}`;
  return IMPORT_SOURCE_LABELS[source] ?? (source || '系统');
}

export function jobChangedRows(job: ImportJobLog): number {
  const result = jobImportResult(job);
  return Number(job.insertedRows ?? result?.insertedRows ?? 0)
    + Number(job.overwrittenRows ?? result?.overwrittenRows ?? 0)
    + Number(job.updatedRows ?? result?.updatedRows ?? 0);
}

export function jobImportResult(job: Pick<ImportJobLog, 'result'>): Partial<ModuleImportResult> | null {
  const nested = job.result?.importResult;
  if (nested && typeof nested === 'object') return nested as Partial<ModuleImportResult>;
  return job.result && typeof job.result === 'object' ? job.result as Partial<ModuleImportResult> : null;
}

export function jobIsActive(job: ImportJobLog): boolean {
  return ['staging', 'planning', 'committing', 'running'].includes(job.status);
}

export function jobHasFailureStatus(job: Pick<ImportJobLog, 'status'>): boolean {
  return job.status === 'failed' || job.status === 'preview-stale';
}

export function jobIsSuccessful(job: ImportJobLog): boolean {
  return job.status === 'success' || job.status === 'succeeded';
}

export function jobUniqueKeyQuality(job: ImportJobLog): {
  duplicateRows: number;
  emptyRows: number;
  partialEmptyRows: number;
  legacyStats: boolean;
} {
  const result = jobImportResult(job) ?? {};
  const profile = typeof result.uniqueKeyProfile === 'object' && result.uniqueKeyProfile !== null
    ? result.uniqueKeyProfile as Partial<ImportUniqueKeyProfile>
    : {};
  const hasNewUniqueKeyStats = Boolean(profile && Object.keys(profile).length) || Object.prototype.hasOwnProperty.call(result, 'partialEmptyKeyRows');
  const toNumber = (value: unknown) => {
    const parsed = Number(value ?? 0);
    return Number.isFinite(parsed) ? parsed : 0;
  };
  const emptyRows = toNumber(job.emptyKeyRows ?? result.emptyKeyRows ?? profile.emptyKeyRows);
  return {
    duplicateRows: toNumber(job.duplicateRowsInFile ?? result.duplicateRowsInFile ?? profile.duplicateRowsInFile),
    emptyRows,
    partialEmptyRows: toNumber(job.partialEmptyKeyRows ?? result.partialEmptyKeyRows ?? profile.partialEmptyKeyRows),
    legacyStats: Boolean(job.legacyUniqueKeyStats ?? (!hasNewUniqueKeyStats && emptyRows > 0)),
  };
}
