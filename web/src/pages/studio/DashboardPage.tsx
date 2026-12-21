import { useQuery } from '@tanstack/react-query';
import { ArrowRight, BookOpen, Plus } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { useVerifyAliasMutation } from '../../components/glossary/api';
import {
  formatDateTime,
  getJobDisplayTitle,
  isJobActive,
  isSummaryActive,
} from '../../components/jobs/jobFormatters';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useToast } from '../../context/ToastContext';

interface PendingAliasItem {
  id: number;
  termId: number;
  aliasText: string;
  canonicalTerm: string;
  source: string;
  confidence: number;
}

function getDashboardJobAction(status: string): { label: string; className: string } {
  switch (status) {
    case 'running':
      return { label: '檢視進度', className: 'text-primary-accent hover:underline' };
    case 'cancelling':
      return { label: '檢視進度', className: 'text-amber-text hover:underline' };
    case 'cancelled':
      return { label: '檢視詳情', className: 'text-text-muted hover:text-text-main' };
    case 'llm_done':
      return { label: '開始審閱', className: 'text-primary-accent hover:underline font-medium' };
    case 'queued':
      return { label: '詳情', className: 'text-text-muted hover:text-text-main' };
    case 'human_reviewed':
      return { label: '檢視產物', className: 'text-text-muted hover:text-text-main' };
    case 'failed':
      return { label: '查看錯誤', className: 'text-danger hover:underline' };
    default:
      return { label: '詳情', className: 'text-text-muted hover:text-text-main' };
  }
}

