import { ApiResponseError, postJson } from './apiClient';
import { isTableQueryEnvelope } from './sourceApi';
import type { OperationReceipt, ScopedRequestOptions, TableQueryRequest, TableQueryResult } from './types';
import { hasSameScope } from './workspaceClient';

type PivotRequest = TableQueryRequest & { operationKey: string };
type Entry = { status: number; body: {
  tableQuery: TableQueryResult; operation: OperationReceipt; code?: string; error?: string;
} };

export function sameProjection(query: TableQueryRequest, result: TableQueryResult) {
  const groups = query.groupFields ?? [];
  if (result.groups?.length !== groups.length || groups.some((group, i) => {
    const actual = result.groups?.[i];
    return typeof group === 'string' || actual?.field !== group.field || actual.outputName !== group.alias
      || (actual.timeGrain || '') !== (group.timeGrain || '');
  })) return false;
  if (!query.measures) return query.aggregation === result.aggregation && query.measure === result.measure;
  return query.measures.length === result.measures?.length && query.measures.every((measure, i) => {
    const actual = result.measures?.[i];
    return actual?.aggregation === measure.aggregation && actual.field === measure.field && actual.outputName === measure.alias;
  });
}

export async function queryPivot(queries: PivotRequest[], options: ScopedRequestOptions) {
  const { requestScope } = options;
  if (!requestScope) throw new Error('请重新选择工作区');
  const batch = await postJson<{ queries: Entry[] }>('/api/table-query', {
    queries: queries.map(query => ({ ...query, versioned: true })),
  }, { requestScope, signal: options.signal });
  if (!Array.isArray(batch.queries) || batch.queries.length !== queries.length) throw new Error('透视结果不完整，请重新查询');
  return queries.map((request, index) => {
    const entry = batch.queries[index];
    const body = entry?.body;
    const receipt = body?.operation;
    if (!receipt || receipt.operationKey !== request.operationKey || receipt.kind !== 'table-query'
      || !hasSameScope(requestScope, receipt)) return new Error('透视查询回执不匹配，请重新查询');
    if (entry.status !== 200 || receipt.status !== 'succeeded') {
      return new ApiResponseError(body.error ?? '透视查询失败', body.code, receipt, entry.status);
    }
    const result = body.tableQuery;
    if (!isTableQueryEnvelope(body) || result.mode !== 'aggregate' || result.tableKey !== request.tableKey
      || result.queryReceipt?.requestId !== request.operationKey || !/^[0-9a-f]{64}$/.test(result.aggregateVersion ?? '')
      || !sameProjection(request, result)) return new Error('透视字段或版本不匹配，请重新查询');
    return body;
  });
}
