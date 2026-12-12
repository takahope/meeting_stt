import type { ReactNode } from 'react';

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-md border border-dashed border-border bg-surface/50 p-8 text-center flex flex-col items-center gap-2">
      <p className="text-ui-md font-medium text-text-main">{title}</p>
      {description ? <p className="text-ui-sm text-text-muted max-w-md">{description}</p> : null}
      {action ? <div className="pt-2">{action}</div> : null}
    </div>
  );
}
