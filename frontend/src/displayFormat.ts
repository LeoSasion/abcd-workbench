export function formatLocalTimestamp(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

export function formatAgentActionKindLabel(kind: string): string {
  return ({
    'insert-widget': '插入组件',
    'insert-recommended-widgets': '批量推荐组件',
    'copy-view': '复制视图',
    'save-calculated-field': '保存附加字段',
    'save-relationship': '保存关系',
    'create-index': '创建索引',
    'delete-dashboard': '删除看板',
  } as Record<string, string>)[kind] ?? kind;
}
