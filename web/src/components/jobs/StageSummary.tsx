import { Badge } from '../ui/Badge';
import { getStageLabel, isJobActive, parseStageProgress, type JobOut } from './jobFormatters';

function summarizeResultSummary(summary: Record<string, unknown> | null | undefined): string | null {
  if (!summary) return null;
  const parts: string[] = [];

  const segments = summary.segments as { used?: unknown; skipped?: unknown } | undefined;
  if (segments && typeof segments.used === 'number') {
    const skipped = typeof segments.skipped === 'number' && segments.skipped > 0 ? `（略過 ${segments.skipped}）` : '';
    parts.push(`${segments.used} 段${skipped}`);
  }

  const fusion = summary.fusion as { enabled?: unknown; fallbacks?: unknown } | undefined;
  if (fusion && typeof fusion.enabled === 'boolean') {
    if (fusion.enabled) {
      const fb = typeof fusion.fallbacks === 'number' && fusion.fallbacks > 0 ? `（退回 ${fusion.fallbacks}）` : '';
      parts.push(`融合校正${fb}`);
    } else {
      parts.push('未融合');
    }
  }

  if (typeof summary.summary === 'string') {
    if (summary.summary === 'ok') parts.push('總結已完成');
    else if (summary.summary === 'failed') parts.push('總結失敗');
    else if (summary.summary === 'skipped') parts.push('無總結');
  }

  return parts.length > 0 ? parts.join(' · ') : null;
}

export function StageSummary({ job }: { job: JobOut }) {
  if (isJobActive(job.job_status)) {
    const progress = parseStageProgress(job.stage_progress);
    const stageText = job.stage ? getStageLabel(job.stage) : null;
    return (
      <div className="flex flex-wrap items-center gap-1.5 text-ui-xs">
        {job.job_status === 'queued' && job.queue_position !== null && job.queue_position !== undefined ? (
          <span className="text-text-muted tabular-nums">佇列第 {job.queue_position + 1} 位</span>
        ) : null}
        {stageText ? (
          <span className="text-text-main font-medium tabular-nums">
            {stageText}
            {progress ? ` (${progress.done}/${progress.total})` : ''}
          </span>
        ) : job.job_status === 'running' ? (
          <span className="text-text-muted">準備處理中…</span>
        ) : null}
        {job.llm_loading ? <Badge tone="warning">載入 LLM 中</Badge> : null}
      </div>
    );
  }

  if (job.job_status === 'failed') {
    return (
      <span className="text-ui-xs text-danger line-clamp-1" title={job.error_message ?? '處理失敗'}>
        {job.error_message || '處理失敗'}
      </span>
    );
  }

  const summaryText = summarizeResultSummary(job.result_summary);
  if (summaryText) {
    return <span className="text-ui-xs text-text-muted tabular-nums">{summaryText}</span>;
  }

  return <span className="text-ui-xs text-text-muted">—</span>;
}
