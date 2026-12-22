import { useRef, useState } from 'react';
import { KeyRound, Trash2 } from 'lucide-react';
import { apiRequest, type Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { LocalityBadge } from './LocalityBadge';
import { ModelPickerField } from './ModelPickerField';
import { ModelTestSection, type ModelTestResult } from './ModelTestSection';
import {
  ASR_PROVIDER_CAPABILITIES,
  comparableAsrProviderPayload,
} from './asrProviderFields';

export type AsrEditorTarget =
  | { mode: 'edit'; provider: Schemas['AsrProviderOut'] }
  | { mode: 'create'; preset: Schemas['AsrPresetOut']; locality?: LocalityOverride };

type LocalityOverride = '' | 'local' | 'cloud';
type ApiKeyAction = 'unchanged' | 'update' | 'clear';

interface AsrProviderEditorProps {
  target: AsrEditorTarget;
  existingNames: string[];
  saving: boolean;
  onSave: (provider: Schemas['PutAsrProviderIn'], isNew: boolean) => Promise<void>;
  onDelete: (name: string) => Promise<void>;
  onCancel: () => void;
}

const fieldClass =
  'min-h-9 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-primary/40 focus-visible:outline-offset-1';
const monoFieldClass = `${fieldClass} font-mono text-ui-xs`;
const NAME_RE = /^[a-z0-9_-]{1,32}$/;

export function suggestAsrProfileName(base: string, existingNames: string[]): string {
  if (!existingNames.includes(base)) return base;
  for (let index = 2; index < 100; index += 1) {
    const candidate = `${base}-${index}`;
    if (!existingNames.includes(candidate)) return candidate;
  }
  return `${base}-new`;
}

export function AsrProviderEditor({
  target,
  existingNames,
  saving,
  onSave,
  onDelete,
  onCancel,
}: AsrProviderEditorProps) {
  const isNew = target.mode === 'create';
  const initial = target.mode === 'edit' ? target.provider : null;
  const preset = target.mode === 'create' ? target.preset : null;
  const kind = initial?.kind ?? preset!.kind;
  const capability = ASR_PROVIDER_CAPABILITIES[kind];
  const [name, setName] = useState(() =>
    initial ? initial.name : suggestAsrProfileName(preset!.id, existingNames),
  );
  const [model, setModel] = useState(initial?.model ?? preset!.model);
  const [authMode, setAuthMode] = useState<'ai-studio' | 'vertex-ai'>(
    initial?.auth_mode ?? preset!.auth_mode,
  );
  const [project, setProject] = useState(initial?.project ?? preset?.project ?? '');
  const [location, setLocation] = useState(initial?.location ?? preset?.location ?? 'global');
  const [mode, setMode] = useState<'verbatim' | 'smart'>(initial?.mode ?? 'verbatim');
  const [baseUrl, setBaseUrl] = useState(initial?.base_url ?? preset?.base_url ?? '');
  const [locality, setLocality] = useState<LocalityOverride>(
    initial?.locality ?? (target.mode === 'create' ? target.locality ?? '' : ''),
  );
  const [apiKeyEnv, setApiKeyEnv] = useState(initial?.api_key_env ?? '');
  const [supportsWordTimestamps, setSupportsWordTimestamps] = useState(
    initial?.supports_word_timestamps ?? preset?.supports_word_timestamps ?? true,
  );
  const [wholeAudio, setWholeAudio] = useState(initial?.whole_audio ?? preset?.whole_audio ?? true);
  const [maxUploadMb, setMaxUploadMb] = useState(String(initial?.max_upload_mb ?? 24));
  const [timeoutSec, setTimeoutSec] = useState(String(initial?.timeout_sec ?? 120));
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [apiKeyAction, setApiKeyAction] = useState<ApiKeyAction>('unchanged');
  const [validationError, setValidationError] = useState<string | null>(null);
  const [loadingModels, setLoadingModels] = useState(false);
  const [hasLoadedModels, setHasLoadedModels] = useState(false);
  const [loadedModels, setLoadedModels] = useState<string[]>([]);
  const [recommendedModels, setRecommendedModels] = useState<string[]>([]);
  const [modelsLatencyMs, setModelsLatencyMs] = useState<number | null>(null);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ModelTestResult | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const validationRef = useRef<HTMLDivElement>(null);

  const clearConnectionResults = () => {
    setHasLoadedModels(false);
    setLoadedModels([]);
    setRecommendedModels([]);
    setModelsLatencyMs(null);
    setModelsError(null);
    setTestResult(null);
  };

  const buildPayload = (withSecret: boolean): Schemas['PutAsrProviderIn'] => {
    const payload: Schemas['PutAsrProviderIn'] = {
      name: name.trim(),
      kind,
      model: model.trim(),
      auth_mode: kind === 'gemini-transcribe' ? authMode : 'ai-studio',
      project: kind === 'gemini-transcribe' && authMode === 'vertex-ai' ? project.trim() || null : null,
      location: kind === 'gemini-transcribe' && authMode === 'vertex-ai' ? location.trim() || null : null,
      mode: kind === 'gemini-transcribe' ? mode : 'verbatim',
      base_url: kind === 'openai-audio-compat' ? baseUrl.trim() : null,
      api_key_env: apiKeyEnv.trim() || null,
      locality: (capability.fixedLocality ?? locality) || null,
      supports_word_timestamps: supportsWordTimestamps,
      whole_audio: wholeAudio,
      max_upload_mb: Number(maxUploadMb),
      timeout_sec: Number(timeoutSec),
    };
    if (withSecret && apiKeyAction === 'update') payload.api_key = apiKeyInput;
    if (withSecret && apiKeyAction === 'clear') payload.api_key = '';
    return payload;
  };

  const originalSignature = initial
    ? JSON.stringify(comparableAsrProviderPayload(initial))
    : null;
  const currentProvider = buildPayload(false);
  const currentSignature = JSON.stringify(comparableAsrProviderPayload(currentProvider));

  const validateConnection = (): boolean => {
    let error: string | null = null;
    if (capability.requiresBaseUrl && !baseUrl.trim()) {
      error = '請輸入 OpenAI 相容端點的 Base URL';
    } else if (capability.requiresVertexProject && authMode === 'vertex-ai' && !project.trim()) {
      error = '使用 Vertex AI 時請輸入 GCP Project ID；若透過 ADC 認證，API 金鑰可留空';
    } else if (capability.requiresVertexProject && authMode === 'vertex-ai' && !location.trim()) {
      error = '使用 Vertex AI 時請輸入 Vertex AI Region';
    }
    setValidationError(error);
    if (error) requestAnimationFrame(() => validationRef.current?.focus());
    return error === null;
  };

  const validate = (): boolean => {
    let error: string | null = null;
    if (isNew && !NAME_RE.test(name.trim())) {
      error = '設定檔名稱僅允許小寫英數字、連字號與底線（長度 1–32）';
    } else if (isNew && existingNames.includes(name.trim())) {
      error = `設定檔名稱「${name.trim()}」已存在，請使用其他名稱`;
    } else if (!model.trim()) {
      error = '請先輸入或載入並選擇模型名稱';
    } else if (capability.requiresBaseUrl && !baseUrl.trim()) {
      error = '請輸入 OpenAI 相容端點的 Base URL';
    } else if (capability.requiresVertexProject && authMode === 'vertex-ai' && !project.trim()) {
      error = '使用 Vertex AI 時請輸入 GCP Project ID；若透過 ADC 認證，API 金鑰可留空';
    } else if (capability.requiresVertexProject && authMode === 'vertex-ai' && !location.trim()) {
      error = '使用 Vertex AI 時請輸入 Vertex AI Region';
    } else if (!Number.isFinite(Number(maxUploadMb)) || Number(maxUploadMb) <= 0) {
      error = '單檔分段上限必須是大於 0 的數值';
    } else if (!Number.isFinite(Number(timeoutSec)) || Number(timeoutSec) <= 0) {
      error = '請求逾時必須是大於 0 的數值';
    }
    setValidationError(error);
    if (error) requestAnimationFrame(() => validationRef.current?.focus());
    return error === null;
  };

  const isConnectionUnchanged =
    !isNew &&
    initial !== null &&
    authMode === initial.auth_mode &&
    (kind !== 'gemini-transcribe' ||
      authMode !== 'vertex-ai' ||
      (project.trim() === (initial.project ?? '') && location.trim() === (initial.location ?? ''))) &&
    (kind !== 'openai-audio-compat' || baseUrl.trim() === (initial.base_url ?? '')) &&
    apiKeyEnv.trim() === (initial.api_key_env ?? '') &&
    apiKeyAction === 'unchanged';

  const handleLoadModels = async () => {
    if (!validateConnection()) return;
    setModelsError(null);
    setLoadingModels(true);
    try {
      const body = isConnectionUnchanged
        ? { name: initial!.name }
        : {
            ...buildPayload(true),
            name: initial ? initial.name : name.trim(),
            model: model.trim(),
            max_upload_mb: Number.isFinite(Number(maxUploadMb)) && Number(maxUploadMb) > 0 ? Number(maxUploadMb) : 24,
            timeout_sec: Number.isFinite(Number(timeoutSec)) && Number(timeoutSec) > 0 ? Number(timeoutSec) : 120,
          };
      const result = await apiRequest<Schemas['ListAsrModelsResponse']>(
        '/api/v1/settings/asr/models',
        { method: 'POST', body },
      );
      setHasLoadedModels(true);
      setModelsLatencyMs(result.latency_ms ?? null);
      if (result.ok) {
        setLoadedModels(result.models ?? []);
        setRecommendedModels(result.recommended_models ?? []);
        setModelsError(null);
      } else {
        setLoadedModels([]);
        setRecommendedModels([]);
        setModelsError(result.error || '載入模型清單失敗');
      }
    } catch (error) {
      setHasLoadedModels(true);
      setLoadedModels([]);
      setRecommendedModels([]);
      setModelsLatencyMs(null);
      setModelsError(error instanceof Error ? error.message : '載入模型清單失敗');
    } finally {
      setLoadingModels(false);
    }
  };

  const handleTest = async () => {
    if (!validateConnection()) return;
    if (!model.trim()) {
      setValidationError('請先輸入或載入並選擇模型名稱');
      requestAnimationFrame(() => validationRef.current?.focus());
      return;
    }
    setTestResult(null);
    setTesting(true);
    const useSaved = !isNew && originalSignature === currentSignature && apiKeyAction === 'unchanged';
    try {
      const body = useSaved
        ? { name: initial!.name }
        : {
            ...buildPayload(true),
            name: initial ? initial.name : name.trim() || 'draft',
            max_upload_mb: Number.isFinite(Number(maxUploadMb)) && Number(maxUploadMb) > 0 ? Number(maxUploadMb) : 24,
            timeout_sec: Number.isFinite(Number(timeoutSec)) && Number(timeoutSec) > 0 ? Number(timeoutSec) : 120,
          };
      const result = await apiRequest<Schemas['TestAsrConnectionResponse']>(
        '/api/v1/settings/asr/test',
        { method: 'POST', body },
      );
      setTestResult({
        ok: result.ok,
        latencyMs: result.latency_ms,
        locality: result.locality,
        message: result.message || (result.ok ? '模型驗證成功' : '模型測試失敗'),
        summary: result.summary ?? null,
        error: result.error ?? null,
      });
    } catch (error) {
      setTestResult({
        ok: false,
        latencyMs: 0,
        locality: null,
        message: '模型測試失敗',
        error: error instanceof Error ? error.message : '模型測試失敗',
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!validate()) return;
    await onSave(buildPayload(true), isNew);
  };

  return (
    <aside
      aria-label={isNew ? '新增 ASR 設定檔' : `編輯 ASR 設定檔 ${initial?.name ?? ''}`}
      className="bg-surface flex flex-col min-h-0 border-t xl:border-t-0 border-border"
    >
      <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-ui-sm font-semibold text-text-main">
            {isNew ? '新增轉錄設定檔' : '編輯轉錄設定檔'}
          </h2>
          <p className="font-mono text-ui-xs text-text-muted truncate">{name}</p>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <Badge tone="neutral">{kind}</Badge>
          {initial ? <LocalityBadge locality={initial.effective_locality} /> : null}
        </div>
      </div>

      <form aria-labelledby="asr-editor-title" onSubmit={handleSubmit} noValidate className="flex-1 flex flex-col min-h-0">
        <h3 id="asr-editor-title" className="sr-only">ASR Provider 設定</h3>
        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-4">
          {validationError ? (
            <div
              ref={validationRef}
              tabIndex={-1}
              role="alert"
              className="rounded-md border border-danger/50 bg-danger-soft px-3 py-2 text-ui-xs text-danger focus-visible:outline-2 focus-visible:outline-danger"
            >
              {validationError}
            </div>
          ) : null}

          {isNew ? (
            <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
              設定檔名稱
              <input
                id="asr-name"
                name="name"
                required
                maxLength={32}
                pattern="[a-z0-9_-]{1,32}"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={name}
                onChange={(event) => setName(event.target.value)}
                className={monoFieldClass}
                aria-describedby="asr-name-hint"
              />
              <span id="asr-name-hint" className="font-normal">小寫英數字、連字號或底線，供 asr: 規格字串引用</span>
            </label>
          ) : null}

          {/* 1. 連線與認證設定 */}
          {kind === 'gemini-transcribe' ? (
            <>
              <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                認證模式
                <select
                  name="auth_mode"
                  value={authMode}
                  onChange={(event) => {
                    setAuthMode(event.target.value as 'ai-studio' | 'vertex-ai');
                    clearConnectionResults();
                  }}
                  className={fieldClass}
                >
                  <option value="ai-studio">Google AI Studio（API Key）</option>
                  <option value="vertex-ai">Vertex AI（ADC 或 API Key）</option>
                </select>
              </label>
              {authMode === 'vertex-ai' ? (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                    GCP Project ID
                    <input
                      name="project"
                      required
                      autoComplete="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      value={project}
                      onChange={(event) => {
                        setProject(event.target.value);
                        clearConnectionResults();
                      }}
                      className={monoFieldClass}
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                    Vertex AI Region
                    <input
                      name="location"
                      list="asr-regions"
                      required
                      autoComplete="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      value={location}
                      onChange={(event) => {
                        setLocation(event.target.value);
                        clearConnectionResults();
                      }}
                      className={monoFieldClass}
                    />
                    <datalist id="asr-regions">
                      <option value="global" />
                      <option value="us" />
                      <option value="eu" />
                    </datalist>
                  </label>
                </div>
              ) : null}
            </>
          ) : (
            <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
              Base URL
              <input
                name="base_url"
                type="url"
                required
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="https://api.openai.com/v1"
                value={baseUrl}
                onChange={(event) => {
                  setBaseUrl(event.target.value);
                  clearConnectionResults();
                }}
                className={monoFieldClass}
              />
            </label>
          )}

          {/* 2. 認證秘密 */}
          <fieldset className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-3">
            <legend className="px-1 text-ui-xs font-semibold text-text-main inline-flex items-center gap-1.5">
              <KeyRound className="w-3.5 h-3.5" aria-hidden="true" />認證秘密
            </legend>
            <div className="flex items-center justify-between gap-2 text-ui-xs">
              <span className="text-text-muted">API 金鑰狀態</span>
              {initial?.has_api_key ? (
                <span className="font-mono text-text-main">已設定 · <span>{initial.api_key_masked ?? '已遮罩'}</span></span>
              ) : <span className="text-text-muted">未設定</span>}
            </div>
            {apiKeyAction === 'clear' ? (
              <div role="status" className="flex items-center justify-between gap-2 rounded border border-danger/30 bg-danger-soft/70 px-2.5 py-2 text-ui-xs">
                <span className="text-danger">儲存時將清除目前金鑰</span>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setApiKeyAction('unchanged');
                    clearConnectionResults();
                  }}
                >
                  復原
                </Button>
              </div>
            ) : (
              <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                新 API 金鑰
                <input
                  name="api_key"
                  type="password"
                  autoComplete="new-password"
                  value={apiKeyInput}
                  onChange={(event) => {
                    setApiKeyInput(event.target.value);
                    setApiKeyAction(event.target.value ? 'update' : 'unchanged');
                    clearConnectionResults();
                  }}
                  placeholder={initial?.has_api_key ? '留空保留；輸入新值才替換' : '可留空，使用環境變數或 ADC'}
                  className={monoFieldClass}
                />
              </label>
            )}
            {initial?.has_api_key && apiKeyAction !== 'clear' ? (
              <div>
                <Button
                  variant="danger"
                  size="sm"
                  onClick={() => {
                    setApiKeyInput('');
                    setApiKeyAction('clear');
                    clearConnectionResults();
                  }}
                >
                  清除金鑰
                </Button>
              </div>
            ) : null}
            <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted pt-2 border-t border-border">
              API Key 環境變數名稱（選填）
              <input
                name="api_key_env"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder={capability.apiKeyEnvPlaceholder}
                value={apiKeyEnv}
                onChange={(event) => {
                  setApiKeyEnv(event.target.value);
                  clearConnectionResults();
                }}
                className={monoFieldClass}
              />
              <span className="font-normal">環境變數優先於本機安全金鑰檔；舊金鑰與遮罩值絕不會回填到輸入框。</span>
            </label>
          </fieldset>

          {/* 3. 模型名稱與載入模型 */}
          <ModelPickerField
            label="模型名稱"
            inputName="model"
            required
            value={model}
            onChange={(nextModel) => {
              setModel(nextModel);
              setTestResult(null);
            }}
            disabled={saving || testing}
            loadingModels={loadingModels}
            onLoadModels={() => void handleLoadModels()}
            models={loadedModels}
            recommendedModels={recommendedModels}
            modelsLatencyMs={modelsLatencyMs}
            modelsError={modelsError}
            hasLoadedModels={hasLoadedModels}
            recommendedGroupLabel="建議語音轉錄模型"
            otherGroupLabel="其他可用模型"
            inputClassName={monoFieldClass}
          />

          {/* 4. 進階參數 */}
          {kind === 'gemini-transcribe' ? (
            <>
              <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                轉錄模式
                <select
                  name="mode"
                  value={mode}
                  onChange={(event) => {
                    setMode(event.target.value as 'verbatim' | 'smart');
                    setTestResult(null);
                  }}
                  className={fieldClass}
                >
                  <option value="verbatim">Verbatim（完整逐字，建議）</option>
                  <option value="smart">Smart（模型整理）</option>
                </select>
              </label>
              <p className="rounded-md bg-canvas border border-border px-3 py-2 text-ui-xs text-text-muted leading-relaxed">
                任務選用詞庫時，系統會自動將前 1,000 個高權重標準詞注入 Gemini 詞彙偏置；轉錄設定與金鑰只儲存在這台機器。
              </p>
            </>
          ) : (
            <>
              <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                連線位置覆寫
                <select
                  name="locality"
                  value={locality}
                  onChange={(event) => {
                    setLocality(event.target.value as LocalityOverride);
                    setTestResult(null);
                  }}
                  className={fieldClass}
                >
                  <option value="">自動依網址判定</option>
                  <option value="local">本機（local）</option>
                  <option value="cloud">雲端（cloud）</option>
                </select>
                {initial ? (
                  <span className="font-normal">目前生效：{initial.effective_locality === 'local' ? '本機' : '雲端'}；自動判定不會被固化為覆寫值</span>
                ) : null}
              </label>
              <div className="grid grid-cols-2 gap-3">
                <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                  單檔分段上限（MB）
                  <input
                    name="max_upload_mb"
                    type="number"
                    min={0.1}
                    step="any"
                    required
                    value={maxUploadMb}
                    onChange={(event) => {
                      setMaxUploadMb(event.target.value);
                      setTestResult(null);
                    }}
                    className={monoFieldClass}
                  />
                </label>
                <label className="flex flex-col gap-1 text-ui-xs font-medium text-text-muted">
                  請求逾時（秒）
                  <input
                    name="timeout_sec"
                    type="number"
                    min={1}
                    step="any"
                    required
                    value={timeoutSec}
                    onChange={(event) => {
                      setTimeoutSec(event.target.value);
                      setTestResult(null);
                    }}
                    className={monoFieldClass}
                  />
                </label>
              </div>
              <p className="text-ui-xs text-text-muted leading-relaxed">選用詞庫時會自動轉為 OpenAI prompt；超過單檔上限便安全分段，不會因大小限制中斷整場任務。</p>
            </>
          )}

          <fieldset className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-3">
            <legend className="px-1 text-ui-xs font-semibold text-text-main">轉錄能力</legend>
            <label className="flex items-center justify-between gap-3 text-ui-sm text-text-main cursor-pointer">
              支援單字時間戳記
              <input
                name="supports_word_timestamps"
                type="checkbox"
                checked={supportsWordTimestamps}
                onChange={(event) => {
                  setSupportsWordTimestamps(event.target.checked);
                  setTestResult(null);
                }}
                className="w-4 h-4 accent-primary"
              />
            </label>
            {!supportsWordTimestamps ? (
              <p className="text-ui-xs text-amber-text">作為計時引擎時，字幕將改用段落比例時間分配。</p>
            ) : null}
            <label className="flex items-center justify-between gap-3 text-ui-sm text-text-main cursor-pointer">
              整場音訊一次轉錄
              <input
                name="whole_audio"
                type="checkbox"
                checked={wholeAudio}
                onChange={(event) => {
                  setWholeAudio(event.target.checked);
                  setTestResult(null);
                }}
                className="w-4 h-4 accent-primary"
              />
            </label>
          </fieldset>

          {/* 5. 測試模型 */}
          <ModelTestSection
            testing={testing}
            disabled={saving || loadingModels}
            onTest={() => void handleTest()}
            result={testResult}
          />
        </div>

        <div className="px-4 py-3 border-t border-border bg-surface-elevated/40 flex items-center justify-between gap-2">
          <div>
            {!isNew ? (
              <Button variant="danger" size="sm" onClick={() => setConfirmDeleteOpen(true)} disabled={saving}>
                <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />刪除
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" onClick={onCancel} disabled={saving}>取消</Button>
            <Button type="submit" variant="primary" disabled={saving}>{saving ? '儲存中…' : '儲存設定'}</Button>
          </div>
        </div>
      </form>

      {!isNew && initial ? (
        <ConfirmDialog
          open={confirmDeleteOpen}
          title="刪除 ASR 設定檔"
          description={`確定要刪除「${initial.name}」嗎？\n已儲存的 API 金鑰也會一併移除；若流程仍引用此設定，系統會拒絕刪除。`}
          confirmLabel="確認刪除"
          danger
          busy={saving}
          onCancel={() => setConfirmDeleteOpen(false)}
          onConfirm={() => {
            setConfirmDeleteOpen(false);
            void onDelete(initial.name);
          }}
        />
      ) : null}
    </aside>
  );
}
