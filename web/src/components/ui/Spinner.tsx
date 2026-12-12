import { Loader2 } from 'lucide-react';

export function Spinner({ label = '載入中…', className = '' }: { label?: string; className?: string }) {
  return (
    <div className={`inline-flex items-center gap-2 text-text-muted text-ui-sm ${className}`} role="status">
      <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}
