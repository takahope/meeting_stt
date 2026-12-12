import { useQuery } from '@tanstack/react-query';
import { Plus, Search } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { ArtifactIcons } from '../../components/jobs/ArtifactIcons';
import {
  formatDateTime,
  getJobDisplayTitle,
  getJobKindLabel,
  isJobActive,
} from '../../components/jobs/jobFormatters';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

type JobOut = Schemas['JobOut'];

const PAGE_LIMIT = 20;

const STATUS_OPTIONS = [
  { value: '', label: '全部狀態' },
  { value: 'queued', label: '排隊中 (queued)' },
  { value: 'running', label: '處理中 (running)' },
  { value: 'llm_done', label: '已完成 (llm_done)' },
  { value: 'human_reviewed', label: '已審閱定稿 (human_reviewed)' },
  { value: 'failed', label: '失敗 (failed)' },
];

interface JobAction {
  label: string;
  to: string;
  className: string;
}

function getJobActions(job: JobOut): JobAction[] {
  const detailTo = `/studio/jobs/${job.job_id}`;
  switch (job.job_status) {
    case 'running':
      return [{ label: '檢視進度', to: detailTo, className: 'text-primary-accent hover:underline' }];
    case 'llm_done':
      return [
        {
          label: '開始審閱',
          to: `/studio/jobs/${job.job_id}/review`,
          className: 'text-primary-accent hover:underline font-medium',
        },
        { label: '詳情', to: detailTo, className: 'text-text-muted hover:text-text-main' },
      ];
    case 'queued':
      return [{ label: '詳情', to: detailTo, className: 'text-text-muted hover:text-text-main' }];
    case 'human_reviewed':
      return [
        { label: '檢視產物', to: detailTo, className: 'text-text-muted hover:text-text-main' },
      ];
    case 'failed':
      return [{ label: '查看錯誤', to: detailTo, className: 'text-danger hover:underline' }];
    default:
      return [{ label: '詳情', to: detailTo, className: 'text-text-muted hover:text-text-main' }];
  }
}

