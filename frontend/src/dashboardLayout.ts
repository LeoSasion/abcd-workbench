import type { Layout } from 'react-grid-layout';
import type { DashboardFilterRule, DashboardWidget } from './types';

export type DashboardCanvasWidthMode = 'stretch' | 'center';
export type DashboardDraftState = {
  widgets: DashboardWidget[]; layout: Layout; filters: DashboardFilterRule[]; canvasWidthMode: DashboardCanvasWidthMode;
};

export const DASHBOARD_GRID_COLUMNS = 12;
export const DASHBOARD_LAYOUT_MAX_ROWS = 1000;

export type DashboardLayoutAlignment = 'left' | 'right' | 'top' | 'bottom' | 'equal-width' | 'equal-height';
export type DashboardLayoutBlockedReason = 'selection' | 'missing' | 'boundary' | 'constraint' | 'collision';
export type DashboardLayoutTransaction = {
  layout: Layout;
  changed: boolean;
  blockedReason?: DashboardLayoutBlockedReason;
};

function unchangedLayout(layout: Layout, blockedReason?: DashboardLayoutBlockedReason): DashboardLayoutTransaction {
  return { layout, changed: false, blockedReason };
}

function uniqueLayoutIds(ids: Iterable<string>): string[] {
  return [...new Set([...ids].map(String).filter(Boolean))];
}

function layoutItemsCollide(left: Layout[number], right: Layout[number]): boolean {
  return left.x < right.x + right.w
    && left.x + left.w > right.x
    && left.y < right.y + right.h
    && left.y + left.h > right.y;
}

function findFirstAvailableLayoutPosition(
  occupied: Layout,
  item: Layout[number],
): Pick<Layout[number], 'x' | 'y'> {
  const maxX = Math.max(0, DASHBOARD_GRID_COLUMNS - item.w);
  const preferredX = Number.isInteger(item.x) ? Math.max(0, Math.min(maxX, item.x)) : 0;
  const preferredY = Number.isInteger(item.y) ? Math.max(0, item.y) : 0;
  const fitsAt = (x: number, y: number) => !occupied.some((candidate) => (
    layoutItemsCollide({ ...item, x, y }, candidate)
  ));
  if (fitsAt(preferredX, preferredY)) return { x: preferredX, y: preferredY };
  const occupiedBottom = occupied.reduce((bottom, candidate) => (
    Math.max(bottom, candidate.y + candidate.h)
  ), 0);
  for (let y = 0; y <= occupiedBottom; y += 1) {
    for (let x = 0; x <= maxX; x += 1) {
      if (fitsAt(x, y)) return { x, y };
    }
  }
  return { x: 0, y: Math.max(0, occupiedBottom) };
}

/** Preserve existing geometry and append candidates at deterministic, collision-free positions. */
export function appendDashboardLayoutItems(layout: Layout, candidates: Layout): Layout {
  const next = [...layout];
  const knownIds = new Set(layout.map((item) => String(item.i)));
  for (const candidate of candidates) {
    const id = String(candidate.i ?? '');
    if (!id || knownIds.has(id)) continue;
    const width = Math.max(1, Math.min(
      DASHBOARD_GRID_COLUMNS,
      Number.isFinite(candidate.w) ? Math.trunc(candidate.w) : 1,
    ));
    const height = Math.max(1, Number.isFinite(candidate.h) ? Math.trunc(candidate.h) : 1);
    const normalized = { ...candidate, i: id, w: width, h: height };
    const position = findFirstAvailableLayoutPosition(next, normalized);
    next.push({ ...normalized, ...position });
    knownIds.add(id);
  }
  return next;
}

export function appendCopiedDashboardWidgetLayout(
  layout: Layout,
  sourceWidgetId: string,
  fallback: Layout[number],
): Layout {
  const source = layout.find((item) => item.i === sourceWidgetId);
  const candidate = source
    ? { ...source, i: fallback.i, x: Math.min(9, source.x + 1), y: source.y + 1 }
    : fallback;
  return appendDashboardLayoutItems(layout, [candidate]);
}

function layoutItemConstraintReason(item: Layout[number]): DashboardLayoutBlockedReason | undefined {
  if (![item.x, item.y, item.w, item.h].every((value) => Number.isInteger(value))) return 'constraint';
  if (item.w < 1 || item.h < 1) return 'constraint';
  if (item.x < 0 || item.y < 0 || item.x + item.w > DASHBOARD_GRID_COLUMNS) return 'boundary';
  if (item.y + item.h > DASHBOARD_LAYOUT_MAX_ROWS) return 'boundary';
  const minW = item.minW ?? 1;
  const minH = item.minH ?? 1;
  const maxW = item.maxW ?? DASHBOARD_GRID_COLUMNS;
  const maxH = item.maxH ?? Number.POSITIVE_INFINITY;
  if (item.w < minW || item.w > maxW || item.h < minH || item.h > maxH) return 'constraint';
  return undefined;
}

