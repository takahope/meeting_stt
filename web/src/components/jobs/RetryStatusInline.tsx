import { useEffect, useState } from 'react';
import type { Schemas } from '../../api/client';

export type RetryInfo = Schemas['RetryInfoOut'];

interface RetryStatusInlineProps {
  retryInfo?: RetryInfo | null;
  isCancelling?: boolean;
  className?: string;
}

export function RetryStatusInline({
  retryInfo,
  isCancelling = false,
  className = '',
}: RetryStatusInlineProps) {
  const serverRetrySec =
    typeof retryInfo?.retry_in_sec === 'number' &&
    Number.isFinite(retryInfo.retry_in_sec) &&
    retryInfo.retry_in_sec > 0
      ? Math.ceil(retryInfo.retry_in_sec)
      : null;

  const [countdownSec, setCountdownSec] = useState<number | null>(serverRetrySec);

  useEffect(() => {
    if (isCancelling || serverRetrySec === null) {
      setCountdownSec(null);
      return;
    }
    setCountdownSec(serverRetrySec);
    const timer = window.setInterval(() => {
      setCountdownSec((prev) => (prev !== null && prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [isCancelling, retryInfo?.attempt, retryInfo?.max_attempts, serverRetrySec]);

  if (!isCancelling && !retryInfo) {
    return null;
  }

  return (
    <div className={`flex flex-col gap-1 text-ui-xs ${className}`}>
      <div className="flex flex-wrap items-center gap-2">
        {isCancelling ? (
          <span className="font-medium text-amber-text">正在停止…</span>
        ) : null}
        {retryInfo ? (
          <span className="font-mono text-text-main tabular-nums">
            第 {retryInfo.attempt}/{retryInfo.max_attempts} 次嘗試
          </span>
        ) : null}
        {!isCancelling && countdownSec !== null ? (
          <span className="font-mono text-amber-text tabular-nums">
            {countdownSec > 0 ? `${countdownSec} 秒後重試` : '即將重試…'}
          </span>
        ) : null}
      </div>
      {retryInfo?.last_error ? (
        <p className="text-danger break-words">上次失敗原因：{retryInfo.last_error}</p>
      ) : null}
    </div>
  );
}
