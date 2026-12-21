import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Download, SlidersHorizontal } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { isSummaryActive } from '../../components/jobs/jobFormatters';
import {
  computeJobProgressPercent,
  downloadJobFile,
  getJobDisplayName,
  isJobInProgress,
} from '../../components/oneclick/formatters';
import { ProcessingView } from '../../components/oneclick/ProcessingView';
import { ResultView } from '../../components/oneclick/ResultView';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';
import { useOneClickHeaderCtx } from '../../layouts/OneClickLayout';

// ─── Download types (shared between header and body) ───────────────────────
export type DownloadKind = 'transcript_docx' | 'transcript' | 'srt';

export const DOWNLOAD_ITEMS: Array<{ kind: DownloadKind; label: string; suffix: string }> = [
  { kind: 'transcript_docx', label: 'Word (.docx)', suffix: '_transcript.docx' },
  { kind: 'transcript', label: 'Markdown', suffix: '_transcript.md' },
  { kind: 'srt', label: 'SRT', suffix: '.srt' },
];

// ─── Page-specific header components ──────────────────────────────────────
function ProcessingPageHeader({ job }: { job: Schemas['JobOut'] | null }) {
  return (
    <>
      <Link
        to="/"
        className="flex items-center gap-1 text-ui-sm text-text-muted hover:text-text-main"
      >
        <ArrowLeft className="w-4 h-4" aria-hidden="true" />
        <span>會議轉錄</span>
      </Link>
      <div className="flex items-center gap-4">
        {job ? (
          job.job_status === 'failed' ? (
            <span className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-danger-soft border border-danger/30 text-ui-sm text-danger">
              <span className="w-2 h-2 rounded-full bg-danger" aria-hidden="true" />
              <span>處理失敗</span>
            </span>
          ) : job.job_status === 'cancelling' ? (
            <StatusBadge status="cancelling" />
          ) : isJobInProgress(job.job_status) ? (
            <span className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary-soft border border-primary/30 text-ui-sm text-primary-accent">
              <span className="w-2 h-2 rounded-full bg-primary-accent animate-pulse" aria-hidden="true" />
              <span>處理中</span>
            </span>
          ) : (
            <StatusBadge status={job.job_status} />
          )
        ) : null}
        <Link
          to="/studio"
          className="h-9 px-3.5 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-sm font-medium inline-flex items-center gap-1.5 transition-colors"
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
          <span>工作台</span>
        </Link>
      </div>
    </>
  );
}

interface ResultPageHeaderProps {
  job: Schemas['JobOut'];
  availableSet: Set<string>;
  downloadingKind: DownloadKind | null;
  onDownload: (kind: DownloadKind, suffix: string) => void;
}

function ResultPageHeader({
  job,
  availableSet,
  downloadingKind,
  onDownload,
}: ResultPageHeaderProps) {
  const titleName = getJobDisplayName(job);
  return (
    <>
      <div className="flex items-center gap-3 min-w-0">
        <Link
          to="/"
          className="text-text-muted hover:text-text-main flex items-center gap-1 text-ui-sm shrink-0"
        >
          <ArrowLeft className="w-4 h-4" aria-hidden="true" />
          <span>會議轉錄</span>
        </Link>
        <span className="text-border" aria-hidden="true">
          /
        </span>
        <h1 className="font-headline text-ui-title text-text-main truncate">{titleName}</h1>
        {job.job_status === 'human_reviewed' ? (
          <span className="px-2 py-0.5 rounded bg-purple-soft text-purple border border-purple/30 text-ui-xs font-medium shrink-0">
            已審閱
          </span>
        ) : (
          <span className="px-2 py-0.5 rounded bg-success-soft text-success border border-success/30 text-ui-xs font-medium shrink-0">
            已完成
          </span>
        )}
      </div>
      <div className="flex items-center gap-2 shrink-0 flex-wrap">
        {DOWNLOAD_ITEMS.map((item) => {
          const enabled = availableSet.has(item.kind);
          return (
            <Button
              key={item.kind}
              variant="secondary"
              size="md"
              disabled={!enabled || downloadingKind !== null}
              onClick={() => onDownload(item.kind, item.suffix)}
            >
              <Download className="w-4 h-4" aria-hidden="true" />
              <span>{item.label}</span>
            </Button>
          );
        })}
        <Link
          to="/studio"
          className="h-8 px-3 rounded-md border border-border bg-canvas hover:bg-surface-hover text-text-muted hover:text-text-main text-ui-sm inline-flex items-center gap-1.5 transition-colors ml-1"
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
          <span>工作台</span>
        </Link>
      </div>
    </>
  );
}

