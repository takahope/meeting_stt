import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { API_KEY_STORAGE_KEY, type Schemas } from '../../../api/client';
import {
  makeGlossaryDomain,
  makeGlossaryDomainsResponse,
  makeJob,
  makePipelineSettings,
  makeSettingsAsr,
  makeSettingsLlm,
  makeSystemStatus,
} from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

function makeSegmentsResponse(
  jobId: string,
  segments: Array<Partial<Schemas['JobSegmentOut']>>,
): Schemas['JobSegmentsResponse'] {
  return {
    job_id: jobId,
    segments: segments.map((seg, idx) => ({
      segment_id: idx + 1,
      start: idx * 10,
      end: idx * 10 + 8,
      speaker: `SPEAKER_0${idx}`,
      display_name: null,
      engine_texts: { cohere: '測試文字' },
      llm_corrected_text: '測試文字',
      applied_corrections: [],
      ...seg,
    })),
  };
}

function makeJobListResponse(jobs: Schemas['JobOut'][]): Schemas['JobListResponse'] {
  return {
    jobs,
    total: jobs.length,
    limit: 20,
    offset: 0,
  };
}

function mockNotification(permission: NotificationPermission = 'default') {
  const calls: Array<{ title: string; options?: NotificationOptions }> = [];
  const requestPermission = vi.fn(async () => 'granted' as NotificationPermission);

  class MockNotification {
    static permission: NotificationPermission = permission;
    static requestPermission = requestPermission;
    constructor(title: string, options?: NotificationOptions) {
      calls.push({ title, options });
    }
  }

  Object.defineProperty(globalThis, 'Notification', {
    configurable: true,
    writable: true,
    value: MockNotification,
  });

  return { calls, requestPermission, MockNotification };
}

