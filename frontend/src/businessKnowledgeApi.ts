import { isObject, parseJsonResponse, postJson, request } from './apiClient';
import type { BusinessKnowledgeEntry, ScopedRequestOptions } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

type BusinessKnowledgeWriteOptions = { signal?: AbortSignal; requestScope: WorkspaceRequestScope };

export async function fetchBusinessKnowledge(options: {
  kind?: BusinessKnowledgeEntry['kind'];
  search?: string;
  includeArchived?: boolean;
} = {}, { signal, requestScope }: Pick<ScopedRequestOptions, 'signal' | 'requestScope'> = {}): Promise<BusinessKnowledgeEntry[]> {
  const params = new URLSearchParams();
  if (options.kind) params.set('kind', options.kind);
  if (options.search) params.set('search', options.search);
  if (options.includeArchived) params.set('includeArchived', 'true');
  const response = await request(`/api/business-knowledge?${params.toString()}`, { signal }, undefined, { scope: requestScope });
  const result = await parseJsonResponse<{ businessKnowledge: BusinessKnowledgeEntry[] }>(
    response, '读取业务知识失败', (value) => isObject(value) && Array.isArray(value.businessKnowledge),
  );
  return result.businessKnowledge;
}

export async function writeBusinessKnowledge(
  knowledgeKey: string | undefined,
  payload: Partial<BusinessKnowledgeEntry> & { action?: 'update' | 'delete'; expectedVersion?: number },
  requestOptions: BusinessKnowledgeWriteOptions,
): Promise<void> {
  const updating = knowledgeKey !== undefined;
  const suffix = updating ? `/${encodeURIComponent(knowledgeKey)}` : '';
  await postJson(
    `/api/business-knowledge${suffix}`,
    payload,
    requestOptions,
    updating ? '更新业务知识失败' : '新增业务知识失败',
    (value) => isObject(value) && (updating ? typeof value.deleted === 'boolean' : isObject(value.businessKnowledgeEntry)),
  );
}
