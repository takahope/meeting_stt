import { Badge, type BadgeTone } from './Badge';

export const JOB_STATUS_META: Record<string, { label: string; tone: BadgeTone; pulse?: boolean }> = {
  queued: { label: '排隊中', tone: 'neutral' },
  running: { label: '處理中', tone: 'primary', pulse: true },
  cancelling: { label: '停止中…', tone: 'warning', pulse: true },
  cancelled: { label: '已停止', tone: 'neutral' },
  llm_done: { label: '已完成', tone: 'success' },
  human_reviewed: { label: '已審閱定稿', tone: 'purple' },
  failed: { label: '失敗', tone: 'danger' },
  pending: { label: '待處理', tone: 'neutral' },
};

export function StatusBadge({ status }: { status: string }) {
  const meta = JOB_STATUS_META[status] ?? { label: status, tone: 'neutral' as BadgeTone };
  return (
    <Badge tone={meta.tone} dot pulse={meta.pulse}>
      {meta.label}
    </Badge>
  );
}
