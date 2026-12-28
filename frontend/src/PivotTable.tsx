import { useMemo } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import { createPivotValueFormatter, getPivotValueLabel, pivotValueBasis } from './pivotModel';
import type { PivotMatrix, PivotMatrixColumn, PivotMatrixRow } from './pivotModel';
import type { PivotViewDefinition } from './types';

type PivotTableProps = {
  definition: PivotViewDefinition;
  matrix: PivotMatrix;
  loading: boolean;
  compact?: boolean;
  dimensionLabels?: Record<string, string>;
  onTotalClick?: (row?: PivotMatrixRow, column?: PivotMatrixColumn) => void;
  onCellClick?: (row: PivotMatrixRow, column: PivotMatrixColumn, valueIndex: number) => void;
};

export function PivotTable({ definition, matrix, loading, compact = false, dimensionLabels = {}, onCellClick, onTotalClick }: PivotTableProps) {
  const formatters = useMemo(() => definition.values.map(createPivotValueFormatter), [definition.values]);
  function total(number: number | null, index: number, row?: PivotMatrixRow, column?: PivotMatrixColumn) {
    const formatted = formatters[index](number);
    return onTotalClick && number !== null ? <button type="button" className="su-total" aria-label={'查看总计 ' + formatted + ' 的构成明细'}
      onClick={() => onTotalClick(row, column)}>{formatted}</button> : formatted;
  }
  const showRowTotals = matrix.hasColumnDimension && definition.showRowTotals;
  const showColumnTotals = definition.showColumnTotals;
  if (loading && !matrix.rows.length) {
    return <div className="pivot-table-state" aria-busy="true" />;
  }
  if (!matrix.rows.length) {
    return (
      <div className="pivot-table-state">
        <Empty title="暂无透视结果" description="调整行、列、值或筛选条件后重试。" />
      </div>
    );
  }
  return (
    <div className={`pivot-table-shell${compact ? ' compact' : ''}`}>
      {definition.values.map((value, index) => value.labelMode === 'auto' && value.label === getPivotValueLabel(value.aggregation, value.field) ? null : (
        <div className="pivot-value-basis" key={value.id}>值 {index + 1}「{value.label}」 · {pivotValueBasis(value)}</div>
      ))}
      <div className="pivot-table-scroll">
        <table className="pivot-table">
          <thead>
            <tr>
              {definition.rows.map((group) => (
                <th key={group.field} className="pivot-row-header" rowSpan={matrix.hasColumnDimension ? 2 : 1}>{dimensionLabels[group.field] ?? group.field}</th>
              ))}
              {matrix.hasColumnDimension ? matrix.columns.map((column) => (
                <th key={column.key} className="pivot-column-header" colSpan={definition.values.length}>{column.label}</th>
              )) : definition.values.map((value) => (
                <th key={value.id} className="pivot-value-header">{value.label}</th>
              ))}
              {showRowTotals && (
                <th className="pivot-total-header" colSpan={definition.values.length}>总计</th>
              )}
            </tr>
            {matrix.hasColumnDimension && (
              <tr>
                {matrix.columns.flatMap((column) => definition.values.map((value) => (
                  <th key={`${column.key}-${value.id}`} className="pivot-value-header">{value.label}</th>
                )))}
                {showRowTotals && definition.values.map((value) => (
                  <th key={`total-${value.id}`} className="pivot-total-header">{value.label}</th>
                ))}
              </tr>
            )}
          </thead>
          <tbody>
            {matrix.rows.map((row) => (
              <tr key={row.key}>
                {row.labels.map((label, index) => (
                  <th key={`${row.key}-${definition.rows[index]?.field}`} className="pivot-row-label">{label}</th>
                ))}
                {matrix.columns.flatMap((column) => definition.values.map((value, valueIndex) => {
                  const number = row.cells[column.key]?.[valueIndex] ?? null;
                  const formatted = formatters[valueIndex](number);
                  const drillable = onCellClick && number !== null;
                  return (
                    <td key={`${row.key}-${column.key}-${value.id}`} className={`pivot-number-cell${drillable ? ' pivot-drill-cell' : ''}`}>
                      {drillable ? <button type="button" onClick={() => onCellClick(row, column, valueIndex)} title="查看构成明细" aria-label={`查看 ${formatted} 的构成明细`}>{formatted}</button> : formatted}
                    </td>
                  );
                }))}
                {showRowTotals && definition.values.map((value, valueIndex) => (
                  <td key={`${row.key}-total-${value.id}`} className="pivot-number-cell pivot-total-cell">
                    {total(row.totals[valueIndex] ?? null, valueIndex, row)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
          {showColumnTotals && (
            <tfoot>
              <tr>
                <th className="pivot-grand-label" colSpan={Math.max(definition.rows.length, 1)}>总计</th>
                {matrix.columns.flatMap((column) => definition.values.map((value, valueIndex) => (
                  <td key={`column-total-${column.key}-${value.id}`} className="pivot-number-cell pivot-total-cell">
                    {total(matrix.hasColumnDimension ? matrix.columnTotals[column.key]?.[valueIndex] ?? null
                      : matrix.grandTotals[valueIndex] ?? null, valueIndex, undefined, matrix.hasColumnDimension ? column : undefined)}
                  </td>
                )))}
                {showRowTotals && definition.values.map((value, valueIndex) => (
                  <td key={`grand-total-${value.id}`} className="pivot-number-cell pivot-grand-total-cell">
                    {total(matrix.grandTotals[valueIndex] ?? null, valueIndex)}
                  </td>
                ))}
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      {(matrix.truncatedRows || matrix.truncatedColumns || matrix.queryLimitReached) && (
        <div className="pivot-table-limit-note" role="status">
          当前只展示前 {matrix.rows.length} 个行组合和 {matrix.columns.length} 个列值；可增加筛选条件缩小范围。
        </div>
      )}
    </div>
  );
}
