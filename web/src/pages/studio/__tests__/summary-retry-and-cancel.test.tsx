import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Schemas } from '../../../api/client';
import { makeJob, makePipelineSettings, makeSettingsLlm } from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

describe('Ticket 03：補產與重產會議總結的重試進度、1 秒倒數、手動停止與 409 競態處理', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('工作台任務詳情頁顯示重試次數與 1 秒本地倒數、執行中點擊停止需確認且防重複提交', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let phase: 'running_retry' | 'cancelling' | 'cancelled' = 'running_retry';
    let cancelCalls = 0;

    server.use(
      http.get('/api/v1/jobs/job-sum-retry', () => {
        const base = makeJob({
          job_id: 'job-sum-retry',
          title: '雲端重試總結會議',
          job_status: 'llm_done',
          available_files: ['srt', 'transcript', 'summary'],
          can_summarize: false,
          can_resummarize: phase === 'cancelled',
        });
        if (phase === 'running_retry') {
          return HttpResponse.json({
            ...base,
            summary_status: 'running',
            summary_retry_info: {
              attempt: 1,
              max_attempts: 3,
              retry_in_sec: 5,
              last_error: '請求逾時（180 秒）',
            },
          });
        }
        if (phase === 'cancelling') {
          return HttpResponse.json({
            ...base,
            summary_status: 'cancelling',
            summary_retry_info: {
              attempt: 1,
              max_attempts: 3,
              retry_in_sec: null,
              last_error: '請求逾時（180 秒）',
            },
          });
        }
        return HttpResponse.json({
          ...base,
          summary_status: 'cancelled',
          summary_error: '使用者已手動停止處理',
        });
      }),
      http.get('/api/v1/jobs/job-sum-retry/segments', () =>
        HttpResponse.json({ job_id: 'job-sum-retry', segments: [] } satisfies Schemas['JobSegmentsResponse']),
      ),
      http.get('/api/v1/jobs/job-sum-retry/files/:kind', ({ params }) =>
        params.kind === 'summary' ? HttpResponse.text('### 舊版會議總結\n\n- 既有內容不可遺失') : HttpResponse.text('逐字稿'),
      ),
      http.post('/api/v1/jobs/job-sum-retry/summarize/cancel', () => {
        cancelCalls += 1;
        phase = 'cancelling';
        return HttpResponse.json(
          { job_id: 'job-sum-retry', summary_status: 'cancelling' } satisfies Schemas['CancelSummarizeResponse'],
          { status: 202 },
        );
      }),
    );

    renderAppAt(['/studio/jobs/job-sum-retry']);
    await user.click(await screen.findByRole('tab', { name: '會議總結' }));

    // 1. 顯示第 1/3 次嘗試、5 秒後重試與失敗原因，且下方保留舊版總結
    expect(await screen.findByText(/第 1\/3 次嘗試/)).toBeInTheDocument();
    expect(screen.getByText(/5 秒後重試/)).toBeInTheDocument();
    expect(screen.getByText(/請求逾時（180 秒）/)).toBeInTheDocument();
    expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結');

    // 2. 1 秒本地倒數：即使未收到新後端回應仍每秒遞減
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByText(/4 秒後重試/)).toBeInTheDocument();

    // 3. 點擊停止按鈕應彈出確認視窗
    const stopBtn = screen.getByRole('button', { name: /停止/ });
    await user.click(stopBtn);
    const dialog = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(dialog).getByRole('button', { name: /確認停止/ }));

    await waitFor(() => expect(cancelCalls).toBe(1));

    // 4. 進入 cancelling 後顯示「正在停止…」且停止按鈕禁用防止重複提交，舊版總結仍保留
    expect(await screen.findByText(/正在停止…/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /停止/ })).toBeDisabled();
    expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結');

    // 5. 收束為 cancelled 後顯示已停止橫幅與重試按鈕，舊版總結依舊保留
    phase = 'cancelled';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByText(/已停止重新生成會議總結/)).toBeInTheDocument();
    expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結');
  });

  it('一鍵結果頁總結區：排隊直接取消、執行中確認停止、重產保留舊版總結，且 409 已完成時自動刷新並提示', async () => {
    const user = userEvent.setup();
    let phase: 'queued' | 'running' | 'done' = 'queued';
    let cancelCalls = 0;

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({ summary_llm: 'profile:lmstudio' })),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud', summary_llm: 'profile:lmstudio' })),
      ),
      http.get('/api/v1/jobs/job-oc-cancel', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-oc-cancel',
            available_files: phase === 'done' ? ['transcript', 'srt', 'summary'] : ['transcript', 'srt'],
            can_summarize: false,
            summary_status: phase === 'done' ? null : phase,
            summary_queue_position: phase === 'queued' ? 0 : null,
            summary_retry_info:
              phase === 'running'
                ? { attempt: 2, max_attempts: 3, retry_in_sec: null, last_error: 'HTTP 503' }
                : null,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-oc-cancel/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n一鍵測試'),
      ),
      http.get('/api/v1/jobs/job-oc-cancel/files/summary', () =>
        HttpResponse.text('### 剛完成的總結內容'),
      ),
      http.get('/api/v1/jobs/job-oc-cancel/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.post('/api/v1/jobs/job-oc-cancel/summarize/cancel', () => {
        cancelCalls += 1;
        if (phase === 'queued') {
          phase = 'running';
          return HttpResponse.json(
            { job_id: 'job-oc-cancel', summary_status: 'cancelled' } satisfies Schemas['CancelSummarizeResponse'],
            { status: 202 },
          );
        }
        phase = 'done';
        return HttpResponse.json({ detail: '會議總結已完成' }, { status: 409 });
      }),
    );

    renderAppAt(['/m/job-oc-cancel']);
    const card = await screen.findByRole('region', { name: '會議總結' });

    // 1. 排隊中點擊停止不需彈確認直接送出
    expect(await within(card).findByText(/排隊中，前面還有 0 個/)).toBeInTheDocument();
    await user.click(within(card).getByRole('button', { name: /停止/ }));
    await waitFor(() => expect(cancelCalls).toBe(1));

    // 2. 切為 running（第 2/3 次嘗試）→ 點擊停止 → 確認 → 收到 409 會議總結已完成 → 自動刷新顯示完成內容與 toast
    expect(await within(card).findByText(/第 2\/3 次嘗試/)).toBeInTheDocument();
    await user.click(within(card).getByRole('button', { name: /停止/ }));
    const confirmModal = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(confirmModal).getByRole('button', { name: /確認停止/ }));

    await waitFor(() => expect(cancelCalls).toBe(2));
    expect(await within(card).findByText('剛完成的總結內容')).toBeInTheDocument();
    expect(await screen.findByText('會議總結已完成')).toBeInTheDocument();
  });

  it('一鍵結果頁於已有舊版總結重產期間，上方顯示進度與停止按鈕、下方完整保留舊版總結', async () => {
    server.use(
      http.get('/api/v1/jobs/job-oc-regen', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-oc-regen',
            available_files: ['transcript', 'srt', 'summary'],
            can_summarize: false,
            can_resummarize: false,
            summary_status: 'running',
            summary_retry_info: {
              attempt: 2,
              max_attempts: 3,
              retry_in_sec: 15,
              last_error: '連線中斷',
            },
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-oc-regen/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n測試'),
      ),
      http.get('/api/v1/jobs/job-oc-regen/files/summary', () =>
        HttpResponse.text('### 舊版一鍵會議總結\n\n- 不可被覆蓋的舊版重點'),
      ),
      http.get('/api/v1/jobs/job-oc-regen/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    renderAppAt(['/m/job-oc-regen']);
    const card = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(card).findByText(/第 2\/3 次嘗試/)).toBeInTheDocument();
    expect(within(card).getByText(/15 秒後重試/)).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: /停止/ })).toBeEnabled();
    expect(await within(card).findByText(/不可被覆蓋的舊版重點/)).toBeInTheDocument();
  });
});
