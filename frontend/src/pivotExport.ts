import { createPivotValueFormatter, type PivotMatrix } from './pivotModel';
import type { PivotViewDefinition } from './types';

// Use the independently queried totals. Adding displayed cells would be
// incorrect for averages, distinct counts and partially displayed matrices.
export function pivotExport(definition: PivotViewDefinition, matrix: PivotMatrix, labels: Record<string, string>, exact = false) {
  const { values } = definition;
  const rowHeaders = definition.rows.map(group => labels[group.field] ?? group.field);
  const valueHeaders = matrix.columns.flatMap(column => values.map(value => (
    matrix.hasColumnDimension ? column.label + ' · ' + value.label : value.label
  )));
  const withRowTotals = matrix.hasColumnDimension && definition.showRowTotals;
  const totalHeaders = withRowTotals ? values.map(value => '总计 · ' + value.label) : [];
  const used = new Set<string>();
  const headers = [...rowHeaders, ...valueHeaders, ...totalHeaders].map(label => {
    let header = label;
    for (let n = 2; used.has(header); n++) header = label + ' (' + n + ')';
    used.add(header);
    return header;
  });
  const formatters = values.map(createPivotValueFormatter);
  function formatted(cells?: Array<number | null>) {
    return formatters.map((format, i) => exact ? String(cells?.[i] ?? '') : format(cells?.[i] ?? null));
  }
  function record(cells: string[]) {
    return Object.fromEntries(headers.map((header, i) => [header, cells[i] ?? '']));
  }
  const rows = matrix.rows.map(row => record([
    ...row.labels, ...matrix.columns.flatMap(col => formatted(row.cells[col.key])),
    ...(withRowTotals ? formatted(row.totals) : []),
  ]));
  if (definition.showColumnTotals) {
    rows.push(record([
      ...rowHeaders.map((_, i) => i === 0 ? '总计' : ''),
      ...matrix.columns.flatMap(col => formatted(matrix.hasColumnDimension ? matrix.columnTotals[col.key] : matrix.grandTotals)),
      ...(withRowTotals ? formatted(matrix.grandTotals) : []),
    ]));
  }
  return { headers, rows, limited: matrix.truncatedRows || matrix.truncatedColumns || matrix.queryLimitReached };
}
