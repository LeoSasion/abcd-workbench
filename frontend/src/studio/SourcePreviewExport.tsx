import { IconDownload } from '@douyinfe/semi-icons';
import Button from '../Button';
import { detailExportRange, exportDetailCsv } from '../detailCsvExport';
import type { DashboardDataPayload, TableQueryRequest, TableQueryResult } from '../types';
import { useOperationRequest } from '../useOperationRequest';
import { useCsvDelivery } from '../CsvHandoff';

export default function SourcePreviewExport({ payload, request, result, name, onChanged }: {
  payload: DashboardDataPayload;
  request: TableQueryRequest | null; result: TableQueryResult | null; name: string; onChanged: () => void;
}) {
  const task = useCsvDelivery(useOperationRequest('table-query'));
  const busy = task.active;
  const range = detailExportRange(result?.filteredRows, '导出结果');

  async function exportResults() {
    if (busy || !request?.columns?.length || !result?.filteredRows) return;
    const outcome = await exportDetailCsv(task, payload, { ...request, columns: request.columns }, {
      fileName: name + '_匹配明细', success: count => '已导出 ' + count + ' 行', failure: '导出失败',
    }, result);
    if (outcome === 'stale') onChanged();
  }
  return busy
    ? <Button disabled={task.status === 'canceling'} onClick={() => void task.cancel()}>取消导出</Button>
    : <>{task.delivery}<Button icon={<IconDownload aria-hidden="true" />} title={range.title} disabled={!result?.filteredRows} onClick={exportResults}>
        {range.label}
      </Button></>;
}