function validateLayoutCandidate(layout: Layout): DashboardLayoutBlockedReason | undefined {
  for (const item of layout) {
    const reason = layoutItemConstraintReason(item);
    if (reason) return reason;
  }
  for (let leftIndex = 0; leftIndex < layout.length; leftIndex += 1) {
    for (let rightIndex = leftIndex + 1; rightIndex < layout.length; rightIndex += 1) {
      if (layoutItemsCollide(layout[leftIndex], layout[rightIndex])) return 'collision';
    }
  }
  return undefined;
}

function completeLayoutTransaction(layout: Layout, candidate: Layout): DashboardLayoutTransaction {
  const blockedReason = validateLayoutCandidate(candidate);
  if (blockedReason) return unchangedLayout(layout, blockedReason);
  const changed = candidate.some((item, index) => {
    const previous = layout[index];
    return item.x !== previous.x || item.y !== previous.y || item.w !== previous.w || item.h !== previous.h;
  });
  return changed ? { layout: candidate, changed: true } : unchangedLayout(layout);
}

function resolveSelectedLayoutItems(layout: Layout, ids: Iterable<string>) {
  const selectedIds = uniqueLayoutIds(ids);
  const selectedSet = new Set(selectedIds);
  const selectedItems = layout.filter((item) => selectedSet.has(String(item.i)));
  return { selectedIds, selectedSet, selectedItems };
}

export function moveDashboardLayoutSelection(
  layout: Layout,
  ids: Iterable<string>,
  deltaX: number,
  deltaY: number,
): DashboardLayoutTransaction {
  const { selectedIds, selectedSet, selectedItems } = resolveSelectedLayoutItems(layout, ids);
  if (!selectedIds.length) return unchangedLayout(layout, 'selection');
  if (selectedItems.length !== selectedIds.length) return unchangedLayout(layout, 'missing');
  if (selectedItems.some((item) => item.static)) return unchangedLayout(layout, 'constraint');
  if (!Number.isInteger(deltaX) || !Number.isInteger(deltaY)) return unchangedLayout(layout, 'constraint');
  if (deltaX === 0 && deltaY === 0) return unchangedLayout(layout);
  const candidate = layout.map((item) => selectedSet.has(String(item.i))
    ? { ...item, x: item.x + deltaX, y: item.y + deltaY }
    : { ...item });
  return completeLayoutTransaction(layout, candidate);
}

export function resizeDashboardLayoutItem(
  layout: Layout,
  id: string,
  deltaWidth: number,
  deltaHeight: number,
): DashboardLayoutTransaction {
  const target = layout.find((item) => String(item.i) === String(id));
  if (!target) return unchangedLayout(layout, 'missing');
  if (target.static || !Number.isInteger(deltaWidth) || !Number.isInteger(deltaHeight)) {
    return unchangedLayout(layout, 'constraint');
  }
  if (deltaWidth === 0 && deltaHeight === 0) return unchangedLayout(layout);
  const candidate = layout.map((item) => String(item.i) === String(id)
    ? { ...item, w: item.w + deltaWidth, h: item.h + deltaHeight }
    : { ...item });
  return completeLayoutTransaction(layout, candidate);
}

export function alignDashboardLayoutSelection(
  layout: Layout,
  ids: Iterable<string>,
  anchorId: string,
  alignment: DashboardLayoutAlignment,
): DashboardLayoutTransaction {
  const { selectedIds, selectedSet, selectedItems } = resolveSelectedLayoutItems(layout, ids);
  if (selectedIds.length < 2) return unchangedLayout(layout, 'selection');
  if (selectedItems.length !== selectedIds.length) return unchangedLayout(layout, 'missing');
  if (selectedItems.some((item) => item.static)) return unchangedLayout(layout, 'constraint');
  const anchor = selectedItems.find((item) => String(item.i) === String(anchorId));
  if (!anchor) return unchangedLayout(layout, 'missing');
  const anchorRight = anchor.x + anchor.w;
  const anchorBottom = anchor.y + anchor.h;
  const candidate = layout.map((item) => {
    if (!selectedSet.has(String(item.i)) || String(item.i) === String(anchorId)) return { ...item };
    if (alignment === 'left') return { ...item, x: anchor.x };
    if (alignment === 'right') return { ...item, x: anchorRight - item.w };
    if (alignment === 'top') return { ...item, y: anchor.y };
    if (alignment === 'bottom') return { ...item, y: anchorBottom - item.h };
    if (alignment === 'equal-width') return { ...item, w: anchor.w };
    return { ...item, h: anchor.h };
  });
  return completeLayoutTransaction(layout, candidate);
}

