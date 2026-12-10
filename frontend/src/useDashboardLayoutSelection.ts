import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import type { Layout } from 'react-grid-layout';

import {
  alignDashboardLayoutSelection,
  moveDashboardLayoutSelection,
  resizeDashboardLayoutItem,
  type DashboardLayoutAlignment,
  type DashboardLayoutBlockedReason,
  type DashboardLayoutTransaction,
} from './dashboardLayout';
import type { WidgetSelectionHandler, WidgetSelectionIntent } from './dashboardWidgetPresentation';
import type { DashboardWidget } from './types';

const BLOCKED_REASON_LABEL: Record<DashboardLayoutBlockedReason, string> = {
  selection: '请至少选择两个组件',
  missing: '所选组件的布局已经失效',
  boundary: '目标位置超出画布边界',
  constraint: '目标尺寸不符合组件约束',
  collision: '目标位置会与其他组件重叠',
};

const ALIGNMENT_LABEL: Record<DashboardLayoutAlignment, string> = {
  left: '左对齐',
  right: '右对齐',
  top: '上对齐',
  bottom: '下对齐',
  'equal-width': '等宽',
  'equal-height': '等高',
};

function sameIds(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((id, index) => id === right[index]);
}

function layoutDeltaForArrow(key: string): { x: number; y: number } | null {
  if (key === 'ArrowLeft') return { x: -1, y: 0 };
  if (key === 'ArrowRight') return { x: 1, y: 0 };
  if (key === 'ArrowUp') return { x: 0, y: -1 };
  if (key === 'ArrowDown') return { x: 0, y: 1 };
  return null;
}

function focusedWidgetId(target: EventTarget | null): string {
  if (!(target instanceof HTMLElement)) return '';
  const card = target.classList.contains('widget-card')
    ? target
    : target.closest('[data-widget-selection-control]')?.closest('.widget-card');
  return card?.closest<HTMLElement>('[data-widget-id]')?.dataset.widgetId ?? '';
}

function describeLayoutItem(layout: Layout, widgetId: string): string {
  const item = layout.find((candidate) => String(candidate.i) === widgetId);
  return item ? `第 ${item.x + 1} 列、第 ${item.y + 1} 行，宽 ${item.w} 列，高 ${item.h} 行` : '';
}

export type UseDashboardLayoutSelectionOptions = {
  activeDashboardKey: string;
  editMode: boolean;
  widgets: DashboardWidget[];
  /** Pass the effective layout, including generated defaults, rather than an empty persisted layout. */
  layout: Layout;
  selectedWidgetId: string;
  setSelectedWidgetId: (id: string) => void;
  setLayout: Dispatch<SetStateAction<Layout>>;
};

