import { useEffect, useRef, type Dispatch, type SetStateAction } from 'react';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import type { Layout } from 'react-grid-layout';

import { appendCopiedDashboardWidgetLayout } from './dashboardLayout';
import { getDefaultLayoutForType } from './dashboardModel';
import type { DashboardWidget } from './types';

function getShortcutContext(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return null;
  const selectionControl = target.closest('[data-widget-selection-control]');
  if (target.isContentEditable || (!selectionControl && target.closest(
    'input, textarea, select, button, a, summary, [role="button"], [role="link"], [contenteditable="true"], .semi-modal, .semi-sidesheet',
  ))) return null;
  if (!target.closest('.canvas-frame')) return null;
  const widgetCard = target.closest<HTMLElement>('.widget-card');
  return { focusedWidgetId: widgetCard?.closest<HTMLElement>('[data-widget-id]')?.dataset.widgetId ?? '' };
}

function cloneWidget(widget: DashboardWidget): DashboardWidget {
  return {
    ...widget,
    filters: widget.filters?.map((filter) => ({ ...filter })),
  };
}

export function useDashboardWidgetShortcuts({
  editMode,
  widgets,
  selectedWidgetId,
  setSelectedWidgetId,
  updateWidgets,
  setLayout,
  removeWidget,
}: {
  editMode: boolean;
  widgets: DashboardWidget[];
  selectedWidgetId: string;
  setSelectedWidgetId: (id: string) => void;
  updateWidgets: Dispatch<SetStateAction<DashboardWidget[]>>;
  setLayout: Dispatch<SetStateAction<Layout>>;
  removeWidget: (widget: DashboardWidget) => void;
}) {
  const widgetClipboardRef = useRef<DashboardWidget | null>(null);

  useEffect(() => {
    const handleWidgetShortcuts = (event: KeyboardEvent) => {
      if (!editMode) return;
      const shortcutContext = getShortcutContext(event.target);
      if (!shortcutContext) return;
      const key = event.key.toLowerCase();
      const ctrlOrMeta = event.ctrlKey || event.metaKey;
      const focusedWidget = shortcutContext.focusedWidgetId
        ? widgets.find((widget) => widget.id === shortcutContext.focusedWidgetId)
        : undefined;
      const activeWidget = focusedWidget ?? widgets.find((widget) => widget.id === selectedWidgetId);
      if (ctrlOrMeta && !event.altKey && key === 'c') {
        if (!activeWidget) return;
        if (focusedWidget && focusedWidget.id !== selectedWidgetId) setSelectedWidgetId(focusedWidget.id);
        widgetClipboardRef.current = cloneWidget(activeWidget);
        event.preventDefault();
        Toast.success('已复制组件，可按 Ctrl+V 粘贴');
        return;
      }
      if (ctrlOrMeta && !event.altKey && key === 'v') {
        const copiedWidget = widgetClipboardRef.current;
        if (!copiedWidget) return;
        const nextWidget = {
          ...cloneWidget(copiedWidget),
          id: `${copiedWidget.type}-${Date.now()}-${Math.random().toString(16).slice(2)}`,
          title: `${copiedWidget.title} - 副本`,
        };
        updateWidgets((current) => [...current, nextWidget]);
        setLayout((current) => appendCopiedDashboardWidgetLayout(
          current,
          copiedWidget.id,
          getDefaultLayoutForType(copiedWidget.type, nextWidget.id, current.length),
        ));
        setSelectedWidgetId(nextWidget.id);
        event.preventDefault();
        Toast.success('已粘贴组件');
        return;
      }
      if (!ctrlOrMeta && !event.altKey && event.key === 'Delete' && activeWidget) {
        if (focusedWidget && focusedWidget.id !== selectedWidgetId) setSelectedWidgetId(focusedWidget.id);
        event.preventDefault();
        removeWidget(activeWidget);
      }
    };
    document.addEventListener('keydown', handleWidgetShortcuts);
    return () => document.removeEventListener('keydown', handleWidgetShortcuts);
  }, [editMode, removeWidget, selectedWidgetId, setLayout, setSelectedWidgetId, updateWidgets, widgets]);
}
