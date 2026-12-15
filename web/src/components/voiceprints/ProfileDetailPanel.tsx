import { useQuery } from '@tanstack/react-query';
import { FileAudio, Import, Trash2, Upload } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { formatDateTime, getJobDisplayTitle } from '../jobs/jobFormatters';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { Spinner } from '../ui/Spinner';
import { AuthorizedAudio } from './AuthorizedAudio';
import { SpeakerPreviewPlayer } from './SpeakerPreviewPlayer';
import { useSpeakerPreviewAudio } from './useSpeakerPreviewAudio';
import {
  SAMPLE_LANGUAGE_OPTIONS,
  VOICEPRINT_AUDIO_ACCEPT,
  formatSampleLanguageLabel,
  formatSampleSourceLabel,
  formatVoiceprintModelLabel,
  hasSupportedVoiceprintAudioExtension,
  useDeleteVoiceprintSampleMutation,
  useImportVoiceprintSampleFromJobMutation,
  useJobSpeakersVoiceprintsQuery,
  useUploadVoiceprintSampleMutation,
  useVoiceprintProfileDetailQuery,
  voiceprintSampleAudioUrl,
  type VoiceprintSample,
} from './api';

interface ProfileDetailPanelProps {
  profileId: string;
}

export function ProfileDetailPanel({ profileId }: ProfileDetailPanelProps) {
  const { pushToast } = useToast();
  const detailQuery = useVoiceprintProfileDetailQuery(profileId);
  const uploadMutation = useUploadVoiceprintSampleMutation();
  const importMutation = useImportVoiceprintSampleFromJobMutation();
  const deleteSampleMutation = useDeleteVoiceprintSampleMutation();

  // 上傳表單狀態
  const fileInputId = useId();
  const uploadLangId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadLang, setUploadLang] = useState<string>('zh');
  const [uploadError, setUploadError] = useState<string | null>(null);

  // 從歷史任務匯入表單狀態
  const jobSelectId = useId();
  const speakerSelectId = useId();
  const importLangId = useId();
  const [selectedJobId, setSelectedJobId] = useState<string>('');
  const [selectedSpeaker, setSelectedSpeaker] = useState<string>('');
  const [importLang, setImportLang] = useState<string>('zh');
  const [importError, setImportError] = useState<string | null>(null);

  // 刪除單筆樣本確認對話框
  const [deletingSample, setDeletingSample] = useState<VoiceprintSample | null>(null);

  const jobsQuery = useQuery({
    queryKey: ['jobs', 'voiceprint-import-candidates'],
    queryFn: () =>
      apiRequest<Schemas['JobListResponse']>('/api/v1/jobs', {
        query: { limit: 50, offset: 0 },
      }),
  });

  const eligibleJobs = useMemo(() => {
    const items = jobsQuery.data?.jobs ?? [];
    return items.filter(
      (j) =>
        (j.job_status === 'llm_done' || j.job_status === 'human_reviewed') &&
        j.diarization_enabled !== false,
    );
  }, [jobsQuery.data]);

  const selectedJob = useMemo(
    () => eligibleJobs.find((j) => j.job_id === selectedJobId) ?? null,
    [eligibleJobs, selectedJobId],
  );

  const jobSpeakersQuery = useJobSpeakersVoiceprintsQuery(
    selectedJobId || undefined,
    Boolean(selectedJobId),
  );

  const availableSpeakers = useMemo(
    () => jobSpeakersQuery.data?.speakers ?? [],
    [jobSpeakersQuery.data],
  );
  const hasPlayableAudio = Boolean(jobSpeakersQuery.data?.has_playable_audio);
  const previewAudio = useSpeakerPreviewAudio({
    jobId: selectedJobId,
    hasPlayableAudio,
  });
  const selectedSpeakerInfo = useMemo(
    () => availableSpeakers.find((sp) => sp.speaker_label === selectedSpeaker) ?? null,
    [availableSpeakers, selectedSpeaker],
  );

  useEffect(() => {
    if (!selectedJob) return;
    const jobLang = selectedJob.request_params?.language;
    if (typeof jobLang === 'string' && ['zh', 'en', 'ja'].includes(jobLang)) {
      setImportLang(jobLang);
    }
  }, [selectedJob]);

  useEffect(() => {
    if (!selectedJobId) {
      setSelectedSpeaker('');
      return;
    }
    const firstEnrollable = availableSpeakers.find(
      (s) => Boolean(s.can_enroll_voiceprint || s.has_preview_clip),
    );
    setSelectedSpeaker(
      firstEnrollable?.speaker_label ?? availableSpeakers[0]?.speaker_label ?? '',
    );
  }, [selectedJobId, availableSpeakers]);

  async function handleUploadSubmit(e: FormEvent) {
    e.preventDefault();
    if (uploadMutation.isPending) return;

    if (!uploadFile) {
      setUploadError('請先選擇要上傳的語音檔案');
      return;
    }
    if (!hasSupportedVoiceprintAudioExtension(uploadFile.name)) {
      setUploadError('不支援的音訊格式，請選擇 m4a、mp3、wav、mp4 等常見音訊／視訊檔');
      return;
    }

    setUploadError(null);
    try {
      const res = await uploadMutation.mutateAsync({
        profileId,
        audio: uploadFile,
        language: uploadLang,
      });
      setUploadFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
      pushToast({
        variant: 'success',
        title: `已新增語音樣本（有效片段 ${res.duration_sec.toFixed(1)} 秒）`,
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setUploadError(err.detail);
      } else {
        setUploadError('上傳語音樣本失敗，請稍後再試');
      }
    }
  }

  async function handleImportSubmit(e: FormEvent) {
    e.preventDefault();
    if (importMutation.isPending) return;

    if (!selectedJobId) {
      setImportError('請選擇來源歷史任務');
      return;
    }
    if (!selectedSpeaker.trim()) {
      setImportError('請選擇或輸入說話者標籤（例如 SPEAKER_00）');
      return;
    }

    setImportError(null);
    try {
      const res = await importMutation.mutateAsync({
        profileId,
        body: {
          job_id: selectedJobId,
          speaker_label: selectedSpeaker.trim(),
          language: importLang,
        },
      });
      pushToast({
        variant: 'success',
        title: `已自任務匯入 ${selectedSpeaker.trim()} 樣本（${res.duration_sec.toFixed(1)} 秒）`,
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setImportError(err.detail);
      } else {
        setImportError('從任務匯入樣本失敗，請稍後再試');
      }
    }
  }

  async function handleConfirmDeleteSample() {
    if (!deletingSample || deleteSampleMutation.isPending) return;
    const target = deletingSample;
    await deleteSampleMutation.mutateAsync(target.sample_id);
    setDeletingSample(null);
    pushToast({
      variant: 'info',
      title: '已刪除該筆語音樣本並重算人物原型',
    });
  }

  if (detailQuery.isPending) {
    return (
      <div className="px-4 py-5 border-t border-border bg-canvas/50 flex justify-center">
        <Spinner label="載入人物樣本與原型明細中…" />
      </div>
    );
  }

  if (detailQuery.isError || !detailQuery.data) {
    return (
      <div className="px-4 py-4 border-t border-border bg-canvas/50 text-ui-sm text-danger flex items-center justify-between gap-3">
        <span>
          無法載入人物詳情：
          {detailQuery.error instanceof Error ? detailQuery.error.message : '未知錯誤'}
        </span>
        <Button variant="secondary" size="sm" onClick={() => void detailQuery.refetch()}>
          重新載入
        </Button>
      </div>
    );
  }

  const detail = detailQuery.data;
  const prototypes = detail.prototypes ?? [];
  const samples = detail.samples ?? [];

  return (
    <div
      data-testid={`voiceprint-detail-${profileId}`}
      className="px-4 py-4 border-t border-border bg-canvas/60 flex flex-col gap-4"
    >
      {/* 原型摘要 */}
      <div className="flex flex-col gap-2">
        <h3 className="text-ui-xs font-semibold text-text-muted uppercase tracking-wide">
          各模型可用原型摘要
        </h3>
        {prototypes.length === 0 ? (
          <p className="text-ui-xs text-text-muted">
            目前尚無任何模型原型，請上傳自然語音樣本或從歷史任務匯入以建立聲紋原型。
          </p>
        ) : (
          <div className="flex items-center gap-2 flex-wrap">
            {prototypes.map((pt) => (
              <div
                key={pt.embedding_model}
                className="px-2.5 py-1.5 rounded-md bg-surface border border-border text-ui-xs flex items-center gap-2"
              >
                <span className="font-medium text-text-main">
                  {formatVoiceprintModelLabel(pt.embedding_model)}
                </span>
                <span className="font-mono text-text-muted tabular-nums">
                  {pt.embedding_dim} 維 · {pt.sample_count} 筆樣本
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 雙欄：上傳自然語音樣本 + 從歷史任務匯入樣本 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <form
          noValidate
          onSubmit={(e) => void handleUploadSubmit(e)}
          className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-3"
        >
          <div className="flex items-center gap-2">
            <Upload className="w-4 h-4 text-primary-accent" aria-hidden="true" />
            <h3 className="text-ui-sm font-semibold text-text-main">上傳自然語音樣本</h3>
          </div>
          <p className="text-ui-xs text-text-muted">
            支援 m4a / mp3 / wav / mp4 等格式；系統會自動正規化並截取 2 至 20 秒乾淨單人語音。
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <label htmlFor={fileInputId} className="sm:col-span-2 flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">選擇語音檔案</span>
              <input
                ref={fileInputRef}
                id={fileInputId}
                type="file"
                accept={VOICEPRINT_AUDIO_ACCEPT}
                onChange={(e) => {
                  setUploadFile(e.target.files?.[0] ?? null);
                  setUploadError(null);
                }}
                className="text-ui-xs text-text-main file:mr-2 file:py-1 file:px-2.5 file:rounded file:border file:border-border file:bg-surface-elevated file:text-text-main file:text-ui-xs cursor-pointer"
              />
            </label>

            <label htmlFor={uploadLangId} className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">樣本語言</span>
              <select
                id={uploadLangId}
                value={uploadLang}
                onChange={(e) => setUploadLang(e.target.value)}
                className="h-8 px-2 rounded-md bg-canvas border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {SAMPLE_LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {uploadError ? (
            <div role="alert" className="text-ui-xs text-danger">
              {uploadError}
            </div>
          ) : null}

          <div className="flex justify-end">
            <Button type="submit" variant="primary" size="sm" disabled={uploadMutation.isPending}>
              <Upload className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{uploadMutation.isPending ? '抽取向量中…' : '上傳並建立樣本'}</span>
            </Button>
          </div>
        </form>

        <form
          noValidate
          onSubmit={(e) => void handleImportSubmit(e)}
          className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-3"
        >
          <audio
            ref={previewAudio.audioRef}
            preload="metadata"
            src={previewAudio.audioSrc ?? undefined}
            {...previewAudio.audioEventHandlers}
            className="hidden"
            aria-hidden="true"
          />

          <div className="flex items-center gap-2">
            <Import className="w-4 h-4 text-primary-accent" aria-hidden="true" />
            <h3 className="text-ui-sm font-semibold text-text-main">從歷史任務匯入樣本</h3>
          </div>
          <p className="text-ui-xs text-text-muted">
            挑選已完成且具說話者區分之會議任務與 SPEAKER 標籤，可先試聽代表段落再按需擷取乾淨片段入庫。
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <label htmlFor={jobSelectId} className="sm:col-span-2 flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">來源歷史任務</span>
              <select
                id={jobSelectId}
                value={selectedJobId}
                onChange={(e) => {
                  setSelectedJobId(e.target.value);
                  setImportError(null);
                }}
                className="h-8 px-2 rounded-md bg-canvas border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="">請選擇已完成任務…</option>
                {eligibleJobs.map((job) => (
                  <option key={job.job_id} value={job.job_id}>
                    {getJobDisplayTitle(job)}
                  </option>
                ))}
              </select>
            </label>

            <label htmlFor={importLangId} className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">匯入語音語言</span>
              <select
                id={importLangId}
                value={importLang}
                onChange={(e) => setImportLang(e.target.value)}
                className="h-8 px-2 rounded-md bg-canvas border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {SAMPLE_LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <label htmlFor={speakerSelectId} className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">說話者標籤</span>
            {availableSpeakers.length > 0 ? (
              <select
                id={speakerSelectId}
                value={selectedSpeaker}
                onChange={(e) => {
                  previewAudio.pause();
                  setSelectedSpeaker(e.target.value);
                  setImportError(null);
                }}
                className="h-8 px-2 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {availableSpeakers.map((sp) => {
                  const canEnroll = Boolean(sp.can_enroll_voiceprint || sp.has_preview_clip);
                  return (
                    <option key={sp.speaker_label} value={sp.speaker_label}>
                      {sp.speaker_label}
                      {sp.display_name ? ` (${sp.display_name})` : ''}
                      {canEnroll ? '' : ' — 無可用錄音／片段'}
                    </option>
                  );
                })}
              </select>
            ) : (
              <input
                id={speakerSelectId}
                type="text"
                value={selectedSpeaker}
                disabled={!selectedJobId}
                onChange={(e) => {
                  previewAudio.pause();
                  setSelectedSpeaker(e.target.value);
                  setImportError(null);
                }}
                placeholder={selectedJobId ? '例如 SPEAKER_00' : '請先選擇上方來源任務'}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main disabled:opacity-50"
              />
            )}
          </label>

          {selectedJobId && selectedSpeakerInfo ? (
            <div className="rounded-md bg-canvas border border-border px-2.5 py-2 flex flex-col gap-1.5">
              <span className="text-ui-xs font-medium text-text-muted">
                說話者試聽預覽（{selectedSpeakerInfo.speaker_label}）
              </span>
              <SpeakerPreviewPlayer
                jobId={selectedJobId}
                speakerLabel={selectedSpeakerInfo.speaker_label}
                hasPlayableAudio={hasPlayableAudio}
                hasPreviewClip={selectedSpeakerInfo.has_preview_clip}
                previewSegments={selectedSpeakerInfo.preview_segments ?? []}
                controller={previewAudio}
              />
            </div>
          ) : null}

          {importError ? (
            <div role="alert" className="text-ui-xs text-danger">
              {importError}
            </div>
          ) : null}

          <div className="flex justify-end">
            <Button type="submit" variant="secondary" size="sm" disabled={importMutation.isPending}>
              <Import className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{importMutation.isPending ? '匯入中…' : '從任務匯入樣本'}</span>
            </Button>
          </div>
        </form>
      </div>

      {/* 樣本清單 */}
      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <h3 className="text-ui-xs font-semibold text-text-muted uppercase tracking-wide">
            保留的乾淨語音樣本（{samples.length} 筆）
          </h3>
        </div>

        {samples.length === 0 ? (
          <div className="rounded-md bg-surface border border-border px-3.5 py-3 text-ui-xs text-text-muted">
            尚無保留語音樣本。
          </div>
        ) : (
          <ul className="flex flex-col gap-2">
            {samples.map((sample) => (
              <li
                key={sample.sample_id}
                className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex items-center justify-between gap-3 flex-wrap"
              >
                <div className="flex flex-col gap-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <FileAudio className="w-3.5 h-3.5 text-primary-accent shrink-0" aria-hidden="true" />
                    <Badge tone="neutral">{formatSampleSourceLabel(sample.source_type)}</Badge>
                    <Badge tone="primary">{formatSampleLanguageLabel(sample.language)}</Badge>
                    <span className="font-mono text-ui-xs font-medium text-text-main tabular-nums">
                      {sample.duration_sec.toFixed(1)} 秒
                    </span>
                    {(sample.embedding_models ?? []).map((m) => (
                      <Badge key={m} tone="success">
                        {formatVoiceprintModelLabel(m)}
                      </Badge>
                    ))}
                  </div>
                  <div className="flex items-center gap-3 text-ui-xs text-text-muted flex-wrap">
                    <span className="font-mono tabular-nums">
                      建立：{formatDateTime(sample.created_at)}
                    </span>
                    {sample.source_job_id ? (
                      <span className="font-mono">
                        來源任務：{sample.source_job_id}
                        {sample.source_speaker_label ? ` / ${sample.source_speaker_label}` : ''}
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="flex items-center gap-2.5 flex-wrap">
                  <AuthorizedAudio
                    src={voiceprintSampleAudioUrl(sample.sample_id)}
                    ariaLabel={`試聽樣本 ${sample.sample_id}`}
                  />
                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setDeletingSample(sample)}
                  >
                    <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>刪除樣本</span>
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>

      <ConfirmDialog
        open={deletingSample !== null}
        title="確認刪除此筆語音樣本"
        description="將移除此筆樣本紀錄、向量與磁碟保留的乾淨音訊檔，並同步重新計算該人物的聲紋原型。"
        confirmLabel="確認刪除"
        cancelLabel="取消"
        danger
        busy={deleteSampleMutation.isPending}
        onConfirm={() => void handleConfirmDeleteSample()}
        onCancel={() => {
          if (!deleteSampleMutation.isPending) setDeletingSample(null);
        }}
      />
    </div>
  );
}
