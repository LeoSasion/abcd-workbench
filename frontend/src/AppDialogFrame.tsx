import { useEffect, useRef } from 'react';
import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import Button from './Button';
import { IconClose } from '@douyinfe/semi-icons';
import { getViewportCanvas, trapDialogTab } from './viewportFloor';

type BackgroundState = { ariaHidden: string | null; inert: boolean };
type DialogStackEntry = { element: HTMLElement; ariaHidden: string | null; inert: boolean };

let appDialogRoot: HTMLDivElement | null = null;
let backgroundLockCount = 0;
const backgroundStates = new Map<HTMLElement, BackgroundState>();
const dialogStack: DialogStackEntry[] = [];

function isolateBackgroundElement(element: HTMLElement) {
  if (backgroundStates.has(element)) return;
  backgroundStates.set(element, { ariaHidden: element.getAttribute('aria-hidden'), inert: element.inert });
  element.inert = true;
  element.setAttribute('aria-hidden', 'true');
}

function getAppDialogRoot(): HTMLDivElement {
  if (appDialogRoot?.isConnected) return appDialogRoot;
  appDialogRoot = document.createElement('div');
  appDialogRoot.id = 'app-dialog-root';
  getViewportCanvas().appendChild(appDialogRoot);
  return appDialogRoot;
}

function lockDialogBackground(root: HTMLElement) {
  backgroundLockCount += 1;
  if (backgroundLockCount > 1) return;
  const backgroundRoot = root.parentElement ?? document.body;
  Array.from(backgroundRoot.children).forEach((child) => {
    if (!(child instanceof HTMLElement) || child === root) return;
    if (child.matches('#bi-live-root, .semi-toast-wrapper, .semi-notification-list, [aria-live]')) return;
    if (child.matches('#bi-overlay-root')) {
      Array.from(child.children).forEach((overlayChild) => {
        if (overlayChild instanceof HTMLElement) isolateBackgroundElement(overlayChild);
      });
      return;
    }
    isolateBackgroundElement(child);
  });
}

function unlockDialogBackground() {
  backgroundLockCount = Math.max(0, backgroundLockCount - 1);
  if (backgroundLockCount) return;
  backgroundStates.forEach((state, element) => {
    element.inert = state.inert;
    if (state.ariaHidden === null) element.removeAttribute('aria-hidden');
    else element.setAttribute('aria-hidden', state.ariaHidden);
  });
  backgroundStates.clear();
}

function syncDialogStack() {
  const top = dialogStack[dialogStack.length - 1];
  dialogStack.forEach((entry) => {
    const active = entry === top;
    entry.element.inert = active ? entry.inert : true;
    if (!active) entry.element.setAttribute('aria-hidden', 'true');
    else if (entry.ariaHidden === null) entry.element.removeAttribute('aria-hidden');
    else entry.element.setAttribute('aria-hidden', entry.ariaHidden);
  });
}

type AppDialogFrameProps = {
  ariaLabel: string;
  eyebrow: ReactNode;
  title: ReactNode;
  children: ReactNode;
  actions: ReactNode;
  onClose: () => void;
  busy?: boolean;
  compact?: boolean;
  modalClassName?: string;
  actionsClassName?: string;
  onSubmit?: () => void;
};

export function AppDialogFrame({
  ariaLabel,
  eyebrow,
  title,
  children,
  actions,
  onClose,
  busy = false,
  compact = false,
  modalClassName = '',
  actionsClassName = '',
  onSubmit,
}: AppDialogFrameProps) {
  const dialogRef = useRef<HTMLElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(
    document.activeElement instanceof HTMLElement ? document.activeElement : null,
  );
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  onCloseRef.current = onClose;
  busyRef.current = busy;
  const portalRoot = getAppDialogRoot();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return undefined;
    const entry: DialogStackEntry = {
      element: dialog,
      ariaHidden: dialog.getAttribute('aria-hidden'),
      inert: dialog.inert,
    };
    const initialFocus = dialog.querySelector<HTMLElement>('[autofocus]')
      ?? dialog.querySelector<HTMLElement>('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])')
      ?? dialog;
    initialFocus.focus({ preventScroll: true });
    lockDialogBackground(portalRoot);
    dialogStack.push(entry);
    syncDialogStack();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (dialogStack[dialogStack.length - 1] !== entry) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (!busyRef.current) onCloseRef.current();
        return;
      }
      trapDialogTab(event, dialog);
    };
    document.addEventListener('keydown', handleKeyDown, true);
    return () => {
      document.removeEventListener('keydown', handleKeyDown, true);
      const index = dialogStack.indexOf(entry);
      if (index >= 0) dialogStack.splice(index, 1);
      dialog.inert = entry.inert;
      if (entry.ariaHidden === null) dialog.removeAttribute('aria-hidden');
      else dialog.setAttribute('aria-hidden', entry.ariaHidden);
      syncDialogStack();
      unlockDialogBackground();
      const previousFocus = previousFocusRef.current;
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, [portalRoot]);

  const className = ['app-modal', compact ? 'compact' : '', modalClassName].filter(Boolean).join(' ');
  const content = (
    <>
      <div className="app-modal-head">
        <div><span>{eyebrow}</span><strong>{title}</strong></div>
        <Button type="tertiary" theme="borderless" icon={<IconClose />} aria-label="关闭" title="关闭" onClick={onClose} disabled={busy} />
      </div>
      <div className="app-modal-body">{children}</div>
      <div className={['app-modal-actions', actionsClassName].filter(Boolean).join(' ')}>{actions}</div>
    </>
  );
  return createPortal(
    <div className="app-modal-backdrop" role="presentation">
      {onSubmit ? (
        <form
          ref={(element) => { dialogRef.current = element; }}
          className={className}
          role="dialog"
          aria-modal="true"
          aria-label={ariaLabel}
          tabIndex={-1}
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
        >
          {content}
        </form>
      ) : (
        <div ref={(element) => { dialogRef.current = element; }} className={className} role="dialog" aria-modal="true" aria-label={ariaLabel} tabIndex={-1}>{content}</div>
      )}
    </div>,
    portalRoot,
  );
}
