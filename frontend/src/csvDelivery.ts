import { dashboardTableName, parseFilterValues, parseRangeValues } from './dashboardModel';
import { safeFileName } from './fileDownload';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import type { DashboardDataPayload, OperationReceipt, TableQueryRequest, TableQueryResult } from './types';

export type CsvDelivery = { operationKey: string; filename: string; summary: string; text: string };
export type CsvExportRequest = Pick<ReturnType<typeof import('./useOperationRequest').useOperationRequest>,
  'begin' | 'complete' | 'fail' | 'canPublish'> & { deliver: (delivery: CsvDelivery) => void; noticeId: string };

function inline(value: string) {
  return value.replace(/[\u0000-\u001f\u2028-\u202e\u2066-\u2069]/g, ' ');
}

export function csvDelivery(
  payload: DashboardDataPayload, query: TableQueryRequest, result: TableQueryResult, operation: OperationReceipt,
  name: string, summary: string, details: string[], prefix = '', computedAt?: string | null,
): CsvDelivery {
  const time = operation.finishedAt || new Date().toISOString();
  const { operationKey } = operation;
  const short = result.rangeVersion!.slice(0, 10);
  const tag = [time.slice(0, 10), '版' + result.sourceVersion!.slice(0, 8), '范围' + short, operationKey.slice(-10)];
  const filename = safeFileName(prefix + tag.join('_') + '_' + inline(name));
  const filters = result.filters.map(rule => {
    const operator = FILTER_OPERATOR_OPTIONS.find(option => option.value === rule.operator)?.label ?? rule.operator;
    let value = typeof rule.value === 'string' ? rule.value : JSON.stringify(rule.value ?? '');
    if (rule.operator === 'between') {
      const [start, end] = parseRangeValues(value);
      value = (start || '最小') + ' 至 ' + (end || '最大');
    } else if (rule.operator === 'in') value = parseFilterValues(value).map(item => '「' + item + '」').join('、');
    else if (rule.operator === 'empty' || rule.operator === 'notEmpty') value = '';
    return '  ' + [rule.field, operator, value].join(' ').trim();
  });
  const terms = [...new Set([...(result.searchTerms ?? []), result.search ?? ''].map(term => term.trim()).filter(Boolean))];
  const sort = result.sort.map(item => (result.mode === 'aggregate' ? '首个汇总值' : item.field) + (item.direction === 'desc' ? ' 降序' : ' 升序'));
  const lines = [
    'ABCD 数据交接说明 · ' + name, '对应文件  ' + filename + '.csv',
    '数据源  ' + dashboardTableName(payload, result.tableKey) + '（' + result.tableKey + '）',
    '计算时间  ' + (computedAt || time), '导出前核对时间  ' + time + '（未标时区时为服务器本地时间）',
    '源表 ' + result.totalRows + ' 行 · 匹配 ' + result.filteredRows + ' 行', summary, ...details,
    '', '筛选及期间（同时满足）' + (filters.length ? '' : '  无筛选条件'), ...filters,
    '搜索  ' + (terms.length ? JSON.stringify(terms) + ' · 搜索字段 ' + (query.searchColumns?.join('、') || '全部可搜索字段') : '无'),
    ...(query.metricKey ? ['指标  ' + (result.metricName || query.metricKey)] : []),
    '排序  ' + (sort.join('、') || '默认顺序'), '',
    '来源版本  ' + result.sourceVersion, '范围版本  ' + result.rangeVersion, '查询版本  ' + result.queryVersion,
    '配套文件的来源版本、范围版本与匹配行数均应一致。若有不同，请重新核对，勿合并使用。透视与明细的查询版本可不同。',
    '明细如有未交行，仅凭 CSV 内的行不能核对完整总计。',
  ];
  return { operationKey, filename, summary: summary + ' · 范围 ' + short, text: lines.map(inline).join('\r\n') };
}
