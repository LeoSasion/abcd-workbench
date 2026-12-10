const CONNECTOR_TYPE_LABELS: Record<string, string> = { erp: 'ERP', api: 'API', file: '文件目录', database: '数据库' };

export const CONNECTOR_STATUS_OPTIONS = [
  { label: '草稿', value: 'draft' },
  { label: '启用', value: 'active' },
  { label: '暂停', value: 'paused' },
];

export function connectorTypeLabel(value: string): string {
  return CONNECTOR_TYPE_LABELS[value] ?? (value || '连接器');
}

export function connectorStatusLabel(value: string): string {
  return CONNECTOR_STATUS_OPTIONS.find((option) => option.value === value)?.label ?? (value || '草稿');
}
