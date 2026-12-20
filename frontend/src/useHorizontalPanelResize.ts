import { useCallback, useEffect, useRef } from 'react';
import type {
  Dispatch,
  KeyboardEvent as ReactKeyboardEvent,
  MouseEvent as ReactMouseEvent,
  SetStateAction,
} from 'react';

import { clampInteger } from './dashboardModel';
import { getVirtualViewport } from './viewportFloor';

type HorizontalPanelResizeOptions = {
  width: number;
  setWidth: Dispatch<SetStateAction<number>>;
  minWidth: number;
  maxWidth: number;
  direction: 'left' | 'right';
  disabled?: boolean;
  activationDelayMs?: number;
  onResizeStart?: () => void;
};

type HorizontalPanelKeyboardResizeOptions = Pick<
  HorizontalPanelResizeOptions,
  'setWidth' | 'minWidth' | 'maxWidth' | 'direction' | 'disabled' | 'onResizeStart'
> & {
  step?: number;
};

export function resizeHorizontalPanelWithKeyboard(
  event: ReactKeyboardEvent<HTMLElement>,
  {
    setWidth,
    minWidth,
    maxWidth,
    direction,
    disabled = false,
    onResizeStart,
    step = 16,
  }: HorizontalPanelKeyboardResizeOptions,
) {
  if (disabled) return;
  let targetWidth: number | null = null;
  if (event.key === 'Home') targetWidth = minWidth;
  else if (event.key === 'End') targetWidth = maxWidth;
  if (targetWidth !== null) {
    event.preventDefault();
    onResizeStart?.();
    setWidth(targetWidth);
    return;
  }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  event.preventDefault();
  onResizeStart?.();
  const physicalDirection = event.key === 'ArrowRight' ? 1 : -1;
  const widthDirection = direction === 'right' ? physicalDirection : -physicalDirection;
  setWidth((current) => clampInteger(current + (widthDirection * step), current, minWidth, maxWidth));
}

export function useHorizontalPanelResize({
  width,
  setWidth,
  minWidth,
  maxWidth,
  direction,
  disabled = false,
  activationDelayMs = 0,
  onResizeStart,
}: HorizontalPanelResizeOptions) {
  const cleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => () => {
    cleanupRef.current?.();
    cleanupRef.current = null;
  }, [disabled]);

  return useCallback((event: ReactMouseEvent<HTMLElement>) => {
    if (disabled || event.button !== 0) return;
    cleanupRef.current?.();
    const startX = event.clientX;
    const startWidth = width;
    const pressedAt = Date.now();
    let active = false;
    const activate = () => {
      if (active) return;
      active = true;
      document.body.classList.add('is-panel-resizing');
      onResizeStart?.();
    };
    const handleMove = (moveEvent: MouseEvent) => {
      if (!(moveEvent.buttons & 1)) return cleanup();
      if (!active) {
        if (Date.now() - pressedAt < activationDelayMs) return;
        activate();
      }
      const delta = direction === 'right'
        ? moveEvent.clientX - startX
        : startX - moveEvent.clientX;
      setWidth(clampInteger(startWidth + (delta / getVirtualViewport().scale), startWidth, minWidth, maxWidth));
    };
    let cleanup: () => void;
    const handleUp = () => cleanup();
    cleanup = () => {
      document.body.classList.remove('is-panel-resizing');
      window.removeEventListener('mousemove', handleMove);
      window.removeEventListener('mouseup', handleUp);
      window.removeEventListener('blur', handleUp);
      if (cleanupRef.current === cleanup) cleanupRef.current = null;
    };
    if (activationDelayMs <= 0) {
      event.preventDefault();
      activate();
    }
    window.addEventListener('mousemove', handleMove);
    window.addEventListener('mouseup', handleUp);
    window.addEventListener('blur', handleUp);
    cleanupRef.current = cleanup;
  }, [activationDelayMs, direction, disabled, maxWidth, minWidth, onResizeStart, setWidth, width]);
}
