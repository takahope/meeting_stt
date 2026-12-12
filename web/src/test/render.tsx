import { QueryClientProvider } from '@tanstack/react-query';
import { render, type RenderOptions } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { AppRoutes, createAppQueryClient } from '../App';
import { registerApiHandlers } from '../api/client';
import { ApiKeyDialog } from '../components/ui/ApiKeyDialog';
import { ThemeProvider } from '../context/ThemeContext';
import { ToastProvider, useToast } from '../context/ToastContext';
import { useCallback, useEffect, useState } from 'react';

function TestApiWiring({ queryClient }: { queryClient: ReturnType<typeof createAppQueryClient> }) {
  const { pushToast } = useToast();
  const [authOpen, setAuthOpen] = useState(false);

  const onUnauthorized = useCallback(() => setAuthOpen(true), []);

  useEffect(() => {
    registerApiHandlers({
      onUnauthorized,
      onError: (err) => pushToast({ variant: 'error', title: err.detail }),
    });
    return () => registerApiHandlers({ onUnauthorized: null, onError: null });
  }, [onUnauthorized, pushToast]);

  return (
    <ApiKeyDialog
      open={authOpen}
      onClose={() => setAuthOpen(false)}
      onSaved={() => {
        setAuthOpen(false);
        void queryClient.invalidateQueries();
      }}
    />
  );
}

export function renderAppAt(initialEntries: string[] = ['/']) {
  const queryClient = createAppQueryClient();
  const result = render(
    <ThemeProvider>
      <ToastProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={initialEntries}>
            <TestApiWiring queryClient={queryClient} />
            <AppRoutes />
          </MemoryRouter>
        </QueryClientProvider>
      </ToastProvider>
    </ThemeProvider>,
  );
  return { ...result, queryClient };
}

export function renderWithProviders(
  ui: ReactElement,
  {
    initialEntries = ['/'],
    ...options
  }: RenderOptions & { initialEntries?: string[] } = {},
) {
  const queryClient = createAppQueryClient();
  const result = render(
    <ThemeProvider>
      <ToastProvider>
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={initialEntries}>
            <TestApiWiring queryClient={queryClient} />
            {ui}
          </MemoryRouter>
        </QueryClientProvider>
      </ToastProvider>
    </ThemeProvider>,
    options,
  );
  return { ...result, queryClient };
}