export function DashboardPage() {
  const navigate = useNavigate();
  const { pushToast } = useToast();
  const verifyMutation = useVerifyAliasMutation();

  const statsQuery = useQuery({
    queryKey: ['glossary', 'stats'],
    queryFn: () => apiRequest<Schemas['GlossaryStatsResponse']>('/api/v1/glossary/stats'),
  });

  const pendingTermsQuery = useQuery({
    queryKey: ['glossary', 'terms', { pending: true }],
    queryFn: () =>
      apiRequest<Schemas['GlossaryTermsResponse']>('/api/v1/glossary/terms', {
        query: { pending: true },
      }),
  });

  const recentJobsQuery = useQuery({
    queryKey: ['jobs', { limit: 5 }],
    queryFn: () =>
      apiRequest<Schemas['JobListResponse']>('/api/v1/jobs', {
        query: { limit: 5 },
      }),
  });

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: () => apiRequest<Schemas['HealthResponse']>('/health'),
  });

  const llmSettingsQuery = useQuery({
    queryKey: ['settings', 'llm'],
    queryFn: () => apiRequest<Schemas['SettingsLlmResponse']>('/api/v1/settings/llm'),
  });

  const stats = statsQuery.data;
  const recentJobs = recentJobsQuery.data?.jobs ?? [];
  const pendingTerms = pendingTermsQuery.data?.terms ?? [];
  const pendingAliases: PendingAliasItem[] = pendingTerms.flatMap((term) =>
    term.aliases
      .filter((alias) => !alias.is_verified)
      .map((alias) => ({
        id: alias.id,
        termId: term.id,
        aliasText: alias.alias_text,
        canonicalTerm: term.canonical_term,
        source: alias.source,
        confidence: alias.confidence_score,
      })),
  );
  const pendingCount = pendingAliases.length;

  const privacyMode = llmSettingsQuery.data?.privacy;
  const isLocalOnly = privacyMode === 'local-only';
  const healthOk = healthQuery.data?.status === 'ok';
  const providers = llmSettingsQuery.data?.providers ?? [];

  const activePct =
    stats && stats.total_terms > 0
      ? ((stats.active_terms / stats.total_terms) * 100).toFixed(1)
      : '0.0';
  const verifiedPct =
    stats && stats.total_aliases > 0
      ? ((stats.verified_aliases / stats.total_aliases) * 100).toFixed(1)
      : '0.0';

  return (
    <div className="flex flex-col min-h-full">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 min-w-0">
          <h1 className="text-page-title text-text-main">儀表板</h1>
          {llmSettingsQuery.data ? (
            <Badge tone={isLocalOnly ? 'success' : 'cloud'} dot>
              {isLocalOnly ? '僅限本機模式' : '允許雲端連線'}
            </Badge>
          ) : null}
        </div>
        <div className="flex items-center gap-2.5 shrink-0">
          <Link
            to="/studio/glossary?tab=pending"
            className="h-8 px-3 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-sm font-medium inline-flex items-center gap-1.5 transition-colors"
          >
            <BookOpen className="w-4 h-4" aria-hidden="true" />
            <span>待審別名 ({pendingCount})</span>
          </Link>
          <Button
            variant="primary"
            size="md"
            onClick={() => navigate('/studio/jobs/new')}
          >
            <Plus className="w-4 h-4" aria-hidden="true" />
            <span>新建任務</span>
          </Button>
        </div>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-5">
        {/* 共用詞庫統計 */}
        <section aria-label="詞庫統計">
          <div className="flex items-center justify-between mb-2.5">
            <h2 className="text-ui-sm font-semibold text-text-muted">共用詞庫統計</h2>
            {stats ? (
              <span className="text-ui-xs text-text-muted tabular-nums">
                涵蓋 {stats.domains.length} 個領域
              </span>
            ) : null}
          </div>
          {statsQuery.isLoading ? (
            <div className="rounded-md bg-surface border border-border p-4">
              <Spinner label="載入詞庫統計…" />
            </div>
          ) : stats ? (
            <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
              <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">標準詞總數</span>
                <span
                  data-testid="stat-total-terms"
                  className="text-page-title font-semibold text-text-main tabular-nums"
                >
                  {stats.total_terms.toLocaleString()}
                </span>
                <span className="text-ui-xs text-text-muted tabular-nums">
                  涵蓋 {stats.domains.length} 個專業領域
                </span>
              </div>
              <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">啟用中標準詞</span>
                <span
                  data-testid="stat-active-terms"
                  className="text-page-title font-semibold text-success tabular-nums"
                >
                  {stats.active_terms.toLocaleString()}
                </span>
                <span className="text-ui-xs text-text-muted tabular-nums">佔比 {activePct}%</span>
              </div>
              <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">候選標準詞</span>
                <span
                  data-testid="stat-candidate-terms"
                  className="text-page-title font-semibold text-amber-text tabular-nums"
                >
                  {stats.candidate_terms.toLocaleString()}
                </span>
                <span className="text-ui-xs text-text-muted">待人工確認升格</span>
              </div>
              <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">誤聽別名總數</span>
                <span
                  data-testid="stat-total-aliases"
                  className="text-page-title font-semibold text-text-main tabular-nums"
                >
                  {stats.total_aliases.toLocaleString()}
                </span>
                <span className="text-ui-xs text-text-muted tabular-nums">
                  {stats.total_terms > 0
                    ? `平均每詞 ${(stats.total_aliases / stats.total_terms).toFixed(2)} 別名`
                    : '尚無標準詞'}
                </span>
              </div>
              <div className="rounded-md bg-surface border border-border p-3.5 flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">已驗證別名</span>
                <span
                  data-testid="stat-verified-aliases"
                  className="text-page-title font-semibold text-primary-accent tabular-nums"
                >
                  {stats.verified_aliases.toLocaleString()}
                </span>
                <span className="text-ui-xs text-text-muted tabular-nums">驗證率 {verifiedPct}%</span>
              </div>
            </div>
          ) : (
            <EmptyState title="無法取得詞庫統計" description="請檢查詞庫連線設定" />
          )}
        </section>

        {/* 雙欄內容：近期任務 + 待審別名與服務健康 */}
        <div className="grid grid-cols-1 xl:grid-cols-[1fr_360px] gap-5 items-start">
          {/* 近期 5 筆任務 */}
          <section
            className="rounded-md bg-surface border border-border overflow-hidden"
            aria-label="近期 5 筆任務"
          >
            <div className="px-4 py-3 border-b border-border flex items-center justify-between">
              <div className="flex items-center gap-2">
                <h2 className="text-ui-md font-semibold text-text-main">近期任務</h2>
                <span className="text-ui-xs text-text-muted tabular-nums">最近 5 筆</span>
              </div>
              <Link
                to="/studio/jobs"
                className="text-ui-xs text-primary-accent hover:underline inline-flex items-center gap-1"
              >
                <span>查看全部任務</span>
                <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
              </Link>
            </div>

            {recentJobsQuery.isLoading ? (
              <div className="p-6">
                <Spinner label="載入近期任務…" />
              </div>
            ) : recentJobs.length === 0 ? (
              <div className="p-4">
                <EmptyState
                  title="尚無轉錄任務"
                  description="上傳 raw_asr.json 或透過一鍵首頁上傳錄音開始處理"
                  action={
                    <Button variant="primary" size="sm" onClick={() => navigate('/studio/jobs/new')}>
                      新建任務
                    </Button>
                  }
                />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                      <th className="py-2 px-4 font-medium">建立時間</th>
                      <th className="py-2 px-4 font-medium">音訊名稱</th>
                      <th className="py-2 px-4 font-medium">領域</th>
                      <th className="py-2 px-4 font-medium">狀態</th>
                      <th className="py-2 px-4 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border text-ui-base">
                    {recentJobs.map((job) => (
                      <tr
                        key={job.job_id}
                        onClick={() => navigate(`/studio/jobs/${job.job_id}`)}
                        className="hover:bg-surface-hover transition-colors cursor-pointer"
                      >
                        <td className="py-2.5 px-4 font-mono text-ui-xs text-text-muted tabular-nums whitespace-nowrap">
                          {formatDateTime(job.created_at)}
                        </td>
                        <td className="py-2.5 px-4 font-mono text-ui-sm text-text-main">
                          <Link
                            to={`/studio/jobs/${job.job_id}`}
                            onClick={(e) => e.stopPropagation()}
                            className="hover:text-primary-accent hover:underline"
                          >
                            {getJobDisplayTitle(job)}
                          </Link>
                        </td>
                        <td className="py-2.5 px-4 text-ui-sm text-text-muted whitespace-nowrap">
                          {job.domain_tag}
                        </td>
                        <td className="py-2.5 px-4 whitespace-nowrap">
                          <div className="inline-flex items-center gap-1.5 flex-wrap">
                            <StatusBadge status={job.job_status} />
                            {!isJobActive(job.job_status) && isSummaryActive(job.summary_status) ? (
                              <Badge
                                tone={
                                  job.summary_status === 'cancelling'
                                    ? 'warning'
                                    : job.summary_status === 'running'
                                      ? 'primary'
                                      : 'neutral'
                                }
                                dot
                                pulse={
                                  job.summary_status === 'running' ||
                                  job.summary_status === 'cancelling'
                                }
                              >
                                {job.summary_status === 'cancelling'
                                  ? '總結停止中…'
                                  : job.summary_status === 'running'
                                    ? '補產總結中'
                                    : '總結排隊中'}
                              </Badge>
                            ) : null}
                          </div>
                        </td>
                        <td
                          className="py-2.5 px-4 text-right whitespace-nowrap"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {(() => {
                            const action = getDashboardJobAction(job.job_status);
                            return (
                              <Link
                                to={`/studio/jobs/${job.job_id}`}
                                className={`text-ui-xs ${action.className}`}
                              >
                                {action.label}
                              </Link>
                            );
                          })()}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* 右側欄：待審別名 + 服務健康狀態 */}
          <div className="flex flex-col gap-4">
            <section
              className="rounded-md bg-surface border border-border overflow-hidden"
              aria-label="待審別名"
            >
              <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <h2 className="text-ui-md font-semibold text-text-main">待審別名</h2>
                  <Badge tone={pendingCount > 0 ? 'warning' : 'neutral'}>
                    <span data-testid="pending-alias-count" className="tabular-nums">
                      {pendingCount} 筆
                    </span>
                  </Badge>
                </div>
                <Link
                  to="/studio/glossary?tab=pending"
                  className="text-ui-xs text-primary-accent hover:underline font-medium"
                >
                  前往審核
                </Link>
              </div>

              {pendingTermsQuery.isLoading ? (
                <div className="p-4">
                  <Spinner label="載入待審別名…" />
                </div>
              ) : pendingAliases.length === 0 ? (
                <div className="p-4 text-ui-sm text-text-muted flex flex-col gap-2">
                  <p>
                    {pendingTerms.length > 0
                      ? `目前有 ${pendingTerms.length} 筆候選標準詞等待確認`
                      : '目前沒有待審的誤聽別名'}
                  </p>
                  <Link
                    to="/studio/glossary?tab=pending"
                    className="text-ui-xs text-primary-accent hover:underline inline-flex items-center gap-1"
                  >
                    <span>查看詞庫待審分頁</span>
                    <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                  </Link>
                </div>
              ) : (
                <div className="divide-y divide-border text-ui-sm">
                  {pendingAliases.slice(0, 4).map((item) => (
                    <div key={item.id} className="px-4 py-2.5 flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 font-mono text-ui-xs">
                          <span className="text-text-muted truncate">{item.aliasText}</span>
                          <ArrowRight className="w-3 h-3 text-text-muted shrink-0" aria-hidden="true" />
                          <span className="text-amber-text font-medium truncate">
                            {item.canonicalTerm}
                          </span>
                        </div>
                        <span className="text-ui-xs text-text-muted tabular-nums">
                          來源：{item.source} · 信心 {item.confidence.toFixed(2)}
                        </span>
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          disabled={verifyMutation.isPending}
                          onClick={() =>
                            verifyMutation.mutate(
                              { termId: item.termId, aliasText: item.aliasText },
                              {
                                onSuccess: () =>
                                  pushToast({
                                    variant: 'success',
                                    title: `已核准別名「${item.aliasText}」`,
                                  }),
                                onError: () =>
                                  pushToast({ variant: 'error', title: '核准失敗，請稍後再試' }),
                              },
                            )
                          }
                          className="px-2 py-1 rounded border border-border bg-surface-elevated hover:border-success hover:text-success text-ui-xs transition-colors disabled:opacity-50"
                        >
                          核准
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section
              className="rounded-md bg-surface border border-border overflow-hidden"
              aria-label="服務健康狀態"
            >
              <div className="px-4 py-3 border-b border-border flex items-center justify-between">
                <h2 className="text-ui-md font-semibold text-text-main">服務健康狀態</h2>
                {healthQuery.data ? (
                  <span className={`text-ui-xs font-medium ${healthOk ? 'text-success' : 'text-danger'}`}>
                    {healthOk ? '全部正常' : healthQuery.data.status}
                  </span>
                ) : null}
              </div>

              <div className="p-3.5 flex flex-col gap-2.5 text-ui-sm">
                {providers.length > 0 ? (
                  providers.map((p) => {
                    const isLocal = p.effective_locality === 'local';
                    const blockedByPrivacy = isLocalOnly && !isLocal;
                    return (
                      <div key={p.name} className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span
                            className={`w-2 h-2 rounded-full ${isLocal ? 'bg-success' : blockedByPrivacy ? 'bg-cloud' : 'bg-cloud'}`}
                            aria-hidden="true"
                          />
                          <span className={blockedByPrivacy ? 'text-text-muted' : 'text-text-main'}>
                            {p.name} ({p.model})
                          </span>
                        </div>
                        <span
                          className={`px-1.5 py-0.5 rounded text-ui-xs font-mono ${
                            blockedByPrivacy
                              ? 'bg-cloud-soft text-cloud'
                              : isLocal
                                ? 'bg-success-soft text-success'
                                : 'bg-cloud-soft text-cloud'
                          }`}
                        >
                          {isLocal ? '本機' : blockedByPrivacy ? '雲端 · 已停用' : '雲端'}
                        </span>
                      </div>
                    );
                  })
                ) : (
                  <p className="text-ui-xs text-text-muted">尚未設定具名 LLM 連線設定檔</p>
                )}

                <div className="flex items-center justify-between pt-1 border-t border-border">
                  <div className="flex items-center gap-2">
                    <span
                      className={`w-2 h-2 rounded-full ${stats ? 'bg-success' : 'bg-text-muted'}`}
                      aria-hidden="true"
                    />
                    <span className="text-text-main">詞庫索引與 SQLite</span>
                  </div>
                  {stats ? (
                    <span className="text-ui-xs text-text-muted font-mono tabular-nums">
                      {stats.total_terms.toLocaleString()} 詞
                    </span>
                  ) : null}
                </div>
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  );
}
