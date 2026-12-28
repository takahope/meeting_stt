import { AboutPage } from './pages/studio/AboutPage';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { registerApiHandlers } from './api/client';
import { ApiKeyDialog } from './components/ui/ApiKeyDialog';
import { ThemeProvider } from './context/ThemeContext';
import { ToastProvider, useToast } from './context/ToastContext';
import { OneClickLayout } from './layouts/OneClickLayout';
import { StudioLayout } from './layouts/StudioLayout';
import { OneClickHomePage } from './pages/oneclick/OneClickHomePage';
import { OneClickMeetingPage } from './pages/oneclick/OneClickMeetingPage';
import { DashboardPage } from './pages/studio/DashboardPage';
import { EvalLearnPage } from './pages/studio/EvalLearnPage';
import { GlossaryPage } from './pages/studio/GlossaryPage';
import { JobDetailPage } from './pages/studio/JobDetailPage';
import { JobsPage } from './pages/studio/JobsPage';
import { AsrSettingsPage } from './pages/studio/AsrSettingsPage';
import { LlmSettingsPage } from './pages/studio/LlmSettingsPage';
import { MaintenancePage } from './pages/studio/MaintenancePage';
import { NewJobPage } from './pages/studio/NewJobPage';
import { PipelineSettingsPage } from './pages/studio/PipelineSettingsPage';
import { SegmentReviewPage } from './pages/studio/SegmentReviewPage';
import { SystemStatusPage } from './pages/studio/SystemStatusPage';
import { VoiceprintsPage } from './pages/studio/VoiceprintsPage';

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        refetchOnWindowFocus: false,
      },
      mutations: {
        retry: false,
      },
    },
  });
}

function ApiWiring({ queryClient }: { queryClient: QueryClient }) {
  const { pushToast } = useToast();
  const [authDialogOpen, setAuthDialogOpen] = useState(false);

  const handleUnauthorized = useCallback(() => {
    setAuthDialogOpen(true);
  }, []);

  useEffect(() => {
    registerApiHandlers({
      onUnauthorized: handleUnauthorized,
      onError: (err) => {
        pushToast({
          variant: 'error',
          title: err.detail,
        });
      },
    });
    return () => {
      registerApiHandlers({ onUnauthorized: null, onError: null });
    };
  }, [handleUnauthorized, pushToast]);

  return (
    <ApiKeyDialog
      open={authDialogOpen}
      onClose={() => setAuthDialogOpen(false)}
      onSaved={() => {
        setAuthDialogOpen(false);
        void queryClient.invalidateQueries();
      }}
    />
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<OneClickLayout />}>
        <Route path="/" element={<OneClickHomePage />} />
        <Route path="/m/:id" element={<OneClickMeetingPage />} />
      </Route>

      <Route path="/studio" element={<StudioLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="jobs" element={<JobsPage />} />
        <Route path="jobs/new" element={<NewJobPage />} />
        <Route path="jobs/:id" element={<JobDetailPage />} />
        <Route path="jobs/:id/review" element={<SegmentReviewPage />} />
        <Route path="jobs/:id/eval" element={<EvalLearnPage />} />
        <Route path="glossary" element={<GlossaryPage />} />
        <Route path="voiceprints" element={<VoiceprintsPage />} />
        <Route path="maintenance" element={<MaintenancePage />} />
        <Route path="settings/llm" element={<LlmSettingsPage />} />
        <Route path="settings/asr" element={<AsrSettingsPage />} />
        <Route path="settings/pipeline" element={<PipelineSettingsPage />} />
        <Route path="system" element={<SystemStatusPage />} />
        <Route path="about" element={<AboutPage />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App({ queryClient }: { queryClient?: QueryClient }) {
  const [client] = useState(() => queryClient ?? createAppQueryClient());

  return (
    <ThemeProvider>
      <ToastProvider>
        <QueryClientProvider client={client}>
          <BrowserRouter>
            <ApiWiring queryClient={client} />
            <AppRoutes />
          </BrowserRouter>
        </QueryClientProvider>
      </ToastProvider>
    </ThemeProvider>
  );
}
