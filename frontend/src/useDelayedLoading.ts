import { useEffect, useState } from 'react';

/** Delay feedback, never the request. A changed task resets the delay. */
export function useDelayedLoading(task: unknown): boolean {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    setVisible(false);
    if (!task) return;
    const timer = window.setTimeout(() => setVisible(true), 1000);
    return () => window.clearTimeout(timer);
  }, [task]);
  return Boolean(task) && visible;
}
