import { useCallback, useMemo } from 'react';
import { buildPivotMatrix, buildPivotQueryBundle } from './pivotModel';
import { useTableQueryResult } from './useTableQueryResult';
import type { DashboardDataPayload, DashboardFilterRule, PivotViewDefinition } from './types';

export function usePivotTableData(
  payload: DashboardDataPayload,
  tableKey: string,
  definition: PivotViewDefinition,
  filters: DashboardFilterRule[],
  search = '',
) {
  const requests = useMemo(
    () => buildPivotQueryBundle(tableKey, definition, filters, search),
    [definition, filters, search, tableKey],
  );
  const mainQuery = useTableQueryResult(payload, requests.main);
  const rowTotalsQuery = useTableQueryResult(payload, requests.rowTotals);
  const columnTotalsQuery = useTableQueryResult(payload, requests.columnTotals);
  const grandTotalQuery = useTableQueryResult(payload, requests.grandTotal);
  const matrix = useMemo(() => buildPivotMatrix(
    definition,
    mainQuery.result,
    rowTotalsQuery.result,
    columnTotalsQuery.result,
    grandTotalQuery.result,
  ), [
    columnTotalsQuery.result,
    definition,
    grandTotalQuery.result,
    mainQuery.result,
    rowTotalsQuery.result,
  ]);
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
  const errors = [mainQuery.error, rowTotalsQuery.error, columnTotalsQuery.error, grandTotalQuery.error]
    .filter((item, index, items) => item && items.indexOf(item) === index);
  return {
    matrix,
    loading: mainQuery.loading || rowTotalsQuery.loading || columnTotalsQuery.loading || grandTotalQuery.loading,
    error: errors.join('；'),
    hasPreviousResult: mainQuery.hasPreviousResult,
    result: mainQuery.result,
    operation: mainQuery.operation,
    status: mainQuery.status,
    elapsedMs: mainQuery.elapsedMs,
    cancel,
    retry,
  };
}