describe('Ticket 45 一鍵層前端', () => {
  const originalNotification = globalThis.Notification;
  const originalTitle = document.title;

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.title = originalTitle;
    Object.defineProperty(globalThis, 'Notification', {
      configurable: true,
      writable: true,
      value: originalNotification,
    });
  });

  it('系統狀態紅燈時停用拖放區與選檔，並清楚顯示 reasons', async () => {
    server.use(
      http.get('/api/v1/system/status', () =>
        HttpResponse.json(
          makeSystemStatus({
            ready: 'red',
            reasons: ['未安裝 mac extras：mlx_whisper', '磁碟剩餘空間低於 5 GB'],
          }),
        ),
      ),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
    );

    renderAppAt(['/']);

    const dropzone = screen.getByRole('region', { name: '上傳會議錄音' });
    expect(await within(dropzone).findByText('未安裝 mac extras：mlx_whisper')).toBeInTheDocument();
    expect(within(dropzone).getByText('磁碟剩餘空間低於 5 GB')).toBeInTheDocument();

    const fileInput = screen.getByLabelText('選擇錄音檔案') as HTMLInputElement;
    expect(fileInput).toBeDisabled();
    expect(dropzone).toHaveAttribute('data-disabled', 'true');
  });

  it('首頁沿用流程設定中的雲端 ASR、顯示傳輸提示且不顯示引擎選擇卡片', async () => {
    const user = userEvent.setup();
    mockNotification('denied');
    let capturedFields: Record<string, string> = {};
    const cloud: Schemas['AsrProviderOut'] = {
      name: 'gemini-t1', kind: 'gemini-transcribe', model: 'gemini-transcribe-1',
      effective_locality: 'cloud', locality: null, supports_word_timestamps: true,
      whole_audio: true, has_api_key: true, api_key_masked: 'key-…', api_key_env: null,
      auth_mode: 'ai-studio', base_url: null, project: null, location: null,
      max_upload_mb: 24, timeout_sec: 120, mode: 'verbatim',
    };
    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      if (String(input) === '/api/v1/recordings' && init?.method === 'POST' && init.body instanceof FormData) {
        for (const [key, value] of init.body.entries()) {
          if (!(value instanceof File)) capturedFields[key] = String(value);
        }
      }
      return originalFetch(input, init);
    });
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [cloud] })),
      ),
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({
          engines: ['asr:gemini-t1'],
          effective_engines: ['asr:gemini-t1'],
          timing_engine: 'asr:gemini-t1',
          effective_timing_engine: 'asr:gemini-t1',
          engine_languages: { 'asr:gemini-t1': 'auto' },
          effective_engine_languages: { 'asr:gemini-t1': 'auto' },
        })),
      ),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json({ job_id: 'job-cloud-oneclick', job_status: 'queued' }, { status: 202 }),
      ),
      http.get('/api/v1/jobs/job-cloud-oneclick', () =>
        HttpResponse.json(makeJob({ job_id: 'job-cloud-oneclick', available_files: [] })),
      ),
    );
    renderAppAt(['/']);
    expect(screen.queryByText('快速選擇轉錄引擎')).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: '僅限本機' })).not.toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: '啟用 asr:gemini-t1 引擎' })).not.toBeInTheDocument();
    expect(await screen.findByText(/雲端 ASR.*音訊/)).toBeInTheDocument();
    expect(screen.queryByText(/全程本機運算不外傳/)).not.toBeInTheDocument();
    await user.upload(screen.getByLabelText('選擇錄音檔案'), new File(['a'], 'cloud.m4a'));
    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(capturedFields).toHaveProperty('title'));
    expect(capturedFields).not.toHaveProperty('engines');
    expect(capturedFields).not.toHaveProperty('timing_engine');
    expect(capturedFields).not.toHaveProperty('engine_languages');
    expect(capturedFields).not.toHaveProperty('local_only');
  });

  it('全域僅限本機模式阻擋流程設定中的雲端 ASR', async () => {
    const user = userEvent.setup();
    let postCount = 0;
    const cloud: Schemas['AsrProviderOut'] = {
      name: 'gemini-t1', kind: 'gemini-transcribe', model: 'gemini-transcribe-1',
      effective_locality: 'cloud', locality: null, supports_word_timestamps: true,
      whole_audio: true, has_api_key: true, api_key_masked: 'key-…', api_key_env: null,
      auth_mode: 'ai-studio', base_url: null, project: null, location: null,
      max_upload_mb: 24, timeout_sec: 120, mode: 'verbatim',
    };
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'local-only', providers: [cloud] })),
      ),
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({
          engines: ['asr:gemini-t1'], effective_engines: ['asr:gemini-t1'],
          timing_engine: 'asr:gemini-t1', effective_timing_engine: 'asr:gemini-t1',
        })),
      ),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () => {
        postCount += 1;
        return HttpResponse.json({ job_id: 'blocked', job_status: 'queued' });
      }),
    );
    renderAppAt(['/']);
    expect(await screen.findByText(/本次僅限本機，雲端 ASR 將阻擋建立/)).toBeInTheDocument();
    await user.upload(screen.getByLabelText('選擇錄音檔案'), new File(['a'], 'secret.m4a'));
    await user.click(screen.getByRole('button', { name: '開始處理' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/僅限本機.*工作台「流程設定」/);
    expect(postCount).toBe(0);
  });

  it('首頁支援多檔拖放與選檔、預設去副檔名標題、移除單檔、首次請求 Notification 權限並防連點送出', async () => {
    const user = userEvent.setup();
    const { requestPermission } = mockNotification('default');

    const uploaded: Array<{ filename: string; title: string | null }> = [];
    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        const audio = init.body.get('audio') as File | null;
        const title = init.body.get('title');
        uploaded.push({
          filename: audio?.name ?? 'unknown',
          title: typeof title === 'string' ? title : null,
        });
      }
      return originalFetch(input, init);
    });
    let listCalls = 0;

    server.use(
      http.get('/api/v1/jobs', ({ request }) => {
        const url = new URL(request.url);
        expect(url.searchParams.get('kind')).toBe('recording');
        listCalls += 1;
        const jobs: Schemas['JobOut'][] =
          listCalls === 1
            ? [makeJob({ job_id: 'old-1', title: '既有會議', audio_duration_sec: 3661 })]
            : [
                makeJob({
                  job_id: 'job-new-1',
                  title: '12 月資安週會',
                  job_status: 'queued',
                  queue_position: 0,
                }),
                makeJob({
                  job_id: 'job-new-2',
                  title: 'arch_sync',
                  job_status: 'queued',
                  queue_position: 1,
                }),
              ];
        return HttpResponse.json(makeJobListResponse(jobs));
      }),
      http.post('/api/v1/recordings', () => {
        const resp: Schemas['CreateJobAcceptedResponse'] = {
          job_id: `job-new-${uploaded.length}`,
          job_status: 'queued',
        };
        return HttpResponse.json(resp, { status: 202 });
      }),
    );

    renderAppAt(['/']);

    expect(await screen.findByText('既有會議')).toBeInTheDocument();
    expect(screen.getByText('01:01:01')).toBeInTheDocument();

    const file1 = new File(['audio-1'], 'weekly_sec.m4a', { type: 'audio/mp4' });
    const file2 = new File(['audio-2'], 'remove_me.mp3', { type: 'audio/mpeg' });
    const file3 = new File(['audio-3'], 'arch_sync.wav', { type: 'audio/wav' });

    const fileInput = screen.getByLabelText('選擇錄音檔案');
    await user.upload(fileInput, [file1, file2]);

    // 透過拖放加入第三個檔案
    const dropTarget = screen.getByTestId('recording-dropzone');
    fireEvent.drop(dropTarget, {
      dataTransfer: {
        files: [file3],
        types: ['Files'],
      },
    });

    // 預設會議名稱去掉副檔名
    const nameInputs = screen.getAllByLabelText('會議名稱') as HTMLInputElement[];
    expect(nameInputs.map((i) => i.value)).toEqual(['weekly_sec', 'remove_me', 'arch_sync']);

    // 修改第一筆名稱、移除第二筆
    await user.clear(nameInputs[0]);
    await user.type(nameInputs[0], '12 月資安週會');
    await user.click(screen.getByRole('button', { name: '移除 remove_me.mp3' }));

    expect(screen.queryByText('remove_me.mp3')).not.toBeInTheDocument();

    const submitBtn = screen.getByRole('button', { name: '開始處理' });
    // 連續雙擊測試防連點
    fireEvent.click(submitBtn);
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(uploaded).toHaveLength(2);
    });
    expect(uploaded).toEqual([
      { filename: 'weekly_sec.m4a', title: '12 月資安週會' },
      { filename: 'arch_sync.wav', title: 'arch_sync' },
    ]);
    expect(requestPermission).toHaveBeenCalledTimes(1);
    expect(await screen.findByText('12 月資安週會')).toBeInTheDocument();
  });

  it('單檔上傳導向 /m/:id，且已拒絕通知權限時不再詢問，507 顯示後端 detail', async () => {
    const user = userEvent.setup();
    const { requestPermission } = mockNotification('denied');

    let failOnce = true;
    server.use(
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () => {
        if (failOnce) {
          failOnce = false;
          return HttpResponse.json({ detail: '磁碟空間不足，至少需要 5 GB' }, { status: 507 });
        }
        const resp: Schemas['CreateJobAcceptedResponse'] = {
          job_id: 'job-single-1',
          job_status: 'queued',
        };
        return HttpResponse.json(resp, { status: 202 });
      }),
      http.get('/api/v1/jobs/job-single-1', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-single-1',
            title: '單檔會議',
            job_status: 'queued',
            queue_position: 0,
          }),
        ),
      ),
    );

    renderAppAt(['/']);
    await screen.findByText('可以開始');

    const fileInput = screen.getByLabelText('選擇錄音檔案');
    await user.upload(fileInput, new File(['a'], 'single.mp4', { type: 'video/mp4' }));

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    expect(await screen.findByText('磁碟空間不足，至少需要 5 GB')).toBeInTheDocument();
    expect(requestPermission).not.toHaveBeenCalled();

    // 再次送出成功並跳轉 /m/job-single-1
    await user.click(screen.getByRole('button', { name: '開始處理' }));
    expect(await screen.findByText('排隊中，前面還有 0 個（即將開始）')).toBeInTheDocument();
  });

  it('處理中頁輪詢排隊與階段進度、llm_loading、分頁標題、完成後通知且停止輪詢', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { calls: notifications } = mockNotification('granted');

    let pollStep = 0;
    let jobGetCount = 0;

    server.use(
      http.get('/api/v1/jobs/job-poll-1', () => {
        jobGetCount += 1;
        if (pollStep === 0) {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-poll-1',
              title: '週會',
              job_status: 'queued',
              queue_position: 2,
              stage: null,
              stage_progress: null,
              started_at: null,
              finished_at: null,
              available_files: [],
            }),
          );
        }
        if (pollStep === 1) {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-poll-1',
              title: '週會',
              job_status: 'running',
              queue_position: null,
              stage: 'correcting',
              stage_progress: { done: 12, total: 40 },
              llm_loading: true,
              started_at: new Date(Date.now() - 65_000).toISOString(),
              stage_started_at: new Date(Date.now() - 20_000).toISOString(),
              finished_at: null,
              available_files: [],
            }),
          );
        }
        return HttpResponse.json(
          makeJob({
            job_id: 'job-poll-1',
            title: '週會',
            job_status: 'llm_done',
            queue_position: null,
            stage: 'exporting',
            stage_progress: { done: 1, total: 1 },
            llm_loading: false,
            available_files: ['summary', 'transcript', 'srt'],
          }),
        );
      }),
      http.get('/api/v1/jobs/job-poll-1/files/summary', () =>
        HttpResponse.text('## 會議摘要\n完成零信任架構討論。'),
      ),
      http.get('/api/v1/jobs/job-poll-1/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:08,000] [SPEAKER_00]**\n各位早安。'),
      ),
      http.get('/api/v1/jobs/job-poll-1/segments', () =>
        HttpResponse.json(makeSegmentsResponse('job-poll-1', [{ speaker: 'SPEAKER_00' }])),
      ),
    );

    const { unmount } = renderAppAt(['/m/job-poll-1']);

    // 排隊中
    expect(await screen.findByText('排隊中，前面還有 2 個')).toBeInTheDocument();

    // 切換為 running + correcting 12/40 + llm_loading
    pollStep = 1;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });

    expect(await screen.findByText(/校正 12\/40 批/)).toBeInTheDocument();
    expect(screen.getByText('載入語言模型中（首次約 2–3 分鐘）')).toBeInTheDocument();
    expect(screen.getByText('轉錄')).toBeInTheDocument();
    expect(screen.getByText('說話者辨識')).toBeInTheDocument();
    expect(screen.getByText('融合校正')).toBeInTheDocument();
    expect(screen.getByText('會議總結')).toBeInTheDocument();
    expect(screen.getByText('匯出')).toBeInTheDocument();
    expect(document.title).toMatch(/^⏳ \d+% 週會$/);

    // 切換為 llm_done
    pollStep = 2;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });

    expect(await screen.findByText('完成零信任架構討論。')).toBeInTheDocument();
    expect(document.title).toBe('✅ 週會');
    expect(notifications).toHaveLength(1);
    expect(notifications[0].title).toContain('週會');

    // 終止狀態後停止輪詢，也不會重複通知
    const countAfterDone = jobGetCount;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(jobGetCount).toBe(countAfterDone);
    expect(notifications).toHaveLength(1);

    // 卸載時恢復預設標題
    unmount();
    expect(document.title).toBe(originalTitle);
  });

  it('failed 時顯示原因與重試按鈕，點擊重試導向新 /m/:id，標題顯示 ❌', async () => {
    const user = userEvent.setup();
    mockNotification('granted');

    server.use(
      http.get('/api/v1/jobs/job-fail-1', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-fail-1',
            title: '失敗週會',
            job_status: 'failed',
            stage: 'summarizing',
            error_message: 'llama-server 回應逾時',
            available_files: [],
          }),
        ),
      ),
      http.post('/api/v1/jobs/job-fail-1/rerun', () => {
        const resp: Schemas['CreateJobAcceptedResponse'] = {
          job_id: 'job-retry-2',
          job_status: 'queued',
        };
        return HttpResponse.json(resp, { status: 202 });
      }),
      http.get('/api/v1/jobs/job-retry-2', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-retry-2',
            title: '失敗週會',
            job_status: 'queued',
            queue_position: 1,
            available_files: [],
          }),
        ),
      ),
    );

    renderAppAt(['/m/job-fail-1']);

    expect(await screen.findByText('llama-server 回應逾時')).toBeInTheDocument();
    expect(document.title).toBe('❌ 失敗週會');

    await user.click(screen.getByRole('button', { name: '重試' }));
    expect(await screen.findByText('排隊中，前面還有 1 個')).toBeInTheDocument();
  });

  it('結果頁安全渲染 Markdown（不執行 script）、支援下載與說話者改名重載及 400 錯誤呈現', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem(API_KEY_STORAGE_KEY, 'test-bearer-key');

    const createObjectUrlSpy = vi.fn(() => 'blob:mock-download-url');
    const revokeObjectUrlSpy = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectUrlSpy });
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectUrlSpy });

    let renamed = false;
    let downloadAuthHeader: string | null = null;

    server.use(
      http.get('/api/v1/jobs/job-res-1', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-res-1',
            title: '資安評審會',
            job_status: 'llm_done',
            available_files: ['summary', 'transcript', 'srt', 'transcript_docx'],
            request_params: renamed
              ? { speakers: 'SPEAKER_00=王經理,SPEAKER_01=林工程師' }
              : {},
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-res-1/files/summary', () =>
        HttpResponse.text(
          '### 決議事項\n\n- 啟用 **MFA**\n\n<script>window.__xssExecuted = true;</script>\n\n[惡意連結](javascript:alert(1))',
        ),
      ),
      http.get('/api/v1/jobs/job-res-1/files/transcript', () =>
        HttpResponse.text(
          renamed
            ? '**[00:00:01,000 - 00:00:10,000] [王經理]**\n請說明進度。\n\n**[00:00:11,000 - 00:00:20,000] [林工程師]**\n已完成部署。'
            : '**[00:00:01,000 - 00:00:10,000] [SPEAKER_00]**\n請說明進度。\n\n**[00:00:11,000 - 00:00:20,000] [SPEAKER_01]**\n已完成部署。',
        ),
      ),
      http.get('/api/v1/jobs/job-res-1/files/srt', () =>
        HttpResponse.text(
          renamed
            ? '1\n00:00:01,000 --> 00:00:10,000\n[王經理] 請說明進度。'
            : '1\n00:00:01,000 --> 00:00:10,000\n[SPEAKER_00] 請說明進度。',
        ),
      ),
      http.get('/api/v1/jobs/job-res-1/files/transcript_docx', ({ request }) => {
        downloadAuthHeader = request.headers.get('authorization');
        return new HttpResponse(new Uint8Array([80, 75, 3, 4]), {
          status: 200,
          headers: {
            'Content-Type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
          },
        });
      }),
      http.get('/api/v1/jobs/job-res-1/segments', () =>
        HttpResponse.json(
          makeSegmentsResponse('job-res-1', [
            { speaker: 'SPEAKER_00', display_name: renamed ? '王經理' : null },
            { speaker: 'SPEAKER_01', display_name: renamed ? '林工程師' : null },
          ]),
        ),
      ),
      http.put('/api/v1/jobs/job-res-1/speakers', async ({ request }) => {
        const body = (await request.json()) as Record<string, string>;
        if (body.SPEAKER_00 === body.SPEAKER_01 && body.SPEAKER_00) {
          return HttpResponse.json(
            { detail: '說話者名稱不合法：名稱重複，之後將無法分辨' },
            { status: 400 },
          );
        }
        renamed = true;
        const resp: Schemas['PutSpeakersResponse'] = {
          job_id: 'job-res-1',
          speakers: body,
          re_exported_kinds: ['transcript', 'srt', 'transcript_docx'],
        };
        return HttpResponse.json(resp);
      }),
    );

    renderAppAt(['/m/job-res-1']);

    // 安全渲染 Markdown：決議事項與 MFA 出現，但 <script> 不成為 DOM script 元素
    expect(await screen.findByText('決議事項')).toBeInTheDocument();
    expect(screen.getByText('MFA')).toBeInTheDocument();
    expect(document.querySelector('script')).toBeNull();
    expect((window as unknown as { __xssExecuted?: boolean }).__xssExecuted).toBeUndefined();

    // 確認逐字稿與工作台連結
    expect(await screen.findByText('請說明進度。')).toBeInTheDocument();
    const studioLink = screen.getByRole('link', { name: /需要校對用詞？在工作台逐段審閱/ });
    expect(studioLink).toHaveAttribute('href', '/studio/jobs/job-res-1/review');
    expect(screen.getByText('總結內容不會隨改名更新')).toBeInTheDocument();

    // 測試帶授權標頭下載 docx
    await user.click(screen.getByRole('button', { name: /Word \(\.docx\)/ }));
    await waitFor(() => {
      expect(downloadAuthHeader).toBe('Bearer test-bearer-key');
      expect(createObjectUrlSpy).toHaveBeenCalledTimes(1);
    });

    // 測試說話者命名 400 錯誤在欄位區顯示，不觸發全域 error toast
    const speakerSection = screen.getByRole('region', { name: '說話者命名' });
    const spk0Input = within(speakerSection).getByLabelText('SPEAKER_00');
    const spk1Input = within(speakerSection).getByLabelText('SPEAKER_01');

    await user.clear(spk0Input);
    await user.type(spk0Input, '重複姓名');
    await user.clear(spk1Input);
    await user.type(spk1Input, '重複姓名');
    await user.click(within(speakerSection).getByRole('button', { name: '套用' }));

    expect(
      await within(speakerSection).findByText('說話者名稱不合法：名稱重複，之後將無法分辨'),
    ).toBeInTheDocument();

    // 改為合法名稱並套用
    await user.clear(spk0Input);
    await user.type(spk0Input, '王經理');
    await user.clear(spk1Input);
    await user.type(spk1Input, '林工程師');
    await user.click(within(speakerSection).getByRole('button', { name: '套用' }));

    // 逐字稿重新載入顯示新名稱
    const transcriptPanel = screen.getByRole('region', { name: '逐字稿與字幕' });
    expect(await within(transcriptPanel).findByText('王經理')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('林工程師')).toBeInTheDocument();

    // 切換到字幕分頁，確認字幕也重新載入新名稱
    await user.click(within(transcriptPanel).getByRole('tab', { name: '字幕' }));
    expect(await within(transcriptPanel).findByText(/\[王經理\] 請說明進度。/)).toBeInTheDocument();
  });

  it('首頁最近的會議有進行中任務時自動輪詢並可點擊進入 /m/:id', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let pollCount = 0;
    server.use(
      http.get('/api/v1/jobs', () => {
        pollCount += 1;
        return HttpResponse.json(
          makeJobListResponse([
            makeJob({
              job_id: 'job-recent-1',
              title: '週會錄音',
              job_status: pollCount === 1 ? 'running' : 'llm_done',
              stage: 'correcting',
              stage_progress: { done: 5, total: 10 },
              audio_duration_sec: 300,
            }),
          ]),
        );
      }),
      http.get('/api/v1/jobs/job-recent-1', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-recent-1',
            title: '週會錄音',
            job_status: 'human_reviewed',
            available_files: ['transcript'],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-recent-1/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n審閱定稿內容。'),
      ),
      http.get('/api/v1/jobs/job-recent-1/segments', () =>
        HttpResponse.json({ detail: '無 segments' }, { status: 404 }),
      ),
    );

    renderAppAt(['/']);

    expect(await screen.findByText('週會錄音')).toBeInTheDocument();
    expect(screen.getByText('處理中 · 融合校正 5/10')).toBeInTheDocument();

    // 2 秒輪詢更新為已完成
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByText('已完成')).toBeInTheDocument();
    expect(pollCount).toBeGreaterThanOrEqual(2);

    // 點擊會議進入 /m/:id，無 segments 時仍從逐字稿擷取 SPEAKER_00
    await user.click(screen.getByRole('link', { name: '週會錄音' }));
    expect(await screen.findByText('審閱定稿內容。')).toBeInTheDocument();
    const speakerSection = screen.getByRole('region', { name: '說話者命名' });
    expect(await within(speakerSection).findByLabelText('SPEAKER_00')).toBeInTheDocument();
  });

  it('首頁近期會議列顯示 cancelling／cancelled 與補產總結中任務停止按鈕、確認對話框、409 刷新並於總結活躍期間持續輪詢', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let mainCalls = 0;
    let sumCalls = 0;
    let listCalls = 0;
    let sumState: 'running' | 'cancelling' | 'cancelled' = 'running';
    let mainState: 'running' | 'llm_done' = 'running';

    server.use(
      http.get('/api/v1/jobs', () => {
        listCalls += 1;
        return HttpResponse.json(
          makeJobListResponse([
            makeJob({
              job_id: 'oc-q',
              title: '排隊錄音甲',
              job_status: 'queued',
              queue_position: 1,
            }),
            makeJob({
              job_id: 'oc-run',
              title: '處理錄音乙',
              job_status: mainState,
              stage: mainState === 'running' ? 'transcribing' : null,
            }),
            makeJob({
              job_id: 'oc-cing',
              title: '停止中錄音丙',
              job_status: 'cancelling',
            }),
            makeJob({
              job_id: 'oc-ced',
              title: '已停止錄音丁',
              job_status: 'cancelled',
            }),
            makeJob({
              job_id: 'oc-sum',
              title: '補產總結錄音戊',
              job_status: 'llm_done',
              summary_status: sumState,
              available_files: ['srt', 'transcript'],
            }),
          ]),
        );
      }),
      http.post('/api/v1/jobs/:jobId/cancel', ({ params }) => {
        mainCalls += 1;
        if (params.jobId === 'oc-run') {
          mainState = 'llm_done';
          return HttpResponse.json({ detail: '任務已完成' }, { status: 409 });
        }
        return HttpResponse.json(
          { job_id: String(params.jobId), job_status: 'cancelled' } satisfies Schemas['CancelJobResponse'],
          { status: 202 },
        );
      }),
      http.post('/api/v1/jobs/:jobId/summarize/cancel', ({ params }) => {
        sumCalls += 1;
        sumState = 'cancelling';
        return HttpResponse.json(
          { job_id: String(params.jobId), summary_status: 'cancelling' } satisfies Schemas['CancelSummarizeResponse'],
          { status: 202 },
        );
      }),
    );

    renderAppAt(['/']);

    expect(await screen.findByText('排隊錄音甲')).toBeInTheDocument();
    expect(screen.getByText('已停止')).toBeInTheDocument();
    expect(screen.getByText('補產總結中')).toBeInTheDocument();

    // 1. cancelling 任務顯示「停止中…」且停止按鈕禁用
    const cingRow = screen.getByText('停止中錄音丙').closest('tr')!;
    const cingStopBtn = within(cingRow).getByRole('button', { name: /停止/ });
    expect(within(cingRow).getAllByText('停止中…').length).toBeGreaterThanOrEqual(2);
    expect(cingStopBtn).toBeDisabled();
    expect(cingStopBtn).toHaveTextContent('停止中…');

    // 2. 已停止任務不顯示停止按鈕
    const cedRow = screen.getByText('已停止錄音丁').closest('tr')!;
    expect(within(cedRow).queryByRole('button', { name: /停止/ })).not.toBeInTheDocument();

    // 3. 排隊任務直接送出 /cancel（不開確認框、不導頁）
    const qRow = screen.getByText('排隊錄音甲').closest('tr')!;
    await user.click(within(qRow).getByRole('button', { name: /停止/ }));
    await waitFor(() => expect(mainCalls).toBe(1));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: '上傳會議錄音' })).toBeInTheDocument();

    // 4. 補產總結中任務點擊停止 → 確認 → 呼叫 /summarize/cancel → 轉為停止總結中… 且持續背景輪詢
    const sumRow = screen.getByText('補產總結錄音戊').closest('tr')!;
    await user.click(within(sumRow).getByRole('button', { name: /停止/ }));
    const sumDialog = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(sumDialog).getByRole('button', { name: /確認停止/ }));
    await waitFor(() => expect(sumCalls).toBe(1));

    expect(await screen.findByText('停止總結中…')).toBeInTheDocument();
    const callsWhileCancelling = listCalls;
    sumState = 'cancelled';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(listCalls).toBeGreaterThan(callsWhileCancelling);

    // 5. 執行中主任務點擊停止 → 確認 → 收到 409 自動刷新並提示
    const callsBefore409 = listCalls;
    const runRow = screen.getByText('處理錄音乙').closest('tr')!;
    await user.click(within(runRow).getByRole('button', { name: /停止/ }));
    const mainDialog = await screen.findByRole('dialog', { name: /停止/ });
    await user.click(within(mainDialog).getByRole('button', { name: /確認停止/ }));
    await waitFor(() => expect(mainCalls).toBe(2));
    expect(await screen.findByText('任務已完成')).toBeInTheDocument();
    await waitFor(() => expect(listCalls).toBeGreaterThan(callsBefore409));
  });
});

