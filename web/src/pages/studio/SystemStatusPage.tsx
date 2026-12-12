import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Cpu, RefreshCw } from 'lucide-react';
import { Link } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { LocalityBadge } from '../../components/settings/LocalityBadge';
import {
  LLAMA_STATE_META,
  extractProfileNameFromSpec,
  formatBytes,
  formatIdleRemaining,
  formatRssMb,
} from '../../components/settings/llmHelpers';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useToast } from '../../context/ToastContext';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

const READY_BANNER_META: Record<
  string,
  { label: string; dotCls: string; boxCls: string; textCls: string }
> = {
  green: {
    label: '所有核心服務運作正常，系統就緒',
    dotCls: 'bg-success',
    boxCls: 'bg-success-soft/60 border-success/40',
    textCls: 'text-success',
  },
  yellow: {
    label: '系統處理中或模型載入中',
    dotCls: 'bg-amber-line animate-pulse',
    boxCls: 'bg-amber-bg/60 border-amber-line/40',
    textCls: 'text-amber-text',
  },
  red: {
    label: '部分必要元件未就緒，請檢視下方原因',
    dotCls: 'bg-danger',
    boxCls: 'bg-danger-soft/60 border-danger/40',
    textCls: 'text-danger',
  },
};

export function SystemStatusPage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();

  const [shouldPoll, setShouldPoll] = useState(false);
  const [warmingProfiles, setWarmingProfiles] = useState<Set<string>>(() => new Set());
  const pollInterval = useSmartPollInterval(shouldPoll);

  const statusQuery = useQuery({
    queryKey: ['system', 'status'],
    queryFn: () => apiRequest<Schemas['SystemStatusResponse']>('/api/v1/system/status'),
    refetchInterval: pollInterval,
  });

  useEffect(() => {
    const data = statusQuery.data;
    if (!data) return;

    // 若已預熱的模型離開 loading/stopped 進入就緒/執行/閒置，結束該筆預熱追蹤
    setWarmingProfiles((prev) => {
      if (prev.size === 0) return prev;
      let changed = false;
      const next = new Set(prev);
      for (const item of data.llm) {
        const profName = extractProfileNameFromSpec(item.spec);
        if (
          profName &&
          next.has(profName) &&
          (item.state === 'ready' || item.state === 'idle' || item.state === 'busy')
        ) {
          next.delete(profName);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [statusQuery.data]);

  useEffect(() => {
    const data = statusQuery.data;
    if (!data) {
      setShouldPoll(warmingProfiles.size > 0);
      return;
    }
    const hasLoading = data.llm.some((item) => item.state === 'loading');
    const hasQueue = data.queue.queued > 0 || Boolean(data.queue.running_job_id);
    setShouldPoll(hasLoading || hasQueue || warmingProfiles.size > 0);
  }, [statusQuery.data, warmingProfiles]);

  const warmupMutation = useMutation({
    mutationFn: (profileName: string) =>
      apiRequest<Schemas['LlmActionResponse']>(
        `/api/v1/system/llm/${encodeURIComponent(profileName)}/warmup`,
        { method: 'POST' },
      ),
    onSuccess: (_res, profileName) => {
      setWarmingProfiles((prev) => {
        const next = new Set(prev);
        next.add(profileName);
        return next;
      });
      pushToast({ variant: 'info', title: `已送出預先載入請求：${profileName}` });
      void queryClient.invalidateQueries({ queryKey: ['system', 'status'] });
    },
  });

  const stopMutation = useMutation({
    mutationFn: (profileName: string) =>
      apiRequest<Schemas['LlmActionResponse']>(
        `/api/v1/system/llm/${encodeURIComponent(profileName)}/stop`,
        { method: 'POST' },
      ),
    onSuccess: (_res, profileName) => {
      setWarmingProfiles((prev) => {
        if (!prev.has(profileName)) return prev;
        const next = new Set(prev);
        next.delete(profileName);
        return next;
      });
      pushToast({ variant: 'success', title: `已停止常駐模型：${profileName}` });
      void queryClient.invalidateQueries({ queryKey: ['system', 'status'] });
    },
  });

  if (statusQuery.isPending) {
    return (
      <div className="p-6">
        <Spinner label="檢查系統狀態中…" />
      </div>
    );
  }

  if (statusQuery.isError || !statusQuery.data) {
    return (
      <div className="p-6 flex flex-col gap-4">
        <h1 className="text-page-title text-text-main">系統狀態</h1>
        <EmptyState
          title="無法取得系統狀態"
          description={statusQuery.error instanceof Error ? statusQuery.error.message : '發生未知錯誤'}
          action={
            <Button variant="secondary" onClick={() => void statusQuery.refetch()}>
              重新檢查
            </Button>
          }
        />
      </div>
    );
  }

  const data = statusQuery.data;
  const readyMeta = READY_BANNER_META[data.ready] ?? {
    label: `狀態：${data.ready}`,
    dotCls: 'bg-text-muted',
    boxCls: 'bg-surface border-border',
    textCls: 'text-text-main',
  };

  const memPercent =
    data.memory.total_bytes > 0
      ? Math.min(100, Math.round((data.memory.used_bytes / data.memory.total_bytes) * 100))
      : null;

  const lastUpdated = statusQuery.dataUpdatedAt
    ? (() => {
        const diff = Math.floor((Date.now() - statusQuery.dataUpdatedAt) / 1000);
        if (diff < 5) return '剛剛';
        if (diff < 60) return `${diff} 秒前`;
        if (diff < 3600) return `${Math.floor(diff / 60)} 分鐘前`;
        return `${Math.floor(diff / 3600)} 小時前`;
      })()
    : null;

  return (
    <div className="min-h-full flex flex-col">
      {/* 頁首 */}
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <h1 className="text-page-title text-text-main">系統狀態</h1>
          {shouldPoll ? (
            <Badge tone="primary" dot pulse>
              自動輪詢更新中
            </Badge>
          ) : null}
        </div>
        <Button
          variant="secondary"
          size="md"
          onClick={() => void statusQuery.refetch()}
          disabled={statusQuery.isFetching}
        >
          <RefreshCw
            className={`w-3.5 h-3.5 ${statusQuery.isFetching ? 'animate-spin' : ''}`}
            aria-hidden="true"
          />
          <span>重新檢查</span>
        </Button>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-5 overflow-y-auto">
        {/* 總狀態橫幅 */}
        <section
          className={`rounded-md border px-4 py-3 flex items-center justify-between gap-3 flex-wrap ${readyMeta.boxCls}`}
          aria-label="系統總狀態"
        >
          <div className="flex flex-col gap-1 min-w-0">
            <div className="flex items-center gap-2.5">
              <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${readyMeta.dotCls}`} aria-hidden="true" />
              <span className={`text-ui-md font-semibold ${readyMeta.textCls}`}>
                {readyMeta.label}
              </span>
            </div>
            {data.reasons.length > 0 ? (
              <ul className="list-disc list-inside text-ui-xs text-text-muted flex flex-col gap-0.5 ml-5">
                {data.reasons.map((reason, idx) => (
                  <li key={`${idx}-${reason}`}>{reason}</li>
                ))}
              </ul>
            ) : null}
          </div>
          {lastUpdated ? (
            <span className="text-ui-xs text-text-muted shrink-0">最後更新：{lastUpdated}</span>
          ) : null}
        </section>

        {/* 核心狀態 3×2 格狀卡片 */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          {/* 左欄：ASR 引擎（含平台環境摘要） */}
          <section
            className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
            aria-label="ASR 引擎"
          >
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <h2 className="text-ui-md font-semibold text-text-main">ASR 引擎</h2>
              <div className="flex items-center gap-1.5">
                <Badge tone={data.platform.mac_extras_ok ? 'success' : 'danger'}>
                  {data.platform.is_macos ? 'macOS' : '非 macOS'} ·{' '}
                  {data.platform.mac_extras_ok ? '已安裝' : '缺少套件'}
                </Badge>
              </div>
            </div>
            {data.platform.missing.length > 0 ? (
              <p className="font-mono text-ui-xs text-danger">
                缺少元件：{data.platform.missing.join(', ')}
              </p>
            ) : null}
            <div className="divide-y divide-border text-ui-sm">
              {data.engines.map((eng) => (
                <div key={eng.name} className="py-2 flex items-center justify-between gap-2">
                  <span className="font-mono text-text-main">{eng.name}</span>
                  <div className="flex items-center gap-1.5">
                    <Badge tone={eng.importable ? 'success' : 'danger'}>
                      {eng.importable ? '可匯入' : '無法匯入'}
                    </Badge>
                    <Badge tone={eng.model_cached ? 'success' : 'warning'}>
                      {eng.model_cached ? '模型已快取' : '尚未快取'}
                    </Badge>
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* 中欄：說話者辨識 + 詞庫 */}
          <div className="flex flex-col gap-4">
            <section
              className="rounded-md bg-surface border border-border p-4 flex items-center justify-between gap-2"
              aria-label="說話者辨識"
            >
              <div className="flex flex-col gap-0.5">
                <h2 className="text-ui-md font-semibold text-text-main">說話者辨識</h2>
                <span className="font-mono text-ui-xs text-text-muted">
                  {data.diarization.name}
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <Badge tone={data.diarization.importable ? 'success' : 'danger'}>
                  {data.diarization.importable ? '可匯入' : '無法匯入'}
                </Badge>
                <Badge tone={data.diarization.model_cached ? 'success' : 'warning'}>
                  {data.diarization.model_cached ? '模型已快取' : '尚未快取'}
                </Badge>
              </div>
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-1.5"
              aria-label="詞庫狀態"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-ui-md font-semibold text-text-main">
                  詞庫{data.glossary.domain ? `（${data.glossary.domain}）` : ''}
                </h2>
                {!data.glossary.configured ? (
                  <Badge tone="neutral">未設定</Badge>
                ) : data.glossary.ok ? (
                  <Badge tone="success">連線正常</Badge>
                ) : (
                  <Badge tone="danger">連線異常</Badge>
                )}
              </div>
              <div className="text-ui-xs text-text-muted tabular-nums">
                {data.glossary.term_count != null
                  ? `${data.glossary.term_count.toLocaleString('zh-TW')} 個標準詞`
                  : '未取得詞數'}
              </div>
              {data.glossary.error ? (
                <p className="text-ui-xs text-danger break-words">{data.glossary.error}</p>
              ) : null}
            </section>
          </div>

          {/* 右欄：佇列 + 磁碟與記憶體 */}
          <div className="flex flex-col gap-4">
            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-2"
              aria-label="任務佇列"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-ui-md font-semibold text-text-main">佇列狀態</h2>
                <Badge tone={data.queue.queued > 0 || data.queue.running_job_id ? 'primary' : 'neutral'}>
                  {data.queue.queued > 0 || data.queue.running_job_id
                    ? `排隊 ${data.queue.queued} · 執行中 ${data.queue.running_job_id ? 1 : 0}`
                    : `排隊 ${data.queue.queued}`}
                </Badge>
              </div>
              {data.queue.running_job_id ? (
                <div className="flex items-center justify-between text-ui-xs">
                  <span className="text-text-muted">執行中任務：</span>
                  <Link
                    to={`/studio/jobs/${data.queue.running_job_id}`}
                    className="font-mono text-primary-accent hover:underline"
                  >
                    {data.queue.running_job_id}
                  </Link>
                </div>
              ) : (
                <p className="text-ui-xs text-text-muted">目前無執行中任務</p>
              )}
            </section>

            <section
              className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3 tabular-nums"
              aria-label="磁碟與記憶體"
            >
              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-0.5">
                  <span className="text-ui-xs text-text-muted">磁碟剩餘空間</span>
                  <span className="text-ui-title font-semibold text-text-main font-mono">
                    {formatBytes(data.disk.free_bytes)}
                  </span>
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="text-ui-xs text-text-muted">系統記憶體</span>
                  <span className="text-ui-title font-semibold text-text-main font-mono">
                    {formatBytes(data.memory.used_bytes)} / {formatBytes(data.memory.total_bytes)}
                  </span>
                </div>
              </div>
              {memPercent != null ? (
                <div className="flex flex-col gap-1">
                  <div className="h-1.5 w-full rounded-full bg-canvas overflow-hidden">
                    <div
                      className="h-full bg-primary transition-all"
                      style={{ width: `${memPercent}%` }}
                    />
                  </div>
                  <span className="text-ui-xs text-text-muted text-right">
                    已使用 {memPercent}%
                  </span>
                </div>
              ) : null}
            </section>
          </div>
        </div>

        {/* LLM Providers 緊湊列 */}
        <section className="flex flex-col gap-3" aria-label="LLM Provider 狀態">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-ui-md font-semibold text-text-main">LLM Provider 與常駐模型</h2>
            <Link
              to="/studio/settings/llm"
              className="text-ui-xs text-primary-accent hover:underline"
            >
              前往 LLM 設定 →
            </Link>
          </div>

          {data.llm.length === 0 ? (
            <EmptyState
              title="目前流程未指派 LLM Provider"
              description="可在「流程設定」或「LLM 設定」指定融合校正與會議總結使用的模型。"
            />
          ) : (
            <div className="flex flex-col gap-2">
              {data.llm.map((item) => {
                const profileName = extractProfileNameFromSpec(item.spec);
                const isLlama = item.kind === 'llama-server';
                const isWarmingThis =
                  Boolean(profileName) &&
                  warmupMutation.isPending &&
                  warmupMutation.variables === profileName;
                const isStoppingThis =
                  Boolean(profileName) &&
                  stopMutation.isPending &&
                  stopMutation.variables === profileName;
                const isInWarmingSet = Boolean(profileName) && warmingProfiles.has(profileName!);
                const llamaMeta = item.state
                  ? LLAMA_STATE_META[item.state] ?? { label: item.state, tone: 'neutral' as const }
                  : null;
                const idleRemainingStr =
                  item.idle_remaining_sec != null
                    ? `${formatIdleRemaining(item.idle_remaining_sec)} 後關閉`
                    : null;
                const isIdleCountdown = idleRemainingStr != null;

                return (
                  <article
                    key={`${item.name}:${item.spec}`}
                    aria-label={`LLM ${profileName ?? item.name} 狀態`}
                    className="rounded-md bg-surface border border-border px-4 py-3 flex items-center justify-between gap-4 flex-wrap"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-8 h-8 rounded-md bg-primary-soft text-primary-accent flex items-center justify-center shrink-0">
                        <Cpu className="w-4 h-4" aria-hidden="true" />
                      </div>
                      <div className="flex flex-col gap-0.5 min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <h3 className="text-ui-sm font-semibold text-text-main font-mono">
                            LLM {profileName ?? item.name}
                          </h3>
                          <span className="px-1.5 bg-surface-elevated text-text-muted text-ui-xs rounded font-mono">
                            {item.kind}
                          </span>
                          <LocalityBadge locality={item.locality} />
                          {llamaMeta ? (
                            <Badge tone={llamaMeta.tone} dot pulse={llamaMeta.pulse}>
                              {llamaMeta.label}
                            </Badge>
                          ) : null}
                          {isIdleCountdown ? (
                            <span className="px-1.5 bg-amber-bg text-amber-text text-ui-xs rounded font-mono">
                              {idleRemainingStr}
                            </span>
                          ) : null}
                        </div>
                        <div className="flex items-center gap-3 text-ui-xs text-text-muted font-mono tabular-nums">
                          {item.port != null ? (
                            <span>{item.port}</span>
                          ) : null}
                          {item.rss_mb != null ? (
                            <span>記憶體 {formatRssMb(item.rss_mb)}</span>
                          ) : null}
                          {item.port == null && item.rss_mb == null ? (
                            <span>{item.spec}</span>
                          ) : null}
                        </div>
                      </div>
                    </div>

                    {isLlama ? (
                      <div className="flex items-center gap-2 shrink-0">
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={
                            !profileName ||
                            isStoppingThis ||
                            isWarmingThis ||
                            item.state === 'stopped'
                          }
                          onClick={() => {
                            if (profileName) stopMutation.mutate(profileName);
                          }}
                        >
                          <span>{isStoppingThis ? '關閉中…' : '立即關閉'}</span>
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={
                            !profileName ||
                            isWarmingThis ||
                            isStoppingThis ||
                            isInWarmingSet ||
                            item.state === 'loading'
                          }
                          onClick={() => {
                            if (profileName) warmupMutation.mutate(profileName);
                          }}
                        >
                          <span>{isWarmingThis || isInWarmingSet ? '啟動中…' : '預先載入'}</span>
                        </Button>
                      </div>
                    ) : null}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
