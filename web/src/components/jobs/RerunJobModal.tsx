import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, Sparkles } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { useGlossaryDomainsQuery, useGlossaryStatsQuery } from '../glossary/api';
import { LlmSpecSelect } from '../settings/LlmSpecSelect';
import { resolveSpecLocality } from '../settings/llmHelpers';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { isSummaryActive } from './jobFormatters';
import {
  COHERE_LANGUAGE_OPTIONS,
  KNOWN_DIARIZATIONS,
  KNOWN_ENGINES,
  LANGUAGE_OPTIONS,
  type EngineLanguageKey,
} from '../../lib/pipelineOptions';

export type RerunStageOption = 'from_audio' | 'from_fusion' | 'summary_only';
export type PresetSource = 'original' | 'global';

interface RerunFormState {
  engines: string[];
  timing_engine: string;
  engine_concurrency: string;
  diarization: string;
  speakers: string;
  language: string;
  engine_languages: Record<EngineLanguageKey, string>;
  domain: string;
  correction_llm: string;
  summary_llm: string;
  no_correction: boolean;
  no_summary: boolean;
  docx: boolean;
  local_only: boolean;
}

interface StageOptionMeta {
  stage: RerunStageOption;
  title: string;
  description: string;
  available: boolean;
  disabledReason: string | null;
}

export interface RerunJobModalProps {
  open: boolean;
  onClose: () => void;
  job: Schemas['JobOut'];
  initialStage?: RerunStageOption;
}

function hasRecordedRequestParams(job: Schemas['JobOut']): boolean {
  return Boolean(job.request_params && Object.keys(job.request_params).length > 0);
}

function parseStringArray(raw: unknown): string[] | null {
  if (!Array.isArray(raw)) return null;
  const items = raw
    .map((item) => (typeof item === 'string' ? item.trim() : ''))
    .filter((item) => item.length > 0);
  return items.length > 0 ? items : null;
}

function parseEngineList(raw: unknown): string[] | null {
  const arr = parseStringArray(raw);
  if (arr) return arr;
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const keys = Object.keys(raw as Record<string, unknown>)
      .map((k) => k.trim())
      .filter((k) => k.length > 0);
    return keys.length > 0 ? keys : null;
  }
  return null;
}

function buildGlobalFormState(
  pipeline: Schemas['PipelineSettingsOut'] | undefined,
  llmCfg: Schemas['SettingsLlmResponse'] | undefined,
  keepSpeakers = '',
): RerunFormState {
  const engines =
    pipeline?.engines && pipeline.engines.length > 0
      ? [...pipeline.engines]
      : pipeline?.effective_engines && pipeline.effective_engines.length > 0
        ? [...pipeline.effective_engines]
        : [...KNOWN_ENGINES];
  const timingEngine =
    pipeline?.timing_engine ?? pipeline?.effective_timing_engine ?? engines[0] ?? 'cohere';

  return {
    engines,
    timing_engine: timingEngine,
    engine_concurrency: String(
      pipeline?.engine_concurrency ?? pipeline?.effective_engine_concurrency ?? 3,
    ),
    diarization: pipeline?.diarization ?? pipeline?.effective_diarization ?? 'nemotron3',
    speakers: keepSpeakers,
    language: pipeline?.language ?? pipeline?.effective_language ?? 'zh',
    engine_languages: {
      cohere: pipeline?.engine_languages?.cohere ?? '',
      breeze: pipeline?.engine_languages?.breeze ?? '',
      qwen3: pipeline?.engine_languages?.qwen3 ?? '',
    },
    domain: pipeline?.domain ?? pipeline?.effective_domain ?? '',
    correction_llm: pipeline?.correction_llm ?? '',
    summary_llm: pipeline?.summary_llm ?? '',
    no_correction: pipeline?.no_correction ?? pipeline?.effective_no_correction ?? false,
    no_summary: pipeline?.no_summary ?? pipeline?.effective_no_summary ?? true,
    docx: pipeline?.docx ?? pipeline?.effective_docx ?? false,
    local_only: llmCfg?.privacy === 'local-only',
  };
}

