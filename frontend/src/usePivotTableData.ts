import { useEffect, useMemo, useState } from 'react';
import { buildPivotMatrix, buildPivotQueryBundle, type PivotQueryBundle } from './pivotModel';
import { queryPivot } from './pivotQueryApi';
import { isStoppedQuery } from './operationStatus';
import { useOperationRequest } from './useOperationRequest';
import { getPayloadRequestScope, getPayloadRequestScopeKey, isCurrentWorkspaceRequestScope } from './workspaceClient';
import type { SearchScope } from './viewModel';
import type { DashboardDataPayload, DashboardFilterRule, PivotViewDefinition, TableQueryResult } from './types';

type Results = Partial<Record<keyof PivotQueryBundle, TableQueryResult>>;

export function usePivotTableData(
  payload: DashboardDataPayload,
  tableKey: string,
  definition: PivotViewDefinition,
  filters: DashboardFilterRule[],
  search = '',
  revision?: string,
  scope?: SearchScope,
) {
  const requests = useMemo(
    () => buildPivotQueryBundle(tableKey, definition, filters, search, scope),
    [definition, filters, search, scope, tableKey],
  );
  const tasks = {
    main: useOperationRequest('table-query'), rowTotals: useOperationRequest('table-query'),
    columnTotals: useOperationRequest('table-query'), grandTotal: useOperationRequest('table-query'),
  };
  const [accepted, setAccepted] = useState<{ key: string; results: Results } | null>(null);
  const [attempt, retry] = useState(0);
  const key = JSON.stringify([getPayloadRequestScopeKey(payload), requests, revision, attempt]);
  const active = (Object.keys(requests) as (keyof PivotQueryBundle)[]).filter(name => requests[name]);
  useEffect(() => {
    setAccepted(null);
    const requestScope = getPayloadRequestScope(payload);
    if (!active.length || !requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const controller = new AbortController();
    const jobs = active.map(name => ({ name, task: tasks[name], lease: tasks[name].begin(requestScope) }));
    const queries = jobs.map(({ name, lease }) => ({ ...requests[name]!, operationKey: lease.operationKey! }));
    queryPivot(queries, { signal: controller.signal, requestScope }).then(entries => {
      const results: Results = {};
      for (const [i, { name, task, lease }] of jobs.entries()) {
        if (!task.canPublish(lease)) continue;
        const item = entries[i];
        if (item instanceof Error) task.fail(lease, item, '透视查询失败');
        else if (task.complete(lease, item.operation)) results[name] = item.tableQuery;
      }
      if (Object.keys(results).length === jobs.length) setAccepted({ key, results });
    }).catch(error => {
      for (const { task, lease } of jobs) if (task.canPublish(lease)) task.fail(lease, error, '透视查询失败');
    });
    return () => {
      controller.abort();
      for (const { task } of jobs) task.abandon();
    };
  }, [key]);
  const results = accepted?.key === key ? accepted.results : null;
  const group = active.map(name => tasks[name]);
  const failed = group.find(task => isStoppedQuery(task.status));
  const leader = failed ?? group.find(task => task.status !== 'succeeded') ?? tasks.main;
  const main = results?.main;
  const mismatch = !!main && active.some(name => {
    const result = results?.[name];
    return result?.sourceVersion !== main.sourceVersion || result?.aggregateVersion !== main.aggregateVersion || result?.rangeVersion !== main.rangeVersion
      || result?.filteredRows !== main.filteredRows || result.totalRows !== main.totalRows;
  });
  const ready = failed || mismatch ? null : results;
  const matrix = useMemo(() => buildPivotMatrix(definition, ready?.main ?? null, ready?.rowTotals ?? null,
    ready?.columnTotals ?? null, ready?.grandTotal ?? null), [definition, ready]);
  const error = matrix.missingTotals ? '部分分组缺少合计，请缩小筛选范围。'
    : mismatch ? '透视数据或口径版本不一致，请重新查询。' : '';
  const loading = Boolean(active.length && !failed && !results);
  return {
    matrix, mainRequest: requests.main, loading, error: error || failed?.error || '', hasPreviousResult: false,
    result: error ? null : ready?.main ?? null,
    operation: error ? null : leader.receipt,
    status: error ? 'failed' as const : loading && leader.status === 'succeeded' ? 'running' as const : leader.status,
    elapsedMs: leader.elapsedMs,
    cancel: async () => { await Promise.all(group.map(task => task.cancel())); },
    retry: () => retry(i => i + 1),
  };
}
