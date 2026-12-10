import { useEffect, useRef, useState } from 'react';
import { readStoredBoolean, readStoredInteger, writeStoredPreference } from './browserPreferences';
export const INSPECTOR_WIDTH_MIN = 360;
export const INSPECTOR_WIDTH_DEFAULT = 360;
export const INSPECTOR_WIDTH_MAX = 520;
type CanvasLifecycleOptions = {
  activeDashboardKey: string;
  editMode: boolean;
  selectedWidgetId: string;
};

export function useDashboardCanvasLifecycle({ activeDashboardKey, editMode, selectedWidgetId }: CanvasLifecycleOptions) {
  const [inspectorWidth, setInspectorWidth] = useState(() => readStoredInteger('biInspectorPanelWidth', INSPECTOR_WIDTH_DEFAULT, INSPECTOR_WIDTH_MIN, INSPECTOR_WIDTH_MAX));
  const [inspectorCollapsed, setInspectorCollapsed] = useState(() => readStoredBoolean('biInspectorPanelCollapsed', true));
  const [gridWidth, setGridWidth] = useState(960);
  const gridStageRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const node = gridStageRef.current;
    if (!node) return;
    let resizeFrame = 0;
    const updateWidth = () => {
      window.cancelAnimationFrame(resizeFrame);
      resizeFrame = window.requestAnimationFrame(() => {
        setGridWidth(Math.max(320, Math.floor(node.clientWidth)));
      });
    };
    updateWidth();
    const observer = new ResizeObserver(updateWidth);
    observer.observe(node);
    return () => {
      window.cancelAnimationFrame(resizeFrame);
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    if (!selectedWidgetId) return undefined;
    let frame = 0;
    let attempts = 0;
    const scrollToWidget = () => {
      attempts += 1;
      const target = gridStageRef.current?.querySelector<HTMLElement>(`[data-widget-id="${CSS.escape(selectedWidgetId)}"]`);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
      else if (attempts < 4) frame = window.requestAnimationFrame(scrollToWidget);
    };
    frame = window.requestAnimationFrame(scrollToWidget);
    return () => window.cancelAnimationFrame(frame);
  }, [activeDashboardKey, selectedWidgetId]);

  useEffect(() => writeStoredPreference('biInspectorPanelWidth', inspectorWidth), [inspectorWidth]);
  useEffect(() => writeStoredPreference('biInspectorPanelCollapsed', inspectorCollapsed), [inspectorCollapsed]);
  useEffect(() => {
    if (editMode) setInspectorCollapsed(false);
  }, [editMode]);

  return { gridStageRef, gridWidth, inspectorCollapsed, inspectorWidth, setInspectorCollapsed, setInspectorWidth };
}
