import { useMemo, useState } from 'react';
import { Plus } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { CreateTermModal } from '../../components/glossary/CreateTermModal';
import { PendingAliasesTab } from '../../components/glossary/PendingAliasesTab';
import { TermsTab } from '../../components/glossary/TermsTab';
import {
  flattenPendingAliases,
  useGlossaryStatsQuery,
  useGlossaryTermsQuery,
} from '../../components/glossary/api';
import { Button } from '../../components/ui/Button';

type GlossaryTab = 'terms' | 'pending';

export function GlossaryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [createModalOpen, setCreateModalOpen] = useState(false);

  const activeTab: GlossaryTab =
    searchParams.get('tab') === 'pending' ? 'pending' : 'terms';

  const statsQuery = useGlossaryStatsQuery();
  const pendingCountQuery = useGlossaryTermsQuery({ pending: true });

  const domains = statsQuery.data?.domains ?? [];
  const totalTermsCount = statsQuery.data?.total_terms;
  const pendingCount = useMemo(
    () =>
      pendingCountQuery.data
        ? flattenPendingAliases(pendingCountQuery.data.terms).length
        : undefined,
    [pendingCountQuery.data],
  );

  function switchTab(nextTab: GlossaryTab) {
    const nextParams = new URLSearchParams(searchParams);
    if (nextTab === 'pending') {
      nextParams.set('tab', 'pending');
    } else {
      nextParams.delete('tab');
    }
    setSearchParams(nextParams, { replace: true });
  }

  return (
    <div className="min-h-full flex flex-col">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-4 h-full">
          <h1 className="font-headline text-page-title text-text-main">詞庫</h1>
          <div className="flex items-center gap-1 h-full" role="tablist" aria-label="詞庫檢視分頁">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'terms'}
              onClick={() => switchTab('terms')}
              className={`h-full px-3 text-ui-sm inline-flex items-center gap-1.5 border-b-2 transition-colors ${
                activeTab === 'terms'
                  ? 'font-medium text-primary-accent border-primary-accent'
                  : 'text-text-muted hover:text-text-main border-transparent'
              }`}
            >
              <span>標準詞</span>
              {totalTermsCount !== undefined ? (
                <span className="px-1.5 py-0.5 rounded bg-surface-elevated text-text-muted text-ui-xs font-mono tabular-nums">
                  {totalTermsCount.toLocaleString('zh-TW')}
                </span>
              ) : null}
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'pending'}
              onClick={() => switchTab('pending')}
              className={`h-full px-3 text-ui-sm inline-flex items-center gap-1.5 border-b-2 transition-colors ${
                activeTab === 'pending'
                  ? 'font-medium text-primary-accent border-primary-accent'
                  : 'text-text-muted hover:text-text-main border-transparent'
              }`}
            >
              <span>
                待審別名{pendingCount !== undefined ? ` (${pendingCount})` : ''}
              </span>
            </button>
          </div>
        </div>

        <Button variant="primary" size="md" onClick={() => setCreateModalOpen(true)}>
          <Plus className="w-4 h-4" aria-hidden="true" />
          <span>新增標準詞</span>
        </Button>
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4 overflow-y-auto">
        {activeTab === 'terms' ? (
          <TermsTab
            domains={domains}
            onOpenCreateModal={() => setCreateModalOpen(true)}
          />
        ) : (
          <PendingAliasesTab modalOpen={createModalOpen} />
        )}
      </div>

      <CreateTermModal
        open={createModalOpen}
        onClose={() => setCreateModalOpen(false)}
        domains={domains}
      />
    </div>
  );
}
