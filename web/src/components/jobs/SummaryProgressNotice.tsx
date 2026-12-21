import type { Schemas } from '../../api/client';
import { Button } from '../ui/Button';
import { Spinner } from '../ui/Spinner';
import { RetryStatusInline } from './RetryStatusInline';

interface SummaryProgressNoticeProps {
  status: 'queued' | 'running' | 'cancelling';
  queuePosition?: number | null;
  llmLoading?: boolean;
  retryInfo?: Schemas['RetryInfoOut'] | null;
  onCancel?: () => void;
  cancelBusy?: boolean;
  cancelDisabled?: boolean;
}

export function SummaryProgressNotice({
  status,
  queuePosition,
  llmLoading,
  retryInfo,
  onCancel,
  cancelBusy = false,
  cancelDisabled = false,
}: SummaryProgressNoticeProps) {
  const label =
    status === 'cancelling'
      ? '正在停止會議總結…'
      : status === 'queued'
        ? typeof queuePosition === 'number'
          ? `排隊中，前面還有 ${queuePosition} 個…`
          : '排隊中，等待產生會議總結…'
        : llmLoading
          ? '載入語言模型中（首次約 2–3 分鐘）…'
          : '正在產生會議總結…';

  const stopDisabled = status === 'cancelling' || cancelBusy || cancelDisabled;

  return (
    <div className="flex flex-col gap-2 w-full">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <Spinner label={label} />
        {onCancel ? (
          <Button
            variant="danger"
            size="sm"
            disabled={stopDisabled}
            onClick={onCancel}
          >
            {status === 'cancelling' || cancelBusy ? '停止中…' : '停止'}
          </Button>
        ) : null}
      </div>
      <RetryStatusInline retryInfo={retryInfo} isCancelling={status === 'cancelling'} />
    </div>
  );
}
