import { useEffect, useId, useState } from 'react';
import { AlertTriangle, Plus } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { EmptyState } from '../ui/EmptyState';
import { Modal } from '../ui/Modal';
import { Spinner } from '../ui/Spinner';
import { CreateDomainModal, EditDomainModal } from './CreateDomainModal';
import {
  useDeleteGlossaryDomainMutation,
  useGlossaryDomainsQuery,
  type GlossaryDomain,
} from './api';

interface DeleteDomainDialogProps {
  domain: GlossaryDomain | null;
  allDomains: GlossaryDomain[];
  onClose: () => void;
}

function DeleteDomainDialog({ domain, allDomains, onClose }: DeleteDomainDialogProps) {
  const { pushToast } = useToast();
  const deleteMutation = useDeleteGlossaryDomainMutation();
  const migrateRadioId = useId();
  const deleteRadioId = useId();
  const targetSelectId = useId();

  const otherDomains = domain ? allDomains.filter((d) => d.name !== domain.name) : [];
  const hasTerms = (domain?.term_count ?? 0) > 0;
  const canMigrate = hasTerms && otherDomains.length > 0;

  const [mode, setMode] = useState<'migrate' | 'delete_terms'>(() =>
    canMigrate ? 'migrate' : 'delete_terms',
  );
  const [targetDomain, setTargetDomain] = useState(() => otherDomains[0]?.name ?? '');
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    if (!domain) return;
    const others = allDomains.filter((d) => d.name !== domain.name);
    const shouldMigrate = domain.term_count > 0 && others.length > 0;
    setMode(shouldMigrate ? 'migrate' : 'delete_terms');
    setTargetDomain((prev) => (prev && others.some((d) => d.name === prev) ? prev : others[0]?.name ?? ''));
    setServerError(null);
  }, [domain, allDomains]);

  async function handleConfirm() {
    if (!domain || deleteMutation.isPending) return;
    if (mode === 'migrate' && !targetDomain) {
      setServerError('請選擇要轉移的目標領域');
      return;
    }

    setServerError(null);
    try {
      const res = await deleteMutation.mutateAsync({
        name: domain.name,
        mode,
        target_domain: mode === 'migrate' ? targetDomain : undefined,
      });
      pushToast({
        variant: 'info',
        title:
          res.mode === 'migrate' && res.target_domain
            ? `已將「${domain.name}」的標準詞轉移至「${res.target_domain}」並刪除原領域`
            : `已刪除領域「${domain.name}」`,
      });
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        setServerError(err.detail);
      } else {
        setServerError('刪除領域失敗，請稍後再試');
      }
    }
  }

  return (
    <Modal
      open={domain !== null}
      onClose={onClose}
      title={domain ? `確認刪除領域「${domain.name}」` : '確認刪除領域'}
      maxWidthClass="max-w-lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={deleteMutation.isPending} autoFocus>
            取消
          </Button>
          <Button
            variant="danger-solid"
            onClick={() => void handleConfirm()}
            disabled={deleteMutation.isPending}
          >
            {deleteMutation.isPending ? '處理中…' : '確認刪除'}
          </Button>
        </>
      }
    >
      {domain ? (
        <div className="flex flex-col gap-3.5 text-ui-sm text-text-main">
          <div className="rounded-md bg-surface border border-border px-3.5 py-2.5 flex flex-col gap-1">
            <div>
              受影響範圍：
              <span className="font-mono font-semibold tabular-nums">
                {domain.term_count} 筆標準詞
              </span>
              與
              <span className="font-mono font-semibold tabular-nums">
                {domain.alias_count} 筆誤聽別名
              </span>
              。
            </div>
            {domain.is_default ? (
              <div className="text-ui-xs text-text-muted">
                此領域目前為系統預設領域，刪除後將一併調整預設指向。
              </div>
            ) : null}
          </div>

          {!hasTerms ? (
            <p className="text-text-muted leading-relaxed">
              此領域目前沒有任何標準詞，刪除後將同步清除殘留的觀察記錄與指向此領域的預設設定（若有）。
            </p>
          ) : canMigrate ? (
            <fieldset className="flex flex-col gap-2.5">
              <legend className="text-ui-xs font-medium text-text-muted mb-1">
                請選擇此領域內標準詞與誤聽別名的處理方式
              </legend>

              <div className="rounded-md border border-border bg-canvas p-3 flex items-start gap-2.5">
                <input
                  id={migrateRadioId}
                  type="radio"
                  name="delete-domain-mode"
                  value="migrate"
                  checked={mode === 'migrate'}
                  onChange={() => {
                    setMode('migrate');
                    setServerError(null);
                  }}
                  className="mt-0.5 text-primary focus:ring-primary cursor-pointer"
                />
                <div className="flex-1 flex flex-col gap-2">
                  <label htmlFor={migrateRadioId} className="flex flex-col gap-0.5 cursor-pointer">
                    <span className="font-medium text-text-main">
                      將標準詞轉移至其他領域（建議）
                    </span>
                    <span className="text-ui-xs text-text-muted">
                      遇同名標準詞將自動合併誤聽別名並保留較高驗證狀態，不會遺失資料。
                    </span>
                  </label>
                  {mode === 'migrate' ? (
                    <div className="flex flex-col gap-1 pt-0.5">
                      <label htmlFor={targetSelectId} className="text-ui-xs text-text-muted">
                        轉移目標領域
                      </label>
                      <select
                        id={targetSelectId}
                        value={targetDomain}
                        onChange={(e) => {
                          setTargetDomain(e.target.value);
                          setServerError(null);
                        }}
                        className="h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
                      >
                        {otherDomains.map((d) => (
                          <option key={d.name} value={d.name}>
                            {d.name}
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="rounded-md border border-border bg-canvas p-3 flex items-start gap-2.5">
                <input
                  id={deleteRadioId}
                  type="radio"
                  name="delete-domain-mode"
                  value="delete_terms"
                  checked={mode === 'delete_terms'}
                  onChange={() => {
                    setMode('delete_terms');
                    setServerError(null);
                  }}
                  className="mt-0.5 text-danger focus:ring-danger cursor-pointer"
                />
                <label htmlFor={deleteRadioId} className="flex-1 flex flex-col gap-1 cursor-pointer">
                  <span className="font-medium text-danger">
                    連同標準詞與所有誤聽別名一併刪除
                  </span>
                  <span className="text-ui-xs text-text-muted">
                    此操作不可復原，將永久清除詞庫與待審觀察記錄（已完成之歷史任務仍保留原領域紀錄）。
                  </span>
                </label>
              </div>
            </fieldset>
          ) : (
            <div className="rounded-md bg-danger-soft/60 border border-danger/40 px-3.5 py-2.5 flex items-start gap-2 text-danger">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <div className="flex flex-col gap-1">
                <span className="font-medium">目前沒有其他可轉移的目標領域</span>
                <span className="text-ui-xs text-text-main">
                  確認後將連同該領域下的所有標準詞與誤聽別名一併刪除（不可復原；已完成之歷史任務仍保留原領域紀錄）。
                </span>
              </div>
            </div>
          )}

          {serverError ? (
            <div
              role="alert"
              className="rounded-md bg-danger-soft border border-danger/40 px-3.5 py-2.5 text-ui-sm text-danger"
            >
              {serverError}
            </div>
          ) : null}
        </div>
      ) : null}
    </Modal>
  );
}

export function DomainsTab() {
  const domainsQuery = useGlossaryDomainsQuery();
  const [createOpen, setCreateOpen] = useState(false);
  const [editingDomain, setEditingDomain] = useState<GlossaryDomain | null>(null);
  const [deletingDomain, setDeletingDomain] = useState<GlossaryDomain | null>(null);

  const domains = domainsQuery.data?.domains ?? [];
  const defaultDomain = domainsQuery.data?.default_domain ?? '';

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3 text-ui-xs text-text-muted">
          <span className="tabular-nums">共 {domains.length} 個領域</span>
          {defaultDomain ? (
            <span>
              目前預設：<span className="font-medium text-text-main">{defaultDomain}</span>
            </span>
          ) : null}
        </div>

        {domains.length > 0 ? (
          <Button variant="primary" size="md" onClick={() => setCreateOpen(true)}>
            <Plus className="w-4 h-4" aria-hidden="true" />
            <span>新增領域</span>
          </Button>
        ) : null}
      </div>

      {domainsQuery.isLoading ? (
        <div className="rounded-md bg-surface border border-border p-8 flex justify-center">
          <Spinner label="載入領域清單…" />
        </div>
      ) : domainsQuery.isError ? (
        <EmptyState
          title="無法載入領域清單"
          description="請確認後端詞庫設定是否正確，或稍後重試。"
          action={
            <Button variant="secondary" onClick={() => void domainsQuery.refetch()}>
              重新載入
            </Button>
          }
        />
      ) : domains.length === 0 ? (
        <EmptyState
          title="尚未建立任何領域"
          description="建立領域後即可預先分類管理標準詞與誤聽別名，無須等到會議開始。"
          action={
            <Button variant="primary" onClick={() => setCreateOpen(true)}>
              <Plus className="w-4 h-4" aria-hidden="true" />
              <span>新增領域</span>
            </Button>
          }
        />
      ) : (
        <div className="rounded-md bg-surface border border-border overflow-hidden">
          <table className="w-full text-left border-collapse" aria-label="領域管理列表">
            <thead>
              <tr className="border-b border-border bg-surface-elevated/60 text-ui-xs text-text-muted">
                <th scope="col" className="py-2.5 px-4 font-medium">
                  領域名稱
                </th>
                <th scope="col" className="py-2.5 px-4 font-medium">
                  說明
                </th>
                <th scope="col" className="py-2.5 px-4 font-medium">
                  標準詞（啟用／總數）
                </th>
                <th scope="col" className="py-2.5 px-4 font-medium">
                  別名（已驗證／總數）
                </th>
                <th scope="col" className="py-2.5 px-4 font-medium text-right">
                  操作
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border text-ui-base">
              {domains.map((dom) => (
                <tr key={dom.name} className="hover:bg-surface-hover transition-colors">
                  <td className="py-2.5 px-4">
                    <div className="inline-flex items-center gap-2 flex-wrap">
                      <span className="font-medium text-text-main">{dom.name}</span>
                      {dom.is_default ? (
                        <Badge tone="primary" dot>
                          目前預設
                        </Badge>
                      ) : null}
                    </div>
                  </td>
                  <td className="py-2.5 px-4 text-ui-sm text-text-muted break-words max-w-md">
                    {dom.description || '—'}
                  </td>
                  <td className="py-2.5 px-4 font-mono text-ui-sm tabular-nums text-text-main">
                    {dom.active_term_count} / {dom.term_count}
                  </td>
                  <td className="py-2.5 px-4 font-mono text-ui-sm tabular-nums text-text-main">
                    {dom.verified_alias_count} / {dom.alias_count}
                  </td>
                  <td className="py-2.5 px-4 text-right whitespace-nowrap">
                    <div className="inline-flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        aria-label={`編輯領域 ${dom.name}`}
                        onClick={() => setEditingDomain(dom)}
                      >
                        編輯
                      </Button>
                      <Button
                        size="sm"
                        variant="danger"
                        aria-label={`刪除領域 ${dom.name}`}
                        onClick={() => setDeletingDomain(dom)}
                      >
                        刪除
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <CreateDomainModal open={createOpen} onClose={() => setCreateOpen(false)} />
      <EditDomainModal domain={editingDomain} onClose={() => setEditingDomain(null)} />
      <DeleteDomainDialog
        domain={deletingDomain}
        allDomains={domains}
        onClose={() => setDeletingDomain(null)}
      />
    </div>
  );
}
