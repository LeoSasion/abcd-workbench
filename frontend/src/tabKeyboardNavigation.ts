import type { KeyboardEvent } from 'react';

function handleRovingKey(event: KeyboardEvent<HTMLElement>, role: 'tab' | 'radio') {
  if (event.altKey || event.ctrlKey || event.metaKey) return;
  const current = event.target instanceof HTMLElement
    ? event.target.closest<HTMLElement>(`[role="${role}"]`)
    : null;
  if (!current || !event.currentTarget.contains(current)) return;
  const items = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
    `[role="${role}"]:not([disabled]):not([aria-disabled="true"])`,
  ));
  if (!items.length) return;
  const vertical = event.currentTarget.getAttribute('aria-orientation') === 'vertical';
  const backward = role === 'radio' ? ['ArrowLeft', 'ArrowUp'] : [vertical ? 'ArrowUp' : 'ArrowLeft'];
  const forward = role === 'radio' ? ['ArrowRight', 'ArrowDown'] : [vertical ? 'ArrowDown' : 'ArrowRight'];
  const index = Math.max(0, items.indexOf(current));
  let next: number | null = null;
  if (backward.includes(event.key)) next = (index - 1 + items.length) % items.length;
  else if (forward.includes(event.key)) next = (index + 1) % items.length;
  else if (event.key === 'Home') next = 0;
  else if (event.key === 'End') next = items.length - 1;
  if (next === null) return;
  event.preventDefault();
  items[next].focus();
  items[next].click();
}

export function handleTabListKeyDown(event: KeyboardEvent<HTMLElement>) {
  handleRovingKey(event, 'tab');
}

export function handleRadioGroupKeyDown(event: KeyboardEvent<HTMLElement>) {
  handleRovingKey(event, 'radio');
}