describe('Ticket 49 一鍵結果頁單獨補產會議總結', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('無總結時顯示「產生會議總結」按鈕（不顯示模型名稱），點擊送出 {} 並輪詢至完成自動顯示總結', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

    let phase: 'idle' | 'queued' | 'loading' | 'running' | 'done' = 'idle';
    let postBody: unknown = 'UNSET';

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            summary_llm: 'profile:secret-model-name',
            docx: true,
          }),
        ),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(
          makeSettingsLlm({
            privacy: 'local-only',
            summary_llm: 'profile:secret-model-name',
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-on-1', () => {
        if (phase === 'idle') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-on-1',
              job_status: 'llm_done',
              available_files: ['transcript', 'srt'],
              can_summarize: true,
            }),
          );
        }
        if (phase === 'queued') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-on-1',
              job_status: 'llm_done',
              available_files: ['transcript', 'srt'],
              can_summarize: true,
              summary_status: 'queued',
              summary_queue_position: 2,
            }),
          );
        }
        if (phase === 'loading') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-on-1',
              job_status: 'llm_done',
              available_files: ['transcript', 'srt'],
              can_summarize: true,
              summary_status: 'running',
              llm_loading: true,
            }),
          );
        }
        if (phase === 'running') {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-on-1',
              job_status: 'llm_done',
              available_files: ['transcript', 'srt'],
              can_summarize: true,
              summary_status: 'running',
              llm_loading: false,
            }),
          );
        }
        return HttpResponse.json(
          makeJob({
            job_id: 'job-on-1',
            job_status: 'llm_done',
            available_files: ['transcript', 'srt', 'summary'],
            can_summarize: false,
          }),
        );
      }),
      http.post('/api/v1/jobs/job-on-1/summarize', async ({ request }) => {
        postBody = await request.json();
        phase = 'queued';
        return HttpResponse.json(
          { job_id: 'job-on-1', summary_status: 'queued' } satisfies Schemas['SummarizeJobAcceptedResponse'],
          { status: 202 },
        );
      }),
      http.get('/api/v1/jobs/job-on-1/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n逐字稿保持顯示。'),
      ),
      http.get('/api/v1/jobs/job-on-1/files/summary', () =>
        HttpResponse.text('### 會議決議\n\n- 完成單獨補產功能'),
      ),
      http.get('/api/v1/jobs/job-on-1/segments', () =>
        HttpResponse.json(makeSegmentsResponse('job-on-1', [{ speaker: 'SPEAKER_00' }])),
      ),
    );

    renderAppAt(['/m/job-on-1']);

    const summaryCard = await screen.findByRole('region', { name: '會議總結' });
    const genBtn = await within(summaryCard).findByRole('button', { name: '產生會議總結' });
    expect(genBtn).toBeEnabled();
    // 一鍵頁面絕不顯示模型名稱
    expect(summaryCard).not.toHaveTextContent('secret-model-name');
    expect(summaryCard).not.toHaveTextContent('lmstudio');

    await user.click(genBtn);
    await waitFor(() => {
      expect(postBody).toEqual({});
    });

    expect(await within(summaryCard).findByText(/排隊中，前面還有 2 個/)).toBeInTheDocument();
    // 等待期間仍可繼續閱讀逐字稿
    expect(screen.getByText('逐字稿保持顯示。')).toBeInTheDocument();

    phase = 'loading';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await within(summaryCard).findByText(/載入語言模型中/)).toBeInTheDocument();

    phase = 'running';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await within(summaryCard).findByText(/正在產生會議總結/)).toBeInTheDocument();

    phase = 'done';
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await within(summaryCard).findByText('會議決議')).toBeInTheDocument();
    expect(within(summaryCard).getByText('完成單獨補產功能')).toBeInTheDocument();
    expect(within(summaryCard).queryByRole('button', { name: '產生會議總結' })).not.toBeInTheDocument();
    expect(await screen.findByText('會議總結已產生')).toBeInTheDocument();
  });

  it('外部 CLI 任務與 local-only 未設模型時停用按鈕並顯示對應原因／引導連結', async () => {
    // 1. 外部 CLI 任務（can_summarize = false）
    server.use(
      http.get('/api/v1/jobs/job-cli-1', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-cli-1',
            available_files: ['transcript', 'srt'],
            can_summarize: false,
            summarize_disabled_reason: '外部 CLI 任務不支援透過網頁寫入檔案',
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-cli-1/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n外部內容'),
      ),
      http.get('/api/v1/jobs/job-cli-1/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    const view1 = renderAppAt(['/m/job-cli-1']);
    const card1 = await screen.findByRole('region', { name: '會議總結' });
    const btn1 = await within(card1).findByRole('button', { name: '產生會議總結' });
    expect(btn1).toBeDisabled();
    expect(within(card1).getByText('外部 CLI 任務不支援透過網頁寫入檔案')).toBeInTheDocument();
    view1.unmount();

    // 2. local-only 且未設定任何總結模型
    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({ summary_llm: null })),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(
          makeSettingsLlm({
            privacy: 'local-only',
            summary_llm: null,
            llm: null,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-no-llm', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-no-llm',
            available_files: ['transcript', 'srt'],
            can_summarize: true,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-no-llm/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n本機內容'),
      ),
      http.get('/api/v1/jobs/job-no-llm/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    renderAppAt(['/m/job-no-llm']);
    const card2 = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(card2).findByText(/請先至工作台設定總結模型/)).toBeInTheDocument();
    expect(within(card2).getByRole('button', { name: '產生會議總結' })).toBeDisabled();
    const settingsLink = within(card2).getByRole('link', { name: '前往設定' });
    expect(settingsLink).toHaveAttribute('href', '/studio/settings/llm');
  });

  it('補產失敗時僅在總結卡片內顯示錯誤與重試按鈕，保留已審閱徽章與逐字稿，重試可成功', async () => {
    const user = userEvent.setup();
    let retried = false;

    server.use(
      http.get('/api/v1/jobs/job-fail-sum', () => {
        if (!retried) {
          return HttpResponse.json(
            makeJob({
              job_id: 'job-fail-sum',
              job_status: 'human_reviewed',
              available_files: ['transcript', 'srt'],
              can_summarize: true,
              summary_status: 'failed',
              summary_error: '本機 LLM 服務無法連線',
            }),
          );
        }
        return HttpResponse.json(
          makeJob({
            job_id: 'job-fail-sum',
            job_status: 'human_reviewed',
            available_files: ['transcript', 'srt', 'summary'],
            can_summarize: false,
          }),
        );
      }),
      http.post('/api/v1/jobs/job-fail-sum/summarize', () => {
        retried = true;
        return HttpResponse.json(
          { job_id: 'job-fail-sum', summary_status: 'queued' } satisfies Schemas['SummarizeJobAcceptedResponse'],
          { status: 202 },
        );
      }),
      http.get('/api/v1/jobs/job-fail-sum/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n已審閱逐字稿內容。'),
      ),
      http.get('/api/v1/jobs/job-fail-sum/files/summary', () =>
        HttpResponse.text('### 重試成功總結\n\n- 正常完成'),
      ),
      http.get('/api/v1/jobs/job-fail-sum/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    renderAppAt(['/m/job-fail-sum']);

    const card = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(card).findByText('本機 LLM 服務無法連線')).toBeInTheDocument();
    // 保留已審閱狀態與逐字稿
    expect(screen.getByText('已審閱')).toBeInTheDocument();
    expect(await screen.findByText('已審閱逐字稿內容。')).toBeInTheDocument();

    await user.click(within(card).getByRole('button', { name: '重試' }));
    expect(await within(card).findByText('重試成功總結')).toBeInTheDocument();
    expect(within(card).getByText('正常完成')).toBeInTheDocument();
  });

  it('local_only=true 任務在全域 allow-cloud + 預設雲端模型時停用按鈕並顯示設定提示（含 failed 分支），且 400/409 不跳全域 toast', async () => {
    const user = userEvent.setup();
    let failBranch = false;

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            summary_llm: 'profile:cloud_gpt',
          }),
        ),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(
          makeSettingsLlm({
            privacy: 'allow-cloud',
            summary_llm: 'profile:cloud_gpt',
            providers: [
              {
                name: 'cloud_gpt',
                kind: 'openai-compat',
                base_url: 'https://api.example.com/v1',
                model: 'gpt-4o',
                locality: 'cloud',
                effective_locality: 'cloud',
                api_key_set: true,
                api_key_masked: 'sk-***',
                api_key_env: null,
                model_path: null,
                correction_thinking: false,
                summary_thinking: false,
                idle_timeout_min: 10,
                extra_args: [],
              },
            ],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-local-cloud-default', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-local-cloud-default',
            available_files: ['transcript', 'srt'],
            can_summarize: true,
            request_params: { local_only: true },
            summary_status: failBranch ? 'failed' : null,
            summary_error: failBranch ? '先前總結失敗' : null,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-local-cloud-default/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n機密逐字稿'),
      ),
      http.get('/api/v1/jobs/job-local-cloud-default/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    const view1 = renderAppAt(['/m/job-local-cloud-default']);
    const card1 = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(card1).findByText(/請先至工作台設定總結模型/)).toBeInTheDocument();
    expect(within(card1).getByRole('link', { name: '前往設定' })).toHaveAttribute(
      'href',
      '/studio/settings/llm',
    );
    expect(within(card1).getByRole('button', { name: '產生會議總結' })).toBeDisabled();
    expect(card1).not.toHaveTextContent('cloud_gpt');
    view1.unmount();

    // failed 分支同樣於重試按鈕旁顯示設定提示與停用按鈕
    failBranch = true;
    const view2 = renderAppAt(['/m/job-local-cloud-default']);
    const card2 = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(card2).findByText('先前總結失敗')).toBeInTheDocument();
    expect(await within(card2).findByText(/請先至工作台設定總結模型/)).toBeInTheDocument();
    expect(within(card2).getByRole('link', { name: '前往設定' })).toHaveAttribute(
      'href',
      '/studio/settings/llm',
    );
    expect(within(card2).getByRole('button', { name: '重試' })).toBeDisabled();
    view2.unmount();

    // 400 / 409 只顯示在總結卡片內 role="alert"，不跳出全域 toast
    let errorStatus = 400;
    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({ summary_llm: 'profile:lmstudio' })),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(
          makeSettingsLlm({
            privacy: 'allow-cloud',
            summary_llm: 'profile:lmstudio',
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-err-silent', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-err-silent',
            available_files: ['transcript', 'srt'],
            can_summarize: true,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-err-silent/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n逐字稿'),
      ),
      http.get('/api/v1/jobs/job-err-silent/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.post('/api/v1/jobs/job-err-silent/summarize', () =>
        HttpResponse.json(
          {
            detail: errorStatus === 400 ? 'local-only 模式下不允許使用雲端模型' : '此任務已有會議總結正在排隊或產生中',
          },
          { status: errorStatus },
        ),
      ),
    );

    renderAppAt(['/m/job-err-silent']);
    const card3 = await screen.findByRole('region', { name: '會議總結' });
    const toastRegion = screen.getByRole('region', { name: '系統通知' });

    await user.click(await within(card3).findByRole('button', { name: '產生會議總結' }));
    expect(
      await within(card3).findByText('local-only 模式下不允許使用雲端模型'),
    ).toBeInTheDocument();
    expect(
      within(toastRegion).queryByText('local-only 模式下不允許使用雲端模型'),
    ).not.toBeInTheDocument();

    errorStatus = 409;
    await user.click(within(card3).getByRole('button', { name: '產生會議總結' }));
    expect(
      await within(card3).findByText('此任務已有會議總結正在排隊或產生中'),
    ).toBeInTheDocument();
    expect(
      within(toastRegion).queryByText('此任務已有會議總結正在排隊或產生中'),
    ).not.toBeInTheDocument();
  });

  it('summary_queue_position === 0 顯示排隊中前面還有 0 個，且極快完成仍會顯示完成 toast、初次已有總結則不誤觸發', async () => {
    const user = userEvent.setup();
    let hasSummary = false;

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(makePipelineSettings({ summary_llm: 'profile:lmstudio' })),
      ),
      http.get('/api/v1/settings/llm', () =>
        HttpResponse.json(makeSettingsLlm({ privacy: 'local-only', summary_llm: 'profile:lmstudio' })),
      ),
      http.get('/api/v1/jobs/job-fast-sum', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-fast-sum',
            available_files: hasSummary ? ['transcript', 'srt', 'summary'] : ['transcript', 'srt'],
            can_summarize: !hasSummary,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-fast-sum/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n快速完成測試'),
      ),
      http.get('/api/v1/jobs/job-fast-sum/files/summary', () =>
        HttpResponse.text('### 極快完成總結'),
      ),
      http.get('/api/v1/jobs/job-fast-sum/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.post('/api/v1/jobs/job-fast-sum/summarize', () => {
        // 模擬後端在第一次輪詢前已完成（未曾見過 queued/running）
        hasSummary = true;
        return HttpResponse.json(
          { job_id: 'job-fast-sum', summary_status: 'queued' } satisfies Schemas['SummarizeJobAcceptedResponse'],
          { status: 202 },
        );
      }),
    );

    const view1 = renderAppAt(['/m/job-fast-sum']);
    const card1 = await screen.findByRole('region', { name: '會議總結' });
    await user.click(await within(card1).findByRole('button', { name: '產生會議總結' }));

    expect(await within(card1).findByText('極快完成總結')).toBeInTheDocument();
    expect(await screen.findByText('會議總結已產生')).toBeInTheDocument();
    view1.unmount();

    // 初次載入已有總結不觸發 toast，且 summary_queue_position === 0 顯示前面還有 0 個
    server.use(
      http.get('/api/v1/jobs/job-pre-sum', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-pre-sum',
            available_files: ['transcript', 'srt', 'summary'],
            can_summarize: false,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-pre-sum/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n既有內容'),
      ),
      http.get('/api/v1/jobs/job-pre-sum/files/summary', () =>
        HttpResponse.text('### 既有總結'),
      ),
      http.get('/api/v1/jobs/job-pre-sum/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
      http.get('/api/v1/jobs/job-q0', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-q0',
            available_files: ['transcript', 'srt'],
            can_summarize: true,
            summary_status: 'queued',
            summary_queue_position: 0,
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-q0/files/transcript', () =>
        HttpResponse.text('**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n排隊內容'),
      ),
      http.get('/api/v1/jobs/job-q0/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    const view2 = renderAppAt(['/m/job-pre-sum']);
    expect(await screen.findByText('既有總結')).toBeInTheDocument();
    const toastRegion2 = screen.getByRole('region', { name: '系統通知' });
    expect(within(toastRegion2).queryByText('會議總結已產生')).not.toBeInTheDocument();
    view2.unmount();

    renderAppAt(['/m/job-q0']);
    const q0Card = await screen.findByRole('region', { name: '會議總結' });
    expect(await within(q0Card).findByText('排隊中，前面還有 0 個…')).toBeInTheDocument();
  });
});

