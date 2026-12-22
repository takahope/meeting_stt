import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { isTranscriptionReady } from '../../../lib/platform';
import { makeJob, makeSettingsAsr, makeSystemStatus } from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

describe('Ticket 01：跨平台狀態徽章、重跑啟停與內建引擎副標題', () => {
  it('SystemStatusPage 依 os_platform / accelerator / 純雲端顯示對應徽章', async () => {
    const cases = [
      {
        status: makeSystemStatus({
          platform: {
            is_macos: true,
            mac_extras_ok: true,
            missing: [],
            os_platform: 'darwin',
            accelerator: 'mac',
            local_asr_ready: true,
          },
        }),
        expected: 'macOS · Apple Silicon · 已安裝',
      },
      {
        status: makeSystemStatus({
          platform: {
            is_macos: false,
            mac_extras_ok: true,
            missing: [],
            os_platform: 'win32',
            accelerator: 'cuda',
            local_asr_ready: true,
          },
        }),
        expected: 'Windows · CUDA · 已安裝',
      },
      {
        status: makeSystemStatus({
          platform: {
            is_macos: false,
            mac_extras_ok: true,
            missing: [],
            os_platform: 'linux',
            accelerator: 'cuda',
            local_asr_ready: true,
          },
        }),
        expected: 'Linux · CUDA · 已安裝',
      },
      {
        status: makeSystemStatus({
          platform: {
            is_macos: false,
            mac_extras_ok: true,
            missing: [],
            os_platform: 'win32',
            accelerator: 'cpu',
            local_asr_ready: true,
          },
          engines: [{ name: 'asr:gemini', importable: true, model_cached: true }],
          diarization: { name: 'none', importable: true, model_cached: true },
        }),
        expected: 'Windows · 純雲端',
      },
      {
        status: makeSystemStatus({
          ready: 'red',
          platform: {
            is_macos: false,
            mac_extras_ok: false,
            missing: ['無 GPU'],
            os_platform: 'win32',
            accelerator: 'cpu',
            local_asr_ready: false,
          },
        }),
        expected: 'Windows · 無 GPU · 缺少套件',
      },
    ];

    for (const { status, expected } of cases) {
      server.use(http.get('/api/v1/system/status', () => HttpResponse.json(status)));
      const { unmount } = renderAppAt(['/studio/system']);
      expect(await screen.findByText(expected)).toBeInTheDocument();
      unmount();
    }
  });

  it('RerunJobModal 在 Windows CUDA 與純雲端（local_asr_ready=true）啟用「從錄音完整重跑」', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/system/status', () =>
        HttpResponse.json(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: true,
              missing: [],
              os_platform: 'win32',
              accelerator: 'cuda',
              local_asr_ready: true,
            },
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-wincuda', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-wincuda',
            kind: 'recording',
            has_audio: true,
            available_files: ['raw_asr', 'srt', 'transcript'],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-wincuda/segments', () =>
        HttpResponse.json({ job_id: 'job-wincuda', segments: [] }),
      ),
      http.get('/api/v1/jobs/job-wincuda/files/:kind', () => HttpResponse.text('內容')),
    );

    renderAppAt(['/studio/jobs/job-wincuda']);
    await user.click(await screen.findByRole('button', { name: '重新執行…' }));
    const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
    const fromAudioRadio = within(dialog).getByRole('radio', { name: /從錄音完整重跑/ });
    await waitFor(() => {
      expect(fromAudioRadio).toBeEnabled();
    });
  });

  it('RerunJobModal 在 local_asr_ready=false 時停用並顯示平台中性說明，缺席時退回舊欄位', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/system/status', () =>
        HttpResponse.json(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: false,
              missing: ['torch'],
              os_platform: 'win32',
              accelerator: 'cpu',
              local_asr_ready: false,
            },
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-cpu-disabled', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-cpu-disabled',
            kind: 'recording',
            has_audio: true,
            available_files: ['raw_asr', 'srt', 'transcript'],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-cpu-disabled/segments', () =>
        HttpResponse.json({ job_id: 'job-cpu-disabled', segments: [] }),
      ),
      http.get('/api/v1/jobs/job-cpu-disabled/files/:kind', () => HttpResponse.text('內容')),
    );

    renderAppAt(['/studio/jobs/job-cpu-disabled']);
    await user.click(await screen.findByRole('button', { name: '重新執行…' }));
    const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
    const fromAudioRadio = within(dialog).getByRole('radio', { name: /從錄音完整重跑/ });
    await waitFor(() => {
      expect(fromAudioRadio).toBeDisabled();
    });
    expect(dialog).not.toHaveTextContent('非 macOS Apple Silicon');
    expect(dialog).toHaveTextContent('目前轉錄環境未就緒');
  });

  it('AsrSettingsPage 內建引擎副標題依加速器動態顯示，不寫死 Apple Silicon MLX', async () => {
    server.use(
      http.get('/api/v1/settings/asr', () => HttpResponse.json(makeSettingsAsr())),
      http.get('/api/v1/system/status', () =>
        HttpResponse.json(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: true,
              missing: [],
              os_platform: 'win32',
              accelerator: 'cuda',
              local_asr_ready: true,
            },
          }),
        ),
      ),
    );

    const { unmount } = renderAppAt(['/studio/settings/asr']);
    expect(await screen.findAllByText('NVIDIA CUDA')).toHaveLength(3);
    expect(screen.queryByText('Apple Silicon MLX')).not.toBeInTheDocument();
    unmount();

    server.use(
      http.get('/api/v1/system/status', () =>
        HttpResponse.json(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: true,
              missing: [],
              os_platform: 'win32',
              accelerator: 'cpu',
              local_asr_ready: true,
            },
          }),
        ),
      ),
    );
    renderAppAt(['/studio/settings/asr']);
    expect(await screen.findAllByText('需 GPU 加速（可改用雲端 ASR）')).toHaveLength(3);
  });

  it('isTranscriptionReady 在舊回應缺席 local_asr_ready 時退回 is_macos && mac_extras_ok', () => {
    expect(isTranscriptionReady({ is_macos: true, mac_extras_ok: true, missing: [] })).toBe(true);
    expect(isTranscriptionReady({ is_macos: false, mac_extras_ok: true, missing: [] })).toBe(false);
  });
});
