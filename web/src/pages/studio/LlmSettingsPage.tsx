import { SummaryOptions, modelSpec, optionsFor, type Options } from '../../components/settings/SummaryOptions';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Cloud, Lock, Plus, Save, Server } from 'lucide-react';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { ConfigConflictAlert } from '../../components/settings/ConfigConflictAlert';
import { LlmSpecSelect } from '../../components/settings/LlmSpecSelect';
import { LocalityBadge } from '../../components/settings/LocalityBadge';
import {
  ProviderEditorDrawer,
  type ProviderEditorTarget,
} from '../../components/settings/ProviderEditorDrawer';
import {
  LLAMA_STATE_META,
  extractProfileNameFromSpec,
} from '../../components/settings/llmHelpers';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useToast } from '../../context/ToastContext';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

function toPutProvider(p: Schemas['ProviderOut']): Schemas['PutProviderIn'] {
  if (p.kind === 'llama-server') {
    return {
      name: p.name,
      kind: 'llama-server',
      model: p.model || 'default',
      model_path: p.model_path ?? '',
      correction_thinking: p.correction_thinking ?? false,
      summary_thinking: p.summary_thinking ?? true,
      idle_timeout_min: p.idle_timeout_min ?? 10,
      extra_args: p.extra_args ?? [],
      temperature: p.temperature ?? 1.0,
      top_p: p.top_p ?? 0.95,
      top_k: p.top_k ?? 20,
      min_p: p.min_p ?? 0.0,
      max_tokens: p.max_tokens ?? null,
      context_size: p.context_size ?? 128000,
    };
  }
  // 重要：只能回寫 locality（覆寫值），絕不可把 effective_locality 回寫成 locality
  return {
    name: p.name,
    kind: 'openai-compat',
    base_url: p.base_url ?? '',
    model: p.model || 'default',
    api_key_env: p.api_key_env ?? null,
    locality: p.locality ?? null,
    correction_reasoning_effort: p.correction_reasoning_effort ?? null,
    supports_sampling: p.supports_sampling,
    supports_summary_json: p.supports_summary_json,
    summary_reasoning_effort: p.summary_reasoning_effort ?? null,
  };
}