describe('Ticket 51 一鍵層說話者辨識開關與無說話者呈現', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('一鍵首頁「辨識不同說話者」跟隨流程設定、未切換不送 diarization、取消勾選送 none 且不改寫全域設定', async () => {
    const user = userEvent.setup();
    const sentForms: Array<{ filename: string; diarization: FormDataEntryValue | null }> = [];
    let pipelinePutCalls = 0;

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        const audio = init.body.get('audio') as File | null;
        sentForms.push({
          filename: audio?.name ?? 'unknown',
          diarization: init.body.get('diarization'),
        });
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            diarization: 'nemotron3',
            effective_diarization: 'nemotron3',
          }),
        ),
      ),
      http.put('/api/v1/settings/pipeline', () => {
        pipelinePutCalls += 1;
        return HttpResponse.json(makePipelineSettings());
      }),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json(
          { job_id: `job-b-${sentForms.length}`, job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        ),
      ),
    );

    renderAppAt(['/']);

    // 未選檔時不顯示「辨識不同說話者」勾選框
    await screen.findByText('可以開始');
    expect(screen.queryByLabelText('辨識不同說話者')).not.toBeInTheDocument();

    // 1) 選入兩檔，未手動切換開關 → 預設勾選，送出時不附加 diarization 欄位
    const fileInput = screen.getByLabelText('選擇錄音檔案');
    await user.upload(fileInput, [
      new File(['a'], 'a.m4a', { type: 'audio/mp4' }),
      new File(['b'], 'b.m4a', { type: 'audio/mp4' }),
    ]);

    const checkbox = screen.getByLabelText('辨識不同說話者') as HTMLInputElement;
    expect(checkbox.checked).toBe(true);

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentForms).toHaveLength(2));
    expect(sentForms).toEqual([
      { filename: 'a.m4a', diarization: null },
      { filename: 'b.m4a', diarization: null },
    ]);

    // 2) 再次選入兩檔並取消勾選 → 整批皆附帶 diarization=none，且完成後重設為跟隨流程設定
    sentForms.length = 0;
    await user.upload(fileInput, [
      new File(['c'], 'c.m4a', { type: 'audio/mp4' }),
      new File(['d'], 'd.m4a', { type: 'audio/mp4' }),
    ]);

    const checkbox2 = screen.getByLabelText('辨識不同說話者') as HTMLInputElement;
    expect(checkbox2.checked).toBe(true);
    await user.click(checkbox2);
    expect(checkbox2.checked).toBe(false);

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentForms).toHaveLength(2));
    expect(sentForms).toEqual([
      { filename: 'c.m4a', diarization: 'none' },
      { filename: 'd.m4a', diarization: 'none' },
    ]);
    expect(pipelinePutCalls).toBe(0);

    // 清空佇列後重新選檔，應已重設回跟隨流程設定（勾選）
    await user.upload(fileInput, [new File(['e'], 'e.m4a', { type: 'audio/mp4' })]);
    const checkbox3 = screen.getByLabelText('辨識不同說話者') as HTMLInputElement;
    expect(checkbox3.checked).toBe(true);
  });

  it('全域流程設定為 none 時一鍵首頁預設不勾選，臨時勾選送出 nemotron3；全域為 pyannote-community-1 時重勾送回 pyannote-community-1', async () => {
    const user = userEvent.setup();
    const sentDiarizations: Array<FormDataEntryValue | null> = [];

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        sentDiarizations.push(init.body.get('diarization'));
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            diarization: 'none',
            effective_diarization: 'none',
          }),
        ),
      ),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json(
          { job_id: `job-t-${sentDiarizations.length}`, job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        ),
      ),
    );

    const view1 = renderAppAt(['/']);
    await screen.findByText('可以開始');

    await user.upload(screen.getByLabelText('選擇錄音檔案'), [
      new File(['1'], 'one.m4a', { type: 'audio/mp4' }),
      new File(['2'], 'two.m4a', { type: 'audio/mp4' }),
    ]);

    const cb = screen.getByLabelText('辨識不同說話者') as HTMLInputElement;
    await waitFor(() => expect(cb.checked).toBe(false));

    // 臨時勾選 → 送出 nemotron3
    await user.click(cb);
    expect(cb.checked).toBe(true);
    await user.click(screen.getByRole('button', { name: '開始處理' }));

    await waitFor(() => expect(sentDiarizations).toEqual(['nemotron3', 'nemotron3']));
    view1.unmount();

    // 全域設定為 pyannote-community-1：取消再勾選應送出 pyannote-community-1
    sentDiarizations.length = 0;
    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            diarization: 'pyannote-community-1',
            effective_diarization: 'pyannote-community-1',
          }),
        ),
      ),
    );

    renderAppAt(['/']);
    await screen.findByText('可以開始');
    await user.upload(screen.getByLabelText('選擇錄音檔案'), [
      new File(['3'], 'three.m4a', { type: 'audio/mp4' }),
      new File(['4'], 'four.m4a', { type: 'audio/mp4' }),
    ]);

    const cb2 = screen.getByLabelText('辨識不同說話者') as HTMLInputElement;
    expect(cb2.checked).toBe(true);
    await user.click(cb2);
    await user.click(cb2);
    await user.click(screen.getByRole('button', { name: '開始處理' }));

    await waitFor(() =>
      expect(sentDiarizations).toEqual(['pyannote-community-1', 'pyannote-community-1']),
    );
  });

  it('處理中頁在 diarization_enabled=false 時移除「說話者辨識」步驟並依四步驟計算進度', async () => {
    server.use(
      http.get('/api/v1/jobs/job-nodiar-run', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-nodiar-run',
            title: '單人演講',
            job_status: 'running',
            stage: 'correcting',
            stage_progress: { done: 2, total: 4 },
            diarization_enabled: false,
            available_files: [],
          }),
        ),
      ),
    );

    renderAppAt(['/m/job-nodiar-run']);

    const stepsRegion = await screen.findByRole('region', { name: '處理步驟' });
    const list = within(stepsRegion).getByRole('list');
    const items = within(list).getAllByRole('listitem');
    expect(items).toHaveLength(4);
    expect(list.className).toContain('grid-cols-4');
    expect(within(list).getByText('轉錄')).toBeInTheDocument();
    expect(within(list).queryByText('說話者辨識')).not.toBeInTheDocument();
    expect(within(list).getByText('融合校正')).toBeInTheDocument();
    expect(within(list).getByText('會議總結')).toBeInTheDocument();
    expect(within(list).getByText('匯出')).toBeInTheDocument();

    // correcting 為四步驟中第 2 步 (index 1)：25% + (2/4)*25% = 38%
    const progressbar = within(stepsRegion).getByRole('progressbar');
    expect(progressbar).toHaveAttribute('aria-valuenow', '38');
    expect(within(stepsRegion).getByText('38%')).toBeInTheDocument();
  });

  it('結果頁在 diarization_enabled=false 時隱藏說話者命名卡片、改單欄全寬且正常分段渲染無說話者逐字稿', async () => {
    server.use(
      http.get('/api/v1/jobs/job-nodiar-done', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-nodiar-done',
            title: '教育訓練錄音',
            job_status: 'llm_done',
            diarization_enabled: false,
            available_files: ['summary', 'transcript', 'srt'],
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-nodiar-done/files/summary', () =>
        HttpResponse.text('### 課程重點\n\n- 完成系統導入說明'),
      ),
      http.get('/api/v1/jobs/job-nodiar-done/files/transcript', () =>
        HttpResponse.text(
          '<!-- meeting-job: job-nodiar-done -->\n\n**[00:00:01,000 - 00:00:10,000]**\n大家好，歡迎參加今天的訓練。\n\n**[00:00:12,500 - 00:00:25,000]**\n接著說明第二個章節。',
        ),
      ),
      http.get('/api/v1/jobs/job-nodiar-done/segments', () =>
        HttpResponse.json({
          ...makeSegmentsResponse('job-nodiar-done', [{ speaker: 'SPEAKER_00' }]),
          diarization_backend: 'none',
        }),
      ),
    );

    renderAppAt(['/m/job-nodiar-done']);

    const transcriptPanel = await screen.findByRole('region', { name: '逐字稿與字幕' });
    expect(await within(transcriptPanel).findByText('大家好，歡迎參加今天的訓練。')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('接著說明第二個章節。')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('00:00:01')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('00:00:12')).toBeInTheDocument();
    expect(within(transcriptPanel).queryByText(/SPEAKER_/)).not.toBeInTheDocument();

    // 不顯示右側說話者命名卡片，下半部改為單欄（無 lg:grid-cols-[1fr_320px]）
    expect(screen.queryByRole('region', { name: '說話者命名' })).not.toBeInTheDocument();
    expect(transcriptPanel.parentElement?.className).not.toContain('lg:grid-cols-[1fr_320px]');
  });

  it('結果頁在無任何說話者標籤且逐字稿段落皆無說話者時，即使 diarization_enabled 未為 false 亦隱藏說話者命名卡片', async () => {
    server.use(
      http.get('/api/v1/jobs/job-nodiar-fallback', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-nodiar-fallback',
            title: '舊任務無說話者',
            job_status: 'llm_done',
            diarization_enabled: true,
            available_files: ['transcript'],
            request_params: {},
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-nodiar-fallback/files/transcript', () =>
        HttpResponse.text('**[00:01:05,000 - 00:01:20,000]**\n純文字內容。'),
      ),
      http.get('/api/v1/jobs/job-nodiar-fallback/segments', () =>
        HttpResponse.json({ detail: '無' }, { status: 404 }),
      ),
    );

    renderAppAt(['/m/job-nodiar-fallback']);

    const transcriptPanel = await screen.findByRole('region', { name: '逐字稿與字幕' });
    expect(await within(transcriptPanel).findByText('純文字內容。')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('00:01:05')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '說話者命名' })).not.toBeInTheDocument();
  });

  it('一鍵層首頁與單一會議頁不將 pending 任務視為進行中輪詢狀態', async () => {
    vi.useFakeTimers();
    let listFetches = 0;
    let detailFetches = 0;

    server.use(
      http.get('/api/v1/jobs', () => {
        listFetches += 1;
        return HttpResponse.json(
          makeJobListResponse([
            makeJob({
              job_id: 'job-oc-pending',
              title: '殘留待處理錄音',
              job_status: 'pending',
              available_files: [],
            }),
          ]),
        );
      }),
      http.get('/api/v1/jobs/job-oc-pending', () => {
        detailFetches += 1;
        return HttpResponse.json(
          makeJob({
            job_id: 'job-oc-pending',
            title: '殘留待處理錄音',
            job_status: 'pending',
            available_files: [],
          }),
        );
      }),
    );

    const homeView = renderAppAt(['/']);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(listFetches).toBe(1);
    expect(screen.getByText('待處理')).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(listFetches).toBe(1);
    homeView.unmount();

    const meetingView = renderAppAt(['/m/job-oc-pending']);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(detailFetches).toBe(1);
    expect(screen.getAllByText('待處理').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('處理中')).not.toBeInTheDocument();
    expect(screen.queryByText('正在處理會議錄音')).not.toBeInTheDocument();
    expect(screen.queryByText(/排隊中/)).not.toBeInTheDocument();
    expect(screen.queryByText(/準備開始處理/)).not.toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
    expect(document.title).toBe('殘留待處理錄音');
    expect(document.title).not.toContain('⏳');
    const studioJobLink = screen.getByRole('link', { name: '前往工作台檢視' });
    expect(studioJobLink).toHaveAttribute('href', '/studio/jobs/job-oc-pending');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(detailFetches).toBe(1);
    meetingView.unmount();
  });
});

