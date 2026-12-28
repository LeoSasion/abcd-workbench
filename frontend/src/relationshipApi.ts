import { hasNumbers, isObject, parseJsonResponse, postJson, request } from './apiClient';
import type {
  DashboardDataPayload,
  DashboardFilterRule,
  DataRelationshipConfig,
  RelationshipSaveDraft,
  DataRelationshipFieldMapping,
  DataRelationshipJoinType,
  DataRelationshipPreview,
  DataRelationshipQueryField,
  DataRelationshipQueryResult,
  RelationshipAggregation,
  RelationshipValidationHistoryEntry,
  ScopedRequestOptions,
  OperationReceipt,
  DomainEnhancementSource,
  RelationshipRecommendation,
} from './types';

const isRelationshipPreviewEnvelope = (value: unknown) => isObject(value) && isObject(value.relationshipPreview)
  && Array.isArray(value.relationshipPreview.fieldMappings) && Array.isArray(value.relationshipPreview.rows)
  && isObject(value.relationshipPreview.metrics)
  && hasNumbers(value.relationshipPreview.metrics, ['leftRows', 'rightRows', 'scopedRightRows', 'preAggregatedRightRows', 'matchedLeftRows', 'unmatchedLeftRows', 'joinedRows', 'matchRate', 'rowInflationRate']);

export async function fetchRelationshipValidationHistory(
  relationKey: string,
  { signal, requestScope: scope }: ScopedRequestOptions,
): Promise<{ history: RelationshipValidationHistoryEntry[] }> {
  const response = await request(`/api/relationship-validation-history?relationKey=${encodeURIComponent(relationKey)}`, { signal }, undefined, { scope });
  return parseJsonResponse(response);
}

export async function recommendRelationships(payload: { limit?: number } = {}, options: ScopedRequestOptions = {}): Promise<{ relationshipRecommendations: RelationshipRecommendation[]; generatedAt: string; excludedSavedRelationships: boolean; operation: OperationReceipt }> {
  return postJson('/api/relationship-recommendations', payload, options);
}

export async function saveRelationship(payload: Omit<RelationshipSaveDraft, 'relationFilters'> & {
  relationFilters?: DataRelationshipConfig['relationFilters'];
  createdBy?: 'manual' | 'agent' | string;
  domainEnhancementSource?: DomainEnhancementSource;
}, options: ScopedRequestOptions = {}): Promise<DashboardDataPayload & {
  savedRelationship?: string;
  relationshipMigrationReceipt?: {
    affectedCount: number;
    migratedCount: number;
    widgets: Array<{ dashboardKey: string; dashboardName: string; moduleKey: string; title: string; chartType: string }>;
  };
}> {
  return postJson('/api/relationships', payload, options);
}

export async function deleteRelationship(
  relation: DataRelationshipConfig,
  options: ScopedRequestOptions = {},
  requestPayload: Pick<RelationshipSaveDraft, 'force' | 'confirmedWidgets' | 'confirmedViews'> = {},
): Promise<DashboardDataPayload & { deletedRelationship?: string }> {
  return postJson(`/api/relationships/${encodeURIComponent(relation.relationKey)}`, {
    action: 'delete',
    expectedRelationshipRevision: relation.relationshipRevision,
    confirmedWidgets: requestPayload.confirmedWidgets,
    confirmedViews: requestPayload.confirmedViews,
    force: requestPayload.force === true,
  }, options);
}

export async function previewRelationship(payload: {
  name?: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters?: DataRelationshipConfig['relationFilters'];
  preAggregation?: DataRelationshipConfig['preAggregation'];
  joinType: DataRelationshipJoinType;
  enabled?: boolean;
  limit?: number;
}, options: ScopedRequestOptions = {}): Promise<{ relationshipPreview: DataRelationshipPreview }> {
  return postJson('/api/relationship-preview', payload, options, '关系预览失败', isRelationshipPreviewEnvelope);
}

export async function queryRelationship(payload: {
  versioned?: boolean;
  relationKey?: string;
  name?: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters?: DataRelationshipConfig['relationFilters'];
  preAggregation?: DataRelationshipConfig['preAggregation'];
  joinType: DataRelationshipJoinType;
  enabled?: boolean;
  groupFields: DataRelationshipQueryField[];
  measure?: DataRelationshipQueryField | null;
  aggregation: RelationshipAggregation;
  minimumGroupCount?: number;
  sortBy?: 'metric' | 'dimension';
  sortDirection?: 'asc' | 'desc';
  filters?: DashboardFilterRule[];
  limit?: number;
}, options: ScopedRequestOptions = {}): Promise<{ relationshipQuery: DataRelationshipQueryResult; operation: OperationReceipt }> {
  const response = await postJson<{ relationshipQuery: DataRelationshipQueryResult; operation: OperationReceipt }>(
    '/api/relationship-query', payload, options,
  );
  const { relationshipQuery: result, operation } = response;
  const scope = options.requestScope;
  if (payload.versioned && (operation?.kind !== 'relationship-query' || operation.status !== 'succeeded'
    || !operation.operationKey || operation.operationKey !== result?.queryReceipt?.requestId
    || (options.operationKey && operation.operationKey !== options.operationKey)
    || (scope && (scope.workspaceKey !== operation.workspaceKey || scope.userWorkspaceKey !== operation.userWorkspaceKey))
    || result.leftTableKey !== payload.leftTableKey || result.rightTableKey !== payload.rightTableKey
    || ![payload.leftTableKey, payload.rightTableKey].every(key => /^[a-f0-9]{64}$/.test(result.sourceVersions?.[key] ?? ''))
  )) throw new Error('跨表来源版本或回执不匹配，请重新查询。');
  return response;
}
