import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Cloud, Lock, RotateCcw, Save } from 'lucide-react';
import { Link } from 'react-router-dom';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import {
  useGlossaryDomainsQuery,
  useGlossaryStatsQuery,
} from '../../components/glossary/api';
import { voiceprintKeys } from '../../components/voiceprints/api';
import { ConfigConflictAlert } from '../../components/settings/ConfigConflictAlert';
import { LlmSpecSelect } from '../../components/settings/LlmSpecSelect';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useToast } from '../../context/ToastContext';
import {
  COHERE_LANGUAGE_OPTIONS,
  KNOWN_DIARIZATIONS,
  KNOWN_ENGINES,
  LANGUAGE_OPTIONS,
  type EngineLanguageKey,
} from '../../lib/pipelineOptions';

interface PipelineFormState {
  engines: string[];
  timing_engine: string;
  diarization: string;
  engine_concurrency: string;
  language: string;
  engine_languages: Record<EngineLanguageKey, string>;
  domain: string;
  correction_llm: string;
  summary_llm: string;
  docx: boolean;
  no_correction: boolean;
  no_summary: boolean;
  voiceprint_enabled: boolean;
}

type PipelineFieldKey = Exclude<keyof PipelineFormState, 'engine_languages'>;

function buildInitialForm(data: Schemas['PipelineSettingsOut']): PipelineFormState {
  return {
    engines: data.engines ?? data.effective_engines ?? ['cohere', 'breeze', 'qwen3'],
    timing_engine: data.timing_engine ?? data.effective_timing_engine,
    diarization: data.diarization ?? data.effective_diarization,
    engine_concurrency: String(data.engine_concurrency ?? data.effective_engine_concurrency),
    language: data.language ?? data.effective_language,
    engine_languages: {
      cohere: data.engine_languages?.cohere ?? '',
      breeze: data.engine_languages?.breeze ?? '',
      qwen3: data.engine_languages?.qwen3 ?? '',
    },
    domain: data.domain ?? '',
    correction_llm: data.correction_llm ?? '',
    summary_llm: data.summary_llm ?? '',
    docx: data.docx ?? data.effective_docx,
    no_correction: data.no_correction ?? data.effective_no_correction,
    no_summary: data.no_summary ?? data.effective_no_summary,
    voiceprint_enabled: data.voiceprint_enabled ?? data.effective_voiceprint_enabled ?? true,
  };
}

