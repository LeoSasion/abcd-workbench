import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react';
import {
  IconBarChartVStroked,
  IconFile,
  IconFilter,
  IconHistogram,
  IconGridView,
  IconLineChartStroked,
  IconListView,
  IconPieChartStroked,
} from '@douyinfe/semi-icons';
import type { DashboardWidget } from './types';

export type WidgetSelectionIntent = {
  additive: boolean;
  source: 'pointer' | 'keyboard';
};

export type WidgetSelectionHandler = (widget: DashboardWidget, intent: WidgetSelectionIntent) => void;

export const DASHBOARD_WIDGET_KEYBOARD_SHORTCUTS = [
  'Enter', 'Space', 'Control+Space', 'Meta+Space',
  'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown',
  'Shift+ArrowLeft', 'Shift+ArrowRight', 'Shift+ArrowUp', 'Shift+ArrowDown',
  'Control+C', 'Meta+C', 'Control+V', 'Meta+V', 'Delete',
].join(' ');

export const WIDGET_ICON: Record<DashboardWidget['type'], ReactNode> = {
  metric: <IconHistogram />,
  bar: <IconBarChartVStroked />,
  line: <IconLineChartStroked />,
  pie: <IconPieChartStroked />,
  table: <IconListView />,
  pivot: <IconGridView />,
  slicer: <IconFilter />,
  text: <IconFile />,
  'stacked-bar': <IconBarChartVStroked />,
  scatter: <IconHistogram />,
  heatmap: <IconHistogram />,
  waterfall: <IconBarChartVStroked />,
  treemap: <IconPieChartStroked />,
  histogram: <IconHistogram />,
};

export function getWidgetCardInteractionProps(
  widget: DashboardWidget,
  editMode: boolean,
  _selected: boolean,
  onSelect: WidgetSelectionHandler,
): HTMLAttributes<HTMLElement> {
  return {
    onClick: (event) => {
      if (editMode) onSelect(widget, { additive: event.ctrlKey || event.metaKey, source: 'pointer' });
    },
  };
}

export function getWidgetSelectionControlProps(
  widget: DashboardWidget,
  selected: boolean,
  onSelect: WidgetSelectionHandler,
): Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type'> {
  return {
    'aria-label': `${selected ? '已选择' : '选择'}组件：${widget.title}`,
    'aria-pressed': selected,
    'aria-keyshortcuts': DASHBOARD_WIDGET_KEYBOARD_SHORTCUTS,
    title: selected ? '当前已选择；按 Ctrl 点击可从多选中移除' : '选择组件',
    onClick: (event) => {
      event.stopPropagation();
      onSelect(widget, { additive: event.ctrlKey || event.metaKey, source: 'pointer' });
    },
    onKeyDown: (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      event.stopPropagation();
      onSelect(widget, { additive: event.ctrlKey || event.metaKey, source: 'keyboard' });
    },
  };
}
