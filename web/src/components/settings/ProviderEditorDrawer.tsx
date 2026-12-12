import { useState } from 'react';
import { CheckCircle2, KeyRound, Play, Trash2, XCircle } from 'lucide-react';
import { apiRequest, type Schemas } from '../../api/client';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { LlamaServerStatusBox } from './LlamaServerStatusBox';
import { LocalityBadge } from './LocalityBadge';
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
  onSave: (provider: Schemas['PutProviderIn'], isNew: boolean) => Promise<void> | void;
  onDelete?: (name: string) => Promise<void> | void;
  onCancel: () => void;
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

  // 測試連線狀態
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<Schemas['TestConnectionResponse'] | null>(null);
  const [testedModels, setTestedModels] = useState<string[]>([]);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);

  const handleTestConnection = async () => {
    setValidationError(null);
    if (kind === 'llama-server' && isNew) {
      setTestResult({
        ok: false,
        models: [],
        latency_ms: 0,
        locality: 'local',
        error: 'llama-server 設定檔請先儲存後再測試連線',
      });
      return;
    }

    const useSavedProfile =
      !isNew &&
      initialProvider !== null &&
      (kind === 'llama-server' ||
        (baseUrl.trim() === (initialProvider.base_url ?? '') && apiKeyAction === 'unchanged'));

    if (!useSavedProfile && kind === 'openai-compat' && !baseUrl.trim()) {
      setValidationError('請先輸入 Base URL 再測試連線');
      return;
    }

    setTesting(true);
    try {
      const payload: Schemas['TestConnectionRequest'] = useSavedProfile
        ? { name: initialProvider.name }
        : {
            base_url: baseUrl.trim(),
            model: model.trim() || null,
            api_key: apiKeyAction === 'update' && apiKeyInput.trim() ? apiKeyInput.trim() : null,
          };

      const res = await apiRequest<Schemas['TestConnectionResponse']>('/api/v1/settings/llm/test', {
        method: 'POST',
        body: payload,
      });
      setTestResult(res);
      if (res.ok && res.models && res.models.length > 0) {
        setTestedModels(res.models);
      }
    } catch (err) {
      setTestResult({
        ok: false,
        models: [],
        latency_ms: 0,
        locality: 'local',
        error: err instanceof Error ? err.message : '測試連線失敗',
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
    const parsedTimeout = Number(idleTimeoutMin);
    if (!Number.isInteger(parsedTimeout) || parsedTimeout <= 0) {
      setValidationError('閒置逾時須為大於 0 的整數分鐘');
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

      <form onSubmit={handleSubmit} className="flex-1 flex flex-col min-h-0">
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
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="http://localhost:1234/v1"
                  className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>

              <div className="flex flex-col gap-1.5">
                <label className="flex flex-col gap-1">
                  <span className="text-ui-xs font-medium text-text-muted">模型名稱（model）</span>
                  <input
                    type="text"
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    placeholder="default"
                    className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                  />
                </label>

                {testedModels.length > 0 ? (
                  <label className="flex flex-col gap-1">
                    <span className="text-ui-xs font-medium text-text-muted">
                      從測試回傳的模型快速選用
                    </span>
                    <select
                      aria-label="從測試結果選擇模型"
                      value={testedModels.includes(model) ? model : ''}
                      onChange={(e) => {
                        if (e.target.value) setModel(e.target.value);
                      }}
                      className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                    >
                      <option value="">（選擇偵測到的模型）</option>
                      {testedModels.map((m) => (
                        <option key={m} value={m}>
                          {m}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}
              </div>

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
                      onClick={() => setApiKeyAction('unchanged')}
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
                    onChange={(e) => setApiKeyEnv(e.target.value)}
                    placeholder="例如：OPENAI_API_KEY"
                    className="h-8 px-2.5 rounded-md bg-surface border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                  />
                </label>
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

              {!isNew ? <LlamaServerStatusBox status={liveStatus} compact /> : null}
            </>
          )}

          {/* 測試連線區 */}
          <div className="pt-1 flex flex-col gap-2">
            <div className="flex items-center justify-between gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={handleTestConnection}
                disabled={testing || saving}
              >
                <Play className="w-3.5 h-3.5" aria-hidden="true" />
                <span>{testing ? '測試中…' : '測試連線'}</span>
              </Button>
              {testResult ? (
                <div className="flex items-center gap-2 text-ui-xs tabular-nums">
                  <span className="font-mono text-text-muted">
                    {Math.round(testResult.latency_ms)} ms
                  </span>
                  <LocalityBadge locality={testResult.locality} />
                </div>
              ) : null}
            </div>

            {testResult ? (
              <div
                role="status"
                className={`rounded-md border px-3 py-2 text-ui-xs flex items-start gap-2 ${
                  testResult.ok
                    ? 'border-success/40 bg-success-soft/50 text-success'
                    : 'border-danger/40 bg-danger-soft/50 text-danger'
                }`}
              >
                {testResult.ok ? (
                  <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                ) : (
                  <XCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                )}
                <div className="min-w-0 flex-1">
                  {testResult.ok ? (
                    <span>
                      連線成功
                      {testResult.models && testResult.models.length > 0
                        ? `（偵測到 ${testResult.models.length} 個模型）`
                        : ''}
                    </span>
                  ) : (
                    <span className="break-words">{testResult.error || '連線測試失敗'}</span>
                  )}
                </div>
              </div>
            ) : null}
          </div>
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
