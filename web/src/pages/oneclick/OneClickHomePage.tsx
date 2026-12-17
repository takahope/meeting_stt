import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, AudioLines, FileAudio, Play, X } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type DragEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { CreateDomainModal } from '../../components/glossary/CreateDomainModal';
import {
  CREATE_DOMAIN_OPTION_VALUE,
  useGlossaryDomainsQuery,
} from '../../components/glossary/api';
import {
  formatCreatedAt,
  formatDuration,
  formatFileSize,
  formatJobListStatus,
  getJobDisplayName,
  hasSupportedAudioExtension,
  isJobInProgress,
  stripFileExtension,
} from '../../components/oneclick/formatters';
import { AsrEngineSelector, useAsrEngineOptions } from '../../components/settings/AsrEngineSelector';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { JOB_STATUS_META } from '../../components/ui/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';
import { cloudEngineSpecs } from '../../lib/pipelineOptions';

const NOTIFICATION_ASKED_KEY = 'meeting_notification_asked';

interface QueuedFile {
  id: string;
  file: File;
  title: string;
}

function requestNotificationPermissionOnce(): void {
  if (typeof Notification === 'undefined' || typeof Notification.requestPermission !== 'function') {
    return;
  }
  if (Notification.permission !== 'default') {
    return;
  }
  try {
    if (window.localStorage.getItem(NOTIFICATION_ASKED_KEY) === '1') {
      return;
    }
    window.localStorage.setItem(NOTIFICATION_ASKED_KEY, '1');
  } catch {
    // 忽略儲存區存取錯誤
  }
  try {
    void Notification.requestPermission();
  } catch {
    // 忽略瀏覽器拒絕或舊版 API 例外
  }
}

