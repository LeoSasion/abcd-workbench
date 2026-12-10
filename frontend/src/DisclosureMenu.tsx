import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

export function DisclosureMenu({ className = '', label, title, summary, children }: {
  className?: string;
  label: string;
  title: string;
  summary: ReactNode;
  children: ReactNode;
}) {
  const detailsRef = useRef<HTMLDetailsElement | null>(null);
  const summaryRef = useRef<HTMLElement | null>(null);
  const [open, setOpen] = useState(false);
  const close = (restoreFocus = false) => {
    if (detailsRef.current) detailsRef.current.open = false;
    setOpen(false);
    if (restoreFocus) summaryRef.current?.focus();
  };
  useEffect(() => {
    if (!open) return undefined;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !detailsRef.current?.contains(event.target)) close(true);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);
  return <details ref={detailsRef} className={className} onToggle={(event) => setOpen(event.currentTarget.open)} onKeyDown={(event) => {
    if (event.key === 'Escape' && detailsRef.current?.open) {
      event.preventDefault(); event.stopPropagation(); close(true);
    }
  }}>
    <summary ref={summaryRef} aria-label={label} aria-expanded={open} title={title}>{summary}</summary>
    <div onClick={(event) => {
      if (event.target instanceof Element && event.target.closest('button:not(:disabled)')) close(true);
    }}>
      {children}
    </div>
  </details>;
}
