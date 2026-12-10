import { useEffect, useRef, useState } from 'react';

const waiting = new Map<Element, () => void>();
let observer: IntersectionObserver | undefined;

// One observer for the canvas; activated cards remain mounted when scrolled away.
export function useNearViewport(eager: boolean) {
  const ref = useRef<HTMLElement>(null);
  const [ready, setReady] = useState(eager);
  useEffect(() => {
    if (ready) return;
    if (eager || typeof IntersectionObserver === 'undefined') { setReady(true); return; }
    const element = ref.current;
    if (!element) return;
    observer ??= new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        waiting.get(entry.target)?.();
        waiting.delete(entry.target);
        observer?.unobserve(entry.target);
      }
    }, { rootMargin: '300px 0px' });
    waiting.set(element, () => setReady(true));
    observer.observe(element);
    return () => {
      observer?.unobserve(element);
      waiting.delete(element);
    };
  }, [eager, ready]);
  return { ref, ready: ready || eager };
}
