import { useCallback, useEffect, useMemo, useState } from 'react';
import { queryTable } from './sourceApi';
import { isActiveOperationStatus } from './operationStatus';
import type { DashboardDataPayload, OperationReceipt, ScopedRequestOptions, TableQueryRequest, TableQueryResult } from './types';
import { useOperationRequest } from './useOperationRequest';
import { getPayloadRequestScope, getPayloadRequestScopeKey, isCurrentWorkspaceRequestScope } from './workspaceClient';

export const DEFAULT_TABLE_QUERY_PAGE_SIZE = 50;
export const TABLE_QUERY_EXPORT_LIMIT = 10000;

export function matchesExportPreview(preview: TableQueryResult, result: TableQueryResult): boolean {
  if (result.tableKey !== preview.tableKey || result.filteredRows !== preview.filteredRows
    || result.totalRows !== preview.totalRows || result.offset
    || result.rows.length !== Math.min(preview.filteredRows, TABLE_QUERY_EXPORT_LIMIT)) return false;
  const fields = preview.columns;
  if (!fields?.length || result.rows.length < result.filteredRows) return true;
  // Order can change between queries. Match only the preview projection, including duplicates.
  const key = (row: Record<string, unknown>) => JSON.stringify(fields.map(field => row[field]));
  const missing = new Map<string, number>();
  for (const row of preview.rows) {
    const id = key(row);
    missing.set(id, (missing.get(id) ?? 0) + 1);
  }
  for (const row of result.rows) {
    if (!missing.size) break;
    const id = key(row);
    const count = missing.get(id);
    if (count === 1) missing.delete(id);
    else if (count) missing.set(id, count - 1);
  }
  return !missing.size;
}

export function useTableQueryResult(payload: DashboardDataPayload, request: TableQueryRequest | null, dataRevision?: string) {
  return useWorkspaceQueryResult(payload, request, 'table-query', queryTable, 'tableQuery', '后端查询失败', dataRevision);
}

export function useWorkspaceQueryResult<Request extends object, Response extends { operation: OperationReceipt }, Key extends keyof Response>(
  payload: DashboardDataPayload,
  request: Request | null,
  kind: 'table-query' | 'relationship-query',
  execute: (request: Request, options: ScopedRequestOptions) => Promise<Response>,
  resultKey: Key,
  failure: string,
  dataRevision?: string,
) {
  const requestSignature = useMemo(() => (request ? JSON.stringify(request) : ''), [request]);
  const requestScope = getPayloadRequestScope(payload);
  const scopeKey = getPayloadRequestScopeKey(payload);
  // Filtering and paging can keep a labelled previous result. Changing the
  // dimensions, measure or output columns cannot reuse that result's rows.
  const shape = useMemo(() => {
    if (!request) return '';
    const { filters, search, searchTerms, searchColumns, sort, limit, offset, ...output } = request as Partial<TableQueryRequest>;
    return JSON.stringify(output);
  }, [request]);
  const [accepted, setAccepted] = useState<{
    scopeKey: string; result: Response[Key]; dataRevision?: string; shape: string; requestSignature: string;
  } | null>(null);
  const result = accepted?.scopeKey === scopeKey && accepted.dataRevision === dataRevision && accepted.shape === shape
    ? accepted.result : null;
  const [attempt, setAttempt] = useState(0);
  const queryRequest = useOperationRequest(kind);
  useEffect(() => {
    if (!requestSignature || !requestScope || !isCurrentWorkspaceRequestScope(requestScope)) {
      if (!requestSignature) setAccepted(null);
      queryRequest.reset();
      return undefined;
    }
    const lease = queryRequest.begin(requestScope);
    const nextRequest = JSON.parse(requestSignature) as Request;
    execute(nextRequest, { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope })
      .then((response) => {
        if (!queryRequest.canPublish(lease)) return;
        setAccepted({ scopeKey, result: response[resultKey], dataRevision, shape, requestSignature });
        queryRequest.complete(lease, response.operation);
      })
      .catch((requestError) => {
        if (!queryRequest.canPublish(lease)) return;
        queryRequest.fail(lease, requestError, failure);
      });
    return queryRequest.abandon;
  }, [
    attempt,
    dataRevision,
    shape,
    execute,
    failure,
    queryRequest.abandon,
    queryRequest.begin,
    queryRequest.complete,
    queryRequest.fail,
    queryRequest.canPublish,
    queryRequest.reset,
    requestSignature,
    resultKey,
    scopeKey,
  ]);
  const cancel = useCallback(async () => {
    await queryRequest.cancel();
  }, [queryRequest.cancel]);
  const retry = useCallback(() => setAttempt((current) => current + 1), []);
  return {
    result,
    loading: isActiveOperationStatus(queryRequest.status),
    error: queryRequest.error,
    status: queryRequest.status,
    operation: queryRequest.receipt,
    elapsedMs: queryRequest.elapsedMs,
    hasPreviousResult: Boolean(result) && (accepted?.requestSignature !== requestSignature
      || (queryRequest.status !== 'succeeded' && queryRequest.status !== 'idle')),
    cancel,
    retry,
  };
}

export function getTableQueryPageCount(filteredRows: number, pageSize: number): number {
  return Math.max(1, Math.ceil(filteredRows / pageSize));
}

export function usePaginatedTableQuery(payload: DashboardDataPayload, request: TableQueryRequest | null, resetOn: readonly unknown[], dataRevision?: string) {
  const [page, setPage] = useState({ index: 0, size: DEFAULT_TABLE_QUERY_PAGE_SIZE, resetOn });
  // Discard the old offset before building a query with new conditions.
  const reset = resetOn.some((value, index) => !Object.is(value, page.resetOn[index]));
  const pageIndex = reset ? 0 : page.index;
  if (reset) setPage({ ...page, index: 0, resetOn });
  const query = useTableQueryResult(payload, useMemo(() => request && {
    ...request, limit: page.size, offset: pageIndex * page.size,
  }, [request, page.size, pageIndex]), dataRevision);
  const lastPageIndex = getTableQueryPageCount(query.result?.filteredRows ?? 0, page.size) - 1;
  if (pageIndex > lastPageIndex) setPage({ ...page, index: lastPageIndex });
  return {
    query, pageIndex, pageSize: page.size,
    setPageIndex: (index: number) => setPage((current) => ({ ...current, index })),
    setPageSize: (size: number) => setPage((current) => ({ ...current, index: 0, size })),
  };
}
