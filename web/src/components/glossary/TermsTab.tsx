import { Fragment, useMemo, useState, type FormEvent } from 'react';
import { ChevronDown, ChevronRight, Plus, Search, Trash2 } from 'lucide-react';
import { useToast } from '../../context/ToastContext';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { EmptyState } from '../ui/EmptyState';
import { Spinner } from '../ui/Spinner';
import {
  ALIAS_SOURCE_OPTIONS,
  TERM_STATUS_META,
  useCreateGlossaryAliasMutation,
  useDeleteAliasMutation,
  useGlossaryTermsQuery,
  useUnverifyAliasMutation,
  useUpdateTermStatusMutation,
  useVerifyAliasMutation,
  type GlossaryTerm,
  type TermStatus,
} from './api';

interface TermsTabProps {
  domains: string[];
  onOpenCreateModal: () => void;
}

interface AddAliasRowFormProps {
  term: GlossaryTerm;
}

function AddAliasRowForm({ term }: AddAliasRowFormProps) {
  const { pushToast } = useToast();
  const createAliasMutation = useCreateGlossaryAliasMutation();
  const [aliasText, setAliasText] = useState('');
  const [source, setSource] = useState<string>('manual_seed');
  const [isVerified, setIsVerified] = useState(true);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = aliasText.trim();
    if (!trimmed || createAliasMutation.isPending) return;

    try {
      await createAliasMutation.mutateAsync({
        termId: term.id,
        body: {
          alias_text: trimmed,
          source,
          is_verified: isVerified,
        },
      });
      setAliasText('');
      pushToast({ variant: 'success', title: `已為「${term.canonical_term}」新增別名「${trimmed}」` });
    } catch {
      // 全域 ApiWiring 已透過 toast 顯示後端 detail
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="mt-3 pt-3 border-t border-border/70 flex flex-wrap items-center gap-2"
    >
      <input
        type="text"
        value={aliasText}
        onChange={(e) => setAliasText(e.target.value)}
        placeholder={`為「${term.canonical_term}」新增誤聽別名…`}
        aria-label={`為 ${term.canonical_term} 新增誤聽別名`}
        className="h-7 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30 min-w-[200px] flex-1 max-w-xs"
      />
      <select
        aria-label="新增別名來源"
        value={source}
        onChange={(e) => setSource(e.target.value)}
        className="h-7 px-2 rounded-md bg-canvas border border-border font-mono text-ui-xs text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
      >
        {ALIAS_SOURCE_OPTIONS.map((opt) => (
          <option key={opt} value={opt}>
            {opt}
          </option>
        ))}
      </select>
      <label className="inline-flex items-center gap-1.5 text-ui-xs text-text-main cursor-pointer select-none px-1">
        <input
          type="checkbox"
          checked={isVerified}
          onChange={(e) => setIsVerified(e.target.checked)}
          className="rounded border-border bg-canvas text-primary focus:ring-primary"
        />
        <span>已驗證</span>
      </label>
      <Button
        type="submit"
        variant="primary"
        size="sm"
        disabled={!aliasText.trim() || createAliasMutation.isPending}
      >
        <Plus className="w-3.5 h-3.5" aria-hidden="true" />
        <span>{createAliasMutation.isPending ? '新增中…' : '新增別名'}</span>
      </Button>
    </form>
  );
}

