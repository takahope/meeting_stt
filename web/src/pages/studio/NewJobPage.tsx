import { useMutation, useQuery } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, FileJson, Play, Upload, X } from 'lucide-react';
import { useEffect, useId, useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { formatFileSize } from '../../components/jobs/jobFormatters';
import { Button } from '../../components/ui/Button';

interface RawAsrPreview {
  segmentCount: number;
  engines: string[];
  speakers: string[];
}

function tryInspectRawAsr(text: string): RawAsrPreview | null {
  try {
    const parsed = JSON.parse(text) as {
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

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<RawAsrPreview | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  // 說話者對應：per-row 狀態（key = 說話者標籤，value = 顯示名稱）
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({});
  // 備用自由文字輸入（無偵測到說話者時使用）
  const [speakersFallback, setSpeakersFallback] = useState('');

  const [timingEngine, setTimingEngine] = useState('cohere');
  const [language, setLanguage] = useState('zh');
  const [domain, setDomain] = useState('');
  const [correctionLlm, setCorrectionLlm] = useState('');
  const [summaryLlm, setSummaryLlm] = useState('');
  const [noCorrection, setNoCorrection] = useState(false);
  const [noSummary, setNoSummary] = useState(false);
  const [docx, setDocx] = useState(false);
  const [localOnly, setLocalOnly] = useState(false);

  const touchedRef = useRef<Set<string>>(new Set());
  const appliedPipelineRef = useRef(false);

  const pipelineQuery = useQuery({
    queryKey: ['settings', 'pipeline'],
    queryFn: () => apiRequest<Schemas['PipelineSettingsOut']>('/api/v1/settings/pipeline'),
  });

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const statsQuery = useQuery({
    queryKey: ['glossary', 'stats'],
    queryFn: () => apiRequest<Schemas['GlossaryStatsResponse']>('/api/v1/glossary/stats'),
  });

  useEffect(() => {
    const pl = pipelineQuery.data;
    if (!pl || appliedPipelineRef.current) return;
    appliedPipelineRef.current = true;

    const touched = touchedRef.current;
    if (!touched.has('timingEngine')) {
      setTimingEngine(pl.timing_engine ?? pl.effective_timing_engine ?? 'cohere');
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

  const providers = useMemo(() => llmSettingsQuery.data?.providers ?? [], [llmSettingsQuery.data?.providers]);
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

  // 領域下拉選項（來自詞庫統計 + 當前值）
  const domainOptions = useMemo(() => {
    const opts = new Set<string>(statsQuery.data?.domains ?? []);
    if (domain) opts.add(domain);
    return Array.from(opts).sort();
  }, [statsQuery.data?.domains, domain]);

  // 目前選取的 correction_llm provider
  const selectedCorrProvider = useMemo(
    () => providers.find((p) => `profile:${p.name}` === correctionLlm),
    [providers, correctionLlm],
  );
  const selectedSumProvider = useMemo(
    () => providers.find((p) => `profile:${p.name}` === summaryLlm),
    [providers, summaryLlm],
  );

  const createJobMutation = useMutation({
    mutationFn: (formData: FormData) =>
      apiRequest<Schemas['CreateJobAcceptedResponse']>('/api/v1/jobs', {
        method: 'POST',
        body: formData,
      }),
    onSuccess: (res) => {
      navigate(`/studio/jobs/${res.job_id}`);
    },
    onSettled: () => {
      submittingRef.current = false;
    },
  });

  const handleSelectFile = (file: File | null) => {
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
        // 初始化 per-row 說話者對應
        setSpeakerNames(Object.fromEntries(p.speakers.map((s) => [s, ''])));
      }
    };
    reader.readAsText(file);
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
      handleSelectFile(file);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (submittingRef.current || createJobMutation.isPending) return;

    if (!selectedFile) {
      setFileError('請先選擇或拖放 raw_asr.json 檔案');
      return;
    }

    submittingRef.current = true;
    const touched = touchedRef.current;
    const fd = new FormData();
    fd.append('raw_asr', selectedFile);

    // 說話者對應：per-row 或 fallback 文字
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

    if (touched.has('timingEngine') && timingEngine) fd.append('timing_engine', timingEngine);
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

    createJobMutation.mutate(fd);
  };

  const detectedSpeakers = preview?.speakers ?? [];
  const hasDetectedSpeakers = detectedSpeakers.length > 0;

  return (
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
          <Button
            type="submit"
            variant="primary"
            size="md"
            disabled={createJobMutation.isPending}
          >
            <Play className="w-4 h-4" aria-hidden="true" />
            <span>{createJobMutation.isPending ? '建立中…' : '建立並開始處理'}</span>
          </Button>
        </div>
      </header>

      <div className="flex-1 p-5">
        <div className="grid grid-cols-1 lg:grid-cols-[1fr_440px] gap-5 items-start">
          {/* 左欄：檔案上傳與說話者對應 */}
          <div className="flex flex-col gap-5">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
              aria-label="上傳 raw_asr.json"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-ui-md font-semibold text-text-main">
                  1. 上傳多引擎 ASR 結果（raw_asr.json）
                </h2>
                <span className="text-ui-xs text-text-muted">支援拖放或點擊選取單檔</span>
              </div>

              <input
                ref={fileInputRef}
                id={fileInputId}
                type="file"
                accept=".json,application/json"
                aria-label="選擇 raw_asr.json 檔案"
                className="sr-only"
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  handleSelectFile(file);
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
                    : selectedFile
                      ? 'border-primary/50 bg-canvas'
                      : 'border-border bg-canvas'
                }`}
              >
                {selectedFile ? (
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
                          handleSelectFile(null);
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

              {fileError ? (
                <p role="alert" className="text-ui-xs text-danger">
                  {fileError}
                </p>
              ) : null}
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
              aria-label="說話者對應"
            >
              <div className="flex items-center justify-between">
                <h2 className="text-ui-md font-semibold text-text-main">2. 說話者對應（Display Name）</h2>
                {hasDetectedSpeakers ? (
                  <span className="text-ui-xs text-text-muted tabular-nums">
                    偵測到 {detectedSpeakers.length} 位說話者
                  </span>
                ) : null}
              </div>

              {hasDetectedSpeakers ? (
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
          </div>

          {/* 右欄：管線、LLM 與處理選項 */}
          <div className="flex flex-col gap-5">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
              aria-label="管線與領域設定"
            >
              <h2 className="text-ui-md font-semibold text-text-main">3. 管線與領域設定</h2>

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
                  <option value="cohere">cohere</option>
                  <option value="breeze">breeze</option>
                  <option value="qwen3">qwen3</option>
                </select>
              </label>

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
                      touchedRef.current.add('domain');
                      setDomain(e.target.value);
                    }}
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
                  >
                    <option value="">（不指定）</option>
                    {domainOptions.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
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
                {!effectiveLocalOnly && (providers.some((p) => p.effective_locality !== 'local')) ? null : (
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
  );
}
