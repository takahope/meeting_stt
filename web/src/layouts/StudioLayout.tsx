import { useState } from 'react';
import {
  Activity,
  ArrowLeft,
  BookOpen,
  ClipboardList,
  Cpu,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  Sliders,
  Wrench,
} from 'lucide-react';
import { Link, NavLink, Outlet } from 'react-router-dom';
import { ThemeToggle } from '../components/ui/ThemeToggle';

interface NavItem {
  to: string;
  label: string;
  icon: typeof LayoutDashboard;
  end?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: '/studio', label: '儀表板', icon: LayoutDashboard, end: true },
  { to: '/studio/jobs', label: '任務', icon: ClipboardList },
  { to: '/studio/glossary', label: '詞庫', icon: BookOpen },
  { to: '/studio/maintenance', label: '維護', icon: Wrench },
  { to: '/studio/settings/pipeline', label: '流程設定', icon: Sliders },
  { to: '/studio/settings/llm', label: 'LLM 設定', icon: Cpu },
  { to: '/studio/system', label: '系統狀態', icon: Activity },
];

export function StudioLayout() {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="min-h-screen flex bg-canvas text-text-main">
      <aside
        data-collapsed={collapsed ? 'true' : 'false'}
        className={`${
          collapsed ? 'w-[52px]' : 'w-[220px]'
        } shrink-0 bg-surface border-r border-border flex flex-col justify-between py-3 transition-[width] duration-150`}
      >
        <div className="flex flex-col gap-2">
          <div className="px-2 pb-2 border-b border-border">
            <Link
              to="/"
              title="← 回到一鍵首頁"
              aria-label="← 回到一鍵首頁"
              className={`h-8 rounded-md flex items-center gap-2 text-text-muted hover:bg-surface-hover hover:text-text-main transition-colors ${
                collapsed ? 'justify-center px-0' : 'px-2.5'
              }`}
            >
              <ArrowLeft className="w-4 h-4 shrink-0" aria-hidden="true" />
              {!collapsed ? <span className="text-ui-sm font-medium truncate">回到一鍵首頁</span> : null}
            </Link>
          </div>

          <div
            className={`px-2.5 py-1 flex items-center gap-2.5 ${collapsed ? 'justify-center px-0' : ''}`}
          >
            <div className="w-7 h-7 rounded-md bg-primary text-on-primary flex items-center justify-center font-mono text-ui-xs font-semibold shrink-0">
              ST
            </div>
            {!collapsed ? (
              <span className="text-ui-sm font-semibold text-text-main truncate">審閱工作台</span>
            ) : null}
          </div>

          <nav aria-label="工作台導覽" className="flex flex-col gap-1 px-1.5">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  title={item.label}
                  className={({ isActive }) =>
                    `h-9 rounded-md flex items-center gap-2.5 text-ui-base transition-colors ${
                      collapsed ? 'justify-center px-0' : 'px-2.5'
                    } ${
                      isActive
                        ? 'bg-primary-soft text-primary-accent border border-primary/40 font-medium'
                        : 'text-text-muted hover:bg-surface-hover hover:text-text-main border border-transparent'
                    }`
                  }
                >
                  <Icon className="w-[18px] h-[18px] shrink-0" aria-hidden="true" />
                  {!collapsed ? <span className="truncate">{item.label}</span> : null}
                </NavLink>
              );
            })}
          </nav>
        </div>

        <div
          className={`px-2 flex ${collapsed ? 'flex-col items-center gap-2' : 'items-center justify-between'}`}
        >
          <ThemeToggle />
          <button
            type="button"
            onClick={() => setCollapsed((prev) => !prev)}
            aria-label={collapsed ? '展開側欄' : '收合側欄'}
            title={collapsed ? '展開側欄' : '收合側欄'}
            className="h-8 w-8 rounded-md flex items-center justify-center text-text-muted hover:bg-surface-hover hover:text-text-main"
          >
            {collapsed ? (
              <PanelLeftOpen className="w-4 h-4" aria-hidden="true" />
            ) : (
              <PanelLeftClose className="w-4 h-4" aria-hidden="true" />
            )}
          </button>
        </div>
      </aside>

      <main className="flex-1 min-w-0 overflow-y-auto">
        <Outlet />
      </main>
    </div>
  );
}
