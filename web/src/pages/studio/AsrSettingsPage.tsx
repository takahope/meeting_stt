import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AudioWaveform, Cloud, Cpu, KeyRound, Lock, Plus, ShieldCheck } from 'lucide-react';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import {
  AsrProviderEditor,
  type AsrEditorTarget,
} from '../../components/settings/AsrProviderEditor';
import { ConfigConflictAlert } from '../../components/settings/ConfigConflictAlert';
import { LocalityBadge } from '../../components/settings/LocalityBadge';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useToast } from '../../context/ToastContext';

const SELF_HOSTED_PRESET: Schemas['AsrPresetOut'] = {
  id: 'self-hosted-whisper',
  label: '自建內網 Whisper',
  kind: 'openai-audio-compat',
  model: 'whisper-1',
  auth_mode: 'ai-studio',
  base_url: 'http://192.168.1.20:8000/v1',
  project: null,
  location: null,
  supports_word_timestamps: true,
  whole_audio: true,
};

function toPutProvider(provider: Schemas['AsrProviderOut']): Schemas['PutAsrProviderIn'] {
  return {
    name: provider.name,
    kind: provider.kind,
    model: provider.model,
    auth_mode: provider.auth_mode,
    project: provider.project ?? null,
    location: provider.location ?? null,
    mode: provider.mode,
    base_url: provider.base_url ?? null,
    api_key_env: provider.api_key_env ?? null,
    locality: provider.locality ?? null,
    supports_word_timestamps: provider.supports_word_timestamps,
    whole_audio: provider.whole_audio,
    max_upload_mb: provider.max_upload_mb,
    timeout_sec: provider.timeout_sec,
  };
}

