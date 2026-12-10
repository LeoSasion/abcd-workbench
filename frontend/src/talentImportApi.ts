import { parseJsonResponse, postJson, request } from './apiClient';
import type { RequestOptions, ScopedRequestOptions } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';
import type { TalentCleanupResponse, TalentFieldMapping, TalentImportPreview, TalentImportResponse, TalentSourceCleanupCandidate } from './talentApiTypes';

type ImportDecision = 'keep' | 'overwrite' | 'abort';

function uploadForm(file: File, fieldMapping: TalentFieldMapping, extra: Record<string, string> = {}) {
  const form = new FormData();
  form.append('file', file);
  form.append('fieldMapping', JSON.stringify(fieldMapping));
  Object.entries(extra).forEach(([key, value]) => form.append(key, value));
  return form;
}

async function postTalentImport<T>(endpoint: string, file: File, fieldMapping: TalentFieldMapping, options: ScopedRequestOptions, label: string, extra?: Record<string, string>): Promise<T> {
  const headers = new Headers();
  if (options.operationKey) headers.set('X-BI-Operation-Key', options.operationKey);
  const response = await request(endpoint, {
    method: 'POST', headers, body: uploadForm(file, fieldMapping, extra), signal: options.signal,
  }, undefined, { scope: options.requestScope });
  return parseJsonResponse(response, label);
}

export function previewTalentImport(file: File, fieldMapping: TalentFieldMapping, options: ScopedRequestOptions = {}): Promise<TalentImportPreview> {
  return postTalentImport('/api/talent-map/import-preview', file, fieldMapping, options, '达人文件预览失败');
}

export function executeTalentImport(file: File, previewToken: string, fieldMapping: TalentFieldMapping, defaultDecision: ImportDecision, options: ScopedRequestOptions = {}): Promise<TalentImportResponse> {
  return postTalentImport('/api/talent-map/import', file, fieldMapping, options, '达人文件导入失败', { previewToken, defaultDecision });
}

export async function cleanupTalentSource(candidate: TalentSourceCleanupCandidate, options: RequestOptions & { requestScope: WorkspaceRequestScope }): Promise<TalentCleanupResponse> {
  return postJson('/api/talent-map/cleanup-source', { moduleKey: candidate.moduleKey, planDigest: candidate.planDigest }, options, '删除同步来源表失败');
}
