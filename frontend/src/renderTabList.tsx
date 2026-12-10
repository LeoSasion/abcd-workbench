import type { ReactNode } from 'react';
import { handleTabListKeyDown } from './tabKeyboardNavigation';

export function renderTabList<Key extends string>(
  prefix: string, name: string, items: ReadonlyArray<readonly [Key, ReactNode]>,
  active: Key, select: (key: Key) => void, className: string,
) {
  return (
    <div className={className} role="tablist" aria-label={name} onKeyDown={handleTabListKeyDown}>
      {items.map(([key, label]) => (
        <button key={key} id={`${prefix}-tab-${key}`} type="button" role="tab" aria-controls={`${prefix}-panel-${key}`}
          aria-selected={active === key} tabIndex={active === key ? 0 : -1}
          className={active === key ? 'active' : ''} onClick={() => select(key)}>{label}</button>
      ))}
    </div>
  );
}
