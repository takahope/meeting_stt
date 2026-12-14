import { AlertTriangle, RotateCw } from 'lucide-react';
import type { Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { LLAMA_STATE_META, formatIdleRemaining, formatRssMb } from './llmHelpers';

export function LlamaServerStatusBox({
  status,
  compact = false,
  restartRequired = false,
  restarting = false,
  onRestart,
}: {
  status: Schemas['LlmProviderStatus'] | null | undefined;
  compact?: boolean;
  restartRequired?: boolean;
  restarting?: boolean;
  onRestart?: () => void;
}) {
  const stateKey = status?.state ?? 'stopped';
  const meta = LLAMA_STATE_META[stateKey] ?? { label: stateKey, tone: 'neutral' as const };
  const showRestartBanner = restartRequired && stateKey !== 'stopped';
  const isBusy = stateKey === 'busy';

  return (
    <div
      className={`rounded-md border border-border bg-canvas/70 ${
        compact ? 'p-3' : 'p-3.5'
      } flex flex-col gap-2`}
    >
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <span className="text-ui-xs font-medium text-text-muted">llama-server 即時狀態</span>
        <Badge tone={meta.tone} dot pulse={meta.pulse}>
          {meta.label}
        </Badge>
      </div>
      <div className="grid grid-cols-3 gap-2 text-ui-xs tabular-nums">
        <div className="flex flex-col gap-0.5">
          <span className="text-text-muted">Port</span>
          <span className="font-mono text-text-main">
            {status?.port != null ? status.port : '—'}
          </span>
        </div>
        <div className="flex flex-col gap-0.5">
          <span className="text-text-muted">記憶體（RSS）</span>
          <span className="font-mono text-text-main">{formatRssMb(status?.rss_mb)}</span>
        </div>
        <div className="flex flex-col gap-0.5">
          <span className="text-text-muted">閒置倒數</span>
          <span className="font-mono text-text-main">
            {status?.idle_remaining_sec != null
              ? `${formatIdleRemaining(status.idle_remaining_sec)} 後關閉`
              : '—'}
          </span>
        </div>
      </div>

      {showRestartBanner ? (
        <div
          role="status"
          className="mt-1 rounded-md border border-warning/40 bg-warning-soft/50 px-2.5 py-2 flex items-center justify-between gap-2 flex-wrap"
        >
          <div className="flex flex-col gap-0.5 min-w-0">
            <span className="text-ui-xs font-medium text-amber-text inline-flex items-center gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
              <span>啟動參數已更新，重啟 llama-server 後生效</span>
            </span>
            {isBusy ? (
              <span className="text-ui-xs text-text-muted">
                目前正在執行推論，請稍後再重啟
              </span>
            ) : null}
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={onRestart}
            disabled={isBusy || restarting || !onRestart}
          >
            <RotateCw className={`w-3.5 h-3.5 ${restarting ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>{restarting ? '重啟中…' : '立即重啟'}</span>
          </Button>
        </div>
      ) : null}
    </div>
  );
}