export function LlmSettingsPage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const settingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const [hasLoadingLlama, setHasLoadingLlama] = useState(false);
  const pollInterval = useSmartPollInterval(hasLoadingLlama);

  const statusQuery = useQuery({
    queryKey: ['system', 'status'],
    queryFn: () => apiRequest<Schemas['SystemStatusResponse']>('/api/v1/system/status'),
    refetchInterval: pollInterval,
  });

  useEffect(() => {
    const loading = (statusQuery.data?.llm ?? []).some(
      (item) => item.kind === 'llama-server' && item.state === 'loading',
    );
    setHasLoadingLlama(loading);
  }, [statusQuery.data]);

  const [draftPrivacy, setDraftPrivacy] = useState<string>('allow-cloud');
  const [draftLlm, setDraftLlm] = useState<string>('');
  const [draftCorrectionLlm, setDraftCorrectionLlm] = useState<string>('');
  const [options, setOptions] = useState<Options>({});
  const [draftSummaryLlm, setDraftSummaryLlm] = useState<string>('');
  const [defaultsDirty, setDefaultsDirty] = useState(false);

  const [editorTarget, setEditorTarget] = useState<ProviderEditorTarget | null>(null);
  const hasAutoOpenedRef = useRef(false);
  const [presetMenuOpen, setPresetMenuOpen] = useState(false);
  const [conflictDetail, setConflictDetail] = useState<string | null>(null);
  const [pendingRestarts, setPendingRestarts] = useState<
    Map<string, { oldModelPath: string | null }>
  >(() => new Map());
  const restartRequiredNames = useMemo(
    () => new Set(pendingRestarts.keys()),
    [pendingRestarts],
  );
  const [restartingName, setRestartingName] = useState<string | null>(null);

  useEffect(() => {
    const data = settingsQuery.data;
    if (!data) return;
    setDraftPrivacy(data.privacy ?? 'allow-cloud');
    setDraftLlm(data.llm ?? '');
    setDraftCorrectionLlm(data.correction_llm ?? '');
    setDraftSummaryLlm(modelSpec(data.summary_llm));
    setOptions(optionsFor(data));
    setDefaultsDirty(false);
    if (!hasAutoOpenedRef.current && (data.providers ?? []).length > 0) {
      hasAutoOpenedRef.current = true;
      setEditorTarget({ mode: 'edit', provider: data.providers![0] });
    }
  }, [settingsQuery.data]);

  const providers = settingsQuery.data?.providers ?? [];
  const presets = settingsQuery.data?.presets ?? [];
  const isLocalOnly = draftPrivacy === 'local-only';

  // 將系統狀態中的 llama-server 依 profile:<name>（或 model_path）對應到設定檔
  const llamaStatusByName = useMemo(() => {
    const map = new Map<string, Schemas['LlmProviderStatus']>();
    const llmStatuses = statusQuery.data?.llm ?? [];
    for (const item of llmStatuses) {
      const profName = extractProfileNameFromSpec(item.spec);
      if (profName) {
        map.set(profName, item);
      }
    }
    for (const p of providers) {
      if (p.kind === 'llama-server' && !map.has(p.name) && p.model_path) {
        const matched = llmStatuses.find(
          (item) => item.kind === 'llama-server' && item.model_path === p.model_path,
        );
        if (matched) {
          map.set(p.name, matched);
        }
      }
    }
    return map;
  }, [providers, statusQuery.data]);

  // 若模型已變成 stopped，自動清除待重啟提示（更換 model_path 時須保留至實際點擊重啟停止舊模型為止）
  useEffect(() => {
    setPendingRestarts((prev) => {
      if (prev.size === 0) return prev;
      let changed = false;
      const next = new Map(prev);
      for (const [name, entry] of prev.entries()) {
        if (entry.oldModelPath !== null) {
          continue;
        }
        const live = llamaStatusByName.get(name);
        if (!live || live.state === 'stopped') {
          next.delete(name);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [llamaStatusByName]);

  const saveMutation = useMutation({
    mutationFn: (payload: Schemas['PutSettingsLlmRequest']) =>
      apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm', {
        method: 'PUT',
        body: payload,
        silentStatuses: [409],
      }),
    onSuccess: (updated) => {
      setConflictDetail(null);
      queryClient.setQueryData(['settings', 'llm'], updated);
      void queryClient.invalidateQueries({ queryKey: ['system', 'status'] });
      setDefaultsDirty(false);
      pushToast({ variant: 'success', title: 'LLM 設定已儲存' });
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        setConflictDetail(err.detail);
      }
    },
  });

  const buildBasePayload = (nextProviders: Schemas['PutProviderIn'][]): Schemas['PutSettingsLlmRequest'] => ({
    privacy: draftPrivacy,
    llm: draftLlm || null,
    correction_llm: draftCorrectionLlm || null,
    summary_options: options,
    summary_llm: draftSummaryLlm || null,
    providers: nextProviders,
  });

  const handleSaveGlobal = () => {
    const nextProviders = providers.map(toPutProvider);
    saveMutation.mutate(buildBasePayload(nextProviders));
  };

  const handleSaveProvider = async (putProvider: Schemas['PutProviderIn'], isNew: boolean) => {
    const prevProvider = !isNew
      ? providers.find((p) => p.name === putProvider.name)
      : undefined;
    const startupChanged =
      !isNew &&
      prevProvider?.kind === 'llama-server' &&
      putProvider.kind === 'llama-server' &&
      ((prevProvider.model_path ?? '') !== (putProvider.model_path ?? '') ||
        (prevProvider.context_size ?? 128000) !== (putProvider.context_size ?? 128000) ||
        JSON.stringify(prevProvider.extra_args ?? []) !==
          JSON.stringify(putProvider.extra_args ?? []));

    const baseProviders = providers.map(toPutProvider);
    const nextProviders = isNew
      ? [...baseProviders, putProvider]
      : baseProviders.map((p) => (p.name === putProvider.name ? putProvider : p));

    try {
      const updated = await saveMutation.mutateAsync(buildBasePayload(nextProviders));
      if (startupChanged) {
        const live = llamaStatusByName.get(putProvider.name);
        const modelPathChanged =
          (prevProvider.model_path ?? '') !== (putProvider.model_path ?? '');
        const oldModelPath = modelPathChanged ? (prevProvider.model_path ?? null) : null;
        if (live && live.state !== 'stopped') {
          setPendingRestarts((prev) => {
            const next = new Map(prev);
            const existing = prev.get(putProvider.name);
            next.set(putProvider.name, {
              oldModelPath: existing?.oldModelPath ?? oldModelPath,
            });
            return next;
          });
        }
      }
      const saved = (updated.providers ?? []).find((p) => p.name === putProvider.name);
      if (saved) {
        setEditorTarget({ mode: 'edit', provider: saved });
      } else {
        setEditorTarget(null);
      }
    } catch {
      // HTTP 409 與其他錯誤已由 onError / 全域 error handler 處理
    }
  };

  const handleRestartLlama = async (name: string) => {
    setRestartingName(name);
    try {
      const encoded = encodeURIComponent(name);
      const oldModelPath = pendingRestarts.get(name)?.oldModelPath ?? null;
      const stopUrl = oldModelPath
        ? `/api/v1/system/llm/${encoded}/stop?model_path=${encodeURIComponent(oldModelPath)}`
        : `/api/v1/system/llm/${encoded}/stop`;
      await apiRequest<Schemas['LlmActionResponse']>(stopUrl, {
        method: 'POST',
      });
      await apiRequest<Schemas['LlmActionResponse']>(`/api/v1/system/llm/${encoded}/warmup`, {
        method: 'POST',
      });
      setPendingRestarts((prev) => {
        if (!prev.has(name)) return prev;
        const next = new Map(prev);
        next.delete(name);
        return next;
      });
      pushToast({ variant: 'success', title: `已送出重啟請求：${name}` });
      await queryClient.invalidateQueries({ queryKey: ['system', 'status'] });
    } finally {
      setRestartingName(null);
    }
  };

  const handleDeleteProvider = async (name: string) => {
    const nextProviders = providers.filter((p) => p.name !== name).map(toPutProvider);
    const refSpec = `profile:${name}`;
    const payload: Schemas['PutSettingsLlmRequest'] = {
      privacy: draftPrivacy,
      llm: draftLlm === refSpec ? null : draftLlm || null,
      correction_llm: draftCorrectionLlm === refSpec ? null : draftCorrectionLlm || null,
      summary_options: options,
      summary_llm: extractProfileNameFromSpec(draftSummaryLlm) === name ? null : draftSummaryLlm || null,
      providers: nextProviders,
    };
    try {
      await saveMutation.mutateAsync(payload);
      setEditorTarget(null);
    } catch {
      // HTTP 409 與其他錯誤已由 onError / 全域 error handler 處理
    }
  };

  const handleReload = () => {
    setConflictDetail(null);
    setEditorTarget(null);
    void settingsQuery.refetch();
    void statusQuery.refetch();
  };

  if (settingsQuery.isPending) {
    return (
      <div className="p-6">
        <Spinner label="載入 LLM 設定中…" />
      </div>
    );
  }

  if (settingsQuery.isError) {
    return (
      <div className="p-6 flex flex-col gap-4">
        <h1 className="text-page-title text-text-main">LLM 設定</h1>
        <EmptyState
          title="無法載入 LLM 設定"
          description={settingsQuery.error instanceof Error ? settingsQuery.error.message : '發生未知錯誤'}
          action={
            <Button variant="secondary" onClick={() => void settingsQuery.refetch()}>
              重新嘗試
            </Button>
          }
        />
      </div>
    );
  }

  const activeEditName = editorTarget?.mode === 'edit' ? editorTarget.provider.name : null;

  return (
    <div className="min-h-full flex flex-col">
      {/* 頁首與隱私模式切換 */}
      <header className="min-h-12 shrink-0 bg-surface border-b border-border px-5 py-2 flex items-center justify-between gap-4 flex-wrap">
        <h1 className="text-page-title text-text-main">LLM 設定</h1>

        <div className="flex items-center gap-3 flex-wrap">
          <span className="text-ui-xs text-text-muted">隱私模式：</span>
          <div
            className="inline-flex rounded-md bg-canvas p-0.5 border border-border text-ui-xs"
            role="group"
            aria-label="隱私模式切換"
          >
            <button
              type="button"
              aria-pressed={isLocalOnly}
              onClick={() => {
                setDraftPrivacy('local-only');
                setDefaultsDirty(true);
              }}
              className={`px-2.5 py-1 rounded font-medium inline-flex items-center gap-1 transition-colors ${
                isLocalOnly
                  ? 'bg-success-soft text-success'
                  : 'text-text-muted hover:text-text-main'
              }`}
            >
              <Lock className="w-3.5 h-3.5" aria-hidden="true" />
              <span>僅限本機</span>
            </button>
            <button
              type="button"
              aria-pressed={!isLocalOnly}
              onClick={() => {
                setDraftPrivacy('allow-cloud');
                setDefaultsDirty(true);
              }}
              className={`px-2.5 py-1 rounded font-medium inline-flex items-center gap-1 transition-colors ${
                !isLocalOnly
                  ? 'bg-cloud-soft text-cloud'
                  : 'text-text-muted hover:text-text-main'
              }`}
            >
              <Cloud className="w-3.5 h-3.5" aria-hidden="true" />
              <span>允許雲端</span>
            </button>
          </div>
          {draftPrivacy !== (settingsQuery.data?.privacy ?? 'allow-cloud') ? (
            <span role="status" className="text-ui-xs text-amber-text">
              隱私模式尚未儲存，請按下方「儲存預設設定」
            </span>
          ) : null}
        </div>
      </header>

      {conflictDetail ? (
        <div className="px-5 pt-4">
          <ConfigConflictAlert
            detail={conflictDetail}
            onReload={handleReload}
            reloading={settingsQuery.isFetching}
          />
        </div>
      ) : null}

      {/* 主內容：左側設定檔清單＋預設指派；右側編輯抽屜 */}
      <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-[1fr_420px] xl:divide-x divide-border">
        <div className="p-5 flex flex-col gap-5 overflow-y-auto">
          {/* 連線設定檔清單 */}
          <section
            className="rounded-md bg-surface border border-border overflow-visible"
            aria-label="連線設定檔清單"
          >
            <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-3 flex-wrap">
              <div className="flex items-center gap-2">
                <h2 className="text-ui-md font-semibold text-text-main">連線設定檔</h2>
                <span className="text-ui-xs text-text-muted tabular-nums">
                  {providers.length} 組設定檔
                </span>
              </div>

              <div className="flex items-center gap-2 relative">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    setPresetMenuOpen(false);
                    setEditorTarget({ mode: 'create-llama' });
                  }}
                >
                  <Server className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>新增 llama-server</span>
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  aria-expanded={presetMenuOpen}
                  onClick={() => setPresetMenuOpen((prev) => !prev)}
                >
                  <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>從範本新增</span>
                </Button>

                {presetMenuOpen ? (
                  <div
                    role="menu"
                    aria-label="選擇連線範本"
                    className="absolute right-0 top-9 z-20 w-72 rounded-md border border-border bg-surface-elevated shadow-xl py-1"
                  >
                    {presets.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setPresetMenuOpen(false);
                          setEditorTarget({ mode: 'create-openai', preset });
                        }}
                        className="w-full text-left px-3 py-2 hover:bg-surface-hover flex flex-col gap-0.5"
                      >
                        <span className="text-ui-sm font-medium text-text-main">
                          {preset.label}
                        </span>
                        <span className="font-mono text-ui-xs text-text-muted">
                          {preset.base_url}
                        </span>
                      </button>
                    ))}
                    <div className="my-1 border-t border-border" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setPresetMenuOpen(false);
                        setEditorTarget({ mode: 'create-openai' });
                      }}
                      className="w-full text-left px-3 py-2 hover:bg-surface-hover text-ui-sm text-text-main"
                    >
                      自訂 OpenAI 相容端點…
                    </button>
                  </div>
                ) : null}
              </div>
            </div>

            {providers.length === 0 ? (
              <div className="p-6">
                <EmptyState
                  title="尚未建立任何 LLM 設定檔"
                  description="可從右上角「從範本新增」快速加入本機或雲端 OpenAI 相容端點，或「新增 llama-server」。"
                />
              </div>
            ) : (
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                    <th className="py-2 px-4 font-medium">名稱</th>
                    <th className="py-2 px-4 font-medium">類型</th>
                    <th className="py-2 px-4 font-medium">位置</th>
                    <th className="py-2 px-4 font-medium">狀態</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border text-ui-sm">
                  {providers.map((p) => {
                    const isSelected = activeEditName === p.name;
                    const isCloud = p.effective_locality !== 'local';
                    const isLocked = isLocalOnly && isCloud;
                    const live = p.kind === 'llama-server' ? llamaStatusByName.get(p.name) : null;
                    const llamaMeta = live?.state
                      ? LLAMA_STATE_META[live.state] ?? { label: live.state, tone: 'neutral' as const }
                      : null;

                    return (
                      <tr
                        key={p.name}
                        className={
                          isSelected
                            ? 'bg-primary-soft border-l-2 border-l-primary-accent'
                            : isLocked
                              ? 'bg-canvas/70 hover:bg-surface-hover/60'
                              : 'hover:bg-surface-hover'
                        }
                      >
                        <td className="py-2.5 px-4">
                          <button
                            type="button"
                            onClick={() => setEditorTarget({ mode: 'edit', provider: p })}
                            className={`font-mono font-semibold text-left hover:underline ${
                              isSelected
                                ? 'text-primary-accent'
                                : isLocked
                                  ? 'text-text-muted'
                                  : 'text-text-main'
                            }`}
                          >
                            {p.name}
                          </button>
                        </td>
                        <td className="py-2.5 px-4 font-mono text-ui-xs text-text-muted">
                          {p.kind === 'llama-server' ? 'llama-server（常駐）' : 'OpenAI 相容'}
                        </td>
                        <td className="py-2.5 px-4">
                          <LocalityBadge locality={p.effective_locality} locked={isLocked} />
                        </td>
                        <td className="py-2.5 px-4">
                          {p.kind === 'llama-server' ? (
                            <div className="flex items-center gap-2">
                              {llamaMeta ? (
                                <Badge tone={llamaMeta.tone} dot pulse={llamaMeta.pulse}>
                                  {llamaMeta.label}
                                </Badge>
                              ) : (
                                <Badge tone="neutral">未啟動</Badge>
                              )}
                              {live?.port ? (
                                <span className="font-mono text-ui-xs text-text-muted tabular-nums">
                                  :{live.port}
                                </span>
                              ) : null}
                            </div>
                          ) : (
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="font-mono text-ui-xs text-text-muted truncate max-w-[200px]">
                                {p.model}
                              </span>
                              {p.api_key_set ? (
                                <span className="font-mono text-ui-xs text-text-muted">
                                  · {p.api_key_masked ?? '已設金鑰'}
                                </span>
                              ) : null}
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>

          {/* 預設 LLM 指派 */}
          <section
            className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
            aria-label="預設 LLM 指派"
          >
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <h2 className="text-ui-md font-semibold text-text-main">預設 LLM 指派</h2>
              <div className="flex items-center gap-3 shrink-0">
                <span className="text-ui-xs text-text-muted">
                  {isLocalOnly ? '僅限本機模式啟用中，雲端選項不可選' : '未指定時交由工作流程預設決定'}
                </span>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={handleSaveGlobal}
                  disabled={saveMutation.isPending || !defaultsDirty}
                >
                  <Save className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>{saveMutation.isPending ? '儲存中…' : '儲存預設設定'}</span>
                </Button>
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <LlmSpecSelect
                label="預設通用 LLM（llm）"
                value={draftLlm}
                onChange={(val) => {
                  setDraftLlm(val);
                  setDefaultsDirty(true);
                }}
                providers={providers}
                privacy={draftPrivacy}
              />
              <LlmSpecSelect
                label="預設校正 LLM（correction_llm）"
                value={draftCorrectionLlm}
                onChange={(val) => {
                  setDraftCorrectionLlm(val);
                  setDefaultsDirty(true);
                }}
                providers={providers}
                privacy={draftPrivacy}
              />
              <LlmSpecSelect
                label="預設總結 LLM（summary_llm）"
                value={draftSummaryLlm}
                onChange={(val) => {
                  setDraftSummaryLlm(val);
                  setDefaultsDirty(true);
                }}
                providers={providers}
                privacy={draftPrivacy}
              />
              <SummaryOptions model={draftSummaryLlm || draftLlm} providers={providers} value={options}
                onChange={next => { setOptions(next); setDefaultsDirty(true); }} />
            </div>
          </section>
        </div>

        {/* 右側編輯抽屜 */}
        {editorTarget ? (
          <ProviderEditorDrawer
            key={
              editorTarget.mode === 'edit'
                ? `edit:${editorTarget.provider.name}:${editorTarget.provider.base_url ?? ''}:${editorTarget.provider.model}:${editorTarget.provider.locality ?? ''}:${editorTarget.provider.api_key_masked ?? ''}:${editorTarget.provider.model_path ?? ''}:${editorTarget.provider.temperature ?? ''}:${editorTarget.provider.top_p ?? ''}:${editorTarget.provider.top_k ?? ''}:${editorTarget.provider.min_p ?? ''}:${editorTarget.provider.max_tokens ?? ''}:${editorTarget.provider.context_size ?? ''}:${(editorTarget.provider.extra_args ?? []).join(',')}`
                : editorTarget.mode === 'create-openai'
                  ? `create-openai:${editorTarget.preset?.id ?? 'custom'}`
                  : 'create-llama'
            }
            target={editorTarget}
            existingNames={providers.map((p) => p.name)}
            liveStatus={
              editorTarget.mode === 'edit' && editorTarget.provider.kind === 'llama-server'
                ? llamaStatusByName.get(editorTarget.provider.name) ?? null
                : null
            }
            saving={saveMutation.isPending}
            restartRequired={
              editorTarget.mode === 'edit' && editorTarget.provider.kind === 'llama-server'
                ? restartRequiredNames.has(editorTarget.provider.name)
                : false
            }
            restarting={
              editorTarget.mode === 'edit' && restartingName === editorTarget.provider.name
            }
            onRestart={handleRestartLlama}
            onSave={handleSaveProvider}
            onDelete={handleDeleteProvider}
            onCancel={() => setEditorTarget(null)}
          />
        ) : (
          <aside
            aria-label="設定檔詳情面板"
            className="bg-surface p-6 flex items-center justify-center border-t xl:border-t-0 border-border"
          >
            <EmptyState
              title="選擇或新增連線設定檔"
              description="點擊左側清單中的任一設定檔名稱即可編輯，或使用「從範本新增」、「新增 llama-server」建立設定。"
            />
          </aside>
        )}
      </div>

    </div>
  );
}