export function createSequentialBusinessLayout(widgets: DashboardWidget[]): Layout {
  let cursorX = 0;
  let cursorY = 0;
  let rowHeight = 0;
  return widgets.map((widget) => {
    const size = (() => {
      if (widget.type === 'text') return { w: 12, h: 4, minW: 6, minH: 3 };
      if (widget.type === 'metric') return { w: 3, h: 4, minW: 2, minH: 4 };
      if (widget.type === 'slicer') return { w: 4, h: 5, minW: 3, minH: 4 };
      if (widget.type === 'table') return { w: 12, h: 8, minW: 6, minH: 6 };
      if (widget.type === 'pivot') return { w: 12, h: 9, minW: 6, minH: 7 };
      return { w: 6, h: 7, minW: 4, minH: 5 };
    })();
    if (cursorX > 0 && cursorX + size.w > DASHBOARD_GRID_COLUMNS) {
      cursorX = 0;
      cursorY += rowHeight;
      rowHeight = 0;
    }
    const item = {
      i: widget.id,
      x: cursorX,
      y: cursorY,
      ...size,
    };
    cursorX += size.w;
    rowHeight = Math.max(rowHeight, size.h);
    if (cursorX >= DASHBOARD_GRID_COLUMNS) {
      cursorX = 0;
      cursorY += rowHeight;
      rowHeight = 0;
    }
    return item;
  });
}

function getAutoLayoutSize(widget: DashboardWidget): Required<Pick<Layout[number], 'w' | 'h' | 'minW' | 'minH'>> {
  if (widget.type === 'text') {
    const textLength = `${widget.title ?? ''}${widget.subtitle ?? ''}${widget.textContent ?? ''}`.length;
    return {
      w: textLength > 160 ? 12 : 6,
      h: textLength > 220 ? 5 : 4,
      minW: 4,
      minH: 3,
    };
  }
  if (widget.type === 'metric') {
    const titleLength = `${widget.title ?? ''}${widget.subtitle ?? ''}`.length;
    return {
      w: titleLength > 18 ? 4 : 3,
      h: 4,
      minW: 2,
      minH: 4,
    };
  }
  if (widget.type === 'slicer') return { w: 3, h: 4, minW: 3, minH: 3 };
  if (widget.type === 'table') return { w: 12, h: 8, minW: 6, minH: 6 };
  if (widget.type === 'pivot') return { w: 12, h: 9, minW: 6, minH: 7 };
  if (widget.type === 'pie') return { w: 5, h: 7, minW: 4, minH: 5 };
  return { w: 6, h: 7, minW: 4, minH: 5 };
}

function canPlaceLayoutItem(occupied: Set<string>, x: number, y: number, w: number, h: number): boolean {
  if (x < 0 || x + w > DASHBOARD_GRID_COLUMNS) return false;
  for (let row = y; row < y + h; row += 1) {
    for (let column = x; column < x + w; column += 1) {
      if (occupied.has(`${column}:${row}`)) return false;
    }
  }
  return true;
}

function occupyLayoutItem(occupied: Set<string>, x: number, y: number, w: number, h: number) {
  for (let row = y; row < y + h; row += 1) {
    for (let column = x; column < x + w; column += 1) {
      occupied.add(`${column}:${row}`);
    }
  }
}

function findCompactLayoutPosition(occupied: Set<string>, w: number, h: number): { x: number; y: number } {
  for (let y = 0; y < 1000; y += 1) {
    for (let x = 0; x <= DASHBOARD_GRID_COLUMNS - w; x += 1) {
      if (canPlaceLayoutItem(occupied, x, y, w, h)) return { x, y };
    }
  }
  return { x: 0, y: 1000 };
}

function orderedDashboardWidgets(widgets: DashboardWidget[], currentById: Map<string, Layout[number]>) {
  return widgets.slice().sort((left, right) => {
    const leftLayout = currentById.get(left.id);
    const rightLayout = currentById.get(right.id);
    if (leftLayout && rightLayout) {
      if (leftLayout.y !== rightLayout.y) return leftLayout.y - rightLayout.y;
      return leftLayout.x - rightLayout.x;
    }
    if (leftLayout) return -1;
    if (rightLayout) return 1;
    return widgets.indexOf(left) - widgets.indexOf(right);
  });
}

