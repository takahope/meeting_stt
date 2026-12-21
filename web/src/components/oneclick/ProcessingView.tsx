import { AlertCircle, Bell, Check, Download, Hourglass, Info, RotateCcw } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { useCancelJob } from '../../hooks/useCancelJob';
import { RetryStatusInline } from '../jobs/RetryStatusInline';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { StatusBadge } from '../ui/StatusBadge';
import {
  computeJobProgressPercent,
  downloadJobFile,
  formatDuration,
  formatElapsed,
  formatStageProgressText,
  getJobDisplayName,
  getStageSequenceForJob,
  isJobInProgress,
  parseStageProgress,
  STAGE_LABELS,
  type JobOut,
} from './formatters';

interface ProcessingViewProps {
  job: JobOut;
  onRetry: () => void;
  retrying: boolean;
}

function computeElapsedSeconds(job: JobOut, nowMs: number): number | null {
  const startIso = job.started_at ?? job.stage_started_at;
  if (!startIso) return null;
  const startMs = Date.parse(startIso);
  if (Number.isNaN(startMs)) return null;
  if (job.job_status === 'failed' && job.finished_at) {
    const endMs = Date.parse(job.finished_at);
    if (!Number.isNaN(endMs)) {
      return Math.max(0, Math.floor((endMs - startMs) / 1000));
    }
  }
  return Math.max(0, Math.floor((nowMs - startMs) / 1000));
}

