import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { downloadCsv } from './fileDownload';
import { queryTable } from './sourceApi';
import type { DashboardDataPayload, TableQueryRequest, TableQueryResult } from './types';
import type { useOperationRequest } from './useOperationRequest';
import { matchesExportPreview, TABLE_QUERY_EXPORT_LIMIT } from './useTableQueryResult';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type ExportRequest = Pick<ReturnType<typeof useOperationRequest>, 'begin' | 'complete' | 'fail' | 'canPublish'>;
type DetailCsvQuery = Pick<TableQueryRequest, 'tableKey' | 'filters' | 'search' | 'searchTerms' | 'searchColumns' | 'sort' | 'metricKey'> & { columns: string[] };

export async function exportDetailCsv(
  request: ExportRequest,
  payload: DashboardDataPayload,
  query: DetailCsvQuery,
  messages: { fileName: string; success: (count: number) => string; failure: string; truncated?: string },
  preview?: TableQueryResult,
) {
  const requestScope = getPayloadRequestScope(payload);
  if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
  const lease = request.begin(requestScope);
  try {
    const { tableQuery, operation } = await queryTable(
      { ...query, mode: 'detail', limit: TABLE_QUERY_EXPORT_LIMIT, offset: 0 },
      { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope },
    );
    if (!request.canPublish(lease)) return;
    if (preview && !matchesExportPreview(preview, tableQuery)) {
      request.complete(lease, operation);
      Toast.warning('匹配结果发生变化，未导出。正在刷新预览，请核对后重试');
      return 'stale' as const;
    }
    const { rows, filteredRows } = tableQuery;
    downloadCsv(`${messages.fileName}_${new Date().toISOString().slice(0, 10)}`, query.columns, rows);
    const truncated = filteredRows > rows.length
      ? messages.truncated ?? `，结果超过 ${TABLE_QUERY_EXPORT_LIMIT} 行，已导出前 ${TABLE_QUERY_EXPORT_LIMIT} 行`
      : '';
    Toast.success(messages.success(rows.length) + truncated);
    request.complete(lease, operation);
  } catch (error) {
    if (!request.canPublish(lease)) return;
    request.fail(lease, error, messages.failure);
    Toast.error(error instanceof Error ? error.message : messages.failure);
  }
}