function normalizeLayoutSize(
  widget: DashboardWidget,
  previous: Layout[number] | undefined,
  useRecommendedSize: boolean,
) {
  const recommended = getAutoLayoutSize(widget);
  const minW = previous?.minW ?? recommended.minW;
  const minH = previous?.minH ?? recommended.minH;
  const maxW = Math.min(DASHBOARD_GRID_COLUMNS, previous?.maxW ?? DASHBOARD_GRID_COLUMNS);
  const maxH = previous?.maxH ?? DASHBOARD_LAYOUT_MAX_ROWS;
  const requestedW = useRecommendedSize ? recommended.w : previous?.w ?? recommended.w;
  const requestedH = useRecommendedSize ? recommended.h : previous?.h ?? recommended.h;
  return {
    w: Math.max(minW, Math.min(maxW, Math.trunc(requestedW))),
    h: Math.max(minH, Math.min(maxH, Math.trunc(requestedH))),
    minW,
    minH,
  };
}

function placeDashboardWidgets(
  widgets: DashboardWidget[],
  currentLayout: Layout,
  useRecommendedSize: boolean,
  preserveAvailablePositions: boolean,
): Layout {
  const currentById = new Map(currentLayout.map((item) => [String(item.i), item]));
  const occupied = new Set<string>();
  return orderedDashboardWidgets(widgets, currentById).map((widget) => {
    const previous = currentById.get(widget.id);
    const size = normalizeLayoutSize(widget, previous, useRecommendedSize);
    const preferred = previous && {
      x: Math.max(0, Math.min(DASHBOARD_GRID_COLUMNS - size.w, previous.x)),
      y: Math.max(0, previous.y),
    };
    const position = preserveAvailablePositions
      && preferred
      && canPlaceLayoutItem(occupied, preferred.x, preferred.y, size.w, size.h)
      ? preferred
      : findCompactLayoutPosition(occupied, size.w, size.h);
    occupyLayoutItem(occupied, position.x, position.y, size.w, size.h);
    return {
      ...previous,
      i: widget.id,
      x: position.x,
      y: position.y,
      ...size,
    };
  });
}

/** Restore content-aware recommended sizes while keeping positions whenever they still fit. */
export function createAutoSizedDashboardLayout(widgets: DashboardWidget[], currentLayout: Layout = []): Layout {
  return placeDashboardWidgets(widgets, currentLayout, true, true);
}

/** Pack the current component sizes from top-left in visual order without changing their dimensions. */
export function createCompactDashboardLayout(widgets: DashboardWidget[], currentLayout: Layout = []): Layout {
  return placeDashboardWidgets(widgets, currentLayout, false, false);
}

function stableJson(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((item) => stableJson(item)).join(',')}]`;
  const record = value as Record<string, unknown>;
  return `{${Object.keys(record)
    .filter((key) => record[key] !== undefined)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`)
    .join(',')}}`;
}

const num = (value: unknown, fallback?: number) => value === undefined ? fallback : Number(value);
function normalizeLayout(layout: Layout): Array<Record<string, unknown>> {
  return layout
    .map((item) => ({
      i: String(item.i ?? ''),
      x: num(item.x, 0), y: num(item.y, 0), w: num(item.w, 0), h: num(item.h, 0),
      minW: num(item.minW), minH: num(item.minH), maxW: num(item.maxW), maxH: num(item.maxH),
    }))
    .sort((left, right) => String(left.i).localeCompare(String(right.i)));
}

function normalizeFilter(filter: DashboardFilterRule): Record<string, unknown> {
  const selected = filter.targetMode === 'selected';
  return {
    id: filter.id, field: filter.field, operator: filter.operator, value: filter.value,
    rollingDays: filter.rollingDays,
    enabled: filter.enabled !== false,
    sourceTableKey: filter.sourceTableKey?.trim() ?? '',
    sourceWidgetId: filter.sourceWidgetId?.trim() ?? '',
    origin: filter.origin === 'interactive-filter' ? 'interactive-filter' : 'filter-center',
    targetMode: selected ? 'selected' : 'compatible',
    targetWidgetIds: selected
      ? [...new Set((filter.targetWidgetIds ?? []).map((id) => id.trim()).filter(Boolean))].sort()
      : undefined,
  };
}

export function createDashboardStateSignature(dashboardKey: string, {
  widgets, layout, filters, canvasWidthMode,
}: DashboardDraftState): string {
  return stableJson({
    dashboardKey,
    canvasWidthMode,
    widgets: [...widgets].sort((left, right) => left.id.localeCompare(right.id)),
    layout: normalizeLayout(layout),
    filters: filters.map(normalizeFilter),
  });
}