export function OneClickHomePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const fileInputId = useId();
  const domainSelectId = useId();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const submittingRef = useRef(false);

  const [queuedFiles, setQueuedFiles] = useState<QueuedFile[]>([]);
  const [fileDurations, setFileDurations] = useState<Record<string, number | null>>({});
  const loadingDurationsRef = useRef<Set<string>>(new Set());
  const [dragOver, setDragOver] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [diarizeEnabled, setDiarizeEnabled] = useState(true);
  const [diarizeTouched, setDiarizeTouched] = useState(false);
  const [selectedDomain, setSelectedDomain] = useState('');
  const [domainTouched, setDomainTouched] = useState(false);
  const [createDomainOpen, setCreateDomainOpen] = useState(false);
  const [engines, setEngines] = useState<string[]>(['cohere', 'breeze', 'qwen3']);
  const [timingEngine, setTimingEngine] = useState('cohere');
  const [engineLanguages, setEngineLanguages] = useState<Record<string, string>>({});
  const [asrTouched, setAsrTouched] = useState(false);
  const [engineLanguagesTouched, setEngineLanguagesTouched] = useState(false);
  const [localOnly, setLocalOnly] = useState(false);

  const statusQuery = useQuery({
    queryKey: ['system-status'],
    queryFn: () => apiRequest<Schemas['SystemStatusResponse']>('/api/v1/system/status'),
    staleTime: 4000,
  });

  const pipelineQuery = useQuery({
    queryKey: ['settings', 'pipeline'],
    queryFn: () => apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline'),
    staleTime: 10_000,
  });

  const domainsQuery = useGlossaryDomainsQuery();
  const asrEnginesQuery = useAsrEngineOptions(engines);
  const effectiveLocalOnly = localOnly || asrEnginesQuery.privacy === 'local-only';
  const selectedCloudEngines = cloudEngineSpecs(engines, asrEnginesQuery.options);
  const blockedCloudEngines = effectiveLocalOnly ? selectedCloudEngines : [];

  const domainNames = useMemo(
    () => (domainsQuery.data?.domains ?? []).map((d) => d.name),
    [domainsQuery.data],
  );
  const hasZeroDomains = domainsQuery.isSuccess && domainNames.length === 0;

  useEffect(() => {
    if (diarizeTouched || !pipelineQuery.data) return;
    setDiarizeEnabled(pipelineQuery.data.effective_diarization !== 'none');
  }, [diarizeTouched, pipelineQuery.data]);

  useEffect(() => {
    const pipeline = pipelineQuery.data;
    if (!pipeline || asrTouched) return;
    const nextEngines = pipeline.engines?.length
      ? pipeline.engines
      : pipeline.effective_engines?.length
        ? pipeline.effective_engines
        : ['cohere', 'breeze', 'qwen3'];
    setEngines(nextEngines);
    const configuredTiming = pipeline.timing_engine ?? pipeline.effective_timing_engine;
    setTimingEngine(configuredTiming && nextEngines.includes(configuredTiming)
      ? configuredTiming
      : nextEngines[0] ?? 'cohere');
  }, [asrTouched, pipelineQuery.data]);

  useEffect(() => {
    if (engineLanguagesTouched || !pipelineQuery.data) return;
    setEngineLanguages({ ...(pipelineQuery.data.engine_languages ?? {}) });
  }, [engineLanguagesTouched, pipelineQuery.data]);

  useEffect(() => {
    if (domainTouched || !pipelineQuery.data) return;
    if (hasZeroDomains) {
      setSelectedDomain('');
      return;
    }
    const eff = pipelineQuery.data.effective_domain?.trim() ?? '';
    if (eff) {
      setSelectedDomain(eff);
    } else if (domainsQuery.isSuccess) {
      setSelectedDomain(domainNames[0] || '');
    }
  }, [domainTouched, pipelineQuery.data, hasZeroDomains, domainsQuery.isSuccess, domainNames]);

  const domainOptions = useMemo(() => {
    if (hasZeroDomains && !selectedDomain) return [];
    return Array.from(
      new Set([...domainNames, ...(selectedDomain ? [selectedDomain] : [])]),
    );
  }, [hasZeroDomains, domainNames, selectedDomain]);

  const isRed = statusQuery.data?.ready === 'red';
  const redReasons = statusQuery.data?.reasons ?? [];

  const [hasActiveJobs, setHasActiveJobs] = useState(false);
  const pollInterval = useSmartPollInterval(hasActiveJobs);

  const jobsQuery = useQuery({
    queryKey: ['oneclick-jobs'],
    queryFn: () =>
      apiRequest<Schemas['JobListResponse']>('/api/v1/jobs', {
        query: { kind: 'recording', limit: 20 },
      }),
    refetchInterval: pollInterval,
  });

  useEffect(() => {
    const list = jobsQuery.data?.jobs ?? [];
    setHasActiveJobs(list.some((j) => isJobInProgress(j.job_status)));
  }, [jobsQuery.data]);

  // Read audio duration client-side for newly queued files
  useEffect(() => {
    const activeIds = new Set(queuedFiles.map((f) => f.id));

    // Load durations for newly added files
    for (const item of queuedFiles) {
      if (loadingDurationsRef.current.has(item.id)) continue;
      if (item.id in fileDurations) continue;
      loadingDurationsRef.current.add(item.id);
      if (typeof URL.createObjectURL !== 'function') {
        // jsdom / 測試環境不支援 createObjectURL，略過自動偵測音訊長度
        setFileDurations((prev) => ({ ...prev, [item.id]: null }));
        continue;
      }
      const url = URL.createObjectURL(item.file);
      const audio = document.createElement('audio');
      audio.preload = 'metadata';
      audio.src = url;
      const id = item.id;
      const onLoaded = () => {
        const dur = Number.isFinite(audio.duration) ? Math.floor(audio.duration) : null;
        setFileDurations((prev) => ({ ...prev, [id]: dur }));
        URL.revokeObjectURL(url);
      };
      const onError = () => {
        setFileDurations((prev) => ({ ...prev, [id]: null }));
        URL.revokeObjectURL(url);
      };
      audio.addEventListener('loadedmetadata', onLoaded, { once: true });
      audio.addEventListener('error', onError, { once: true });
    }

    // Clean up stale entries
    setFileDurations((prev) => {
      const hasStale = Object.keys(prev).some((k) => !activeIds.has(k));
      if (!hasStale) return prev;
      const next: Record<string, number | null> = {};
      for (const k of Object.keys(prev)) {
        if (activeIds.has(k)) next[k] = prev[k];
      }
      return next;
    });
    for (const k of Array.from(loadingDurationsRef.current)) {
      if (!activeIds.has(k)) loadingDurationsRef.current.delete(k);
    }
  }, [queuedFiles]); // eslint-disable-line react-hooks/exhaustive-deps

  const addFiles = (incoming: FileList | File[]) => {
    if (isRed || submitting) return;
    setUploadError(null);
    const valid: QueuedFile[] = [];
    const rejected: string[] = [];

    for (const file of Array.from(incoming)) {
      if (!hasSupportedAudioExtension(file.name)) {
        rejected.push(file.name);
        continue;
      }
      valid.push({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        title: stripFileExtension(file.name),
      });
    }

    if (rejected.length > 0) {
      setUploadError(
        `不支援的檔案格式：${rejected.join('、')}（僅支援 .m4a、.mp3、.mp4、.wav）`,
      );
    }

    if (valid.length > 0) {
      setQueuedFiles((prev) => [...prev, ...valid]);
    }
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    if (isRed || submitting) return;
    if (e.dataTransfer?.files?.length) {
      addFiles(e.dataTransfer.files);
    }
  };

  const handleSubmit = async () => {
    if (submittingRef.current || isRed || queuedFiles.length === 0) return;
    if (blockedCloudEngines.length > 0) {
      setUploadError(`僅限本機模式不可使用雲端 ASR：${blockedCloudEngines.join('、')}，請改選本機引擎。`);
      return;
    }
    submittingRef.current = true;
    setSubmitting(true);
    setUploadError(null);

    requestNotificationPermissionOnce();

    const batch = [...queuedFiles];
    const succeededIds = new Set<string>();
    const createdJobs: Schemas['CreateJobAcceptedResponse'][] = [];

    try {
      for (const item of batch) {
        const formData = new FormData();
        formData.append('audio', item.file);
        const trimmedTitle = item.title.trim();
        if (trimmedTitle) {
          formData.append('title', trimmedTitle);
        }
        if (asrTouched) {
          formData.append('engines', engines.join(','));
          if (timingEngine) formData.append('timing_engine', timingEngine);
        }
        if (engineLanguagesTouched) {
          formData.append('engine_languages', JSON.stringify(engineLanguages));
        }
        if (localOnly) formData.append('local_only', 'true');
        if (diarizeTouched) {
          if (!diarizeEnabled) {
            formData.append('diarization', 'none');
          } else {
            const effective = pipelineQuery.data?.effective_diarization;
            const backend = effective && effective !== 'none' ? effective : 'nemotron3';
            formData.append('diarization', backend);
          }
        }
        const trimmedDomain = selectedDomain.trim();
        if (trimmedDomain) {
          formData.append('domain', trimmedDomain);
        }

        try {
          const res = await apiRequest<Schemas['CreateJobAcceptedResponse']>(
            '/api/v1/recordings',
            {
              method: 'POST',
              body: formData,
              silentStatuses: [400, 503, 507],
            },
          );
          succeededIds.add(item.id);
          createdJobs.push(res);
        } catch (err) {
          if (err instanceof ApiError) {
            if (err.status !== 401) {
              setUploadError(err.detail);
            }
          } else {
            setUploadError('上傳錄音失敗，請稍後再試');
          }
          break;
        }
      }

      if (succeededIds.size > 0) {
        setQueuedFiles((prev) => prev.filter((item) => !succeededIds.has(item.id)));
        void queryClient.invalidateQueries({ queryKey: ['oneclick-jobs'] });
        void queryClient.invalidateQueries({ queryKey: ['system-status'] });
      }

      if (createdJobs.length === batch.length) {
        setDiarizeTouched(false);
        setDomainTouched(false);
      }

      // 單檔全部成功時直接導向處理頁；多檔時留在首頁並刷新列表
      if (batch.length === 1 && createdJobs.length === 1) {
        navigate(`/m/${encodeURIComponent(createdJobs[0].job_id)}`);
        return;
      }

      if (createdJobs.length > 0 && createdJobs.length === batch.length) {
        pushToast({
          variant: 'success',
          title: `已建立 ${createdJobs.length} 個會議處理任務`,
        });
      }
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  const jobs = jobsQuery.data?.jobs ?? [];

  return (
    <div className="px-8 py-8">
      <div className="max-w-[920px] mx-auto flex flex-col gap-8">
        {/* 拖放區卡片 */}
        <section
          aria-label="上傳會議錄音"
          data-disabled={isRed ? 'true' : 'false'}
          className="rounded-lg bg-surface border border-border p-6 flex flex-col gap-5"
        >
          {isRed ? (
            <div
              role="alert"
              className="rounded-md bg-danger-soft border border-danger/40 px-4 py-3 flex items-start gap-2.5 text-ui-sm text-danger"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <div className="flex flex-col gap-1">
                <p className="font-semibold">系統尚未就緒，暫時無法上傳錄音</p>
                {redReasons.length > 0 ? (
                  <ul className="list-disc pl-4 space-y-0.5 text-text-main">
                    {redReasons.map((reason, idx) => (
                      <li key={idx}>{reason}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </div>
          ) : null}

          <div
            data-testid="recording-dropzone"
            onDragOver={(e) => {
              e.preventDefault();
              if (!isRed && !submitting) setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={handleDrop}
            onClick={() => {
              if (!isRed && !submitting) {
                fileInputRef.current?.click();
              }
            }}
            onKeyDown={(e) => {
              if ((e.key === 'Enter' || e.key === ' ') && !isRed && !submitting) {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            role="button"
            tabIndex={isRed ? -1 : 0}
            aria-disabled={isRed || submitting}
            className={`rounded-md border-2 border-dashed px-6 py-8 flex flex-col items-center justify-center text-center gap-2 transition-colors ${
              isRed
                ? 'border-border bg-canvas/30 opacity-50 cursor-not-allowed'
                : dragOver
                  ? 'border-primary bg-primary-soft/30 cursor-pointer'
                  : 'border-primary/50 bg-canvas/70 hover:border-primary hover:bg-canvas cursor-pointer'
            }`}
          >
            <input
              id={fileInputId}
              ref={fileInputRef}
              type="file"
              multiple
              accept=".m4a,.mp3,.mp4,.wav,audio/*,video/mp4"
              aria-label="選擇錄音檔案"
              disabled={isRed || submitting}
              className="sr-only"
              onChange={(e) => {
                if (e.target.files?.length) {
                  addFiles(e.target.files);
                }
                e.target.value = '';
              }}
            />
            <div className="w-11 h-11 rounded-md bg-primary-soft text-primary-accent flex items-center justify-center mb-1">
              <FileAudio className="w-6 h-6" aria-hidden="true" />
            </div>
            <p className="text-ui-title text-text-main">
              拖入會議錄音（m4a、mp3、wav、mp4），可多檔
            </p>
            <p className="text-ui-sm text-text-muted">
              {effectiveLocalOnly
                ? '或點擊此處瀏覽本機檔案 · 本次僅限本機，雲端 ASR 將阻擋建立'
                : selectedCloudEngines.length > 0
                  ? `或點擊此處瀏覽檔案 · 雲端 ASR（${selectedCloudEngines.join('、')}）會傳送音訊至所設服務`
                  : '或點擊此處瀏覽本機檔案 · ASR 於本機執行，後續 LLM 傳輸依系統設定'}
            </p>
          </div>

          <div className="rounded-md bg-canvas/60 border border-border p-4 flex flex-col gap-3">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <span className="text-ui-sm font-medium text-text-main">快速選擇轉錄引擎</span>
              <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer">
                <input
                  type="checkbox"
                  aria-label="僅限本機"
                  checked={localOnly || asrEnginesQuery.privacy === 'local-only'}
                  disabled={submitting || asrEnginesQuery.privacy === 'local-only'}
                  onChange={(event) => {
                    setLocalOnly(event.target.checked);
                    setUploadError(null);
                  }}
                  className="rounded border-border bg-canvas text-primary"
                />
                <span>僅限本機</span>
              </label>
            </div>
            <AsrEngineSelector
              options={asrEnginesQuery.options}
              selectedEngines={engines}
              onSelectedEnginesChange={(nextEngines) => {
                setAsrTouched(true);
                setUploadError(null);
                setEngines(nextEngines);
              }}
              timingEngine={timingEngine}
              onTimingEngineChange={(engine) => {
                setAsrTouched(true);
                setTimingEngine(engine);
              }}
              engineLanguages={engineLanguages}
              onEngineLanguageChange={(engine, language) => {
                setEngineLanguagesTouched(true);
                setEngineLanguages((prev) => ({ ...prev, [engine]: language }));
              }}
              globalLanguage={pipelineQuery.data?.language ?? pipelineQuery.data?.effective_language ?? 'zh'}
              localOnly={effectiveLocalOnly}
              compact
            />
          </div>

          {uploadError ? (
            <div
              role="alert"
              className="rounded-md bg-danger-soft border border-danger/40 px-4 py-2.5 flex items-center gap-2 text-ui-sm text-danger"
            >
              <AlertCircle className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>{uploadError}</span>
            </div>
          ) : null}

          {queuedFiles.length > 0 ? (
            <div className="flex flex-col gap-3">
              <div className="flex items-center justify-between text-ui-sm text-text-muted">
                <span>已加入 {queuedFiles.length} 個錄音檔</span>
              </div>

              <div className="rounded-md bg-canvas border border-border divide-y divide-border">
                {queuedFiles.map((item) => (
                  <div
                    key={item.id}
                    className="p-3.5 flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4"
                  >
                    <div className="flex items-center gap-3 sm:w-64 shrink-0 min-w-0">
                      <AudioLines
                        className="w-5 h-5 text-primary-accent shrink-0"
                        aria-hidden="true"
                      />
                      <div className="min-w-0">
                        <div className="font-mono text-ui-sm text-text-main truncate">
                          {item.file.name}
                        </div>
                        <div className="text-ui-xs text-text-muted tabular-nums">
                          {formatFileSize(item.file.size)}
                          {fileDurations[item.id] != null
                            ? ` · ${formatDuration(fileDurations[item.id])}`
                            : ''}
                        </div>
                      </div>
                    </div>

                    <label className="flex-1 flex items-center gap-2 min-w-0">
                      <span className="text-ui-xs text-text-muted shrink-0">會議名稱</span>
                      <input
                        type="text"
                        value={item.title}
                        disabled={submitting}
                        placeholder="選填會議名稱（預設為檔名）"
                        onChange={(e) => {
                          const nextTitle = e.target.value;
                          setQueuedFiles((prev) =>
                            prev.map((q) => (q.id === item.id ? { ...q, title: nextTitle } : q)),
                          );
                        }}
                        className="flex-1 h-9 px-3 rounded-md bg-surface border border-border text-ui-md text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30 disabled:opacity-50"
                      />
                    </label>

                    <button
                      type="button"
                      disabled={submitting}
                      aria-label={`移除 ${item.file.name}`}
                      onClick={() => {
                        setQueuedFiles((prev) => prev.filter((q) => q.id !== item.id));
                      }}
                      className="w-8 h-8 rounded-md text-text-muted hover:text-danger hover:bg-danger-soft/50 flex items-center justify-center shrink-0 self-end sm:self-center disabled:opacity-50"
                    >
                      <X className="w-4 h-4" aria-hidden="true" />
                    </button>
                  </div>
                ))}
              </div>

              <div className="flex items-center justify-between gap-4 pt-1 flex-wrap">
                <div className="flex items-center gap-5 flex-wrap">
                  <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={diarizeEnabled}
                      disabled={submitting}
                      onChange={(e) => {
                        setDiarizeEnabled(e.target.checked);
                        setDiarizeTouched(true);
                      }}
                      className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4 disabled:opacity-50"
                    />
                    <span>辨識不同說話者</span>
                  </label>

                  <div className="inline-flex items-center gap-2 text-ui-sm text-text-main">
                    <label htmlFor={domainSelectId} className="text-text-muted shrink-0">
                      領域（預設詞庫）
                    </label>
                    <select
                      id={domainSelectId}
                      value={selectedDomain}
                      disabled={submitting}
                      onChange={(e) => {
                        const val = e.target.value;
                        if (val === CREATE_DOMAIN_OPTION_VALUE) {
                          setCreateDomainOpen(true);
                          return;
                        }
                        setSelectedDomain(val);
                        setDomainTouched(true);
                      }}
                      className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30 disabled:opacity-50"
                    >
                      {domainOptions.length === 0 ? (
                        <option value="">（無領域／使用系統預設）</option>
                      ) : null}
                      {domainOptions.map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                      <option value={CREATE_DOMAIN_OPTION_VALUE}>＋ 新增領域…</option>
                    </select>
                  </div>
                </div>

                <Button
                  variant="primary"
                  size="lg"
                  disabled={isRed || submitting || queuedFiles.length === 0}
                  onClick={() => void handleSubmit()}
                >
                  <Play className="w-4 h-4" aria-hidden="true" />
                  <span>{submitting ? '上傳建立中…' : '開始處理'}</span>
                </Button>
              </div>
            </div>
          ) : null}
        </section>

        {/* 最近的會議 */}
        <section className="flex flex-col gap-3" aria-label="最近的會議">
          <div className="flex items-center justify-between">
            <h2 className="text-ui-title text-text-main">最近的會議</h2>
            {jobsQuery.data ? (
              <span className="text-ui-sm text-text-muted tabular-nums">
                共 {jobsQuery.data.total} 筆
              </span>
            ) : null}
          </div>

          {jobsQuery.isLoading ? (
            <div className="rounded-md bg-surface border border-border p-6">
              <Spinner label="載入最近的會議…" />
            </div>
          ) : jobs.length === 0 ? (
            <EmptyState
              title="尚無會議轉錄"
              description="拖入上方錄音檔即可開始自動轉錄與整理會議總結。"
            />
          ) : (
            <div className="rounded-md bg-surface border border-border overflow-hidden">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-border bg-surface-elevated/50 text-ui-xs text-text-muted">
                    <th className="py-2.5 px-4 font-medium">會議名稱</th>
                    <th className="py-2.5 px-4 font-medium">狀態</th>
                    <th className="py-2.5 px-4 font-medium">錄音長度</th>
                    <th className="py-2.5 px-4 font-medium">建立時間</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border text-ui-md">
                  {jobs.map((job) => {
                    const statusBadge = JOB_STATUS_META[job.job_status] ?? {
                      tone: 'neutral' as const,
                      pulse: false,
                    };
                    const statusLabel = formatJobListStatus(job);
                    const meetingPath = `/m/${encodeURIComponent(job.job_id)}`;
                    return (
                      <tr
                        key={job.job_id}
                        onClick={() => navigate(meetingPath)}
                        className="hover:bg-surface-hover transition-colors cursor-pointer"
                      >
                        <td className="py-3 px-4 font-medium text-text-main">
                          <Link
                            to={meetingPath}
                            onClick={(e) => e.stopPropagation()}
                            className="hover:text-primary-accent hover:underline"
                          >
                            {getJobDisplayName(job)}
                          </Link>
                        </td>
                        <td className="py-3 px-4">
                          <Badge
                            tone={statusBadge.tone}
                            dot
                            pulse={statusBadge.pulse}
                            className="tabular-nums"
                          >
                            {statusLabel}
                          </Badge>
                        </td>
                        <td className="py-3 px-4 font-mono text-ui-sm text-text-muted tabular-nums">
                          {formatDuration(job.audio_duration_sec)}
                        </td>
                        <td className="py-3 px-4 font-mono text-ui-sm text-text-muted tabular-nums">
                          {formatCreatedAt(job.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      <CreateDomainModal
        open={createDomainOpen}
        onClose={() => setCreateDomainOpen(false)}
        onCreated={(name) => {
          setSelectedDomain(name);
          setDomainTouched(true);
        }}
      />
    </div>
  );
}
