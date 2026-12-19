import { useCallback, useMemo } from 'react';
import { buildPivotMatrix, buildPivotQueryBundle } from './pivotModel';
import type { SearchScope } from './viewModel';
import { useTableQueryResult } from './useTableQueryResult';
import type { DashboardDataPayload, DashboardFilterRule, PivotViewDefinition } from './types';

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
  const mainQuery = useTableQueryResult(payload, requests.main, revision);
  const rowTotalsQuery = useTableQueryResult(payload, requests.rowTotals, revision);
  const columnTotalsQuery = useTableQueryResult(payload, requests.columnTotals, revision);
  const grandTotalQuery = useTableQueryResult(payload, requests.grandTotal, revision);
  // A new main query must never be paired with totals left over from the
  // previous filters. Treat the active requests as one visible result.
  const group = [mainQuery, rowTotalsQuery, columnTotalsQuery, grandTotalQuery]
    .filter((_, index) => [requests.main, requests.rowTotals, requests.columnTotals, requests.grandTotal][index]);
  const failed = group.find(q => ['failed', 'timed-out', 'canceled'].includes(q.status));
  const pending = group.find(q => !q.result || q.loading || q.hasPreviousResult || q.status !== 'succeeded');
  const countsDiffer = !pending && group.some(q => q.result?.filteredRows !== mainQuery.result?.filteredRows
    || q.result?.totalRows !== mainQuery.result?.totalRows);
  const confirmed = !!requests.main && !pending && !countsDiffer;
  const leader = failed ?? pending ?? mainQuery;
  const matrix = useMemo(() => buildPivotMatrix(
    definition, confirmed ? mainQuery.result : null,
    confirmed ? rowTotalsQuery.result : null,
    confirmed ? columnTotalsQuery.result : null,
    confirmed ? grandTotalQuery.result : null,
  ), [confirmed, columnTotalsQuery.result, definition, grandTotalQuery.result, mainQuery.result, rowTotalsQuery.result]);
  const mismatch = countsDiffer || matrix.missingTotals;
  const cancel = useCallback(async () => {
    await Promise.all([
      mainQuery.cancel(),
      rowTotalsQuery.cancel(),
      columnTotalsQuery.cancel(),
      grandTotalQuery.cancel(),
    ]);
  }, [columnTotalsQuery.cancel, grandTotalQuery.cancel, mainQuery.cancel, rowTotalsQuery.cancel]);
  const retry = useCallback(() => {
    mainQuery.retry();
    rowTotalsQuery.retry();
    columnTotalsQuery.retry();
    grandTotalQuery.retry();
  }, [columnTotalsQuery.retry, grandTotalQuery.retry, mainQuery.retry, rowTotalsQuery.retry]);
  return {
    matrix,
    loading: Boolean(!failed && pending),
    error: matrix.missingTotals ? '部分分组缺少合计，请缩小筛选范围。'
      : countsDiffer ? '合计和明细记录数不一致，请重新查询。' : failed?.error ?? '',
    hasPreviousResult: false,
    result: confirmed && !mismatch ? mainQuery.result : null,
    operation: mismatch ? null : leader.operation,
    status: mismatch ? 'failed' as const : !failed && pending && leader.status === 'succeeded' ? 'running' as const : leader.status,
    elapsedMs: leader.elapsedMs,
    cancel,
    retry,
  };
}
