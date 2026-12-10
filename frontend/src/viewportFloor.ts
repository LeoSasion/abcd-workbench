import { useSyncExternalStore } from 'react';

export const VIEWPORT_SHORT_SIDE_FLOOR = 720;

export type ViewportFloorModel = {
  physicalWidth: number; physicalHeight: number; virtualWidth: number;
  virtualHeight: number; scale: number; scaled: boolean;
};
let currentViewport: ViewportFloorModel | null = null;
let resizeFrame = 0;
let installed = false;
const viewportListeners = new Set<() => void>();

function positiveViewportValue(value: number) {
  return Number.isFinite(value) && value > 0 ? value : 1;
}

export function resolveBrowserPageZoom(innerWidth: number, innerHeight: number, outerWidth: number, outerHeight: number, visualScale = 1) {
  const widthRatio = outerWidth > innerWidth ? outerWidth / positiveViewportValue(innerWidth) : 1;
  const heightRatio = outerHeight > innerHeight ? outerHeight / positiveViewportValue(innerHeight) : 1;
  // Both axes distinguish Chromium's minimum outer width from actual page zoom.
  const windowRatio = Math.min(widthRatio, heightRatio);
  const zoom = Math.max(windowRatio, positiveViewportValue(visualScale));
  return zoom >= 1.08 && zoom <= 5 ? zoom : 1;
}

export function resolveViewportFloor(width: number, height: number, pageZoom = 1): ViewportFloorModel {
  const physicalWidth = positiveViewportValue(width);
  const physicalHeight = positiveViewportValue(height);
  const shortSide = Math.min(physicalWidth, physicalHeight) * Math.max(1, pageZoom);
  const scale = shortSide < VIEWPORT_SHORT_SIDE_FLOOR
    ? shortSide / VIEWPORT_SHORT_SIDE_FLOOR
    : 1;
  return {
    physicalWidth,
    physicalHeight,
    virtualWidth: physicalWidth / scale,
    virtualHeight: physicalHeight / scale,
    scale,
    scaled: scale < 1,
  };
}

function ensureChild(root: HTMLElement, id: string, before: Node | null = null) {
  const existing = document.getElementById(id);
  const element = existing instanceof HTMLDivElement ? existing : document.createElement('div');
  if (element !== existing) element.id = id;
  if (element.parentElement !== root) root.insertBefore(element, before);
  return element;
}

function applyViewportFloor(canvas: HTMLElement) {
  const pageZoom = resolveBrowserPageZoom(
    window.innerWidth,
    window.innerHeight,
    window.outerWidth,
    window.outerHeight,
    window.visualViewport?.scale,
  );
  const next = resolveViewportFloor(window.innerWidth, window.innerHeight, pageZoom);
  currentViewport = next;
  const root = document.documentElement;
  const mode = next.scaled ? 'scaled' : 'responsive';
  root.dataset.biViewportMode = mode;
  root.dataset.biViewportScale = String(next.scale);
  root.dataset.biVirtualWidth = String(next.virtualWidth);
  root.dataset.biVirtualHeight = String(next.virtualHeight);
  root.style.setProperty('--bi-viewport-scale', String(next.scale));
  root.style.setProperty('--bi-viewport-width', `${next.virtualWidth}px`);
  root.style.setProperty('--bi-viewport-height', `${next.virtualHeight}px`);
  canvas.dataset.biViewportMode = mode;
  canvas.style.width = `${next.virtualWidth}px`;
  canvas.style.height = `${next.virtualHeight}px`;
  viewportListeners.forEach((listener) => listener());
  window.dispatchEvent(new CustomEvent<ViewportFloorModel>('bi:viewport-change', { detail: next }));
}

export function installViewportFloor(appRoot: HTMLElement) {
  const frame = ensureChild(document.body, 'bi-viewport-frame', appRoot);
  const canvas = ensureChild(frame, 'bi-viewport-canvas');
  if (appRoot.parentElement !== canvas) canvas.appendChild(appRoot);
  const overlayRoot = ensureChild(canvas, 'bi-overlay-root');
  const liveRoot = ensureChild(canvas, 'bi-live-root');

  applyViewportFloor(canvas);
  if (!installed) {
    const schedule = () => {
      window.cancelAnimationFrame(resizeFrame);
      resizeFrame = window.requestAnimationFrame(() => applyViewportFloor(canvas));
    };
    window.addEventListener('resize', schedule, { passive: true });
    window.addEventListener('orientationchange', schedule, { passive: true });
    window.visualViewport?.addEventListener('resize', schedule, { passive: true });
    installed = true;
  }
  return { frame, canvas, overlayRoot, liveRoot };
}

export function getVirtualViewport(): ViewportFloorModel {
  if (currentViewport) return currentViewport;
  if (typeof window === 'undefined') return resolveViewportFloor(1920, 1080);
  return resolveViewportFloor(window.innerWidth, window.innerHeight, resolveBrowserPageZoom(
    window.innerWidth,
    window.innerHeight,
    window.outerWidth,
    window.outerHeight,
    window.visualViewport?.scale,
  ));
}

function subscribeViewportFloor(listener: () => void) {
  viewportListeners.add(listener);
  return () => viewportListeners.delete(listener);
}

const serverViewport = resolveViewportFloor(1920, 1080);

export function useViewportFloor() {
  return useSyncExternalStore(subscribeViewportFloor, getVirtualViewport, () => serverViewport);
}

export function getViewportCanvas() {
  return document.getElementById('bi-viewport-canvas') ?? document.body;
}

export function getViewportOverlayRoot() {
  return document.getElementById('bi-overlay-root') ?? document.body;
}

export const DIALOG_FOCUSABLE = ':is(button,input,select,textarea):not([disabled]),[href],summary,[contenteditable="true"],[tabindex]:not([tabindex="-1"])';

export function trapDialogTab(event: KeyboardEvent, root: HTMLElement, containOutside = true) {
  if (event.key !== 'Tab') return;
  const items = Array.from(root.querySelectorAll<HTMLElement>(DIALOG_FOCUSABLE))
    .filter((item) => !item.inert && item.getClientRects().length > 0);
  const first = items[0]; const last = items[items.length - 1];
  if (!first) { event.preventDefault(); root.focus({ preventScroll: true }); return; }
  const active = document.activeElement;
  const outside = !(active instanceof Node) || !root.contains(active);
  const next = outside ? containOutside && (event.shiftKey ? last : first)
    : event.shiftKey && active === first ? last : !event.shiftKey && active === last ? first : false;
  if (next) { event.preventDefault(); next.focus(); }
}