export function useDashboardLayoutSelection({
  activeDashboardKey,
  editMode,
  widgets,
  layout,
  selectedWidgetId,
  setSelectedWidgetId,
  setLayout,
}: UseDashboardLayoutSelectionOptions) {
  const initialWidgetId = widgets.some((widget) => widget.id === selectedWidgetId)
    ? selectedWidgetId
    : widgets[0]?.id ?? '';
  const [selectedWidgetIds, setSelectedWidgetIds] = useState<string[]>(initialWidgetId ? [initialWidgetId] : []);
  const [announcement, setAnnouncement] = useState('');
  const selectionRef = useRef(selectedWidgetIds);
  const layoutRef = useRef(layout);
  const primaryWidgetIdRef = useRef(selectedWidgetId);
  const dashboardKeyRef = useRef(activeDashboardKey);
  layoutRef.current = layout;
  primaryWidgetIdRef.current = selectedWidgetId;

  const widgetIdSet = useMemo(() => new Set(widgets.map((widget) => widget.id)), [widgets]);
  const widgetTitleById = useMemo(
    () => new Map(widgets.map((widget) => [widget.id, widget.title])),
    [widgets],
  );

  const commitSelection = useCallback((ids: string[], requestedPrimaryId = '') => {
    const next = [...new Set(ids)].filter((id) => widgetIdSet.has(id));
    const primaryId = requestedPrimaryId && next.includes(requestedPrimaryId)
      ? requestedPrimaryId
      : next[next.length - 1] ?? '';
    selectionRef.current = next;
    setSelectedWidgetIds(next);
    if (primaryId && primaryId !== primaryWidgetIdRef.current) {
      primaryWidgetIdRef.current = primaryId;
      setSelectedWidgetId(primaryId);
    }
    return { next, primaryId };
  }, [setSelectedWidgetId, widgetIdSet]);

  useEffect(() => {
    const dashboardChanged = dashboardKeyRef.current !== activeDashboardKey;
    dashboardKeyRef.current = activeDashboardKey;
    const validCurrent = selectionRef.current.filter((id) => widgetIdSet.has(id));
    const validPrimary = widgetIdSet.has(selectedWidgetId) ? selectedWidgetId : '';
    const fallback = validPrimary || widgets[0]?.id || '';
    const next = dashboardChanged
      ? (fallback ? [fallback] : [])
      : validPrimary && !validCurrent.includes(validPrimary)
        ? [validPrimary]
        : validCurrent.length ? validCurrent : fallback ? [fallback] : [];
    if (!sameIds(selectionRef.current, next)) {
      selectionRef.current = next;
      setSelectedWidgetIds(next);
    }
    if (!validPrimary && fallback && fallback !== primaryWidgetIdRef.current) {
      primaryWidgetIdRef.current = fallback;
      setSelectedWidgetId(fallback);
    }
  }, [activeDashboardKey, selectedWidgetId, setSelectedWidgetId, widgetIdSet, widgets]);

  const selectWidget = useCallback<WidgetSelectionHandler>((widget, intent: WidgetSelectionIntent) => {
    if (!editMode || !widgetIdSet.has(widget.id)) return;
    const current = selectionRef.current.filter((id) => widgetIdSet.has(id));
    if (!intent.additive) {
      commitSelection([widget.id], widget.id);
      setAnnouncement(`已选择组件：${widget.title}`);
      return;
    }
    if (current.includes(widget.id)) {
      if (current.length === 1) {
        setAnnouncement('至少保留一个选中组件');
        return;
      }
      const next = current.filter((id) => id !== widget.id);
      const primaryId = primaryWidgetIdRef.current === widget.id ? next[next.length - 1] ?? '' : primaryWidgetIdRef.current;
      commitSelection(next, primaryId);
      setAnnouncement(`已取消选择 ${widget.title}，当前选择 ${next.length} 个组件`);
      return;
    }
    const next = [...current, widget.id];
    commitSelection(next, widget.id);
    setAnnouncement(`已选择 ${next.length} 个组件，主组件为 ${widget.title}`);
  }, [commitSelection, editMode, widgetIdSet]);

  const commitLayoutTransaction = useCallback((
    result: DashboardLayoutTransaction,
    successLabel: string,
    primaryId: string,
  ) => {
    if (!result.changed) {
      setAnnouncement(result.blockedReason ? BLOCKED_REASON_LABEL[result.blockedReason] : '布局未发生变化');
      return false;
    }
    layoutRef.current = result.layout;
    setLayout(result.layout);
    const position = describeLayoutItem(result.layout, primaryId);
    setAnnouncement(position ? `${successLabel}；${position}` : successLabel);
    return true;
  }, [setLayout]);

  const alignSelection = useCallback((alignment: DashboardLayoutAlignment) => {
    const ids = selectionRef.current;
    const primaryId = ids.includes(primaryWidgetIdRef.current) ? primaryWidgetIdRef.current : ids[ids.length - 1] ?? '';
    return commitLayoutTransaction(
      alignDashboardLayoutSelection(layoutRef.current, ids, primaryId, alignment),
      `已将 ${ids.length} 个组件${ALIGNMENT_LABEL[alignment]}`,
      primaryId,
    );
  }, [commitLayoutTransaction]);

  const clearSelection = useCallback(() => {
    const primaryId = widgetIdSet.has(primaryWidgetIdRef.current)
      ? primaryWidgetIdRef.current
      : widgets[0]?.id ?? '';
    commitSelection(primaryId ? [primaryId] : [], primaryId);
    setAnnouncement(primaryId ? `已保留主组件：${widgetTitleById.get(primaryId) ?? primaryId}` : '当前没有可选组件');
  }, [commitSelection, widgetIdSet, widgetTitleById, widgets]);

  const selectAllWidgets = useCallback(() => {
    if (!editMode || !widgets.length) return;
    const ids = widgets.map((widget) => widget.id);
    const primaryId = widgetIdSet.has(primaryWidgetIdRef.current) ? primaryWidgetIdRef.current : ids[0];
    commitSelection(ids, primaryId);
    setAnnouncement(`已选择全部 ${ids.length} 个组件`);
  }, [commitSelection, editMode, widgetIdSet, widgets]);

  useEffect(() => {
    const handleLayoutKeyboard = (event: KeyboardEvent) => {
      if (!editMode || event.altKey || event.ctrlKey || event.metaKey) return;
      const delta = layoutDeltaForArrow(event.key);
      const focusedId = focusedWidgetId(event.target);
      if (!delta || !focusedId) return;
      event.preventDefault();
      event.stopPropagation();
      const ids = selectionRef.current.includes(focusedId) ? selectionRef.current : [focusedId];
      if (!selectionRef.current.includes(focusedId)) commitSelection(ids, focusedId);
      if (event.shiftKey) {
        if (ids.length !== 1) {
          setAnnouncement('多选时不能调整单个组件尺寸，请先取消多选');
          return;
        }
        commitLayoutTransaction(
          resizeDashboardLayoutItem(layoutRef.current, focusedId, delta.x, delta.y),
          `已调整组件尺寸：${widgetTitleById.get(focusedId) ?? focusedId}`,
          focusedId,
        );
        return;
      }
      commitLayoutTransaction(
        moveDashboardLayoutSelection(layoutRef.current, ids, delta.x, delta.y),
        `已移动 ${ids.length} 个组件`,
        focusedId,
      );
    };
    document.addEventListener('keydown', handleLayoutKeyboard);
    return () => document.removeEventListener('keydown', handleLayoutKeyboard);
  }, [commitLayoutTransaction, commitSelection, editMode, widgetTitleById]);

  const selectedWidgetIdSet = useMemo(() => new Set(selectedWidgetIds), [selectedWidgetIds]);
  const isWidgetSelected = useCallback((id: string) => selectedWidgetIdSet.has(id), [selectedWidgetIdSet]);

  return {
    selectedWidgetIds,
    selectionCount: selectedWidgetIds.length,
    isWidgetSelected,
    selectWidget,
    clearSelection,
    selectAllWidgets,
    alignSelection,
    announcement,
  };
}
