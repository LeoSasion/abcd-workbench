import { postJson } from './apiClient';
import type { OperationScope } from './operationApi';

export type Manifest = {
  batchKey: string;
  files: { uploadToken: string; folder: string }[];
};
export type GroupPlan = {
  plan: { name: string; headers: string[]; indexes: number[]; repeated: boolean }[];
  token: string;
};
export type BatchReceipt = {
  committed: boolean;
  files: { result: { tableKey: string; tableName: string; importedRows: number } }[];
};

export function runGroupPreview(intent: Manifest, operationKey: string, requestScope: OperationScope, signal?: AbortSignal) {
  return postJson<GroupPlan>('/api/grouped-import/preview', { intent }, { operationKey, signal, requestScope });
}
export function submitFileGroups(intent: Manifest, review: GroupPlan, operationKey: string, requestScope: OperationScope, replayOnly: boolean, signal?: AbortSignal) {
  const requestKey = intent.batchKey + ':commit';
  return postJson<BatchReceipt>('/api/grouped-import/apply', {
    intent, ...review, confirm: !replayOnly, replayOnly, requestKey,
  }, { operationKey, signal, requestScope, headers: { 'X-BI-Request-Key': requestKey } });
}
