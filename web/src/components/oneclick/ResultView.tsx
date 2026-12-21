import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { useCancelJob } from '../../hooks/useCancelJob';
import { SummaryProgressNotice } from '../jobs/SummaryProgressNotice';
import { resolveSpecLocality } from '../settings/llmHelpers';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { MarkdownContent } from '../ui/MarkdownContent';
import { Spinner } from '../ui/Spinner';
import {
  extractSpeakerLabelsFromTranscript,
  extractStartTime,
  formatCreatedAt,
  formatDuration,
  parseSpeakersFromParams,
  parseTranscriptBlocks,
  type JobOut,
} from './formatters';

interface ResultViewProps {
  job: JobOut;
}

export function ResultView({ job }: ResultViewProps) {
  const queryClient = useQueryClient();
  const cancelJob = useCancelJob();
  const [activeTab, setActiveTab] = useState<'transcript' | 'srt'>('transcript');
  const [speakerDrafts, setSpeakerDrafts] = useState<Record<string, string>>({});
  const [speakerError, setSpeakerError] = useState<string | null>(null);
  const [speakerSavedMessage, setSpeakerSavedMessage] = useState<string | null>(null);
  const [summarizeRequestError, setSummarizeRequestError] = useState<string | null>(null);
  const initializedJobRef = useRef<string | null>(null);

  const availableSet = useMemo(() => new Set(job.available_files ?? []), [job.available_files]);
  const hasSummary = availableSet.has('summary');
  const hasTranscript = availableSet.has('transcript');
  const hasSrt = availableSet.has('srt');

  const pipelineQuery = useQuery({
    queryKey: ['settings', 'pipeline'],
    queryFn: () => apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline'),
    enabled: !hasSummary,
  });

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
    enabled: !hasSummary,
  });

  const summarizeMutation = useMutation({
    mutationFn: () =>
      apiRequest<Schemas['SummarizeJobAcceptedResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/summarize`,
        {
          method: 'POST',
          body: {},
          silentStatuses: [400, 409],
        },
      ),
    onSuccess: async () => {
      setSummarizeRequestError(null);
      await queryClient.invalidateQueries({ queryKey: ['job', job.job_id] });
    },
    onError: (err) => {
      setSummarizeRequestError(err instanceof ApiError ? err.detail : '無法啟動會議總結');
    },
  });

  useEffect(() => {
    setSummarizeRequestError(null);
  }, [job.job_id]);

  const settingsLoaded = Boolean(pipelineQuery.data && llmSettingsQuery.data);
  const effectiveLocalOnly =
    llmSettingsQuery.data?.privacy === 'local-only' || Boolean(job.request_params?.local_only);
  const effectiveSummarySpec =
    pipelineQuery.data?.summary_llm ||
    llmSettingsQuery.data?.summary_llm ||
    llmSettingsQuery.data?.llm ||
    null;
  const effectiveSummaryLocality = resolveSpecLocality(
    effectiveSummarySpec,
    llmSettingsQuery.data?.providers ?? [],
  );
  const missingLocalSummaryModel =
    settingsLoaded &&
    effectiveLocalOnly &&
    (!effectiveSummarySpec || effectiveSummaryLocality === 'cloud');
  const waitingLocalSettings = effectiveLocalOnly && !settingsLoaded;
  const summarizeDisabled =
    !job.can_summarize ||
    waitingLocalSettings ||
    missingLocalSummaryModel ||
    summarizeMutation.isPending;

  const summarizeBlockedHint = !job.can_summarize ? (
    <span className="text-ui-xs text-text-muted">
      {job.summarize_disabled_reason || '目前無法產生會議總結'}
    </span>
  ) : missingLocalSummaryModel ? (
    <span className="text-ui-xs text-text-muted">
      請先至工作台設定總結模型{' '}
      <Link
        to="/studio/settings/llm"
        className="text-primary-accent hover:underline font-medium"
      >
        前往設定
      </Link>
    </span>
  ) : null;

  const summaryQuery = useQuery({
    queryKey: ['job-file', job.job_id, 'summary'],
    queryFn: () =>
      apiRequest<string>(`/api/v1/jobs/${encodeURIComponent(job.job_id)}/files/summary`, {
        responseType: 'text',
      }),
    enabled: hasSummary,
  });

  const transcriptQuery = useQuery({
    queryKey: ['job-file', job.job_id, 'transcript'],
    queryFn: () =>
      apiRequest<string>(`/api/v1/jobs/${encodeURIComponent(job.job_id)}/files/transcript`, {
        responseType: 'text',
      }),
    enabled: hasTranscript,
  });

  const srtQuery = useQuery({
    queryKey: ['job-file', job.job_id, 'srt'],
    queryFn: () =>
      apiRequest<string>(`/api/v1/jobs/${encodeURIComponent(job.job_id)}/files/srt`, {
        responseType: 'text',
      }),
    enabled: activeTab === 'srt' && hasSrt,
  });

  const segmentsQuery = useQuery({
    queryKey: ['job-segments', job.job_id],
    queryFn: () =>
      apiRequest<Schemas['JobSegmentsResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/segments`,
        { silentStatuses: [404] },
      ),
  });

  const serverSpeakers = useMemo(() => {
    const paramSpeakers = parseSpeakersFromParams(job.request_params?.speakers);
    const orderedLabels: string[] = [];
    const displayMap: Record<string, string> = {};

    const addLabel = (label: string, displayName?: string | null) => {
      if (!label) return;
      if (!(label in displayMap)) {
        orderedLabels.push(label);
        displayMap[label] = displayName?.trim() || paramSpeakers[label] || '';
      } else if (!displayMap[label] && displayName?.trim()) {
        displayMap[label] = displayName.trim();
      }
    };

    for (const seg of segmentsQuery.data?.segments ?? []) {
      if (seg.speaker) {
        addLabel(seg.speaker, seg.display_name);
      }
    }

    if (orderedLabels.length === 0) {
      for (const [label, name] of Object.entries(paramSpeakers)) {
        addLabel(label, name);
      }
      if (transcriptQuery.data) {
        for (const label of extractSpeakerLabelsFromTranscript(transcriptQuery.data)) {
          addLabel(label, paramSpeakers[label] ?? '');
        }
      }
    }

    return orderedLabels.map((label) => ({
      label,
      displayName: displayMap[label] ?? '',
    }));
  }, [job.request_params, segmentsQuery.data, transcriptQuery.data]);

  useEffect(() => {
    if (initializedJobRef.current !== job.job_id) {
      if (serverSpeakers.length > 0) {
        const next: Record<string, string> = {};
        for (const s of serverSpeakers) {
          next[s.label] = s.displayName;
        }
        setSpeakerDrafts(next);
        initializedJobRef.current = job.job_id;
      } else {
        setSpeakerDrafts({});
      }
      setSpeakerError(null);
      setSpeakerSavedMessage(null);
      return;
    }
    // 若後續補充載入到更多說話者標籤，補上尚未建立的欄位
    setSpeakerDrafts((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const s of serverSpeakers) {
        if (!(s.label in next)) {
          next[s.label] = s.displayName;
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [job.job_id, serverSpeakers]);

  const speakerMutation = useMutation({
    mutationFn: (payload: Record<string, string>) =>
      apiRequest<Schemas['PutSpeakersResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/speakers`,
        {
          method: 'PUT',
          body: payload,
          silentStatuses: [400],
        },
      ),
    onSuccess: async (res) => {
      setSpeakerError(null);
      setSpeakerSavedMessage('已更新說話者名稱');
      const synced: Record<string, string> = {};
      for (const s of serverSpeakers) {
        synced[s.label] = res.speakers[s.label] ?? '';
      }
      setSpeakerDrafts(synced);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', job.job_id] }),
        queryClient.invalidateQueries({ queryKey: ['job-segments', job.job_id] }),
        queryClient.invalidateQueries({
          queryKey: ['job-file', job.job_id],
          refetchType: 'all',
        }),
      ]);
    },
    onError: (err) => {
      setSpeakerSavedMessage(null);
      if (err instanceof ApiError) {
        setSpeakerError(err.detail);
      } else {
        setSpeakerError('更新說話者名稱失敗');
      }
    },
  });

  const transcriptBlocks = useMemo(
    () => (transcriptQuery.data ? parseTranscriptBlocks(transcriptQuery.data) : []),
    [transcriptQuery.data],
  );

  const hideSpeakerPanel =
    job.diarization_enabled === false ||
    (serverSpeakers.length === 0 &&
      transcriptBlocks.length > 0 &&
      transcriptBlocks.every((b) => !b.speaker));

  // 若 400 錯誤提到重複名稱，標記衝突欄位便於使用者辨識
  const duplicateLabels = useMemo(() => {
    if (!speakerError) return new Set<string>();
    const counts = new Map<string, number>();
    const effective = new Map<string, string>();
    for (const s of serverSpeakers) {
      const name = (speakerDrafts[s.label] ?? '').trim() || s.label;
      effective.set(s.label, name);
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    const dup = new Set<string>();
    for (const [label, name] of effective.entries()) {
      if ((counts.get(name) ?? 0) > 1 || name.includes(']')) {
        dup.add(label);
      }
    }
    return dup;
  }, [speakerError, serverSpeakers, speakerDrafts]);

  return (
    <div className="px-8 py-6">
      <div className="max-w-[1080px] mx-auto flex flex-col gap-6">
        {/* 會議總結 */}
        <section
          className="rounded-lg bg-surface border border-border p-6 flex flex-col gap-4"
          aria-label="會議總結"
        >
          <div className="flex items-center justify-between border-b border-border pb-3">
            <h2 className="text-ui-title text-text-main">會議總結</h2>
            <span className="text-ui-xs text-text-muted tabular-nums">
              錄音長度 {formatDuration(job.audio_duration_sec)} · {formatCreatedAt(job.created_at)}
            </span>
          </div>

          {(() => {
            const sumStatus = job.summary_status ?? null;
            const isSummaryRunning =
              sumStatus === 'queued' || sumStatus === 'running' || sumStatus === 'cancelling';
            const summaryBody = !hasSummary ? null : summaryQuery.isLoading ? (
              <Spinner label="載入會議總結中…" />
            ) : summaryQuery.isError ? (
              <p className="text-ui-sm text-danger">無法載入會議總結。</p>
            ) : (
              <div className="text-ui-base text-text-main">
                <MarkdownContent>{summaryQuery.data ?? ''}</MarkdownContent>
              </div>
            );

            if (!hasSummary) {
              if (isSummaryRunning && sumStatus) {
                return (
                  <SummaryProgressNotice
                    status={sumStatus}
                    queuePosition={job.summary_queue_position}
                    llmLoading={job.llm_loading}
                    retryInfo={job.summary_retry_info}
                    onCancel={() =>
                      cancelJob.requestCancel({
                        jobId: job.job_id,
                        kind: 'summarize',
                        status: sumStatus,
                      })
                    }
                    cancelBusy={cancelJob.isCancellingTarget(job.job_id, 'summarize')}
                  />
                );
              }
              if (sumStatus === 'cancelled') {
                return (
                  <div className="flex flex-col gap-3 items-start">
                    <div className="flex flex-col gap-0.5">
                      <p className="text-ui-sm font-medium text-text-main">已停止產生會議總結</p>
                      <p className="text-ui-xs text-text-muted break-words">
                        {job.summary_error || '已手動停止，既有逐字稿與字幕已保留。'}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-3">
                      <Button
                        variant="primary"
                        size="md"
                        disabled={summarizeDisabled}
                        onClick={() => summarizeMutation.mutate()}
                      >
                        {summarizeMutation.isPending ? '送出中…' : '重新產生會議總結'}
                      </Button>
                      {summarizeBlockedHint}
                    </div>
                    {summarizeRequestError ? (
                      <p role="alert" className="text-ui-xs text-danger break-words">
                        {summarizeRequestError}
                      </p>
                    ) : null}
                  </div>
                );
              }
              if (sumStatus === 'failed') {
                return (
                  <div className="flex flex-col gap-3 items-start">
                    <p role="alert" className="text-ui-sm text-danger break-words">
                      {job.summary_error || '產生會議總結失敗'}
                    </p>
                    <div className="flex flex-wrap items-center gap-3">
                      <Button
                        variant="secondary"
                        size="md"
                        disabled={summarizeDisabled}
                        onClick={() => summarizeMutation.mutate()}
                      >
                        {summarizeMutation.isPending ? '送出中…' : '重試'}
                      </Button>
                      {summarizeBlockedHint}
                    </div>
                    {summarizeRequestError ? (
                      <p role="alert" className="text-ui-xs text-danger break-words">
                        {summarizeRequestError}
                      </p>
                    ) : null}
                  </div>
                );
              }
              return (
                <div className="flex flex-col gap-3 items-start">
                  <p className="text-ui-sm text-text-muted">
                    此會議未產生總結（可能未設定總結模型或停用了自動總結）。
                  </p>
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      variant="primary"
                      size="md"
                      disabled={summarizeDisabled}
                      onClick={() => summarizeMutation.mutate()}
                    >
                      {summarizeMutation.isPending ? '送出中…' : '產生會議總結'}
                    </Button>
                    {summarizeBlockedHint}
                  </div>
                  {summarizeRequestError ? (
                    <p role="alert" className="text-ui-xs text-danger break-words">
                      {summarizeRequestError}
                    </p>
                  ) : null}
                </div>
              );
            }

            return (
              <>
                {isSummaryRunning && sumStatus ? (
                  <div className="rounded-md bg-primary-soft/30 border border-primary/40 px-4 py-3 flex flex-col gap-2">
                    <SummaryProgressNotice
                      status={sumStatus}
                      queuePosition={job.summary_queue_position}
                      llmLoading={job.llm_loading}
                      retryInfo={job.summary_retry_info}
                      onCancel={() =>
                        cancelJob.requestCancel({
                          jobId: job.job_id,
                          kind: 'summarize',
                          status: sumStatus,
                        })
                      }
                      cancelBusy={cancelJob.isCancellingTarget(job.job_id, 'summarize')}
                    />
                    <span className="text-ui-xs text-text-muted">
                      新版總結完成後將自動刷新預覽，下方保留目前版本。
                    </span>
                  </div>
                ) : sumStatus === 'cancelled' ? (
                  <div className="rounded-md bg-surface-elevated border border-border px-4 py-3 flex flex-col gap-0.5">
                    <span className="text-ui-sm font-semibold text-text-main">
                      已停止重新生成會議總結
                    </span>
                    <span className="text-ui-xs text-text-muted break-words">
                      {job.summary_error || '已手動停止本次重新生成，下方保留舊版會議總結。'}
                    </span>
                  </div>
                ) : sumStatus === 'failed' ? (
                  <div
                    role="alert"
                    className="rounded-md bg-danger-soft border border-danger/50 px-4 py-3 flex flex-col gap-0.5"
                  >
                    <span className="text-ui-sm font-semibold text-danger">
                      重新生成會議總結失敗
                    </span>
                    <span className="text-ui-xs text-text-main break-words">
                      {job.summary_error || '產生會議總結時發生錯誤'}
                    </span>
                  </div>
                ) : null}
                {summaryBody}
              </>
            );
          })()}
        </section>

        {/* 下半部：逐字稿／字幕分頁（有說話者時雙欄附說話者命名，無說話者時單欄全寬） */}
        <div
          className={
            hideSpeakerPanel
              ? 'grid grid-cols-1 gap-6 items-start'
              : 'grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-6 items-start'
          }
        >
          <section
            className="rounded-lg bg-surface border border-border overflow-hidden"
            aria-label="逐字稿與字幕"
          >
            <div
              className="px-4 border-b border-border bg-surface-elevated/40 flex items-center gap-2"
              role="tablist"
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'transcript'}
                onClick={() => setActiveTab('transcript')}
                className={`px-3 py-2.5 text-ui-sm font-medium border-b-2 transition-colors ${
                  activeTab === 'transcript'
                    ? 'text-primary-accent border-primary-accent'
                    : 'text-text-muted border-transparent hover:text-text-main'
                }`}
              >
                逐字稿
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'srt'}
                onClick={() => setActiveTab('srt')}
                className={`px-3 py-2.5 text-ui-sm font-medium border-b-2 transition-colors ${
                  activeTab === 'srt'
                    ? 'text-primary-accent border-primary-accent'
                    : 'text-text-muted border-transparent hover:text-text-main'
                }`}
              >
                字幕
              </button>
            </div>

            {activeTab === 'transcript' ? (
              <div className="p-5 bg-canvas text-ui-base">
                {!hasTranscript ? (
                  <p className="text-ui-sm text-text-muted">找不到逐字稿檔案。</p>
                ) : transcriptQuery.isLoading ? (
                  <Spinner label="載入逐字稿中…" />
                ) : transcriptQuery.isError ? (
                  <p className="text-ui-sm text-danger">無法載入逐字稿。</p>
                ) : transcriptBlocks.length > 0 ? (
                  <div className="divide-y divide-border">
                    {transcriptBlocks.map((block, idx) => (
                      <div key={idx} className="py-3.5 first:pt-0 last:pb-0 flex flex-col gap-1">
                        <div className="flex items-center gap-2.5 text-ui-xs">
                          {block.speaker ? (
                            <span className="font-semibold text-primary-accent">{block.speaker}</span>
                          ) : null}
                          {/* 設計稿只顯示開始時間 */}
                          <span className="font-mono text-text-muted tabular-nums">
                            {extractStartTime(block.timeRange)}
                          </span>
                        </div>
                        <p className="text-text-main leading-relaxed whitespace-pre-wrap">
                          {block.text}
                        </p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <pre className="font-mono text-mono-sm text-text-main whitespace-pre-wrap break-words">
                    {transcriptQuery.data ?? ''}
                  </pre>
                )}
              </div>
            ) : (
              <div className="p-5 bg-canvas">
                {!hasSrt ? (
                  <p className="text-ui-sm text-text-muted">找不到字幕檔案。</p>
                ) : srtQuery.isLoading ? (
                  <Spinner label="載入字幕中…" />
                ) : srtQuery.isError ? (
                  <p className="text-ui-sm text-danger">無法載入字幕。</p>
                ) : (
                  <pre className="font-mono text-mono-sm text-text-main whitespace-pre-wrap break-words">
                    {srtQuery.data ?? ''}
                  </pre>
                )}
              </div>
            )}
          </section>

          {/* 說話者命名卡片 */}
          {!hideSpeakerPanel ? (
            <section
              className="rounded-lg bg-surface border border-border p-4 flex flex-col gap-3.5"
              aria-label="說話者命名"
            >
              <h2 className="text-ui-md font-semibold text-text-main">說話者命名</h2>

              {serverSpeakers.length === 0 ? (
                <p className="text-ui-xs text-text-muted">目前無法取得說話者標籤。</p>
              ) : (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (speakerMutation.isPending) return;
                    const payload: Record<string, string> = {};
                    for (const s of serverSpeakers) {
                      payload[s.label] = (speakerDrafts[s.label] ?? '').trim();
                    }
                    speakerMutation.mutate(payload);
                  }}
                  className="flex flex-col gap-3"
                >
                  <div className="flex flex-col gap-2.5">
                    {serverSpeakers.map((s) => {
                      const hasFieldError = duplicateLabels.has(s.label);
                      return (
                        <label key={s.label} className="flex flex-col gap-1">
                          <span className="font-mono text-ui-xs text-text-muted">{s.label}</span>
                          <input
                            type="text"
                            value={speakerDrafts[s.label] ?? ''}
                            placeholder="輸入說話者名稱…"
                            aria-invalid={hasFieldError || undefined}
                            onChange={(e) => {
                              const val = e.target.value;
                              setSpeakerDrafts((prev) => ({ ...prev, [s.label]: val }));
                              setSpeakerError(null);
                              setSpeakerSavedMessage(null);
                            }}
                            className={`h-8 px-2.5 rounded-md bg-canvas border text-ui-sm text-text-main placeholder:text-text-muted focus:ring-2 ${
                              hasFieldError
                                ? 'border-danger focus:border-danger focus:ring-danger/30'
                                : 'border-border focus:border-primary focus:ring-primary/30'
                            }`}
                          />
                        </label>
                      );
                    })}
                  </div>

                  {speakerError ? (
                    <p role="alert" className="text-ui-xs text-danger break-words">
                      {speakerError}
                    </p>
                  ) : null}

                  {speakerSavedMessage ? (
                    <p role="status" className="text-ui-xs text-success">
                      {speakerSavedMessage}
                    </p>
                  ) : null}

                  <Button
                    type="submit"
                    variant="primary"
                    disabled={speakerMutation.isPending}
                    className="w-full"
                  >
                    {speakerMutation.isPending ? '套用中…' : '套用'}
                  </Button>
                </form>
              )}

              <p className="text-ui-xs text-text-muted">總結內容不會隨改名更新</p>
            </section>
          ) : null}
        </div>

        {/* 底部工作台審閱連結 */}
        <div className="flex justify-center pt-2">
          <Link
            to={`/studio/jobs/${encodeURIComponent(job.job_id)}/review`}
            className="text-ui-sm text-text-muted hover:text-primary-accent transition-colors"
          >
            需要校對用詞？在工作台逐段審閱 →
          </Link>
        </div>
      </div>
      <ConfirmDialog {...cancelJob.confirmDialogProps} />
    </div>
  );
}