export function AsrSettingsPage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const settingsQuery = useQuery({
    queryKey: ['settings', 'asr'],
    queryFn: () => apiRequest<Schemas['SettingsAsrResponse']>('/api/v1/settings/asr'),
  });
  const [editorTarget, setEditorTarget] = useState<AsrEditorTarget | null>(null);
  const [conflictDetail, setConflictDetail] = useState<string | null>(null);
  const [savedRevision, setSavedRevision] = useState(0);

  const providers = settingsQuery.data?.providers ?? [];
  const builtins = settingsQuery.data?.builtins ?? [];
  const presets = useMemo(
    () => [...(settingsQuery.data?.presets ?? []), SELF_HOSTED_PRESET],
    [settingsQuery.data?.presets],
  );
  const isLocalOnly = settingsQuery.data?.privacy === 'local-only';

  useEffect(() => {
    if (editorTarget === null && providers.length > 0) {
      setEditorTarget({ mode: 'edit', provider: providers[0] });
    }
  }, [editorTarget, providers]);

  const saveMutation = useMutation({
    mutationFn: (nextProviders: Schemas['PutAsrProviderIn'][]) =>
      apiRequest<Schemas['SettingsAsrResponse']>('/api/v1/settings/asr', {
        method: 'PUT',
        body: { providers: nextProviders },
        silentStatuses: [409],
      }),
    onSuccess: (updated) => {
      setConflictDetail(null);
      queryClient.setQueryData(['settings', 'asr'], updated);
      pushToast({ variant: 'success', title: 'ASR 設定已安全儲存' });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) setConflictDetail(error.detail);
    },
  });

  const handleSave = async (provider: Schemas['PutAsrProviderIn'], isNew: boolean) => {
    const base = providers.map(toPutProvider);
    const next = isNew
      ? [...base, provider]
      : base.map((item) => (item.name === provider.name ? provider : item));
    try {
      const updated = await saveMutation.mutateAsync(next);
      const saved = updated.providers?.find((item) => item.name === provider.name);
      setEditorTarget(saved ? { mode: 'edit', provider: saved } : null);
      setSavedRevision((revision) => revision + 1);
    } catch {
      // 409 於頁面顯示衝突；其他錯誤由全域 toast 處理。
    }
  };

  const handleDelete = async (name: string) => {
    const next = providers.filter((item) => item.name !== name).map(toPutProvider);
    try {
      await saveMutation.mutateAsync(next);
      setEditorTarget(null);
    } catch {
      // 保留編輯器與現有清單，由衝突訊息指引使用者先解除引用。
    }
  };

  if (settingsQuery.isPending) {
    return <div className="p-6"><Spinner label="載入 ASR 設定中…" /></div>;
  }

  if (settingsQuery.isError) {
    return (
      <div className="p-6 flex flex-col gap-4">
        <h1 className="text-page-title text-text-main">ASR 引擎設定</h1>
        <EmptyState
          title="無法載入 ASR 設定"
          description={settingsQuery.error instanceof Error ? settingsQuery.error.message : '發生未知錯誤'}
          action={<Button variant="secondary" onClick={() => void settingsQuery.refetch()}>重新嘗試</Button>}
        />
      </div>
    );
  }

  const activeName = editorTarget?.mode === 'edit' ? editorTarget.provider.name : null;

  return (
    <div className="min-h-full flex flex-col">
      <header className="shrink-0 bg-surface border-b border-border px-5 py-3 flex items-center justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-page-title text-text-main">ASR 引擎設定</h1>
          <p className="text-ui-xs text-text-muted mt-0.5">本機引擎與 Gemini／OpenAI 相容轉錄設定</p>
        </div>
        <div className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-ui-xs ${isLocalOnly ? 'border-success/40 bg-success-soft text-success' : 'border-cloud/40 bg-cloud-soft text-cloud'}`}>
          {isLocalOnly ? <Lock className="w-3.5 h-3.5" aria-hidden="true" /> : <Cloud className="w-3.5 h-3.5" aria-hidden="true" />}
          <span>{isLocalOnly ? '全域政策：僅限本機' : '全域政策：允許雲端'}</span>
        </div>
      </header>

      <div className="px-5 pt-4 flex flex-col gap-3">
        <div className="rounded-md border border-border bg-surface px-4 py-3 flex items-start gap-3">
          <ShieldCheck className="w-4 h-4 mt-0.5 text-primary-accent shrink-0" aria-hidden="true" />
          <p className="text-ui-xs text-text-muted leading-relaxed">
            設定與金鑰僅儲存在這台機器的本機設定檔；頁面只顯示遮罩金鑰。選用雲端 ASR 的任務會將音訊與詞庫偏置傳給該供應商。
            {isLocalOnly ? ' 目前為僅限本機，任務無法選用雲端 ASR；仍可先保存設定供日後切換政策使用。' : ''}
          </p>
        </div>
        {conflictDetail ? (
          <ConfigConflictAlert
            detail={conflictDetail}
            onReload={() => {
              setConflictDetail(null);
              setEditorTarget(null);
              void settingsQuery.refetch();
            }}
            reloading={settingsQuery.isFetching}
          />
        ) : null}
      </div>

      <div className="flex-1 min-h-0 grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_440px] xl:divide-x divide-border mt-4">
        <div className="p-5 pt-0 flex flex-col gap-5 overflow-y-auto">
          <section className="rounded-md bg-surface border border-border overflow-hidden" aria-labelledby="builtin-asr-title">
            <div className="px-4 py-3 border-b border-border flex items-center justify-between">
              <h2 id="builtin-asr-title" className="text-ui-md font-semibold text-text-main">內建本機引擎</h2>
              <Badge tone="success">全程本機</Badge>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-border">
              {builtins.map((engine) => (
                <article key={engine.name} className="p-4 flex flex-col gap-3">
                  <div className="flex items-center gap-2">
                    <span className="w-8 h-8 rounded-md bg-primary-soft text-primary-accent flex items-center justify-center">
                      <Cpu className="w-4 h-4" aria-hidden="true" />
                    </span>
                    <div>
                      <h3 className="font-mono text-ui-sm font-semibold text-text-main">{engine.name}</h3>
                      <p className="text-ui-xs text-text-muted">Apple Silicon MLX</p>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge tone="neutral">{engine.supports_word_timestamps ? '單字時間' : '段落時間'}</Badge>
                    <Badge tone="neutral">{engine.supports_biasing ? '詞庫偏置' : '無詞庫偏置'}</Badge>
                    <Badge tone="neutral">{engine.supports_auto_language ? '自動語言' : '需指定語言'}</Badge>
                  </div>
                </article>
              ))}
            </div>
          </section>

          <section className="rounded-md bg-surface border border-border overflow-hidden" aria-labelledby="custom-asr-title">
            <div className="px-4 py-3 border-b border-border flex items-center justify-between gap-3">
              <div>
                <h2 id="custom-asr-title" className="text-ui-md font-semibold text-text-main">自訂轉錄設定檔</h2>
                <p className="text-ui-xs text-text-muted mt-0.5">{providers.length} 組 · 以 asr: 名稱供流程引用</p>
              </div>
              <AudioWaveform className="w-5 h-5 text-text-muted" aria-hidden="true" />
            </div>
            {providers.length === 0 ? (
              <div className="p-6">
                <EmptyState title="尚未建立雲端或遠端 ASR" description="從下方範本快速新增 Gemini、OpenAI、Groq 或內網 Whisper。" />
              </div>
            ) : (
              <ul className="divide-y divide-border">
                {providers.map((provider) => {
                  const locked = isLocalOnly && provider.effective_locality === 'cloud';
                  return (
                    <li key={provider.name} className={activeName === provider.name ? 'bg-primary-soft/60' : ''}>
                      <button
                        type="button"
                        aria-label={provider.name}
                        onClick={() => setEditorTarget({ mode: 'edit', provider })}
                        className="w-full text-left px-4 py-3 hover:bg-surface-hover flex items-center justify-between gap-4 focus-visible:outline-2 focus-visible:outline-primary focus-visible:-outline-offset-2"
                      >
                        <span className="min-w-0 flex flex-col gap-1">
                          <span className="font-mono text-ui-sm font-semibold text-text-main truncate">{provider.name}</span>
                          <span className="font-mono text-ui-xs text-text-muted truncate">{provider.model} · {provider.kind}</span>
                          <span className="text-ui-xs text-text-muted inline-flex items-center gap-1">
                            <KeyRound className="w-3 h-3" aria-hidden="true" />
                            {provider.has_api_key ? `金鑰已設定 ${provider.api_key_masked ?? ''}` : '金鑰未設定'}
                            {provider.supports_word_timestamps ? ' · 單字時間戳記' : ' · 段落比例計時'}
                          </span>
                        </span>
                        <LocalityBadge locality={provider.effective_locality} locked={locked} />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section aria-labelledby="asr-presets-title">
            <div className="flex items-center gap-2 mb-2.5">
              <Plus className="w-4 h-4 text-primary-accent" aria-hidden="true" />
              <h2 id="asr-presets-title" className="text-ui-md font-semibold text-text-main">從範本新增</h2>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {presets.map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  aria-label={preset.label}
                  onClick={() => setEditorTarget({
                    mode: 'create',
                    preset,
                    locality: preset.id === SELF_HOSTED_PRESET.id ? 'local' : undefined,
                  })}
                  className="rounded-md bg-surface border border-border p-3 text-left hover:border-primary/50 hover:bg-primary-soft/30 transition-colors focus-visible:outline-2 focus-visible:outline-primary focus-visible:outline-offset-2"
                >
                  <span className="text-ui-sm font-medium text-text-main">{preset.label}</span>
                  <span className="block font-mono text-ui-xs text-text-muted mt-1">{preset.model}</span>
                  <span className="block text-ui-xs text-text-muted mt-0.5">{preset.kind === 'gemini-transcribe' ? preset.auth_mode === 'vertex-ai' ? 'Vertex AI' : 'AI Studio' : preset.base_url}</span>
                </button>
              ))}
            </div>
          </section>
        </div>

        {editorTarget ? (
          <AsrProviderEditor
            key={editorTarget.mode === 'create' ? `create:${editorTarget.preset.id}` : `edit:${editorTarget.provider.name}:${savedRevision}`}
            target={editorTarget}
            existingNames={providers.map((provider) => provider.name)}
            saving={saveMutation.isPending}
            onSave={handleSave}
            onDelete={handleDelete}
            onCancel={() => setEditorTarget(null)}
          />
        ) : (
          <aside aria-label="ASR 設定檔詳情面板" className="bg-surface p-6 flex items-center justify-center border-t xl:border-t-0 border-border">
            <EmptyState title="選擇或新增轉錄設定檔" description="點選左側設定檔編輯，或從範本建立新的雲端／遠端引擎。" />
          </aside>
        )}
      </div>
    </div>
  );
}
