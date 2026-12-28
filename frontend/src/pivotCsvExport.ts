import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { ApiResponseError } from './apiErrors';
import { csvDelivery, type CsvExportRequest } from './csvDelivery';
import { downloadCsv } from './fileDownload';
import { pivotExport } from './pivotExport';
import { pivotValueBasis, PIVOT_TIME_GRAIN_OPTIONS, PIVOT_VALUE_FORMAT_OPTIONS, type PivotMatrix } from './pivotModel';
import { sameProjection } from './pivotQueryApi';
import { queryTable } from './sourceApi';
import type { DashboardDataPayload, PivotViewDefinition, TableQueryGroupField, TableQueryRequest, TableQueryResult } from './types';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

function axis(groups: TableQueryGroupField[]) {
  return groups.map(group => {
    const grain = PIVOT_TIME_GRAIN_OPTIONS.find(item => item.value === group.timeGrain);
    return group.field + (grain ? '（按' + grain.label + '）' : '');
  }).join('、') || '无';
}

export async function exportPivotCsv(
  request: CsvExportRequest, payload: DashboardDataPayload, query: TableQueryRequest, preview: TableQueryResult,
  definition: PivotViewDefinition, matrix: PivotMatrix, labels: Record<string, string>, name: string, computedAt?: string | null,
  packaged = false,
): Promise<'stale' | void> {
  const requestScope = getPayloadRequestScope(payload);
  if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
  const stale = () => {
    Toast.warning({ id: request.noticeId, content: '透视结果发生变化，未导出。正在刷新预览，请核对后重试' });
    return 'stale' as const;
  };
  if (!preview.sourceVersion || !preview.queryVersion || !preview.aggregateVersion || !preview.rangeVersion) return stale();
  const lease = request.begin(requestScope);
  try {
    // Recheck the main query from the same snapshot as the totals.
    const { tableQuery: latest, operation } = await queryTable({
      ...query, expectedSourceVersion: preview.sourceVersion, expectedQueryVersion: preview.queryVersion,
    }, { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope });
    if (!request.canPublish(lease)) return;
    if (latest.sourceVersion !== preview.sourceVersion || latest.queryVersion !== preview.queryVersion
      || latest.aggregateVersion !== preview.aggregateVersion || latest.rangeVersion !== preview.rangeVersion
      || latest.totalRows !== preview.totalRows || latest.filteredRows !== preview.filteredRows
      || !sameProjection(query, latest)) {
      request.complete(lease, operation);
      return stale();
    }
    const { headers, rows, limited } = pivotExport(definition, matrix, labels);
    let note = csvDelivery(payload, query, latest, operation, name + '_透视结果',
      '透视实交 ' + rows.length + ' 行 · ' + matrix.rows.length + ' 个行组合' + (limited ? ' · 分组可能不全' : ''), [
        '行维度  ' + axis(definition.rows) + ' · 列维度  ' + axis(definition.columns),
        '（空）表示缺失，总计为系统汇总，同名数据以原值「…」标出。展示 CSV 沿用页面精度，请勿累加舍入后的显示值。',
        '交付 ' + headers.length + ' 列' + (matrix.hasColumnDimension ? ' · ' + matrix.columns.length + ' 个列值' : ''),
        limited ? '分组达到展示上限，仅交付当前矩阵。' : '已交付当前矩阵。',
        definition.showColumnTotals ? '以下总计按全部匹配记录独立计算，与明细导出上限无关。' : '未启用列总计。',
        ...definition.values.map((value, i) => {
          const format = PIVOT_VALUE_FORMAT_OPTIONS.find(item => item.value === value.valueFormat)?.label;
          const total = definition.showColumnTotals ? ' · 完整总计 ' + (matrix.grandTotals[i] ?? '空') : '';
          return '值 ' + (i + 1) + '「' + value.label + '」 · ' + pivotValueBasis(value) + ' · 显示格式 ' + format + '，最多 ' + value.decimalPlaces + ' 位小数' + total;
        }),
      ], limited ? '分组可能不全_' : '', computedAt);
    if (packaged) {
      const { downloadPackage } = await import('./csvPackage');
      if (!request.canPublish(lease)) return;
      note = downloadPackage(note, headers, rows, pivotExport(definition, matrix, labels, true).rows, definition.rows.length);
    } else downloadCsv(note.filename, headers, rows);
    request.deliver(note);
    request.complete(lease, operation);
    const content = '已导出 ' + rows.length + ' 行透视结果' + (limited ? '，分组达到展示上限，合计沿用完整查询口径' : '');
    Toast.success({ id: request.noticeId, content });
  } catch (error) {
    if (!request.canPublish(lease)) return;
    request.fail(lease, error, '透视导出失败');
    if (error instanceof ApiResponseError && error.code === 'QUERY_VERSION_CHANGED') return stale();
    Toast.error({ id: request.noticeId, content: error instanceof Error ? error.message : '透视导出失败' });
  }
}
