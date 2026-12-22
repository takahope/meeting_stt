import { CheckCircle2, Play, XCircle } from 'lucide-react';
import { Button } from '../ui/Button';
import { LocalityBadge } from './LocalityBadge';

export interface ModelTestResult {
  ok: boolean;
  latencyMs: number;
  message: string;
  summary?: string | null;
  error?: string | null;
  locality?: string | null;
}

interface ModelTestSectionProps {
  testing: boolean;
  disabled?: boolean;
  onTest: () => void;
  result: ModelTestResult | null;
}

export function ModelTestSection({
  testing,
  disabled = false,
  onTest,
  result,
}: ModelTestSectionProps) {
  return (
    <div className="pt-1 flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <Button
          variant="secondary"
          size="sm"
          onClick={onTest}
          disabled={testing || disabled}
        >
          <Play className="w-3.5 h-3.5" aria-hidden="true" />
          <span>{testing ? '測試中…' : '測試模型'}</span>
        </Button>
        {result ? (
          <div className="flex items-center gap-2 text-ui-xs tabular-nums">
            <span className="font-mono text-text-muted">
              {Math.round(result.latencyMs)} ms
            </span>
            {result.locality === 'local' || result.locality === 'cloud' ? (
              <LocalityBadge locality={result.locality} />
            ) : null}
          </div>
        ) : null}
      </div>

      {result ? (
        <div
          role="status"
          className={`rounded-md border px-3 py-2 text-ui-xs flex items-start gap-2 ${
            result.ok
              ? 'border-success/40 bg-success-soft/50 text-success'
              : 'border-danger/40 bg-danger-soft/50 text-danger'
          }`}
        >
          {result.ok ? (
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          ) : (
            <XCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          )}
          <div className="min-w-0 flex-1 break-words">
            <p>{result.ok ? result.message : result.error || result.message || '模型測試失敗'}</p>
            {result.summary ? (
              <p className="mt-1 font-mono opacity-80">{result.summary}</p>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