describe('Ticket 58 一鍵首頁領域選擇與快捷新增', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('待轉錄佇列顯示領域選單預設帶入 effective_domain、改選不被輪詢覆寫、送出單次覆寫不改全域設定且不更動最近的會議欄位', async () => {
    const user = userEvent.setup();
    const sentForms: Array<{ filename: string; domain: FormDataEntryValue | null }> = [];
    let pipelinePutCalls = 0;

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        const audio = init.body.get('audio') as File | null;
        sentForms.push({
          filename: audio?.name ?? 'unknown',
          domain: init.body.get('domain'),
        });
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            domain: null,
            effective_domain: '半導體',
          }),
        ),
      ),
      http.put('/api/v1/settings/pipeline', () => {
        pipelinePutCalls += 1;
        return HttpResponse.json(makePipelineSettings());
      }),
      http.get('/api/v1/glossary/domains', () =>
        HttpResponse.json(
          makeGlossaryDomainsResponse([
            makeGlossaryDomain({ name: '資安', is_default: false }),
            makeGlossaryDomain({ name: '半導體', is_default: true }),
          ]),
        ),
      ),
      http.get('/api/v1/jobs', () =>
        HttpResponse.json(makeJobListResponse([makeJob({ job_id: 'old-1', title: '既有會議' })])),
      ),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json(
          {
            job_id: `job-dom-${sentForms.length}`,
            job_status: 'queued',
          } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        ),
      ),
    );

    renderAppAt(['/']);
    expect(await screen.findByText('既有會議')).toBeInTheDocument();

    // 確認「最近的會議」維持原本 4 欄，不塞入領域欄
    const recentRegion = screen.getByRole('region', { name: '最近的會議' });
    const headers = within(recentRegion)
      .getAllByRole('columnheader')
      .map((th) => th.textContent?.trim());
    expect(headers).toEqual(['會議名稱', '狀態', '錄音長度', '建立時間']);

    // 尚未加入檔案時不顯示領域下拉
    expect(screen.queryByLabelText('領域（預設詞庫）')).not.toBeInTheDocument();

    // 加入兩檔，預設帶入 effective_domain = 半導體
    const fileInput = screen.getByLabelText('選擇錄音檔案');
    await user.upload(fileInput, [
      new File(['a'], 'm1.m4a', { type: 'audio/mp4' }),
      new File(['b'], 'm2.m4a', { type: 'audio/mp4' }),
    ]);

    const domainSelect = screen.getByLabelText('領域（預設詞庫）') as HTMLSelectElement;
    await waitFor(() => expect(domainSelect.value).toBe('半導體'));

    // 改選為「資安」→ 送出兩檔皆帶 domain='資安'，且不改全域設定
    await user.selectOptions(domainSelect, '資安');
    expect(domainSelect.value).toBe('資安');

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentForms).toHaveLength(2));
    expect(sentForms).toEqual([
      { filename: 'm1.m4a', domain: '資安' },
      { filename: 'm2.m4a', domain: '資安' },
    ]);
    expect(pipelinePutCalls).toBe(0);
  });

  it('一鍵首頁支援「＋ 新增領域…」就地建立並自動選取，且 0 個領域時仍可正常送出', async () => {
    const user = userEvent.setup();
    const sentDomains: Array<FormDataEntryValue | null> = [];
    const createdBodies: Schemas['CreateGlossaryDomainRequest'][] = [];
    let domains: Schemas['GlossaryDomainOut'][] = [];

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        sentDomains.push(init.body.get('domain'));
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            domain: null,
            effective_domain: '資安',
          }),
        ),
      ),
      http.get('/api/v1/glossary/domains', () =>
        HttpResponse.json(makeGlossaryDomainsResponse(domains, { default_domain: '資安' })),
      ),
      http.post('/api/v1/glossary/domains', async ({ request }) => {
        const body = (await request.json()) as Schemas['CreateGlossaryDomainRequest'];
        createdBodies.push(body);
        const created = makeGlossaryDomain({
          name: body.name,
          description: body.description ?? '',
          term_count: 0,
          active_term_count: 0,
          alias_count: 0,
          verified_alias_count: 0,
          is_default: false,
        });
        domains = [...domains, created];
        return HttpResponse.json(created, { status: 201 });
      }),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json(
          { job_id: `job-z-${sentDomains.length}`, job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        ),
      ),
    );

    renderAppAt(['/']);
    await screen.findByText('可以開始');

    // 1) 系統 0 個領域時，上傳多檔仍可正常點「開始處理」（不強制卡住、不夾帶 domain）
    const fileInput = screen.getByLabelText('選擇錄音檔案');
    await user.upload(fileInput, [
      new File(['1'], 'zero1.m4a', { type: 'audio/mp4' }),
      new File(['2'], 'zero2.m4a', { type: 'audio/mp4' }),
    ]);

    const domainSelect = screen.getByLabelText('領域（預設詞庫）') as HTMLSelectElement;
    await waitFor(() => expect(domainSelect.value).toBe(''));
    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentDomains).toEqual([null, null]));

    // 2) 再選檔並點「＋ 新增領域…」：選單維持原值不卡 sentinel，建立「法務」後自動選取並送出
    sentDomains.length = 0;
    await user.upload(fileInput, [
      new File(['3'], 'legal1.m4a', { type: 'audio/mp4' }),
      new File(['4'], 'legal2.m4a', { type: 'audio/mp4' }),
    ]);

    const domainSelect2 = screen.getByLabelText('領域（預設詞庫）') as HTMLSelectElement;
    await user.selectOptions(domainSelect2, '__create_domain__');
    expect(domainSelect2.value).toBe('');

    const dialog = await screen.findByRole('dialog', { name: '新增領域' });
    await user.type(within(dialog).getByLabelText(/領域名稱/), '法務');
    await user.click(within(dialog).getByRole('button', { name: '建立領域' }));

    await waitFor(() => expect(createdBodies).toEqual([{ name: '法務', description: '' }]));
    await waitFor(() => expect(domainSelect2.value).toBe('法務'));

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentDomains).toEqual(['法務', '法務']));
  });

  it('effective_domain 不在 glossary_domains 清單中時仍保留預設值，不被其他領域覆寫且可選送出', async () => {
    const user = userEvent.setup();
    const sentDomains: Array<FormDataEntryValue | null> = [];

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/recordings') && init?.body instanceof FormData) {
        sentDomains.push(init.body.get('domain'));
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/settings/pipeline', () =>
        HttpResponse.json(
          makePipelineSettings({
            domain: null,
            effective_domain: '資安',
          }),
        ),
      ),
      http.get('/api/v1/glossary/domains', () =>
        HttpResponse.json(
          makeGlossaryDomainsResponse([makeGlossaryDomain({ name: '醫療', is_default: false })], {
            default_domain: '資安',
          }),
        ),
      ),
      http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      http.post('/api/v1/recordings', () =>
        HttpResponse.json(
          { job_id: 'job-keep-eff', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
          { status: 202 },
        ),
      ),
    );

    renderAppAt(['/']);
    await screen.findByText('可以開始');

    await user.upload(screen.getByLabelText('選擇錄音檔案'), [
      new File(['a'], 'keep1.m4a', { type: 'audio/mp4' }),
      new File(['b'], 'keep2.m4a', { type: 'audio/mp4' }),
    ]);

    const domainSelect = screen.getByLabelText('領域（預設詞庫）') as HTMLSelectElement;
    await waitFor(() => {
      expect(Array.from(domainSelect.options).map((o) => o.value)).toContain('醫療');
    });
    expect(domainSelect.value).toBe('資安');
    expect(Array.from(domainSelect.options).map((o) => o.value)).toContain('資安');

    await user.click(screen.getByRole('button', { name: '開始處理' }));
    await waitFor(() => expect(sentDomains).toEqual(['資安', '資安']));
  });
});

