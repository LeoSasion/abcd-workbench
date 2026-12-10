import Select from '@douyinfe/semi-ui/lib/es/select';
import { formatCompactNumber } from './dashboardModel';
import { getTableQueryPageCount } from './useTableQueryResult';

const PREVIEW_PAGE_SIZE_OPTIONS = [50, 100, 160, 300];

function getPageRange(pageIndex: number, pageSize: number, filteredRows: number) {
  if (filteredRows <= 0) return { start: 0, end: 0, totalPages: 1 };
  const totalPages = getTableQueryPageCount(filteredRows, pageSize);
  const safePageIndex = Math.min(Math.max(0, pageIndex), totalPages - 1);
  return {
    start: safePageIndex * pageSize + 1,
    end: Math.min(filteredRows, (safePageIndex + 1) * pageSize),
    totalPages,
  };
}

export function TablePaginationControls({
  pageIndex,
  pageSize,
  filteredRows,
  onPageIndexChange,
  onPageSizeChange,
}: {
  pageIndex: number;
  pageSize: number;
  filteredRows: number;
  onPageIndexChange: (pageIndex: number) => void;
  onPageSizeChange: (pageSize: number) => void;
}) {
  const { start, end, totalPages } = getPageRange(pageIndex, pageSize, filteredRows);
  const currentPage = Math.min(pageIndex + 1, totalPages);
  return (
    <div className="table-pagination">
      <span>{formatCompactNumber(start)}-{formatCompactNumber(end)} / {formatCompactNumber(filteredRows)}</span>
      <Select
        className="table-page-size-control"
        size="small"
        value={pageSize}
        optionList={PREVIEW_PAGE_SIZE_OPTIONS.map((value) => ({ label: `${value} 行/页`, value }))}
        onChange={(value) => onPageSizeChange(Number(value))}
      />
      <button type="button" className="table-action-button" disabled={pageIndex <= 0} onClick={() => onPageIndexChange(0)}>首页</button>
      <button type="button" className="table-action-button" disabled={pageIndex <= 0} onClick={() => onPageIndexChange(Math.max(0, pageIndex - 1))}>上一页</button>
      <em>{currentPage} / {totalPages}</em>
      <button type="button" className="table-action-button primary" disabled={pageIndex >= totalPages - 1} onClick={() => onPageIndexChange(Math.min(totalPages - 1, pageIndex + 1))}>下一页</button>
    </div>
  );
}
