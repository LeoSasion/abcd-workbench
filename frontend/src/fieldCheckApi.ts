import { postJson } from './apiClient';
import type { CheckName, FieldCheckResult } from './fieldChecks';
import type { FieldProfileConfig, OperationReceipt, RequestOptions } from './types';

type CheckResponse = Omit<FieldCheckResult, 'scope' | 'purpose'> & { tableKey: string; operation: OperationReceipt };

export async function checkSourceField(tableKey: string, field: string, checks: CheckName[], options: RequestOptions) {
  if (!field || !checks.length) throw new Error('请先选择字段和检查项');
  const data = await postJson<CheckResponse>(
    '/api/field-checks', { tableKey, field, checks, scope: 'table' }, options,
  );
  if (data.tableKey !== tableKey || data.field !== field || data.checks?.length !== checks.length
    || !checks.every(key => data.checks.includes(key)) || !Number.isSafeInteger(data.stats?.rows)) {
    throw new Error('检查结果和所选范围不一致，请重新核对');
  }
  return data;
}

export async function readFieldHistory(tableKey: string, field: string, rowCount: number, options: RequestOptions) {
  const { profile } = await postJson<{ profile: FieldProfileConfig | null }>(
    '/api/field-profiles/history', { tableKey, field, rowCount }, options,
  );
  if (!profile || profile.tableKey !== tableKey || profile.field !== field || profile.rowCount !== rowCount) throw new Error('这条历史已失效，请刷新数据源');
  return profile;
}
