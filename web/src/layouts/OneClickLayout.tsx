import { createContext, useContext, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { SlidersHorizontal } from 'lucide-react';
import { Link, Outlet } from 'react-router-dom';
import { apiRequest, type Schemas } from '../api/client';
import { ThemeToggle } from '../components/ui/ThemeToggle';

type SystemStatus = Schemas['SystemStatusResponse'];

const READY_STYLE: Record<string, { label: string; badgeCls: string; dotCls: string }> = {
  green: {
    label: '可以開始',
    badgeCls: 'bg-success-soft/70 border-success/30 text-success',
    dotCls: 'bg-success',
  },
  yellow: {
    label: '處理／載入中',
    badgeCls: 'bg-amber-bg border-amber-line/40 text-amber-text',
    dotCls: 'bg-amber-line animate-pulse',
  },
  red: {
    label: '尚未就緒',
    badgeCls: 'bg-danger-soft border-danger/40 text-danger',
    dotCls: 'bg-danger',
  },
};

// ─── Header slot context ───────────────────────────────────────────────────
// Child pages (meeting page) can inject a custom header via setPageHeader.
// When null the layout renders its own global header.
export interface OneClickHeaderCtx {
  setPageHeader: (node: React.ReactNode) => void;
}

export const OneClickHeaderContext = createContext<OneClickHeaderCtx>({
  setPageHeader: () => {},
});

export function useOneClickHeaderCtx(): OneClickHeaderCtx {
  return useContext(OneClickHeaderContext);
}

// ─── Global header content (home page) ────────────────────────────────────
function GlobalHeaderContent() {
  const statusQuery = useQuery({
    queryKey: ['system-status'],
    queryFn: () => apiRequest<SystemStatus>('/api/v1/system/status'),
    staleTime: 4000,
  });

  const ready = statusQuery.data?.ready ?? 'green';
  const reasons = statusQuery.data?.reasons ?? [];
  const meta = READY_STYLE[ready] ?? READY_STYLE.green;

  return (
    <>
      <Link to="/" className="flex items-center gap-3 rounded-md">
        <div className="w-8 h-8 rounded-md bg-primary text-on-primary flex items-center justify-center font-mono text-ui-sm font-semibold">
          ST
        </div>
        <span className="font-headline text-page-title text-text-main">會議轉錄</span>
      </Link>

      <div className="flex items-center gap-3">
        {statusQuery.data ? (
          <div className="relative group">
            <button
              type="button"
              aria-label={`系統狀態：${meta.label}`}
              className={`inline-flex items-center gap-2 px-3 py-1 rounded-md border text-ui-sm ${meta.badgeCls}`}
            >
              <span className={`w-2 h-2 rounded-full ${meta.dotCls}`} aria-hidden="true" />
              <span>{meta.label}</span>
            </button>
            {reasons.length > 0 ? (
              <div
                role="tooltip"
                className="hidden group-hover:block group-focus-within:block absolute right-0 mt-1.5 w-72 rounded-md bg-surface-elevated border border-border shadow-xl p-3 z-40 text-ui-xs text-text-main"
              >
                <p className="font-semibold mb-1 text-text-muted">狀態說明</p>
                <ul className="list-disc pl-4 space-y-0.5">
                  {reasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : null}

        <ThemeToggle />

        <Link
          to="/studio"
          className="h-9 px-3.5 rounded-md border border-border bg-surface-elevated hover:bg-surface-hover text-text-main text-ui-sm font-medium inline-flex items-center gap-1.5 transition-colors"
        >
          <SlidersHorizontal className="w-4 h-4" aria-hidden="true" />
          <span>工作台</span>
        </Link>
      </div>
    </>
  );
}

// ─── Layout ────────────────────────────────────────────────────────────────
export function OneClickLayout() {
  const [pageHeader, setPageHeader] = useState<React.ReactNode>(null);

  return (
    <OneClickHeaderContext.Provider value={{ setPageHeader }}>
      <div className="min-h-screen flex flex-col bg-canvas text-text-main">
        <header className="h-14 shrink-0 bg-surface border-b border-border px-8 flex items-center justify-between">
          {pageHeader ?? <GlobalHeaderContent />}
        </header>

        {/* flex flex-col so child pages can use flex-1 for vertical centering */}
        <main className="flex-1 flex flex-col overflow-y-auto">
          <Outlet />
        </main>
      </div>
    </OneClickHeaderContext.Provider>
  );
}