// ─── Page ─────────────────────────────────────────────────────────────────
export function OneClickMeetingPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const { setPageHeader } = useOneClickHeaderCtx();
  const originalTitleRef = useRef<string>(
    typeof document !== 'undefined' ? document.title : '會議轉錄 — Meeting STT',
  );
  const wasInProgressRef = useRef(false);
  const prevJobSummaryRef = useRef<{
    jobId: string;
    hadSummary: boolean;
    summaryStatus: Schemas['JobOut']['summary_status'];
  } | null>(null);
  const notifiedJobIdRef = useRef<string | null>(null);
  const [active, setActive] = useState(false);
  const [downloadingKind, setDownloadingKind] = useState<DownloadKind | null>(null);

  useEffect(() => {
    wasInProgressRef.current = false;
    prevJobSummaryRef.current = null;
    notifiedJobIdRef.current = null;
    setActive(false);
  }, [id]);

  useEffect(() => {
    const savedTitle = originalTitleRef.current;
    return () => {
      if (typeof document !== 'undefined') {
        document.title = savedTitle;
      }
    };
  }, []);

  const pollInterval = useSmartPollInterval(active);

  const jobQuery = useQuery({
    queryKey: ['job', id],
    queryFn: () => apiRequest<Schemas['JobOut']>(`/api/v1/jobs/${encodeURIComponent(id ?? '')}`),
    enabled: Boolean(id),
    refetchInterval: pollInterval,
  });

  const currentJob = jobQuery.data;
  const isSummarizing = isSummaryActive(currentJob?.summary_status);

  useEffect(() => {
    setActive(isJobInProgress(currentJob?.job_status) || isSummarizing);
  }, [currentJob?.job_status, isSummarizing]);

  // ── Page header ──────────────────────────────────────────────────────────
  const availableSet = useMemo(
    () => new Set(currentJob?.available_files ?? []),
    [currentJob?.available_files],
  );

  useEffect(() => {
    if (!currentJob) return;
    const hadSummary = availableSet.has('summary');
    const currentStatus = currentJob.summary_status ?? null;
    const prev = prevJobSummaryRef.current;
    if (!prev || prev.jobId !== currentJob.job_id) {
      prevJobSummaryRef.current = {
        jobId: currentJob.job_id,
        hadSummary,
        summaryStatus: currentStatus,
      };
      return;
    }
    const firstSummaryAppeared = !prev.hadSummary && hadSummary;
    const resummarizeFinished =
      isSummaryActive(prev.summaryStatus) && currentStatus === null && hadSummary;
    if (firstSummaryAppeared || resummarizeFinished) {
      prevJobSummaryRef.current = {
        jobId: currentJob.job_id,
        hadSummary: true,
        summaryStatus: currentStatus,
      };
      void queryClient.invalidateQueries({
        queryKey: ['job-file', currentJob.job_id, 'summary'],
      });
      pushToast({ variant: 'success', title: '會議總結已產生' });
      return;
    }
    if (prev.hadSummary !== hadSummary || prev.summaryStatus !== currentStatus) {
      prevJobSummaryRef.current = {
        jobId: currentJob.job_id,
        hadSummary,
        summaryStatus: currentStatus,
      };
    }
  }, [currentJob, availableSet, queryClient, pushToast]);

  const handleDownload = async (kind: DownloadKind, suffix: string) => {
    if (downloadingKind || !currentJob) return;
    setDownloadingKind(kind);
    try {
      const baseStem = currentJob.output_stem || getJobDisplayName(currentJob) || currentJob.job_id;
      await downloadJobFile(currentJob.job_id, kind, `${baseStem}${suffix}`);
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail : '下載失敗，請稍後再試';
      pushToast({ variant: 'error', title: detail });
    } finally {
      setDownloadingKind(null);
    }
  };

  const isResultPage =
    currentJob?.job_status === 'llm_done' || currentJob?.job_status === 'human_reviewed';

  // Update the layout header whenever the job state or download state changes.
  // Single effect with no cleanup so the header is overwritten (not nulled) on rerenders.
  useEffect(() => {
    if (isResultPage && currentJob) {
      setPageHeader(
        <ResultPageHeader
          job={currentJob}
          availableSet={availableSet}
          downloadingKind={downloadingKind}
          onDownload={(kind, suffix) => void handleDownload(kind, suffix)}
        />,
      );
    } else {
      setPageHeader(<ProcessingPageHeader job={currentJob ?? null} />);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentJob, availableSet, downloadingKind, isResultPage]);

  // Clear the custom header when navigating away from this page.
  useEffect(() => {
    return () => setPageHeader(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── Document title + notifications ──────────────────────────────────────
  useEffect(() => {
    if (!currentJob || typeof document === 'undefined') return;
    const titleName = getJobDisplayName(currentJob);

    if (currentJob.job_status === 'llm_done' || currentJob.job_status === 'human_reviewed') {
      document.title = `✅ ${titleName}`;
    } else if (currentJob.job_status === 'failed') {
      document.title = `❌ ${titleName}`;
    } else if (isJobInProgress(currentJob.job_status)) {
      const pct = computeJobProgressPercent(currentJob);
      document.title = `⏳ ${pct}% ${titleName}`;
    } else {
      document.title = titleName;
    }

    if (isJobInProgress(currentJob.job_status)) {
      wasInProgressRef.current = true;
      return;
    }

    const isSuccess =
      currentJob.job_status === 'llm_done' || currentJob.job_status === 'human_reviewed';
    const isTerminal = isSuccess || currentJob.job_status === 'failed';

    if (
      isTerminal &&
      wasInProgressRef.current &&
      notifiedJobIdRef.current !== currentJob.job_id
    ) {
      notifiedJobIdRef.current = currentJob.job_id;
      if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
        try {
          new Notification(
            isSuccess ? `會議轉錄完成：${titleName}` : `會議轉錄失敗：${titleName}`,
            {
              body: isSuccess
                ? '總結與逐字稿已就緒，點擊即可查看。'
                : currentJob.error_message || '處理失敗，請返回頁面重試。',
            },
          );
        } catch {
          // 忽略瀏覽器通知例外
        }
      }
    }
  }, [currentJob]);

  const rerunMutation = useMutation({
    mutationFn: () =>
      apiRequest<Schemas['CreateJobAcceptedResponse']>(
        `/api/v1/jobs/${encodeURIComponent(id ?? '')}/rerun`,
        { method: 'POST' },
      ),
    onSuccess: (res) => {
      navigate(`/m/${encodeURIComponent(res.job_id)}`);
    },
  });

  if (jobQuery.isLoading && !currentJob) {
    return (
      <div className="flex-1 flex items-center justify-center px-8 py-12">
        <Spinner label="載入會議資訊中…" />
      </div>
    );
  }

  if (jobQuery.isError || !currentJob) {
    return (
      <div className="px-8 py-12 max-w-[840px] mx-auto">
        <EmptyState
          title="找不到會議任務"
          description="任務可能已被移除，或目前無法連線至本機服務。"
          action={
            <Link
              to="/"
              className="inline-flex items-center gap-1.5 text-ui-sm text-primary-accent hover:underline"
            >
              <ArrowLeft className="w-4 h-4" aria-hidden="true" />
              <span>回到首頁</span>
            </Link>
          }
        />
      </div>
    );
  }

  if (isResultPage) {
    return <ResultView job={currentJob} />;
  }

  return (
    <ProcessingView
      job={currentJob}
      onRetry={() => {
        if (!rerunMutation.isPending) {
          rerunMutation.mutate();
        }
      }}
      retrying={rerunMutation.isPending}
    />
  );
}
