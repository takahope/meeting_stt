import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { X, AlertCircle, CheckCircle2, Info } from 'lucide-react';

export type ToastVariant = 'info' | 'success' | 'error';

export interface ToastItem {
  id: string;
  title: string;
  description?: string;
  variant: ToastVariant;
}

interface ToastContextValue {
  toasts: ToastItem[];
  pushToast: (toast: Omit<ToastItem, 'id'>) => void;
  dismissToast: (id: string) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const timersRef = useRef<Map<string, number>>(new Map());

  const dismissToast = useCallback((id: string) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushToast = useCallback(
    (toast: Omit<ToastItem, 'id'>) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setToasts((prev) => [...prev, { ...toast, id }]);
      const duration = toast.variant === 'error' ? 7000 : 4500;
      const timer = window.setTimeout(() => {
        dismissToast(id);
      }, duration);
      timersRef.current.set(id, timer);
    },
    [dismissToast],
  );

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const timer of timers.values()) {
        window.clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  return (
    <ToastContext.Provider value={{ toasts, pushToast, dismissToast }}>
      {children}
      <div
        role="region"
        aria-label="系統通知"
        aria-live="polite"
        className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-md w-full pointer-events-none px-4 sm:px-0"
      >
        {toasts.map((item) => {
          const borderCls =
            item.variant === 'error'
              ? 'border-danger/60 bg-surface-elevated'
              : item.variant === 'success'
                ? 'border-success/50 bg-surface-elevated'
                : 'border-border bg-surface-elevated';
          const Icon =
            item.variant === 'error'
              ? AlertCircle
              : item.variant === 'success'
                ? CheckCircle2
                : Info;
          const iconCls =
            item.variant === 'error'
              ? 'text-danger'
              : item.variant === 'success'
                ? 'text-success'
                : 'text-primary-accent';
          return (
            <div
              key={item.id}
              role={item.variant === 'error' ? 'alert' : 'status'}
              className={`pointer-events-auto rounded-md border ${borderCls} shadow-lg p-3 flex items-start gap-2.5 text-ui-base text-text-main`}
            >
              <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${iconCls}`} aria-hidden="true" />
              <div className="flex-1 min-w-0">
                <p className="font-medium text-text-main break-words">{item.title}</p>
                {item.description ? (
                  <p className="text-ui-sm text-text-muted mt-0.5 break-words">{item.description}</p>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => dismissToast(item.id)}
                aria-label="關閉通知"
                className="w-6 h-6 rounded flex items-center justify-center text-text-muted hover:text-text-main hover:bg-surface-hover shrink-0"
              >
                <X className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast 必須在 ToastProvider 內使用');
  }
  return ctx;
}
