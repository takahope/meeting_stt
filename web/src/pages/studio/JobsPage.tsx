import { useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, type Schemas } from '../../api/client';
import { ArtifactIcons } from '../../components/jobs/ArtifactIcons';
import {
  formatDateTime,
  getJobDisplayTitle,
  getJobKindLabel,
  isJobActive,
} from '../../components/jobs/jobFormatters';
import { StageSummary } from '../../components/jobs/StageSummary';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { useSmartPollInterval } from '../../hooks/useSmartPoll';

const PAGE_LIMIT = 20;

const STATUS_OPTIONS = [
  { value: '', label: '全部狀態' },
  { value: 'queued', label: '排隊中 (queued)' },
  { value: 'running', label: '處理中 (running)' },
  { value: 'llm_done', label: '已完成 (llm_done)' },
  { value: 'human_reviewed', label: '已審閱定稿 (human_reviewed)' },
  { value: 'failed', label: '失敗 (failed)' },
];

export function JobsPage() {
  const navigate = useNavigate();
  const [statusFilter, setStatusFilter] = useState('');
  const [domainFilter, setDomainFilter] = useState('');
  const [offset, setOffset] = useState(0);
  const [hasActiveJobs, setHasActiveJobs] = useState(false);

  const refetchInterval = useSmartPollInterval(hasActiveJobs);

  const statsQuery = useQuery({
    queryKey: ['glossary', 'stats'],
    queryFn: () => apiRequest<Schemas['GlossaryStatsResponse']>('/api/v1/glossary/stats'),
  });

  const jobsQuery = useQuery({
    queryKey: ['jobs', { status: statusFilter, domain: domainFilter, limit: PAGE_LIMIT, offset }],
    queryFn: async () => {
      const data = await apiRequest<Schemas['JobListResponse']>('/api/v1/jobs', {
        query: {
          status: statusFilter || undefined,
          domain: domainFilter || undefined,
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

            {statusFilter || domainFilter ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  setStatusFilter('');
                  setDomainFilter('');
                  setOffset(0);
                }}
              >
                清除篩選
              </Button>
            ) : null}
          </div>

          <div className="text-ui-xs text-text-muted flex items-center gap-3">
            <span>產物：字幕 · 逐字稿 · 會議總結 · 引擎比對</span>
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
                  statusFilter || domainFilter
                    ? '請嘗試放寬狀態或領域篩選條件'
                    : '點擊右上角「新建任務」上傳 raw_asr.json 開始處理'
                }
                action={
                  statusFilter || domainFilter ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setStatusFilter('');
                        setDomainFilter('');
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
                      <th className="py-2.5 px-4 font-medium">任務名稱</th>
                      <th className="py-2.5 px-4 font-medium">來源類型</th>
                      <th className="py-2.5 px-4 font-medium">領域</th>
                      <th className="py-2.5 px-4 font-medium">狀態</th>
                      <th className="py-2.5 px-4 font-medium">階段摘要</th>
                      <th className="py-2.5 px-4 font-medium">可用產物</th>
                      <th className="py-2.5 px-4 font-medium text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border text-ui-base">
                    {jobs.map((job) => {
                      const canReview =
                        job.job_status === 'llm_done' || job.job_status === 'human_reviewed';
                      return (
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
                              className="hover:text-primary-accent hover:underline font-medium"
                            >
                              {getJobDisplayTitle(job)}
                            </Link>
                          </td>
                          <td className="py-2.5 px-4 whitespace-nowrap">
                            <Badge tone={job.kind === 'recording' ? 'primary' : 'neutral'}>
                              {getJobKindLabel(job.kind)}
                            </Badge>
                          </td>
                          <td className="py-2.5 px-4 text-ui-sm text-text-muted whitespace-nowrap">
                            {job.domain_tag}
                          </td>
                          <td className="py-2.5 px-4 whitespace-nowrap">
                            <StatusBadge status={job.job_status} />
                          </td>
                          <td className="py-2.5 px-4 max-w-[260px]">
                            <StageSummary job={job} />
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
                              {canReview ? (
                                <Link
                                  to={`/studio/jobs/${job.job_id}/review`}
                                  className="text-ui-xs text-primary-accent hover:underline font-medium"
                                >
                                  開始審閱
                                </Link>
                              ) : null}
                              <Link
                                to={`/studio/jobs/${job.job_id}`}
                                className="text-ui-xs text-text-muted hover:text-text-main"
                              >
                                詳情
                              </Link>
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
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={offset === 0}
                    onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
                  >
                    上一頁
                  </Button>
                  <span className="px-2.5 text-text-main">
                    第 {currentPage} / {totalPages} 頁
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={offset + PAGE_LIMIT >= total}
                    onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
                  >
                    下一頁
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