export function TermsTab({ domains, onOpenCreateModal }: TermsTabProps) {
  const { pushToast } = useToast();
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [domainFilter, setDomainFilter] = useState('');
  // 後端 GET /glossary/terms 一次只查一種語言（預設 zh）
  const [languageFilter, setLanguageFilter] = useState('zh');
  const [pendingDeleteAlias, setPendingDeleteAlias] = useState<{ id: number; text: string } | null>(
    null,
  );
  const [expandedTermIds, setExpandedTermIds] = useState<Set<number>>(() => new Set());
  const [pendingDeprecateTerm, setPendingDeprecateTerm] = useState<GlossaryTerm | null>(null);

  const termsQuery = useGlossaryTermsQuery({
    q: searchQuery.trim() || undefined,
    status: statusFilter || undefined,
    domain: domainFilter || undefined,
    language: languageFilter,
  });

  const verifyMutation = useVerifyAliasMutation();
  const unverifyMutation = useUnverifyAliasMutation();
  const deleteAliasMutation = useDeleteAliasMutation();
  const updateStatusMutation = useUpdateTermStatusMutation();

  const terms = termsQuery.data?.terms ?? [];
  const total = termsQuery.data?.total ?? terms.length;

  const domainOptions = useMemo(() => {
    const set = new Set<string>(domains);
    for (const t of terms) {
      if (t.domain_tag) set.add(t.domain_tag);
    }
    return Array.from(set);
  }, [domains, terms]);

  function toggleExpanded(termId: number) {
    setExpandedTermIds((prev) => {
      const next = new Set(prev);
      if (next.has(termId)) {
        next.delete(termId);
      } else {
        next.add(termId);
      }
      return next;
    });
  }

  async function handleStatusSelectChange(term: GlossaryTerm, nextStatus: TermStatus) {
    if (nextStatus === term.status) return;
    if (nextStatus === 'deprecated') {
      setPendingDeprecateTerm(term);
      return;
    }
    try {
      await updateStatusMutation.mutateAsync({ termId: term.id, status: nextStatus });
      const label = TERM_STATUS_META[nextStatus]?.label ?? nextStatus;
      pushToast({
        variant: 'success',
        title: `已將「${term.canonical_term}」狀態變更為${label}`,
      });
    } catch {
      // 全域 ApiWiring 已透過 toast 顯示後端 detail
    }
  }

  async function handleConfirmDeprecate() {
    if (!pendingDeprecateTerm) return;
    const target = pendingDeprecateTerm;
    try {
      await updateStatusMutation.mutateAsync({ termId: target.id, status: 'deprecated' });
      pushToast({
        variant: 'success',
        title: `已廢棄標準詞「${target.canonical_term}」`,
      });
      setPendingDeprecateTerm(null);
    } catch {
      // 全域 ApiWiring 已透過 toast 顯示後端 detail
    }
  }

  async function handleVerifyAlias(term: GlossaryTerm, aliasText: string) {
    try {
      await verifyMutation.mutateAsync({ termId: term.id, aliasText });
      pushToast({ variant: 'success', title: `已核准別名「${aliasText}」` });
    } catch {
      // 由全域錯誤處理顯示 toast
    }
  }

  async function handleUnverifyAlias(term: GlossaryTerm, aliasText: string) {
    try {
      await unverifyMutation.mutateAsync({ termId: term.id, aliasText });
      pushToast({ variant: 'info', title: `已取消驗證別名「${aliasText}」` });
    } catch {
      // 由全域錯誤處理顯示 toast
    }
  }

  async function handleConfirmDeleteAlias() {
    if (!pendingDeleteAlias) return;
    const target = pendingDeleteAlias;
    try {
      await deleteAliasMutation.mutateAsync(target.id);
      pushToast({ variant: 'info', title: `已刪除別名「${target.text}」` });
      setPendingDeleteAlias(null);
    } catch {
      // 由全域錯誤處理顯示 toast
    }
  }

  const aliasMutating =
    verifyMutation.isPending || unverifyMutation.isPending || deleteAliasMutation.isPending;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative w-64">
            <Search
              className="w-4 h-4 text-text-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
              aria-hidden="true"
            />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="搜尋標準詞或別名…"
              aria-label="搜尋標準詞或別名"
              className="w-full h-8 pl-8 pr-3 rounded-md bg-canvas border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </div>

          <select
            aria-label="篩選狀態"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
          >
            <option value="">全部狀態</option>
            <option value="active">啟用中</option>
            <option value="candidate">候選</option>
            <option value="deprecated">已廢棄</option>
          </select>

          <select
            aria-label="篩選領域"
            value={domainFilter}
            onChange={(e) => setDomainFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
          >
            <option value="">全部領域</option>
            {domainOptions.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>

          <select
            aria-label="篩選語言"
            value={languageFilter}
            onChange={(e) => setLanguageFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
          >
            <option value="zh">zh（繁體中文）</option>
            <option value="en">en（英文）</option>
            <option value="ja">ja（日文）</option>
          </select>
        </div>

        <span className="text-ui-xs text-text-muted tabular-nums">共 {total} 筆標準詞</span>
      </div>

      {termsQuery.isLoading ? (
        <div className="rounded-md bg-surface border border-border p-8 flex justify-center">
          <Spinner label="載入標準詞清單…" />
        </div>
      ) : termsQuery.isError ? (
        <EmptyState
          title="無法載入詞庫標準詞"
          description="請確認後端詞庫設定是否正確，或稍後重試。"
          action={
            <Button variant="secondary" onClick={() => void termsQuery.refetch()}>
              重新載入
            </Button>
          }
        />
      ) : terms.length === 0 ? (
        <EmptyState
          title="目前沒有符合條件的標準詞"
          description="可調整搜尋與篩選條件，或新增一筆標準詞。"
          action={
            <Button variant="primary" onClick={onOpenCreateModal}>
              新增標準詞
            </Button>
          }
        />
      ) : (
        <div className="rounded-md bg-surface border border-border overflow-hidden">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                <th className="py-2.5 px-4 font-medium">標準詞</th>
                <th className="py-2.5 px-4 font-medium">領域</th>
                <th className="py-2.5 px-4 font-medium">狀態</th>
                <th className="py-2.5 px-4 font-medium">別名（已驗證／總數）</th>
                <th className="py-2.5 px-4 font-medium">命中次數</th>
                <th className="py-2.5 px-4 font-medium text-right">狀態管理</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border text-ui-base">
              {terms.map((term) => {
                const isExpanded = expandedTermIds.has(term.id);
                const verifiedCount = term.aliases.filter((a) => a.is_verified).length;
                const statusMeta = TERM_STATUS_META[term.status] ?? {
                  label: term.status,
                  tone: 'neutral' as const,
                };
                const isDeprecated = term.status === 'deprecated';

                return (
                  <Fragment key={term.id}>
                    <tr className="hover:bg-surface-hover transition-colors">
                      <td className="py-2.5 px-4">
                        <div className="flex items-start gap-2">
                          <button
                            type="button"
                            onClick={() => toggleExpanded(term.id)}
                            aria-expanded={isExpanded}
                            aria-label={`${isExpanded ? '收合' : '展開'} ${term.canonical_term} 別名明細`}
                            className="mt-0.5 w-6 h-6 rounded flex items-center justify-center text-text-muted hover:text-text-main hover:bg-surface-elevated shrink-0"
                          >
                            {isExpanded ? (
                              <ChevronDown className="w-4 h-4" aria-hidden="true" />
                            ) : (
                              <ChevronRight className="w-4 h-4" aria-hidden="true" />
                            )}
                          </button>
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => toggleExpanded(term.id)}
                                className="font-mono text-ui-md font-semibold text-text-main hover:text-primary-accent text-left"
                              >
                                {term.canonical_term}
                              </button>
                              <span className="text-ui-xs font-mono text-text-muted">
                                {term.language}
                              </span>
                            </div>
                            {term.description ? (
                              <p className="text-ui-xs text-text-muted mt-0.5 break-words">
                                {term.description}
                              </p>
                            ) : null}
                          </div>
                        </div>
                      </td>
                      <td className="py-2.5 px-4 text-ui-sm text-text-muted">
                        {term.domain_tag || '—'}
                      </td>
                      <td className="py-2.5 px-4">
                        <Badge tone={statusMeta.tone} dot>
                          {statusMeta.label}
                        </Badge>
                      </td>
                      <td className="py-2.5 px-4 font-mono text-ui-sm tabular-nums text-text-main">
                        {verifiedCount} / {term.aliases.length}
                      </td>
                      <td className="py-2.5 px-4 font-mono text-ui-sm tabular-nums text-text-main">
                        {term.hit_count}
                      </td>
                      <td className="py-2.5 px-4 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-2">
                          {term.status === 'candidate' ? (
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={updateStatusMutation.isPending}
                              onClick={() => void handleStatusSelectChange(term, 'active')}
                            >
                              升格啟用
                            </Button>
                          ) : null}
                          <select
                            aria-label={`變更 ${term.canonical_term} 狀態`}
                            value={term.status}
                            disabled={isDeprecated || updateStatusMutation.isPending}
                            title={isDeprecated ? '已廢棄的標準詞不可復原' : undefined}
                            onChange={(e) =>
                              void handleStatusSelectChange(term, e.target.value as TermStatus)
                            }
                            className="h-7 px-2 rounded-md bg-canvas border border-border text-ui-xs text-text-main disabled:opacity-50 disabled:cursor-not-allowed focus:border-primary focus:ring-2 focus:ring-primary/30"
                          >
                            <option value="active">啟用中</option>
                            <option value="candidate">候選</option>
                            <option value="deprecated">廢棄</option>
                          </select>
                        </div>
                      </td>
                    </tr>

                    {isExpanded ? (
                      <tr className="bg-surface-elevated/35">
                        <td colSpan={6} className="px-6 py-3 border-t border-border/60">
                          <div className="text-ui-xs font-medium text-text-muted mb-2">
                            「{term.canonical_term}」別名明細（共 {term.aliases.length} 筆）
                          </div>

                          {term.aliases.length === 0 ? (
                            <p className="text-ui-sm text-text-muted py-1">
                              尚無誤聽別名，可在下方新增。
                            </p>
                          ) : (
                            <div className="rounded border border-border bg-canvas/70 overflow-hidden">
                              <table className="w-full text-left border-collapse">
                                <thead>
                                  <tr className="border-b border-border bg-surface-elevated/50 text-ui-xs text-text-muted">
                                    <th className="py-1.5 px-3 font-medium">誤聽別名</th>
                                    <th className="py-1.5 px-3 font-medium">來源</th>
                                    <th className="py-1.5 px-3 font-medium">出現次數</th>
                                    <th className="py-1.5 px-3 font-medium">信心</th>
                                    <th className="py-1.5 px-3 font-medium">建立者</th>
                                    <th className="py-1.5 px-3 font-medium">驗證狀態</th>
                                    <th className="py-1.5 px-3 font-medium text-right">操作</th>
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-border/70 text-ui-sm">
                                  {term.aliases.map((alias) => (
                                    <tr key={alias.id} className="hover:bg-surface-hover/50">
                                      <td className="py-1.5 px-3 font-mono text-text-main">
                                        {alias.alias_text}
                                      </td>
                                      <td className="py-1.5 px-3 font-mono text-ui-xs text-text-muted">
                                        {alias.source}
                                      </td>
                                      <td className="py-1.5 px-3 font-mono tabular-nums text-text-main">
                                        {alias.occurrence_count}
                                      </td>
                                      <td className="py-1.5 px-3 font-mono tabular-nums text-text-main">
                                        {alias.confidence_score.toFixed(2)}
                                      </td>
                                      <td className="py-1.5 px-3 font-mono text-ui-xs text-text-muted">
                                        {alias.created_by}
                                      </td>
                                      <td className="py-1.5 px-3">
                                        {alias.is_verified ? (
                                          <Badge tone="success">已驗證</Badge>
                                        ) : (
                                          <Badge tone="warning">待審</Badge>
                                        )}
                                      </td>
                                      <td className="py-1.5 px-3 text-right whitespace-nowrap">
                                        <div className="inline-flex items-center gap-1.5">
                                          {alias.is_verified ? (
                                            <Button
                                              size="sm"
                                              variant="secondary"
                                              disabled={aliasMutating}
                                              onClick={() =>
                                                void handleUnverifyAlias(term, alias.alias_text)
                                              }
                                            >
                                              取消驗證
                                            </Button>
                                          ) : (
                                            <Button
                                              size="sm"
                                              variant="secondary"
                                              disabled={aliasMutating}
                                              onClick={() =>
                                                void handleVerifyAlias(term, alias.alias_text)
                                              }
                                            >
                                              核准
                                            </Button>
                                          )}
                                          <Button
                                            size="sm"
                                            variant="danger"
                                            disabled={aliasMutating}
                                            aria-label={`刪除別名 ${alias.alias_text}`}
                                            onClick={() =>
                                              setPendingDeleteAlias({
                                                id: alias.id,
                                                text: alias.alias_text,
                                              })
                                            }
                                          >
                                            <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                                            <span>刪除</span>
                                          </Button>
                                        </div>
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}

                          <AddAliasRowForm term={term} />
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={pendingDeprecateTerm !== null}
        title={
          pendingDeprecateTerm
            ? `確認廢棄標準詞「${pendingDeprecateTerm.canonical_term}」`
            : '確認廢棄標準詞'
        }
        description="廢棄後不可復原，此標準詞將不再用於規則替換與事前注入。確定要變更為已廢棄嗎？"
        confirmLabel="確認廢棄"
        danger
        busy={updateStatusMutation.isPending}
        onConfirm={() => void handleConfirmDeprecate()}
        onCancel={() => setPendingDeprecateTerm(null)}
      />

      <ConfirmDialog
        open={pendingDeleteAlias !== null}
        title={
          pendingDeleteAlias ? `確認刪除別名「${pendingDeleteAlias.text}」` : '確認刪除別名'
        }
        description="刪除後不可復原，此別名將不再用於規則替換與事前注入。確定要刪除嗎？"
        confirmLabel="確認刪除"
        danger
        busy={deleteAliasMutation.isPending}
        onConfirm={() => void handleConfirmDeleteAlias()}
        onCancel={() => setPendingDeleteAlias(null)}
      />
    </div>
  );
}
