import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowRight, Search } from 'lucide-react';
import { useToast } from '../../context/ToastContext';
import { Button } from '../ui/Button';
import { EmptyState } from '../ui/EmptyState';
import { Spinner } from '../ui/Spinner';
import {
  ALIAS_SOURCE_OPTIONS,
  flattenPendingAliases,
  useDeleteAliasMutation,
  useGlossaryTermsQuery,
  useVerifyAliasMutation,
  type PendingAliasRow,
} from './api';

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (target.isContentEditable) return true;
  return Boolean(target.closest('[contenteditable="true"]'));
}

function getConfidenceClass(score: number): string {
  if (score >= 0.9) return 'text-success font-semibold';
  if (score >= 0.75) return 'text-amber-text';
  return 'text-text-muted';
}

interface PendingAliasesTabProps {
  modalOpen?: boolean;
}

export function PendingAliasesTab({ modalOpen = false }: PendingAliasesTabProps) {
  const { pushToast } = useToast();
  const [searchQuery, setSearchQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [focusedIndex, setFocusedIndex] = useState(0);

  const pendingQuery = useGlossaryTermsQuery({ pending: true });
  const verifyMutation = useVerifyAliasMutation();
  const deleteAliasMutation = useDeleteAliasMutation();

  const allPendingRows = useMemo(
    () => flattenPendingAliases(pendingQuery.data?.terms ?? []),
    [pendingQuery.data],
  );

  const sourceOptions = useMemo(() => {
    const set = new Set<string>(ALIAS_SOURCE_OPTIONS);
    for (const row of allPendingRows) {
      if (row.alias.source) set.add(row.alias.source);
    }
    return Array.from(set);
  }, [allPendingRows]);

  const filteredRows = useMemo(() => {
    const needle = searchQuery.trim().toLowerCase();
    return allPendingRows.filter((row) => {
      if (sourceFilter && row.alias.source !== sourceFilter) return false;
      if (!needle) return true;
      return (
        row.alias.alias_text.toLowerCase().includes(needle) ||
        row.term.canonical_term.toLowerCase().includes(needle)
      );
    });
  }, [allPendingRows, searchQuery, sourceFilter]);

  const safeFocusedIndex =
    filteredRows.length === 0 ? 0 : Math.min(focusedIndex, filteredRows.length - 1);

  useEffect(() => {
    if (focusedIndex !== safeFocusedIndex) {
      setFocusedIndex(safeFocusedIndex);
    }
  }, [focusedIndex, safeFocusedIndex]);

  const isMutating = verifyMutation.isPending || deleteAliasMutation.isPending;

  const handleApprove = useCallback(
    async (row: PendingAliasRow) => {
      if (verifyMutation.isPending || deleteAliasMutation.isPending) return;
      try {
        await verifyMutation.mutateAsync({
          termId: row.term.id,
          aliasText: row.alias.alias_text,
        });
        pushToast({
          variant: 'success',
          title: `已核准「${row.alias.alias_text}」→「${row.term.canonical_term}」`,
        });
      } catch {
        // 由全域錯誤處理顯示 toast
      }
    },
    [verifyMutation, deleteAliasMutation.isPending, pushToast],
  );

  const handleReject = useCallback(
    async (row: PendingAliasRow) => {
      if (verifyMutation.isPending || deleteAliasMutation.isPending) return;
      try {
        await deleteAliasMutation.mutateAsync(row.alias.id);
        pushToast({
          variant: 'info',
          title: `已駁回並刪除「${row.alias.alias_text}」`,
        });
      } catch {
        // 由全域錯誤處理顯示 toast
      }
    },
    [verifyMutation.isPending, deleteAliasMutation, pushToast],
  );

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (modalOpen) return;
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      if (document.querySelector('dialog[open]')) return;
      if (isEditableTarget(e.target) || isEditableTarget(document.activeElement)) return;
      if (filteredRows.length === 0) return;

      const key = e.key.toLowerCase();
      if (key === 'j') {
        e.preventDefault();
        setFocusedIndex((prev) => Math.min(prev + 1, filteredRows.length - 1));
      } else if (key === 'k') {
        e.preventDefault();
        setFocusedIndex((prev) => Math.max(prev - 1, 0));
      } else if (key === 'a') {
        e.preventDefault();
        const current = filteredRows[safeFocusedIndex];
        if (current && !isMutating) {
          void handleApprove(current);
        }
      } else if (key === 'r') {
        e.preventDefault();
        const current = filteredRows[safeFocusedIndex];
        if (current && !isMutating) {
          void handleReject(current);
        }
      }
    }

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [modalOpen, filteredRows, safeFocusedIndex, isMutating, handleApprove, handleReject]);

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      <div className="flex-1 p-5 flex flex-col gap-4 overflow-y-auto">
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
              onChange={(e) => {
                setSearchQuery(e.target.value);
                setFocusedIndex(0);
              }}
              placeholder="搜尋別名或標準詞…"
              aria-label="搜尋待審別名或標準詞"
              className="w-full h-8 pl-8 pr-3 rounded-md bg-canvas border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </div>

          <select
            aria-label="篩選來源"
            value={sourceFilter}
            onChange={(e) => {
              setSourceFilter(e.target.value);
              setFocusedIndex(0);
            }}
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
          >
            <option value="">全部來源</option>
            {sourceOptions.map((src) => (
              <option key={src} value={src}>
                {src}
              </option>
            ))}
          </select>
        </div>

        <span className="text-ui-xs text-text-muted tabular-nums">
          依信心由高至低排序 · 共 {filteredRows.length} 筆待審
        </span>
      </div>

      {pendingQuery.isLoading ? (
        <div className="rounded-md bg-surface border border-border p-8 flex justify-center">
          <Spinner label="載入待審別名…" />
        </div>
      ) : pendingQuery.isError ? (
        <EmptyState
          title="無法載入待審別名"
          description="請確認後端詞庫連線設定或稍後重試。"
          action={
            <Button variant="secondary" onClick={() => void pendingQuery.refetch()}>
              重新載入
            </Button>
          }
        />
      ) : filteredRows.length === 0 ? (
        <EmptyState
          title="目前沒有待審別名"
          description={
            allPendingRows.length > 0
              ? '找不到符合搜尋或來源條件的待審別名。'
              : '所有誤聽別名皆已審核完成。'
          }
        />
      ) : (
        <div className="rounded-md bg-surface border border-border overflow-hidden">
          <table className="w-full text-left border-collapse" aria-label="待審別名列表">
            <thead>
              <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                <th className="py-2.5 px-4 font-medium">別名 → 標準詞</th>
                <th className="py-2.5 px-4 font-medium">來源</th>
                <th className="py-2.5 px-4 font-medium">出現次數</th>
                <th className="py-2.5 px-4 font-medium">信心</th>
                <th className="py-2.5 px-4 font-medium text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border text-ui-base">
              {filteredRows.map((row, idx) => {
                const isFocused = idx === safeFocusedIndex;
                return (
                  <tr
                    key={row.alias.id}
                    data-focused={isFocused ? 'true' : 'false'}
                    aria-selected={isFocused}
                    onClick={() => setFocusedIndex(idx)}
                    className={
                      isFocused
                        ? 'bg-primary-soft ring-1 ring-inset ring-primary-accent/50 border-l-2 border-l-primary-accent transition-colors cursor-pointer'
                        : 'hover:bg-surface-hover transition-colors cursor-pointer'
                    }
                  >
                    <td className="py-2.5 px-4">
                      <div className="flex items-center gap-2 font-mono text-ui-sm">
                        <span className="text-text-muted">{row.alias.alias_text}</span>
                        <ArrowRight
                          className={`w-3.5 h-3.5 shrink-0 ${
                            isFocused ? 'text-primary-accent' : 'text-text-muted'
                          }`}
                          aria-hidden="true"
                        />
                        <span
                          className={
                            isFocused
                              ? 'text-amber-text font-semibold bg-amber-bg px-1.5 py-0.5 rounded border-b border-amber-line'
                              : 'text-text-main font-medium'
                          }
                        >
                          {row.term.canonical_term}
                        </span>
                      </div>
                    </td>
                    <td className="py-2.5 px-4 font-mono text-ui-xs text-text-muted">
                      {row.alias.source}
                    </td>
                    <td className="py-2.5 px-4 font-mono text-ui-sm text-text-main tabular-nums">
                      {row.alias.occurrence_count}
                    </td>
                    <td
                      className={`py-2.5 px-4 font-mono text-ui-sm tabular-nums ${getConfidenceClass(
                        row.alias.confidence_score,
                      )}`}
                    >
                      {row.alias.confidence_score.toFixed(2)}
                    </td>
                    <td className="py-2.5 px-4 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={isMutating}
                          aria-label={`核准 ${row.alias.alias_text}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            setFocusedIndex(idx);
                            void handleApprove(row);
                          }}
                          className={`h-7 px-2.5 rounded-md text-ui-xs font-medium disabled:opacity-50 border transition-colors ${
                            isFocused
                              ? 'bg-success-soft text-success border-success/40 hover:bg-success hover:text-on-primary'
                              : 'bg-surface-elevated text-text-main border-border hover:border-success/40 hover:text-success'
                          }`}
                        >
                          核准
                        </button>
                        <button
                          type="button"
                          disabled={isMutating}
                          aria-label={`駁回 ${row.alias.alias_text}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            setFocusedIndex(idx);
                            void handleReject(row);
                          }}
                          className={`h-7 px-2.5 rounded-md text-ui-xs font-medium disabled:opacity-50 border transition-colors ${
                            isFocused
                              ? 'bg-danger-soft text-danger border-danger/40 hover:bg-danger hover:text-on-primary'
                              : 'bg-surface-elevated text-text-main border-border hover:border-danger/40 hover:text-danger'
                          }`}
                        >
                          駁回
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      </div>
      <footer
        aria-label="快捷鍵說明"
        className="shrink-0 h-8 border-t border-border bg-surface px-4 flex items-center justify-between gap-2 text-ui-xs text-text-muted"
      >
        <div className="flex items-center gap-4">
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded font-mono text-[10px] text-text-main">
              J
            </kbd>
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded font-mono text-[10px] text-text-main">
              K
            </kbd>
            <span>移動焦點列</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded font-mono text-[10px] text-text-main">
              A
            </kbd>
            <span>核准</span>
          </span>
          <span className="inline-flex items-center gap-1">
            <kbd className="px-1.5 py-0.5 bg-canvas border border-border rounded font-mono text-[10px] text-text-main">
              R
            </kbd>
            <span>駁回</span>
          </span>
        </div>
        <span className="tabular-nums">
          {filteredRows.length > 0
            ? `目前焦點：第 ${safeFocusedIndex + 1}／${filteredRows.length} 筆`
            : '無焦點項目'}
        </span>
      </footer>
    </div>
  );
}
