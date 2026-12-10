import type { ComponentProps } from 'react';
import { IconSaveStroked } from '@douyinfe/semi-icons';
import Button from './Button';

import { DashboardWidgetDisplaySections } from './DashboardWidgetDisplaySections';
import { DashboardPivotDisplaySections } from './DashboardPivotDisplaySections';

export function DashboardWidgetAdvancedSettings({ dashboardDirty, saveDashboard, payload, ...displayProps }: ComponentProps<typeof DashboardWidgetDisplaySections> & {
  dashboardDirty: boolean;
  saveDashboard: () => void;
}) {
  return (
    <details className="inspector-advanced-settings">
      <summary>
        <span>高级显示与交互</span>
        <small>图表类型、排序、格式、样式与联动</small>
      </summary>
      {displayProps.selectedWidget.type === 'pivot'
        ? <DashboardPivotDisplaySections {...displayProps} />
        : <DashboardWidgetDisplaySections payload={payload} {...displayProps} /> }
      <div className="inspector-section">
        <span className="inspector-label">操作</span>
        <div className="inspector-notice"><span>属性修改会立即应用到当前草稿；保存后才会生效。</span></div>
        <Button block icon={<IconSaveStroked />} theme="solid" disabled={!dashboardDirty} onClick={saveDashboard}>
          {dashboardDirty ? '保存改动' : '已保存'}
        </Button>
      </div>
    </details>
  );
}
