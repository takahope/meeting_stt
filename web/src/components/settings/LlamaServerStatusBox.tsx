import type { Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { LLAMA_STATE_META, formatIdleRemaining, formatRssMb } from './llmHelpers';

export function LlamaServerStatusBox({
  status,
  compact = false,
}: {
  status: Schemas['LlmProviderStatus'] | null | undefined;
  compact?: boolean;
}) {
  const stateKey = status?.state ?? 'stopped';
  const meta = LLAMA_STATE_META[stateKey] ?? { label: stateKey, tone: 'neutral' as const };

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
    </div>
  );
}