function buildOriginalFormState(
  job: Schemas['JobOut'],
  pipeline: Schemas['PipelineSettingsOut'] | undefined,
  llmCfg: Schemas['SettingsLlmResponse'] | undefined,
): RerunFormState {
  const globalState = buildGlobalFormState(pipeline, llmCfg);
  if (!hasRecordedRequestParams(job)) {
    return globalState;
  }
  const rp = job.request_params ?? {};
  const origEngines = parseStringArray(rp.engines) ?? globalState.engines;
  const origTiming =
    typeof rp.timing_engine === 'string' && rp.timing_engine.trim()
      ? rp.timing_engine.trim()
      : globalState.timing_engine;
  const origConcurrency =
    typeof rp.engine_concurrency === 'number' && Number.isFinite(rp.engine_concurrency)
      ? String(rp.engine_concurrency)
      : globalState.engine_concurrency;
  const origDiar =
    typeof rp.diarization === 'string' && rp.diarization.trim()
      ? rp.diarization.trim()
      : job.diarization_enabled === false
        ? 'none'
        : globalState.diarization;
  const origSpeakers = typeof rp.speakers === 'string' ? rp.speakers : '';
  const origLanguage =
    typeof rp.language === 'string' && rp.language.trim()
      ? rp.language.trim()
      : globalState.language;

  const rawEl =
    rp.engine_languages && typeof rp.engine_languages === 'object'
      ? (rp.engine_languages as Record<string, unknown>)
      : {};
  const origEngineLangs: Record<EngineLanguageKey, string> = {
    cohere: typeof rawEl.cohere === 'string' ? rawEl.cohere : '',
    breeze: typeof rawEl.breeze === 'string' ? rawEl.breeze : '',
    qwen3: typeof rawEl.qwen3 === 'string' ? rawEl.qwen3 : '',
  };

  const origDomain =
    typeof rp.domain === 'string'
      ? rp.domain
      : job.domain_tag || globalState.domain;

  return {
    engines: origEngines,
    timing_engine: origTiming,
    engine_concurrency: origConcurrency,
    diarization: origDiar,
    speakers: origSpeakers,
    language: origLanguage,
    engine_languages: origEngineLangs,
    domain: origDomain,
    correction_llm:
      typeof rp.correction_llm === 'string'
        ? rp.correction_llm
        : 'correction_llm' in rp
          ? ''
          : globalState.correction_llm,
    summary_llm:
      typeof rp.summary_llm === 'string'
        ? rp.summary_llm
        : 'summary_llm' in rp
          ? ''
          : globalState.summary_llm,
    no_correction:
      typeof rp.no_correction === 'boolean' ? rp.no_correction : globalState.no_correction,
    no_summary: typeof rp.no_summary === 'boolean' ? rp.no_summary : globalState.no_summary,
    docx: typeof rp.docx === 'boolean' ? rp.docx : globalState.docx,
    local_only: typeof rp.local_only === 'boolean' ? rp.local_only : false,
  };
}

export function computeStageOptions(
  job: Schemas['JobOut'],
  systemStatus?: Schemas['SystemStatusResponse'],
): StageOptionMeta[] {
  const availableSet = new Set(job.available_files ?? []);
  const macEnvOk = systemStatus
    ? Boolean(systemStatus.platform.is_macos && systemStatus.platform.mac_extras_ok)
    : true;

  let fromAudioReason: string | null = null;
  if (job.kind !== 'recording') {
    fromAudioReason = '此任務非錄音任務，不支援從錄音完整重跑';
  } else if (!job.has_audio) {
    fromAudioReason = '原任務的原始錄音已清除或不存在，無法從錄音重跑';
  } else if (!macEnvOk) {
    fromAudioReason = '目前非 macOS Apple Silicon 轉錄環境，不支援從錄音重跑';
  }

  const hasRawAsr = availableSet.has('raw_asr');
  const fromFusionReason = hasRawAsr
    ? null
    : '找不到 raw_asr.json 轉錄中間結果，無法沿用轉錄重跑';

  const hasSummary = availableSet.has('summary');
  const summaryActive = isSummaryActive(job.summary_status);
  const canSummary =
    !summaryActive &&
    (hasSummary
      ? job.can_resummarize
      : Boolean(job.can_resummarize || job.can_summarize));
  const summaryDisabledReason = canSummary
    ? null
    : summaryActive
      ? '此任務已有會議總結正在排隊或產生中'
      : job.resummarize_disabled_reason ||
        job.summarize_disabled_reason ||
        '目前無法產生會議總結';

  return [
    {
      stage: 'from_audio',
      title: '1. 從錄音完整重跑',
      description: '複製原始錄音建立新任務，從說話者辨識與多引擎轉錄重頭執行',
      available: fromAudioReason === null,
      disabledReason: fromAudioReason,
    },
    {
      stage: 'from_fusion',
      title: '2. 沿用轉錄結果重跑 LLM 融合校正',
      description: '沿用已保存的 raw_asr.json 建立新任務，跳過語音辨識重新融合校正',
      available: fromFusionReason === null,
      disabledReason: fromFusionReason,
    },
    {
      stage: 'summary_only',
      title: '3. 僅（重新）生成會議總結',
      description: '留在原任務依據最新逐字稿產生會議總結（不覆寫既有檔案）',
      available: canSummary,
      disabledReason: summaryDisabledReason,
    },
  ];
}

export function resolveInitialStage(
  stageOptions: StageOptionMeta[],
  preferred?: RerunStageOption,
): RerunStageOption {
  if (preferred) {
    const match = stageOptions.find((o) => o.stage === preferred && o.available);
    if (match) return match.stage;
  }
  const firstAvailable = stageOptions.find((o) => o.available);
  return firstAvailable?.stage ?? preferred ?? 'from_audio';
}

