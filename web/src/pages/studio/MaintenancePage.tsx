import { useState, type FormEvent } from 'react';
import { AlertTriangle, Eye, Trash2 } from 'lucide-react';
import {
  ALIAS_SOURCE_OPTIONS,
  useRevokeAliasesMutation,
  type RevokeAliasesResponse,
} from '../../components/glossary/api';
import { Button } from '../../components/ui/Button';
import { ConfirmDialog } from '../../components/ui/ConfirmDialog';
import { EmptyState } from '../../components/ui/EmptyState';
import { Spinner } from '../../components/ui/Spinner';
import { useToast } from '../../context/ToastContext';

export function MaintenancePage() {
  const { pushToast } = useToast();
  const revokeMutation = useRevokeAliasesMutation();

  const [createdBy, setCreatedBy] = useState('');
  const [since, setSince] = useState('');
  const [source, setSource] = useState<string>('llm_auto');
  const [formError, setFormError] = useState<string | null>(null);

  const [previewResult, setPreviewResult] = useState<RevokeAliasesResponse | null>(null);
  const [lastExecutedResult, setLastExecutedResult] = useState<RevokeAliasesResponse | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);

  function resetPreviewOnConditionChange() {
    setPreviewResult(null);
    setLastExecutedResult(null);
    if (formError) setFormError(null);
  }

  function buildPayload(dryRun: boolean) {
    return {
      created_by: createdBy.trim(),
      since: since.trim() ? since.trim() : null,
      source,
      dry_run: dryRun,
    };
  }

  async function handlePreviewSubmit(e: FormEvent) {
    e.preventDefault();
    if (!createdBy.trim()) {
      setFormError('請輸入建立者（例如 llm_pipeline）');
      return;
    }

    setFormError(null);
    setLastExecutedResult(null);
    try {
      const res = await revokeMutation.mutateAsync(buildPayload(true));
      setPreviewResult(res);
    } catch {
      setPreviewResult(null);
    }
  }

  async function handleConfirmExecute() {
    if (!previewResult || previewResult.affected_count <= 0) return;

    try {
      const res = await revokeMutation.mutateAsync(buildPayload(false));
      setConfirmOpen(false);
      setPreviewResult(null);
      setLastExecutedResult(res);
      pushToast({
        variant: 'success',
        title: `已完成批次撤銷，共刪除 ${res.deleted} 筆別名`,
      });
    } catch {
      // 全域 ApiWiring 已透過 toast 顯示後端 detail
    }
  }

  const canExecute =
    previewResult !== null &&
    previewResult.affected_count > 0 &&
    !revokeMutation.isPending;

  return (
    <div className="min-h-full flex flex-col">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <h1 className="font-headline text-page-title text-text-main">維護</h1>
          <span className="text-ui-xs text-text-muted">批次撤銷誤學別名</span>
        </div>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4">
        <section
          aria-label="撤銷條件設定"
          className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-ui-md font-semibold text-text-main">篩選要撤銷的別名</h2>
            <span className="text-ui-xs text-text-muted">
              先試算預覽清單，確認無誤後才可於下方執行
            </span>
          </div>

          <form
            onSubmit={handlePreviewSubmit}
            className="grid grid-cols-1 md:grid-cols-[1fr_1fr_1fr_auto] gap-3 items-end"
          >
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">
                建立者 <span className="text-danger">*</span>
              </span>
              <input
                type="text"
                value={createdBy}
                onChange={(e) => {
                  setCreatedBy(e.target.value);
                  resetPreviewOnConditionChange();
                }}
                placeholder="例如 llm_pipeline"
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">起始時間（選填）</span>
              <input
                type="text"
                value={since}
                onChange={(e) => {
                  setSince(e.target.value);
                  resetPreviewOnConditionChange();
                }}
                placeholder="例如 2026-12-01T00:00:00"
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main tabular-nums placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">來源</span>
              <select
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                  resetPreviewOnConditionChange();
                }}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                {ALIAS_SOURCE_OPTIONS.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </label>

            <Button
              type="submit"
              variant="primary"
              size="md"
              disabled={revokeMutation.isPending}
            >
              <Eye className="w-4 h-4" aria-hidden="true" />
              <span>{revokeMutation.isPending ? '試算中…' : '試算'}</span>
            </Button>
          </form>

          {formError ? (
            <p className="text-ui-xs text-danger" role="alert">
              {formError}
            </p>
          ) : (
            <p className="text-ui-xs text-text-muted">
              起始時間支援 ISO-8601 格式（如 2026-12-01 或 2026-12-01T00:00:00），留空表示不限起始時間。
            </p>
          )}
        </section>

        {lastExecutedResult ? (
          <div
            role="status"
            className="rounded-md bg-success-soft border border-success/40 px-4 py-3 text-ui-sm text-success flex items-center justify-between gap-2"
          >
            <span>
              已完成批次撤銷：共刪除{' '}
              <strong className="font-mono tabular-nums">{lastExecutedResult.deleted}</strong>{' '}
              筆由 <code className="font-mono">{lastExecutedResult.created_by}</code>（來源{' '}
              <code className="font-mono">{lastExecutedResult.source}</code>）建立的別名。
            </span>
          </div>
        ) : null}

        <section
          aria-label="試算預覽清單"
          className="flex-1 min-h-0 rounded-md bg-surface border border-border flex flex-col overflow-hidden"
        >
          <div className="px-4 py-2.5 border-b border-border flex items-center justify-between bg-surface-elevated/40">
            <div className="flex items-center gap-2">
              <h2 className="text-ui-md font-semibold text-text-main">試算結果：將被刪除的別名</h2>
              {previewResult ? (
                <span className="px-2 py-0.5 rounded bg-danger-soft text-danger border border-danger/30 text-ui-xs font-mono tabular-nums">
                  共 {previewResult.affected_count} 筆
                </span>
              ) : null}
            </div>
            {previewResult ? (
              <span className="text-ui-xs text-text-muted tabular-nums">
                預覽顯示 {previewResult.aliases.length} 筆，共 {previewResult.affected_count} 筆
              </span>
            ) : null}
          </div>

          {revokeMutation.isPending && !previewResult ? (
            <div className="p-8 flex justify-center">
              <Spinner label="正在計算受影響別名…" />
            </div>
          ) : !previewResult ? (
            <div className="p-6">
              <EmptyState
                title="尚未進行試算預覽"
                description="請填寫篩選條件並點擊「試算預覽」，系統會先列出將受影響的誤聽別名，確認後才能執行撤銷。"
              />
            </div>
          ) : previewResult.affected_count === 0 ? (
            <div className="p-6">
              <EmptyState
                title="沒有符合條件的誤聽別名"
                description="請調整建立者、起始時間或來源後重新試算。"
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                    <th className="py-2 px-4 font-medium">別名 → 標準詞</th>
                    <th className="py-2 px-4 font-medium">來源</th>
                    <th className="py-2 px-4 font-medium">建立者</th>
                    <th className="py-2 px-4 font-medium">最後出現時間</th>
                    <th className="py-2 px-4 font-medium">狀態</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border text-ui-sm">
                  {previewResult.aliases.map((item) => (
                    <tr key={item.id} className="hover:bg-surface-hover">
                      <td className="py-2 px-4 font-mono text-text-main">
                        <span>{item.alias_text}</span>
                        <span className="text-text-muted mx-1.5">→</span>
                        <span className="text-text-muted">
                          {item.canonical_term ?? `#${item.term_id}`}
                        </span>
                      </td>
                      <td className="py-2 px-4 font-mono text-ui-xs text-text-muted">
                        {item.source}
                      </td>
                      <td className="py-2 px-4 font-mono text-ui-xs text-text-muted">
                        {item.created_by}
                      </td>
                      <td className="py-2 px-4 font-mono text-ui-xs text-text-muted tabular-nums">
                        {item.last_seen_at || '—'}
                      </td>
                      <td className="py-2 px-4 text-ui-xs">
                        {item.is_verified ? (
                          <span className="px-1.5 bg-success-soft text-success rounded">已啟用</span>
                        ) : (
                          <span className="px-1.5 bg-surface-elevated text-text-muted rounded">待審</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

      </div>

      <footer
        aria-label="危險操作區"
        className="shrink-0 border-t border-danger/40 bg-danger-soft/30 px-5 py-3 flex flex-wrap items-center justify-between gap-4"
      >
        <div className="flex items-center gap-2.5">
          <AlertTriangle className="w-4 h-4 text-danger shrink-0" aria-hidden="true" />
          <span className="text-ui-sm font-semibold text-danger">危險操作：永久撤銷誤學別名</span>
          <span className="text-ui-xs text-text-main">
            {previewResult && previewResult.affected_count > 0 ? (
              <>
                執行後將永久刪除上述{' '}
                <span className="font-mono font-semibold tabular-nums">
                  {previewResult.affected_count}
                </span>{' '}
                筆由 <code className="font-mono">{previewResult.source}</code>{' '}
                建立的別名，此動作無法復原。
              </>
            ) : (
              '須先完成試算且確認有受影響別名後，方可執行批次撤銷。'
            )}
          </span>
        </div>

        <Button
          type="button"
          variant="danger-solid"
          size="md"
          disabled={!canExecute}
          onClick={() => setConfirmOpen(true)}
        >
          <Trash2 className="w-4 h-4" aria-hidden="true" />
          <span>
            {previewResult && previewResult.affected_count > 0
              ? `確認撤銷 ${previewResult.affected_count} 筆`
              : '確認撤銷'}
          </span>
        </Button>
      </footer>

      <ConfirmDialog
        open={confirmOpen}
        title="確認批次撤銷誤聽別名"
        description={
          previewResult
            ? `即將永久刪除 ${previewResult.affected_count} 筆別名（建立者：${previewResult.created_by}、來源：${previewResult.source}${
                previewResult.since ? `、起始時間：${previewResult.since}` : ''
              }），此動作無法復原。確定要執行嗎？`
            : ''
        }
        confirmLabel={previewResult ? `確認撤銷 ${previewResult.affected_count} 筆` : '確認撤銷'}
        danger
        busy={revokeMutation.isPending}
        onConfirm={() => void handleConfirmExecute()}
        onCancel={() => setConfirmOpen(false)}
      />
    </div>
  );
}
