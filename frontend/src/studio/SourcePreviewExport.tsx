import { IconDownload } from '@douyinfe/semi-icons';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import Button from '../Button';
import { downloadCsv } from '../fileDownload';
import { queryTable } from '../sourceApi';
import type { TableQueryRequest, TableQueryResult } from '../types';
import { useOperationRequest } from '../useOperationRequest';
import { TABLE_QUERY_EXPORT_LIMIT, matchesExportPreview } from '../useTableQueryResult';

export default function SourcePreviewExport({ request, result, name, onChanged }: {
  request: TableQueryRequest | null; result: TableQueryResult | null; name: string; onChanged: () => void;
}) {
  const task = useOperationRequest('table-query');
  const busy = task.status === 'running' || task.status === 'canceling';
  const limited = (result?.filteredRows ?? 0) > TABLE_QUERY_EXPORT_LIMIT;

  async function exportResults() {
    if (busy || !request?.columns?.length || !result?.filteredRows) return;
    const lease = task.begin();
    try {
      const { tableQuery, operation } = await queryTable(
        { ...request, offset: 0, limit: TABLE_QUERY_EXPORT_LIMIT },
        { signal: lease.controller.signal, operationKey: lease.operationKey },
      );
      if (!task.isCurrent(lease)) return;
      if (!matchesExportPreview(result, tableQuery)) {
        task.complete(lease, operation);
        Toast.warning('匹配结果发生变化，未导出。正在刷新预览，请核对后重试');
        onChanged();
        return;
      }
      downloadCsv(name + '_匹配明细', request.columns, tableQuery.rows);
      task.complete(lease, operation);
      Toast.success('已导出' + (limited ? '前 ' : ' ') + tableQuery.rows.length.toLocaleString() + ' 行');
    } catch (error) {
      if (!task.isCurrent(lease)) return;
      task.fail(lease, error, '导出失败');
      Toast.error(error instanceof Error ? error.message : '导出失败');
    }
  }
  return busy
    ? <Button disabled={task.status === 'canceling'} onClick={() => void task.cancel()}>取消导出</Button>
    : <Button icon={<IconDownload aria-hidden="true" />} disabled={!result?.filteredRows} onClick={exportResults}>
        {limited ? '导出前 ' + TABLE_QUERY_EXPORT_LIMIT.toLocaleString() + ' 行' : '导出结果'}
      </Button>;
}