describe('Ticket 64 一鍵結果頁聲紋自動預填相容檢查', () => {
  it('直接顯示後端高信心預填的說話者顯示名稱，維持極簡單次改名介面且不出現聲紋入庫或名冊控制項', async () => {
    const user = userEvent.setup();
    let putSpeakersBody: Record<string, string> | null = null;
    let renamed = false;

    server.use(
      http.get('/api/v1/jobs/job-oc-vp', () =>
        HttpResponse.json(
          makeJob({
            job_id: 'job-oc-vp',
            title: '自動認人週會',
            job_status: 'llm_done',
            diarization_enabled: true,
            available_files: ['summary', 'transcript', 'srt'],
            request_params: {
              speakers: renamed
                ? 'SPEAKER_00=王經理,SPEAKER_01=林工程師'
                : 'SPEAKER_00=王經理',
            },
          }),
        ),
      ),
      http.get('/api/v1/jobs/job-oc-vp/files/summary', () =>
        HttpResponse.text('### 會議摘要\n\n- 確認進度。'),
      ),
      http.get('/api/v1/jobs/job-oc-vp/files/transcript', () =>
        HttpResponse.text(
          renamed
            ? '**[00:00:01,000 - 00:00:06,000] [王經理]**\n早安。\n\n**[00:00:07,000 - 00:00:12,000] [林工程師]**\n進度正常。'
            : '**[00:00:01,000 - 00:00:06,000] [王經理]**\n早安。\n\n**[00:00:07,000 - 00:00:12,000] [SPEAKER_01]**\n進度正常。',
        ),
      ),
      http.get('/api/v1/jobs/job-oc-vp/files/srt', () =>
        HttpResponse.text('1\n00:00:01,000 --> 00:00:06,000\n[王經理] 早安。'),
      ),
      http.get('/api/v1/jobs/job-oc-vp/segments', () =>
        HttpResponse.json(
          makeSegmentsResponse('job-oc-vp', [
            { speaker: 'SPEAKER_00', display_name: '王經理' },
            { speaker: 'SPEAKER_01', display_name: renamed ? '林工程師' : null },
          ]),
        ),
      ),
      http.put('/api/v1/jobs/job-oc-vp/speakers', async ({ request }) => {
        putSpeakersBody = (await request.json()) as Record<string, string>;
        renamed = true;
        return HttpResponse.json({
          job_id: 'job-oc-vp',
          speakers: putSpeakersBody,
          re_exported_kinds: ['transcript', 'srt'],
        } satisfies Schemas['PutSpeakersResponse']);
      }),
    );

    renderAppAt(['/m/job-oc-vp']);

    // 逐字稿直接顯示高信心預填的「王經理」，未匹配者維持「SPEAKER_01」
    const transcriptPanel = await screen.findByRole('region', { name: '逐字稿與字幕' });
    expect(await within(transcriptPanel).findByText('王經理')).toBeInTheDocument();
    expect(within(transcriptPanel).getByText('SPEAKER_01')).toBeInTheDocument();

    // 說話者命名卡片預填「王經理」，不出現聲紋入庫勾選、名冊下拉或音訊試聽
    const speakerSection = screen.getByRole('region', { name: '說話者命名' });
    const spk0Input = within(speakerSection).getByLabelText('SPEAKER_00') as HTMLInputElement;
    const spk1Input = within(speakerSection).getByLabelText('SPEAKER_01') as HTMLInputElement;
    expect(spk0Input.value).toBe('王經理');
    expect(spk1Input.value).toBe('');

    expect(screen.queryByText(/加入／更新聲紋/)).not.toBeInTheDocument();
    expect(screen.queryByText(/新增人物/)).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();
    expect(document.querySelector('audio')).toBeNull();

    // 仍維持單次改名呼叫 PUT /speakers
    await user.type(spk1Input, '林工程師');
    await user.click(within(speakerSection).getByRole('button', { name: '套用' }));

    await waitFor(() => {
      expect(putSpeakersBody).toEqual({
        SPEAKER_00: '王經理',
        SPEAKER_01: '林工程師',
      });
    });
    expect(await within(transcriptPanel).findByText('林工程師')).toBeInTheDocument();
  });
});