export function ProcessingView({ job, onRetry, retrying }: ProcessingViewProps) {
  const cancelJob = useCancelJob();
  const { pushToast } = useToast();
  const inProgress = isJobInProgress(job.job_status);
  const isCancelling = job.job_status === 'cancelling';
  const isCancelled = job.job_status === 'cancelled';
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const [downloadingKind, setDownloadingKind] = useState<string | null>(null);
  const availableSet = useMemo(() => new Set(job.available_files ?? []), [job.available_files]);

  useEffect(() => {
    setNowMs(Date.now());
    if (!inProgress) return;
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(timer);
  }, [inProgress, job.started_at, job.stage_started_at]);

  const titleName = getJobDisplayName(job);
  const elapsedSec = computeElapsedSeconds(job, nowMs);
  const progressPct = computeJobProgressPercent(job);
  const stageProgress = parseStageProgress(job.stage_progress);
  const stageProgressText = formatStageProgressText(job.stage, stageProgress);
  const stages = getStageSequenceForJob(job);
  const activeStageIndex = job.stage ? stages.findIndex((s) => s.key === job.stage) : -1;
  const isFailed = job.job_status === 'failed';
  const isQueued = job.job_status === 'queued';

  const handleDownload = async (kind: 'transcript' | 'srt', suffix: string) => {
    if (downloadingKind) return;
    setDownloadingKind(kind);
    try {
      const stem = job.output_stem || titleName || job.job_id;
      await downloadJobFile(job.job_id, kind, `${stem}${suffix}`);
    } catch (err) {
      pushToast({
        variant: 'error',
        title: err instanceof ApiError ? err.detail : '下載失敗，請稍後再試',
      });
    } finally {
      setDownloadingKind(null);
    }
  };

  return (
    /* flex-1 so the flex-col main can fill its height; items-center+justify-center for vertical centring */
    <div className="flex-1 flex items-center justify-center px-8 py-12">
      <div className="w-full max-w-[840px] flex flex-col gap-6">
        {/* 眉標與標題 */}
        <div className="flex items-end justify-between">
          <div className="flex flex-col gap-1">
            {inProgress ? (
              <span className="text-ui-sm text-text-muted">
                {isCancelling ? '正在停止會議處理' : '正在處理會議錄音'}
              </span>
            ) : null}
            <div className="flex items-center gap-3 flex-wrap">
              <h1 className="font-headline text-page-title text-text-main">{titleName}</h1>
              {!inProgress || isCancelling ? <StatusBadge status={job.job_status} /> : null}
            </div>
          </div>

          <div className="flex items-center gap-5 text-ui-sm text-text-muted tabular-nums">
            <span>
              錄音長度{' '}
              <strong className="font-mono text-text-main">{formatDuration(job.audio_duration_sec)}</strong>
            </span>
            <span>
              已經過時間{' '}
              <strong className="font-mono text-primary-accent">{formatElapsed(elapsedSec)}</strong>
            </span>
          </div>
        </div>

        <section
          className="rounded-lg bg-surface border border-border p-6 flex flex-col gap-6"
          aria-label="處理步驟"
        >
          {/* 階段步驟條（停用說話者辨識時為四步驟） */}
          <ol className={`grid ${stages.length === 4 ? 'grid-cols-4' : 'grid-cols-5'} gap-3`}>
            {stages.map((step, idx) => {
              let stepState: 'done' | 'active' | 'failed' | 'pending' = 'pending';
              if (isFailed) {
                if (activeStageIndex >= 0) {
                  if (idx < activeStageIndex) stepState = 'done';
                  else if (idx === activeStageIndex) stepState = 'failed';
                }
              } else if (inProgress && !isQueued && activeStageIndex >= 0) {
                if (idx < activeStageIndex) stepState = 'done';
                else if (idx === activeStageIndex) stepState = 'active';
              }

              // The connector after step idx leads TO step idx+1; colour by next step's state.
              const nextIdx = idx + 1;
              const nextState = (() => {
                if (nextIdx >= stages.length) return 'pending' as const;
                if (isFailed) {
                  if (activeStageIndex >= 0) {
                    if (nextIdx < activeStageIndex) return 'done' as const;
                    if (nextIdx === activeStageIndex) return 'failed' as const;
                  }
                  return 'pending' as const;
                } else if (inProgress && !isQueued && activeStageIndex >= 0) {
                  if (nextIdx < activeStageIndex) return 'done' as const;
                  if (nextIdx === activeStageIndex) return 'active' as const;
                }
                return 'pending' as const;
              })();
              const connectorCls =
                nextState === 'done'
                  ? 'bg-success'
                  : nextState === 'active'
                    ? 'bg-primary-accent'
                    : nextState === 'failed'
                      ? 'bg-danger'
                      : 'bg-border';

              return (
                <li key={step.key} className="flex flex-col gap-2">
                  <div className="flex items-center gap-2">
                    {stepState === 'done' ? (
                      <span
                        aria-label={`${step.label}：已完成`}
                        className="w-6 h-6 rounded-full bg-success-soft text-success border border-success/40 flex items-center justify-center text-ui-xs font-semibold shrink-0"
                      >
                        <Check className="w-3.5 h-3.5" aria-hidden="true" />
                      </span>
                    ) : stepState === 'active' ? (
                      <span
                        aria-label={`${step.label}：進行中`}
                        className="w-6 h-6 rounded-full bg-primary-soft text-primary-accent border border-primary-accent flex items-center justify-center shrink-0"
                      >
                        <span className="w-2 h-2 rounded-full bg-primary-accent animate-pulse" />
                      </span>
                    ) : stepState === 'failed' ? (
                      <span
                        aria-label={`${step.label}：失敗`}
                        className="w-6 h-6 rounded-full bg-danger-soft text-danger border border-danger/50 flex items-center justify-center text-ui-xs font-semibold shrink-0"
                      >
                        !
                      </span>
                    ) : (
                      <span
                        aria-label={`${step.label}：等待中`}
                        className="w-6 h-6 rounded-full bg-canvas text-text-muted border border-border flex items-center justify-center text-ui-xs font-mono shrink-0"
                      >
                        {idx + 1}
                      </span>
                    )}
                    {idx < stages.length - 1 ? (
                      <div className={`flex-1 h-0.5 ${connectorCls}`} aria-hidden="true" />
                    ) : null}
                  </div>

                  <span
                    className={`text-ui-sm ${
                      stepState === 'active'
                        ? 'font-semibold text-primary-accent'
                        : stepState === 'done'
                          ? 'font-medium text-text-main'
                          : stepState === 'failed'
                            ? 'font-semibold text-danger'
                            : 'text-text-muted'
                    }`}
                  >
                    {step.label}
                  </span>

                  <span
                    className={`text-ui-xs tabular-nums ${
                      stepState === 'done'
                        ? 'text-success'
                        : stepState === 'active'
                          ? 'text-primary-accent'
                          : stepState === 'failed'
                            ? 'text-danger'
                            : 'text-text-muted'
                    }`}
                  >
                    {stepState === 'done'
                      ? '已完成'
                      : stepState === 'active'
                        ? stageProgress
                          ? `進行中 · ${stageProgress.done}/${stageProgress.total} 批`
                          : '進行中'
                        : stepState === 'failed'
                          ? '失敗'
                          : '等待中'}
                  </span>
                </li>
              );
            })}
          </ol>

          {/* 排隊位置提示 */}
          {isQueued ? (
            <div
              role="status"
              className="rounded-md bg-canvas border border-border px-4 py-3 flex items-center gap-2.5 text-ui-sm text-text-main tabular-nums"
            >
              <Hourglass className="w-4 h-4 text-text-muted shrink-0" aria-hidden="true" />
              <span>
                {typeof job.queue_position === 'number'
                  ? job.queue_position === 0
                    ? '排隊中，前面還有 0 個（即將開始）'
                    : `排隊中，前面還有 ${job.queue_position} 個`
                  : '排隊中，等待開始處理'}
              </span>
            </div>
          ) : null}

          {/* 進度條與階段摘要 */}
          {inProgress ? (
            <div className="flex flex-col gap-2.5 pt-2 border-t border-border">
              <div className="flex items-center justify-between text-ui-sm tabular-nums gap-4 flex-wrap">
                <span className="text-text-main font-medium">
                  {isCancelling
                    ? '正在停止處理…'
                    : isQueued
                      ? '任務已排入佇列'
                      : stageProgressText
                        ? `${STAGE_LABELS[job.stage ?? ''] ?? job.stage}（${stageProgressText}）`
                        : job.stage
                          ? `正在執行：${STAGE_LABELS[job.stage] ?? job.stage}`
                          : '準備開始處理…'}
                </span>
                <div className="flex items-center gap-3">
                  <span className="font-mono text-primary-accent font-semibold">{progressPct}%</span>
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={isCancelling || cancelJob.isCancellingTarget(job.job_id, 'job')}
                    onClick={() =>
                      cancelJob.requestCancel({
                        jobId: job.job_id,
                        kind: 'job',
                        status: job.job_status,
                        title: titleName,
                      })
                    }
                  >
                    {isCancelling || cancelJob.isCancellingTarget(job.job_id, 'job')
                      ? '停止中…'
                      : '停止'}
                  </Button>
                </div>
              </div>
              <div
                role="progressbar"
                aria-valuenow={progressPct}
                aria-valuemin={0}
                aria-valuemax={100}
                className="w-full h-2.5 bg-canvas rounded-full overflow-hidden border border-border"
              >
                <div
                  className="h-full bg-primary transition-all duration-300"
                  style={{ width: `${progressPct}%` }}
                />
              </div>
              <RetryStatusInline retryInfo={job.retry_info} isCancelling={isCancelling} />
            </div>
          ) : null}

          {/* 非進行中且非失敗／非已停止（如 pending）：中性說明區塊 */}
          {!inProgress && !isFailed && !isCancelled ? (
            <div
              role="status"
              className="rounded-md bg-canvas border border-border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
            >
              <div className="flex items-start gap-2.5 min-w-0">
                <Info className="w-5 h-5 text-text-muted shrink-0 mt-0.5" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-ui-sm font-medium text-text-main">
                    此任務尚未完成或已中斷，可前往工作台檢視或刪除
                  </p>
                </div>
              </div>
              <Link
                to={`/studio/jobs/${encodeURIComponent(job.job_id)}`}
                className="h-9 px-3.5 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-sm font-medium inline-flex items-center gap-1.5 transition-colors shrink-0"
              >
                <span>前往工作台檢視</span>
              </Link>
            </div>
          ) : null}

          {/* 已停止中性狀態卡 */}
          {isCancelled ? (
            <div
              role="status"
              aria-label="任務已停止"
              className="rounded-md bg-canvas border border-border p-4 flex flex-col gap-4"
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="flex items-start gap-2.5 min-w-0">
                  <Info className="w-5 h-5 text-text-muted shrink-0 mt-0.5" aria-hidden="true" />
                  <div className="min-w-0">
                    <p className="text-ui-sm font-semibold text-text-main">任務已停止</p>
                    <p className="text-ui-sm text-text-muted mt-0.5 break-words">
                      {job.error_message || '已手動停止本次處理，未完成的步驟不會自動重送。'}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0 flex-wrap">
                  <Link
                    to={`/studio/jobs/${encodeURIComponent(job.job_id)}`}
                    className="h-9 px-3.5 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-sm font-medium inline-flex items-center gap-1.5 transition-colors"
                  >
                    <span>前往工作台檢視</span>
                  </Link>
                  <Button
                    variant="primary"
                    onClick={onRetry}
                    disabled={retrying}
                  >
                    <RotateCcw className="w-4 h-4" aria-hidden="true" />
                    <span>{retrying ? '重新送出中…' : '重新執行'}</span>
                  </Button>
                </div>
              </div>
              {availableSet.has('transcript') || availableSet.has('srt') ? (
                <div className="flex items-center gap-2 pt-3 border-t border-border flex-wrap">
                  <span className="text-ui-xs text-text-muted mr-1">已保留產物：</span>
                  {availableSet.has('transcript') ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={downloadingKind !== null}
                      onClick={() => void handleDownload('transcript', '_transcript.md')}
                    >
                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>下載逐字稿 (.md)</span>
                    </Button>
                  ) : null}
                  {availableSet.has('srt') ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={downloadingKind !== null}
                      onClick={() => void handleDownload('srt', '.srt')}
                    >
                      <Download className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>下載字幕 (.srt)</span>
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          {/* 模型冷啟動提示 — 設計稿為低調灰色樣式 */}
          {job.llm_loading && inProgress ? (
            <div
              role="status"
              className="rounded-md bg-canvas/60 border border-border px-3.5 py-2.5 flex items-center gap-2.5 text-ui-xs text-text-muted"
            >
              <Hourglass className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>載入語言模型中（首次約 2–3 分鐘）</span>
            </div>
          ) : null}

          {/* 失敗原因與重試 */}
          {isFailed ? (
            <div
              role="alert"
              className="rounded-md bg-danger-soft border border-danger/40 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
            >
              <div className="flex items-start gap-2.5 min-w-0">
                <AlertCircle className="w-5 h-5 text-danger shrink-0 mt-0.5" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="text-ui-sm font-semibold text-danger">處理失敗</p>
                  <p className="text-ui-sm text-text-main mt-0.5 break-words">
                    {job.error_message || '發生未知錯誤，請重試'}
                  </p>
                </div>
              </div>
              <Button
                variant="primary"
                onClick={onRetry}
                disabled={retrying}
                className="shrink-0"
              >
                <RotateCcw className="w-4 h-4" aria-hidden="true" />
                <span>{retrying ? '重新送出中…' : '重試'}</span>
              </Button>
            </div>
          ) : null}
        </section>

        {inProgress ? (
          <div className="flex items-center justify-center gap-2 text-ui-sm text-text-muted">
            <Bell className="w-4 h-4" aria-hidden="true" />
            <span>可以關閉此分頁，完成時會通知你</span>
          </div>
        ) : null}
      </div>
      <ConfirmDialog {...cancelJob.confirmDialogProps} />
    </div>
  );
}
