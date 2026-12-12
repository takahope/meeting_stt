import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  Captions,
  ClipboardCopy,
  Download,
  FileCheck2,
  FileText,
  GitCompareArrows,
  RefreshCw,
  ScrollText,
  Trash2,
} from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import {
  DOCX_ARTIFACT_KINDS,
  PREVIEW_ARTIFACT_TABS,
  downloadJobFile,
  formatDateTime,
  formatDuration,
  formatElapsed,
  getDefaultArtifactFilename,
  getJobDisplayTitle,
  getJobKindLabel,
  getStageLabel,
  isJobActive,
  parseSrtBlocks,
  parseStageProgress,
  type PreviewArtifactKind,
} from '../../components/jobs/jobFormatters';
import { Badge } from '../../components/ui/Badge';
import { MarkdownContent } from '../../components/ui/MarkdownContent';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useToast } from '../../context/ToastContext';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

const TAB_ICONS: Record<string, React.ReactNode> = {
  srt: <Captions className="w-4 h-4" aria-hidden="true" />,
  transcript: <FileText className="w-4 h-4" aria-hidden="true" />,
  summary: <ScrollText className="w-4 h-4" aria-hidden="true" />,
  ensemble_report: <GitCompareArrows className="w-4 h-4" aria-hidden="true" />,
};

