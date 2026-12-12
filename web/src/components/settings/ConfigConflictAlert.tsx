import { AlertTriangle, RefreshCw } from 'lucide-react';
import { Button } from '../ui/Button';

export function ConfigConflictAlert({
  detail,
  onReload,
  reloading = false,
}: {
  detail: string;
  onReload: () => void;
  reloading?: boolean;
}) {
  return (
    <div
      role="alert"
      className="rounded-md border border-danger/60 bg-danger-soft px-4 py-3 flex items-start justify-between gap-4"
    >
      <div className="flex items-start gap-2.5 min-w-0">
        <AlertTriangle className="w-4 h-4 text-danger mt-0.5 shrink-0" aria-hidden="true" />
        <div className="flex flex-col gap-1 min-w-0">
          <p className="text-ui-sm font-semibold text-danger">
            設定檔衝突或無法解析（HTTP 409），已停止寫入以免覆蓋
          </p>
          <p className="text-ui-sm text-text-main break-words">{detail}</p>
          <p className="text-ui-xs text-text-muted">
            請手動修正設定檔後重新載入，系統不會自動重試覆寫。
          </p>
        </div>
      </div>
      <Button
        variant="secondary"
        size="sm"
        onClick={onReload}
        disabled={reloading}
        className="shrink-0"
      >
        <RefreshCw className={`w-3.5 h-3.5 ${reloading ? 'animate-spin' : ''}`} aria-hidden="true" />
        <span>重新載入</span>
      </Button>
    </div>
  );
}
