const SPREADSHEET_FORMULA_PREFIX = /^[\u0000-\u0020]*[=+\-@]/;

function escapeCsvValue(value: unknown): string {
  const rawText = value === null || value === undefined ? '' : String(value);
  const text = typeof value === 'string' && SPREADSHEET_FORMULA_PREFIX.test(rawText) ? `'${rawText}` : rawText;
  if (!/[",\r\n]/.test(text)) return text;
  return `"${text.replace(/"/g, '""')}"`;
}

export function safeFileName(value: string): string {
  return value.replace(/[\\/:*?"<>|\u0000-\u001f\u202a-\u202e\u2066-\u2069]/g, '_').replace(/\s+/g, '_').slice(0, 80) || 'dashboard_export';
}

export function downloadBlob(blob: Blob, filename: string, extension: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${safeFileName(filename)}.${extension}`;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    URL.revokeObjectURL(url);
  }
}

// Only an entire, unformatted decimal token can bypass the formula-text guard.
// Do not coerce decimal strings through Number or strip leading zeros from IDs.
function decimalToken(value: unknown) {
  return /^(?:-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)$/.test(String(value));
}

export function csvText(columns: string[], rows: Array<Record<string, unknown>>, numeric?: Set<string>,
  normalize: (value: unknown) => unknown = value => value) {
  // A package also quotes the escape itself, so '@店 and @店 can be distinguished.
  const text = (value: unknown) => escapeCsvValue(numeric && typeof value === 'string' && value.startsWith("'")
    ? "'" + value : value);
  return '\ufeff' + [
    columns.map(text).join(','),
    ...rows.map(row => columns.map(column => {
      const raw = row[column];
      if (numeric?.has(column)) {
        const value = normalize(raw);
        if (decimalToken(value)) return String(value);
      }
      return text(raw);
    }).join(',')),
  ].join('\n');
}

export function downloadCsv(filename: string, columns: string[], rows: Array<Record<string, unknown>>) {
  const blob = new Blob([csvText(columns, rows)], { type: 'text/csv;charset=utf-8' });
  downloadBlob(blob, filename, 'csv');
}

export function downloadJson(filename: string, text: string) {
  const blob = new Blob([text], { type: 'application/json;charset=utf-8' });
  downloadBlob(blob, filename, 'json');
}

export function downloadText(filename: string, text: string) {
  downloadBlob(new Blob(['\ufeff', text], { type: 'text/plain;charset=utf-8' }), filename, 'txt');
}
