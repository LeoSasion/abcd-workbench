import { getFieldLabel, getFieldWidth, getTablePixelWidth } from './tableFieldModel';
import type { TableFieldConfig } from './types';

export function WidgetMiniTable({
  columns,
  rows,
  fieldConfigs,
  caption,
}: {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  caption?: string;
  fieldConfigs?: Map<string, TableFieldConfig>;
}) {
  return (
    <div className="mini-table-wrap">
      <table
        className={fieldConfigs ? 'mini-table configured-mini-table' : 'mini-table'}
        style={fieldConfigs ? { minWidth: getTablePixelWidth(fieldConfigs, columns) } : undefined}
      >
        {caption && <caption>{caption}</caption>}
        {fieldConfigs && (
          <colgroup>
            {columns.map((column) => <col key={column} style={{ width: getFieldWidth(fieldConfigs, column) }} />)}
          </colgroup>
        )}
        <thead>
          <tr>{columns.map((column) => <th key={column}>{fieldConfigs ? getFieldLabel(fieldConfigs, column) : column}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {columns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
