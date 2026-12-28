import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { ApiResponseError } from './apiErrors';
import { csvDelivery, type CsvExportRequest } from './csvDelivery';
import { downloadCsv } from './fileDownload';
import { queryTable } from './sourceApi';
import type { DashboardDataPayload, TableQueryRequest, TableQueryResult } from './types';
import { matchesExportPreview, TABLE_QUERY_EXPORT_LIMIT } from './useTableQueryResult';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type DetailCsvQuery = Pick<TableQueryRequest, 'tableKey' | 'filters' | 'search' | 'searchTerms' | 'searchColumns' | 'sort' | 'metricKey'> & { columns: string[] };

export function detailExportRange(count = 0, action = '导出') {
  const limited = count > TABLE_QUERY_EXPORT_LIMIT;
  const label = limited ? '仅导出前 ' + TABLE_QUERY_EXPORT_LIMIT.toLocaleString('zh-CN') + ' 行' : action;
  const total = count.toLocaleString('zh-CN');
  return { label, limited, title: limited ? `共匹配 ${total} 行，${label}` : count ? `导出全部 ${total} 行匹配明细` : action };
}

export async function exportDetailCsv(
  request: CsvExportRequest,
  payload: DashboardDataPayload,
  query: DetailCsvQuery,
  messages: { fileName: string; success: (count: number) => string; failure: string },
  preview: TableQueryResult,
  packaged = false,
): Promise<'stale' | void> {
  const requestScope = getPayloadRequestScope(payload);
  if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
  const stale = () => {
    Toast.warning({ id: request.noticeId, content: '匹配结果发生变化，未导出。正在刷新预览，请核对后重试' });
    return 'stale' as const;
  };
  if (!preview?.sourceVersion || !preview.queryVersion || !preview.rangeVersion) return stale();
  const lease = request.begin(requestScope);
  try {
    const { tableQuery, operation } = await queryTable(
      { ...query, mode: 'detail', limit: TABLE_QUERY_EXPORT_LIMIT, offset: 0, expectedQueryVersion: preview.queryVersion },
      { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope },
    );
    if (!request.canPublish(lease)) return;
    if (!matchesExportPreview(preview, tableQuery) || JSON.stringify(tableQuery.columns) !== JSON.stringify(query.columns)) {
      request.complete(lease, operation);
      return stale();
    }
    const { rows, filteredRows } = tableQuery;
    // Prefix the range before filename truncation.
    const partial = filteredRows > rows.length;
    const range = partial ? `仅前${rows.length}行_共${filteredRows}行_` : '';
    let note = csvDelivery(payload, query, tableQuery, operation, messages.fileName,
      '明细实交 ' + rows.length + ' 行' + (partial ? ' · 未交 ' + (filteredRows - rows.length) + ' 行' : ' · 全部匹配记录'), [
        partial ? '按下列顺序交付前 ' + rows.length + ' 行，未交第 ' + (rows.length + 1) + ' 至 ' + filteredRows + ' 行。' : '未交 0 行。',
        '明细字段  ' + query.columns.join('、'),
      ], range);
    if (packaged) {
      const { downloadPackage } = await import('./csvPackage');
      if (!request.canPublish(lease)) return;
      note = downloadPackage(note, query.columns, rows, rows,
        payload.config.fieldSemantics?.filter(item => item.tableKey === query.tableKey) ?? []);
    } else downloadCsv(note.filename, query.columns, rows);
    request.deliver(note);
    const content = partial ? `共匹配 ${filteredRows} 行，仅导出前 ${rows.length} 行` : messages.success(rows.length);
    Toast.success({ id: request.noticeId, content });
    request.complete(lease, operation);
  } catch (error) {
    if (!request.canPublish(lease)) return;
    request.fail(lease, error, messages.failure);
    if (error instanceof ApiResponseError && error.code === 'QUERY_VERSION_CHANGED') return stale();
    Toast.error({ id: request.noticeId, content: error instanceof Error ? error.message : messages.failure });
  }
}
