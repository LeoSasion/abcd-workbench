import { isIdentifierColumn } from './dashboardModel';
import type { CsvDelivery } from './csvDelivery';
import { csvText, downloadBlob } from './fileDownload';
import type { FieldSemanticConfig } from './types';

// Use uncompressed UTF-8 ZIP entries. Keep rows and CRCs local.
function archive(entries: [string, string][]) {
  const utf8 = new TextEncoder();
  const files: BlobPart[] = [], directory: BlobPart[] = [];
  let offset = 0, size = 0;
  const crcTable = Array.from({ length: 256 }, (_, value) => {
    for (let bit = 0; bit < 8; bit++) value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
    return value;
  });
  for (const [path, text] of entries) {
    const name = utf8.encode(path), bytes = utf8.encode(text);
    let crc = -1;
    for (const byte of bytes) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 255];
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, 0x800, true);
    local.setUint16(12, 33, true); // 1980-01-01
    local.setUint32(14, ~crc, true);
    local.setUint32(18, bytes.length, true);
    local.setUint32(22, bytes.length, true);
    local.setUint16(26, name.length, true);
    const header = new DataView(new ArrayBuffer(46));
    header.setUint32(0, 0x02014b50, true);
    header.setUint16(4, 20, true);
    new Uint8Array(header.buffer, 6, 26).set(new Uint8Array(local.buffer, 4));
    header.setUint32(42, offset, true);
    files.push(local.buffer, name, bytes);
    directory.push(header.buffer, name);
    offset += 30 + name.length + bytes.length;
    size += 46 + name.length;
  }
  if (offset + size >= 0xffffffff) throw new Error('交接包过大，请缩小范围后重试。');
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, size, true);
  end.setUint32(16, offset, true);
  return new Blob([...files, ...directory, end.buffer], { type: 'application/zip' });
}

type Rows = Array<Record<string, unknown>>;

// Validate grouping before removing commas. Never round a decimal through Number.
function decimal(value: unknown) {
  if (typeof value !== 'string' && typeof value !== 'number') return;
  const text = String(value).trim();
  if (!/^[+-]?(?:(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)) return;
  return text.replace(/^\+|,/g, '').replace(/^(-?)\./, (_, sign) => sign + '0.').replace(/\.(?=[eE]|$)/, '');
}

export function downloadPackage(note: CsvDelivery, columns: string[], display: Rows, exact: Rows,
  schema: number | FieldSemanticConfig[]) {
  const uncertain = new Set<string>();
  const numeric = new Set(columns.filter((field, i) => {
    if (typeof schema === 'number') return i >= schema;
    const semantic = schema.find(item => item.field === field);
    if (isIdentifierColumn(field) || (semantic && semantic.role !== 'measure') || semantic?.usage?.aggregatable === false) return false;
    let found = false;
    for (const row of exact) {
      const value = row[field];
      if (value == null || value === '') continue;
      if (!semantic && typeof value !== 'number') return false;
      if (decimal(value) == null || (semantic?.source === 'auto' && (field.endsWith('码') || /^\d{16,}$/.test(String(value).trim())))) {
        uncertain.add(field);
        return false;
      }
      found = true;
    }
    return found;
  }));
  const exactName = note.filename + (typeof schema === 'number' ? '_透视复算.csv' : '_明细复算.csv');
  const text = [note.text, '', exactName + ' 与展示 CSV 的行列顺序一致。请按 UTF-8 导入，按列号指定类型。',
    '复算表十进制列保留查询精度，去除正号和千分位。空单元格不表示零。编号和未确认的列按文本保留。',
    '透视汇总可能与逐行十进制复算有浮点尾差，请按业务精度核对。',
    '包内两表的文本和表头遇公式前缀或开头单引号时加一个单引号。按文本读取后，如首字符为单引号，仅去掉一个。还原值勿作公式执行。',
    ...columns.map((field, i) => (i + 1) + '  ' + (numeric.has(field) ? '十进制' : '文本') + '  ' + JSON.stringify(field)
      + (uncertain.has(field) ? '（数值格式或编号待核，请勿直接累加）' : '')),
  ].join('\r\n');
  downloadBlob(archive([
    [note.filename + '.csv', csvText(columns, display, new Set())],
    [note.filename + '.txt', '\ufeff' + text],
    [exactName, csvText(columns, exact, numeric, decimal)],
  ]), note.filename, 'zip');
  const summary = note.summary + (uncertain.size ? ' · ' + uncertain.size + ' 列类型待核，已按文本保留，见说明' : '');
  return { ...note, text, summary };
}
