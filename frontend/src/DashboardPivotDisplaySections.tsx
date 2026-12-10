import type { DashboardWidget } from './types';

export function DashboardPivotDisplaySections({
  selectedWidget,
  updateWidget,
}: {
  selectedWidget: DashboardWidget;
  updateWidget: (widget: DashboardWidget) => void;
}) {
  const update = (patch: Partial<DashboardWidget>) => updateWidget({ ...selectedWidget, ...patch });
  return (
    <>
      <div className="inspector-section">
        <span className="inspector-label">透视表</span>
        <div className="inspector-notice">
          <span>行、列、值、数字格式和总计由来源透视视图统一管理，仪表盘只保留标题、局部筛选和明细下钻开关。</span>
        </div>
      </div>
      <div className="inspector-section">
        <span className="inspector-label">交互</span>
        <div className="toggle-list">
          <label><input type="checkbox" checked={selectedWidget.drillDown !== false} onChange={(event) => update({ drillDown: event.target.checked })} /> 允许查看明细下钻</label>
        </div>
      </div>
    </>
  );
}