export function RerunJobModal({ open, onClose, job, initialStage }: RerunJobModalProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const statusQuery = useQuery({
    queryKey: ['system-status'],
    enabled: open,
    queryFn: () => apiRequest<Schemas['SystemStatusResponse']>('/api/v1/system/status'),
    staleTime: 4000,
  });

  const pipelineQuery = useQuery({
    queryKey: ['settings', 'pipeline'],
    enabled: open,
    queryFn: () => apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline'),
  });

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    enabled: open,
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const domainsQuery = useGlossaryDomainsQuery();
  const statsQuery = useGlossaryStatsQuery();

  const stageOptions = useMemo(
    () => computeStageOptions(job, statusQuery.data),
    [job, statusQuery.data],
  );

  const hasOriginalParams = hasRecordedRequestParams(job);
  const touchedRef = useRef(false);
  const stageTouchedRef = useRef(false);

  const [selectedStage, setSelectedStage] = useState<RerunStageOption>(() =>
    resolveInitialStage(stageOptions, initialStage),
  );
  const [presetSource, setPresetSource] = useState<PresetSource>(() =>
    hasOriginalParams ? 'original' : 'global',
  );
  const [form, setForm] = useState<RerunFormState>(() =>
    buildOriginalFormState(job, pipelineQuery.data, llmSettingsQuery.data),
  );
  const [lastActiveDiarization, setLastActiveDiarization] = useState<string>('nemotron3');
  const [validationError, setValidationError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  // 開啟對話框或切換任務時初始化階段與參數
  useEffect(() => {
    if (!open) return;
    touchedRef.current = false;
    stageTouchedRef.current = false;
    setSelectedStage(resolveInitialStage(stageOptions, initialStage));
    const initial = buildOriginalFormState(job, pipelineQuery.data, llmSettingsQuery.data);
    setForm(initial);
    if (initial.diarization && initial.diarization !== 'none') {
      setLastActiveDiarization(initial.diarization);
    }
    setPresetSource(hasRecordedRequestParams(job) ? 'original' : 'global');
    setValidationError(null);
    setSubmitError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, job.job_id, initialStage]);

  // 系統狀態延遲載入後，若使用者尚未手動切換階段且目前階段變為不可用，自動切至可用階段
  useEffect(() => {
    if (!open || stageTouchedRef.current) return;
    const currentOpt = stageOptions.find((o) => o.stage === selectedStage);
    if (currentOpt?.available) return;
    const fallback = resolveInitialStage(stageOptions, initialStage);
    if (fallback !== selectedStage) {
      setSelectedStage(fallback);
    }
  }, [open, stageOptions, selectedStage, initialStage]);

  // 設定查詢於對話框開啟後才回來時，若使用者尚未修改則同步預設基底
  useEffect(() => {
    if (!open || touchedRef.current) return;
    if (!pipelineQuery.data && !llmSettingsQuery.data) return;
    const synced = buildOriginalFormState(job, pipelineQuery.data, llmSettingsQuery.data);
    setForm(synced);
    if (synced.diarization && synced.diarization !== 'none') {
      setLastActiveDiarization(synced.diarization);
    }
  }, [open, job, pipelineQuery.data, llmSettingsQuery.data]);

  const rerunMutation = useMutation({
    mutationFn: (payload: Schemas['RerunJobRequest']) =>
      apiRequest<Schemas['CreateJobAcceptedResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/rerun`,
        {
          method: 'POST',
          body: payload,
          silentStatuses: [400, 409, 503],
        },
      ),
    onSuccess: (res) => {
      onClose();
      pushToast({ variant: 'success', title: '已建立重跑任務' });
      navigate(`/studio/jobs/${res.job_id}`);
    },
    onError: (err) => {
      setSubmitError(err instanceof ApiError ? err.detail : '無法建立重跑任務');
    },
  });

  const hasSummary = (job.available_files ?? []).includes('summary');

  const summarizeMutation = useMutation({
    mutationFn: (payload: Schemas['SummarizeJobRequest']) =>
      apiRequest<Schemas['SummarizeJobAcceptedResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/summarize`,
        {
          method: 'POST',
          body: payload,
          silentStatuses: [400, 409],
        },
      ),
    onSuccess: async (_data, variables) => {
      const isResummarize = Boolean(variables.force ?? hasSummary);
      onClose();
      pushToast({
        variant: 'success',
        title: isResummarize ? '已排入重新生成會議總結' : '已排入產生會議總結',
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', job.job_id] }),
        queryClient.invalidateQueries({ queryKey: ['job-file', job.job_id] }),
      ]);
    },
    onError: (err) => {
      setSubmitError(err instanceof ApiError ? err.detail : '無法啟動會議總結任務');
    },
  });

  const providers = useMemo(
    () => llmSettingsQuery.data?.providers ?? [],
    [llmSettingsQuery.data?.providers],
  );
  const servicePrivacy = llmSettingsQuery.data?.privacy;
  const serviceLocalOnly = servicePrivacy === 'local-only';
  const reqParams = job.request_params ?? {};
  const origLocalOnly = Boolean(reqParams.local_only);
  const effectiveLocalOnly =
    selectedStage === 'summary_only'
      ? origLocalOnly || serviceLocalOnly
      : form.local_only || serviceLocalOnly;
  const effectivePrivacy = effectiveLocalOnly ? 'local-only' : servicePrivacy;

  const domainOptions = useMemo(() => {
    const names = (domainsQuery.data?.domains ?? []).map((d) => d.name);
    const statsNames = statsQuery.data?.domains ?? [];
    const opts = new Set<string>([...names, ...statsNames]);
    if (job.domain_tag) opts.add(job.domain_tag);
    if (form.domain) opts.add(form.domain);
    return Array.from(opts);
  }, [domainsQuery.data, statsQuery.data, job.domain_tag, form.domain]);

  const origEngines = useMemo(
    () =>
      parseStringArray(reqParams.engines) ??
      parseEngineList(job.result_summary?.engines) ??
      [],
    [reqParams.engines, job.result_summary],
  );
  const origDiarization =
    typeof reqParams.diarization === 'string' && reqParams.diarization.trim()
      ? reqParams.diarization.trim()
      : job.diarization_enabled === false
        ? 'none'
        : null;

  const engineChoices = useMemo(
    () => Array.from(new Set([...KNOWN_ENGINES, ...form.engines])),
    [form.engines],
  );
  const audioTimingChoices = useMemo(
    () => Array.from(new Set([...KNOWN_ENGINES, ...form.engines, form.timing_engine].filter(Boolean))),
    [form.engines, form.timing_engine],
  );
  const fusionTimingChoices = useMemo(() => {
    const base = origEngines.length > 0 ? origEngines : [...KNOWN_ENGINES];
    return Array.from(new Set([...base, form.timing_engine].filter(Boolean)));
  }, [origEngines, form.timing_engine]);
  const diarizationChoices = useMemo(() => {
    return Array.from(
      new Set(
        [
          ...KNOWN_DIARIZATIONS,
          form.diarization !== 'none' ? form.diarization : '',
          lastActiveDiarization,
        ].filter(Boolean),
      ),
    );
  }, [form.diarization, lastActiveDiarization]);

  const updateForm = <K extends keyof RerunFormState>(key: K, value: RerunFormState[K]) => {
    touchedRef.current = true;
    setValidationError(null);
    setSubmitError(null);
    setForm((prev) => ({ ...prev, [key]: value }));
  };

  const applyGlobalSettings = () => {
    touchedRef.current = true;
    const next = buildGlobalFormState(pipelineQuery.data, llmSettingsQuery.data, form.speakers);
    setForm(next);
    if (next.diarization && next.diarization !== 'none') {
      setLastActiveDiarization(next.diarization);
    }
    setPresetSource('global');
    setValidationError(null);
    setSubmitError(null);
  };

  const restoreOriginalParams = () => {
    if (!hasOriginalParams) return;
    touchedRef.current = true;
    const next = buildOriginalFormState(job, pipelineQuery.data, llmSettingsQuery.data);
    setForm(next);
    if (next.diarization && next.diarization !== 'none') {
      setLastActiveDiarization(next.diarization);
    }
    setPresetSource('original');
    setValidationError(null);
    setSubmitError(null);
  };

  const toggleEngine = (engine: string) => {
    const exists = form.engines.includes(engine);
    const next = exists ? form.engines.filter((e) => e !== engine) : [...form.engines, engine];
    updateForm('engines', next);
  };

  const isPending = rerunMutation.isPending || summarizeMutation.isPending;
  const selectedMeta = stageOptions.find((o) => o.stage === selectedStage);

  const pipeline = pipelineQuery.data;
  const llmCfg = llmSettingsQuery.data;
  const inheritedCorrectionLlm =
    pipeline?.correction_llm || llmCfg?.correction_llm || llmCfg?.llm || '';
  const inheritedSummaryLlm =
    pipeline?.summary_llm || llmCfg?.summary_llm || llmCfg?.llm || '';

  const validateBeforeSubmit = (): string | null => {
    if (selectedStage === 'summary_only') {
      const explicitLoc = resolveSpecLocality(form.summary_llm, providers);
      if (effectiveLocalOnly) {
        if (form.summary_llm && explicitLoc === 'cloud') {
          return '僅限本機模式下不可選擇雲端總結 LLM 服務';
        }
        const resolvedSum = form.summary_llm || inheritedSummaryLlm;
        if (!resolvedSum || resolveSpecLocality(resolvedSum, providers) === 'cloud') {
          return '此任務為僅限本機模式，請選擇本機 LLM 服務後再開始產生';
        }
      }
      return null;
    }

    if (selectedStage === 'from_audio') {
      if (form.engines.length === 0) {
        return '至少須啟用一個 ASR 引擎';
      }
      if (!form.engines.includes(form.timing_engine)) {
        return `計時引擎（${form.timing_engine}）必須包含在已啟用的 ASR 引擎內`;
      }
      const conc = Number(form.engine_concurrency);
      if (!Number.isInteger(conc) || conc <= 0) {
        return '並行數須為大於 0 的整數';
      }
      if (form.engine_languages.cohere.trim().toLowerCase() === 'auto') {
        return 'Cohere 不支援自動偵測，請改選特定語言或跟隨全域';
      }
    }

    if (selectedStage === 'from_fusion' && origEngines.length > 0) {
      if (!origEngines.includes(form.timing_engine)) {
        return `計時引擎（${form.timing_engine}）不在原轉錄結果可用引擎清單內（${origEngines.join('、')}）`;
      }
    }

    if (effectiveLocalOnly) {
      if (!form.no_correction) {
        if (form.correction_llm && resolveSpecLocality(form.correction_llm, providers) === 'cloud') {
          return '僅限本機模式下不可選擇雲端融合校正 LLM 服務';
        }
        if (
          !form.correction_llm &&
          inheritedCorrectionLlm &&
          resolveSpecLocality(inheritedCorrectionLlm, providers) === 'cloud'
        ) {
          return '僅限本機模式下系統預設融合校正模型為雲端服務，請明確改選本機模型';
        }
      }
      if (!form.no_summary) {
        if (form.summary_llm && resolveSpecLocality(form.summary_llm, providers) === 'cloud') {
          return '僅限本機模式下不可選擇雲端會議總結 LLM 服務';
        }
        const resolvedSum = form.summary_llm || inheritedSummaryLlm;
        if (
          !form.summary_llm &&
          (!resolvedSum || resolveSpecLocality(resolvedSum, providers) === 'cloud')
        ) {
          return '僅限本機模式下尚未設定本機總結模型或系統預設為雲端模型，請明確改選本機模型';
        }
      }
    }

    return null;
  };

  const handleSubmit = () => {
    if (isPending || !selectedMeta?.available) return;
    setValidationError(null);
    setSubmitError(null);

    const err = validateBeforeSubmit();
    if (err) {
      setValidationError(err);
      return;
    }

    if (selectedStage === 'summary_only') {
      summarizeMutation.mutate({
        summary_llm: form.summary_llm || null,
        docx: form.docx,
        force: hasSummary,
      });
      return;
    }

    if (selectedStage === 'from_audio') {
      rerunMutation.mutate({
        stage: 'from_audio',
        engines: form.engines,
        timing_engine: form.timing_engine,
        engine_concurrency: Number(form.engine_concurrency),
        diarization: form.diarization,
        speakers: form.diarization === 'none' ? '' : form.speakers.trim(),
        language: form.language,
        engine_languages: {
          cohere: form.engine_languages.cohere.trim() || null,
          breeze: form.engine_languages.breeze.trim() || null,
          qwen3: form.engine_languages.qwen3.trim() || null,
        },
        domain: form.domain.trim(),
        correction_llm: form.no_correction ? '' : form.correction_llm,
        summary_llm: form.no_summary ? '' : form.summary_llm,
        no_correction: form.no_correction,
        no_summary: form.no_summary,
        docx: form.docx,
        local_only: form.local_only,
      });
      return;
    }

    rerunMutation.mutate({
      stage: 'from_fusion',
      timing_engine: form.timing_engine,
      speakers: origDiarization === 'none' ? '' : form.speakers.trim(),
      language: form.language,
      domain: form.domain.trim(),
      correction_llm: form.no_correction ? '' : form.correction_llm,
      summary_llm: form.no_summary ? '' : form.summary_llm,
      no_correction: form.no_correction,
      no_summary: form.no_summary,
      docx: form.docx,
      local_only: form.local_only,
    });
  };

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    handleSubmit();
  };

  const diarizationEnabled = form.diarization !== 'none';
  const showFusionSpeakers = origDiarization !== 'none';
  const customLang =
    Boolean(form.language) && !LANGUAGE_OPTIONS.some((opt) => opt.value === form.language);

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!isPending) onClose();
      }}
      title="重新執行任務"
      maxWidthClass="max-w-3xl"
      footer={
        <>
          <Button variant="secondary" size="md" disabled={isPending} onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            size="md"
            disabled={isPending || !selectedMeta?.available}
            onClick={handleSubmit}
          >
            {selectedStage === 'summary_only'
              ? isPending
                ? '送出中…'
                : hasSummary
                  ? '重新生成總結'
                  : '開始產生'
              : isPending
                ? '建立中…'
                : '開始重新執行'}
          </Button>
        </>
      }
    >
      <form
        noValidate
        onSubmit={handleFormSubmit}
        className="flex flex-col gap-4 max-h-[75vh] overflow-y-auto pr-0.5"
      >
        {/* 舊任務無歷史參數提醒 */}
        {!hasOriginalParams ? (
          <div className="rounded-md bg-amber-bg/60 border border-amber-line/50 px-3 py-2 text-ui-xs text-amber-text">
            此舊任務未記錄原始建單參數，已改為載入目前全域流程設定。
          </div>
        ) : null}

        {/* 參數來源標記與一鍵切換 */}
        <div className="flex items-center justify-between gap-2 flex-wrap rounded-md bg-canvas border border-border px-3 py-2">
          <div className="flex items-center gap-2">
            <Badge tone={presetSource === 'original' ? 'primary' : 'neutral'}>
              {presetSource === 'original' ? '目前載入：原任務參數' : '目前載入：目前全域設定'}
            </Badge>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              disabled={isPending}
              onClick={applyGlobalSettings}
            >
              <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />
              <span>套用目前全域設定</span>
            </Button>
            <Button
              variant="secondary"
              size="sm"
              disabled={isPending || !hasOriginalParams}
              onClick={restoreOriginalParams}
            >
              <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
              <span>還原原任務參數</span>
            </Button>
          </div>
        </div>

        {/* 三階段執行起點卡片 */}
        <div role="radiogroup" aria-label="選擇執行起點" className="grid grid-cols-1 gap-2">
          {stageOptions.map((opt) => {
            const checked = selectedStage === opt.stage;
            return (
              <label
                key={opt.stage}
                className={`rounded-md border p-3 flex items-start gap-3 transition-colors ${
                  !opt.available
                    ? 'border-border bg-canvas/60 opacity-65 cursor-not-allowed'
                    : checked
                      ? 'border-primary bg-primary-soft/25 cursor-pointer'
                      : 'border-border bg-canvas hover:bg-surface-hover cursor-pointer'
                }`}
              >
                <input
                  type="radio"
                  name="rerun-stage"
                  value={opt.stage}
                  checked={checked}
                  disabled={!opt.available}
                  onChange={() => {
                    stageTouchedRef.current = true;
                    setSelectedStage(opt.stage);
                    setValidationError(null);
                    setSubmitError(null);
                  }}
                  className="mt-1 text-primary focus:ring-primary/30"
                />
                <div className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-ui-sm font-semibold text-text-main">{opt.title}</span>
                  <span className="text-ui-xs text-text-muted">{opt.description}</span>
                  {!opt.available && opt.disabledReason ? (
                    <span className="text-ui-xs text-danger mt-0.5">{opt.disabledReason}</span>
                  ) : null}
                </div>
              </label>
            );
          })}
        </div>

        {/* 階段 2：原轉錄唯讀摘要 */}
        {selectedStage === 'from_fusion' ? (
          <section
            aria-label="原轉錄唯讀摘要"
            className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-1.5 text-ui-xs"
          >
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="font-semibold text-text-main">原轉錄來源摘要（唯讀）</span>
              {job.kind === 'recording' ? (
                <span className="text-primary-accent">
                  僅複製轉錄結果，不會重跑語音辨識（即使原錄音已清除仍可執行）
                </span>
              ) : null}
            </div>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-text-muted">
              <span>來源轉錄檔案：raw_asr.json</span>
              <span>
                原使用引擎：{origEngines.length > 0 ? origEngines.join('、') : '未記錄'}
              </span>
              <span>
                說話者辨識：
                {origDiarization === 'none'
                  ? '已停用（靜音切分）'
                  : origDiarization || '已啟用'}
              </span>
            </div>
          </section>
        ) : null}

        {/* 動態參數區 */}
        {selectedStage === 'from_audio' ? (
          <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-3">
            <h2 className="text-ui-sm font-semibold text-text-main">轉錄與說話者設定</h2>

            <div className="flex flex-col gap-1.5">
              <span className="text-ui-xs font-medium text-text-muted">
                啟用的 ASR 引擎（engines）
              </span>
              <div className="flex items-center gap-4 flex-wrap">
                {engineChoices.map((eng) => {
                  const checked = form.engines.includes(eng);
                  return (
                    <label
                      key={eng}
                      className="inline-flex items-center gap-1.5 text-ui-sm font-mono text-text-main cursor-pointer"
                    >
                      <input
                        type="checkbox"
                        aria-label={`啟用 ${eng} 引擎`}
                        checked={checked}
                        onChange={() => toggleEngine(eng)}
                        className="w-4 h-4 rounded border-border bg-canvas text-primary"
                      />
                      <span>{eng}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">計時引擎</span>
                <select
                  aria-label="計時引擎"
                  value={form.timing_engine}
                  onChange={(e) => updateForm('timing_engine', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
                >
                  {audioTimingChoices.map((eng) => (
                    <option key={eng} value={eng}>
                      {eng}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">並行數</span>
                <input
                  type="number"
                  min={1}
                  step={1}
                  aria-label="並行數"
                  value={form.engine_concurrency}
                  onChange={(e) => updateForm('engine_concurrency', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main tabular-nums"
                />
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">語言</span>
                <select
                  aria-label="語言"
                  value={form.language}
                  onChange={(e) => updateForm('language', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                >
                  {LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                  {customLang ? <option value={form.language}>{form.language}</option> : null}
                </select>
              </label>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 border-t border-border/60">
              <div className="flex flex-col gap-1.5">
                <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer">
                  <input
                    type="checkbox"
                    aria-label="啟用說話者辨識"
                    checked={diarizationEnabled}
                    onChange={(e) => {
                      if (e.target.checked) {
                        updateForm('diarization', lastActiveDiarization || 'nemotron3');
                      } else {
                        if (form.diarization && form.diarization !== 'none') {
                          setLastActiveDiarization(form.diarization);
                        }
                        updateForm('diarization', 'none');
                      }
                    }}
                    className="w-4 h-4 rounded border-border bg-canvas text-primary"
                  />
                  <span>啟用說話者辨識</span>
                </label>

                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">說話者辨識後端</span>
                  <select
                    aria-label="說話者辨識後端"
                    value={diarizationEnabled ? form.diarization : lastActiveDiarization}
                    disabled={!diarizationEnabled}
                    onChange={(e) => {
                      setLastActiveDiarization(e.target.value);
                      updateForm('diarization', e.target.value);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono disabled:opacity-50"
                  >
                    {diarizationChoices.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  說話者顯示名稱（speakers）
                </span>
                <input
                  type="text"
                  aria-label="說話者顯示名稱"
                  disabled={!diarizationEnabled}
                  value={form.speakers}
                  onChange={(e) => updateForm('speakers', e.target.value)}
                  placeholder="SPEAKER_00=王經理,SPEAKER_01=林工程師"
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono disabled:opacity-50"
                />
              </label>
            </div>

            <div className="pt-2 border-t border-border/60 flex flex-col gap-2">
              <span className="text-ui-xs font-medium text-text-muted">各引擎語言覆寫（選填）</span>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {KNOWN_ENGINES.map((eng) => {
                  const val = form.engine_languages[eng];
                  const options = eng === 'cohere' ? COHERE_LANGUAGE_OPTIONS : LANGUAGE_OPTIONS;
                  const hasCustom =
                    Boolean(val) && !options.some((opt) => opt.value === val);
                  const followLabel =
                    eng === 'cohere' && form.language === 'auto'
                      ? '跟隨全域（將退回 zh）'
                      : `跟隨全域（${form.language}）`;
                  return (
                    <label key={eng} className="flex flex-col gap-1">
                      <span className="text-ui-xs font-medium text-text-muted font-mono">
                        {eng} 語言覆寫
                      </span>
                      <select
                        aria-label={`${eng} 語言覆寫`}
                        value={val}
                        onChange={(e) =>
                          updateForm('engine_languages', {
                            ...form.engine_languages,
                            [eng]: e.target.value,
                          })
                        }
                        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                      >
                        <option value="">{followLabel}</option>
                        {options.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                        {hasCustom ? <option value={val}>{val}</option> : null}
                      </select>
                    </label>
                  );
                })}
              </div>
              <p className="text-ui-xs text-text-muted">
                Cohere 不支援自動偵測，全域為 auto 時將退回繁中 (zh)。
              </p>
            </div>
          </div>
        ) : null}

        {selectedStage === 'from_fusion' ? (
          <div className="rounded-md bg-surface border border-border p-3.5 grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">計時引擎</span>
              <select
                aria-label="計時引擎"
                value={form.timing_engine}
                onChange={(e) => updateForm('timing_engine', e.target.value)}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
              >
                {fusionTimingChoices.map((eng) => (
                  <option key={eng} value={eng}>
                    {eng}
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">語言</span>
              <select
                aria-label="語言"
                value={form.language}
                onChange={(e) => updateForm('language', e.target.value)}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
              >
                {LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
                {customLang ? <option value={form.language}>{form.language}</option> : null}
              </select>
            </label>

            {showFusionSpeakers ? (
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  說話者顯示名稱（speakers）
                </span>
                <input
                  type="text"
                  aria-label="說話者顯示名稱"
                  value={form.speakers}
                  onChange={(e) => updateForm('speakers', e.target.value)}
                  placeholder="SPEAKER_00=王經理"
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main font-mono"
                />
              </label>
            ) : null}
          </div>
        ) : null}

        {selectedStage === 'from_audio' || selectedStage === 'from_fusion' ? (
          <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-3">
            <h2 className="text-ui-sm font-semibold text-text-main">文字處理、LLM 與輸出設定</h2>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">詞庫領域</span>
              <select
                aria-label="詞庫領域"
                value={form.domain}
                onChange={(e) => updateForm('domain', e.target.value)}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
              >
                <option value="">
                  {pipeline?.effective_domain
                    ? `（跟隨預設：${pipeline.effective_domain}）`
                    : '（不指定）'}
                </option>
                {domainOptions.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </label>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div className="flex flex-col gap-2">
                <LlmSpecSelect
                  label="融合校正 LLM"
                  value={form.correction_llm}
                  onChange={(val) => updateForm('correction_llm', val)}
                  providers={providers}
                  privacy={effectivePrivacy}
                  emptyOptionLabel="（跟隨系統預設）"
                  disabled={form.no_correction}
                  effectiveValue={!form.correction_llm ? inheritedCorrectionLlm || undefined : undefined}
                />
                <label className="inline-flex items-center gap-2 text-ui-xs text-text-main cursor-pointer">
                  <input
                    type="checkbox"
                    aria-label="略過 LLM 校正"
                    checked={form.no_correction}
                    onChange={(e) => updateForm('no_correction', e.target.checked)}
                    className="rounded border-border text-primary"
                  />
                  <span>略過 LLM 校正（no_correction）</span>
                </label>
              </div>

              <div className="flex flex-col gap-2">
                <LlmSpecSelect
                  label="會議總結 LLM"
                  value={form.summary_llm}
                  onChange={(val) => updateForm('summary_llm', val)}
                  providers={providers}
                  privacy={effectivePrivacy}
                  emptyOptionLabel="（跟隨系統預設）"
                  disabled={form.no_summary}
                  effectiveValue={!form.summary_llm ? inheritedSummaryLlm || undefined : undefined}
                />
                <label className="inline-flex items-center gap-2 text-ui-xs text-text-main cursor-pointer">
                  <input
                    type="checkbox"
                    aria-label="不產出會議總結"
                    checked={form.no_summary}
                    onChange={(e) => updateForm('no_summary', e.target.checked)}
                    className="rounded border-border text-primary"
                  />
                  <span>不產出會議總結（no_summary）</span>
                </label>
              </div>
            </div>

            <div className="flex items-center gap-5 flex-wrap pt-1 border-t border-border/60">
              <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer">
                <input
                  type="checkbox"
                  aria-label="輸出 Word 文件 (.docx)"
                  checked={form.docx}
                  onChange={(e) => updateForm('docx', e.target.checked)}
                  className="rounded border-border text-primary"
                />
                <span>輸出 Word 文件 (.docx)</span>
              </label>

              <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer">
                <input
                  type="checkbox"
                  aria-label="僅限本機"
                  checked={form.local_only}
                  onChange={(e) => updateForm('local_only', e.target.checked)}
                  className="rounded border-border text-primary"
                />
                <span>僅限本機（local_only）</span>
              </label>
              {serviceLocalOnly ? (
                <span className="text-ui-xs text-text-muted">
                  服務全域為僅限本機模式，已停用雲端 LLM
                </span>
              ) : null}
            </div>
          </div>
        ) : null}

        {selectedStage === 'summary_only' ? (
          <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-3">
            {job.job_status === 'human_reviewed' ? (
              <div className="rounded-md bg-primary-soft/25 border border-primary/40 px-3 py-2 text-ui-xs text-text-main">
                此任務已完成逐段人工定稿審閱，將依據最新定稿逐字稿生成會議總結，且重產完成後將保留已審閱狀態。
              </div>
            ) : null}

            {hasSummary ? (
              <div className="rounded-md bg-canvas border border-border px-3 py-2 text-ui-xs text-text-muted">
                此任務磁碟已存在會議總結，重新生成將以遞增檔名（例如 <code className="font-mono">_summary_2.md</code>）保存新版本，絕不覆寫舊檔。
              </div>
            ) : null}

            <LlmSpecSelect
              label="總結 LLM 服務"
              value={form.summary_llm}
              onChange={(val) => updateForm('summary_llm', val)}
              providers={providers}
              privacy={effectivePrivacy}
              emptyOptionLabel={effectiveLocalOnly ? '（請選擇本機模型）' : '（跟隨系統預設）'}
              effectiveValue={!form.summary_llm ? inheritedSummaryLlm || undefined : undefined}
              hint={
                effectiveLocalOnly
                  ? '此任務受僅限本機模式保護，僅可選擇本機模型。'
                  : '未指定且系統未設總結模型時，將退回雲端 agy 服務。'
              }
            />

            {effectiveLocalOnly &&
            !(form.summary_llm || inheritedSummaryLlm) ? (
              <p className="text-ui-xs text-danger">
                此任務為僅限本機模式，請選擇本機 LLM 服務後再開始產生。
              </p>
            ) : null}

            <label className="inline-flex items-center gap-2 text-ui-sm text-text-main cursor-pointer">
              <input
                type="checkbox"
                aria-label="同時輸出 Word (.docx)"
                checked={form.docx}
                onChange={(e) => updateForm('docx', e.target.checked)}
                className="rounded border-border text-primary"
              />
              <span>同時輸出 Word (.docx)</span>
            </label>
          </div>
        ) : null}

        {validationError || submitError ? (
          <p role="alert" className="text-ui-xs text-danger break-words">
            {validationError || submitError}
          </p>
        ) : null}
      </form>
    </Modal>
  );
}
