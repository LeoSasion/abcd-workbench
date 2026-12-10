import type { ReactNode } from 'react';
import Button from './Button';
import { IconAlertCircle, IconDeleteStroked, IconPlus, IconPlusCircleStroked, IconTickCircle } from '@douyinfe/semi-icons';
import type { DashboardWidgetConfigurationIssue } from './dashboardModel';
import { WIDGET_NAME } from './chartCapabilities';
import { getWidgetSelectionControlProps, WIDGET_ICON, type WidgetSelectionHandler } from './dashboardWidgetPresentation';
import type { DashboardWidget } from './types';
function analysisStatus(widget: DashboardWidget): string {
  const receipt = widget.analysisReceipt;
  if (!receipt) return '待验证';
  if (receipt.status === 'stale') return '口径已变更';
  if (receipt.status === 'failed') return '校验失败';
  if (receipt.reconciliation?.status === 'passed') return '已对账';
  return receipt.status === 'executed' || receipt.status === 'validated' ? '已验证' : '待验证';
}
type Mutation = {
  widget: DashboardWidget;
  editMode: boolean;
  selected: boolean;
  onSelect: WidgetSelectionHandler;
  onDuplicate: (widget: DashboardWidget) => void;
  onRemove: (widget: DashboardWidget) => void;
};
export function WidgetCardActions({ widget, editMode, selected, onSelect, onDuplicate, onRemove }: Mutation) {
  if (!editMode) return null;
  const copy = `复制：${widget.title}`;
  const remove = `删除：${widget.title}`;
  const selectionControlProps = getWidgetSelectionControlProps(widget, selected, onSelect);
  return (
    <div className="widget-actions">
      <Button
        {...selectionControlProps}
        aria-label={selectionControlProps['aria-label']}
        title={selectionControlProps.title}
        data-widget-selection-control
        className="widget-selection-control"
        icon={selected ? <IconTickCircle aria-hidden="true" /> : <IconPlusCircleStroked aria-hidden="true" />}
        size="small"
        theme={selected ? 'light' : 'borderless'}
        type={selected ? 'primary' : 'tertiary'}
      />
      <Button
        icon={<IconPlus />} size="small" theme="borderless" aria-label={copy} title={copy}
        onClick={(event) => {
          event.stopPropagation();
          onDuplicate(widget);
        }}
      />
      <Button
        icon={<IconDeleteStroked />} size="small" theme="borderless" type="danger" aria-label={remove} title={remove}
        onClick={(event) => {
          event.stopPropagation();
          onRemove(widget);
        }}
      />
    </div>
  );
}
export function getWidgetCardClassName(widget: DashboardWidget, state: { selected: boolean; editMode: boolean; missingSource?: boolean; error?: boolean }) {
  return ['widget-card', `${widget.type}-widget`, state.missingSource ? 'missing-source-widget' : '',
    state.error ? 'widget-error' : '', state.selected ? 'selected' : '', state.editMode ? 'editable' : ''].filter(Boolean).join(' ');
}
export function WidgetConfigurationIssueNotice({
  issue,
  context = 'canvas',
}: {
  issue: DashboardWidgetConfigurationIssue;
  context?: 'canvas' | 'inspector';
}) {
  return (
    <div className={`widget-configuration-issue ${context}`} role="alert">
      <div className="widget-configuration-issue-title">
        <IconAlertCircle aria-hidden="true" />
        <span>配置失效</span>
        <strong>{issue.title}</strong>
      </div>
      <p>{issue.description}</p>
      <em>{issue.guidance}</em>
    </div>
  );
}
export function WidgetCardHead({
  widget,
  subtitle,
  editMode,
  selected,
  onSelect,
  onDuplicate,
  onRemove,
}: Mutation & { subtitle: ReactNode }) {
  return (
    <div className="widget-head">
      <div>
        <span className="widget-type-chip">{WIDGET_ICON[widget.type]}{WIDGET_NAME[widget.type]}</span>
        <h3 title={widget.title}>{widget.title}</h3>
        <p title={typeof subtitle === 'string' ? subtitle : undefined}>{subtitle}</p>
        {widget.analysisDefinition && (
          <span className={`widget-analysis-badge ${widget.analysisReceipt?.status ?? 'pending'}`}>
            {analysisStatus(widget)}
            <em>{widget.analysisDefinition.metrics[0]?.unitLabel || widget.analysisDefinition.metrics[0]?.unit || '未知'}</em>
            <em>{widget.analysisDefinition.conditions.length} 条筛选</em>
          </span>
        )}
      </div>
      <WidgetCardActions widget={widget} editMode={editMode} selected={selected} onSelect={onSelect} onDuplicate={onDuplicate} onRemove={onRemove} />
    </div>
  );
}
