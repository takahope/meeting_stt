import { useMutation, useQuery } from '@tanstack/react-query';
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  FileAudio,
  FileJson,
  Play,
  Upload,
  X,
} from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { CreateDomainModal } from '../../components/glossary/CreateDomainModal';
import {
  CREATE_DOMAIN_OPTION_VALUE,
  useGlossaryDomainsQuery,
  useGlossaryStatsQuery,
} from '../../components/glossary/api';
import { formatDuration, formatFileSize } from '../../components/jobs/jobFormatters';
import { stripFileExtension } from '../../components/oneclick/formatters';
import { Button } from '../../components/ui/Button';
import { KNOWN_DIARIZATIONS, KNOWN_ENGINES } from '../../lib/pipelineOptions';

type JobInputMode = 'recording' | 'raw_asr';

const ASR_ENGINE_OPTIONS = KNOWN_ENGINES;
const DIARIZATION_BACKEND_OPTIONS = KNOWN_DIARIZATIONS;
const SUPPORTED_AUDIO_EXTENSIONS = ['.m4a', '.mp3', '.mp4', '.wav'] as const;

interface RawAsrPreview {
  segmentCount: number;
  engines: string[];
  speakers: string[];
  diarizationBackend: string | null;
}

function hasSupportedAudioExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return SUPPORTED_AUDIO_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function isJsonFile(file: File): boolean {
  return file.name.toLowerCase().endsWith('.json') || file.type === 'application/json';
}

function tryInspectRawAsr(text: string): RawAsrPreview | null {
  try {
    const parsed = JSON.parse(text) as {
      diarization_backend?: unknown;
      segments?: Array<{ speaker?: unknown; results?: Record<string, unknown> }>;
    };
    if (!parsed || !Array.isArray(parsed.segments)) return null;
    const engineSet = new Set<string>();
    const speakerSet = new Set<string>();
    for (const seg of parsed.segments) {
      if (typeof seg.speaker === 'string' && seg.speaker.trim()) {
        speakerSet.add(seg.speaker.trim());
      }
      if (seg.results && typeof seg.results === 'object') {
        for (const k of Object.keys(seg.results)) {
          engineSet.add(k);
        }
      }
    }
    return {
      segmentCount: parsed.segments.length,
      engines: Array.from(engineSet),
      speakers: Array.from(speakerSet),
      diarizationBackend:
        typeof parsed.diarization_backend === 'string' ? parsed.diarization_backend : null,
    };
  } catch {
    return null;
  }
}

