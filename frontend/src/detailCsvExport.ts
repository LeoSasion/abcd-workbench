import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { downloadCsv } from './fileDownload';
import { queryTable } from './sourceApi';
import type { DashboardDataPayload, TableQueryRequest } from './types';
import type { useOperationRequest } from './useOperationRequest';
import { TABLE_QUERY_EXPORT_LIMIT } from './useTableQueryResult';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type ExportRequest = Pick<ReturnType<typeof useOperationRequest>, 'begin' | 'complete' | 'fail' | 'canPublish'>;
type DetailCsvQuery = Pick<TableQueryRequest, 'tableKey' | 'filters' | 'search' | 'sort'> & { columns: string[] };

export async function exportDetailCsv(
  request: ExportRequest,
  payload: DashboardDataPayload,
  query: DetailCsvQuery,
  messages: { fileName: string; success: (count: number) => string; failure: string; truncated?: string },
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
