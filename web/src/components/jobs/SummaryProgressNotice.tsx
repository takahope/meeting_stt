import { Spinner } from '../ui/Spinner';

interface SummaryProgressNoticeProps {
  status: 'queued' | 'running';
  queuePosition?: number | null;
  llmLoading?: boolean;
}

export function SummaryProgressNotice({
  status,
  queuePosition,
  llmLoading,
}: SummaryProgressNoticeProps) {
  const label =
    status === 'queued'
      ? typeof queuePosition === 'number'
        ? `排隊中，前面還有 ${queuePosition} 個…`
        : '排隊中，等待產生會議總結…'
      : llmLoading
        ? '載入語言模型中（首次約 2–3 分鐘）…'
        : '正在產生會議總結…';

  return <Spinner label={label} />;
}