export function PipelineSettingsPage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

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

  const [form, setForm] = useState<PipelineFormState | null>(null);
  const [lastActiveDiarization, setLastActiveDiarization] = useState<string>('nemotron3');
  const [dirtyFields, setDirtyFields] = useState<Set<PipelineFieldKey>>(() => new Set());
  const [dirtyEngineLangs, setDirtyEngineLangs] = useState<Set<EngineLanguageKey>>(
    () => new Set(),
  );
  const [validationError, setValidationError] = useState<string | null>(null);
  const [conflictDetail, setConflictDetail] = useState<string | null>(null);

  useEffect(() => {
    if (!pipelineQuery.data) return;
    const initial = buildInitialForm(pipelineQuery.data);
    setForm(initial);
    if (initial.diarization && initial.diarization !== 'none') {
      setLastActiveDiarization(initial.diarization);
    }
    setDirtyFields(new Set());
    setDirtyEngineLangs(new Set());
    setValidationError(null);
  }, [pipelineQuery.data]);

  const saveMutation = useMutation({
    mutationFn: (payload: Schemas['PutPipelineSettingsRequest']) =>
      apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline', {
        method: 'PUT',
        body: payload,
        silentStatuses: [409],
      }),
    onSuccess: (updated) => {
      setConflictDetail(null);
      setValidationError(null);
      queryClient.setQueryData(['settings', 'pipeline'], updated);
      void queryClient.invalidateQueries({ queryKey: voiceprintKeys.all });
      setForm(buildInitialForm(updated));
      setDirtyFields(new Set());
      setDirtyEngineLangs(new Set());
      pushToast({ variant: 'success', title: '流程設定已儲存' });
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        setConflictDetail(err.detail);
      }
    },
  });

  const updateField = <K extends PipelineFieldKey>(key: K, value: PipelineFormState[K]) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
    setDirtyFields((prev) => {
      const next = new Set(prev);
      next.add(key);
      return next;
    });
  };

  const updateEngineLanguage = (eng: EngineLanguageKey, value: string) => {
    setForm((prev) =>
      prev
        ? {
            ...prev,
            engine_languages: {
              ...prev.engine_languages,
              [eng]: value,
            },
          }
        : prev,
    );
    setDirtyEngineLangs((prev) => {
      const next = new Set(prev);
      next.add(eng);
      return next;
    });
  };

  const handleToggleEngine = (engine: string) => {
    if (!form) return;
    const exists = form.engines.includes(engine);
    const nextEngines = exists
      ? form.engines.filter((e) => e !== engine)
      : [...form.engines, engine];
    updateField('engines', nextEngines);
  };

  const handleReset = () => {
    if (!pipelineQuery.data) return;
    const initial = buildInitialForm(pipelineQuery.data);
    setForm(initial);
    if (initial.diarization && initial.diarization !== 'none') {
      setLastActiveDiarization(initial.diarization);
    }
    setDirtyFields(new Set());
    setDirtyEngineLangs(new Set());
    setValidationError(null);
  };

  const handleReload = () => {
    setConflictDetail(null);
    setValidationError(null);
    void pipelineQuery.refetch();
    void llmSettingsQuery.refetch();
  };

  const isDirty = dirtyFields.size > 0 || dirtyEngineLangs.size > 0;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form || !isDirty) return;
    setValidationError(null);

    if (dirtyFields.has('engines') && form.engines.length === 0) {
      setValidationError('至少須啟用一個 ASR 引擎');
      return;
    }

    if (dirtyFields.has('engine_concurrency')) {
      const n = Number(form.engine_concurrency);
      if (!Number.isInteger(n) || n <= 0) {
        setValidationError('並行數須為大於 0 的整數');
        return;
      }
    }

    if (
      dirtyEngineLangs.has('cohere') &&
      form.engine_languages.cohere.trim().toLowerCase() === 'auto'
    ) {
      setValidationError('Cohere 不支援自動偵測，請改選特定語言或跟隨全域');
      return;
    }

    // 只送出使用者實際改過的欄位（PATCH 語意）
    const payload: Schemas['PutPipelineSettingsRequest'] = {};
    if (dirtyFields.has('engines')) payload.engines = form.engines;
    if (dirtyFields.has('timing_engine')) payload.timing_engine = form.timing_engine || null;
    if (dirtyFields.has('diarization')) payload.diarization = form.diarization || null;
    if (dirtyFields.has('engine_concurrency')) {
      payload.engine_concurrency = Number(form.engine_concurrency);
    }
    if (dirtyFields.has('language')) payload.language = form.language || null;
    if (dirtyFields.has('domain')) payload.domain = form.domain.trim() || null;
    if (dirtyFields.has('correction_llm')) payload.correction_llm = form.correction_llm || null;
    if (dirtyFields.has('summary_llm')) payload.summary_llm = form.summary_llm || null;
    if (dirtyFields.has('no_summary')) payload.no_summary = form.no_summary;
    if (dirtyFields.has('no_correction')) payload.no_correction = form.no_correction;
    if (dirtyFields.has('docx')) payload.docx = form.docx;
    if (dirtyFields.has('voiceprint_enabled')) {
      payload.voiceprint_enabled = form.voiceprint_enabled;
    }
    if (dirtyEngineLangs.size > 0) {
      const elPayload: Record<string, string | null> = {};
      for (const eng of dirtyEngineLangs) {
        elPayload[eng] = form.engine_languages[eng].trim() || null;
      }
      payload.engine_languages = elPayload;
    }

    void saveMutation.mutate(payload);
  };

  if (pipelineQuery.isError) {
    return (
      <div className="p-6 flex flex-col gap-4">
        <h1 className="text-page-title text-text-main">流程設定</h1>
        <EmptyState
          title="無法載入流程設定"
          description={
            pipelineQuery.error instanceof Error ? pipelineQuery.error.message : '發生未知錯誤'
          }
          action={
            <Button variant="secondary" onClick={handleReload}>
              重新嘗試
            </Button>
          }
        />
      </div>
    );
  }

  if (pipelineQuery.isPending || llmSettingsQuery.isPending || !pipelineQuery.data || !form) {
    return (
      <div className="p-6">
        <Spinner label="載入流程設定中…" />
      </div>
    );
  }

  const data = pipelineQuery.data;
  const providers = llmSettingsQuery.data?.providers ?? [];
  const privacy = llmSettingsQuery.data?.privacy ?? 'allow-cloud';
  const availableDomains = Array.from(
    new Set([
      ...(domainsQuery.data?.domains ?? []).map((d) => d.name),
      ...(statsQuery.data?.domains ?? []),
    ]),
  );
  const isLocalOnly = privacy === 'local-only';
  const inheritedCorrectionLlm =
    llmSettingsQuery.data?.correction_llm || llmSettingsQuery.data?.llm || null;
  const inheritedSummaryLlm =
    llmSettingsQuery.data?.summary_llm || llmSettingsQuery.data?.llm || null;

  const engineChoices = Array.from(
    new Set([...KNOWN_ENGINES, ...(data.effective_engines ?? []), ...form.engines]),
  );
  const timingChoices = Array.from(
    new Set([...KNOWN_ENGINES, ...form.engines, form.timing_engine].filter(Boolean)),
  );
  const diarizationEnabled = form.diarization !== 'none';
  const diarizationChoices = Array.from(
    new Set(
      [
        ...KNOWN_DIARIZATIONS,
        data.effective_diarization,
        form.diarization,
        lastActiveDiarization,
      ].filter((d): d is string => Boolean(d) && d !== 'none'),
    ),
  );
  const hasCustomLanguage =
    Boolean(form.language) && !LANGUAGE_OPTIONS.some((opt) => opt.value === form.language);

  return (
    <form onSubmit={handleSubmit} className="min-h-full flex flex-col">
      {/* 頁首 */}
      <header className="min-h-12 shrink-0 bg-surface border-b border-border px-5 py-2 flex items-center justify-between gap-4 flex-wrap">
        <div className="flex items-center gap-3 flex-wrap">
          <h1 className="text-page-title text-text-main">流程設定</h1>
          <span className="px-2 py-0.5 rounded bg-primary-soft text-primary-accent text-ui-xs">
            一鍵首頁與 CLI <code className="font-mono">meeting transcribe</code> 皆使用此設定
          </span>
        </div>

        <div className="flex items-center gap-2.5 flex-wrap">
          <Link to="/studio/settings/llm" title="前往 LLM 設定切換隱私模式">
            <Badge tone={isLocalOnly ? 'success' : 'cloud'}>
              {isLocalOnly ? (
                <Lock className="w-3 h-3" aria-hidden="true" />
              ) : (
                <Cloud className="w-3 h-3" aria-hidden="true" />
              )}
              <span>隱私模式：{isLocalOnly ? '僅限本機' : '允許雲端'}</span>
            </Badge>
          </Link>

          {isDirty ? (
            <Button
              variant="secondary"
              size="md"
              onClick={handleReset}
              disabled={saveMutation.isPending}
            >
              <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
              <span>重設變更</span>
            </Button>
          ) : null}

          <Button
            type="submit"
            variant="primary"
            size="md"
            disabled={!isDirty || saveMutation.isPending}
          >
            <Save className="w-3.5 h-3.5" aria-hidden="true" />
            <span>{saveMutation.isPending ? '儲存中…' : '儲存'}</span>
          </Button>
        </div>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4 overflow-y-auto">
        {conflictDetail ? (
          <ConfigConflictAlert
            detail={conflictDetail}
            onReload={handleReload}
            reloading={pipelineQuery.isFetching}
          />
        ) : null}

        {validationError ? (
          <div
            role="alert"
            className="rounded-md border border-danger/60 bg-danger-soft px-4 py-2.5 text-ui-sm text-danger"
          >
            {validationError}
          </div>
        ) : null}

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-start">
          {/* 左欄：ASR 與說話者辨識 */}
          <section
            className="rounded-md bg-surface border border-border p-4 flex flex-col gap-4"
            aria-label="語音辨識（ASR）與時間軸"
          >
            <h2 className="text-ui-md font-semibold text-text-main">
              1. 語音辨識（ASR）與時間軸
            </h2>

            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-ui-xs font-medium text-text-muted">
                  啟用的 ASR 引擎（多引擎融合）
                </span>
                {data.engines == null ? (
                  <span className="text-ui-xs text-text-muted">
                    預設：{data.effective_engines?.join(', ')}
                  </span>
                ) : null}
              </div>
              <div className="grid grid-cols-3 gap-2.5">
                {engineChoices.map((eng) => {
                  const checked = form.engines.includes(eng);
                  return (
                    <label
                      key={eng}
                      className="flex items-center gap-2 px-3 py-2 rounded-md bg-canvas border border-border cursor-pointer hover:bg-surface-hover"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => handleToggleEngine(eng)}
                        className="rounded border-border bg-surface text-primary focus:ring-primary w-4 h-4"
                      />
                      <span className="font-mono text-ui-sm text-text-main">{eng}</span>
                    </label>
                  );
                })}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  Timing Engine（時間軸基準）
                  {data.timing_engine == null ? ` · 預設 ${data.effective_timing_engine}` : ''}
                </span>
                <select
                  value={form.timing_engine}
                  onChange={(e) => updateField('timing_engine', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                >
                  {timingChoices.map((eng) => (
                    <option key={eng} value={eng}>
                      {eng}
                    </option>
                  ))}
                </select>
              </label>

              <div className="flex flex-col gap-1.5">
                <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={diarizationEnabled}
                    onChange={(e) => {
                      if (e.target.checked) {
                        updateField('diarization', lastActiveDiarization || 'nemotron3');
                      } else {
                        if (form.diarization && form.diarization !== 'none') {
                          setLastActiveDiarization(form.diarization);
                        }
                        updateField('diarization', 'none');
                      }
                    }}
                    className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
                  />
                  <span className="text-ui-xs font-medium text-text-main">啟用說話者辨識</span>
                </label>

                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">
                    說話者辨識後端（diarization）
                    {data.diarization == null ? ` · 預設 ${data.effective_diarization}` : ''}
                  </span>
                  <select
                    value={diarizationEnabled ? form.diarization : lastActiveDiarization}
                    disabled={!diarizationEnabled}
                    onChange={(e) => {
                      const nextVal = e.target.value;
                      setLastActiveDiarization(nextVal);
                      updateField('diarization', nextVal);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30 disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {diarizationChoices.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  並行數
                  {data.engine_concurrency == null
                    ? ` · 預設 ${data.effective_engine_concurrency}`
                    : ''}
                </span>
                <input
                  type="number"
                  min={1}
                  step={1}
                  value={form.engine_concurrency}
                  onChange={(e) => updateField('engine_concurrency', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  語言
                  {data.language == null ? ` · 預設 ${data.effective_language}` : ''}
                </span>
                <select
                  value={form.language}
                  onChange={(e) => updateField('language', e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                >
                  {LANGUAGE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                  {hasCustomLanguage ? (
                    <option value={form.language}>{form.language}</option>
                  ) : null}
                </select>
              </label>

              <div className="flex flex-col gap-1">
                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">領域（預設詞庫）</span>
                  <select
                    aria-label="領域（預設詞庫）"
                    value={form.domain}
                    onChange={(e) => updateField('domain', e.target.value)}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                  >
                    <option value="">（不指定領域）</option>
                    {Array.from(new Set([
                      ...availableDomains,
                      ...(form.domain ? [form.domain] : []),
                    ])).map((d) => (
                      <option key={d} value={d}>{d}</option>
                    ))}
                  </select>
                </label>
                {data.domain == null ? (
                  <p className="text-ui-xs text-text-muted">
                    {data.effective_domain
                      ? `目前實際生效預設：${data.effective_domain}`
                      : '預設：不指定領域'}
                  </p>
                ) : null}
              </div>
            </div>

            <div className="pt-3 border-t border-border flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-ui-xs font-medium text-text-muted">
                  各引擎語言覆寫（選填）
                </span>
                <span className="text-ui-xs text-text-muted">
                  未指定時跟隨上方全域設定
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {KNOWN_ENGINES.map((eng) => {
                  const currentVal = form.engine_languages[eng];
                  const options =
                    eng === 'cohere' ? COHERE_LANGUAGE_OPTIONS : LANGUAGE_OPTIONS;
                  const hasCustom =
                    Boolean(currentVal) &&
                    !options.some((opt) => opt.value === currentVal);
                  const globalPreview = form.language || data.effective_language || 'zh';
                  const followLabel =
                    eng === 'cohere' && globalPreview === 'auto'
                      ? '跟隨全域（將退回 zh）'
                      : `跟隨全域（目前：${globalPreview}）`;

                  return (
                    <label key={eng} className="flex flex-col gap-1">
                      <span className="text-ui-xs font-medium text-text-muted font-mono">
                        {eng} 覆寫
                      </span>
                      <select
                        value={currentVal}
                        onChange={(e) => updateEngineLanguage(eng, e.target.value)}
                        className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                      >
                        <option value="">{followLabel}</option>
                        {options.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                        {hasCustom ? (
                          <option value={currentVal}>{currentVal}</option>
                        ) : null}
                      </select>
                    </label>
                  );
                })}
              </div>

              <p className="text-ui-xs text-text-muted">
                Cohere 不支援自動偵測，全域為 auto 時將退回繁中 (zh)。
              </p>
            </div>
          </section>

          {/* 右欄：LLM 指派與輸出開關 */}
          <div className="flex flex-col gap-5">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
              aria-label="融合校正與會議總結 LLM"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-ui-md font-semibold text-text-main">
                  2. 融合校正與會議總結 LLM
                </h2>
                {isLocalOnly ? (
                  <span className="text-ui-xs text-text-muted">僅限本機模式：雲端選項已停用</span>
                ) : null}
              </div>

              <LlmSpecSelect
                label="融合校正 LLM（correction_llm）"
                value={form.correction_llm}
                onChange={(val) => updateField('correction_llm', val)}
                providers={providers}
                privacy={privacy}
                emptyOptionLabel="（未指定／沿用 LLM 設定預設）"
                effectiveValue={!form.correction_llm ? inheritedCorrectionLlm ?? undefined : undefined}
                hint={
                  !form.correction_llm
                    ? inheritedCorrectionLlm
                      ? `目前繼承系統預設：${inheritedCorrectionLlm}`
                      : '目前尚未設定頂層預設 LLM'
                    : undefined
                }
              />

              <LlmSpecSelect
                label="會議總結 LLM（summary_llm）"
                value={form.summary_llm}
                onChange={(val) => updateField('summary_llm', val)}
                providers={providers}
                privacy={privacy}
                emptyOptionLabel="（未指定／沿用 LLM 設定預設）"
                effectiveValue={!form.summary_llm ? inheritedSummaryLlm ?? undefined : undefined}
                hint={
                  !form.summary_llm
                    ? inheritedSummaryLlm
                      ? `目前繼承系統預設：${inheritedSummaryLlm}`
                      : '目前尚未設定頂層預設 LLM'
                    : undefined
                }
              />
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-2.5"
              aria-label="預設輸出與流程開關"
            >
              <h2 className="text-ui-md font-semibold text-text-main mb-0.5">
                3. 預設輸出與流程開關
              </h2>

              <label className="flex items-center justify-between py-1.5 cursor-pointer">
                <span className={`text-ui-sm ${form.docx ? 'text-text-main' : 'text-text-muted'}`}>
                  輸出 Word 文件（.docx）
                  {data.docx == null ? (
                    <span className="text-ui-xs text-text-muted ml-2">
                      · 預設：{data.effective_docx ? '開啟' : '關閉'}
                    </span>
                  ) : null}
                </span>
                <input
                  type="checkbox"
                  checked={form.docx}
                  onChange={(e) => updateField('docx', e.target.checked)}
                  className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
                />
              </label>

              <label className="flex items-center justify-between py-1.5 cursor-pointer">
                <span className={`text-ui-sm ${form.no_correction ? 'text-text-main' : 'text-text-muted'}`}>
                  不校正（略過 LLM 融合校正）
                  {data.no_correction == null ? (
                    <span className="text-ui-xs text-text-muted ml-2">
                      · 預設：{data.effective_no_correction ? '開啟' : '關閉'}
                    </span>
                  ) : null}
                </span>
                <input
                  type="checkbox"
                  checked={form.no_correction}
                  onChange={(e) => updateField('no_correction', e.target.checked)}
                  className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
                />
              </label>

              <label className="flex items-center justify-between py-1.5 cursor-pointer">
                <span className={`text-ui-sm ${form.no_summary ? 'text-text-main' : 'text-text-muted'}`}>
                  不產總結
                  {data.no_summary == null ? (
                    <span className="text-ui-xs text-text-muted ml-2">
                      · 預設：{data.effective_no_summary ? '開啟' : '關閉'}
                    </span>
                  ) : null}
                </span>
                <input
                  type="checkbox"
                  checked={form.no_summary}
                  onChange={(e) => updateField('no_summary', e.target.checked)}
                  className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
                />
              </label>

              <div className="pt-2 border-t border-border flex items-center justify-between gap-2 flex-wrap">
                <label className="flex items-center gap-2.5 py-1 cursor-pointer flex-1">
                  <input
                    type="checkbox"
                    checked={form.voiceprint_enabled}
                    onChange={(e) => updateField('voiceprint_enabled', e.target.checked)}
                    className="rounded border-border bg-canvas text-primary focus:ring-primary w-4 h-4"
                  />
                  <span
                    className={`text-ui-sm ${form.voiceprint_enabled ? 'text-text-main' : 'text-text-muted'}`}
                  >
                    啟用自動聲紋辨識
                    {data.voiceprint_enabled == null ? (
                      <span className="text-ui-xs text-text-muted ml-2">
                        · 預設：{data.effective_voiceprint_enabled ? '開啟' : '關閉'}
                      </span>
                    ) : null}
                  </span>
                </label>
                <Link
                  to="/studio/voiceprints"
                  className="text-ui-xs text-primary-accent hover:underline shrink-0"
                >
                  前往聲紋管理 →
                </Link>
              </div>
            </section>
          </div>
        </div>
      </div>
    </form>
  );
}