function highlightCorrectedSpans(
  text: string,
  correctedSpans: Set<string>,
): React.ReactNode {
  if (!correctedSpans.size) return text;
  const escaped = Array.from(correctedSpans).map((s) =>
    s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'),
  );
  const regex = new RegExp(`(${escaped.join('|')})`, 'g');
  const parts = text.split(regex);
  return parts.map((part, i) =>
    correctedSpans.has(part) ? (
      <mark
        key={i}
        className="bg-amber-bg border-b border-amber-line text-amber-text px-0.5 rounded-sm"
      >
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

export function JobDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [activeTab, setActiveTab] = useState<PreviewArtifactKind>('srt');
  const [userPickedTab, setUserPickedTab] = useState(false);
  const [deleteAudioOpen, setDeleteAudioOpen] = useState(false);
  const [downloadingKind, setDownloadingKind] = useState<string | null>(null);
  const [pollingActive, setPollingActive] = useState(false);

  const refetchInterval = useSmartPollInterval(pollingActive);

  const jobQuery = useQuery({
    queryKey: ['job', id],
    enabled: Boolean(id),
    queryFn: async () => {
      const data = await apiRequest<Schemas['JobOut']>(`/api/v1/jobs/${encodeURIComponent(id!)}`);
      setPollingActive(isJobActive(data.job_status));
      return data;
    },
    refetchInterval,
  });

  const job = jobQuery.data;
  const active = job ? isJobActive(job.job_status) : false;
  const availableFiles = useMemo(() => job?.available_files ?? [], [job?.available_files]);
  const availableSet = useMemo(() => new Set(availableFiles), [availableFiles]);

  // 初始載入或產物出現時自動切換到第一個存在的預覽分頁（除非使用者已手動點選）
  useEffect(() => {
    if (userPickedTab || availableFiles.length === 0) return;
    if (availableSet.has(activeTab)) return;
    const firstAvailable = PREVIEW_ARTIFACT_TABS.find((t) => availableSet.has(t.kind));
    if (firstAvailable) {
      setActiveTab(firstAvailable.kind);
    }
  }, [userPickedTab, availableFiles, availableSet, activeTab]);

  // 切換任務 ID 時重置手動選擇狀態
  useEffect(() => {
    setUserPickedTab(false);
    setActiveTab('srt');
  }, [id]);

  const canPreviewCurrentTab = Boolean(id && job && availableSet.has(activeTab));

  const fileQuery = useQuery({
    queryKey: ['job-file', id, activeTab, job?.job_status],
    enabled: canPreviewCurrentTab,
    queryFn: () =>
      apiRequest<string>(
        `/api/v1/jobs/${encodeURIComponent(id!)}/files/${encodeURIComponent(activeTab)}`,
        { responseType: 'text' },
      ),
  });

  const segmentsQuery = useQuery({
    queryKey: ['job-segments', id],
    enabled: Boolean(id && job),
    queryFn: () =>
      apiRequest<Schemas['JobSegmentsResponse']>(
        `/api/v1/jobs/${encodeURIComponent(id!)}/segments`,
      ),
  });

  const correctedSpans = useMemo((): Set<string> => {
    if (!segmentsQuery.data) return new Set();
    const spans = new Set<string>();
    for (const seg of segmentsQuery.data.segments) {
      for (const c of seg.applied_corrections) {
        if (c.corrected_span) spans.add(c.corrected_span);
      }
    }
    return spans;
  }, [segmentsQuery.data]);

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const rerunMutation = useMutation({
    mutationFn: () =>
      apiRequest<Schemas['CreateJobAcceptedResponse']>(
        `/api/v1/jobs/${encodeURIComponent(id!)}/rerun`,
        { method: 'POST' },
      ),
    onSuccess: (res) => {
      pushToast({ variant: 'success', title: '已建立重跑任務' });
      navigate(`/studio/jobs/${res.job_id}`);
    },
  });

  const deleteAudioMutation = useMutation({
    mutationFn: () =>
      apiRequest<{ deleted: boolean; job_id: string }>(
        `/api/v1/jobs/${encodeURIComponent(id!)}/audio`,
        { method: 'DELETE' },
      ),
    onSuccess: () => {
      setDeleteAudioOpen(false);
      pushToast({ variant: 'success', title: '已清除原始錄音' });
      void queryClient.invalidateQueries({ queryKey: ['job', id] });
      void queryClient.invalidateQueries({ queryKey: ['jobs'] });
    },
  });

  const handleDownload = async (kind: string) => {
    if (!id || !job || downloadingKind) return;
    setDownloadingKind(kind);
    try {
      await downloadJobFile(id, kind, getDefaultArtifactFilename(job, kind));
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail : '產物下載失敗';
      pushToast({ variant: 'error', title: msg });
    } finally {
      setDownloadingKind(null);
    }
  };

  const handleCopy = async () => {
    if (!fileQuery.data) return;
    try {
      await navigator.clipboard.writeText(fileQuery.data);
      pushToast({ variant: 'success', title: '已複製到剪貼板' });
    } catch {
      pushToast({ variant: 'error', title: '複製失敗' });
    }
  };

  if (jobQuery.isLoading) {
    return (
      <div className="p-8 flex justify-center">
        <Spinner label="載入任務詳情…" />
      </div>
    );
  }

  if (!job) {
    return (
      <div className="p-6">
        <EmptyState
          title="找不到指定任務"
          description={id ? `任務識別碼：${id}` : undefined}
          action={
            <Button variant="secondary" onClick={() => navigate('/studio/jobs')}>
              返回任務列表
            </Button>
          }
        />
      </div>
    );
  }

  const stageProgress = parseStageProgress(job.stage_progress);
  const elapsed = formatElapsed(job.started_at, job.finished_at);
  const availableDocx = DOCX_ARTIFACT_KINDS.filter((d) => availableSet.has(d.kind));
  const reqParams = job.request_params ?? {};
  const speakersText = typeof reqParams.speakers === 'string' && reqParams.speakers ? reqParams.speakers : null;
  const timingEngine = typeof reqParams.timing_engine === 'string' ? reqParams.timing_engine : null;
  const language = typeof reqParams.language === 'string' ? reqParams.language : null;
  const correctionLlmSpec = typeof reqParams.correction_llm === 'string' ? reqParams.correction_llm : null;
  const summaryLlmSpec = typeof reqParams.summary_llm === 'string' ? reqParams.summary_llm : null;

  // 解析 LLM 顯示名稱與本機/雲端徽章
  const providers = llmSettingsQuery.data?.providers ?? [];
  function getLlmInfo(spec: string | null): { label: string; isLocal: boolean } | null {
    if (!spec) return null;
    if (spec.startsWith('profile:')) {
      const name = spec.slice(8);
      const p = providers.find((pr) => pr.name === name);
      if (p) return { label: `${p.name} (${p.model})`, isLocal: p.effective_locality === 'local' };
      return { label: name, isLocal: false };
    }
    return { label: spec, isLocal: false };
  }
  const corrLlmInfo = getLlmInfo(correctionLlmSpec);
  const sumLlmInfo = getLlmInfo(summaryLlmSpec);
  const displayLlmInfo = corrLlmInfo || sumLlmInfo;

  const hasWarnings = job.warnings && job.warnings.length > 0;

  return (
    <div className="flex flex-col min-h-full">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2.5 min-w-0">
          <Link
            to="/studio/jobs"
            className="text-text-muted hover:text-text-main inline-flex items-center gap-1 text-ui-sm shrink-0"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            <span>任務列表</span>
          </Link>
          <span className="text-border">/</span>
          <h1 className="font-mono text-ui-title text-text-main truncate">
            {getJobDisplayTitle(job)}
          </h1>
          <StatusBadge status={job.job_status} />
          <Badge tone={job.kind === 'recording' ? 'primary' : 'neutral'}>
            {getJobKindLabel(job.kind)}
          </Badge>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {job.has_audio ? (
            <Button
              variant="danger"
              size="md"
              disabled={active || deleteAudioMutation.isPending}
              onClick={() => setDeleteAudioOpen(true)}
            >
              <Trash2 className="w-4 h-4" aria-hidden="true" />
              <span>清除錄音</span>
            </Button>
          ) : null}

          {!active && job.job_status !== 'failed' ? (
            <Button
              variant="secondary"
              size="md"
              disabled={rerunMutation.isPending}
              onClick={() => rerunMutation.mutate()}
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              <span>{rerunMutation.isPending ? '建立中…' : '以相同參數重跑'}</span>
            </Button>
          ) : null}

          <Button
            variant="secondary"
            size="md"
            disabled={active}
            onClick={() => navigate(`/studio/jobs/${job.job_id}/eval`)}
          >
            <BarChart3 className="w-4 h-4" aria-hidden="true" />
            <span>正確稿量測</span>
          </Button>

          <Button
            variant="primary"
            size="md"
            disabled={active}
            onClick={() => navigate(`/studio/jobs/${job.job_id}/review`)}
          >
            <FileCheck2 className="w-4 h-4" aria-hidden="true" />
            <span>開始審閱</span>
          </Button>
        </div>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4">
        {/* 進行中進度區塊 */}
        {active ? (
          <section
            aria-label="執行進度"
            className="rounded-md bg-primary-soft/30 border border-primary/40 p-4 flex flex-col gap-2.5"
          >
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-center gap-2.5">
                <Spinner
                  label={
                    job.job_status === 'queued'
                      ? '任務排隊等待中…'
                      : job.stage
                        ? `正在執行：${getStageLabel(job.stage)}`
                        : '正在執行處理流程…'
                  }
                />
                {job.llm_loading ? (
                  <Badge tone="warning">LLM 模型載入中</Badge>
                ) : null}
              </div>

              {job.queue_position !== null && job.queue_position !== undefined ? (
                <span className="text-ui-xs font-mono text-primary-accent tabular-nums">
                  佇列順位：第 {job.queue_position + 1} 位
                </span>
              ) : null}
            </div>

            {stageProgress ? (
              <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between text-ui-xs text-text-muted tabular-nums">
                  <span>段落進度</span>
                  <span>
                    {stageProgress.done} / {stageProgress.total} ({stageProgress.percent}%)
                  </span>
                </div>
                <div
                  role="progressbar"
                  aria-label="階段進度"
                  aria-valuemin={0}
                  aria-valuemax={stageProgress.total}
                  aria-valuenow={stageProgress.done}
                  className="h-2 w-full rounded-full bg-canvas border border-border overflow-hidden"
                >
                  <div
                    className="h-full bg-primary transition-[width] duration-200"
                    style={{ width: `${stageProgress.percent}%` }}
                  />
                </div>
              </div>
            ) : null}
          </section>
        ) : null}

        {/* 失敗錯誤訊息與重跑按鈕 */}
        {job.job_status === 'failed' ? (
          <section
            role="alert"
            aria-label="任務失敗原因"
            className="rounded-md bg-danger-soft border border-danger/50 p-4 flex items-start justify-between gap-4"
          >
            <div className="flex items-start gap-2.5 min-w-0">
              <AlertTriangle className="w-5 h-5 text-danger shrink-0 mt-0.5" aria-hidden="true" />
              <div className="flex flex-col gap-1 min-w-0">
                <h2 className="text-ui-md font-semibold text-danger">任務執行失敗</h2>
                <p className="text-ui-sm text-text-main break-words">
                  {job.error_message || '發生未預期的執行錯誤'}
                </p>
              </div>
            </div>
            <Button
              variant="danger-solid"
              size="md"
              disabled={rerunMutation.isPending}
              onClick={() => rerunMutation.mutate()}
              className="shrink-0"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              <span>{rerunMutation.isPending ? '建立中…' : '重跑任務'}</span>
            </Button>
          </section>
        ) : null}

        {/* 任務 Metadata 與警告 */}
        <div className={hasWarnings ? 'grid grid-cols-1 xl:grid-cols-[1fr_420px] gap-4' : ''}>
          <section
            className="rounded-md bg-surface border border-border p-4 grid grid-cols-1 sm:grid-cols-3 gap-4 text-ui-sm"
            aria-label="任務資訊"
          >
            <div className="flex flex-col gap-1">
              <span className="text-ui-xs text-text-muted">建立時間／耗時</span>
              <span className="font-mono text-text-main tabular-nums">
                {formatDateTime(job.created_at)}
              </span>
              <span className={`text-ui-xs tabular-nums ${elapsed ? 'text-success' : 'text-text-muted'}`}>
                {elapsed ? `已於 ${elapsed} 完成處理` : job.started_at ? '已開始處理' : '尚未開始'}
              </span>
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-ui-xs text-text-muted">音訊規格與領域</span>
              <span className="text-text-main tabular-nums">
                {job.audio_duration_sec ? `長度 ${formatDuration(job.audio_duration_sec)} · ` : ''}
                {job.domain_tag || '—'}
              </span>
              <span className="text-ui-xs text-text-muted">
                {[
                  timingEngine ? `計時 ${timingEngine}` : null,
                  language ? `語言 ${language}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ') || `ID: ${job.job_id}`}
              </span>
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-ui-xs text-text-muted">模型設定</span>
              {displayLlmInfo ? (
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-ui-xs text-text-main truncate">
                    {displayLlmInfo.label}
                  </span>
                  <span
                    className={`px-1 py-0.5 rounded text-[10px] font-mono shrink-0 ${
                      displayLlmInfo.isLocal
                        ? 'bg-success-soft text-success'
                        : 'bg-cloud-soft text-cloud'
                    }`}
                  >
                    {displayLlmInfo.isLocal ? '本機' : '雲端'}
                  </span>
                </div>
              ) : (
                <span className="text-text-main">跟隨系統預設</span>
              )}
              <span className="text-ui-xs text-text-muted truncate">
                說話者：{speakersText || '預設標籤'}
              </span>
            </div>
          </section>

          {hasWarnings ? (
            <section
              className="rounded-md bg-amber-bg/60 border border-amber-line/50 p-4 flex items-start gap-2.5"
              aria-label="處理警告"
            >
              <AlertTriangle className="w-4 h-4 text-amber-text shrink-0 mt-0.5" aria-hidden="true" />
              <div className="flex flex-col gap-1 text-ui-xs min-w-0">
                <span className="font-semibold text-amber-text">
                  {job.warnings!.length} 則處理警告
                </span>
                <ul className="list-disc pl-4 text-text-main space-y-0.5">
                  {job.warnings!.map((w, idx) => (
                    <li key={idx} className="break-words">
                      {w}
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          ) : null}
        </div>

        {/* 產物預覽與下載面板 */}
        <section
          className="flex-1 rounded-md bg-surface border border-border flex flex-col overflow-hidden"
          aria-label="產物預覽與下載"
        >
          <div className="px-4 border-b border-border bg-surface-elevated/40 flex items-center justify-between gap-4 flex-wrap">
            <div className="flex items-center gap-1" role="tablist" aria-label="產物預覽分頁">
              {PREVIEW_ARTIFACT_TABS.map((tab) => {
                const selected = activeTab === tab.kind;
                const available = availableSet.has(tab.kind);
                return (
                  <button
                    key={tab.kind}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => {
                      setUserPickedTab(true);
                      setActiveTab(tab.kind);
                    }}
                    className={`px-3 py-2.5 text-ui-sm border-b-2 transition-colors inline-flex items-center gap-1.5 ${
                      selected
                        ? 'font-medium text-primary-accent border-primary-accent'
                        : available
                          ? 'text-text-muted hover:text-text-main border-transparent'
                          : 'text-text-muted/50 border-transparent'
                    }`}
                  >
                    {TAB_ICONS[tab.kind]}
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-2 py-1.5 flex-wrap">
              {canPreviewCurrentTab && fileQuery.data ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={handleCopy}
                >
                  <ClipboardCopy className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>複製內容</span>
                </Button>
              ) : null}

              {canPreviewCurrentTab ? (
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={downloadingKind !== null}
                  onClick={() => handleDownload(activeTab)}
                >
                  <Download className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>
                    {downloadingKind === activeTab ? '下載中…' : `下載 ${activeTab}`}
                  </span>
                </Button>
              ) : null}

              {availableDocx.map((docxItem) => (
                <Button
                  key={docxItem.kind}
                  variant="secondary"
                  size="sm"
                  disabled={downloadingKind !== null}
                  onClick={() => handleDownload(docxItem.kind)}
                >
                  <Download className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>
                    {downloadingKind === docxItem.kind ? '下載中…' : `下載 ${docxItem.label}`}
                  </span>
                </Button>
              ))}
            </div>
          </div>

          <div className="flex-1 p-5 bg-canvas min-h-[280px]">
            {!availableSet.has(activeTab) ? (
              <EmptyState
                title="此產物尚未產出或未啟用"
                description={
                  active
                    ? '任務仍在處理中，完成後將自動更新可預覽產物'
                    : '此任務目前沒有產生這項產物'
                }
              />
            ) : fileQuery.isLoading ? (
              <div className="py-10 flex justify-center">
                <Spinner label="載入產物內容…" />
              </div>
            ) : fileQuery.isError ? (
              <EmptyState title="產物讀取失敗" description="請稍後再試或檢查檔案是否存在" />
            ) : activeTab === 'srt' ? (
              <div
                data-testid="artifact-preview-content"
                className="flex flex-col gap-4"
              >
                {parseSrtBlocks(fileQuery.data ?? '').map((block, idx) => (
                  <div
                    key={idx}
                    className="flex flex-col gap-0.5 border-l-2 border-border pl-3"
                  >
                    <span className="text-ui-xs text-text-muted tabular-nums">{block.index}</span>
                    <span className="text-ui-xs text-primary-accent tabular-nums font-mono">
                      {block.timeRange}
                    </span>
                    <span className="font-mono text-mono-sm text-text-main">
                      {highlightCorrectedSpans(block.text, correctedSpans)}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <div
                data-testid="artifact-preview-content"
                className="text-ui-base text-text-main leading-relaxed space-y-3 [&_h1]:text-page-title [&_h1]:font-semibold [&_h2]:text-ui-title [&_h2]:font-semibold [&_h3]:text-ui-md [&_h3]:font-semibold [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_code]:font-mono [&_code]:text-mono-sm [&_pre]:bg-surface [&_pre]:p-3 [&_pre]:rounded-md [&_pre]:overflow-x-auto"
              >
                <MarkdownContent>{fileQuery.data ?? ''}</MarkdownContent>
              </div>
            )}
          </div>
        </section>
      </div>

      <ConfirmDialog
        open={deleteAudioOpen}
        title="清除原始錄音"
        description="確定要永久刪除此任務保留的原始錄音檔嗎？刪除後將無法再以原音訊重跑 ASR，但逐字稿、字幕與會議總結仍會保留。"
        confirmLabel="確認清除"
        cancelLabel="取消"
        danger
        busy={deleteAudioMutation.isPending}
        onConfirm={() => deleteAudioMutation.mutate()}
        onCancel={() => setDeleteAudioOpen(false)}
      />
    </div>
  );
}
