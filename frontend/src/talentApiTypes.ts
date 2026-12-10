import type { WorkspaceSnapshotInfo } from './workspaceSnapshotApi';

export type TalentSyncConflict = {
  talentId: string;
  field: '达人昵称' | '视频账号';
  existingValue: string;
  incomingValue: string;
  source: 'douyin' | 'table' | 'target' | 'file';
  sourceTableKey?: string;
  sourceTableName?: string;
  sourceTalentIdField?: string;
  sourceField?: string;
  sourceTimeField?: string;
  sourceTime?: string;
};

export type TalentFieldMapping = { talentId: string; nickname: string; videoAccount: string };
export type TalentSourceCleanupCandidate = {
  moduleKey: string;
  tableKey: string;
  name: string;
  planDigest: string;
  allowed: boolean;
  blockers: Array<string | { type?: string; label?: string; detail?: string }>;
  disposable: boolean;
};
export type TalentImportPreview = {
  previewToken: string;
  expiresInSeconds: number;
  filename: string;
  headers: string[];
  fieldMapping: TalentFieldMapping;
  stats: { sourceRows: number; validRows: number; invalidRows: number; uniqueTalentIds: number; newTalentIds: number; unchangedValues: number; fillEmptyValues: number; conflicts: number; fileDuplicateRows: number; fileConflicts: number };
  conflicts: TalentSyncConflict[];
};
export type TalentImportResponse = {
  talentMap: Array<Record<string, unknown>>;
  importResult: { jobKey: string; filename: string; importedRows: number; insertedRows: number; updatedRows: number; overwrittenRows: number; skippedRows: number; conflicts: number; decision: 'keep' | 'overwrite' | 'abort'; beforeRows: number; afterRows: number; fileDigest: string };
  sourceCleanupCandidates: TalentSourceCleanupCandidate[];
};
export type TalentCleanupResponse = {
  deletedSource?: { moduleKey?: string; tableKey?: string; name?: string };
  sourceCleanup?: Record<string, unknown>;
  sourceCleanupCandidates: TalentSourceCleanupCandidate[];
  talentMap: Array<Record<string, unknown>>;
  recoverySnapshot?: WorkspaceSnapshotInfo;
};

export type TalentSyncConflictEnvelope = {
  talentMap: Array<Record<string, unknown>>;
  requiresConflictResolution?: boolean;
  conflictToken?: string;
  conflicts?: TalentSyncConflict[];
  sourceCleanupCandidates?: TalentSourceCleanupCandidate[];
};
