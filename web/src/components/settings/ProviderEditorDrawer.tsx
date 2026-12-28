import { useState } from 'react';
import { KeyRound, Trash2 } from 'lucide-react';
import { apiRequest, type Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { LlamaServerStatusBox } from './LlamaServerStatusBox';
import { LocalityBadge } from './LocalityBadge';
import { ModelPickerField } from './ModelPickerField';
import { ModelTestSection, type ModelTestResult } from './ModelTestSection';
import { formatExtraArgs, parseExtraArgs } from './llmHelpers';

export type ProviderEditorTarget =
  | { mode: 'edit'; provider: Schemas['ProviderOut'] }
  | { mode: 'create-openai'; preset?: Schemas['SettingsPresetOut'] }
  | { mode: 'create-llama' };

type ApiKeyAction = 'unchanged' | 'update' | 'clear';

interface ProviderEditorDrawerProps {
  target: ProviderEditorTarget;
  existingNames: string[];
  liveStatus: Schemas['LlmProviderStatus'] | null;
  saving: boolean;
  restartRequired?: boolean;
  restarting?: boolean;
  onRestart?: (name: string) => Promise<void> | void;
  onSave: (provider: Schemas['PutProviderIn'], isNew: boolean) => Promise<void> | void;
  onDelete?: (name: string) => Promise<void> | void;
  onCancel: () => void;
}

function formatFloatInput(val: number): string {
  return Number.isInteger(val) ? val.toFixed(1) : String(val);
}

function parseFiniteNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

const PROVIDER_NAME_RE = /^[a-z0-9_-]{1,32}$/;

function suggestUniqueName(base: string, existingNames: string[]): string {
  const existing = new Set(existingNames);
  if (!existing.has(base)) return base;
  for (let i = 2; i < 100; i += 1) {
    const candidate = `${base}-${i}`;
    if (!existing.has(candidate)) return candidate;
  }
  return `${base}-new`;
}

export function ProviderEditorDrawer({
  target,
  existingNames,
  liveStatus,
  saving,
  restartRequired = false,
  restarting = false,
  onRestart,
  onSave,
  onDelete,
  onCancel,
}: ProviderEditorDrawerProps) {
  const isNew = target.mode !== 'edit';
  const initialProvider = target.mode === 'edit' ? target.provider : null;
  const kind: 'openai-compat' | 'llama-server' =
    target.mode === 'create-llama'
      ? 'llama-server'
      : target.mode === 'create-openai'
        ? 'openai-compat'
        : target.provider.kind === 'llama-server'
          ? 'llama-server'
          : 'openai-compat';

  const [name, setName] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.name;
    if (target.mode === 'create-openai' && target.preset) {
      return suggestUniqueName(target.preset.id, existingNames);
    }
    if (target.mode === 'create-llama') {
      return suggestUniqueName('llama-local', existingNames);
    }
    return '';
  });

  // openai-compat 欄位
  const [baseUrl, setBaseUrl] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.base_url ?? '';
    if (target.mode === 'create-openai' && target.preset) return target.preset.base_url;
    return '';
  });
  const [model, setModel] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.model || 'default';
    return 'default';
  });
  // 重要：locality 只能來自 provider.locality（覆寫值），絕不可用 effective_locality 初始化！
  const [locality, setLocality] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.locality ?? '';
    return '';
  });
  const [correctionReasoningEffort, setCorrectionReasoningEffort] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.correction_reasoning_effort ?? '';
    return '';
  });
  const [supportsJson, setSupportsJson] = useState(initialProvider?.supports_summary_json ?? false);
  const [supportsSampling, setSupportsSampling] = useState(initialProvider?.supports_sampling ?? false);
  const [summaryReasoningEffort, setSummaryReasoningEffort] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.summary_reasoning_effort ?? '';
    return '';
  });
  const [apiKeyEnv, setApiKeyEnv] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.api_key_env ?? '';
    return '';
  });
  const [apiKeyAction, setApiKeyAction] = useState<ApiKeyAction>('unchanged');
  const [apiKeyInput, setApiKeyInput] = useState<string>('');

  // llama-server 欄位
  const [modelPath, setModelPath] = useState<string>(() => {
    if (target.mode === 'edit') return target.provider.model_path ?? '';
    return '';
  });
  const [correctionThinking, setCorrectionThinking] = useState<boolean>(() => {
    if (target.mode === 'edit') return Boolean(target.provider.correction_thinking ?? false);
    return false;
  });
  const [summaryThinking, setSummaryThinking] = useState<boolean>(() => {
    if (target.mode === 'edit') {
      return target.provider.summary_thinking !== null && target.provider.summary_thinking !== undefined
        ? Boolean(target.provider.summary_thinking)
        : true;
    }
    return true;
  });
  const [idleTimeoutMin, setIdleTimeoutMin] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.idle_timeout_min != null) {
      return String(target.provider.idle_timeout_min);
    }
    return '10';
  });
  const [extraArgsText, setExtraArgsText] = useState<string>(() => {
    if (target.mode === 'edit') return formatExtraArgs(target.provider.extra_args);
    return '';
  });
  const [temperature, setTemperature] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.temperature != null) {
      return formatFloatInput(target.provider.temperature);
    }
    return '1.0';
  });
  const [topP, setTopP] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.top_p != null) {
      return formatFloatInput(target.provider.top_p);
    }
    return '0.95';
  });
  const [topK, setTopK] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.top_k != null) {
      return String(target.provider.top_k);
    }
    return '20';
  });
  const [minP, setMinP] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.min_p != null) {
      return formatFloatInput(target.provider.min_p);
    }
    return '0.0';
  });
  const [maxTokens, setMaxTokens] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.max_tokens != null) {
      return String(target.provider.max_tokens);
    }
    return '';
  });
  const [contextSize, setContextSize] = useState<string>(() => {
    if (target.mode === 'edit' && target.provider.context_size != null) {
      return String(target.provider.context_size);
    }
    return '128000';
  });

  // 載入模型狀態（與測試模型完全解耦）
  const [loadingModels, setLoadingModels] = useState(false);
  const [hasLoadedModels, setHasLoadedModels] = useState(false);
  const [loadedModels, setLoadedModels] = useState<string[]>([]);
  const [modelsLatencyMs, setModelsLatencyMs] = useState<number | null>(null);
  const [modelsError, setModelsError] = useState<string | null>(null);

  // 測試模型狀態
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<ModelTestResult | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const clearConnectionResults = () => {
    setHasLoadedModels(false);
    setLoadedModels([]);
    setModelsLatencyMs(null);
    setModelsError(null);
    setTestResult(null);
  };

  const buildModelsPayload = (): Schemas['ListLlmModelsRequest'] => {
    const unchangedConnection =
      !isNew &&
      initialProvider !== null &&
      baseUrl.trim() === (initialProvider.base_url ?? '') &&
      apiKeyEnv.trim() === (initialProvider.api_key_env ?? '') &&
      locality === (initialProvider.locality ?? '') &&
      apiKeyAction === 'unchanged';

    if (unchangedConnection && initialProvider) {
      return { name: initialProvider.name };
    }

    const payload: Schemas['ListLlmModelsRequest'] = {
      ...(initialProvider ? { name: initialProvider.name } : {}),
      base_url: baseUrl.trim(),
      api_key_env: apiKeyEnv.trim() || null,
      locality: locality === '' ? null : (locality as 'local' | 'cloud'),
    };
    if (apiKeyAction === 'update' && apiKeyInput.trim()) {
      payload.api_key = apiKeyInput.trim();
    } else if (apiKeyAction === 'clear') {
      payload.api_key = '';
    }
    return payload;
  };

  const handleLoadModels = async () => {
    setValidationError(null);
    setModelsError(null);
    if (!baseUrl.trim()) {
      setValidationError('請先輸入 Base URL 再載入模型');
      return;
    }

    setLoadingModels(true);
    try {
      const res = await apiRequest<Schemas['ListLlmModelsResponse']>('/api/v1/settings/llm/models', {
        method: 'POST',
        body: buildModelsPayload(),
      });
      setHasLoadedModels(true);
      setModelsLatencyMs(res.latency_ms ?? null);
      if (res.ok) {
        setLoadedModels(res.models ?? []);
        setModelsError(null);
      } else {
        setLoadedModels([]);
        setModelsError(res.error || '載入模型清單失敗');
      }
    } catch (err) {
      setHasLoadedModels(true);
      setLoadedModels([]);
      setModelsLatencyMs(null);
      setModelsError(err instanceof Error ? err.message : '載入模型清單失敗');
    } finally {
      setLoadingModels(false);
    }
  };

  const handleTestModel = async () => {
    setValidationError(null);
    if (kind === 'llama-server' && isNew) {
      setTestResult({
        ok: false,
        latencyMs: 0,
        locality: 'local',
        message: '模型測試失敗',
        error: 'llama-server 設定檔請先儲存後再測試模型',
      });
      return;
    }

    if (kind === 'openai-compat') {
      if (!baseUrl.trim()) {
        setValidationError('請先輸入 Base URL 再測試模型');
        return;
      }
      if (!model.trim()) {
        setValidationError('請先輸入或載入並選擇要測試的模型名稱');
        return;
      }
    }

    const unchangedSaved =
      !isNew &&
      initialProvider !== null &&
      (kind === 'llama-server' ||
        (baseUrl.trim() === (initialProvider.base_url ?? '') &&
          model.trim() === (initialProvider.model ?? '') &&
          apiKeyEnv.trim() === (initialProvider.api_key_env ?? '') &&
          locality === (initialProvider.locality ?? '') &&
          apiKeyAction === 'unchanged' &&
          correctionReasoningEffort === (initialProvider.correction_reasoning_effort ?? '') &&
          summaryReasoningEffort === (initialProvider.summary_reasoning_effort ?? '')));

    setTesting(true);
    setTestResult(null);
    try {
      const draftEffort = correctionReasoningEffort || summaryReasoningEffort || null;
      let payload: Schemas['TestConnectionRequest'];
      if (unchangedSaved && initialProvider) {
        payload = { name: initialProvider.name };
      } else {
        payload = {
          ...(initialProvider ? { name: initialProvider.name } : {}),
          base_url: baseUrl.trim(),
          model: model.trim(),
          api_key_env: apiKeyEnv.trim() || null,
          locality: locality === '' ? null : (locality as 'local' | 'cloud'),
          ...(draftEffort ? { reasoning_effort: draftEffort } : {}),
        };
        if (apiKeyAction === 'update' && apiKeyInput.trim()) {
          payload.api_key = apiKeyInput.trim();
        } else if (apiKeyAction === 'clear') {
          payload.api_key = '';
        }
      }

      const res = await apiRequest<Schemas['TestConnectionResponse']>('/api/v1/settings/llm/test', {
        method: 'POST',
        body: payload,
      });
      const testedModel = res.model || (kind === 'openai-compat' ? model.trim() : null);
      setTestResult({
        ok: res.ok,
        latencyMs: res.latency_ms,
        locality: res.locality,
        message: res.ok
          ? testedModel
            ? `模型 ${testedModel} 驗證成功`
            : '模型驗證成功'
          : '模型測試失敗',
        error: res.error ?? null,
      });
    } catch (err) {
      setTestResult({
        ok: false,
        latencyMs: 0,
        locality: kind === 'llama-server' ? 'local' : null,
        message: '模型測試失敗',
        error: err instanceof Error ? err.message : '模型測試失敗',
      });
    } finally {
      setTesting(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setValidationError(null);

    const trimmedName = name.trim();
    if (isNew) {
      if (!PROVIDER_NAME_RE.test(trimmedName)) {
        setValidationError('設定檔名稱僅允許小寫英數字、連字號與底線（長度 1–32）');
        return;
      }
      if (existingNames.includes(trimmedName)) {
        setValidationError(`設定檔名稱「${trimmedName}」已存在，請使用其他名稱`);
        return;
      }
    }

    if (kind === 'openai-compat') {
      if (!baseUrl.trim()) {
        setValidationError('請輸入 Base URL');
        return;
      }
      if (locality !== '' && locality !== 'local' && locality !== 'cloud') {
        setValidationError('無效的連線位置覆寫值');
        return;
      }
      const putProvider: Schemas['PutProviderIn'] = {
        name: trimmedName,
        kind: 'openai-compat',
        base_url: baseUrl.trim(),
        model: model.trim() || 'default',
        api_key_env: apiKeyEnv.trim() || null,
        locality: locality === '' ? null : locality,
        correction_reasoning_effort: correctionReasoningEffort || null,
        supports_sampling: supportsSampling,
        supports_summary_json: supportsJson,
        summary_reasoning_effort: summaryReasoningEffort || null,
      };
      if (apiKeyAction === 'update' && apiKeyInput.trim()) {
        putProvider.api_key = apiKeyInput.trim();
      } else if (apiKeyAction === 'clear') {
        putProvider.api_key = '';
      }
      await onSave(putProvider, isNew);
      return;
    }

    // llama-server
    if (!modelPath.trim()) {
      setValidationError('請輸入 GGUF 模型路徑（model_path）');
      return;
    }
    const parsedTimeout = parseFiniteNumber(idleTimeoutMin);
    if (parsedTimeout === null || !Number.isInteger(parsedTimeout) || parsedTimeout <= 0) {
      setValidationError('閒置逾時須為大於 0 的整數分鐘');
      return;
    }
    const parsedTemp = parseFiniteNumber(temperature);
    if (parsedTemp === null || parsedTemp < 0) {
      setValidationError('temperature 須為大於等於 0 的數值');
      return;
    }
    const parsedTopP = parseFiniteNumber(topP);
    if (parsedTopP === null || parsedTopP <= 0 || parsedTopP > 1) {
      setValidationError('top_p 須為大於 0 且小於等於 1 的數值');
      return;
    }
    const parsedTopK = parseFiniteNumber(topK);
    if (parsedTopK === null || !Number.isInteger(parsedTopK) || parsedTopK < 0) {
      setValidationError('top_k 須為大於等於 0 的整數');
      return;
    }
    const parsedMinP = parseFiniteNumber(minP);
    if (parsedMinP === null || parsedMinP < 0 || parsedMinP > 1) {
      setValidationError('min_p 須為介於 0 與 1 之間的數值');
      return;
    }
    let parsedMaxTokens: number | null = null;
    if (maxTokens.trim() !== '') {
      const candidateMaxTokens = parseFiniteNumber(maxTokens);
      if (candidateMaxTokens === null || !Number.isInteger(candidateMaxTokens) || candidateMaxTokens < 1) {
        setValidationError('max_tokens 須為大於等於 1 的整數，或留空表示不限制');
        return;
      }
      parsedMaxTokens = candidateMaxTokens;
    }
    const parsedContextSize = parseFiniteNumber(contextSize);
    if (parsedContextSize === null || !Number.isInteger(parsedContextSize) || parsedContextSize < 0) {
      setValidationError('context_size 須為大於等於 0 的整數');
      return;
    }
    const putLlama: Schemas['PutProviderIn'] = {
      name: trimmedName,
      kind: 'llama-server',
      model: model.trim() || 'default',
      model_path: modelPath.trim(),
      correction_thinking: correctionThinking,
      summary_thinking: summaryThinking,
      idle_timeout_min: parsedTimeout,
      extra_args: parseExtraArgs(extraArgsText),
      temperature: parsedTemp,
      top_p: parsedTopP,
      top_k: parsedTopK,
      min_p: parsedMinP,
      max_tokens: parsedMaxTokens,
      context_size: parsedContextSize,
    };
    await onSave(putLlama, isNew);
  };

  return (
    <aside
      aria-label={isNew ? '新增連線設定檔' : `編輯連線設定檔 ${initialProvider?.name ?? ''}`}
      className="bg-surface flex flex-col min-h-0"
    >
      <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-ui-sm font-semibold text-text-main">
            {isNew ? '新增設定檔' : '編輯設定檔：'}
          </span>
          {!isNew && initialProvider ? (
            <code className="font-mono text-ui-sm text-primary-accent truncate">
              {initialProvider.name}
            </code>
          ) : null}
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <Badge tone="neutral">{kind}</Badge>
          {initialProvider ? (
            <LocalityBadge locality={initialProvider.effective_locality} />
          ) : kind === 'llama-server' ? (
            <LocalityBadge locality="local" />
          ) : null}
        </div>
      </div>

      <form onSubmit={handleSubmit} noValidate className="flex-1 flex flex-col min-h-0">
        <div className="flex-1 overflow-y-auto p-4 flex flex-col gap-3.5">
          {validationError ? (
            <div
              role="alert"
              className="rounded-md border border-danger/50 bg-danger-soft px-3 py-2 text-ui-xs text-danger"
            >
              {validationError}
            </div>
          ) : null}

          {isNew ? (
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">
                設定檔名稱（限 [a-z0-9_-]，1–32 字元）
              </span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：lmstudio 或 qwen4"
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </label>
          ) : null}

          {kind === 'openai-compat' ? (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">Base URL</span>
                <input
                  type="url"
                  value={baseUrl}
                  onChange={(e) => {
                    setBaseUrl(e.target.value);
                    clearConnectionResults();
                  }}
                  placeholder="http://localhost:1234/v1"
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              <div className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-xs font-medium text-text-muted inline-flex items-center gap-1.5">
                    <KeyRound className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>API 金鑰</span>
                  </span>
                  {initialProvider?.api_key_set ? (
                    <span className="font-mono text-ui-xs text-text-main">
                      {initialProvider.api_key_masked ?? '已設定'}
                    </span>
                  ) : (
                    <span className="text-ui-xs text-text-muted">未設定</span>
                  )}
                </div>

                {apiKeyAction === 'clear' ? (
                  <div className="flex items-center justify-between gap-2 rounded bg-danger-soft/70 border border-danger/30 px-2.5 py-1.5 text-ui-xs">
                    <span className="text-danger font-medium">儲存時將刪除現有金鑰</span>
                    <button
                      type="button"
                      onClick={() => {
                        setApiKeyAction('unchanged');
                        clearConnectionResults();
                      }}
                      className="text-text-main underline hover:no-underline"
                    >
                      復原
                    </button>
                  </div>
                ) : (
                  <div className="flex items-center gap-2">
                    <input
                      type="password"
                      aria-label="新 API 金鑰"
                      value={apiKeyInput}
                      onChange={(e) => {
                        const nextVal = e.target.value;
                        setApiKeyInput(nextVal);
                        setApiKeyAction(nextVal.trim() ? 'update' : 'unchanged');
                        clearConnectionResults();
                      }}
                      placeholder={
                        initialProvider?.api_key_set
                          ? '留空表示保留原金鑰，輸入則更新'
                          : '輸入 API 金鑰（選填）'
                      }
                      className="flex-1 h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                    {initialProvider?.api_key_set ? (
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
                    ) : null}
                  </div>
                )}

                <label className="flex flex-col gap-1 pt-1 border-t border-border">
                  <span className="text-ui-xs text-text-muted">環境變數名稱（api_key_env，選填）</span>
                  <input
                    type="text"
                    value={apiKeyEnv}
                    onChange={(e) => {
                      setApiKeyEnv(e.target.value);
                      clearConnectionResults();
                    }}
                    placeholder="例如：OPENAI_API_KEY"
                    className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                  />
                </label>
              </div>

              <ModelPickerField
                label="模型名稱（model）"
                value={model}
                onChange={(nextModel) => {
                  setModel(nextModel);
                  setTestResult(null);
                }}
                placeholder="default"
                disabled={saving || testing}
                loadingModels={loadingModels}
                onLoadModels={() => void handleLoadModels()}
                models={loadedModels}
                modelsLatencyMs={modelsLatencyMs}
                modelsError={modelsError}
                hasLoadedModels={hasLoadedModels}
              />

              <div className="flex flex-col gap-1">
                <div className="flex items-center justify-between gap-2">
                  <label
                    htmlFor="provider-locality-override"
                    className="text-ui-xs font-medium text-text-muted"
                  >
                    連線位置覆寫（locality）
                  </label>
                  {initialProvider ? (
                    <span className="text-ui-xs text-text-muted">
                      生效判定：{initialProvider.effective_locality === 'local' ? '本機' : '雲端'}
                    </span>
                  ) : null}
                </div>
                <select
                  id="provider-locality-override"
                  value={locality}
                  onChange={(e) => setLocality(e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                >
                  <option value="">自動（依網址判定）</option>
                  <option value="local">本機（local）</option>
                  <option value="cloud">雲端（cloud）</option>
                </select>
              </div>

              <fieldset className="flex flex-col gap-2 text-ui-xs">
                <legend className="mb-2">本機總結能力（確認端點支援後再勾選）</legend>
                <label><input type="checkbox" checked={supportsJson} onChange={e => setSupportsJson(e.target.checked)} /> 支援 JSON Schema 分段複核</label>
                <label><input type="checkbox" checked={supportsSampling} onChange={e => setSupportsSampling(e.target.checked)} /> 支援 temperature、top_p、top_k、min_p</label>
              </fieldset>

              <div className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-2.5">
                <span className="text-ui-xs font-medium text-text-muted">
                  思考模式強度（reasoning_effort，選填）
                </span>
                <div className="grid grid-cols-2 gap-2.5">
                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs text-text-muted">融合校正思考強度</span>
                    <select
                      id="provider-correction-reasoning-effort"
                      value={correctionReasoningEffort}
                      onChange={(e) => {
                        setCorrectionReasoningEffort(e.target.value);
                        setTestResult(null);
                      }}
                      className="h-8 px-2 rounded-md bg-surface border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                    >
                      <option value="">依模型預設（不傳送）</option>
                      <option value="none">關閉思考（none，推薦推理模型）</option>
                      <option value="minimal">極低（minimal）</option>
                      <option value="low">低（low）</option>
                      <option value="medium">中（medium）</option>
                      <option value="high">高（high）</option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs text-text-muted">會議總結思考強度</span>
                    <select
                      id="provider-summary-reasoning-effort"
                      value={summaryReasoningEffort}
                      onChange={(e) => {
                        setSummaryReasoningEffort(e.target.value);
                        setTestResult(null);
                      }}
                      className="h-8 px-2 rounded-md bg-surface border border-border text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                    >
                      <option value="">依模型預設（不傳送）</option>
                      <option value="none">關閉思考（none）</option>
                      <option value="minimal">極低（minimal）</option>
                      <option value="low">低（low）</option>
                      <option value="medium">中（medium）</option>
                      <option value="high">高（high）</option>
                    </select>
                  </label>
                </div>
                <p className="text-ui-xs text-text-muted leading-relaxed">
                  部分雲端推理模型預設開啟深度思考，在融合校正容易超過 60 秒逾時；建議融合校正設為「關閉思考（none）」，不支援此欄位的端點請維持預設。
                </p>
              </div>
            </>
          ) : (
            <>
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  model_path（GGUF 模型路徑）
                </span>
                <input
                  type="text"
                  value={modelPath}
                  onChange={(e) => setModelPath(e.target.value)}
                  placeholder="/Users/name/models/qwen4.gguf"
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              <div className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-2.5">
                <label className="flex items-center justify-between cursor-pointer">
                  <span className="text-ui-sm text-text-main">融合校正思考模式</span>
                  <span className="inline-flex items-center gap-2">
                    <span className="text-ui-xs text-text-muted">
                      {correctionThinking ? '開' : '關'}
                    </span>
                    <input
                      type="checkbox"
                      aria-label="融合校正思考模式"
                      checked={correctionThinking}
                      onChange={(e) => setCorrectionThinking(e.target.checked)}
                      className="rounded border-border bg-surface text-primary focus:ring-primary w-4 h-4"
                    />
                  </span>
                </label>
                <label className="flex items-center justify-between cursor-pointer pt-2 border-t border-border">
                  <span className="text-ui-sm text-text-main">會議總結思考模式</span>
                  <span className="inline-flex items-center gap-2">
                    <span className="text-ui-xs text-text-muted">
                      {summaryThinking ? '開' : '關'}
                    </span>
                    <input
                      type="checkbox"
                      aria-label="會議總結思考模式"
                      checked={summaryThinking}
                      onChange={(e) => setSummaryThinking(e.target.checked)}
                      className="rounded border-border bg-surface text-primary focus:ring-primary w-4 h-4"
                    />
                  </span>
                </label>
              </div>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">閒置逾時（分鐘）</span>
                <input
                  type="number"
                  min={1}
                  step={1}
                  value={idleTimeoutMin}
                  onChange={(e) => setIdleTimeoutMin(e.target.value)}
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              <div className="rounded-md bg-canvas border border-border p-3 flex flex-col gap-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-ui-xs font-semibold text-text-main">
                    推論取樣與上下文
                  </span>
                  <span className="text-ui-xs text-text-muted">
                    取樣參數免重啟立即生效
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      temperature（預設 1.0）
                    </span>
                    <input
                      type="number"
                      min={0}
                      step="any"
                      value={temperature}
                      onChange={(e) => setTemperature(e.target.value)}
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      top_p（預設 0.95）
                    </span>
                    <input
                      type="number"
                      min={0.0001}
                      max={1}
                      step="any"
                      value={topP}
                      onChange={(e) => setTopP(e.target.value)}
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      top_k（預設 20，0 停用）
                    </span>
                    <input
                      type="number"
                      min={0}
                      step={1}
                      value={topK}
                      onChange={(e) => setTopK(e.target.value)}
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      min_p（預設 0.0，0 停用）
                    </span>
                    <input
                      type="number"
                      min={0}
                      max={1}
                      step="any"
                      value={minP}
                      onChange={(e) => setMinP(e.target.value)}
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      max_tokens（留空不限制）
                    </span>
                    <input
                      type="number"
                      min={1}
                      step={1}
                      value={maxTokens}
                      onChange={(e) => setMaxTokens(e.target.value)}
                      placeholder="不限制"
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>

                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      context_size（預設 128000）
                    </span>
                    <input
                      type="number"
                      min={0}
                      step={1}
                      value={contextSize}
                      onChange={(e) => setContextSize(e.target.value)}
                      className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-sm text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
                    />
                  </label>
                </div>

                <p className="text-ui-xs text-text-muted leading-relaxed">
                  max_tokens 留空表示不限制，可避免會議總結開啟思考模式時輸出被提前截斷；context_size=0 代表依模型預設（修改 context_size 須重啟 llama-server）。
                </p>
              </div>

              <label className="flex flex-col gap-1">
                <span className="text-ui-xs font-medium text-text-muted">
                  extra_args（每行或以逗號分隔一個參數）
                </span>
                <textarea
                  rows={3}
                  value={extraArgsText}
                  onChange={(e) => setExtraArgsText(e.target.value)}
                  placeholder={'--ctx-size\n32768\n--flash-attn'}
                  className="p-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              {!isNew ? (
                <LlamaServerStatusBox
                  status={liveStatus}
                  compact
                  restartRequired={restartRequired}
                  restarting={restarting}
                  onRestart={
                    initialProvider && onRestart ? () => void onRestart(initialProvider.name) : undefined
                  }
                />
              ) : null}
            </>
          )}

          {/* 測試模型區 */}
          <ModelTestSection
            testing={testing}
            disabled={saving || loadingModels}
            onTest={() => void handleTestModel()}
            result={testResult}
          />
        </div>

        <div className="px-4 py-3 border-t border-border bg-surface-elevated/40 flex items-center justify-between gap-2">
          <div>
            {!isNew && initialProvider && onDelete ? (
              <Button
                variant="danger"
                size="sm"
                onClick={() => setConfirmDeleteOpen(true)}
                disabled={saving}
              >
                <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>刪除</span>
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" onClick={onCancel} disabled={saving}>
              取消
            </Button>
            <Button type="submit" variant="primary" disabled={saving}>
              {saving ? '儲存中…' : '儲存設定'}
            </Button>
          </div>
        </div>
      </form>

      {!isNew && initialProvider && onDelete ? (
        <ConfirmDialog
          open={confirmDeleteOpen}
          title="刪除連線設定檔"
          description={`確定要刪除設定檔「${initialProvider.name}」嗎？\n若已有儲存的 API 金鑰，也會一併移除。`}
          confirmLabel="確認刪除"
          danger
          busy={saving}
          onCancel={() => setConfirmDeleteOpen(false)}
          onConfirm={() => {
            setConfirmDeleteOpen(false);
            void onDelete(initialProvider.name);
          }}
        />
      ) : null}
    </aside>
  );
}
