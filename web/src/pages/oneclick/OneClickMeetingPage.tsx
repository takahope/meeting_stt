import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import {
  computeJobProgressPercent,
  getJobDisplayName,
  isJobInProgress,
} from '../../components/oneclick/formatters';
import { ProcessingView } from '../../components/oneclick/ProcessingView';
import { ResultView } from '../../components/oneclick/ResultView';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

export function OneClickMeetingPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const originalTitleRef = useRef<string>(
    typeof document !== 'undefined' ? document.title : '會議記錄 — Meeting STT',
  );
  const wasInProgressRef = useRef(false);
  const notifiedJobIdRef = useRef<string | null>(null);
  const [active, setActive] = useState(false);

  useEffect(() => {
    wasInProgressRef.current = false;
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

  useEffect(() => {
    setActive(isJobInProgress(currentJob?.job_status));
  }, [currentJob?.job_status]);

  useEffect(() => {
    if (!currentJob || typeof document === 'undefined') return;
    const titleName = getJobDisplayName(currentJob);

    if (currentJob.job_status === 'llm_done' || currentJob.job_status === 'human_reviewed') {
      document.title = `✅ ${titleName}`;
    } else if (currentJob.job_status === 'failed') {
      document.title = `❌ ${titleName}`;
    } else {
      const pct = computeJobProgressPercent(currentJob);
      document.title = `⏳ ${pct}% ${titleName}`;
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
            isSuccess ? `會議記錄完成：${titleName}` : `會議記錄失敗：${titleName}`,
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
      <div className="px-8 py-12 max-w-[840px] mx-auto flex justify-center">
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

  if (currentJob.job_status === 'llm_done' || currentJob.job_status === 'human_reviewed') {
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
