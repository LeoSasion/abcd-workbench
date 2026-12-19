import type { DashboardLayoutAlignment } from './dashboardLayout';

const ALIGNMENT_ACTIONS: Array<{ value: DashboardLayoutAlignment; label: string }> = [
  { value: 'left', label: '左对齐' },
  { value: 'right', label: '右对齐' },
  { value: 'top', label: '上对齐' },
  { value: 'bottom', label: '下对齐' },
  { value: 'equal-width', label: '等宽' },
  { value: 'equal-height', label: '等高' },
];

export function DashboardLayoutSelectionToolbar({
  selectedCount,
  primaryTitle, navigator,
  onAlign,
  onSelectAll,
  onClearMultiSelection,
  onAutoSize,
  onAutoArrange,
}: {
  selectedCount: number;
  primaryTitle?: string;
  navigator?: React.ReactNode;
  onAlign: (alignment: DashboardLayoutAlignment) => void;
  onSelectAll: () => void;
  onClearMultiSelection: () => void;
  onAutoSize: () => void;
  onAutoArrange: () => void;
}) {
  return (
    <section className="dashboard-layout-selection-toolbar" aria-label="组件布局工具">
      <div className="dashboard-layout-selection-summary">
        <strong>
          {selectedCount > 1
            ? `已选 ${selectedCount} 个组件`
            : primaryTitle ? `已选“${primaryTitle}”` : '画布布局'}
        </strong>
        <span>
          {selectedCount > 1
            ? '可批量对齐，也可继续用鼠标拖动。'
            : '拖动组件可移动；拖动右下角可调整大小。'}
        </span>
      </div>
      {selectedCount > 1 && (
        <div className="dashboard-layout-alignment-actions" aria-label="批量对齐">
          <span className="dashboard-layout-alignment-label">批量对齐</span>
          {ALIGNMENT_ACTIONS.map((action) => (
            <button key={action.value} type="button" onClick={() => onAlign(action.value)}>{action.label}</button>
          ))}
        </div>
      )}
      <div className="dashboard-layout-selection-global-actions">
        {navigator}
        <button type="button" onClick={onSelectAll}>全选组件</button>
        {selectedCount > 1 && <button type="button" onClick={onClearMultiSelection}>取消多选</button>}
        <button
          type="button"
          title="按组件内容和类型恢复推荐尺寸，减少标题或图表被边框遮挡"
          onClick={onAutoSize}
        >
          自动尺寸
        </button>
        <button
          type="button"
          title="保持当前尺寸，从左到右紧凑排列，尽量减少组件之间的空隙"
          onClick={onAutoArrange}
        >
          自动排版
        </button>
      </div>
      <p className="bi-visually-hidden">键盘用户可用方向键移动组件，用 Shift 加方向键调整大小。</p>
    </section>
  );
}
