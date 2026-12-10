import type { ImportConflictRule, ImportMode } from './types';

export const IMPORT_MODE_OPTIONS: Array<{
  label: string;
  value: Exclude<ImportMode, 'created'>;
  description: string;
}> = [
  { label: '新建表', value: 'create', description: '用上传文件字段创建一张新的数据源表。' },
  { label: '覆盖合并', value: 'merge', description: '按唯一键识别重复，再按冲突规则写入。' },
  { label: '直接追加', value: 'append', description: '不判断重复，所有上传行都追加到目标表。' },
  { label: '替换整表', value: 'replace', description: '先清空目标表，再写入本次上传文件。' },
];

export const IMPORT_CONFLICT_OPTIONS: Array<{
  label: string;
  value: ImportConflictRule;
  description: string;
}> = [
  { label: '覆盖已有行', value: 'overwrite', description: '重复唯一键时，用新文件记录替换旧记录。' },
  { label: '保留已有行', value: 'keepExisting', description: '重复唯一键时跳过新文件记录，只导入新增。' },
  { label: '仅补齐空值', value: 'fillEmpty', description: '旧记录为空的字段才会被新文件补齐。' },
  { label: '发现重复即终止', value: 'abort', description: '检测到重复唯一键就取消本次导入。' },
];

export const IMPORT_ACTION_LABELS: Record<string, string> = {
  auto: '自动导入',
  create: '新建表',
  created: '新建表',
  merge: '覆盖合并',
  append: '直接追加',
  replace: '替换整表',
};

export const IMPORT_STATUS_META: Record<string, {
  label: string;
  color: 'green' | 'red' | 'blue' | 'grey';
}> = {
  success: { label: '成功', color: 'green' },
  succeeded: { label: '成功', color: 'green' },
  failed: { label: '失败', color: 'red' },
  running: { label: '进行中', color: 'blue' },
  staging: { label: '准备文件', color: 'blue' },
  planning: { label: '正在预演', color: 'blue' },
  committing: { label: '正在写入', color: 'blue' },
  'preview-ready': { label: '预演就绪', color: 'blue' },
  'preview-stale': { label: '预演失效', color: 'red' },
  canceled: { label: '已取消', color: 'grey' },
};

export const IMPORT_SOURCE_LABELS: Record<string, string> = {
  web: '网页',
  cli: 'CLI',
};
