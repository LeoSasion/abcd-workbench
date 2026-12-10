import type { ReactNode } from 'react';

export type WorkspaceContextSummaryItem = {
  label: string;
  value: ReactNode;
};

export function WorkspaceContextStrip({
  ariaLabel,
  children,
  className = '',
  summary,
}: {
  ariaLabel: string;
  children: ReactNode;
  className?: string;
  summary: WorkspaceContextSummaryItem[];
}) {
  const stripClassName = ['workspace-context-strip', className].filter(Boolean).join(' ');
  return (
    <div className={stripClassName}>
      <div className="workspace-context-primary">{children}</div>
      <dl className="workspace-context-summary" aria-label={ariaLabel}>
        {summary.map((item) => (
          <div key={item.label}>
            <dt>{item.label}</dt>
            <dd>{item.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
