import { useCallback, useEffect, useMemo, useState } from 'react';
import { queryTable } from './sourceApi';
import { isActiveOperationStatus, isStoppedQuery } from './operationStatus';
import type { DashboardDataPayload, OperationReceipt, ScopedRequestOptions, TableQueryRequest, TableQueryResult } from './types';
import { useOperationRequest } from './useOperationRequest';
import { getPayloadRequestScope, getPayloadRequestScopeKey, isCurrentWorkspaceRequestScope } from './workspaceClient';

export const DEFAULT_TABLE_QUERY_PAGE_SIZE = 50;
export const TABLE_QUERY_EXPORT_LIMIT = 10000;

export function matchesExportPreview(preview: TableQueryResult, result: TableQueryResult): boolean {
  if (!preview.sourceVersion || result.sourceVersion !== preview.sourceVersion
    || !preview.queryVersion || result.queryVersion !== preview.queryVersion
    || !preview.rangeVersion || result.rangeVersion !== preview.rangeVersion
    || preview.mode !== 'detail' || result.mode !== 'detail'
    || result.tableKey !== preview.tableKey || result.filteredRows !== preview.filteredRows
    || result.totalRows !== preview.totalRows || result.offset
    || result.rows.length !== Math.min(preview.filteredRows, TABLE_QUERY_EXPORT_LIMIT)) return false;
  // The server verified the entire source, even if the preview page is
  // beyond the export cap. Also check the overlapping cells in their order.
  const offset = preview.offset ?? 0;
  return !!preview.columns?.length && preview.columns.every(field => result.columns?.includes(field)
    && preview.rows.every((row, index) => offset + index >= result.rows.length
      || (field in row && row[field] === result.rows[offset + index][field])));
}

export type ReportPreview = (result: TableQueryResult | null | undefined) => void;

export function useTableQueryResult(payload: DashboardDataPayload, request: TableQueryRequest | null, dataRevision?: string, report?: ReportPreview) {
  const query = useWorkspaceQueryResult(payload, request, 'table-query', queryTable, 'tableQuery', '后端查询失败', dataRevision);
  useEffect(() => {
    report?.(query.status === 'succeeded' && !query.hasPreviousResult ? query.result
      : isStoppedQuery(query.status) ? null : undefined);
  }, [report, query.status, query.result, query.hasPreviousResult]);
  return query;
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

export function usePaginatedTableQuery(payload: DashboardDataPayload, request: TableQueryRequest | null,
  resetOn: readonly unknown[], dataRevision?: string, initialSize = DEFAULT_TABLE_QUERY_PAGE_SIZE) {
  // Keep the page for identical criteria, including dashboard filters.
  const series = JSON.stringify([getPayloadRequestScopeKey(payload), dataRevision, request, resetOn]);
  const [saved, setPage] = useState<{ series: string; index: number; size: number; version?: string }>(
    { series, index: 0, size: initialSize });
  const page = saved.series === series ? saved : { series, index: 0, size: saved.size, version: undefined };
  if (saved !== page) setPage(page);
  const query = useTableQueryResult(payload, request && {
    ...request, limit: page.size, offset: page.index * page.size,
    ...(page.version && { expectedQueryVersion: page.version }),
  }, dataRevision);
  if (query.status === 'succeeded' && !query.hasPreviousResult && query.result) {
    const last = getTableQueryPageCount(query.result.filteredRows, page.size) - 1;
    if (page.index > last) setPage({ ...page, index: last });
  }
  function move(index: number, size = page.size) {
    const version = query.result?.queryVersion;
    if (query.status !== 'succeeded' || query.hasPreviousResult || !version) return;
    setPage({ series, index, size, version });
  }
  // Never retry an obsolete offset without its guard. A retry after a failed
  // export must also return to the first page, retaining the user's criteria.
  function restart() {
    if (page.version) setPage({ series, index: 0, size: page.size });
    else query.retry();
  }
  const stale = query.operation?.error?.code === 'QUERY_VERSION_CHANGED';
  return {
    query: stale ? { ...query, result: null, hasPreviousResult: false, retry: restart, restart } : { ...query, restart },
    pageIndex: page.index, pageSize: page.size, setPageIndex: move, setPageSize: (size: number) => move(0, size),
  };
}
