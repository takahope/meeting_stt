import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Schemas } from '../../../api/client';
import { makeJob } from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

describe('Ticket 04：主管線重試進度、停止按鈕、409 刷新與 cancelled 中性狀態卡', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('工作台詳情頁：排隊直接取消、執行中顯示重試倒數與確認停止、cancelling 防重複提交，cancelled 顯示中性卡與重跑且保留預覽', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let phase: 'queued' | 'running_retry' | 'cancelling' | 'cancelled' = 'queued';
    let cancelCalls = 0;

    server.use(
      http.get('/api/v1/jobs/job-main-detail', () => {
        if (phase === 'queued') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-main-detail',
              title: '主管線停止測試會議',
              job_status: 'queued',
              queue_position: 1,
              available_files: [],
            }),
          );
        }
        if (phase === 'running_retry') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-main-detail',
              title: '主管線停止測試會議',
              job_status: 'running',
              stage: 'correcting',
              available_files: [],
              retry_info: {
                attempt: 1,
                max_attempts: 2,
                retry_in_sec: 5,
                last_error: 'HTTP 503 暫時不可用',
              },
            }),
          );
        }
        if (phase === 'cancelling') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-main-detail',
              title: '主管線停止測試會議',
              job_status: 'cancelling',
              stage: 'correcting',
              available_files: [],
              retry_info: {
                attempt: 1,
                max_attempts: 2,
                retry_in_sec: null,
                last_error: 'HTTP 503 暫時不可用',
              },
            }),
          );
        }
        return HttpResponse.json(
          makeJob({
            job_id: 'job-main-detail',
            title: '主管線停止測試會議',
            job_status: 'cancelled',
            error_message: '使用者已手動停止處理',
            available_files: ['srt', 'transcript'],
          }),
        );
      }),
      http.get('/api/v1/jobs/job-main-detail/segments', () =>
        HttpResponse.json({ job_id: 'job-main-detail', segments: [] } satisfies Schemas['JobSegmentsResponse']),
      ),
      http.get('/api/v1/jobs/job-main-detail/files/:kind', ({ params }) =>
        params.kind === 'srt'
          ? HttpResponse.text('1\n00:00:00,000 --> 00:00:02,000\n保留字幕內容\n')
          : HttpResponse.text('**[00:00:00,000 - 00:00:02,000] [SPEAKER_00]**\n保留逐字稿內容'),
      ),
      http.post('/api/v1/jobs/job-main-detail/cancel', () => {
        cancelCalls += 1;
        if (phase === 'queued') {
          phase = 'running_retry';
          return HttpResponse.json(
            { job_id: 'job-main-detail', job_status: 'cancelled' } satisfies Schemas['CancelJobResponse'],
            { status: 202 },
          );
        }
        phase = 'cancelling';
        return HttpResponse.json(
          { job_id: 'job-main-detail', job_status: 'cancelling' } satisfies Schemas['CancelJobResponse'],
          { status: 202 },
        );
      }),
    );

    renderAppAt(['/studio/jobs/job-main-detail']);

    // 1. 排隊中點擊停止不彈確認視窗直接送出
    const progressSec = await screen.findByRole('region', { name: '執行進度' });
    await user.click(within(progressSec).getByRole('button', { name: /停止/ }));
    await waitFor(() => expect(cancelCalls).toBe(1));
    expect(screen.queryByRole('dialog', { name: /停止/ })).not.toBeInTheDocument();

    // 2. 執行中顯示第 1/2 次嘗試、5 秒後重試（1 秒本地倒數）與上次失敗原因
    expect(await screen.findByText(/第 1\/2 次嘗試/)).toBeInTheDocument();
    expect(screen.getByText(/5 秒後重試/)).toBeInTheDocument();
    expect(screen.getByText(/HTTP 503 暫時不可用/)).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByText(/4 秒後重試/)).toBeInTheDocument();

    // 3. 執行中點擊停止應彈出確認對話框
    await user.click(within(screen.getByRole('region', { name: '執行進度' })).getByRole('button', { name: /停止/ }));
    const dialog = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(dialog).getByRole('button', { name: /確認停止/ }));
    await waitFor(() => expect(cancelCalls).toBe(2));

    // 4. cancelling 期間顯示「正在停止…」且停止、刪除按鈕禁用
    expect(await screen.findByText('正在停止…')).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: '執行進度' })).getByRole('button', { name: /停止/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /刪除任務/ })).toBeDisabled();

    // 5. 收束為 cancelled 後顯示專屬中性停止卡（非任務執行失敗）、提供重新執行，且保留預覽與下載
    phase = 'cancelled';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    const cancelledCard = await screen.findByRole('status', { name: '任務已停止' });
    expect(cancelledCard).toHaveTextContent('已停止');
    expect(screen.queryByText(/任務執行失敗|處理失敗/)).not.toBeInTheDocument();
    expect(within(cancelledCard).getByRole('button', { name: /重新執行/ })).toBeEnabled();
    expect(await screen.findByText('保留字幕內容')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /下載 srt/ })).toBeEnabled();
  });

  it('一鍵處理頁：顯示重試進度與停止確認、409 已完成自動刷新切換結果畫面，並支援 cancelled 中性卡與重新執行', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let mode: 'running_retry' | 'done' | 'cancelled' = 'running_retry';
    let cancelCalls = 0;
    let rerunCalls = 0;

    server.use(
      http.get('/api/v1/jobs/job-oc-main', () => {
        if (mode === 'running_retry') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-oc-main',
              title: '一鍵主管線測試',
              job_status: 'running',
              stage: 'summarizing',
              available_files: [],
              retry_info: {
                attempt: 2,
                max_attempts: 3,
                retry_in_sec: 15,
                last_error: '連線逾時（180 秒）',
              },
            }),
          );
        }
        if (mode === 'cancelled') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-oc-main',
              title: '一鍵主管線測試',
              job_status: 'cancelled',
              error_message: '使用者已手動停止處理',
              available_files: ['srt', 'transcript'],
            }),
          );
        }
        return HttpResponse.json(
          makeJob({
            job_id: 'job-oc-main',
            title: '一鍵主管線測試',
            job_status: 'llm_done',
            available_files: ['srt', 'transcript', 'summary'],
          }),
        );
      }),
      http.get('/api/v1/jobs/job-oc-main/files/summary', () =>
        HttpResponse.text('### 已完成一鍵會議總結\n\n- 任務完成切換結果畫面'),
      ),
      http.get('/api/v1/jobs/job-oc-main/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:04,000] [SPEAKER_00]**\n逐字稿保留內容'),
      ),
      http.get('/api/v1/jobs/job-oc-main/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.post('/api/v1/jobs/job-oc-main/cancel', () => {
        cancelCalls += 1;
        mode = 'done';
        return HttpResponse.json({ detail: '任務已完成' }, { status: 409 });
      }),
      http.post('/api/v1/jobs/job-oc-cancelled/rerun', () => {
        rerunCalls += 1;
        return HttpResponse.json(
          { job_id: 'job-oc-rerun-new', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        );
      }),
      http.get('/api/v1/jobs/job-oc-cancelled', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-oc-cancelled',
            title: '已停止的一鍵任務',
            job_status: 'cancelled',
            error_message: '使用者已手動停止處理',
            available_files: ['srt', 'transcript'],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-oc-cancelled/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:04,000] [SPEAKER_00]**\n保留一鍵逐字稿'),
      ),
      http.get('/api/v1/jobs/job-oc-cancelled/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.get('/api/v1/jobs/job-oc-rerun-new', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-oc-rerun-new',
            title: '已停止的一鍵任務',
            job_status: 'queued',
            queue_position: 0,
            available_files: [],
          }),
        ),
      ),
    );

    // 1. 一鍵處理頁顯示第 2/3 次嘗試、15 秒後重試（1 秒倒數）與確認停止，收到 409 自動切為結果畫面
    renderAppAt(['/m/job-oc-main']);
    expect(await screen.findByText(/第 2\/3 次嘗試/)).toBeInTheDocument();
    expect(screen.getByText(/15 秒後重試/)).toBeInTheDocument();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByText(/14 秒後重試/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /停止/ }));
    const dialog = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(dialog).getByRole('button', { name: /確認停止/ }));

    await waitFor(() => expect(cancelCalls).toBe(1));
    expect(await screen.findByText('任務完成切換結果畫面')).toBeInTheDocument();
    expect(await screen.findByText('任務已完成')).toBeInTheDocument();

    // 2. cancelled 任務在一鍵處理頁顯示中性停止狀態卡（不顯示處理失敗）、可下載既有產物並點重新執行
    renderAppAt(['/m/job-oc-cancelled']);
    const cancelledCard = await screen.findByRole('status', { name: '任務已停止' });
    expect(cancelledCard).toBeInTheDocument();
    expect(screen.queryByText('處理失敗')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /下載逐字稿/ })).toBeEnabled();
    expect(screen.getByRole('button', { name: /下載字幕/ })).toBeEnabled();

    await user.click(within(cancelledCard).getByRole('button', { name: /重新執行/ }));
    await waitFor(() => expect(rerunCalls).toBe(1));
    expect(await screen.findByText(/排隊中，前面還有 0 個/)).toBeInTheDocument();
  });
});
