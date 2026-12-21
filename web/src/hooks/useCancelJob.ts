import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { ApiError, apiRequest, type Schemas } from '../api/client';
import { useToast } from '../context/ToastContext';

export type CancelTargetKind = 'job' | 'summarize';

export interface CancelTarget {
  jobId: string;
  kind: CancelTargetKind;
  status?: string | null;
  title?: string;
}

export function useCancelJob() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [confirmTarget, setConfirmTarget] = useState<CancelTarget | null>(null);
  const [pendingKey, setPendingKey] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: async (target: CancelTarget) => {
      const path =
        target.kind === 'summarize'
          ? `/api/v1/jobs/${encodeURIComponent(target.jobId)}/summarize/cancel`
          : `/api/v1/jobs/${encodeURIComponent(target.jobId)}/cancel`;
      return apiRequest<
        Schemas['CancelSummarizeResponse'] | Schemas['CancelJobResponse'] | Record<string, unknown>
      >(path, {
        method: 'POST',
        silentStatuses: [409],
      });
    },
    onMutate: (target) => {
      setPendingKey(`${target.kind}:${target.jobId}`);
    },
    onSuccess: async (_data, target) => {
      setConfirmTarget(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', target.jobId] }),
        queryClient.invalidateQueries({ queryKey: ['jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['oneclick-jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['system-status'] }),
        queryClient.invalidateQueries({ queryKey: ['system', 'status'] }),
      ]);
    },
    onError: async (err, target) => {
      setConfirmTarget(null);
      if (err instanceof ApiError && err.status === 409) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ['job', target.jobId] }),
          queryClient.invalidateQueries({ queryKey: ['job-file', target.jobId] }),
          queryClient.invalidateQueries({ queryKey: ['jobs'] }),
          queryClient.invalidateQueries({ queryKey: ['oneclick-jobs'] }),
          queryClient.invalidateQueries({ queryKey: ['system-status'] }),
          queryClient.invalidateQueries({ queryKey: ['system', 'status'] }),
        ]);
        pushToast({
          variant: 'info',
          title:
            err.detail ||
            (target.kind === 'summarize' ? '會議總結已完成' : '任務已完成'),
        });
        return;
      }
      pushToast({
        variant: 'error',
        title: err instanceof ApiError ? err.detail : '停止任務失敗',
      });
    },
    onSettled: () => {
      setPendingKey(null);
    },
  });

  const requestCancel = useCallback(
    (target: CancelTarget) => {
      if (mutation.isPending || target.status === 'cancelling') {
        return;
      }
      if (target.status === 'queued') {
        mutation.mutate(target);
        return;
      }
      setConfirmTarget(target);
    },
    [mutation],
  );

  const isCancellingTarget = useCallback(
    (jobId: string, kind: CancelTargetKind = 'summarize') =>
      pendingKey === `${kind}:${jobId}` && mutation.isPending,
    [mutation.isPending, pendingKey],
  );

  const confirmDialogProps = {
    open: confirmTarget !== null,
    title:
      confirmTarget?.kind === 'summarize' ? '停止產生會議總結' : '停止處理任務',
    description:
      confirmTarget?.kind === 'summarize'
        ? '確定要立即停止目前的會議總結產生嗎？既有逐字稿、字幕與舊版總結會完整保留，已停止的總結可之後再手動重新產生。'
        : `確定要立即停止「${confirmTarget?.title || confirmTarget?.jobId || ''}」嗎？系統會中止目前執行並釋放排隊佇列。`,
    confirmLabel: '確認停止',
    cancelLabel: '繼續執行',
    danger: true,
    busy: mutation.isPending,
    onConfirm: () => {
      if (confirmTarget && !mutation.isPending) {
        mutation.mutate(confirmTarget);
      }
    },
    onCancel: () => {
      if (!mutation.isPending) {
        setConfirmTarget(null);
      }
    },
  };

  return {
    requestCancel,
    isCancelling: mutation.isPending,
    isCancellingTarget,
    confirmDialogProps,
  };
}