export function NewJobPage() {
  const navigate = useNavigate();
  const fileInputId = useId();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const submittingRef = useRef(false);

  const [mode, setMode] = useState<JobInputMode>('recording');

  // 錄音模式檔案狀態
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [audioDuration, setAudioDuration] = useState<number | null>(null);
  const [title, setTitle] = useState('');
  const [recordingSpeakers, setRecordingSpeakers] = useState('');

  // raw_asr.json 模式檔案狀態
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<RawAsrPreview | null>(null);
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({});
  const [speakersFallback, setSpeakersFallback] = useState('');

  const [dragActive, setDragActive] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [pipelineError, setPipelineError] = useState<string | null>(null);

  // 管線參數（預設由 /api/v1/settings/pipeline 同步）
  const [engines, setEngines] = useState<string[]>(['cohere', 'breeze', 'qwen3']);
  const [timingEngine, setTimingEngine] = useState('cohere');
  const [engineConcurrency, setEngineConcurrency] = useState('3');
  const [diarizationEnabled, setDiarizationEnabled] = useState(true);
  const [diarizationBackend, setDiarizationBackend] = useState('nemotron3');
  const [lastNonNoneDiarization, setLastNonNoneDiarization] = useState('nemotron3');

  const [language, setLanguage] = useState('zh');
  const [domain, setDomain] = useState('');
  const [createDomainOpen, setCreateDomainOpen] = useState(false);
  const [correctionLlm, setCorrectionLlm] = useState('');
  const [summaryLlm, setSummaryLlm] = useState('');
  const [noCorrection, setNoCorrection] = useState(false);
  const [noSummary, setNoSummary] = useState(false);
  const [docx, setDocx] = useState(false);
  const [localOnly, setLocalOnly] = useState(false);

  const touchedRef = useRef<Set<string>>(new Set());
  const appliedPipelineRef = useRef(false);

  const statusQuery = useQuery({
    queryKey: ['system-status'],
    queryFn: () => apiRequest<Schemas['SystemStatusResponse']>('/api/v1/system/status'),
    staleTime: 4000,
  });

  const pipelineQuery = useQuery({
    queryKey: ['settings', 'pipeline'],
    queryFn: () => apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline'),
  });

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const domainsQuery = useGlossaryDomainsQuery();
  const statsQuery = useGlossaryStatsQuery();

  const isRed = statusQuery.data?.ready === 'red';
  const redReasons = statusQuery.data?.reasons ?? [];

  useEffect(() => {
    const pl = pipelineQuery.data;
    if (!pl || appliedPipelineRef.current) return;
    appliedPipelineRef.current = true;

    const touched = touchedRef.current;

    const initialEngines =
      pl.engines && pl.engines.length > 0
        ? pl.engines
        : pl.effective_engines && pl.effective_engines.length > 0
          ? pl.effective_engines
          : ['cohere', 'breeze', 'qwen3'];

    if (!touched.has('engines')) {
      setEngines(initialEngines);
    }

    if (!touched.has('timingEngine')) {
      const nextTiming = pl.timing_engine ?? pl.effective_timing_engine ?? 'cohere';
      setTimingEngine(initialEngines.includes(nextTiming) ? nextTiming : initialEngines[0]);
    }

    if (!touched.has('engineConcurrency')) {
      setEngineConcurrency(
        String(pl.engine_concurrency ?? pl.effective_engine_concurrency ?? 3),
      );
    }

    if (!touched.has('diarization')) {
      const effDiar = pl.diarization ?? pl.effective_diarization ?? 'nemotron3';
      if (effDiar === 'none') {
        setDiarizationEnabled(false);
        setDiarizationBackend('nemotron3');
        setLastNonNoneDiarization('nemotron3');
      } else {
        setDiarizationEnabled(true);
        setDiarizationBackend(effDiar);
        setLastNonNoneDiarization(effDiar);
      }
    }

    if (!touched.has('language')) {
      setLanguage(pl.language ?? pl.effective_language ?? 'zh');
    }
    if (!touched.has('domain')) {
      setDomain(pl.domain ?? '');
    }
    if (!touched.has('noCorrection')) {
      setNoCorrection(pl.no_correction ?? pl.effective_no_correction ?? false);
    }
    if (!touched.has('noSummary')) {
      setNoSummary(pl.no_summary ?? pl.effective_no_summary ?? true);
    }
    if (!touched.has('docx')) {
      setDocx(pl.docx ?? pl.effective_docx ?? false);
    }
  }, [pipelineQuery.data]);

  // 客戶端偵測音訊長度（與一鍵頁相同，jsdom 無 createObjectURL 時略過）
  useEffect(() => {
    if (!audioFile) {
      setAudioDuration(null);
      return;
    }
    if (typeof URL.createObjectURL !== 'function') {
      setAudioDuration(null);
      return;
    }
    let cancelled = false;
    const url = URL.createObjectURL(audioFile);
    const audio = document.createElement('audio');
    audio.preload = 'metadata';
    audio.src = url;
    const onLoaded = () => {
      if (!cancelled) {
        setAudioDuration(Number.isFinite(audio.duration) ? Math.floor(audio.duration) : null);
      }
      URL.revokeObjectURL(url);
    };
    const onError = () => {
      if (!cancelled) {
        setAudioDuration(null);
      }
      URL.revokeObjectURL(url);
    };
    audio.addEventListener('loadedmetadata', onLoaded, { once: true });
    audio.addEventListener('error', onError, { once: true });
    return () => {
      cancelled = true;
      audio.removeEventListener('loadedmetadata', onLoaded);
      audio.removeEventListener('error', onError);
      URL.revokeObjectURL(url);
    };
  }, [audioFile]);

  const providers = useMemo(
    () => llmSettingsQuery.data?.providers ?? [],
    [llmSettingsQuery.data?.providers],
  );
  const serviceLocalOnly = llmSettingsQuery.data?.privacy === 'local-only';
  const effectiveLocalOnly = localOnly || serviceLocalOnly;

  const cloudProfileSet = useMemo(() => {
    const set = new Set<string>();
    for (const p of providers) {
      if (p.effective_locality !== 'local') {
        set.add(`profile:${p.name}`);
      }
    }
    return set;
  }, [providers]);

  useEffect(() => {
    if (!effectiveLocalOnly) return;
    if (correctionLlm && cloudProfileSet.has(correctionLlm)) {
      setCorrectionLlm('');
    }
    if (summaryLlm && cloudProfileSet.has(summaryLlm)) {
      setSummaryLlm('');
    }
  }, [effectiveLocalOnly, cloudProfileSet, correctionLlm, summaryLlm]);

  const domainOptions = useMemo(() => {
    const names = (domainsQuery.data?.domains ?? []).map((d) => d.name);
    const statsNames = statsQuery.data?.domains ?? [];
    const opts = new Set<string>([...names, ...statsNames]);
    if (domain) opts.add(domain);
    return Array.from(opts);
  }, [domainsQuery.data, statsQuery.data, domain]);

  const diarizationBackendOptions = useMemo(() => {
    const opts: string[] = [...DIARIZATION_BACKEND_OPTIONS];
    if (diarizationBackend && diarizationBackend !== 'none' && !opts.includes(diarizationBackend)) {
      opts.push(diarizationBackend);
    }
    return opts;
  }, [diarizationBackend]);

  const timingEngineOptions = useMemo(() => {
    if (mode === 'recording') {
      return engines.length > 0 ? engines : [...ASR_ENGINE_OPTIONS];
    }
    return [...ASR_ENGINE_OPTIONS];
  }, [mode, engines]);

  useEffect(() => {
    if (mode === 'recording' && engines.length > 0 && !engines.includes(timingEngine)) {
      setTimingEngine(engines[0]);
    }
  }, [mode, engines, timingEngine]);

  const selectedCorrProvider = useMemo(
    () => providers.find((p) => `profile:${p.name}` === correctionLlm),
    [providers, correctionLlm],
  );
  const selectedSumProvider = useMemo(
    () => providers.find((p) => `profile:${p.name}` === summaryLlm),
    [providers, summaryLlm],
  );

  const createJobMutation = useMutation({
    mutationFn: (payload: { endpoint: '/api/v1/recordings' | '/api/v1/jobs'; formData: FormData }) =>
      apiRequest<Schemas['CreateJobAcceptedResponse']>(payload.endpoint, {
        method: 'POST',
        body: payload.formData,
      }),
    onSuccess: (res) => {
      navigate(`/studio/jobs/${res.job_id}`);
    },
    onSettled: () => {
      submittingRef.current = false;
    },
  });

  const handleSelectRawAsrFile = (file: File | null) => {
    setFileError(null);
    setSelectedFile(file);
    setPreview(null);
    setSpeakerNames({});
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (evt) => {
      const txt = evt.target?.result as string;
      if (typeof txt !== 'string') return;
      const p = tryInspectRawAsr(txt);
      setPreview(p);
      if (p) {
        setSpeakerNames(Object.fromEntries(p.speakers.map((s) => [s, ''])));
      }
    };
    reader.readAsText(file);
  };

  const handleSelectAudioFile = (file: File | null) => {
    setFileError(null);
    setAudioFile(file);
    if (!file) {
      setAudioDuration(null);
      return;
    }
    setTitle(stripFileExtension(file.name));
  };

  const handleIncomingFile = (file: File | null) => {
    if (!file) {
      if (mode === 'recording') {
        handleSelectAudioFile(null);
      } else {
        handleSelectRawAsrFile(null);
      }
      return;
    }

    if (hasSupportedAudioExtension(file.name)) {
      setMode('recording');
      handleSelectAudioFile(file);
      return;
    }

    if (isJsonFile(file)) {
      setMode('raw_asr');
      handleSelectRawAsrFile(file);
      return;
    }

    setFileError('不支援的檔案格式，請選擇錄音檔（.m4a、.mp3、.mp4、.wav）或 raw_asr.json');
  };

  const handleToggleEngine = (eng: string, checked: boolean) => {
    setPipelineError(null);
    if (!checked) {
      if (engines.length <= 1 && engines.includes(eng)) {
        return;
      }
      const nextEngines = engines.filter((e) => e !== eng);
      touchedRef.current.add('engines');
      setEngines(nextEngines);
      if (timingEngine === eng && nextEngines.length > 0) {
        touchedRef.current.add('timingEngine');
        setTimingEngine(nextEngines[0]);
      }
      return;
    }
    if (engines.includes(eng)) return;
    const nextEngines = ASR_ENGINE_OPTIONS.filter((e) => e === eng || engines.includes(e));
    touchedRef.current.add('engines');
    setEngines(nextEngines);
  };

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(true);
  };

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
    const file = e.dataTransfer.files?.[0] ?? null;
    if (file) {
      handleIncomingFile(file);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (submittingRef.current || createJobMutation.isPending) return;

    const touched = touchedRef.current;

    const appendCommonFields = (fd: FormData) => {
      if (touched.has('language') && language) fd.append('language', language);
      if (touched.has('domain') && domain.trim()) fd.append('domain', domain.trim());
      if (touched.has('noCorrection')) fd.append('no_correction', String(noCorrection));
      if (touched.has('noSummary')) fd.append('no_summary', String(noSummary));
      if (touched.has('docx')) fd.append('docx', String(docx));
      fd.append('local_only', String(localOnly));
      if (!noCorrection && correctionLlm) {
        fd.append('correction_llm', correctionLlm);
      }
      if (!noSummary && summaryLlm) {
        fd.append('summary_llm', summaryLlm);
      }
    };

    if (mode === 'recording') {
      if (isRed) return;
      if (!audioFile) {
        setFileError('請先選擇或拖放錄音檔（.m4a、.mp3、.mp4、.wav）');
        return;
      }
      if (engines.length === 0) {
        setPipelineError('至少需啟用一個 ASR 引擎');
        return;
      }
      const parsedConcurrency = Number(engineConcurrency);
      if (!Number.isInteger(parsedConcurrency) || parsedConcurrency < 1) {
        setPipelineError('並行數須為正整數');
        return;
      }

      setFileError(null);
      setPipelineError(null);
      submittingRef.current = true;

      const fd = new FormData();
      fd.append('audio', audioFile);
      if (title.trim()) {
        fd.append('title', title.trim());
      }
      if (diarizationEnabled && recordingSpeakers.trim()) {
        fd.append('speakers', recordingSpeakers.trim());
      }
      if (touched.has('engines')) {
        fd.append('engines', engines.join(','));
      }
      if (touched.has('timingEngine') && timingEngine) {
        fd.append('timing_engine', timingEngine);
      }
      if (touched.has('engineConcurrency')) {
        fd.append('engine_concurrency', String(parsedConcurrency));
      }
      if (touched.has('diarization')) {
        fd.append('diarization', diarizationEnabled ? diarizationBackend : 'none');
      }
      appendCommonFields(fd);

      createJobMutation.mutate({ endpoint: '/api/v1/recordings', formData: fd });
      return;
    }

    if (!selectedFile) {
      setFileError('請先選擇或拖放 raw_asr.json 檔案');
      return;
    }

    submittingRef.current = true;
    const fd = new FormData();
    fd.append('raw_asr', selectedFile);

    if (preview?.diarizationBackend !== 'none') {
      let speakersStr = '';
      if (preview && preview.speakers.length > 0) {
        speakersStr = Object.entries(speakerNames)
          .filter(([, v]) => v.trim())
          .map(([k, v]) => `${k}=${v.trim()}`)
          .join(',');
      } else if (speakersFallback.trim()) {
        speakersStr = speakersFallback.trim();
      }
      if (speakersStr) fd.append('speakers', speakersStr);
    }

    if (touched.has('timingEngine') && timingEngine) fd.append('timing_engine', timingEngine);
    appendCommonFields(fd);

    createJobMutation.mutate({ endpoint: '/api/v1/jobs', formData: fd });
  };

  const detectedSpeakers = preview?.speakers ?? [];
  const hasDetectedSpeakers = detectedSpeakers.length > 0;
  const rawAsrNoDiarization = preview?.diarizationBackend === 'none';
  const submitDisabled = createJobMutation.isPending || (mode === 'recording' && isRed);

  return (
    <>
      <form onSubmit={handleSubmit} className="flex flex-col min-h-full">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2.5">
          <Link
            to="/studio/jobs"
            className="text-text-muted hover:text-text-main inline-flex items-center gap-1 text-ui-sm"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            <span>任務列表</span>
          </Link>
          <span className="text-border">/</span>
          <h1 className="text-page-title text-text-main">新建任務</h1>
        </div>
        <div className="flex items-center gap-2.5">
          <Button variant="secondary" size="md" onClick={() => navigate('/studio/jobs')}>
            取消
          </Button>
          <Button type="submit" variant="primary" size="md" disabled={submitDisabled}>
            <Play className="w-4 h-4" aria-hidden="true" />
            <span>{createJobMutation.isPending ? '建立中…' : '建立並開始處理'}</span>
          </Button>
        </div>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-5">
        {/* 頂部模式切換分段按鈕 */}
        <div className="flex items-center justify-between gap-4 flex-wrap">
          <div
            role="tablist"
            aria-label="任務建立模式"
            className="inline-flex items-center rounded-md bg-surface border border-border p-1 gap-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'recording'}
              onClick={() => {
                setMode('recording');
                setFileError(null);
              }}
              className={`px-3 py-1.5 rounded text-ui-sm font-medium transition-colors inline-flex items-center gap-1.5 ${
                mode === 'recording'
                  ? 'bg-primary text-on-primary'
                  : 'text-text-muted hover:text-text-main'
              }`}
            >
              <FileAudio className="w-4 h-4" aria-hidden="true" />
              <span>上傳錄音檔</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'raw_asr'}
              onClick={() => {
                setMode('raw_asr');
                setFileError(null);
              }}
              className={`px-3 py-1.5 rounded text-ui-sm font-medium transition-colors inline-flex items-center gap-1.5 ${
                mode === 'raw_asr'
                  ? 'bg-primary text-on-primary'
                  : 'text-text-muted hover:text-text-main'
              }`}
            >
              <FileJson className="w-4 h-4" aria-hidden="true" />
              <span>匯入 raw_asr.json</span>
            </button>
          </div>
          <span className="text-ui-xs text-text-muted">
            拖放音訊檔或 raw_asr.json 時會自動切換對應模式
          </span>
        </div>

        {/* 錄音模式系統紅燈警告橫幅 */}
        {mode === 'recording' && isRed ? (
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
              <p className="text-ui-xs text-text-muted">
                您仍可切換至「匯入 raw_asr.json」模式建立審閱與校正任務。
              </p>
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 lg:grid-cols-[1fr_440px] gap-5 items-start">
          {/* 左欄：檔案上傳與說話者對應 */}
          <div className="flex flex-col gap-5">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
              aria-label={mode === 'recording' ? '上傳會議錄音' : '上傳 raw_asr.json'}
            >
              <div className="flex items-center justify-between">
                <h2 className="text-ui-md font-semibold text-text-main">
                  {mode === 'recording'
                    ? '1. 上傳會議錄音（.m4a、.mp3、.mp4、.wav）'
                    : '1. 上傳多引擎 ASR 結果（raw_asr.json）'}
                </h2>
                <span className="text-ui-xs text-text-muted">支援拖放或點擊選取單檔</span>
              </div>

              <input
                ref={fileInputRef}
                id={fileInputId}
                type="file"
                accept=".m4a,.mp3,.mp4,.wav,audio/*,video/mp4,.json,application/json"
                aria-label={
                  mode === 'recording' ? '選擇錄音檔或 raw_asr.json 檔案' : '選擇 raw_asr.json 檔案'
                }
                className="sr-only"
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  handleIncomingFile(file);
                }}
              />

              <div
                data-testid="raw-asr-dropzone"
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                className={`rounded-md border border-dashed p-5 transition-colors ${
                  dragActive
                    ? 'border-primary bg-primary-soft/20'
                    : (mode === 'recording' ? audioFile : selectedFile)
                      ? 'border-primary/50 bg-canvas'
                      : 'border-border bg-canvas'
                }`}
              >
                {mode === 'recording' ? (
                  audioFile ? (
                    <div className="flex items-center justify-between gap-4">
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="w-10 h-10 rounded-md bg-primary-soft text-primary-accent flex items-center justify-center shrink-0">
                          <FileAudio className="w-5 h-5" aria-hidden="true" />
                        </div>
                        <div className="min-w-0">
                          <div className="font-mono text-ui-sm text-text-main font-medium truncate">
                            {audioFile.name}
                          </div>
                          <div className="text-ui-xs text-text-muted tabular-nums mt-0.5">
                            {formatFileSize(audioFile.size)}
                            {audioDuration != null ? ` · ${formatDuration(audioDuration)}` : ''}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => fileInputRef.current?.click()}
                        >
                          更換檔案
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label="清除已選檔案"
                          onClick={() => {
                            handleSelectAudioFile(null);
                            if (fileInputRef.current) fileInputRef.current.value = '';
                          }}
                        >
                          <X className="w-4 h-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-col items-center justify-center gap-2 py-4 text-center">
                      <Upload className="w-6 h-6 text-text-muted" aria-hidden="true" />
                      <p className="text-ui-sm text-text-main">
                        將錄音檔（<code className="font-mono text-primary-accent">.m4a</code>、
                        <code className="font-mono text-primary-accent">.mp3</code>、
                        <code className="font-mono text-primary-accent">.mp4</code>、
                        <code className="font-mono text-primary-accent">.wav</code>）拖放到此處，或點擊選取檔案
                      </p>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => fileInputRef.current?.click()}
                      >
                        選取檔案
                      </Button>
                    </div>
                  )
                ) : selectedFile ? (
                  <div className="flex items-center justify-between gap-4">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-10 h-10 rounded-md bg-primary-soft text-primary-accent flex items-center justify-center shrink-0">
                        <FileJson className="w-5 h-5" aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <div className="font-mono text-ui-sm text-text-main font-medium truncate">
                          {selectedFile.name}
                        </div>
                        <div className="text-ui-xs text-text-muted tabular-nums mt-0.5">
                          {formatFileSize(selectedFile.size)}
                          {preview
                            ? ` · ${preview.segmentCount} 個段落${
                                preview.engines.length > 0 ? ` · 引擎：${preview.engines.join('、')}` : ''
                              }`
                            : ''}
                        </div>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => fileInputRef.current?.click()}
                      >
                        更換檔案
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label="清除已選檔案"
                        onClick={() => {
                          handleSelectRawAsrFile(null);
                          if (fileInputRef.current) fileInputRef.current.value = '';
                        }}
                      >
                        <X className="w-4 h-4" aria-hidden="true" />
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex flex-col items-center justify-center gap-2 py-4 text-center">
                    <Upload className="w-6 h-6 text-text-muted" aria-hidden="true" />
                    <p className="text-ui-sm text-text-main">
                      將 <code className="font-mono text-primary-accent">raw_asr.json</code> 拖放到此處，或點擊選取檔案
                    </p>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => fileInputRef.current?.click()}
                    >
                      選取檔案
                    </Button>
                  </div>
                )}
              </div>

              {mode === 'recording' ? (
                <label className="flex flex-col gap-1.5 pt-1">
                  <span className="text-ui-xs font-medium text-text-muted">會議名稱（title）</span>
                  <input
                    type="text"
                    aria-label="會議名稱"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="選填會議名稱（預設為檔名）"
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  />
                </label>
              ) : null}

              {fileError ? (
                <p role="alert" className="text-ui-xs text-danger">
                  {fileError}
                </p>
              ) : null}
            </section>

            {/* 說話者對應區塊：錄音模式未啟用說話者辨識時隱藏 */}
            {mode === 'recording' ? (
              diarizationEnabled ? (
                <section
                  className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
                  aria-label="說話者對應"
                >
                  <h2 className="text-ui-md font-semibold text-text-main">2. 說話者對應（Display Name）</h2>
                  <label className="flex flex-col gap-1.5">
                    <span className="text-ui-xs font-medium text-text-muted">說話者對應（speakers）</span>
                    <input
                      type="text"
                      aria-label="說話者對應"
                      value={recordingSpeakers}
                      onChange={(e) => setRecordingSpeakers(e.target.value)}
                      placeholder="SPEAKER_00=王經理,SPEAKER_01=林工程師"
                      className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
                    />
                    <span className="text-ui-xs text-text-muted">
                      以逗號分隔 <code className="font-mono">說話者標籤=顯示名稱</code>（選填，僅套用於匯出產物）
                    </span>
                  </label>
                </section>
              ) : null
            ) : (
              <section
                className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
                aria-label="說話者對應"
              >
                <div className="flex items-center justify-between">
                  <h2 className="text-ui-md font-semibold text-text-main">2. 說話者對應（Display Name）</h2>
                  {!rawAsrNoDiarization && hasDetectedSpeakers ? (
                    <span className="text-ui-xs text-text-muted tabular-nums">
                      偵測到 {detectedSpeakers.length} 位說話者
                    </span>
                  ) : null}
                </div>

                {rawAsrNoDiarization ? (
                  <p className="text-ui-sm text-text-muted bg-canvas border border-border rounded-md px-3 py-2.5">
                    此檔案未啟用說話者辨識（靜音切分），不需設定說話者對應。
                  </p>
                ) : hasDetectedSpeakers ? (
                  <div className="divide-y divide-border rounded-md border border-border bg-canvas overflow-hidden">
                    {detectedSpeakers.map((spk) => (
                      <div key={spk} className="px-3.5 py-2.5 flex items-center gap-4">
                        <span className="font-mono text-ui-sm text-text-muted w-32 shrink-0">{spk}</span>
                        <ArrowRight className="w-4 h-4 text-text-muted shrink-0" aria-hidden="true" />
                        <input
                          type="text"
                          aria-label={`${spk} 顯示名稱`}
                          value={speakerNames[spk] ?? ''}
                          onChange={(e) =>
                            setSpeakerNames((prev) => ({ ...prev, [spk]: e.target.value }))
                          }
                          placeholder={spk}
                          className="flex-1 h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main font-mono"
                        />
                      </div>
                    ))}
                  </div>
                ) : (
                  <label className="flex flex-col gap-1.5">
                    <span className="text-ui-xs font-medium text-text-muted">說話者對應（speakers）</span>
                    <input
                      type="text"
                      aria-label="說話者對應"
                      value={speakersFallback}
                      onChange={(e) => setSpeakersFallback(e.target.value)}
                      placeholder="SPEAKER_00=王經理,SPEAKER_01=林工程師"
                      className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
                    />
                    <span className="text-ui-xs text-text-muted">
                      以逗號分隔 <code className="font-mono">說話者標籤=顯示名稱</code>（選填，僅套用於匯出產物）
                    </span>
                  </label>
                )}
              </section>
            )}
          </div>

          {/* 右欄：管線、LLM 與處理選項 */}
          <div className="flex flex-col gap-5">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
              aria-label="管線與領域設定"
            >
              <h2 className="text-ui-md font-semibold text-text-main">3. 管線與領域設定</h2>

              {mode === 'recording' ? (
                <>
                  <div className="flex flex-col gap-1.5">
                    <span className="text-ui-xs font-medium text-text-muted">
                      啟用的 ASR 引擎（engines）
                    </span>
                    <div
                      role="group"
                      aria-label="啟用的 ASR 引擎"
                      className="flex items-center gap-4 flex-wrap"
                    >
                      {ASR_ENGINE_OPTIONS.map((eng) => {
                        const checked = engines.includes(eng);
                        const isLastChecked = checked && engines.length <= 1;
                        return (
                          <label
                            key={eng}
                            className={`inline-flex items-center gap-1.5 text-ui-sm font-mono ${
                              isLastChecked
                                ? 'text-text-muted cursor-not-allowed'
                                : 'text-text-main cursor-pointer'
                            }`}
                          >
                            <input
                              type="checkbox"
                              aria-label={`啟用 ${eng} 引擎`}
                              checked={checked}
                              disabled={isLastChecked}
                              onChange={(e) => handleToggleEngine(eng, e.target.checked)}
                              className="w-4 h-4 rounded border-border bg-canvas text-primary disabled:opacity-50"
                            />
                            <span>{eng}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <label className="flex flex-col gap-1">
                      <span className="text-ui-xs font-medium text-text-muted">計時引擎（timing_engine）</span>
                      <select
                        aria-label="計時引擎"
                        value={timingEngine}
                        onChange={(e) => {
                          touchedRef.current.add('timingEngine');
                          setTimingEngine(e.target.value);
                        }}
                        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                      >
                        {timingEngineOptions.map((eng) => (
                          <option key={eng} value={eng}>
                            {eng}
                          </option>
                        ))}
                      </select>
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="text-ui-xs font-medium text-text-muted">
                        並行數（engine_concurrency）
                      </span>
                      <input
                        type="number"
                        min={1}
                        step={1}
                        aria-label="引擎並行數"
                        value={engineConcurrency}
                        onChange={(e) => {
                          touchedRef.current.add('engineConcurrency');
                          setEngineConcurrency(e.target.value);
                          setPipelineError(null);
                        }}
                        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main tabular-nums"
                      />
                    </label>
                  </div>

                  <div className="flex flex-col gap-2 pt-0.5 border-t border-border/60">
                    <label className="flex items-center justify-between pt-2 cursor-pointer">
                      <span className="text-ui-sm text-text-main">啟用說話者辨識</span>
                      <input
                        type="checkbox"
                        aria-label="啟用說話者辨識"
                        checked={diarizationEnabled}
                        onChange={(e) => {
                          const nextChecked = e.target.checked;
                          touchedRef.current.add('diarization');
                          setDiarizationEnabled(nextChecked);
                          if (nextChecked) {
                            setDiarizationBackend(lastNonNoneDiarization || 'nemotron3');
                          }
                        }}
                        className="w-4 h-4 rounded border-border bg-canvas text-primary"
                      />
                    </label>

                    <label className="flex flex-col gap-1">
                      <span className="text-ui-xs font-medium text-text-muted">
                        說話者辨識後端（diarization）
                      </span>
                      <select
                        aria-label="說話者辨識後端"
                        value={diarizationBackend}
                        disabled={!diarizationEnabled}
                        onChange={(e) => {
                          const val = e.target.value;
                          touchedRef.current.add('diarization');
                          setDiarizationBackend(val);
                          setLastNonNoneDiarization(val);
                        }}
                        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main disabled:opacity-50"
                      >
                        {diarizationBackendOptions.map((backend) => (
                          <option key={backend} value={backend}>
                            {backend}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                </>
              ) : (
                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">計時引擎（timing_engine）</span>
                  <select
                    aria-label="計時引擎"
                    value={timingEngine}
                    onChange={(e) => {
                      touchedRef.current.add('timingEngine');
                      setTimingEngine(e.target.value);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  >
                    {timingEngineOptions.map((eng) => (
                      <option key={eng} value={eng}>
                        {eng}
                      </option>
                    ))}
                  </select>
                </label>
              )}

              <div className="grid grid-cols-2 gap-3">
                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">語言（language）</span>
                  <select
                    aria-label="語言"
                    value={language}
                    onChange={(e) => {
                      touchedRef.current.add('language');
                      setLanguage(e.target.value);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  >
                    <option value="zh">繁體中文 (zh)</option>
                    <option value="en">英文 (en)</option>
                    <option value="ja">日文 (ja)</option>
                    <option value="auto">自動偵測 (auto)</option>
                  </select>
                </label>

                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">詞庫領域（domain）</span>
                  <select
                    aria-label="詞庫領域"
                    value={domain}
                    onChange={(e) => {
                      const val = e.target.value;
                      if (val === CREATE_DOMAIN_OPTION_VALUE) {
                        setCreateDomainOpen(true);
                        return;
                      }
                      touchedRef.current.add('domain');
                      setDomain(val);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  >
                    <option value="">
                      {pipelineQuery.data?.effective_domain
                        ? `（跟隨預設：${pipelineQuery.data.effective_domain}）`
                        : '（不指定）'}
                    </option>
                    {domainOptions.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                    <option value={CREATE_DOMAIN_OPTION_VALUE}>＋ 新增領域…</option>
                  </select>
                </label>
              </div>

              {pipelineError ? (
                <p role="alert" className="text-ui-xs text-danger">
                  {pipelineError}
                </p>
              ) : null}
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
              aria-label="校正與總結 LLM"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-ui-md font-semibold text-text-main">4. 校正與總結 LLM</h2>
                <span
                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-ui-xs font-mono ${
                    effectiveLocalOnly ? 'bg-success-soft text-success' : 'bg-cloud-soft text-cloud'
                  }`}
                >
                  {effectiveLocalOnly ? '僅限本機已啟用' : '允許雲端'}
                </span>
              </div>

              <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="text-ui-xs font-medium text-text-muted">融合校正 LLM（correction_llm）</span>
                  {selectedCorrProvider ? (
                    <span
                      className={`px-1.5 py-0.5 rounded text-ui-xs font-mono ${
                        selectedCorrProvider.effective_locality === 'local'
                          ? 'bg-success-soft text-success'
                          : 'bg-cloud-soft text-cloud'
                      }`}
                    >
                      {selectedCorrProvider.effective_locality === 'local' ? '本機' : '雲端'}
                    </span>
                  ) : null}
                </div>
                <select
                  aria-label="融合校正 LLM"
                  value={correctionLlm}
                  disabled={noCorrection}
                  onChange={(e) => setCorrectionLlm(e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main disabled:opacity-50"
                >
                  <option value="">跟隨系統預設</option>
                  {providers.map((p) => {
                    const isLocal = p.effective_locality === 'local';
                    const disabled = effectiveLocalOnly && !isLocal;
                    return (
                      <option
                        key={p.name}
                        value={`profile:${p.name}`}
                        disabled={disabled}
                      >
                        [{isLocal ? '本機' : '雲端'}] {p.name} ({p.model})
                        {disabled ? ' — 僅限本機不可選' : ''}
                      </option>
                    );
                  })}
                </select>
              </div>

              <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between">
                  <span className="text-ui-xs font-medium text-text-muted">會議總結 LLM（summary_llm）</span>
                  {selectedSumProvider ? (
                    <span
                      className={`px-1.5 py-0.5 rounded text-ui-xs font-mono ${
                        selectedSumProvider.effective_locality === 'local'
                          ? 'bg-success-soft text-success'
                          : 'bg-cloud-soft text-cloud'
                      }`}
                    >
                      {selectedSumProvider.effective_locality === 'local' ? '本機' : '雲端'}
                    </span>
                  ) : null}
                </div>
                <select
                  aria-label="會議總結 LLM"
                  value={summaryLlm}
                  disabled={noSummary}
                  onChange={(e) => setSummaryLlm(e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main disabled:opacity-50"
                >
                  <option value="">跟隨系統預設</option>
                  {providers.map((p) => {
                    const isLocal = p.effective_locality === 'local';
                    const disabled = effectiveLocalOnly && !isLocal;
                    return (
                      <option
                        key={p.name}
                        value={`profile:${p.name}`}
                        disabled={disabled}
                      >
                        [{isLocal ? '本機' : '雲端'}] {p.name} ({p.model})
                        {disabled ? ' — 僅限本機不可選' : ''}
                      </option>
                    );
                  })}
                </select>
                {!effectiveLocalOnly && providers.some((p) => p.effective_locality !== 'local') ? null : (
                  serviceLocalOnly ? (
                    <p className="text-ui-xs text-text-muted">
                      服務目前為全域僅限本機模式（local-only），雲端設定檔已鎖定不可選。
                    </p>
                  ) : null
                )}
              </div>
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-2.5"
              aria-label="處理選項"
            >
              <h2 className="text-ui-md font-semibold text-text-main">5. 處理選項</h2>

              <label className="flex items-center justify-between py-1 cursor-pointer">
                <span className="text-ui-sm text-text-main">僅限本機（local_only）</span>
                <input
                  type="checkbox"
                  aria-label="僅限本機"
                  checked={localOnly}
                  onChange={(e) => setLocalOnly(e.target.checked)}
                  className="w-4 h-4 rounded border-border bg-canvas text-primary"
                />
              </label>

              <label className="flex items-center justify-between py-1 cursor-pointer">
                <span className="text-ui-sm text-text-main">輸出 Word 文件（docx）</span>
                <input
                  type="checkbox"
                  aria-label="輸出 Word 文件"
                  checked={docx}
                  onChange={(e) => {
                    touchedRef.current.add('docx');
                    setDocx(e.target.checked);
                  }}
                  className="w-4 h-4 rounded border-border bg-canvas text-primary"
                />
              </label>

              <label className="flex items-center justify-between py-1 cursor-pointer">
                <span className="text-ui-sm text-text-main">略過 LLM 校正（no_correction）</span>
                <input
                  type="checkbox"
                  aria-label="略過 LLM 校正"
                  checked={noCorrection}
                  onChange={(e) => {
                    touchedRef.current.add('noCorrection');
                    setNoCorrection(e.target.checked);
                  }}
                  className="w-4 h-4 rounded border-border bg-canvas text-primary"
                />
              </label>

              <label className="flex items-center justify-between py-1 cursor-pointer">
                <span className="text-ui-sm text-text-main">不產出會議總結（no_summary）</span>
                <input
                  type="checkbox"
                  aria-label="不產出會議總結"
                  checked={noSummary}
                  onChange={(e) => {
                    touchedRef.current.add('noSummary');
                    setNoSummary(e.target.checked);
                  }}
                  className="w-4 h-4 rounded border-border bg-canvas text-primary"
                />
              </label>
            </section>
          </div>
        </div>
      </div>
    </form>

    <CreateDomainModal
      open={createDomainOpen}
      onClose={() => setCreateDomainOpen(false)}
      onCreated={(createdName) => {
        touchedRef.current.add('domain');
        setDomain(createdName);
      }}
    />
    </>
  );
}