export function JobsPage() {
  const navigate = useNavigate();
  const [statusFilter, setStatusFilter] = useState('');
  const [domainFilter, setDomainFilter] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [hasActiveJobs, setHasActiveJobs] = useState(false);

  const refetchInterval = useSmartPollInterval(hasActiveJobs);

  // 搜尋輸入防抖 300ms
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchQuery(searchInput);
      setOffset(0);
    }, 300);
    return () => clearTimeout(timer);
  }, [searchInput]);

  const statsQuery = useQuery({
    queryKey: ['glossary', 'stats'],
    queryFn: () => apiRequest<Schemas['GlossaryStatsResponse']>('/api/v1/glossary/stats'),
  });

  const jobsQuery = useQuery({
    queryKey: ['jobs', { status: statusFilter, domain: domainFilter, q: searchQuery, limit: PAGE_LIMIT, offset }],
    queryFn: async () => {
      const data = await apiRequest<Schemas['JobListResponse']>('/api/v1/jobs', {
        query: {
          status: statusFilter || undefined,
          domain: domainFilter || undefined,
          q: searchQuery || undefined,
          limit: PAGE_LIMIT,
          offset,
        },
      });
      setHasActiveJobs(data.jobs.some((job) => isJobActive(job.job_status)));
      return data;
    },
    refetchInterval,
  });

  const jobs = jobsQuery.data?.jobs ?? [];
  const total = jobsQuery.data?.total ?? 0;

  const domainOptions = useMemo(() => {
    const set = new Set<string>(statsQuery.data?.domains ?? []);
    for (const job of jobs) {
      if (job.domain_tag) set.add(job.domain_tag);
    }
    if (domainFilter) set.add(domainFilter);
    return Array.from(set);
  }, [statsQuery.data?.domains, jobs, domainFilter]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_LIMIT));
  const currentPage = Math.floor(offset / PAGE_LIMIT) + 1;
  const startRow = total === 0 ? 0 : offset + 1;
  const endRow = Math.min(total, offset + jobs.length);

  const hasFilters = !!(statusFilter || domainFilter || searchQuery);

  // 分頁按鈕數（最多顯示 7 個頁碼）
  const pageButtons = useMemo(() => {
    if (totalPages <= 7) {
      return Array.from({ length: totalPages }, (_, i) => i + 1);
    }
    const pages: number[] = [];
    const start = Math.max(1, currentPage - 2);
    const end = Math.min(totalPages, currentPage + 2);
    if (start > 1) pages.push(1);
    if (start > 2) pages.push(-1); // ellipsis
    for (let p = start; p <= end; p++) pages.push(p);
    if (end < totalPages - 1) pages.push(-2); // ellipsis
    if (end < totalPages) pages.push(totalPages);
    return pages;
  }, [totalPages, currentPage]);

  return (
    <div className="flex flex-col min-h-full">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <h1 className="text-page-title text-text-main">任務列表</h1>
          <span className="text-ui-xs text-text-muted tabular-nums">共 {total} 筆任務</span>
          {hasActiveJobs ? (
            <Badge tone="primary" dot pulse>
              自動更新中
            </Badge>
          ) : null}
        </div>
        <Button variant="primary" size="md" onClick={() => navigate('/studio/jobs/new')}>
          <Plus className="w-4 h-4" aria-hidden="true" />
          <span>新建任務</span>
        </Button>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4">
        {/* 篩選列 */}
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-2.5 flex-wrap">
            {/* 搜尋輸入 */}
            <div className="relative w-64">
              <Search
                className="w-4 h-4 text-text-muted absolute left-2.5 top-1/2 -translate-y-1/2"
                aria-hidden="true"
              />
              <input
                type="text"
                aria-label="搜尋音訊名稱"
                placeholder="搜尋音訊名稱…"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                className="w-full h-8 pl-8 pr-3 rounded-md bg-canvas border border-border text-ui-sm text-text-main placeholder:text-text-muted"
              />
            </div>

            <select
              aria-label="篩選狀態"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
            >
              {STATUS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="篩選領域"
              value={domainFilter}
              onChange={(e) => {
                setDomainFilter(e.target.value);
                setOffset(0);
              }}
              className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main"
            >
              <option value="">全部領域</option>
              {domainOptions.map((dom) => (
                <option key={dom} value={dom}>
                  {dom}
                </option>
              ))}
            </select>

            {hasFilters ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setStatusFilter('');
                  setDomainFilter('');
                  setSearchInput('');
                  setSearchQuery('');
                  setOffset(0);
                }}
              >
                清除篩選
              </Button>
            ) : null}
          </div>

          {/* 產物圖示說明 */}
          <div className="flex items-center gap-3 text-ui-xs text-text-muted">
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true">⊡</span>字幕
            </span>
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true">⊡</span>逐字稿
            </span>
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true">⊡</span>總結
            </span>
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true">⊡</span>引擎比對
            </span>
          </div>
        </div>

        {/* 任務表格 */}
        <div className="rounded-md bg-surface border border-border overflow-hidden">
          {jobsQuery.isLoading ? (
            <div className="p-8 flex justify-center">
              <Spinner label="載入任務列表中…" />
            </div>
          ) : jobs.length === 0 ? (
            <div className="p-6">
              <EmptyState
                title="沒有符合條件的任務"
                description={
                  hasFilters
                    ? '請嘗試放寬搜尋或篩選條件'
                    : '點擊右上角「新建任務」上傳 raw_asr.json 開始處理'
                }
                action={
                  hasFilters ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setStatusFilter('');
                        setDomainFilter('');
                        setSearchInput('');
                        setSearchQuery('');
                        setOffset(0);
                      }}
                    >
                      顯示全部任務
                    </Button>
                  ) : (
                    <Button variant="primary" size="sm" onClick={() => navigate('/studio/jobs/new')}>
                      新建任務
                    </Button>
                  )
                }
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                      <th className="py-2.5 px-4 font-medium">建立時間</th>
                      <th className="py-2.5 px-4 font-medium">音訊名稱</th>
                      <th className="py-2.5 px-4 font-medium">領域</th>
                      <th className="py-2.5 px-4 font-medium">狀態</th>
                      <th className="py-2.5 px-4 font-medium">可用產物</th>
                      <th className="py-2.5 px-4 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border text-ui-base">
                    {jobs.map((job) => {
                      const isLlmDone = job.job_status === 'llm_done';
                      const actions = getJobActions(job);
                      return (
                        <tr
                          key={job.job_id}
                          onClick={() => navigate(`/studio/jobs/${job.job_id}`)}
                          className={`hover:bg-surface-hover transition-colors cursor-pointer ${
                            isLlmDone ? 'bg-primary-soft/20 border-l-2 border-l-primary-accent' : ''
                          }`}
                        >
                          <td className="py-2.5 px-4 font-mono text-ui-xs text-text-muted tabular-nums whitespace-nowrap">
                            {formatDateTime(job.created_at)}
                          </td>
                          <td className="py-2.5 px-4 text-ui-sm text-text-main">
                            <div className="flex flex-col min-w-0">
                              <div className="flex items-center gap-2 min-w-0">
                                <Link
                                  to={`/studio/jobs/${job.job_id}`}
                                  onClick={(e) => e.stopPropagation()}
                                  className="font-mono hover:text-primary-accent hover:underline font-medium truncate"
                                >
                                  {getJobDisplayTitle(job)}
                                </Link>
                                <Badge tone={job.kind === 'recording' ? 'primary' : 'neutral'} className="shrink-0">
                                  {getJobKindLabel(job.kind)}
                                </Badge>
                              </div>
                              {job.job_status === 'failed' && job.error_message ? (
                                <span className="text-ui-xs text-danger truncate mt-0.5">
                                  {job.error_message}
                                </span>
                              ) : null}
                            </div>
                          </td>
                          <td className="py-2.5 px-4 text-ui-sm text-text-muted whitespace-nowrap">
                            {job.domain_tag}
                          </td>
                          <td className="py-2.5 px-4 whitespace-nowrap">
                            <StatusBadge status={job.job_status} />
                          </td>
                          <td className="py-2.5 px-4 whitespace-nowrap">
                            <ArtifactIcons
                              availableFiles={job.available_files}
                              jobStatus={job.job_status}
                            />
                          </td>
                          <td
                            className="py-2.5 px-4 text-right whitespace-nowrap"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="inline-flex items-center gap-3">
                              {actions.map((action) => (
                                <Link
                                  key={action.label}
                                  to={action.to}
                                  className={`text-ui-xs ${action.className}`}
                                >
                                  {action.label}
                                </Link>
                              ))}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* 分頁列 */}
              <div className="px-4 py-2.5 border-t border-border bg-surface-elevated/40 flex items-center justify-between text-ui-xs text-text-muted tabular-nums">
                <span>
                  顯示第 {startRow}–{endRow} 筆，共 {total} 筆
                </span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    disabled={offset === 0}
                    onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
                    className="h-7 px-2 rounded border border-border bg-canvas hover:bg-surface-hover text-text-main disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    上一頁
                  </button>
                  {pageButtons.map((p, i) =>
                    p < 0 ? (
                      <span key={`ellipsis-${i}`} className="px-1 text-text-muted">
                        …
                      </span>
                    ) : (
                      <button
                        key={p}
                        type="button"
                        onClick={() => setOffset((p - 1) * PAGE_LIMIT)}
                        className={`h-7 px-2.5 rounded border text-ui-xs ${
                          p === currentPage
                            ? 'border-primary/40 bg-primary-soft text-primary-accent font-medium'
                            : 'border-border bg-canvas hover:bg-surface-hover text-text-main'
                        }`}
                      >
                        {p}
                      </button>
                    ),
                  )}
                  <button
                    type="button"
                    disabled={offset + PAGE_LIMIT >= total}
                    onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
                    className="h-7 px-2 rounded border border-border bg-canvas hover:bg-surface-hover text-text-main disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    下一頁
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
