import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { API_KEY_STORAGE_KEY, type Schemas } from '../../../api/client';
import { getDraftStorageKey } from '../../../components/review/reviewUtils';
import {
  makeGlossaryDomain,
  makeGlossaryDomainsResponse,
  makeGlossaryStats,
  makeJob,
  makeJobSpeakerVoiceprint,
  makeJobSpeakerVoiceprints,
  makePipelineSettings,
  makeSettingsAsr,
  makeSettingsLlm,
  makeSpeakerPreviewSegment,
  makeSystemStatus,
  makeVoiceprintProfile,
} from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

function makePendingTermsResponse(
  overrides: Partial<Schemas['GlossaryTermsResponse']> = {},
): Schemas['GlossaryTermsResponse'] {
  return {
    total: 2,
    terms: [
      {
        id: 1,
        canonical_term: '零信任架構',
        description: 'Zero Trust Architecture',
        domain_tag: '資安',
        language: 'zh',
        status: 'active',
        priority_weight: 1,
        hit_count: 5,
        aliases: [
          {
            id: 101,
            alias_text: '零新任架構',
            source: 'llm_auto',
            confidence_score: 0.91,
            occurrence_count: 2,
            is_verified: false,
            created_by: 'system',
            last_seen_at: '2026-12-12T09:00:00Z',
          },
          {
            id: 102,
            alias_text: '靈信任架構',
            source: 'llm_auto',
            confidence_score: 0.85,
            occurrence_count: 1,
            is_verified: false,
            created_by: 'system',
            last_seen_at: '2026-12-12T09:10:00Z',
          },
        ],
      },
      {
        id: 2,
        canonical_term: 'SOC 告警分流',
        description: '',
        domain_tag: '資安',
        language: 'zh',
        status: 'candidate',
        priority_weight: 1,
        hit_count: 1,
        aliases: [
          {
            id: 103,
            alias_text: 'SOC 高進分流',
            source: 'manual',
            confidence_score: 0.88,
            occurrence_count: 1,
            is_verified: false,
            created_by: 'system',
            last_seen_at: '2026-12-12T09:20:00Z',
          },
        ],
      },
    ],
    ...overrides,
  };
}

function makeCloudAsr(
  overrides: Partial<Schemas['AsrProviderOut']> = {},
): Schemas['AsrProviderOut'] {
  return {
    name: 'gemini-t1', kind: 'gemini-transcribe', model: 'gemini-transcribe-1',
    effective_locality: 'cloud', locality: null, supports_word_timestamps: true,
    whole_audio: true, has_api_key: true, api_key_masked: 'key-…', api_key_env: null,
    auth_mode: 'ai-studio', base_url: null, project: null, location: null,
    max_upload_mb: 24, timeout_sec: 120, mode: 'verbatim',
    ...overrides,
  };
}

function makeJobListResponse(
  jobs: Schemas['JobOut'][],
  overrides: Partial<Schemas['JobListResponse']> = {},
): Schemas['JobListResponse'] {
  return {
    jobs,
    total: jobs.length,
    limit: 20,
    offset: 0,
    ...overrides,
  };
}

beforeEach(() => {
  server.use(
    http.get('/api/v1/jobs/:jobId/speakers/voiceprints', ({ params }) =>
      HttpResponse.json({
        job_id: String(params.jobId),
        diarization_enabled: true,
        has_playable_audio: false,
        speakers: [],
      } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
    ),
    http.get('/api/v1/voiceprints/profiles', () =>
      HttpResponse.json({
        profiles: [],
        total: 0,
      } satisfies Schemas['VoiceprintProfilesResponse']),
    ),
  );
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  Object.defineProperty(document, 'hidden', {
    configurable: true,
    get: () => false,
  });
});

describe('Ticket 33：儀表板、任務列表、新建任務、任務詳情', () => {
  describe('1. 儀表板 (/studio)', () => {
    it('顯示詞庫統計、待審別名數量與連結、近期 5 筆任務、privacy 與健康狀態並可導向任務詳情與新建任務', async () => {
      const user = userEvent.setup();
      let jobsLimitParam: string | null = null;
      const recentJobs = [
        makeJob({
          job_id: 'job-1',
          title: '資安週會第48週',
          domain_tag: '資安',
          job_status: 'llm_done',
          available_files: [],
        }),
        makeJob({
          job_id: 'job-2',
          title: 'SOC 交接會議',
          domain_tag: '網路維運',
          job_status: 'running',
          available_files: [],
        }),
      ];

      server.use(
        http.get('/health', () =>
          HttpResponse.json({ status: 'ok' } satisfies Schemas['HealthResponse']),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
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
        http.get('/api/v1/glossary/stats', () =>
          HttpResponse.json(
            makeGlossaryStats({
              total_terms: 150,
              active_terms: 130,
              candidate_terms: 20,
              total_aliases: 420,
              verified_aliases: 380,
              domains: ['資安', '半導體'],
            }),
          ),
        ),
        http.get('/api/v1/glossary/terms', ({ request }) => {
          const url = new URL(request.url);
          expect(url.searchParams.get('pending')).toBe('true');
          return HttpResponse.json(makePendingTermsResponse());
        }),
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          jobsLimitParam = url.searchParams.get('limit');
          return HttpResponse.json(makeJobListResponse(recentJobs, { limit: 5 }));
        }),
        http.get('/api/v1/jobs/job-1', () => HttpResponse.json(recentJobs[0])),
      );

      renderAppAt(['/studio']);

      expect(await screen.findByTestId('stat-total-terms')).toHaveTextContent('150');
      expect(screen.getByTestId('stat-active-terms')).toHaveTextContent('130');
      expect(screen.getByTestId('stat-candidate-terms')).toHaveTextContent('20');
      expect(screen.getByTestId('stat-total-aliases')).toHaveTextContent('420');
      expect(screen.getByTestId('stat-verified-aliases')).toHaveTextContent('380');

      expect(screen.getByTestId('pending-alias-count')).toHaveTextContent('3 筆');
      expect(screen.getByRole('link', { name: /待審別名 \(3\)/ })).toHaveAttribute(
        'href',
        '/studio/glossary?tab=pending',
      );
      expect(screen.getByRole('link', { name: '查看全部任務' })).toHaveAttribute(
        'href',
        '/studio/jobs',
      );

      expect(screen.getByText('僅限本機模式')).toBeInTheDocument();
      expect(screen.getByText('全部正常')).toBeInTheDocument();
      expect(jobsLimitParam).toBe('5');

      // 點擊任務列導向詳情
      await user.click(screen.getByText('資安週會第48週'));
      expect(await screen.findByRole('heading', { name: '資安週會第48週' })).toBeInTheDocument();
    });

    it('右上角「新建任務」按鈕導向 /studio/jobs/new', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.get('/api/v1/glossary/terms', () =>
          HttpResponse.json(makePendingTermsResponse({ terms: [], total: 0 })),
        ),
      );

      renderAppAt(['/studio']);
      const newBtn = await screen.findByRole('button', { name: '新建任務' });
      await user.click(newBtn);

      expect(await screen.findByRole('heading', { name: '新建任務' })).toBeInTheDocument();
    });

    it('近期任務支援顯示 cancelling 與 cancelled 狀態徽章、補產總結停止中與對應操作連結', async () => {
      const recentJobs = [
        makeJob({
          job_id: 'job-cing',
          title: '正在停止的會議',
          job_status: 'cancelling',
          available_files: [],
        }),
        makeJob({
          job_id: 'job-ced',
          title: '已停止的會議',
          job_status: 'cancelled',
          available_files: ['srt', 'transcript'],
        }),
        makeJob({
          job_id: 'job-sum-cing',
          title: '總結停止中的會議',
          job_status: 'llm_done',
          summary_status: 'cancelling',
          available_files: ['srt', 'transcript'],
        }),
      ];

      server.use(
        http.get('/api/v1/jobs', () =>
          HttpResponse.json(makeJobListResponse(recentJobs, { limit: 5 })),
        ),
        http.get('/api/v1/glossary/terms', () =>
          HttpResponse.json(makePendingTermsResponse({ terms: [], total: 0 })),
        ),
      );

      renderAppAt(['/studio']);

      const cingRow = (await screen.findByText('正在停止的會議')).closest('tr')!;
      expect(within(cingRow).getByText('停止中…')).toBeInTheDocument();
      const cingLink = within(cingRow).getByRole('link', { name: '檢視進度' });
      expect(cingLink).toHaveAttribute('href', '/studio/jobs/job-cing');
      expect(cingLink).toHaveClass('text-amber-text');

      const cedRow = screen.getByText('已停止的會議').closest('tr')!;
      expect(within(cedRow).getByText('已停止')).toBeInTheDocument();
      expect(within(cedRow).getByRole('link', { name: '檢視詳情' })).toHaveAttribute(
        'href',
        '/studio/jobs/job-ced',
      );

      const sumCingRow = screen.getByText('總結停止中的會議').closest('tr')!;
      expect(within(sumCingRow).getByText('總結停止中…')).toBeInTheDocument();
    });
  });

  describe('2. 任務列表 (/studio/jobs)', () => {
    it('支援狀態與領域篩選、分頁、顯示可用產物圖示', async () => {
      const user = userEvent.setup();
      const recordedQueries: Array<{
        status: string | null;
        domain: string | null;
        limit: string | null;
        offset: string | null;
      }> = [];

      const page1Jobs = Array.from({ length: 20 }, (_, i) =>
        makeJob({
          job_id: `job-${i + 1}`,
          title: `任務項目 ${i + 1}`,
          kind: i === 0 ? 'raw_asr' : 'recording',
          domain_tag: i % 2 === 0 ? '資安' : '半導體',
          job_status: i === 0 ? 'human_reviewed' : 'llm_done',
          available_files:
            i === 0 ? ['srt', 'transcript', 'summary', 'ensemble_report'] : ['srt', 'transcript'],
          result_summary: {
            segments: { used: 12, skipped: 0 },
            fusion: { enabled: true, fallbacks: 0 },
            summary: 'ok',
          },
        }),
      );
      const page2Jobs = [
        makeJob({
          job_id: 'job-21',
          title: '第21筆任務',
          domain_tag: '資安',
          job_status: 'failed',
          error_message: '模型連線逾時',
          available_files: [],
        }),
      ];

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          const q = {
            status: url.searchParams.get('status'),
            domain: url.searchParams.get('domain'),
            limit: url.searchParams.get('limit'),
            offset: url.searchParams.get('offset'),
          };
          recordedQueries.push(q);

          if (q.status === 'failed') {
            return HttpResponse.json(makeJobListResponse([page2Jobs[0]], { total: 1 }));
          }
          if (q.domain === '半導體') {
            return HttpResponse.json(makeJobListResponse([page1Jobs[1]], { total: 1 }));
          }
          if (q.offset === '20') {
            return HttpResponse.json(
              makeJobListResponse(page2Jobs, { total: 21, limit: 20, offset: 20 }),
            );
          }
          return HttpResponse.json(
            makeJobListResponse(page1Jobs, { total: 21, limit: 20, offset: 0 }),
          );
        }),
      );

      renderAppAt(['/studio/jobs']);

      expect(await screen.findByText('任務項目 1')).toBeInTheDocument();
      expect(screen.getByText('顯示第 1–20 筆，共 21 筆')).toBeInTheDocument();

      const firstRow = screen.getByText('任務項目 1').closest('tr');
      expect(firstRow).not.toBeNull();
      expect(firstRow!.querySelector('[data-artifact="ensemble_report"]')).toHaveAttribute(
        'data-available',
        'true',
      );

      // 分頁：下一頁
      await user.click(screen.getByRole('button', { name: '下一頁' }));
      expect(await screen.findByText('第21筆任務')).toBeInTheDocument();
      expect(screen.getByText('顯示第 21–21 筆，共 21 筆')).toBeInTheDocument();

      // 狀態篩選
      await user.selectOptions(screen.getByLabelText('篩選狀態'), 'failed');
      await waitFor(() => {
        expect(recordedQueries.some((q) => q.status === 'failed' && q.offset === '0')).toBe(true);
      });
      expect(await screen.findByText('模型連線逾時')).toBeInTheDocument();

      // 領域篩選
      await user.selectOptions(screen.getByLabelText('篩選狀態'), '');
      await user.selectOptions(screen.getByLabelText('篩選領域'), '半導體');
      await waitFor(() => {
        expect(recordedQueries.some((q) => q.domain === '半導體')).toBe(true);
      });
      expect(await screen.findByText('任務項目 2')).toBeInTheDocument();
    });

    it('列表中有 queued/running 任務時使用 useSmartPollInterval 輪詢，全部終止後停止', async () => {
      vi.useFakeTimers();
      let fetchCount = 0;

      server.use(
        http.get('/api/v1/jobs', () => {
          fetchCount += 1;
          if (fetchCount === 1) {
            return HttpResponse.json(
              makeJobListResponse([
                makeJob({
                  job_id: 'job-poll',
                  title: '進行中會議',
                  job_status: 'running',
                  stage: 'correcting',
                  stage_progress: { done: 3, total: 10 },
                }),
              ]),
            );
          }
          return HttpResponse.json(
            makeJobListResponse([
              makeJob({
                job_id: 'job-poll',
                title: '進行中會議',
                job_status: 'llm_done',
                stage: null,
                stage_progress: null,
              }),
            ]),
          );
        }),
      );

      renderAppAt(['/studio/jobs']);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      expect(fetchCount).toBe(1);

      // 推進 2 秒觸發輪詢，轉為終止狀態 llm_done
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(screen.getByText('已完成')).toBeInTheDocument();
      expect(fetchCount).toBe(2);

      // 進入終止狀態後不再輪詢
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(fetchCount).toBe(2);
    });

    it('支援逐列勾選不觸發導頁、跳過進行中與補產總結列、半選態與切換條件清空勾選', async () => {
      const user = userEvent.setup();
      const jobs = [
        makeJob({ job_id: 'job-del-1', title: '可刪任務甲', job_status: 'llm_done' }),
        makeJob({ job_id: 'job-del-2', title: '可刪任務乙', job_status: 'failed' }),
        makeJob({ job_id: 'job-run-3', title: '執行中任務', job_status: 'running' }),
        makeJob({
          job_id: 'job-sum-4',
          title: '補產總結任務',
          job_status: 'human_reviewed',
          summary_status: 'running',
        }),
      ];

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          if (url.searchParams.get('status') === 'failed') {
            return HttpResponse.json(makeJobListResponse([jobs[1]], { total: 1 }));
          }
          return HttpResponse.json(makeJobListResponse(jobs, { total: 4 }));
        }),
      );

      renderAppAt(['/studio/jobs']);

      expect(await screen.findByText('可刪任務甲')).toBeInTheDocument();

      const headerCheckbox = screen.getByRole('checkbox', {
        name: '全選本頁可刪除任務',
      }) as HTMLInputElement;
      const cb1 = screen.getByRole('checkbox', { name: '選取任務 可刪任務甲' }) as HTMLInputElement;
      const cb2 = screen.getByRole('checkbox', { name: '選取任務 可刪任務乙' }) as HTMLInputElement;
      const cbRun = screen.getByRole('checkbox', { name: '選取任務 執行中任務' }) as HTMLInputElement;
      const cbSum = screen.getByRole('checkbox', { name: '選取任務 補產總結任務' }) as HTMLInputElement;

      expect(cb1).toBeEnabled();
      expect(cb2).toBeEnabled();
      expect(cbRun).toBeDisabled();
      expect(cbSum).toBeDisabled();
      expect(cbRun).toHaveAttribute('title', '任務進行中，無法刪除');
      expect(cbSum).toHaveAttribute('title', '任務進行中，無法刪除');

      // 勾選單筆不會觸發導頁至詳情頁，且表頭呈現半選態 indeterminate
      await user.click(cb1);
      expect(screen.getByRole('heading', { name: '任務列表' })).toBeInTheDocument();
      expect(cb1.checked).toBe(true);
      expect(headerCheckbox.checked).toBe(false);
      expect(headerCheckbox.indeterminate).toBe(true);
      expect(screen.getByText('已選 1 筆')).toBeInTheDocument();

      // 點擊表頭全選：選取所有可刪項目，自動跳過進行中與補產總結列
      await user.click(headerCheckbox);
      expect(cb1.checked).toBe(true);
      expect(cb2.checked).toBe(true);
      expect(cbRun.checked).toBe(false);
      expect(cbSum.checked).toBe(false);
      expect(headerCheckbox.checked).toBe(true);
      expect(headerCheckbox.indeterminate).toBe(false);
      expect(screen.getByText('已選 2 筆')).toBeInTheDocument();

      // 切換狀態篩選時清空選取
      await user.selectOptions(screen.getByLabelText('篩選狀態'), 'failed');
      await waitFor(() => {
        expect(screen.queryByText('已選 2 筆')).not.toBeInTheDocument();
      });
      expect(
        (screen.getByRole('checkbox', { name: '選取任務 可刪任務乙' }) as HTMLInputElement).checked,
      ).toBe(false);
    });

    it('確認批次刪除送出 job_ids、清除審閱草稿、回報部分略過並於末頁刪空退回前一頁', async () => {
      const user = userEvent.setup();
      let batchCalls: Array<{ job_ids: string[] }> = [];
      let phase: 'initial' | 'after-partial' | 'after-last-page' = 'initial';

      const page1Jobs = Array.from({ length: 20 }, (_, i) =>
        makeJob({ job_id: `p1-${i + 1}`, title: `第一頁任務 ${i + 1}`, job_status: 'llm_done' }),
      );
      const page2Jobs = [
        makeJob({ job_id: 'p2-1', title: '末頁任務甲', job_status: 'llm_done' }),
        makeJob({ job_id: 'p2-2', title: '末頁任務乙', job_status: 'llm_done' }),
      ];

      window.localStorage.setItem(getDraftStorageKey('p2-1'), '{"version":1,"edits":{"1":"a"}}');
      window.localStorage.setItem(getDraftStorageKey('p2-2'), '{"version":1,"edits":{"1":"b"}}');

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          const off = url.searchParams.get('offset') ?? '0';
          if (phase === 'initial') {
            if (off === '20') {
              return HttpResponse.json(makeJobListResponse(page2Jobs, { total: 22, limit: 20, offset: 20 }));
            }
            return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 22, limit: 20, offset: 0 }));
          }
          if (phase === 'after-partial') {
            if (off === '20') {
              return HttpResponse.json(makeJobListResponse([page2Jobs[1]], { total: 21, limit: 20, offset: 20 }));
            }
            return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 21, limit: 20, offset: 0 }));
          }
          // after-last-page：第 2 頁已被刪空，只剩第 1 頁 20 筆
          return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 20, limit: 20, offset: 0 }));
        }),
        http.post('/api/v1/jobs/batch-delete', async ({ request }) => {
          const body = (await request.json()) as { job_ids: string[] };
          batchCalls.push(body);
          if (batchCalls.length === 1) {
            phase = 'after-partial';
            return HttpResponse.json({
              deleted_ids: ['p2-1'],
              skipped: [{ job_id: 'p2-2', reason: '任務仍在補產會議總結，無法刪除' }],
            } satisfies Schemas['BatchDeleteJobsResponse']);
          }
          phase = 'after-last-page';
          return HttpResponse.json({
            deleted_ids: ['p2-2'],
            skipped: [],
          } satisfies Schemas['BatchDeleteJobsResponse']);
        }),
      );

      renderAppAt(['/studio/jobs']);

      expect(await screen.findByText('第一頁任務 1')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: '下一頁' }));
      expect(await screen.findByText('末頁任務甲')).toBeInTheDocument();

      // 第一次批次刪除：全選末頁 2 筆，模擬 1 筆成功、1 筆略過
      await user.click(screen.getByRole('checkbox', { name: '全選本頁可刪除任務' }));
      await user.click(screen.getByRole('button', { name: '刪除已選取' }));

      const dialog1 = await screen.findByRole('dialog');
      expect(within(dialog1).getByText(/外部 CLI/)).toBeInTheDocument();
      expect(within(dialog1).getByText(/共用詞庫/)).toBeInTheDocument();
      await user.click(within(dialog1).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(batchCalls).toHaveLength(1);
      });
      expect(new Set(batchCalls[0].job_ids)).toEqual(new Set(['p2-1', 'p2-2']));
      expect(window.localStorage.getItem(getDraftStorageKey('p2-1'))).toBeNull();
      expect(window.localStorage.getItem(getDraftStorageKey('p2-2'))).not.toBeNull();
      expect(await screen.findByText('已刪除 1 筆，略過 1 筆')).toBeInTheDocument();
      expect(screen.getByText(/任務仍在補產會議總結，無法刪除/)).toBeInTheDocument();

      // 第二次刪除：刪掉末頁最後 1 筆後，自動退回第 1 頁並顯示全數成功 toast
      await user.click(screen.getByRole('checkbox', { name: '選取任務 末頁任務乙' }));
      await user.click(screen.getByRole('button', { name: '刪除已選取' }));
      const dialog2 = await screen.findByRole('dialog');
      await user.click(within(dialog2).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(batchCalls).toHaveLength(2);
      });
      expect(window.localStorage.getItem(getDraftStorageKey('p2-2'))).toBeNull();
      expect(await screen.findByText('已刪除 1 筆任務')).toBeInTheDocument();
      expect(await screen.findByText('第一頁任務 1')).toBeInTheDocument();
      expect(screen.getByText('顯示第 1–20 筆，共 20 筆')).toBeInTheDocument();
    });

    it('初次進入任務頁後立即翻至第 2 頁並勾選，超過搜尋防抖 300ms 後不會彈回第 1 頁或清空勾選', async () => {
      const user = userEvent.setup();
      const page1Jobs = Array.from({ length: 20 }, (_, i) =>
        makeJob({ job_id: `stay-p1-${i + 1}`, title: `首頁任務 ${i + 1}`, job_status: 'llm_done' }),
      );
      const page2Jobs = [
        makeJob({ job_id: 'stay-p2-1', title: '次頁任務甲', job_status: 'llm_done' }),
      ];

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          const off = url.searchParams.get('offset') ?? '0';
          if (off === '20') {
            return HttpResponse.json(makeJobListResponse(page2Jobs, { total: 21, limit: 20, offset: 20 }));
          }
          return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 21, limit: 20, offset: 0 }));
        }),
      );

      renderAppAt(['/studio/jobs']);

      expect(await screen.findByText('首頁任務 1')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: '下一頁' }));
      expect(await screen.findByText('次頁任務甲')).toBeInTheDocument();

      const checkbox = screen.getByRole('checkbox', { name: '選取任務 次頁任務甲' });
      await user.click(checkbox);
      expect(checkbox).toBeChecked();

      // 等待超過 300ms 搜尋防抖視窗，確認不會因初次掛載計時器將 offset 重設為 0
      await new Promise((resolve) => setTimeout(resolve, 350));

      expect(screen.getByText('次頁任務甲')).toBeInTheDocument();
      expect(screen.getByRole('checkbox', { name: '選取任務 次頁任務甲' })).toBeChecked();
      expect(screen.getByRole('button', { name: '刪除已選取' })).toBeInTheDocument();
    });

    it('末頁 2 筆全選刪除時 1 筆已不存在（略過）＋1 筆成功清空該頁，仍自動退回前一頁', async () => {
      const user = userEvent.setup();
      let phase: 'initial' | 'after-emptied' = 'initial';

      const page1Jobs = Array.from({ length: 20 }, (_, i) =>
        makeJob({ job_id: `p1-${i + 1}`, title: `第一頁任務 ${i + 1}`, available_files: ['transcript'] }),
      );
      const page2Jobs = [
        makeJob({ job_id: 'p2-gone', title: '已被別分頁刪除', available_files: ['transcript'] }),
        makeJob({ job_id: 'p2-ok', title: '末頁可刪任務', available_files: ['transcript'] }),
      ];

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          const url = new URL(request.url);
          const offset = Number(url.searchParams.get('offset') ?? '0');
          if (phase === 'initial') {
            if (offset >= 20) {
              return HttpResponse.json(makeJobListResponse(page2Jobs, { total: 22, limit: 20, offset: 20 }));
            }
            return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 22, limit: 20, offset: 0 }));
          }
          return HttpResponse.json(makeJobListResponse(page1Jobs, { total: 20, limit: 20, offset: 0 }));
        }),
        http.post('/api/v1/jobs/batch-delete', () => {
          phase = 'after-emptied';
          return HttpResponse.json({
            deleted_ids: ['p2-ok'],
            skipped: [{ job_id: 'p2-gone', reason: '任務不存在' }],
          } satisfies Schemas['BatchDeleteJobsResponse']);
        }),
      );

      renderAppAt(['/studio/jobs']);
      expect(await screen.findByText('第一頁任務 1')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: '下一頁' }));
      expect(await screen.findByText('末頁可刪任務')).toBeInTheDocument();

      await user.click(screen.getByRole('checkbox', { name: '全選本頁可刪除任務' }));
      await user.click(screen.getByRole('button', { name: '刪除已選取' }));
      const dialog = await screen.findByRole('dialog');
      await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));

      expect(await screen.findByText('已刪除 1 筆，略過 1 筆')).toBeInTheDocument();
      expect(await screen.findByText('第一頁任務 1')).toBeInTheDocument();
      expect(screen.getByText('顯示第 1–20 筆，共 20 筆')).toBeInTheDocument();
    });

    it('支援依 cancelling／cancelled 篩選、列表列停止主任務與補產總結、cancelling 禁用防重複且不可刪除，並處理 409 刷新', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

      let sumState: 'running' | 'cancelling' | 'cancelled' = 'running';
      let mainCancelCalls = 0;
      let sumCancelCalls = 0;
      let listCalls = 0;

      const queuedMain = makeJob({
        job_id: 'job-list-q',
        title: '排隊主管線',
        job_status: 'queued',
        queue_position: 0,
      });
      const runningMain = makeJob({
        job_id: 'job-list-r',
        title: '執行主管線',
        job_status: 'running',
        stage: 'transcribing',
      });
      const cancellingMain = makeJob({
        job_id: 'job-list-cing',
        title: '停止中主管線',
        job_status: 'cancelling',
      });
      const cancelledMain = makeJob({
        job_id: 'job-list-ced',
        title: '已停止主管線',
        job_status: 'cancelled',
        error_message: '使用者已手動停止處理',
      });

      server.use(
        http.get('/api/v1/jobs', ({ request }) => {
          listCalls += 1;
          const status = new URL(request.url).searchParams.get('status');
          if (status === 'cancelled') {
            return HttpResponse.json(makeJobListResponse([cancelledMain]));
          }
          if (status === 'cancelling') {
            return HttpResponse.json(makeJobListResponse([cancellingMain]));
          }
          const sumRow = makeJob({
            job_id: 'job-list-sum',
            title: '補產總結中任務',
            job_status: 'llm_done',
            summary_status: sumState,
            available_files: ['srt', 'transcript'],
          });
          return HttpResponse.json(
            makeJobListResponse([queuedMain, runningMain, cancellingMain, cancelledMain, sumRow]),
          );
        }),
        http.post('/api/v1/jobs/:jobId/cancel', ({ params }) => {
          mainCancelCalls += 1;
          if (params.jobId === 'job-list-r') {
            return HttpResponse.json({ detail: '任務已完成' }, { status: 409 });
          }
          return HttpResponse.json(
            { job_id: String(params.jobId), job_status: 'cancelled' } satisfies Schemas['CancelJobResponse'],
            { status: 202 },
          );
        }),
        http.post('/api/v1/jobs/:jobId/summarize/cancel', ({ params }) => {
          sumCancelCalls += 1;
          sumState = 'cancelling';
          return HttpResponse.json(
            { job_id: String(params.jobId), summary_status: 'cancelling' } satisfies Schemas['CancelSummarizeResponse'],
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/jobs']);
      expect(await screen.findByText('排隊主管線')).toBeInTheDocument();

      // 1. cancelling 任務不可勾選刪除，且停止按鈕禁用顯示「停止中…」
      const cingRow = screen.getByText('停止中主管線').closest('tr')!;
      expect(within(cingRow).getByRole('checkbox')).toBeDisabled();
      const cingStopBtn = within(cingRow).getByRole('button', { name: /停止/ });
      expect(cingStopBtn).toBeDisabled();
      expect(cingStopBtn).toHaveTextContent('停止中…');

      // 2. 排隊中主任務點擊停止不彈確認視窗直接呼叫 /cancel，且不觸發導頁
      const qRow = screen.getByText('排隊主管線').closest('tr')!;
      await user.click(within(qRow).getByRole('button', { name: /停止/ }));
      await waitFor(() => expect(mainCancelCalls).toBe(1));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.getByRole('heading', { name: '任務列表' })).toBeInTheDocument();

      // 3. 補產總結中任務點擊停止 → 彈出確認對話框 → 呼叫 /summarize/cancel → 轉為 cancelling 且不可刪除並持續輪詢
      const sumRow = screen.getByText('補產總結中任務').closest('tr')!;
      await user.click(within(sumRow).getByRole('button', { name: /停止/ }));
      const sumDialog = await screen.findByRole('dialog', { name: /停止/ });
      await user.click(within(sumDialog).getByRole('button', { name: /確認停止/ }));
      await waitFor(() => expect(sumCancelCalls).toBe(1));

      await waitFor(() => {
        const updatedSumRow = screen.getByText('補產總結中任務').closest('tr')!;
        expect(within(updatedSumRow).getByText('總結停止中…')).toBeInTheDocument();
        expect(within(updatedSumRow).getByRole('button', { name: /停止/ })).toBeDisabled();
        expect(within(updatedSumRow).getByRole('checkbox')).toBeDisabled();
      });

      // 驗證 summary_status=cancelling 期間仍持續背景輪詢直至收束
      const callsWhileSumCancelling = listCalls;
      sumState = 'cancelled';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      await waitFor(() => expect(listCalls).toBeGreaterThan(callsWhileSumCancelling));
      const settledSumRow = screen.getByText('補產總結中任務').closest('tr')!;
      expect(within(settledSumRow).queryByRole('button', { name: /停止/ })).not.toBeInTheDocument();
      expect(within(settledSumRow).getByRole('checkbox')).toBeEnabled();

      // 4. 執行中主任務點擊停止 → 確認 → 收到 409 自動刷新列表並顯示 toast
      const callsBefore409 = listCalls;
      const rRow = screen.getByText('執行主管線').closest('tr')!;
      await user.click(within(rRow).getByRole('button', { name: /停止/ }));
      const mainDialog = await screen.findByRole('dialog', { name: /停止/ });
      await user.click(within(mainDialog).getByRole('button', { name: /確認停止/ }));
      await waitFor(() => expect(mainCancelCalls).toBe(2));
      expect(await screen.findByText('任務已完成')).toBeInTheDocument();
      await waitFor(() => expect(listCalls).toBeGreaterThan(callsBefore409));

      // 5. 篩選 cancelled 與 cancelling
      const statusSelect = screen.getByLabelText('篩選狀態');
      await user.selectOptions(statusSelect, 'cancelled');
      expect(await screen.findByText('已停止主管線')).toBeInTheDocument();
      expect(screen.queryByText('排隊主管線')).not.toBeInTheDocument();
      const cedRow = screen.getByText('已停止主管線').closest('tr')!;
      expect(within(cedRow).getByRole('checkbox')).toBeEnabled();

      await user.selectOptions(statusSelect, 'cancelling');
      expect(await screen.findByText('停止中主管線')).toBeInTheDocument();
      expect(screen.queryByText('已停止主管線')).not.toBeInTheDocument();
    });
  });

  describe('3. 新建任務 (/studio/jobs/new)', () => {
    it('local_only 勾選或服務為 local-only 時雲端模型不可選，送出 FormData 後導向詳情並防止連點重複送出', async () => {
      const user = userEvent.setup();
      let postCount = 0;
      let capturedFields: Record<string, string> = {};
      let capturedFileName = '';
      let releasePost!: () => void;
      const postGate = new Promise<void>((r) => {
        releasePost = r;
      });

      const createdJob = makeJob({
        job_id: 'job-created-999',
        title: '新建測試會議',
        job_status: 'queued',
        queue_position: 0,
        available_files: [],
      });

      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (String(input) === '/api/v1/jobs' && init?.method === 'POST' && init.body instanceof FormData) {
          capturedFields = {};
          for (const [k, v] of init.body.entries()) {
            if (v instanceof File) {
              capturedFileName = v.name;
            } else {
              capturedFields[k] = String(v);
            }
          }
        }
        return originalFetch(input, init);
      });

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: false,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
                {
                  name: 'openai-cloud',
                  kind: 'openai-compat',
                  base_url: 'https://api.openai.com/v1',
                  model: 'gpt-4o',
                  locality: 'cloud',
                  effective_locality: 'cloud',
                  api_key_set: true,
                  api_key_masked: 'sk-…123',
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: false,
                  idle_timeout_min: null,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
        http.post('/api/v1/jobs', async () => {
          postCount += 1;
          await postGate;
          return HttpResponse.json(
            { job_id: 'job-created-999', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
        http.get('/api/v1/jobs/job-created-999', () => HttpResponse.json(createdJob)),
      );

      renderAppAt(['/studio/jobs/new']);

      const corrSelect = await screen.findByLabelText('融合校正 LLM');
      const cloudOpt = (await within(corrSelect).findByRole('option', {
        name: /\[雲端\] openai-cloud/,
      })) as HTMLOptionElement;
      const localOpt = within(corrSelect).getByRole('option', {
        name: /\[本機\] lmstudio/,
      }) as HTMLOptionElement;

      // 初始為 allow-cloud，雲端可選
      expect(cloudOpt.disabled).toBe(false);
      expect(localOpt.disabled).toBe(false);

      // 勾選 local_only 後，雲端不可選
      await user.click(screen.getByLabelText(/僅限本機/));
      expect(cloudOpt.disabled).toBe(true);
      expect(localOpt.disabled).toBe(false);

      // 拖放 raw_asr.json 檔案
      const dropzone = screen.getByTestId('raw-asr-dropzone');
      const file = new File(
        [
          JSON.stringify({
            segments: [{ speaker: 'SPEAKER_00', results: { cohere: { text: '測試' } } }],
          }),
        ],
        'meeting_raw_asr.json',
        { type: 'application/json' },
      );
      fireEvent.drop(dropzone, { dataTransfer: { files: [file] } });

      expect(await screen.findByText('meeting_raw_asr.json')).toBeInTheDocument();

      // 填寫建單欄位：等待 per-row 說話者輸入框出現後填入
      const speaker00Input = await screen.findByLabelText('SPEAKER_00 顯示名稱');
      await user.type(speaker00Input, '王經理');
      await user.selectOptions(screen.getByLabelText('計時引擎'), 'qwen3');
      await user.selectOptions(screen.getByLabelText('語言'), 'zh');
      await user.selectOptions(screen.getByLabelText('詞庫領域'), '資安');
      await user.selectOptions(corrSelect, 'profile:lmstudio');
      await user.click(screen.getByLabelText(/輸出 Word 文件/));

      // 連點送出
      const submitBtn = screen.getByRole('button', { name: '建立並開始處理' });
      await user.dblClick(submitBtn);
      await waitFor(() => expect(postCount).toBe(1));
      releasePost();

      expect(await screen.findByRole('heading', { name: '新建測試會議' })).toBeInTheDocument();
      fetchSpy.mockRestore();
      expect(postCount).toBe(1);
      expect(capturedFileName).toBe('meeting_raw_asr.json');
      expect(capturedFields).toMatchObject({
        speakers: 'SPEAKER_00=王經理',
        timing_engine: 'qwen3',
        language: 'zh',
        domain: '資安',
        correction_llm: 'profile:lmstudio',
        docx: 'true',
        local_only: 'true',
      });
    });

    it('服務全域為 local-only 時雲端模型預設不可選', async () => {
      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [
                {
                  name: 'cloud-gpt',
                  kind: 'openai-compat',
                  base_url: 'https://api.openai.com/v1',
                  model: 'gpt-4o',
                  locality: 'cloud',
                  effective_locality: 'cloud',
                  api_key_set: true,
                  api_key_masked: 'sk-…',
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: false,
                  idle_timeout_min: null,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/new']);
      const sumSelect = await screen.findByLabelText('會議總結 LLM');
      const cloudOpt = (await within(sumSelect).findByRole('option', {
        name: /\[雲端\] cloud-gpt/,
      })) as HTMLOptionElement;
      expect(cloudOpt.disabled).toBe(true);
    });

    it('支援選檔輸入與取消校正、總結，停用對應模型選單並送出反向旗標', async () => {
      const user = userEvent.setup();
      let capturedFields: Record<string, string> = {};

      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (String(input) === '/api/v1/jobs' && init?.method === 'POST' && init.body instanceof FormData) {
          for (const [k, v] of init.body.entries()) {
            if (!(v instanceof File)) {
              capturedFields[k] = String(v);
            }
          }
        }
        return originalFetch(input, init);
      });

      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.post('/api/v1/jobs', () =>
          HttpResponse.json(
            { job_id: 'job-nocorr-1', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          ),
        ),
        http.get('/api/v1/jobs/job-nocorr-1', () =>
          HttpResponse.json(
            makeJob({ job_id: 'job-nocorr-1', title: '無校正無總結', job_status: 'queued', available_files: [] }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      await user.click(await screen.findByRole('tab', { name: '匯入 raw_asr.json' }));
      const fileInput = screen.getByLabelText('選擇 raw_asr.json 檔案') as HTMLInputElement;
      const file = new File(['{"segments":[]}'], 'selected_raw_asr.json', {
        type: 'application/json',
      });
      await user.upload(fileInput, file);
      expect(await screen.findByText('selected_raw_asr.json')).toBeInTheDocument();

      const correctionToggle = await screen.findByRole('checkbox', { name: '校正' });
      const summaryToggle = screen.getByRole('checkbox', { name: '總結' });
      expect(correctionToggle).toBeChecked();
      expect(summaryToggle).toBeChecked();

      await user.click(correctionToggle);
      await user.click(summaryToggle);
      expect(correctionToggle).not.toBeChecked();
      expect(summaryToggle).not.toBeChecked();
      expect(screen.getByLabelText('融合校正 LLM')).toBeDisabled();
      expect(screen.getByLabelText('會議總結 LLM')).toBeDisabled();

      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));
      expect(await screen.findByRole('heading', { name: '無校正無總結' })).toBeInTheDocument();
      fetchSpy.mockRestore();
      expect(capturedFields.no_correction).toBe('true');
      expect(capturedFields.no_summary).toBe('true');
      expect(capturedFields.correction_llm).toBeUndefined();
      expect(capturedFields.summary_llm).toBeUndefined();
    });

    it('未手動修改選項時尊重 [pipeline] 預設，不強行在 FormData 送出寫死的 no_summary=false', async () => {
      const user = userEvent.setup();
      let capturedFields: Record<string, string> = {};

      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (String(input) === '/api/v1/jobs' && init?.method === 'POST' && init.body instanceof FormData) {
          capturedFields = {};
          for (const [k, v] of init.body.entries()) {
            if (!(v instanceof File)) {
              capturedFields[k] = String(v);
            }
          }
        }
        return originalFetch(input, init);
      });

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              timing_engine: 'breeze',
              effective_timing_engine: 'breeze',
              language: 'en',
              effective_language: 'en',
              domain: '醫療',
              no_summary: true,
              effective_no_summary: true,
              no_correction: true,
              effective_no_correction: true,
              docx: true,
              effective_docx: true,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.post('/api/v1/jobs', () =>
          HttpResponse.json(
            { job_id: 'job-pl-default', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          ),
        ),
        http.get('/api/v1/jobs/job-pl-default', () =>
          HttpResponse.json(
            makeJob({ job_id: 'job-pl-default', title: '沿用管線預設', job_status: 'queued', available_files: [] }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      // UI 欄位應帶入 [pipeline] 預設值
      await waitFor(() => {
        expect((screen.getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('breeze');
      });
      expect((screen.getByLabelText('語言') as HTMLSelectElement).value).toBe('en');
      expect((screen.getByLabelText('詞庫領域') as HTMLSelectElement).value).toBe('醫療');
      expect(screen.getByLabelText(/輸出 Word 文件/)).toBeChecked();
      expect(screen.getByRole('checkbox', { name: '校正' })).not.toBeChecked();
      expect(screen.getByRole('checkbox', { name: '總結' })).not.toBeChecked();
      expect(screen.getByLabelText('融合校正 LLM')).toBeDisabled();
      expect(screen.getByLabelText('會議總結 LLM')).toBeDisabled();

      await user.click(screen.getByRole('tab', { name: '匯入 raw_asr.json' }));
      const fileInput = screen.getByLabelText('選擇 raw_asr.json 檔案') as HTMLInputElement;
      const file = new File(['{"segments":[]}'], 'pl_raw_asr.json', {
        type: 'application/json',
      });
      await user.upload(fileInput, file);

      // 未改動任何欄位直接送出：FormData 不應強行覆寫 no_summary/no_correction/docx 等設定
      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));
      expect(await screen.findByRole('heading', { name: '沿用管線預設' })).toBeInTheDocument();
      fetchSpy.mockRestore();

      expect(capturedFields.no_summary).toBeUndefined();
      expect(capturedFields.no_correction).toBeUndefined();
      expect(capturedFields.docx).toBeUndefined();
      expect(capturedFields.timing_engine).toBeUndefined();
      expect(capturedFields.language).toBeUndefined();
      expect(capturedFields.domain).toBeUndefined();
    });

    it('全域設定尚未載入時總結維持關閉，設定回應後才套用全域狀態', async () => {
      let releasePipeline: () => void = () => {};
      const pipelinePending = new Promise<void>((resolve) => {
        releasePipeline = resolve;
      });

      server.use(
        http.get('/api/v1/settings/pipeline', async () => {
          await pipelinePending;
          return HttpResponse.json(
            makePipelineSettings({
              no_summary: false,
              no_correction: false,
              effective_no_summary: false,
              effective_no_correction: false,
            }),
          );
        }),
      );

      renderAppAt(['/studio/jobs/new']);

      const correctionToggle = await screen.findByRole('checkbox', { name: '校正' });
      const summaryToggle = screen.getByRole('checkbox', { name: '總結' });
      expect(correctionToggle).toBeChecked();
      expect(summaryToggle).not.toBeChecked();

      await act(async () => {
        releasePipeline();
        await pipelinePending;
      });
      await waitFor(() => expect(summaryToggle).toBeChecked());
      expect(correctionToggle).toBeChecked();
    });

    it('預設為「上傳錄音檔」模式，拖放 .json 與 .m4a 時自動切換模式，且無說話者辨識的 raw_asr.json 隱藏說話者對應並顯示提示', async () => {
      const user = userEvent.setup();
      renderAppAt(['/studio/jobs/new']);

      const recordingTab = await screen.findByRole('tab', { name: '上傳錄音檔' });
      const rawAsrTab = screen.getByRole('tab', { name: '匯入 raw_asr.json' });
      expect(recordingTab).toHaveAttribute('aria-selected', 'true');
      expect(rawAsrTab).toHaveAttribute('aria-selected', 'false');

      // 拖放 diarization_backend='none' 的 raw_asr.json → 自動切換至 raw_asr 模式並隱藏說話者對應輸入
      const dropzone = screen.getByTestId('raw-asr-dropzone');
      const jsonFile = new File(
        [
          JSON.stringify({
            diarization_backend: 'none',
            segments: [{ speaker: 'SPEAKER_00', results: { cohere: { text: '單人講課' } } }],
          }),
        ],
        'solo_raw_asr.json',
        { type: 'application/json' },
      );
      fireEvent.drop(dropzone, { dataTransfer: { files: [jsonFile] } });

      await waitFor(() => {
        expect(rawAsrTab).toHaveAttribute('aria-selected', 'true');
      });
      expect(await screen.findByText('solo_raw_asr.json')).toBeInTheDocument();
      expect(await screen.findByText(/此檔案未啟用說話者辨識/)).toBeInTheDocument();
      expect(screen.queryByLabelText('SPEAKER_00 顯示名稱')).not.toBeInTheDocument();
      expect(screen.queryByRole('textbox', { name: '說話者對應' })).not.toBeInTheDocument();

      // 在 raw_asr 模式下拖放 .m4a → 自動切回錄音模式並自動帶入會議名稱
      const audioFile = new File(['fake-audio'], '2026_週會錄音.m4a', { type: 'audio/mp4' });
      fireEvent.drop(screen.getByTestId('raw-asr-dropzone'), {
        dataTransfer: { files: [audioFile] },
      });

      await waitFor(() => {
        expect(recordingTab).toHaveAttribute('aria-selected', 'true');
      });
      expect(await screen.findByText('2026_週會錄音.m4a')).toBeInTheDocument();
      expect((screen.getByLabelText('會議名稱') as HTMLInputElement).value).toBe('2026_週會錄音');

      // 手動點擊分頁也能自由切換
      await user.click(rawAsrTab);
      expect(rawAsrTab).toHaveAttribute('aria-selected', 'true');
    });

    it('錄音模式：ASR 引擎與計時引擎連動、取消勾選說話者辨識隱藏說話者對應並送出 diarization=none 至 POST /api/v1/recordings', async () => {
      const user = userEvent.setup();
      let capturedFields: Record<string, string> = {};
      let capturedAudioName = '';
      let recordingsPostCount = 0;

      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (
          String(input) === '/api/v1/recordings' &&
          init?.method === 'POST' &&
          init.body instanceof FormData
        ) {
          capturedFields = {};
          for (const [k, v] of init.body.entries()) {
            if (v instanceof File) {
              capturedAudioName = v.name;
            } else {
              capturedFields[k] = String(v);
            }
          }
        }
        return originalFetch(input, init);
      });

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              engines: ['cohere', 'breeze', 'qwen3'],
              effective_engines: ['cohere', 'breeze', 'qwen3'],
              timing_engine: 'cohere',
              effective_timing_engine: 'cohere',
              engine_concurrency: 3,
              effective_engine_concurrency: 3,
              diarization: 'nemotron3',
              effective_diarization: 'nemotron3',
            }),
          ),
        ),
        http.post('/api/v1/recordings', () => {
          recordingsPostCount += 1;
          return HttpResponse.json(
            { job_id: 'job-rec-001', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
        http.get('/api/v1/jobs/job-rec-001', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-rec-001',
              title: '單人演講',
              job_status: 'queued',
              diarization_enabled: false,
              available_files: [],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-rec-001/segments', () =>
          HttpResponse.json({
            job_id: 'job-rec-001',
            diarization_backend: 'none',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      // 等待管線預設載入
      const timingSelect = (await screen.findByLabelText('計時引擎')) as HTMLSelectElement;
      await waitFor(() => {
        expect(timingSelect.value).toBe('cohere');
      });

      // 選取錄音檔
      const fileInput = screen.getByLabelText('選擇錄音檔或 raw_asr.json 檔案') as HTMLInputElement;
      const audioFile = new File(['audio-bytes'], 'solo_talk.m4a', { type: 'audio/mp4' });
      await user.upload(fileInput, audioFile);
      expect(await screen.findByText('solo_talk.m4a')).toBeInTheDocument();

      const titleInput = screen.getByLabelText('會議名稱') as HTMLInputElement;
      expect(titleInput.value).toBe('solo_talk');
      await user.clear(titleInput);
      await user.type(titleInput, '單人演講');

      // 取消勾選目前的計時引擎 cohere → 計時引擎自動切至剩餘第一個已勾選引擎 breeze
      const cohereCheckbox = screen.getByLabelText('啟用 cohere 引擎') as HTMLInputElement;
      const breezeCheckbox = screen.getByLabelText('啟用 breeze 引擎') as HTMLInputElement;
      const qwen3Checkbox = screen.getByLabelText('啟用 qwen3 引擎') as HTMLInputElement;
      await user.click(cohereCheckbox);
      expect(timingSelect.value).toBe('breeze');
      expect(within(timingSelect).queryByRole('option', { name: 'cohere' })).not.toBeInTheDocument();

      // 再取消勾選 qwen3 → 僅剩 breeze，且 breeze 不可取消勾選（至少保留 1 個）
      await user.click(qwen3Checkbox);
      expect(breezeCheckbox).toBeDisabled();

      // 調整並行數
      const concInput = screen.getByLabelText('引擎並行數') as HTMLInputElement;
      await user.clear(concInput);
      await user.type(concInput, '2');

      // 說話者辨識開關與後端選單
      const diarCheckbox = screen.getByLabelText('啟用說話者辨識') as HTMLInputElement;
      const diarSelect = screen.getByLabelText('說話者辨識後端') as HTMLSelectElement;
      expect(diarCheckbox.checked).toBe(true);
      expect(diarSelect).toBeEnabled();
      expect(screen.getByRole('textbox', { name: '說話者對應' })).toBeInTheDocument();

      // 先填入說話者對應並改選 pyannote-community-1，確認重新勾選能記住先前選項
      await user.type(screen.getByRole('textbox', { name: '說話者對應' }), 'SPEAKER_00=講師');
      await user.selectOptions(diarSelect, 'pyannote-community-1');
      expect(diarSelect.value).toBe('pyannote-community-1');

      // 取消勾選說話者辨識 → 後端選單停用、左側說話者對應隱藏
      await user.click(diarCheckbox);
      expect(diarSelect).toBeDisabled();
      expect(screen.queryByRole('textbox', { name: '說話者對應' })).not.toBeInTheDocument();

      // 重新勾選 → 恢復先前選取的 pyannote-community-1，再取消勾選以送出 diarization=none
      await user.click(diarCheckbox);
      expect(diarSelect).toBeEnabled();
      expect(diarSelect.value).toBe('pyannote-community-1');
      await user.click(diarCheckbox);
      expect(diarSelect).toBeDisabled();

      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));

      expect(await screen.findByRole('heading', { name: '單人演講' })).toBeInTheDocument();
      fetchSpy.mockRestore();

      expect(recordingsPostCount).toBe(1);
      expect(capturedAudioName).toBe('solo_talk.m4a');
      expect(capturedFields).toMatchObject({
        title: '單人演講',
        engines: 'breeze',
        timing_engine: 'breeze',
        engine_concurrency: '2',
        diarization: 'none',
      });
      expect(capturedFields.speakers).toBeUndefined();
    });

    it('系統狀態為紅燈時阻擋錄音模式並顯示原因，但切換至匯入 raw_asr.json 模式可正常建立任務', async () => {
      const user = userEvent.setup();
      let jobsPostCount = 0;

      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(
            makeSystemStatus({
              ready: 'red',
              reasons: ['此主機非 Apple Silicon，無法執行本機 MLX 轉錄'],
            }),
          ),
        ),
        http.post('/api/v1/jobs', () => {
          jobsPostCount += 1;
          return HttpResponse.json(
            { job_id: 'job-raw-red-1', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
        http.get('/api/v1/jobs/job-raw-red-1', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-raw-red-1',
              title: '紅燈下匯入任務',
              job_status: 'queued',
              available_files: [],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-raw-red-1/segments', () =>
          HttpResponse.json({
            job_id: 'job-raw-red-1',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      // 錄音模式下顯示紅燈警告且停用送出按鈕
      const alertBanner = await screen.findByRole('alert');
      expect(alertBanner).toHaveTextContent('此主機非 Apple Silicon，無法執行本機 MLX 轉錄');
      expect(screen.getByRole('button', { name: '建立並開始處理' })).toBeDisabled();

      // 切換至「匯入 raw_asr.json」模式 → 不顯示紅燈阻擋警告，且送出按鈕恢復可用
      await user.click(screen.getByRole('tab', { name: '匯入 raw_asr.json' }));
      expect(screen.queryByText('系統尚未就緒，暫時無法上傳錄音')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: '建立並開始處理' })).toBeEnabled();

      const fileInput = screen.getByLabelText('選擇 raw_asr.json 檔案') as HTMLInputElement;
      const jsonFile = new File(['{"segments":[]}'], 'remote_raw_asr.json', {
        type: 'application/json',
      });
      await user.upload(fileInput, jsonFile);
      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));

      expect(await screen.findByRole('heading', { name: '紅燈下匯入任務' })).toBeInTheDocument();
      expect(jobsPostCount).toBe(1);
    });

    it('在 raw_asr 模式選了未勾選的計時引擎後切回錄音模式時，計時引擎會自動對齊回已勾選引擎清單內', async () => {
      const user = userEvent.setup();

      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(makeSystemStatus({ ready: 'green' })),
        ),
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              engines: ['cohere', 'breeze'],
              effective_engines: ['cohere', 'breeze'],
              timing_engine: 'cohere',
              effective_timing_engine: 'cohere',
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      const recordingTimingSelect = (await screen.findByLabelText('計時引擎')) as HTMLSelectElement;
      await waitFor(() => {
        expect(screen.getByRole('checkbox', { name: '啟用 qwen3 引擎' })).not.toBeChecked();
      });
      expect(recordingTimingSelect.value).toBe('cohere');

      // 切至 raw_asr 模式，改選未勾選的 qwen3 作為計時引擎
      await user.click(screen.getByRole('tab', { name: '匯入 raw_asr.json' }));
      const rawAsrTimingSelect = screen.getByLabelText('計時引擎') as HTMLSelectElement;
      await user.selectOptions(rawAsrTimingSelect, 'qwen3');
      expect(rawAsrTimingSelect.value).toBe('qwen3');

      // 切回錄音模式 → 計時引擎應自動修正回已勾選引擎清單的第一個（cohere）
      await user.click(screen.getByRole('tab', { name: '上傳錄音檔' }));
      await waitFor(() => {
        expect((screen.getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('cohere');
      });
    });

    it('詞庫領域下拉同步顯示含空領域之最新領域清單，並支援「＋ 新增領域…」建立後自動選取送出', async () => {
      const user = userEvent.setup();
      let domains = [
        makeGlossaryDomain({ name: '資安', is_default: true }),
        makeGlossaryDomain({
          name: '空領域專案',
          term_count: 0,
          active_term_count: 0,
          alias_count: 0,
          verified_alias_count: 0,
          is_default: false,
        }),
      ];
      let capturedDomain: FormDataEntryValue | null = null;

      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (String(input) === '/api/v1/recordings' && init?.method === 'POST' && init.body instanceof FormData) {
          capturedDomain = init.body.get('domain');
        }
        return originalFetch(input, init);
      });

      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(makeSystemStatus({ ready: 'green' })),
        ),
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(makePipelineSettings({ domain: null, effective_domain: '資安' })),
        ),
        http.get('/api/v1/glossary/domains', () =>
          HttpResponse.json(makeGlossaryDomainsResponse(domains)),
        ),
        http.post('/api/v1/glossary/domains', async ({ request }) => {
          const body = (await request.json()) as Schemas['CreateGlossaryDomainRequest'];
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
        http.post('/api/v1/recordings', () =>
          HttpResponse.json(
            { job_id: 'job-newdom-1', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          ),
        ),
        http.get('/api/v1/jobs/job-newdom-1', () =>
          HttpResponse.json(
            makeJob({ job_id: 'job-newdom-1', title: '法務錄音', job_status: 'queued', available_files: [] }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/new']);

      const domainSelect = (await screen.findByLabelText('詞庫領域')) as HTMLSelectElement;
      await waitFor(() => {
        expect(Array.from(domainSelect.options).map((o) => o.value)).toContain('空領域專案');
      });

      // 選取「＋ 新增領域…」開啟 CreateDomainModal，選單不卡在 sentinel
      await user.selectOptions(domainSelect, '__create_domain__');
      expect(domainSelect.value).toBe('');

      const dialog = await screen.findByRole('dialog', { name: '新增領域' });
      await user.type(within(dialog).getByLabelText(/領域名稱/), '法務');
      await user.click(within(dialog).getByRole('button', { name: '建立領域' }));

      await waitFor(() => expect(domainSelect.value).toBe('法務'));

      const fileInput = screen.getByLabelText('選擇錄音檔或 raw_asr.json 檔案') as HTMLInputElement;
      await user.upload(fileInput, new File(['a'], 'legal.m4a', { type: 'audio/mp4' }));
      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));

      expect(await screen.findByRole('heading', { name: '法務錄音' })).toBeInTheDocument();
      fetchSpy.mockRestore();
      expect(capturedDomain).toBe('法務');
    });

    it('錄音建單送出動態雲端 ASR、各引擎語言 JSON 與比例計時引擎', async () => {
      const user = userEvent.setup();
      let capturedFields: Record<string, string> = {};
      const originalFetch = globalThis.fetch;
      const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
        if (String(input) === '/api/v1/recordings' && init?.method === 'POST' && init.body instanceof FormData) {
          for (const [key, value] of init.body.entries()) {
            if (!(value instanceof File)) capturedFields[key] = String(value);
          }
        }
        return originalFetch(input, init);
      });
      const openai = makeCloudAsr({
        name: 'openai-w1', kind: 'openai-audio-compat', model: 'whisper-1',
        supports_word_timestamps: false, base_url: 'https://api.openai.com/v1',
      });
      server.use(
        http.get('/api/v1/settings/asr', () =>
          HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [makeCloudAsr(), openai] })),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud' }))),
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(makePipelineSettings({ engines: ['cohere'], effective_engines: ['cohere'] })),
        ),
        http.post('/api/v1/recordings', () =>
          HttpResponse.json({ job_id: 'job-cloud-asr', job_status: 'queued' }, { status: 202 }),
        ),
        http.get('/api/v1/jobs/job-cloud-asr', () =>
          HttpResponse.json(makeJob({ job_id: 'job-cloud-asr', title: '雲端會議', available_files: [] })),
        ),
      );

      renderAppAt(['/studio/jobs/new']);
      await user.click(await screen.findByRole('checkbox', { name: '啟用 asr:gemini-t1 引擎' }));
      await user.click(screen.getByRole('checkbox', { name: '啟用 cohere 引擎' }));
      await user.selectOptions(screen.getByLabelText('asr:gemini-t1 覆寫'), 'auto');
      await user.click(screen.getByRole('checkbox', { name: '啟用 asr:openai-w1 引擎' }));
      await user.selectOptions(screen.getByLabelText('計時引擎'), 'asr:openai-w1');
      expect(screen.getByText(/段落比例時間分配/)).toBeInTheDocument();
      await user.upload(
        screen.getByLabelText('選擇錄音檔或 raw_asr.json 檔案'),
        new File(['audio'], 'cloud.m4a', { type: 'audio/mp4' }),
      );
      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));
      await screen.findByRole('heading', { name: '雲端會議' });
      fetchSpy.mockRestore();
      expect(capturedFields).toMatchObject({
        engines: 'asr:gemini-t1,asr:openai-w1',
        timing_engine: 'asr:openai-w1',
        engine_languages: JSON.stringify({ 'asr:gemini-t1': 'auto' }),
      });
    });

    it('單次僅限本機阻擋預設雲端 ASR 建單', async () => {
      const user = userEvent.setup();
      let postCount = 0;
      server.use(
        http.get('/api/v1/settings/asr', () =>
          HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [makeCloudAsr()] })),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud' }))),
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(makePipelineSettings({
            engines: ['asr:gemini-t1'], effective_engines: ['asr:gemini-t1'],
            timing_engine: 'asr:gemini-t1', effective_timing_engine: 'asr:gemini-t1',
          })),
        ),
        http.post('/api/v1/recordings', () => {
          postCount += 1;
          return HttpResponse.json({ job_id: 'blocked', job_status: 'queued' });
        }),
      );
      renderAppAt(['/studio/jobs/new']);
      await user.click(await screen.findByRole('checkbox', { name: '僅限本機' }));
      await user.upload(
        screen.getByLabelText('選擇錄音檔或 raw_asr.json 檔案'),
        new File(['audio'], 'secret.m4a', { type: 'audio/mp4' }),
      );
      await user.click(screen.getByRole('button', { name: '建立並開始處理' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(/僅限本機.*asr:gemini-t1/);
      expect(postCount).toBe(0);
    });
  });

  describe('4. 任務詳情 (/studio/jobs/:id)', () => {
    beforeEach(() => {
      // 任務詳情頁現在也查詢 LLM 設定（用於顯示模型設定欄）
      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
      );
    });

    it('顯示各轉錄引擎的設定檔、模型、位置與耗時', async () => {
      server.use(
        http.get('/api/v1/jobs/job-engine-info', () =>
          HttpResponse.json(makeJob({
            job_id: 'job-engine-info',
            available_files: [],
            asr_engines: [
              {
                name: 'asr:gemini-prod',
                spec: 'asr:gemini-prod',
                model: 'gemini-transcribe-1',
                locality: 'cloud',
                seconds: 9.75,
              },
              {
                name: 'breeze',
                spec: 'breeze',
                model: 'breeze-asr-25',
                locality: 'local',
                seconds: 4.5,
              },
            ],
          })),
        ),
        http.get('/api/v1/jobs/job-engine-info/segments', () =>
          HttpResponse.json({ job_id: 'job-engine-info', segments: [] }),
        ),
      );

      renderAppAt(['/studio/jobs/job-engine-info']);

      const table = await screen.findByRole('table', { name: '轉錄引擎資訊' });
      expect(within(table).getByText('asr:gemini-prod')).toBeInTheDocument();
      expect(within(table).getByText('gemini-transcribe-1')).toBeInTheDocument();
      expect(within(table).getByText('雲端')).toBeInTheDocument();
      expect(within(table).getByText('9.75 秒')).toBeInTheDocument();
      expect(within(table).getByText('breeze-asr-25')).toBeInTheDocument();
      expect(within(table).getByText('本機')).toBeInTheDocument();
      expect(within(table).getByText('4.50 秒')).toBeInTheDocument();
    });

    it('進行中時每 2 秒（隱藏 10 秒）輪詢直到終止狀態並顯示進度與警告', async () => {
      vi.useFakeTimers();
      let hiddenFlag = false;
      Object.defineProperty(document, 'hidden', {
        configurable: true,
        get: () => hiddenFlag,
      });

      let pollCount = 0;
      server.use(
        http.get('/api/v1/jobs/job-live/segments', () =>
          HttpResponse.json({ job_id: 'job-live', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-live', () => {
          pollCount += 1;
          if (pollCount === 1) {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-live',
                title: '即時輪詢任務',
                job_status: 'queued',
                queue_position: 1,
                available_files: [],
              }),
            );
          }
          if (pollCount === 2) {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-live',
                title: '即時輪詢任務',
                job_status: 'running',
                stage: 'correcting',
                stage_progress: { done: 4, total: 8 },
                llm_loading: true,
                warnings: ['第 2 段背景雜訊偏高'],
                available_files: [],
              }),
            );
          }
          return HttpResponse.json(
            makeJob({
              job_id: 'job-live',
              title: '即時輪詢任務',
              job_status: 'llm_done',
              warnings: ['第 2 段背景雜訊偏高'],
              available_files: ['srt'],
            }),
          );
        }),
        http.get('/api/v1/jobs/job-live/files/srt', () =>
          HttpResponse.text('1\n00:00:00,000 --> 00:00:02,000\n測試字幕'),
        ),
      );

      renderAppAt(['/studio/jobs/job-live']);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      expect(screen.getByText('佇列順位：第 2 位')).toBeInTheDocument();
      expect(pollCount).toBe(1);

      // 2 秒後輪詢 → running
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(screen.getByText('正在執行：LLM 融合校正')).toBeInTheDocument();
      expect(screen.getByText('4 / 8 (50%)')).toBeInTheDocument();
      expect(screen.getByText('LLM 模型載入中')).toBeInTheDocument();
      expect(screen.getByText('第 2 段背景雜訊偏高')).toBeInTheDocument();
      expect(pollCount).toBe(2);

      // 切換為分頁隱藏（10 秒輪詢）：前進 2 秒不應請求，前進到 10 秒才請求
      await act(async () => {
        hiddenFlag = true;
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      expect(pollCount).toBe(2);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(7500);
      });
      expect(pollCount).toBe(3);
      expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('測試字幕');

      // 進入終止狀態 llm_done 後停止輪詢
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15000);
      });
      expect(pollCount).toBe(3);
    });

    it('失敗時顯示 error_message 與重跑按鈕，點擊開啟重新執行對話框並確認送出後導向新詳情頁', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-fail/segments', () =>
          HttpResponse.json({ job_id: 'job-fail', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-rerun-002/segments', () =>
          HttpResponse.json({ job_id: 'job-rerun-002', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-fail', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-fail',
              title: '失敗任務',
              job_status: 'failed',
              error_message: 'LLM 伺服器連線被拒絕',
              available_files: [],
            }),
          ),
        ),
        http.post('/api/v1/jobs/job-fail/rerun', () =>
          HttpResponse.json(
            { job_id: 'job-rerun-002', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          ),
        ),
        http.get('/api/v1/jobs/job-rerun-002', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-rerun-002',
              title: '重跑後新任務',
              job_status: 'queued',
              queue_position: 0,
              available_files: [],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/job-fail']);

      expect(await screen.findByText('LLM 伺服器連線被拒絕')).toBeInTheDocument();
      // 失敗任務頁首亦顯示「重新執行…」
      expect(screen.getByRole('button', { name: '重新執行…' })).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: '重跑任務' }));

      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));

      expect(await screen.findByRole('heading', { name: '重跑後新任務' })).toBeInTheDocument();
    });

    it('產物分頁預覽（text）與帶 Bearer Auth 下載（含 docx）與審閱/量測導向', async () => {
      const user = userEvent.setup();
      window.localStorage.setItem(API_KEY_STORAGE_KEY, 'test-secret-key');
      const authHeadersSeen: Array<{ kind: string; auth: string | null; download: string | null }> =
        [];

      server.use(
        http.get('/api/v1/jobs/job-files', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-files',
              title: '完整產物任務',
              job_status: 'llm_done',
              available_files: [
                'srt',
                'transcript',
                'summary',
                'ensemble_report',
                'transcript_docx',
                'summary_docx',
                'ensemble_report_docx',
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-files/files/:kind', ({ params, request }) => {
          const url = new URL(request.url);
          const kind = String(params.kind);
          authHeadersSeen.push({
            kind,
            auth: request.headers.get('authorization'),
            download: url.searchParams.get('download'),
          });
          if (kind === 'srt') return HttpResponse.text('1\n00:00:01,000 --> 00:00:03,000\n你好');
          if (kind === 'transcript') return HttpResponse.text('# 逐字稿內容\n\n主持人：開始');
          if (kind === 'summary') return HttpResponse.text('# 會議總結\n\n- 決議導入 MFA');
          if (kind === 'ensemble_report') return HttpResponse.text('# 引擎比對報告\n\n一致率 95%');
          return new HttpResponse('docx-binary', {
            status: 200,
            headers: {
              'Content-Type':
                'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            },
          });
        }),
        http.get('/api/v1/jobs/job-files/segments', () =>
          HttpResponse.json({
            job_id: 'job-files',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/job-files']);

      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('你好');

      await user.click(screen.getByRole('tab', { name: '逐字稿 (.md)' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('逐字稿內容');

      await user.click(screen.getByRole('tab', { name: '會議總結' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('決議導入 MFA');

      await user.click(screen.getByRole('tab', { name: '引擎比對報告' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('一致率 95%');

      await user.click(screen.getByRole('button', { name: '下載 逐字稿 (.docx)' }));
      await waitFor(() => {
        expect(
          authHeadersSeen.some(
            (h) =>
              h.kind === 'transcript_docx' &&
              h.download === 'true' &&
              h.auth === 'Bearer test-secret-key',
          ),
        ).toBe(true);
      });

      // 確認有審閱與量測按鈕可點擊導向
      expect(screen.getByRole('button', { name: '開始審閱' })).toBeEnabled();
      const evalBtn = screen.getByRole('button', { name: '正確稿量測' });
      expect(evalBtn).toBeEnabled();
      await user.click(screen.getByRole('button', { name: '開始審閱' }));
      expect(await screen.findByRole('button', { name: /送出定稿/ })).toBeInTheDocument();
    });

    it('點擊「正確稿量測」可前往 /studio/jobs/:id/eval', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-eval-nav/segments', () =>
          HttpResponse.json({ job_id: 'job-eval-nav', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-eval-nav', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-eval-nav',
              title: '量測導向任務',
              job_status: 'llm_done',
              available_files: [],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/job-eval-nav']);
      const evalBtn = await screen.findByRole('button', { name: '正確稿量測' });
      await user.click(evalBtn);

      expect(await screen.findByText('量測導向任務')).toBeInTheDocument();
    });

    it('has_audio 為 true 時顯示清除錄音按鈕，經 ConfirmDialog 確認後呼叫 DELETE /audio 並刷新', async () => {
      const user = userEvent.setup();
      let audioDeleted = false;

      server.use(
        http.get('/api/v1/jobs/job-audio/segments', () =>
          HttpResponse.json({ job_id: 'job-audio', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-audio', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-audio',
              title: '含錄音任務',
              job_status: 'llm_done',
              has_audio: !audioDeleted,
              available_files: [],
            }),
          ),
        ),
        http.delete('/api/v1/jobs/job-audio/audio', () => {
          audioDeleted = true;
          return HttpResponse.json({ deleted: true, job_id: 'job-audio' });
        }),
      );

      renderAppAt(['/studio/jobs/job-audio']);

      const clearBtn = await screen.findByRole('button', { name: '清除錄音' });
      await user.click(clearBtn);

      expect(await screen.findByText('清除原始錄音')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: '確認清除' }));

      await waitFor(() => {
        expect(audioDeleted).toBe(true);
        expect(screen.queryByRole('button', { name: '清除錄音' })).not.toBeInTheDocument();
      });
    });

    it('diarization_enabled 為 false 時，任務資訊卡顯示「說話者：已停用（靜音切分）」', async () => {
      server.use(
        http.get('/api/v1/jobs/job-no-diar/segments', () =>
          HttpResponse.json({
            job_id: 'job-no-diar',
            diarization_backend: 'none',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-no-diar', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-no-diar',
              title: '單人演講錄音',
              job_status: 'llm_done',
              diarization_enabled: false,
              available_files: [],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/job-no-diar']);

      expect(await screen.findByRole('heading', { name: '單人演講錄音' })).toBeInTheDocument();
      expect(screen.getByText('說話者：已停用（靜音切分）')).toBeInTheDocument();
    });

    it('進行中或補產會議總結期間停用「刪除任務」按鈕；確認後呼叫 DELETE /api/v1/jobs/{id}、清草稿並導回 /studio/jobs', async () => {
      const user = userEvent.setup();

      // 1. 主任務進行中時「刪除任務」停用
      server.use(
        http.get('/api/v1/jobs/job-del-running', () =>
          HttpResponse.json(
            makeJob({ job_id: 'job-del-running', title: '執行中詳情', job_status: 'running', available_files: [] }),
          ),
        ),
        http.get('/api/v1/jobs/job-del-running/segments', () =>
          HttpResponse.json({ job_id: 'job-del-running', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
      );
      const view1 = renderAppAt(['/studio/jobs/job-del-running']);
      expect(await screen.findByRole('button', { name: '刪除任務' })).toBeDisabled();
      view1.unmount();

      // 2. 補產會議總結進行中時「刪除任務」停用
      server.use(
        http.get('/api/v1/jobs/job-del-sum', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-del-sum',
              title: '補產總結詳情',
              job_status: 'llm_done',
              summary_status: 'running',
              available_files: ['srt', 'transcript'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-del-sum/segments', () =>
          HttpResponse.json({ job_id: 'job-del-sum', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-del-sum/files/:kind', () => HttpResponse.text('內容')),
      );
      const view2 = renderAppAt(['/studio/jobs/job-del-sum']);
      expect(await screen.findByRole('button', { name: '刪除任務' })).toBeDisabled();
      view2.unmount();

      // 3. 終止狀態可點擊「刪除任務」，確認後呼叫 DELETE、清草稿並導回列表
      let deleteCalled = false;
      window.localStorage.setItem(getDraftStorageKey('job-del-ok'), '{"version":1,"edits":{"1":"draft"}}');

      server.use(
        http.get('/api/v1/jobs/job-del-ok', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-del-ok',
              title: '待刪除詳情任務',
              job_status: 'llm_done',
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-del-ok/segments', () =>
          HttpResponse.json({ job_id: 'job-del-ok', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-del-ok/files/:kind', () => HttpResponse.text('1\n00:00:00,000 --> 00:00:01,000\n測試')),
        http.delete('/api/v1/jobs/job-del-ok', () => {
          deleteCalled = true;
          return HttpResponse.json({ deleted: true, job_id: 'job-del-ok' } satisfies Schemas['DeleteJobResponse']);
        }),
        http.get('/api/v1/jobs', () =>
          HttpResponse.json(makeJobListResponse([], { total: 0 })),
        ),
      );

      renderAppAt(['/studio/jobs/job-del-ok']);
      const delBtn = await screen.findByRole('button', { name: '刪除任務' });
      expect(delBtn).toBeEnabled();
      await user.click(delBtn);

      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText(/外部 CLI/)).toBeInTheDocument();
      expect(within(dialog).getByText(/共用詞庫/)).toBeInTheDocument();
      await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(deleteCalled).toBe(true);
      });
      expect(window.localStorage.getItem(getDraftStorageKey('job-del-ok'))).toBeNull();
      expect(await screen.findByText('已刪除任務')).toBeInTheDocument();
      expect(await screen.findByRole('heading', { name: '任務列表' })).toBeInTheDocument();
    });

    it('詳情頁刪除收到 409 時關閉對話框、顯示錯誤訊息並重抓任務狀態', async () => {
      const user = userEvent.setup();
      let nowRunning = false;

      server.use(
        http.get('/api/v1/jobs/job-del-409', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-del-409',
              title: '競態衝突詳情',
              job_status: nowRunning ? 'running' : 'llm_done',
              available_files: ['transcript'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-del-409/segments', () =>
          HttpResponse.json({ job_id: 'job-del-409', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-del-409/files/:kind', () => HttpResponse.text('內容')),
        http.delete('/api/v1/jobs/job-del-409', () => {
          nowRunning = true;
          return HttpResponse.json(
            { detail: '任務仍在排隊、執行中或正在補產會議總結，無法刪除' },
            { status: 409 },
          );
        }),
      );

      renderAppAt(['/studio/jobs/job-del-409']);
      const delBtn = await screen.findByRole('button', { name: '刪除任務' });
      await user.click(delBtn);
      const dialog = await screen.findByRole('dialog');
      await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      });
      expect(await screen.findByText('任務仍在排隊、執行中或正在補產會議總結，無法刪除')).toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getByRole('button', { name: '刪除任務' })).toBeDisabled();
      });
    });
  });

  describe('Ticket 49：工作台任務詳情頁單獨補產會議總結', () => {
    it('會議總結分頁空狀態可開對話框選模型與 docx，送出後輪詢至完成並顯示預覽與下載按鈕', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

      let phase: 'idle' | 'queued' | 'loading' | 'running' | 'done' = 'idle';
      let capturedBody: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              summary_llm: 'profile:lmstudio',
              docx: false,
              effective_docx: false,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              summary_llm: 'profile:lmstudio',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
                {
                  name: 'qwen4',
                  kind: 'llama-server',
                  base_url: '',
                  model: 'qwen4.gguf',
                  locality: 'local',
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: '/models/qwen4.gguf',
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-studio-sum', () => {
          if (phase === 'idle') {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-studio-sum',
                title: '無總結任務',
                job_status: 'llm_done',
                available_files: ['srt', 'transcript'],
                can_summarize: true,
              }),
            );
          }
          if (phase === 'queued') {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-studio-sum',
                title: '無總結任務',
                job_status: 'llm_done',
                available_files: ['srt', 'transcript'],
                can_summarize: true,
                summary_status: 'queued',
                summary_queue_position: 1,
              }),
            );
          }
          if (phase === 'loading') {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-studio-sum',
                title: '無總結任務',
                job_status: 'llm_done',
                available_files: ['srt', 'transcript'],
                can_summarize: true,
                summary_status: 'running',
                llm_loading: true,
              }),
            );
          }
          if (phase === 'running') {
            return HttpResponse.json(
              makeJob({
                job_id: 'job-studio-sum',
                title: '無總結任務',
                job_status: 'llm_done',
                available_files: ['srt', 'transcript'],
                can_summarize: true,
                summary_status: 'running',
                llm_loading: false,
              }),
            );
          }
          return HttpResponse.json(
            makeJob({
              job_id: 'job-studio-sum',
              title: '無總結任務',
              job_status: 'llm_done',
              available_files: ['srt', 'transcript', 'summary', 'summary_docx'],
              can_summarize: false,
            }),
          );
        }),
        http.get('/api/v1/jobs/job-studio-sum/segments', () =>
          HttpResponse.json({
            job_id: 'job-studio-sum',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-studio-sum/files/:kind', ({ params }) => {
          if (params.kind === 'srt') {
            return HttpResponse.text('1\n00:00:00,000 --> 00:00:02,000\n字幕內容');
          }
          if (params.kind === 'summary') {
            return HttpResponse.text('### 補產總結\n\n- 確認進度');
          }
          return HttpResponse.text('逐字稿');
        }),
        http.post('/api/v1/jobs/job-studio-sum/summarize', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          phase = 'queued';
          return HttpResponse.json(
            {
              job_id: 'job-studio-sum',
              summary_status: 'queued',
            } satisfies Schemas['SummarizeJobAcceptedResponse'],
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/jobs/job-studio-sum']);

      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      const openBtn = await screen.findByRole('button', { name: '產生會議總結' });
      await user.click(openBtn);

      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      expect(
        within(dialog).getByRole('radio', { name: /僅（重新）生成會議總結/ }),
      ).toBeChecked();
      const select = within(dialog).getByLabelText('總結 LLM 服務') as HTMLSelectElement;
      expect(select.value).toBe('profile:lmstudio');
      const docxCheckbox = within(dialog).getByLabelText('同時輸出 Word (.docx)') as HTMLInputElement;
      expect(docxCheckbox.checked).toBe(false);

      expect(within(select).queryByRole('option', {name: /進階版/})).toBeNull();
      await user.selectOptions(select, 'profile:qwen4');
      await user.selectOptions(within(dialog).getByLabelText('整理方法'), 'checked');
      await user.click(within(dialog).getByLabelText('低溫取樣'));
      await user.click(docxCheckbox);
      await user.click(within(dialog).getByRole('button', { name: '開始產生' }));

      await waitFor(() => {
        expect(capturedBody).toEqual({ summary_llm: 'profile:qwen4', summary_options: { method: 'checked', low_temperature: true }, docx: true, force: false });
      });

      expect(await screen.findByText(/排隊中，前面還有 1 個/)).toBeInTheDocument();

      phase = 'loading';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(await screen.findByText(/載入語言模型中/)).toBeInTheDocument();

      phase = 'running';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(await screen.findByText(/正在產生會議總結/)).toBeInTheDocument();

      phase = 'done';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('補產總結');
      expect(screen.getByRole('button', { name: '複製內容' })).toBeEnabled();
      expect(screen.getByRole('button', { name: '下載 summary' })).toBeEnabled();
      expect(screen.getByRole('button', { name: '下載 會議總結 (.docx)' })).toBeEnabled();
      expect(await screen.findByText('會議總結已產生')).toBeInTheDocument();
    });

    it('原任務 local_only=true 時對話框停用雲端選項並阻擋送出空值，外部 CLI 任務停用產生按鈕', async () => {
      const user = userEvent.setup();

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              summary_llm: null,
              docx: true,
              effective_docx: true,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              summary_llm: null,
              llm: null,
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
                {
                  name: 'cloud_openai',
                  kind: 'openai-compat',
                  base_url: 'https://api.openai.com/v1',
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
        http.get('/api/v1/jobs/job-local-only', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-local-only',
              title: '機密會議',
              job_status: 'llm_done',
              available_files: ['srt', 'transcript'],
              can_summarize: true,
              request_params: { local_only: true },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-local-only/segments', () =>
          HttpResponse.json({ job_id: 'job-local-only', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-local-only/files/:kind', () => HttpResponse.text('內容')),
      );

      const view1 = renderAppAt(['/studio/jobs/job-local-only']);
      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      await user.click(await screen.findByRole('button', { name: '產生會議總結' }));

      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      expect(
        within(dialog).getByRole('radio', { name: /僅（重新）生成會議總結/ }),
      ).toBeChecked();
      const docxCheckbox = within(dialog).getByLabelText('同時輸出 Word (.docx)') as HTMLInputElement;
      expect(docxCheckbox.checked).toBe(true);
      const select = within(dialog).getByLabelText('總結 LLM 服務') as HTMLSelectElement;
      const cloudOpt = within(select).getByRole('option', {
        name: /cloud_openai/,
      }) as HTMLOptionElement;
      const agyOpt = within(select).getByRole('option', { name: /agy/ }) as HTMLOptionElement;
      expect(cloudOpt.disabled).toBe(true);
      expect(agyOpt.disabled).toBe(true);

      // 未選擇本機模型時送出會顯示繁中錯誤並阻擋請求
      const submitBtn = within(dialog).getByRole('button', { name: '開始產生' });
      expect(within(dialog).getByText(/請選擇本機 LLM 服務/)).toBeInTheDocument();
      await user.click(submitBtn);
      expect(await within(dialog).findByRole('alert')).toHaveTextContent(/請選擇本機 LLM 服務/);

      // 改選本機模型後可正常送出
      await user.selectOptions(select, 'profile:lmstudio');
      expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
      view1.unmount();

      // 外部 CLI 任務停用按鈕並顯示原因
      server.use(
        http.get('/api/v1/jobs/job-cli-studio', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-cli-studio',
              title: '外部 CLI 任務',
              job_status: 'llm_done',
              available_files: ['srt', 'transcript'],
              can_summarize: false,
              summarize_disabled_reason: '外部 CLI 任務不支援透過網頁寫入檔案',
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-cli-studio/segments', () =>
          HttpResponse.json({ job_id: 'job-cli-studio', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-cli-studio/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-cli-studio']);
      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      expect(await screen.findByText('外部 CLI 任務不支援透過網頁寫入檔案')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '產生會議總結' })).toBeDisabled();
    });

    it('工作台補產失敗時顯示錯誤與「重新設定並重試」按鈕，點擊可重開對話框', async () => {
      const user = userEvent.setup();

      server.use(
        http.get('/api/v1/jobs/job-studio-fail', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-studio-fail',
              title: '總結失敗任務',
              job_status: 'human_reviewed',
              available_files: ['srt', 'transcript'],
              can_summarize: true,
              summary_status: 'failed',
              summary_error: '提示詞超過上限',
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-studio-fail/segments', () =>
          HttpResponse.json({ job_id: 'job-studio-fail', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-studio-fail/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-studio-fail']);
      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      expect(await screen.findByText('提示詞超過上限')).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: '重新設定並重試' }));
      const retryDialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      expect(
        within(retryDialog).getByRole('radio', { name: /僅（重新）生成會議總結/ }),
      ).toBeChecked();
    });
  });

  describe('5. Ticket 54：pending 任務非進行中語意對齊', () => {
    it('任務列表允許勾選與全選 pending 任務並批次刪除，同時仍跳過 queued/running 任務', async () => {
      const user = userEvent.setup();
      let deletedBatchIds: string[] = [];

      const jobs = [
        makeJob({ job_id: 'job-pending-1', title: '殘留待處理任務', job_status: 'pending' }),
        makeJob({ job_id: 'job-done-2', title: '已完成任務', job_status: 'llm_done' }),
        makeJob({ job_id: 'job-run-3', title: '執行中任務', job_status: 'running' }),
        makeJob({ job_id: 'job-queue-4', title: '排隊中任務', job_status: 'queued' }),
      ];

      server.use(
        http.get('/api/v1/jobs', () =>
          HttpResponse.json(
            makeJobListResponse(
              deletedBatchIds.length > 0
                ? jobs.filter((j) => !deletedBatchIds.includes(j.job_id))
                : jobs,
            ),
          ),
        ),
        http.post('/api/v1/jobs/batch-delete', async ({ request }) => {
          const body = (await request.json()) as { job_ids: string[] };
          deletedBatchIds = body.job_ids;
          return HttpResponse.json({
            deleted_ids: body.job_ids,
            skipped: [],
          } satisfies Schemas['BatchDeleteJobsResponse']);
        }),
      );

      renderAppAt(['/studio/jobs']);

      expect(await screen.findByText('殘留待處理任務')).toBeInTheDocument();
      expect(screen.getByText('待處理')).toBeInTheDocument();

      const cbPending = screen.getByRole('checkbox', {
        name: '選取任務 殘留待處理任務',
      }) as HTMLInputElement;
      const cbDone = screen.getByRole('checkbox', {
        name: '選取任務 已完成任務',
      }) as HTMLInputElement;
      const cbRun = screen.getByRole('checkbox', {
        name: '選取任務 執行中任務',
      }) as HTMLInputElement;
      const cbQueue = screen.getByRole('checkbox', {
        name: '選取任務 排隊中任務',
      }) as HTMLInputElement;

      expect(cbPending).toBeEnabled();
      expect(cbDone).toBeEnabled();
      expect(cbRun).toBeDisabled();
      expect(cbQueue).toBeDisabled();

      // 點擊表頭全選：應涵蓋 pending 與 llm_done，跳過 running 與 queued
      await user.click(screen.getByRole('checkbox', { name: '全選本頁可刪除任務' }));
      expect(cbPending.checked).toBe(true);
      expect(cbDone.checked).toBe(true);
      expect(cbRun.checked).toBe(false);
      expect(cbQueue.checked).toBe(false);
      expect(screen.getByText('已選 2 筆')).toBeInTheDocument();

      // 執行批次刪除
      await user.click(screen.getByRole('button', { name: /刪除已選/ }));
      const dialog = await screen.findByRole('dialog');
      await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(deletedBatchIds).toEqual(['job-pending-1', 'job-done-2']);
      });
    });

    it('任務列表僅剩 pending 與終止狀態任務時不進行 2 秒背景輪詢', async () => {
      vi.useFakeTimers();
      let fetchCount = 0;

      server.use(
        http.get('/api/v1/jobs', () => {
          fetchCount += 1;
          return HttpResponse.json(
            makeJobListResponse([
              makeJob({ job_id: 'job-p-only', title: '待處理測試紀錄', job_status: 'pending' }),
              makeJob({ job_id: 'job-d-only', title: '已完成紀錄', job_status: 'llm_done' }),
            ]),
          );
        }),
      );

      renderAppAt(['/studio/jobs']);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      expect(fetchCount).toBe(1);
      expect(screen.getByText('待處理')).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(fetchCount).toBe(1);
    });

    it('任務詳情頁面對 pending 任務不顯示進行中轉圈、解鎖刪除與清除錄音且可刪除導回列表', async () => {
      const user = userEvent.setup();
      let deletedId: string | null = null;

      server.use(
        http.get('/api/v1/jobs/job-pending-detail', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-pending-detail',
              title: '殘留待處理詳情',
              job_status: 'pending',
              has_audio: true,
              available_files: [],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-pending-detail/segments', () =>
          HttpResponse.json({
            job_id: 'job-pending-detail',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.delete('/api/v1/jobs/job-pending-detail', () => {
          deletedId = 'job-pending-detail';
          return HttpResponse.json({
            job_id: 'job-pending-detail',
            deleted: true,
          } satisfies Schemas['DeleteJobResponse']);
        }),
        http.get('/api/v1/jobs', () => HttpResponse.json(makeJobListResponse([]))),
      );

      renderAppAt(['/studio/jobs/job-pending-detail']);

      expect(await screen.findByRole('heading', { name: '殘留待處理詳情' })).toBeInTheDocument();
      expect(screen.getByText('待處理')).toBeInTheDocument();
      expect(screen.queryByRole('region', { name: '執行進度' })).not.toBeInTheDocument();
      expect(screen.queryByText('正在執行處理流程…')).not.toBeInTheDocument();

      const delBtn = screen.getByRole('button', { name: '刪除任務' });
      const clearAudioBtn = screen.getByRole('button', { name: '清除錄音' });
      expect(delBtn).toBeEnabled();
      expect(clearAudioBtn).toBeEnabled();

      await user.click(delBtn);
      const dialog = await screen.findByRole('dialog');
      await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));

      await waitFor(() => {
        expect(deletedId).toBe('job-pending-detail');
      });
      expect(await screen.findByRole('heading', { name: '任務列表' })).toBeInTheDocument();
    });

    it('任務詳情頁面對 pending 任務不進行 2 秒背景輪詢', async () => {
      vi.useFakeTimers();
      let detailFetches = 0;

      server.use(
        http.get('/api/v1/jobs/job-pending-nopoll', () => {
          detailFetches += 1;
          return HttpResponse.json(
            makeJob({
              job_id: 'job-pending-nopoll',
              title: '不輪詢待處理任務',
              job_status: 'pending',
              available_files: [],
            }),
          );
        }),
        http.get('/api/v1/jobs/job-pending-nopoll/segments', () =>
          HttpResponse.json({
            job_id: 'job-pending-nopoll',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/job-pending-nopoll']);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(100);
      });
      expect(detailFetches).toBe(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(detailFetches).toBe(1);
    });
  });

  describe('6. Ticket 60：三階段重新執行對話框與來源追溯', () => {
    it('頁首「重新執行…」開啟三階段對話框，已清除錄音但有 raw_asr 時停用從錄音重跑並自動預選沿用轉錄', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-no-audio', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-no-audio',
              title: '已清除錄音會議',
              kind: 'recording',
              has_audio: false,
              job_status: 'llm_done',
              available_files: ['raw_asr', 'srt', 'transcript'],
              can_summarize: true,
              can_resummarize: true,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-no-audio/segments', () =>
          HttpResponse.json({
            job_id: 'job-no-audio',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-no-audio/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-no-audio']);

      const rerunBtn = await screen.findByRole('button', { name: '重新執行…' });
      await user.click(rerunBtn);

      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      const fromAudioRadio = within(dialog).getByRole('radio', { name: /從錄音完整重跑/ });
      const fromFusionRadio = within(dialog).getByRole('radio', {
        name: /沿用轉錄結果重跑 LLM 融合校正/,
      });
      const summaryOnlyRadio = within(dialog).getByRole('radio', {
        name: /僅（重新）生成會議總結/,
      });

      expect(fromAudioRadio).toBeDisabled();
      expect(within(dialog).getByText(/原始錄音已清除或不存在/)).toBeInTheDocument();
      expect(fromFusionRadio).toBeEnabled();
      expect(fromFusionRadio).toBeChecked();
      expect(summaryOnlyRadio).toBeEnabled();
    });

    it('開啟即載入原任務參數，支援一鍵「套用目前全域設定」與「還原原任務參數」切換', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              engines: ['cohere', 'breeze'],
              effective_engines: ['cohere', 'breeze'],
              timing_engine: 'breeze',
              effective_timing_engine: 'breeze',
              diarization: 'pyannote-community-1',
              effective_diarization: 'pyannote-community-1',
              engine_concurrency: 2,
              effective_engine_concurrency: 2,
              language: 'en',
              effective_language: 'en',
              domain: '半導體',
              effective_domain: '半導體',
              correction_llm: 'profile:qwen4',
              summary_llm: 'profile:lmstudio',
              docx: true,
              effective_docx: true,
              no_correction: false,
              effective_no_correction: false,
              no_summary: false,
              effective_no_summary: false,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
                {
                  name: 'qwen4',
                  kind: 'llama-server',
                  base_url: '',
                  model: 'qwen4.gguf',
                  locality: 'local',
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: '/models/qwen4.gguf',
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-orig-params', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-orig-params',
              title: '原參數會議',
              kind: 'recording',
              has_audio: true,
              domain_tag: '資安',
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                engines: ['cohere', 'qwen3'],
                timing_engine: 'qwen3',
                diarization: 'nemotron3',
                engine_concurrency: 4,
                language: 'zh',
                domain: '資安',
                speakers: 'SPEAKER_00=王經理',
                correction_llm: 'profile:lmstudio',
                summary_llm: 'profile:qwen4',
                docx: false,
                no_correction: false,
                no_summary: false,
                local_only: false,
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-orig-params/segments', () =>
          HttpResponse.json({
            job_id: 'job-orig-params',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-orig-params/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-orig-params']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      expect(within(dialog).getByText(/目前載入：原任務參數/)).toBeInTheDocument();
      expect((within(dialog).getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('qwen3');
      expect((within(dialog).getByLabelText('語言') as HTMLSelectElement).value).toBe('zh');
      expect((within(dialog).getByLabelText('詞庫領域') as HTMLSelectElement).value).toBe('資安');
      expect((within(dialog).getByLabelText('並行數') as HTMLInputElement).value).toBe('4');
      expect((within(dialog).getByLabelText('說話者顯示名稱') as HTMLInputElement).value).toBe(
        'SPEAKER_00=王經理',
      );
      expect((within(dialog).getByLabelText('融合校正 LLM') as HTMLSelectElement).value).toBe(
        'profile:lmstudio',
      );
      expect((within(dialog).getByLabelText('會議總結 LLM') as HTMLSelectElement).value).toBe(
        'profile:qwen4',
      );
      expect(within(dialog).getByRole('checkbox', { name: '校正' })).toBeChecked();
      expect(within(dialog).getByRole('checkbox', { name: '總結' })).toBeChecked();
      expect(within(dialog).getByLabelText(/輸出 Word 文件/)).not.toBeChecked();

      // 套用目前全域設定
      await user.click(within(dialog).getByRole('button', { name: '套用目前全域設定' }));
      expect(within(dialog).getByText(/目前載入：目前全域設定/)).toBeInTheDocument();
      expect((within(dialog).getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('breeze');
      expect((within(dialog).getByLabelText('語言') as HTMLSelectElement).value).toBe('en');
      expect((within(dialog).getByLabelText('詞庫領域') as HTMLSelectElement).value).toBe('半導體');
      expect((within(dialog).getByLabelText('並行數') as HTMLInputElement).value).toBe('2');
      expect((within(dialog).getByLabelText('融合校正 LLM') as HTMLSelectElement).value).toBe(
        'profile:qwen4',
      );
      expect((within(dialog).getByLabelText('會議總結 LLM') as HTMLSelectElement).value).toBe(
        'profile:lmstudio',
      );
      expect(within(dialog).getByLabelText(/輸出 Word 文件/)).toBeChecked();

      // 還原原任務參數
      const restoreBtn = within(dialog).getByRole('button', { name: '還原原任務參數' });
      expect(restoreBtn).toBeEnabled();
      await user.click(restoreBtn);
      expect(within(dialog).getByText(/目前載入：原任務參數/)).toBeInTheDocument();
      expect((within(dialog).getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('qwen3');
      expect((within(dialog).getByLabelText('詞庫領域') as HTMLSelectElement).value).toBe('資安');
    });

    it('缺少歷史 request_params 之舊任務自動載入全域設定、顯示提示並停用「還原原任務參數」', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              timing_engine: 'breeze',
              effective_timing_engine: 'breeze',
              language: 'ja',
              effective_language: 'ja',
              domain: '半導體',
              effective_domain: '半導體',
              no_correction: true,
              effective_no_correction: true,
              no_summary: false,
              effective_no_summary: false,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-legacy-empty', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-legacy-empty',
              title: '早期 CLI 舊任務',
              kind: 'raw_asr',
              has_audio: false,
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: null,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-legacy-empty/segments', () =>
          HttpResponse.json({
            job_id: 'job-legacy-empty',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-legacy-empty/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-legacy-empty']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      expect(
        within(dialog).getByText(/此舊任務未記錄原始建單參數，已改為載入目前全域流程設定/),
      ).toBeInTheDocument();
      expect(within(dialog).getByRole('button', { name: '還原原任務參數' })).toBeDisabled();
      expect((within(dialog).getByLabelText('計時引擎') as HTMLSelectElement).value).toBe('breeze');
      expect((within(dialog).getByLabelText('語言') as HTMLSelectElement).value).toBe('ja');
      expect((within(dialog).getByLabelText('詞庫領域') as HTMLSelectElement).value).toBe('半導體');
      expect(within(dialog).getByRole('checkbox', { name: '校正' })).not.toBeChecked();
      expect(within(dialog).getByRole('checkbox', { name: '總結' })).toBeChecked();
    });

    it('from_fusion 以正向開關反映原參數，關閉功能時停用 Provider 並送出反向旗標與空字串覆寫', async () => {
      const user = userEvent.setup();
      let capturedBody: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-fusion-src', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-fusion-src',
              title: '融合來源任務',
              kind: 'recording',
              has_audio: true,
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                engines: ['cohere', 'breeze'],
                timing_engine: 'cohere',
                diarization: 'nemotron3',
                language: 'zh',
                domain: '資安',
                correction_llm: 'profile:lmstudio',
                summary_llm: 'profile:lmstudio',
                no_correction: false,
                no_summary: false,
                docx: false,
                local_only: false,
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-fusion-src/segments', () =>
          HttpResponse.json({
            job_id: 'job-fusion-src',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-fusion-src/files/:kind', () => HttpResponse.text('內容')),
        http.post('/api/v1/jobs/job-fusion-src/rerun', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            { job_id: 'job-fusion-new', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
        http.get('/api/v1/jobs/job-fusion-new', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-fusion-new',
              title: '融合來源任務',
              kind: 'raw_asr',
              job_status: 'queued',
              queue_position: 0,
              available_files: [],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-fusion-new/segments', () =>
          HttpResponse.json({
            job_id: 'job-fusion-new',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/job-fusion-src']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      // 切換至階段 2：沿用轉錄結果重跑 LLM 融合校正
      await user.click(
        within(dialog).getByRole('radio', { name: /沿用轉錄結果重跑 LLM 融合校正/ }),
      );

      const summaryBar = within(dialog).getByRole('region', { name: '原轉錄唯讀摘要' });
      expect(summaryBar).toHaveTextContent(/cohere、breeze/);
      expect(summaryBar).toHaveTextContent(/nemotron3/);
      expect(summaryBar).toHaveTextContent(/僅複製轉錄結果，不會重跑語音辨識/);
      // 不顯示錄音階段才有的引擎多選與並行數
      expect(within(dialog).queryByLabelText('並行數')).not.toBeInTheDocument();

      // 調整計時引擎、詞庫領域並明確清除 correction_llm 為「跟隨系統預設」("")
      await user.selectOptions(within(dialog).getByLabelText('計時引擎'), 'breeze');
      await user.selectOptions(within(dialog).getByLabelText('詞庫領域'), '半導體');
      await user.selectOptions(within(dialog).getByLabelText('融合校正 LLM'), '');

      const correctionToggle = within(dialog).getByRole('checkbox', { name: '校正' });
      const summaryToggle = within(dialog).getByRole('checkbox', { name: '總結' });
      expect(correctionToggle).toBeChecked();
      expect(summaryToggle).toBeChecked();
      await user.click(correctionToggle);
      await user.click(summaryToggle);
      expect(correctionToggle).not.toBeChecked();
      expect(summaryToggle).not.toBeChecked();
      expect(within(dialog).getByLabelText('融合校正 LLM')).toBeDisabled();
      expect(within(dialog).getByLabelText('會議總結 LLM')).toBeDisabled();

      await user.click(within(dialog).getByLabelText(/輸出 Word 文件/));
      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
      });
      expect(capturedBody).toMatchObject({
        stage: 'from_fusion',
        timing_engine: 'breeze',
        domain: '半導體',
        correction_llm: '',
        summary_llm: '',
        no_correction: true,
        no_summary: true,
        docx: true,
      });
      expect(await screen.findByRole('heading', { name: '融合來源任務' })).toBeInTheDocument();
    });

    it('前端即時驗證（未選引擎、計時引擎自動連動、local-only 禁選雲端 LLM）顯示繁中錯誤並阻擋送出', async () => {
      const user = userEvent.setup();
      let postCount = 0;

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'http://localhost:1234/v1',
                  model: 'qwen3-14b',
                  locality: null,
                  effective_locality: 'local',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: true,
                  idle_timeout_min: 10,
                  extra_args: [],
                },
                {
                  name: 'cloud_gpt',
                  kind: 'openai-compat',
                  base_url: 'https://api.openai.com/v1',
                  model: 'gpt-4o',
                  locality: 'cloud',
                  effective_locality: 'cloud',
                  api_key_set: true,
                  api_key_masked: 'sk-***',
                  api_key_env: null,
                  model_path: null,
                  correction_thinking: false,
                  summary_thinking: false,
                  idle_timeout_min: null,
                  extra_args: [],
                },
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-val-test', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-val-test',
              title: '驗證測試任務',
              kind: 'recording',
              has_audio: true,
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                engines: ['cohere'],
                timing_engine: 'cohere',
                diarization: 'nemotron3',
                engine_concurrency: 2,
                language: 'zh',
                engine_languages: { cohere: 'auto' },
                domain: '資安',
                correction_llm: 'profile:cloud_gpt',
                summary_llm: 'profile:lmstudio',
                no_correction: false,
                no_summary: false,
                docx: false,
                local_only: false,
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-val-test/segments', () =>
          HttpResponse.json({
            job_id: 'job-val-test',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-val-test/files/:kind', () => HttpResponse.text('內容')),
        http.post('/api/v1/jobs/job-val-test/rerun', () => {
          postCount += 1;
          return HttpResponse.json(
            { job_id: 'job-val-new', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/jobs/job-val-test']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      // 1. 取消勾選所有 ASR 引擎 → 顯示未選引擎錯誤
      const cohereCb = within(dialog).getByRole('checkbox', { name: '啟用 cohere 引擎' });
      await user.click(cohereCb);
      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));
      expect(await within(dialog).findByRole('alert')).toHaveTextContent('至少須啟用一個 ASR 引擎');
      expect(postCount).toBe(0);

      // 2. 勾回 breeze 時計時引擎自動連動，不再允許送出不在已選清單的 cohere
      await user.click(within(dialog).getByRole('checkbox', { name: '啟用 breeze 引擎' }));
      await waitFor(() => expect(within(dialog).getByLabelText('計時引擎')).toHaveValue('breeze'));
      expect(within(dialog).queryByLabelText('cohere 語言覆寫')).not.toBeInTheDocument();

      // 3. 勾選 local_only 但融合校正 LLM 仍指向雲端 cloud_gpt → 阻擋並顯示繁中錯誤
      await user.click(within(dialog).getByRole('checkbox', { name: '僅限本機' }));
      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));
      expect(await within(dialog).findByRole('alert')).toHaveTextContent(
        '僅限本機模式下不可選擇雲端融合校正 LLM 服務',
      );
      expect(postCount).toBe(0);
    });

    it('已有總結之已審閱任務於工具列顯示「重新生成總結」，送出 force=true、預覽上方顯示進度橫幅並於完成後刷新新版內容', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

      let phase: 'idle' | 'queued' | 'running' | 'done' = 'idle';
      let capturedBody: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              summary_llm: 'profile:lmstudio',
              docx: false,
              effective_docx: false,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-resum', () => {
          const base = makeJob({
            job_id: 'job-resum',
            title: '已審閱含總結會議',
            job_status: 'human_reviewed',
            available_files: ['raw_asr', 'srt', 'transcript', 'summary'],
            can_summarize: false,
            can_resummarize: phase === 'idle' || phase === 'done',
          });
          if (phase === 'queued') {
            return HttpResponse.json({
              ...base,
              summary_status: 'queued',
              summary_queue_position: 0,
              can_resummarize: false,
              resummarize_disabled_reason: '此任務已有會議總結正在排隊或產生中',
            });
          }
          if (phase === 'running') {
            return HttpResponse.json({
              ...base,
              summary_status: 'running',
              can_resummarize: false,
              resummarize_disabled_reason: '此任務已有會議總結正在排隊或產生中',
            });
          }
          return HttpResponse.json(base);
        }),
        http.get('/api/v1/jobs/job-resum/segments', () =>
          HttpResponse.json({
            job_id: 'job-resum',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-resum/files/:kind', ({ params }) => {
          if (params.kind === 'summary') {
            return HttpResponse.text(
              phase === 'done'
                ? '### 新版會議總結 v2\n\n- 反映人工定稿後決議'
                : '### 舊版會議總結 v1\n\n- 初版摘要',
            );
          }
          if (params.kind === 'srt') {
            return HttpResponse.text('1\n00:00:00,000 --> 00:00:02,000\n字幕');
          }
          return HttpResponse.text('逐字稿');
        }),
        http.post('/api/v1/jobs/job-resum/summarize', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          phase = 'queued';
          return HttpResponse.json(
            { job_id: 'job-resum', summary_status: 'queued' } satisfies Schemas['SummarizeJobAcceptedResponse'],
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/jobs/job-resum']);

      // 切換到會議總結分頁
      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結 v1');

      const regenBtn = screen.getByRole('button', { name: '重新生成總結' });
      expect(regenBtn).toBeEnabled();
      await user.click(regenBtn);

      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      expect(
        within(dialog).getByRole('radio', { name: /僅（重新）生成會議總結/ }),
      ).toBeChecked();
      expect(within(dialog).getByText(/已完成逐段人工定稿審閱/)).toBeInTheDocument();
      expect(within(dialog).getByText(/將以遞增檔名/)).toBeInTheDocument();

      await user.click(within(dialog).getByRole('button', { name: '重新生成總結' }));

      await waitFor(() => {
        expect(capturedBody).toEqual({
          summary_llm: 'profile:lmstudio',
          docx: false,
          force: true,
        });
      });

      // 留在原頁並於既有總結預覽上方顯示 SummaryProgressNotice，同時停用重新生成按鈕
      expect(await screen.findByText(/排隊中，前面還有 0 個/)).toBeInTheDocument();
      expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結 v1');
      expect(screen.getByRole('button', { name: '重新生成總結' })).toBeDisabled();

      phase = 'running';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(await screen.findByText(/正在產生會議總結/)).toBeInTheDocument();

      // 完成後自動刷新 /files/summary，呈現新版總結並保留已審閱狀態
      phase = 'done';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      await waitFor(() => {
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('新版會議總結 v2');
      });
      expect(screen.getByText('已審閱定稿')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '重新生成總結' })).toBeEnabled();
    });

    it('已有總結但重產失敗（summary_status=failed）時於既有預覽上方顯示重試橫幅', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-resum-fail', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-resum-fail',
              title: '重產總結失敗會議',
              job_status: 'llm_done',
              available_files: ['srt', 'transcript', 'summary'],
              can_summarize: false,
              can_resummarize: true,
              summary_status: 'failed',
              summary_error: '總結模型逾時',
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-resum-fail/segments', () =>
          HttpResponse.json({
            job_id: 'job-resum-fail',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-resum-fail/files/:kind', ({ params }) =>
          params.kind === 'summary' ? HttpResponse.text('### 舊版總結仍可讀') : HttpResponse.text('字幕'),
        ),
      );

      renderAppAt(['/studio/jobs/job-resum-fail']);

      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      expect(await screen.findByText('重新生成會議總結失敗')).toBeInTheDocument();
      expect(screen.getByText('總結模型逾時')).toBeInTheDocument();
      expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('舊版總結仍可讀');

      await user.click(screen.getByRole('button', { name: '重新設定並重試' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      expect(
        within(dialog).getByRole('radio', { name: /僅（重新）生成會議總結/ }),
      ).toBeChecked();
    });

    it('任務資訊區顯示可點擊的「來源任務」連結與重跑起點標籤並可回跳來源詳情頁', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-child-fusion', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-child-fusion',
              title: '週會記錄',
              kind: 'raw_asr',
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                timing_engine: 'cohere',
                language: 'zh',
                domain: '資安',
                parent_job_id: 'job-parent-001',
                rerun_stage: 'from_fusion',
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-child-fusion/segments', () =>
          HttpResponse.json({
            job_id: 'job-child-fusion',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-child-fusion/files/:kind', () => HttpResponse.text('內容')),
        http.get('/api/v1/jobs/job-parent-001', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-parent-001',
              title: '原始週會錄音',
              kind: 'recording',
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-parent-001/segments', () =>
          HttpResponse.json({
            job_id: 'job-parent-001',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-parent-001/files/:kind', () => HttpResponse.text('1\n00:00:00,000 --> 00:00:01,000\n原字幕')),
      );

      renderAppAt(['/studio/jobs/job-child-fusion']);

      const infoSection = await screen.findByRole('region', { name: '任務資訊' });
      const parentLink = within(infoSection).getByRole('link', { name: 'job-parent-001' });
      expect(parentLink).toHaveAttribute('href', '/studio/jobs/job-parent-001');
      expect(within(infoSection).getByText('沿用轉錄重跑融合')).toBeInTheDocument();

      await user.click(parentLink);
      expect(await screen.findByRole('heading', { name: '原始週會錄音' })).toBeInTheDocument();
    });

    it('選擇「從錄音完整重跑」送出 engines、engine_languages、diarization 等覆寫並於新任務顯示「從錄音重跑」來源標籤', async () => {
      const user = userEvent.setup();
      let capturedBody: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/jobs/job-audio-src', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-audio-src',
              title: '完整錄音會議',
              kind: 'recording',
              has_audio: true,
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                engines: ['cohere', 'breeze', 'qwen3'],
                timing_engine: 'cohere',
                diarization: 'nemotron3',
                engine_concurrency: 3,
                language: 'zh',
                domain: '資安',
                no_correction: true,
                no_summary: true,
                docx: false,
                local_only: false,
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-audio-src/segments', () =>
          HttpResponse.json({
            job_id: 'job-audio-src',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-audio-src/files/:kind', () => HttpResponse.text('內容')),
        http.post('/api/v1/jobs/job-audio-src/rerun', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            { job_id: 'job-audio-child', job_status: 'queued' } satisfies Schemas['CreateJobAcceptedResponse'],
            { status: 202 },
          );
        }),
        http.get('/api/v1/jobs/job-audio-child', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-audio-child',
              title: '完整錄音會議',
              kind: 'recording',
              job_status: 'queued',
              queue_position: 0,
              available_files: [],
              request_params: {
                engines: ['cohere', 'breeze'],
                timing_engine: 'breeze',
                parent_job_id: 'job-audio-src',
                rerun_stage: 'from_audio',
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-audio-child/segments', () =>
          HttpResponse.json({
            job_id: 'job-audio-child',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/job-audio-src']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      expect(within(dialog).getByRole('radio', { name: /從錄音完整重跑/ })).toBeChecked();

      const correctionToggle = within(dialog).getByRole('checkbox', { name: '校正' });
      const summaryToggle = within(dialog).getByRole('checkbox', { name: '總結' });
      expect(correctionToggle).not.toBeChecked();
      expect(summaryToggle).not.toBeChecked();
      expect(within(dialog).getByLabelText('融合校正 LLM')).toBeDisabled();
      expect(within(dialog).getByLabelText('會議總結 LLM')).toBeDisabled();
      await user.click(correctionToggle);
      await user.click(summaryToggle);
      expect(correctionToggle).toBeChecked();
      expect(summaryToggle).toBeChecked();
      expect(within(dialog).getByLabelText('融合校正 LLM')).toBeEnabled();
      expect(within(dialog).getByLabelText('會議總結 LLM')).toBeEnabled();

      await user.click(within(dialog).getByRole('checkbox', { name: '啟用 qwen3 引擎' }));
      await user.selectOptions(within(dialog).getByLabelText('計時引擎'), 'breeze');
      await user.selectOptions(within(dialog).getByLabelText('breeze 語言覆寫'), 'en');
      await user.selectOptions(
        within(dialog).getByLabelText('說話者辨識後端'),
        'pyannote-community-1',
      );

      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));

      await waitFor(() => {
        expect(capturedBody).not.toBeNull();
      });
      expect(capturedBody).toMatchObject({
        stage: 'from_audio',
        engines: ['cohere', 'breeze'],
        timing_engine: 'breeze',
        diarization: 'pyannote-community-1',
        engine_languages: {
          cohere: null,
          breeze: 'en',
        },
        no_correction: false,
        no_summary: false,
      });

      const infoSection = await screen.findByRole('region', { name: '任務資訊' });
      expect(within(infoSection).getByRole('link', { name: 'job-audio-src' })).toHaveAttribute(
        'href',
        '/studio/jobs/job-audio-src',
      );
      expect(within(infoSection).getByText('從錄音重跑')).toBeInTheDocument();
    });

    it('從錄音重跑支援雲端語言覆寫，並於單次僅限本機阻擋雲端 ASR', async () => {
      const user = userEvent.setup();
      let postCount = 0;
      server.use(
        http.get('/api/v1/settings/asr', () =>
          HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [makeCloudAsr()] })),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud' }))),
        http.get('/api/v1/jobs/job-audio-src', () =>
          HttpResponse.json(makeJob({
            job_id: 'job-audio-src', kind: 'recording', has_audio: true,
            available_files: ['raw_asr'],
            request_params: { engines: ['cohere'], timing_engine: 'cohere', local_only: false },
          })),
        ),
        http.get('/api/v1/jobs/job-audio-src/segments', () =>
          HttpResponse.json({ job_id: 'job-audio-src', segments: [] }),
        ),
        http.post('/api/v1/jobs/job-audio-src/rerun', () => {
          postCount += 1;
          return HttpResponse.json({ job_id: 'blocked', job_status: 'queued' });
        }),
      );
      renderAppAt(['/studio/jobs/job-audio-src']);
      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      await user.click(await within(dialog).findByRole('checkbox', { name: '啟用 asr:gemini-t1 引擎' }));
      await user.click(within(dialog).getByRole('checkbox', { name: '啟用 cohere 引擎' }));
      await user.selectOptions(within(dialog).getByLabelText('asr:gemini-t1 語言覆寫'), 'auto');
      expect(within(dialog).getByLabelText('計時引擎')).toHaveValue('asr:gemini-t1');
      await user.click(within(dialog).getByRole('checkbox', { name: '僅限本機' }));
      await user.click(within(dialog).getByRole('button', { name: '開始重新執行' }));
      expect(await within(dialog).findByRole('alert')).toHaveTextContent(/僅限本機.*asr:gemini-t1/);
      expect(postCount).toBe(0);
    });

    it('匯入的 raw_asr 任務（僅 result_summary.engines 有記錄）在沿用轉錄摘要列顯示原使用引擎而非未記錄', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-imported-raw', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-imported-raw',
              title: '匯入純文字轉錄',
              kind: 'raw_asr',
              has_audio: false,
              available_files: ['raw_asr', 'srt', 'transcript'],
              request_params: {
                timing_engine: 'cohere',
                language: 'zh',
                domain: '資安',
              },
              result_summary: {
                engines: {
                  cohere: { status: 'ok', segments_used: 3 },
                  qwen3: { status: 'ok', segments_used: 3 },
                },
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-imported-raw/segments', () =>
          HttpResponse.json({
            job_id: 'job-imported-raw',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-imported-raw/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-imported-raw']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      expect(
        within(dialog).getByRole('radio', { name: /沿用轉錄結果重跑 LLM 融合校正/ }),
      ).toBeChecked();
      const summaryBar = within(dialog).getByRole('region', { name: '原轉錄唯讀摘要' });
      expect(summaryBar).toHaveTextContent(/原使用引擎：cohere、qwen3/);
      expect(summaryBar).not.toHaveTextContent(/未記錄/);
    });

    it('system/status 延遲載入回傳非 macOS 狀態使 from_audio 停用時，未手動選擇前自動切換至第一個可用階段；手動點選後不再自動切換', async () => {
      const user = userEvent.setup();
      let resolveStatus!: (val: Schemas['SystemStatusResponse']) => void;
      let statusFetchCount = 0;

      server.use(
        http.get('/api/v1/system/status', async () => {
          statusFetchCount += 1;
          if (statusFetchCount === 1) {
            return HttpResponse.json(makeSystemStatus());
          }
          const data = await new Promise<Schemas['SystemStatusResponse']>((resolve) => {
            resolveStatus = resolve;
          });
          return HttpResponse.json(data);
        }),
        http.get('/api/v1/jobs/job-delayed-mac', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-delayed-mac',
              title: '跨平台測試會議',
              kind: 'recording',
              has_audio: true,
              available_files: ['raw_asr', 'srt', 'transcript'],
              can_summarize: true,
              can_resummarize: true,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-delayed-mac/segments', () =>
          HttpResponse.json({
            job_id: 'job-delayed-mac',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-delayed-mac/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-delayed-mac']);

      // 情境 A：開啟對話框時 statusQuery 尚未回來，先預選 from_audio；回來後自動切換到 from_fusion
      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      await waitFor(() => {
        expect(statusFetchCount).toBe(2);
      });

      const fromAudioRadio = within(dialog).getByRole('radio', { name: /從錄音完整重跑/ });
      const fromFusionRadio = within(dialog).getByRole('radio', {
        name: /沿用轉錄結果重跑 LLM 融合校正/,
      });
      expect(fromAudioRadio).toBeChecked();

      await act(async () => {
        resolveStatus(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: false,
              missing: ['mlx'],
              os_platform: 'win32',
              accelerator: 'cpu',
              local_asr_ready: false,
            },
          }),
        );
      });

      await waitFor(() => {
        expect(fromAudioRadio).toBeDisabled();
      });
      expect(fromFusionRadio).toBeChecked();

      // 關閉對話框再重開（需等 4 秒 staleTime 過期或重新 render），驗證手動點選 summary_only 後不再被自動切走
      await user.click(within(dialog).getByRole('button', { name: '取消' }));
      await waitFor(() => {
        expect(screen.queryByRole('dialog', { name: '重新執行任務' })).not.toBeInTheDocument();
      });
    });

    it('使用者在 system/status 載入期間手動切換階段後，即使後續 status 回來也不會覆蓋使用者選擇', async () => {
      const user = userEvent.setup();
      let resolveStatus!: (val: Schemas['SystemStatusResponse']) => void;
      let statusFetchCount = 0;

      server.use(
        http.get('/api/v1/system/status', async () => {
          statusFetchCount += 1;
          if (statusFetchCount === 1) {
            return HttpResponse.json(makeSystemStatus());
          }
          const data = await new Promise<Schemas['SystemStatusResponse']>((resolve) => {
            resolveStatus = resolve;
          });
          return HttpResponse.json(data);
        }),
        http.get('/api/v1/jobs/job-touched-stage', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-touched-stage',
              title: '手動選擇保護測試',
              kind: 'recording',
              has_audio: true,
              available_files: ['raw_asr', 'srt', 'transcript'],
              can_summarize: true,
              can_resummarize: true,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-touched-stage/segments', () =>
          HttpResponse.json({
            job_id: 'job-touched-stage',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-touched-stage/files/:kind', () => HttpResponse.text('內容')),
      );

      renderAppAt(['/studio/jobs/job-touched-stage']);

      await user.click(await screen.findByRole('button', { name: '重新執行…' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });

      await waitFor(() => {
        expect(statusFetchCount).toBe(2);
      });

      const summaryOnlyRadio = within(dialog).getByRole('radio', {
        name: /僅（重新）生成會議總結/,
      });
      await user.click(summaryOnlyRadio);
      expect(summaryOnlyRadio).toBeChecked();

      await act(async () => {
        resolveStatus(
          makeSystemStatus({
            platform: {
              is_macos: false,
              mac_extras_ok: false,
              missing: ['mlx'],
              os_platform: 'win32',
              accelerator: 'cpu',
              local_asr_ready: false,
            },
          }),
        );
      });

      await waitFor(() => {
        expect(within(dialog).getByRole('radio', { name: /從錄音完整重跑/ })).toBeDisabled();
      });
      expect(summaryOnlyRadio).toBeChecked();
    });

    it('已有總結點「重新生成總結」送出 force=true 後於下一次輪詢即直接完成時，顯示送出通知並立即刷新總結預覽', async () => {
      const user = userEvent.setup();
      let phase: 'idle' | 'done' = 'idle';
      let capturedBody: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              summary_llm: 'profile:lmstudio',
              docx: false,
              effective_docx: false,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-resum-fast', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-resum-fast',
              title: '極快重產總結會議',
              job_status: 'human_reviewed',
              available_files: ['raw_asr', 'srt', 'transcript', 'summary'],
              can_summarize: false,
              can_resummarize: true,
              summary_status: null,
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-resum-fast/segments', () =>
          HttpResponse.json({
            job_id: 'job-resum-fast',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-resum-fast/files/:kind', ({ params }) => {
          if (params.kind === 'summary') {
            return HttpResponse.text(
              phase === 'done'
                ? '### 新版會議總結 v2\n\n- 極快完成'
                : '### 舊版會議總結 v1\n\n- 初版摘要',
            );
          }
          return HttpResponse.text('內容');
        }),
        http.post('/api/v1/jobs/job-resum-fast/summarize', async ({ request }) => {
          capturedBody = (await request.json()) as Record<string, unknown>;
          phase = 'done';
          return HttpResponse.json(
            { job_id: 'job-resum-fast', summary_status: 'queued' } satisfies Schemas['SummarizeJobAcceptedResponse'],
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/jobs/job-resum-fast']);

      await user.click(await screen.findByRole('tab', { name: '會議總結' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('舊版會議總結 v1');

      await user.click(screen.getByRole('button', { name: '重新生成總結' }));
      const dialog = await screen.findByRole('dialog', { name: '重新執行任務' });
      await user.click(within(dialog).getByRole('button', { name: '重新生成總結' }));

      await waitFor(() => {
        expect(capturedBody).toEqual({
          summary_llm: 'profile:lmstudio',
          docx: false,
          force: true,
        });
      });

      expect(await screen.findByText('已排入重新生成會議總結')).toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('新版會議總結 v2');
      });
    });
  });

  describe('7. Ticket 64：任務詳情頁「說話者與聲紋確認」面板', () => {
    it('顯示每位說話者之乾淨片段 <audio>（或無預覽提示）、比對分數／模型／未知原因標籤，且停用說話者辨識時不顯示', async () => {
      const profiles: Schemas['VoiceprintProfileOut'][] = [
        {
          profile_id: 'prof-wang',
          display_name: '王經理',
          notes: '資安部',
          sample_count: 2,
          prototype_models: ['pyannote', 'campplus'],
          created_at: '2026-12-10T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        },
        {
          profile_id: 'prof-lin',
          display_name: '林工程師',
          notes: '',
          sample_count: 1,
          prototype_models: ['campplus'],
          created_at: '2026-12-10T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        },
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () =>
          HttpResponse.json({
            profiles,
            total: profiles.length,
          } satisfies Schemas['VoiceprintProfilesResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-1', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-1',
              title: '聲紋狀態展示會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt', 'transcript'],
              request_params: { language: 'zh' },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-1/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-1', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-1/files/:kind', () => HttpResponse.text('測試逐字稿')),
        http.get('/api/v1/jobs/job-vp-1/speakers/voiceprints', () =>
          HttpResponse.json({
            job_id: 'job-vp-1',
            diarization_enabled: true,
            has_playable_audio: false,
            speakers: [
              {
                speaker_label: 'SPEAKER_00',
                display_name: '王經理',
                status: 'auto_matched',
                matched_profile_id: 'prof-wang',
                matched_display_name: '王經理',
                score: 0.882,
                margin: 0.194,
                embedding_model: 'pyannote-community-1',
                reason: '高信心自動識別',
                candidates: [
                  {
                    profile_id: 'prof-wang',
                    display_name: '王經理',
                    score: 0.882,
                    embedding_model: 'pyannote-community-1',
                  },
                ],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
              {
                speaker_label: 'SPEAKER_01',
                display_name: null,
                status: 'unknown_japanese_unverified',
                matched_profile_id: null,
                matched_display_name: null,
                score: 0.81,
                margin: 0.12,
                embedding_model: 'campplus_zh_en_advanced',
                reason: '日文聲紋尚未通過驗證',
                candidates: [
                  {
                    profile_id: 'prof-lin',
                    display_name: '林工程師',
                    score: 0.81,
                    embedding_model: 'campplus_zh_en_advanced',
                  },
                ],
                has_preview_clip: false,
                can_enroll_voiceprint: false,
                confirmed_to_voiceprint: false,
              },
              {
                speaker_label: 'SPEAKER_02',
                display_name: null,
                status: 'unknown_ambiguous_margin',
                matched_profile_id: null,
                matched_display_name: null,
                score: 0.69,
                margin: 0.03,
                embedding_model: 'campplus_zh_en_advanced',
                reason: '候選差距過小',
                candidates: [],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
            ],
          } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
        ),
      );

      const view1 = renderAppAt(['/studio/jobs/job-vp-1']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });

      // 確認位於「產物預覽與下載」右側
      const artifactSection = screen.getByRole('region', { name: '產物預覽與下載' });
      expect(
        artifactSection.compareDocumentPosition(vpSection) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();

      // 展開全部說話者以檢視各列完整資訊與預覽
      await userEvent.setup().click(within(vpSection).getByRole('button', { name: '全部展開' }));

      // SPEAKER_00：高信心自動識別、pyannote 原生、分數與差距、audio controls
      expect(within(vpSection).getByText('SPEAKER_00')).toBeInTheDocument();
      expect(within(vpSection).getByText('高信心自動識別')).toBeInTheDocument();
      expect(within(vpSection).getByText(/pyannote 原生/)).toBeInTheDocument();
      expect(within(vpSection).getByText(/Top-1 分數：0\.882/)).toBeInTheDocument();
      expect(within(vpSection).getByText(/候選差距：0\.194/)).toBeInTheDocument();
      const audio0 = within(vpSection).getByLabelText('SPEAKER_00 乾淨語音預覽') as HTMLAudioElement;
      expect(audio0).toHaveAttribute('controls');
      expect(audio0).toHaveAttribute('src', '/api/v1/jobs/job-vp-1/speakers/SPEAKER_00/audio');

      // SPEAKER_01：日文尚未驗證保留未知、CAM++ 共用、無錄音且無預切檔提示
      expect(within(vpSection).getByText('SPEAKER_01')).toBeInTheDocument();
      expect(within(vpSection).getByText('日文尚未驗證保留未知')).toBeInTheDocument();
      expect(within(vpSection).getAllByText(/CAM\+\+ 共用/).length).toBeGreaterThanOrEqual(1);
      expect(within(vpSection).getByText('此任務無可播放原始錄音且無可用預覽片段')).toBeInTheDocument();
      expect(within(vpSection).queryByLabelText('SPEAKER_01 乾淨語音預覽')).not.toBeInTheDocument();

      // SPEAKER_02：候選分數過近
      expect(within(vpSection).getByText('SPEAKER_02')).toBeInTheDocument();
      expect(within(vpSection).getByText('候選分數過近')).toBeInTheDocument();

      view1.unmount();

      // 停用說話者辨識時不顯示「說話者與聲紋確認」
      server.use(
        http.get('/api/v1/jobs/job-vp-nodiar', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-nodiar',
              title: '無說話者辨識任務',
              job_status: 'llm_done',
              diarization_enabled: false,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-nodiar/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-nodiar', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-nodiar/files/:kind', () => HttpResponse.text('1\n00:00:00,000 --> 00:00:01,000\n測試')),
      );

      renderAppAt(['/studio/jobs/job-vp-nodiar']);
      expect(await screen.findByRole('heading', { name: '無說話者辨識任務' })).toBeInTheDocument();
      expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();
    });

    it('支援四種操作、候選一鍵帶入、入庫勾選條件與提示原因，以及語言預設與切換', async () => {
      const user = userEvent.setup();
      const profiles: Schemas['VoiceprintProfileOut'][] = [
        {
          profile_id: 'prof-wang',
          display_name: '王經理',
          notes: '',
          sample_count: 2,
          prototype_models: ['campplus'],
          created_at: '2026-12-10T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        },
        {
          profile_id: 'prof-lin',
          display_name: '林工程師',
          notes: '',
          sample_count: 1,
          prototype_models: ['campplus'],
          created_at: '2026-12-10T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        },
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () =>
          HttpResponse.json({
            profiles,
            total: profiles.length,
          } satisfies Schemas['VoiceprintProfilesResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-ops', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-ops',
              title: '多操作聲紋會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt', 'transcript'],
              request_params: { language: 'auto' },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-ops/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-ops', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-ops/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-ops/speakers/voiceprints', () =>
          HttpResponse.json({
            job_id: 'job-vp-ops',
            diarization_enabled: true,
            has_playable_audio: false,
            speakers: [
              {
                speaker_label: 'SPEAKER_00',
                display_name: null,
                status: 'unknown_low_confidence',
                matched_profile_id: null,
                matched_display_name: null,
                score: 0.58,
                margin: 0.11,
                embedding_model: 'campplus_zh_en_advanced',
                reason: '相似度低於門檻',
                candidates: [
                  {
                    profile_id: 'prof-wang',
                    display_name: '王經理',
                    score: 0.58,
                    embedding_model: 'campplus_zh_en_advanced',
                  },
                ],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
              {
                speaker_label: 'SPEAKER_01',
                display_name: '陳顧問',
                status: 'human_confirmed',
                matched_profile_id: null,
                matched_display_name: null,
                score: null,
                margin: null,
                embedding_model: null,
                reason: '人工已確認',
                candidates: [],
                has_preview_clip: false,
                can_enroll_voiceprint: false,
                confirmed_to_voiceprint: false,
              },
              {
                speaker_label: 'SPEAKER_02',
                display_name: null,
                status: 'unknown_no_profiles',
                matched_profile_id: null,
                matched_display_name: null,
                score: null,
                margin: null,
                embedding_model: null,
                reason: '尚無聲紋人物',
                candidates: [],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
            ],
          } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
        ),
      );

      renderAppAt(['/studio/jobs/job-vp-ops']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));

      // 確認未知／人工確認標籤顯示
      expect(within(vpSection).getByText('相似度低於門檻')).toBeInTheDocument();
      expect(within(vpSection).getByText('已人工確認')).toBeInTheDocument();
      expect(within(vpSection).getByText('尚無聲紋人物')).toBeInTheDocument();

      // SPEAKER_00：初始為保留未知，因此「加入／更新聲紋」勾選停用且提示未綁定／新建人物
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const select0 = within(row0).getByLabelText('SPEAKER_00 目標人物') as HTMLSelectElement;
      const enrollCb0 = within(row0).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/) as HTMLInputElement;
      const lang0 = within(row0).getByLabelText('SPEAKER_00 聲紋語音語言') as HTMLSelectElement;

      expect(select0.value).toBe('__unknown__');
      expect(enrollCb0).toBeDisabled();
      expect(within(row0).getByText(/請先綁定既有聲紋人物或輸入新人物名稱/)).toBeInTheDocument();
      // 任務 language='auto' 時預設帶入 'zh'
      expect(lang0.value).toBe('zh');

      // 點擊高分候選一鍵帶入「王經理」→ 自動切為綁定 prof-wang，勾選框啟用，可切換語言為 en
      await user.click(within(row0).getByRole('button', { name: /王經理.*0\.580/ }));
      expect(select0.value).toBe('prof-wang');
      expect(enrollCb0).toBeEnabled();
      await user.click(enrollCb0);
      expect(enrollCb0.checked).toBe(true);
      await user.selectOptions(lang0, 'en');
      expect(lang0.value).toBe('en');

      // 若改為單次顯示名稱，勾選框自動停用並取消勾選
      await user.selectOptions(select0, '__single__');
      const singleInput0 = within(row0).getByLabelText('SPEAKER_00 單次顯示名稱') as HTMLInputElement;
      await user.type(singleInput0, '臨時來賓');
      expect(enrollCb0).toBeDisabled();
      expect(enrollCb0.checked).toBe(false);

      // SPEAKER_01：無可用錄音與預覽片段 (has_preview_clip=false, can_enroll_voiceprint=false)，即使綁定既有 profile 仍停用勾選並提示原因
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const select1 = within(row1).getByLabelText('SPEAKER_01 目標人物') as HTMLSelectElement;
      const enrollCb1 = within(row1).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/) as HTMLInputElement;
      expect(select1.value).toBe('__single__');
      expect((within(row1).getByLabelText('SPEAKER_01 單次顯示名稱') as HTMLInputElement).value).toBe('陳顧問');
      await user.selectOptions(select1, 'prof-lin');
      expect(enrollCb1).toBeDisabled();
      expect(within(row1).getByText(/此任務無可播放錄音或預覽片段，無法加入聲紋庫/)).toBeInTheDocument();

      // SPEAKER_02：選「＋ 新增人物（就地建立）」但尚未填寫名稱時仍停用勾選；填入名稱後才啟用
      const row2 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02');
      const select2 = within(row2).getByLabelText('SPEAKER_02 目標人物') as HTMLSelectElement;
      const enrollCb2 = within(row2).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/) as HTMLInputElement;
      await user.selectOptions(select2, '__new__');
      const newInput2 = within(row2).getByLabelText('SPEAKER_02 新人物名稱') as HTMLInputElement;
      expect(enrollCb2).toBeDisabled();
      await user.type(newInput2, '張處長');
      expect(enrollCb2).toBeEnabled();
    });

    it('點擊「套用顯示名稱並更新」先驗證欄位，送出 POST /speakers/confirm 顯示執行摘要並立即刷新逐字稿／SRT 預覽與名冊', async () => {
      const user = userEvent.setup();
      let confirmed = false;
      let capturedConfirmBody: Schemas['ConfirmJobSpeakersRequest'] | null = null;
      let profilesFetchCount = 0;

      const baseProfiles: Schemas['VoiceprintProfileOut'][] = [
        {
          profile_id: 'prof-wang',
          display_name: '王經理',
          notes: '',
          sample_count: 1,
          prototype_models: ['campplus'],
          created_at: '2026-12-10T00:00:00Z',
          updated_at: '2026-12-12T00:00:00Z',
        },
      ];
      const newProfile: Schemas['VoiceprintProfileOut'] = {
        profile_id: 'prof-chen',
        display_name: '陳副總',
        notes: '',
        sample_count: 1,
        prototype_models: ['campplus'],
        created_at: '2026-12-14T00:00:00Z',
        updated_at: '2026-12-14T00:00:00Z',
      };

      const buildVoiceprints = (): Schemas['JobSpeakerVoiceprintOut'][] => [
        {
          speaker_label: 'SPEAKER_00',
          display_name: confirmed ? '王經理' : null,
          status: confirmed ? 'human_confirmed' : 'unknown_low_confidence',
          matched_profile_id: confirmed ? 'prof-wang' : null,
          matched_display_name: confirmed ? '王經理' : null,
          score: 0.61,
          margin: 0.09,
          embedding_model: 'campplus_zh_en_advanced',
          reason: confirmed ? '人工已確認' : '相似度低於門檻',
          candidates: [
            {
              profile_id: 'prof-wang',
              display_name: '王經理',
              score: 0.61,
              embedding_model: 'campplus_zh_en_advanced',
            },
          ],
          has_preview_clip: true,
          can_enroll_voiceprint: true,
          confirmed_to_voiceprint: confirmed,
        },
        {
          speaker_label: 'SPEAKER_01',
          display_name: confirmed ? '陳副總' : null,
          status: confirmed ? 'human_confirmed' : 'unknown_no_profiles',
          matched_profile_id: confirmed ? 'prof-chen' : null,
          matched_display_name: confirmed ? '陳副總' : null,
          score: null,
          margin: null,
          embedding_model: null,
          reason: confirmed ? '人工已確認' : '尚無聲紋人物',
          candidates: [],
          has_preview_clip: true,
          can_enroll_voiceprint: true,
          confirmed_to_voiceprint: confirmed,
        },
        {
          speaker_label: 'SPEAKER_02',
          display_name: confirmed ? '臨時來賓' : '舊名稱',
          status: confirmed ? 'human_confirmed' : 'unprocessed',
          matched_profile_id: null,
          matched_display_name: null,
          score: null,
          margin: null,
          embedding_model: null,
          reason: confirmed ? '人工已確認' : '尚未執行聲紋比對',
          candidates: [],
          has_preview_clip: true,
          can_enroll_voiceprint: true,
          confirmed_to_voiceprint: false,
        },
        {
          speaker_label: 'SPEAKER_03',
          display_name: confirmed ? null : '誤標名稱',
          status: confirmed ? 'human_confirmed' : 'unprocessed',
          matched_profile_id: null,
          matched_display_name: null,
          score: null,
          margin: null,
          embedding_model: null,
          reason: confirmed ? '人工已確認' : '尚未執行聲紋比對',
          candidates: [],
          has_preview_clip: false,
          can_enroll_voiceprint: false,
          confirmed_to_voiceprint: false,
        },
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () => {
          profilesFetchCount += 1;
          const list = confirmed ? [...baseProfiles, newProfile] : baseProfiles;
          return HttpResponse.json({
            profiles: list,
            total: list.length,
          } satisfies Schemas['VoiceprintProfilesResponse']);
        }),
        http.get('/api/v1/jobs/job-vp-confirm', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-confirm',
              title: '聲紋確認重匯出會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt', 'transcript', 'transcript_docx'],
              request_params: {
                language: 'ja',
                speakers: confirmed
                  ? 'SPEAKER_00=王經理,SPEAKER_01=陳副總,SPEAKER_02=臨時來賓'
                  : 'SPEAKER_02=舊名稱,SPEAKER_03=誤標名稱',
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-confirm/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-confirm', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-confirm/files/:kind', ({ params }) => {
          if (params.kind === 'srt') {
            return HttpResponse.text(
              confirmed
                ? '1\n00:00:01,000 --> 00:00:05,000\n[王經理] 開始討論。\n\n2\n00:00:06,000 --> 00:00:10,000\n[陳副總] 同意。'
                : '1\n00:00:01,000 --> 00:00:05,000\n[SPEAKER_00] 開始討論。\n\n2\n00:00:06,000 --> 00:00:10,000\n[SPEAKER_01] 同意。',
            );
          }
          return HttpResponse.text(
            confirmed
              ? '**[00:00:01,000 - 00:00:05,000] [王經理]**\n開始討論。'
              : '**[00:00:01,000 - 00:00:05,000] [SPEAKER_00]**\n開始討論。',
          );
        }),
        http.get('/api/v1/jobs/job-vp-confirm/speakers/voiceprints', () =>
          HttpResponse.json({
            job_id: 'job-vp-confirm',
            diarization_enabled: true,
            has_playable_audio: false,
            speakers: buildVoiceprints(),
          } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
        ),
        http.post('/api/v1/jobs/job-vp-confirm/speakers/confirm', async ({ request }) => {
          capturedConfirmBody = (await request.json()) as Schemas['ConfirmJobSpeakersRequest'];
          confirmed = true;
          return HttpResponse.json({
            job_id: 'job-vp-confirm',
            speakers: {
              SPEAKER_00: '王經理',
              SPEAKER_01: '陳副總',
              SPEAKER_02: '臨時來賓',
            },
            re_exported_kinds: ['transcript', 'srt', 'transcript_docx'],
            enrolled_sample_ids: ['smp-1', 'smp-2'],
            created_profiles: [newProfile],
            voiceprints: buildVoiceprints(),
            warnings: [],
          } satisfies Schemas['ConfirmJobSpeakersResponse']);
        }),
      );

      const { queryClient } = renderAppAt(['/studio/jobs/job-vp-confirm']);
      const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('[SPEAKER_00] 開始討論。');

      // 語言應預設帶入任務 language='ja'
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const row2 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02');
      const row3 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_03');
      expect((within(row0).getByLabelText('SPEAKER_00 聲紋語音語言') as HTMLSelectElement).value).toBe('ja');

      // SPEAKER_01 選就地新建但先不填名稱直接點送出 → 顯示驗證錯誤並阻擋送出
      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 目標人物'), '__new__');
      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));
      expect(await within(vpSection).findByRole('alert')).toHaveTextContent(/SPEAKER_01/);
      expect(capturedConfirmBody).toBeNull();

      // 填妥各說話者：
      // SPEAKER_00：綁定 prof-wang ＋ 勾選加入聲紋（保留預設 ja）
      await user.selectOptions(within(row0).getByLabelText('SPEAKER_00 目標人物'), 'prof-wang');
      await user.click(within(row0).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/));

      // SPEAKER_01：就地新建「陳副總」＋ 勾選加入聲紋（切換語言為 zh）
      await user.type(within(row1).getByLabelText('SPEAKER_01 新人物名稱'), '陳副總');
      await user.click(within(row1).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/));
      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 聲紋語音語言'), 'zh');

      // SPEAKER_02：修改單次顯示名稱為「臨時來賓」
      const singleInput2 = within(row2).getByLabelText('SPEAKER_02 單次顯示名稱');
      await user.clear(singleInput2);
      await user.type(singleInput2, '臨時來賓');

      // SPEAKER_03：改回保留未知
      await user.selectOptions(within(row3).getByLabelText('SPEAKER_03 目標人物'), '__unknown__');

      const profilesCountBefore = profilesFetchCount;
      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));

      await waitFor(() => {
        expect(capturedConfirmBody).not.toBeNull();
      });

      expect(capturedConfirmBody!.speakers).toEqual([
        {
          speaker_label: 'SPEAKER_00',
          display_name: '王經理',
          profile_id: 'prof-wang',
          new_profile_name: null,
          new_profile_notes: '',
          add_to_voiceprint: true,
          language: 'ja',
        },
        {
          speaker_label: 'SPEAKER_01',
          display_name: null,
          profile_id: null,
          new_profile_name: '陳副總',
          new_profile_notes: '',
          add_to_voiceprint: true,
          language: 'zh',
        },
        {
          speaker_label: 'SPEAKER_02',
          display_name: '臨時來賓',
          profile_id: null,
          new_profile_name: null,
          new_profile_notes: '',
          add_to_voiceprint: false,
          language: null,
        },
        {
          speaker_label: 'SPEAKER_03',
          display_name: '',
          profile_id: null,
          new_profile_name: null,
          new_profile_notes: '',
          add_to_voiceprint: false,
          language: null,
        },
      ]);

      // 執行摘要顯示已更新顯示名稱、重匯出產物清單與入庫筆數
      const summaryStatus = await within(vpSection).findByRole('status');
      expect(summaryStatus).toHaveTextContent(/已套用顯示名稱並更新/);
      expect(summaryStatus).toHaveTextContent(/transcript/);
      expect(summaryStatus).toHaveTextContent(/srt/);
      expect(summaryStatus).toHaveTextContent(/已入庫／更新聲紋 2 筆/);
      expect(summaryStatus).toHaveTextContent(/陳副總/);

      // 右側／下方 SRT 與逐字稿預覽立刻刷新顯示最新名稱
      await waitFor(() => {
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('[王經理] 開始討論。');
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('[陳副總] 同意。');
      });

      await user.click(screen.getByRole('tab', { name: '逐字稿 (.md)' }));
      await waitFor(() => {
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('王經理');
      });

      // 驗證 ['voiceprints'] 與 ['job-segments', jobId] 失效刷新
      await waitFor(() => {
        expect(profilesFetchCount).toBeGreaterThan(profilesCountBefore);
      });
      expect(invalidateSpy).toHaveBeenCalledWith(
        expect.objectContaining({ queryKey: ['job-segments', 'job-vp-confirm'] }),
      );
    });

    it('POST /speakers/confirm 回傳 400 時在面板內顯示錯誤訊息而不崩潰', async () => {
      const user = userEvent.setup();
      server.use(
        http.get('/api/v1/jobs/job-vp-err', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-err',
              title: '聲紋錯誤測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-err/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-err', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-err/files/:kind', () => HttpResponse.text('1\n00:00:00,000 --> 00:00:01,000\n測試')),
        http.get('/api/v1/jobs/job-vp-err/speakers/voiceprints', () =>
          HttpResponse.json({
            job_id: 'job-vp-err',
            diarization_enabled: true,
            has_playable_audio: false,
            speakers: [
              {
                speaker_label: 'SPEAKER_00',
                display_name: null,
                status: 'unknown_no_profiles',
                reason: '尚無聲紋人物',
                candidates: [],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
            ],
          } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
        ),
        http.post('/api/v1/jobs/job-vp-err/speakers/confirm', () =>
          HttpResponse.json({ detail: '說話者 SPEAKER_00 語音過短，無法寫入聲紋' }, { status: 400 }),
        ),
      );

      renderAppAt(['/studio/jobs/job-vp-err']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      await user.selectOptions(within(row0).getByLabelText('SPEAKER_00 目標人物'), '__new__');
      await user.type(within(row0).getByLabelText('SPEAKER_00 新人物名稱'), '新人物');
      await user.click(within(row0).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/));
      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));

      expect(await within(vpSection).findByRole('alert')).toHaveTextContent(
        '說話者 SPEAKER_00 語音過短，無法寫入聲紋',
      );
    });

    it('已設定 SERVICE_API_KEY 時以 AuthorizedAudio 帶 Bearer 標頭試聽任務說話者片段', async () => {
      window.localStorage.setItem(API_KEY_STORAGE_KEY, 'job-vp-secret-key');

      const origCreateObjectURL = URL.createObjectURL;
      const origRevokeObjectURL = URL.revokeObjectURL;
      URL.createObjectURL = vi.fn(() => 'blob:mock-job-speaker-audio');
      URL.revokeObjectURL = vi.fn();

      let capturedAuthHeader: string | null = null;
      server.use(
        http.get('/api/v1/jobs/job-vp-auth', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-auth',
              title: '金鑰試聽驗證會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-auth/segments', () =>
          HttpResponse.json({ job_id: 'job-vp-auth', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-auth/files/:kind', () =>
          HttpResponse.text('1\n00:00:00,000 --> 00:00:01,000\n測試'),
        ),
        http.get('/api/v1/jobs/job-vp-auth/speakers/voiceprints', () =>
          HttpResponse.json({
            job_id: 'job-vp-auth',
            diarization_enabled: true,
            has_playable_audio: false,
            speakers: [
              {
                speaker_label: 'SPEAKER_00',
                display_name: null,
                status: 'unknown_no_profiles',
                reason: '尚無聲紋人物',
                candidates: [],
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                confirmed_to_voiceprint: false,
              },
            ],
          } satisfies Schemas['JobSpeakersVoiceprintsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-auth/speakers/SPEAKER_00/audio', ({ request }) => {
          capturedAuthHeader = request.headers.get('authorization');
          return new HttpResponse(new Uint8Array([82, 73, 70, 70]), {
            status: 200,
            headers: { 'content-type': 'audio/wav' },
          });
        }),
      );

      let view: ReturnType<typeof renderAppAt> | null = null;
      try {
        view = renderAppAt(['/studio/jobs/job-vp-auth']);
        const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
        const audioEl = (await within(vpSection).findByLabelText(
          'SPEAKER_00 乾淨語音預覽',
        )) as HTMLAudioElement;
        expect(audioEl).toHaveAttribute('src', 'blob:mock-job-speaker-audio');
        expect(capturedAuthHeader).toBe('Bearer job-vp-secret-key');
      } finally {
        view?.unmount();
        window.localStorage.removeItem(API_KEY_STORAGE_KEY);
        URL.createObjectURL = origCreateObjectURL;
        URL.revokeObjectURL = origRevokeObjectURL;
      }
    });
  });

  describe('8. Ticket 68：說話者代表段落試聽列與按需聲紋入庫', () => {
    it('舊任務無預切檔時預設顯示代表段落試聽列與文字摘要，支援進度條跳轉、段尾自動暫停與「下一段 (1/N)」循環切換', async () => {
      const user = userEvent.setup();
      const playSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'play')
        .mockImplementation(() => Promise.resolve());
      const pauseSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'pause')
        .mockImplementation(() => {});

      server.use(
        http.get('/api/v1/jobs/job-vp-seg', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-seg',
              title: '舊任務代表段落試聽',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt', 'transcript'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-seg/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-seg',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-seg/files/:kind', () => HttpResponse.text('測試逐字稿')),
        http.get('/api/v1/jobs/job-vp-seg/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-seg',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: null,
                  status: 'unprocessed',
                  reason: '尚未執行聲紋比對',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 10,
                      start: 1.0,
                      end: 5.0,
                      text: '各位同仁大家好，今天討論零信任架構演練。',
                    }),
                    makeSpeakerPreviewSegment({
                      segment_id: 24,
                      start: 42.0,
                      end: 50.0,
                      text: '請網管組協助確認防火牆日誌保留天數。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: null,
                  status: 'unprocessed',
                  reason: '尚未執行聲紋比對',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 15,
                      start: 12.0,
                      end: 18.0,
                      text: '',
                    }),
                  ],
                }),
              ],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/job-vp-seg']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');

      // 全面板僅一個受控 <audio> 且未設 API 金鑰時直接指向 /audio
      const audios = vpSection.querySelectorAll('audio');
      expect(audios).toHaveLength(1);
      const audioEl = audios[0] as HTMLAudioElement;
      expect(audioEl).toHaveAttribute('src', '/api/v1/jobs/job-vp-seg/audio');

      // SPEAKER_00 顯示代表段落摘要（附完整 title）、相對時間 00:00 / 00:04 與「下一段 (1/2)」
      const summary0 = within(row0).getByText('各位同仁大家好，今天討論零信任架構演練。');
      expect(summary0).toHaveAttribute('title', '各位同仁大家好，今天討論零信任架構演練。');
      expect(within(row0).getByText('00:00 / 00:04')).toBeInTheDocument();
      const nextBtn0 = within(row0).getByRole('button', { name: /下一段 \(1\/2\)/ });

      // SPEAKER_01 文字為空時顯示起訖區間預設標示，僅一段不顯示下一段按鈕
      expect(within(row1).getByText('00:12–00:18')).toBeInTheDocument();
      expect(within(row1).queryByRole('button', { name: /下一段/ })).not.toBeInTheDocument();

      // 未播放時點「下一段 (1/2)」僅切換備播段落不強播
      await user.click(nextBtn0);
      expect(within(row0).getByText('請網管組協助確認防火牆日誌保留天數。')).toBeInTheDocument();
      expect(within(row0).getByRole('button', { name: /下一段 \(2\/2\)/ })).toBeInTheDocument();
      expect(playSpy).not.toHaveBeenCalled();

      // 再點一次循環回 (1/2)
      await user.click(within(row0).getByRole('button', { name: /下一段 \(2\/2\)/ }));
      expect(within(row0).getByText('各位同仁大家好，今天討論零信任架構演練。')).toBeInTheDocument();

      // 點擊播放 SPEAKER_00 代表段落 -> 從 clipStart = 0.85 開始播放
      await user.click(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' }));
      expect(playSpy).toHaveBeenCalledTimes(1);
      expect(audioEl.currentTime).toBeCloseTo(0.85, 2);
      expect(within(row0).getByRole('button', { name: '暫停 SPEAKER_00 代表段落' })).toBeInTheDocument();

      // 點擊進度條 50% 位置 -> 0.85 + 4.3 * 0.5 = 3.00
      const slider0 = within(row0).getByRole('slider', { name: /SPEAKER_00 代表段落.*進度/ });
      vi.spyOn(slider0, 'getBoundingClientRect').mockReturnValue({
        left: 0,
        top: 0,
        right: 200,
        bottom: 12,
        width: 200,
        height: 12,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      });
      fireEvent.click(slider0, { clientX: 100 });
      expect(audioEl.currentTime).toBeCloseTo(3.0, 2);

      // 播到段尾 clipEnd = 5.15 -> 自動暫停停駐段尾
      pauseSpy.mockClear();
      audioEl.currentTime = 5.15;
      fireEvent(audioEl, new Event('timeupdate'));
      expect(pauseSpy).toHaveBeenCalledTimes(1);
      expect(audioEl.currentTime).toBeCloseTo(5.15, 2);
      expect(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' })).toBeInTheDocument();

      // 在段尾再按播放 -> 自動重頭從 0.85 播放
      await user.click(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' }));
      expect(audioEl.currentTime).toBeCloseTo(0.85, 2);
      expect(playSpy).toHaveBeenCalledTimes(2);

      // 正在播放時點擊「下一段 (1/2)」-> 切換並自動從第 2 段 clipStart (41.85) 續播
      await user.click(within(row0).getByRole('button', { name: /下一段 \(1\/2\)/ }));
      expect(within(row0).getByText('請網管組協助確認防火牆日誌保留天數。')).toBeInTheDocument();
      expect(audioEl.currentTime).toBeCloseTo(41.85, 2);
      expect(playSpy).toHaveBeenCalledTimes(3);
    });

    it('面板內跨說話者互斥播放（點播 B 自動停播 A）、支援切換「聽乾淨入庫片段」與卸載停播', async () => {
      const user = userEvent.setup();
      const playSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'play')
        .mockImplementation(() => Promise.resolve());
      const pauseSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'pause')
        .mockImplementation(() => {});

      server.use(
        http.get('/api/v1/jobs/job-vp-mutex', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-mutex',
              title: '互斥與乾淨片段切換會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-mutex/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-mutex',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-mutex/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-mutex/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-mutex',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  has_preview_clip: true,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 1,
                      start: 4.0,
                      end: 9.0,
                      text: '第一位說話者代表發言。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 2,
                      start: 20.0,
                      end: 26.0,
                      text: '第二位說話者代表發言。',
                    }),
                  ],
                }),
              ],
            }),
          ),
        ),
      );

      const view = renderAppAt(['/studio/jobs/job-vp-mutex']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const panelAudio = vpSection.querySelector('audio') as HTMLAudioElement;

      // SPEAKER_00 有預切乾淨檔故顯示「聽乾淨入庫片段」，SPEAKER_01 無故不顯示
      expect(within(row0).getByRole('button', { name: '聽乾淨入庫片段' })).toBeInTheDocument();
      expect(within(row1).queryByRole('button', { name: '聽乾淨入庫片段' })).not.toBeInTheDocument();

      // 播放 SPEAKER_00
      await user.click(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' }));
      expect(within(row0).getByRole('button', { name: '暫停 SPEAKER_00 代表段落' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(panelAudio.currentTime).toBeCloseTo(3.85, 2);

      // 改點播放 SPEAKER_01 -> SPEAKER_00 自動回到未播放態，SPEAKER_01 從 19.85 開播
      await user.click(within(row1).getByRole('button', { name: '播放 SPEAKER_01 代表段落' }));
      expect(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      expect(within(row1).getByRole('button', { name: '暫停 SPEAKER_01 代表段落' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(panelAudio.currentTime).toBeCloseTo(19.85, 2);
      expect(playSpy).toHaveBeenCalledTimes(2);

      // 點擊 SPEAKER_00 的「聽乾淨入庫片段」-> 先 pause() 面板音訊，切換為乾淨 WAV 試聽並顯示「切回代表段落」
      pauseSpy.mockClear();
      await user.click(within(row0).getByRole('button', { name: '聽乾淨入庫片段' }));
      expect(pauseSpy).toHaveBeenCalled();
      const cleanAudio0 = within(row0).getByLabelText('SPEAKER_00 乾淨語音預覽') as HTMLAudioElement;
      expect(cleanAudio0).toHaveAttribute(
        'src',
        '/api/v1/jobs/job-vp-mutex/speakers/SPEAKER_00/audio',
      );
      expect(within(row0).getByRole('button', { name: '切回代表段落' })).toBeInTheDocument();

      // 切回代表段落後恢復代表段落列
      await user.click(within(row0).getByRole('button', { name: '切回代表段落' }));
      expect(within(row0).getByText('第一位說話者代表發言。')).toBeInTheDocument();

      // 播放中卸載元件會自動呼叫 pause() 清理
      await user.click(within(row0).getByRole('button', { name: '播放 SPEAKER_00 代表段落' }));
      pauseSpy.mockClear();
      view.unmount();
      expect(pauseSpy).toHaveBeenCalled();
    });

    it('啟用 SERVICE_API_KEY 時代表段落換發短效票券（不暴露主金鑰）、錯誤自動重試與手動重試，切換乾淨片段仍帶 Bearer', async () => {
      const user = userEvent.setup();
      window.localStorage.setItem(API_KEY_STORAGE_KEY, 'master-secret-vp-key');

      const origCreateObjectURL = URL.createObjectURL;
      const origRevokeObjectURL = URL.revokeObjectURL;
      URL.createObjectURL = vi.fn(() => 'blob:mock-clean-clip-url');
      URL.revokeObjectURL = vi.fn();

      let tokenCount = 0;
      let tokenAuthHeader: string | null = null;
      let cleanClipAuthHeader: string | null = null;

      server.use(
        http.get('/api/v1/jobs/job-vp-token', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-token',
              title: '票券驗證聲紋會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-token/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-token',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-token/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-token/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-token',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  has_preview_clip: true,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 1,
                      start: 2.0,
                      end: 7.0,
                      text: '啟用 API 金鑰保護時之代表段落測試。',
                    }),
                  ],
                }),
              ],
            }),
          ),
        ),
        http.post('/api/v1/jobs/job-vp-token/audio-token', ({ request }) => {
          tokenCount += 1;
          tokenAuthHeader = request.headers.get('authorization');
          return HttpResponse.json({
            token: `vp-short-token-${tokenCount}`,
            expires_in_sec: 600,
          });
        }),
        http.get('/api/v1/jobs/job-vp-token/speakers/SPEAKER_00/audio', ({ request }) => {
          cleanClipAuthHeader = request.headers.get('authorization');
          return new HttpResponse(new Uint8Array([82, 73, 70, 70]), {
            status: 200,
            headers: { 'content-type': 'audio/wav' },
          });
        }),
      );

      let view: ReturnType<typeof renderAppAt> | null = null;
      try {
        view = renderAppAt(['/studio/jobs/job-vp-token']);
        const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
        const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
        const panelAudio = vpSection.querySelector('audio') as HTMLAudioElement;

        await waitFor(() => {
          expect(panelAudio.getAttribute('src')).toBe(
            '/api/v1/jobs/job-vp-token/audio?token=vp-short-token-1',
          );
        });
        expect(tokenAuthHeader).toBe('Bearer master-secret-vp-key');
        expect(panelAudio.getAttribute('src')).not.toContain('master-secret-vp-key');

        // 第一次 audio error -> 自動重新換票一次
        fireEvent(panelAudio, new Event('error'));
        await waitFor(() => {
          expect(tokenCount).toBe(2);
          expect(panelAudio.getAttribute('src')).toBe(
            '/api/v1/jobs/job-vp-token/audio?token=vp-short-token-2',
          );
        });
        expect(within(row0).queryByRole('alert')).not.toBeInTheDocument();

        // 第二次 audio error -> 顯示錯誤與「重試」按鈕
        fireEvent(panelAudio, new Event('error'));
        const alertBox = await within(row0).findByRole('alert');
        expect(alertBox).toHaveTextContent(/音訊載入失敗/);

        // 點擊「重試」-> 再次換發 vp-short-token-3
        await user.click(within(alertBox).getByRole('button', { name: '重試' }));
        await waitFor(() => {
          expect(tokenCount).toBe(3);
          expect(panelAudio.getAttribute('src')).toBe(
            '/api/v1/jobs/job-vp-token/audio?token=vp-short-token-3',
          );
        });
        expect(within(row0).queryByRole('alert')).not.toBeInTheDocument();

        // 切換「聽乾淨入庫片段」-> 以 Bearer 標頭抓取預切 WAV
        await user.click(within(row0).getByRole('button', { name: '聽乾淨入庫片段' }));
        const cleanAudio = (await within(row0).findByLabelText(
          'SPEAKER_00 乾淨語音預覽',
        )) as HTMLAudioElement;
        expect(cleanAudio).toHaveAttribute('src', 'blob:mock-clean-clip-url');
        expect(cleanClipAuthHeader).toBe('Bearer master-secret-vp-key');
      } finally {
        view?.unmount();
        window.localStorage.removeItem(API_KEY_STORAGE_KEY);
        URL.createObjectURL = origCreateObjectURL;
        URL.revokeObjectURL = origRevokeObjectURL;
      }
    });

    it('舊任務／from_fusion 子任務無預切檔但 can_enroll_voiceprint=true 時可勾選入庫並逐條呈現 warnings，無錄音亦無預切檔時維持停用', async () => {
      const user = userEvent.setup();
      let capturedConfirmBody: Schemas['ConfirmJobSpeakersRequest'] | null = null;
      const profiles: Schemas['VoiceprintProfileOut'][] = [
        makeVoiceprintProfile({ profile_id: 'prof-wang', display_name: '王經理' }),
        makeVoiceprintProfile({ profile_id: 'prof-lin', display_name: '林工程師' }),
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () =>
          HttpResponse.json({
            profiles,
            total: profiles.length,
          } satisfies Schemas['VoiceprintProfilesResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-fusion', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-fusion',
              title: '融合重跑子任務',
              kind: 'raw_asr',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt', 'transcript'],
              request_params: {
                language: 'zh',
                parent_job_id: 'job-parent-01',
                rerun_stage: 'from_fusion',
              },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-fusion/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-fusion',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-fusion/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-fusion/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-fusion',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  status: 'unprocessed',
                  reason: '尚未執行聲紋比對',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 1,
                      start: 1.0,
                      end: 6.0,
                      text: '各位請看弱點掃描報表。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  status: 'unprocessed',
                  reason: '尚未執行聲紋比對',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 2,
                      start: 8.0,
                      end: 9.2,
                      text: '收到。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_02',
                  status: 'unprocessed',
                  reason: '尚未執行聲紋比對',
                  has_preview_clip: false,
                  can_enroll_voiceprint: false,
                  preview_segments: [],
                }),
              ],
            }),
          ),
        ),
        http.post('/api/v1/jobs/job-vp-fusion/speakers/confirm', async ({ request }) => {
          capturedConfirmBody = (await request.json()) as Schemas['ConfirmJobSpeakersRequest'];
          return HttpResponse.json({
            job_id: 'job-vp-fusion',
            speakers: {
              SPEAKER_00: '王經理',
              SPEAKER_01: '林工程師',
            },
            re_exported_kinds: ['transcript', 'srt'],
            enrolled_sample_ids: ['smp-fusion-1'],
            created_profiles: [],
            voiceprints: [],
            warnings: [
              'SPEAKER_01 非重疊乾淨語音不足 3 秒，已略過加入聲紋庫',
              '部分背景噪音偏高，建議補充清晰樣本',
            ],
          } satisfies Schemas['ConfirmJobSpeakersResponse']);
        }),
      );

      renderAppAt(['/studio/jobs/job-vp-fusion']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));

      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const row2 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02');

      // SPEAKER_02 無預切檔且無有效段落 (can_enroll_voiceprint=false)：顯示無可用預覽片段並停用勾選
      expect(within(row2).getByText('無可用預覽片段')).toBeInTheDocument();
      await user.selectOptions(within(row2).getByLabelText('SPEAKER_02 目標人物'), 'prof-wang');
      expect(within(row2).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/)).toBeDisabled();
      expect(
        within(row2).getByText(/此任務無可播放錄音或預覽片段，無法加入聲紋庫/),
      ).toBeInTheDocument();

      // SPEAKER_00 & SPEAKER_01 雖 has_preview_clip=false 但 can_enroll_voiceprint=true -> 可勾選入庫
      await user.selectOptions(within(row0).getByLabelText('SPEAKER_00 目標人物'), 'prof-wang');
      const cb0 = within(row0).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/);
      expect(cb0).toBeEnabled();
      await user.click(cb0);

      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 目標人物'), 'prof-lin');
      const cb1 = within(row1).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/);
      expect(cb1).toBeEnabled();
      await user.click(cb1);

      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));

      await waitFor(() => {
        expect(capturedConfirmBody).not.toBeNull();
      });
      expect(capturedConfirmBody!.speakers[0].add_to_voiceprint).toBe(true);
      expect(capturedConfirmBody!.speakers[1].add_to_voiceprint).toBe(true);
      expect(capturedConfirmBody!.speakers[2].add_to_voiceprint).toBe(false);

      // 結果摘要逐條呈現 warnings
      const statusBox = await within(vpSection).findByRole('status');
      const warningItems = within(statusBox).getAllByRole('listitem');
      expect(warningItems).toHaveLength(2);
      expect(warningItems[0]).toHaveTextContent(
        'SPEAKER_01 非重疊乾淨語音不足 3 秒，已略過加入聲紋庫',
      );
      expect(warningItems[1]).toHaveTextContent('部分背景噪音偏高，建議補充清晰樣本');
    });

    it('雙向播放互斥（乾淨入庫片段 <AuthorizedAudio> 與代表段落互停）且無錄音無預切檔顯示正確柔和提示', async () => {
      const user = userEvent.setup();
      vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(() => Promise.resolve());
      vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});

      server.use(
        http.get('/api/v1/jobs/job-vp-bidir', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-bidir',
              title: '雙向互斥測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-bidir/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-bidir',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-bidir/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-bidir/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-bidir',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  has_preview_clip: true,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 1,
                      start: 2.0,
                      end: 6.0,
                      text: '第一位說話者。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  has_preview_clip: false,
                  can_enroll_voiceprint: true,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 2,
                      start: 10.0,
                      end: 15.0,
                      text: '第二位說話者。',
                    }),
                  ],
                }),
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-empty', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-vp-empty',
              title: '無錄音且無預切檔會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: false,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-vp-empty/segments', () =>
          HttpResponse.json({
            job_id: 'job-vp-empty',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-vp-empty/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-vp-empty/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-vp-empty',
              has_playable_audio: false,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  has_preview_clip: false,
                  can_enroll_voiceprint: false,
                  preview_segments: [],
                }),
              ],
            }),
          ),
        ),
      );

      const viewBidir = renderAppAt(['/studio/jobs/job-vp-bidir']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const panelAudio = vpSection.querySelector('audio') as HTMLAudioElement;
      const panelPauseSpy = vi.spyOn(panelAudio, 'pause');

      // 1) SPEAKER_00 切換至「聽乾淨入庫片段」並觸發 play -> 點擊 SPEAKER_01 代表段落播放時自動停播乾淨片段
      await user.click(within(row0).getByRole('button', { name: '聽乾淨入庫片段' }));
      const cleanAudio0 = within(row0).getByLabelText('SPEAKER_00 乾淨語音預覽') as HTMLAudioElement;
      const cleanPauseSpy = vi.spyOn(cleanAudio0, 'pause');

      fireEvent(cleanAudio0, new Event('play'));
      expect(cleanPauseSpy).not.toHaveBeenCalled();

      await user.click(within(row1).getByRole('button', { name: '播放 SPEAKER_01 代表段落' }));
      expect(cleanPauseSpy).toHaveBeenCalledTimes(1);
      expect(within(row1).getByRole('button', { name: '暫停 SPEAKER_01 代表段落' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );

      // 2) 反之代表段落播放時觸發 SPEAKER_00 <AuthorizedAudio> play 事件 -> 自動暫停代表段落 <audio>
      panelPauseSpy.mockClear();
      fireEvent(cleanAudio0, new Event('play'));
      expect(panelPauseSpy).toHaveBeenCalledTimes(1);
      expect(within(row1).getByRole('button', { name: '播放 SPEAKER_01 代表段落' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );

      viewBidir.unmount();

      // 3) 無錄音且無預切檔（!hasPlayableAudio && !hasPreviewClip && previewSegments.length === 0）
      renderAppAt(['/studio/jobs/job-vp-empty']);
      const emptyVpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      expect(
        within(emptyVpSection).getByText('此任務無可播放原始錄音且無可用預覽片段'),
      ).toBeInTheDocument();
    });
  });

  describe('9. Ticket 69：任務詳情頁左右雙欄工作區與可收合說話者聲紋確認側欄', () => {
    it('預設呈現左主區＋右雙欄工作區與 Header 進度開關；收合自動暫停音訊並保留狀態，進行中或停用辨識隱藏側欄與開關', async () => {
      const user = userEvent.setup();
      const playSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'play')
        .mockImplementation(() => Promise.resolve());
      const pauseSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'pause')
        .mockImplementation(() => {});

      server.use(
        http.get('/api/v1/jobs/job-split-1', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-split-1',
              title: '雙欄工作區會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt', 'transcript'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-split-1/segments', () =>
          HttpResponse.json({ job_id: 'job-split-1', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-split-1/files/:kind', () =>
          HttpResponse.text('1\n00:00:00,000 --> 00:00:03,000\n[SPEAKER_01] 測試內容'),
        ),
        http.get('/api/v1/jobs/job-split-1/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-split-1',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: '王經理',
                  status: 'auto_matched',
                  matched_profile_id: 'prof-wang',
                  matched_display_name: '王經理',
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 1,
                      start: 1.0,
                      end: 4.0,
                      text: '第一位已確認發言。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: null,
                  status: 'unknown_low_confidence',
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 2,
                      start: 5.0,
                      end: 9.0,
                      text: '第二位待確認發言。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_02',
                  display_name: null,
                  status: 'unknown_ambiguous_margin',
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 3,
                      start: 10.0,
                      end: 14.0,
                      text: '第三位待確認發言。',
                    }),
                  ],
                }),
              ],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-split-running', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-split-running',
              title: '進行中任務',
              job_status: 'running',
              diarization_enabled: true,
              available_files: [],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-split-running/segments', () =>
          HttpResponse.json({ job_id: 'job-split-running', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-split-nodiar', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-split-nodiar',
              title: '停用辨識任務',
              job_status: 'llm_done',
              diarization_enabled: false,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-split-nodiar/segments', () =>
          HttpResponse.json({ job_id: 'job-split-nodiar', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-split-nodiar/files/:kind', () => HttpResponse.text('測試')),
      );

      const view1 = renderAppAt(['/studio/jobs/job-split-1']);

      const artifactSection = await screen.findByRole('region', { name: '產物預覽與下載' });
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });

      // 左主區在前、右側欄在後
      expect(
        artifactSection.compareDocumentPosition(vpSection) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();

      // Header 顯示切換按鈕與進度 1/3
      const headerToggle = screen.getByRole('button', { name: '收合說話者與聲紋確認側欄' });
      expect(headerToggle).toHaveAttribute('aria-pressed', 'true');
      expect(headerToggle).toHaveTextContent('說話者與聲紋');
      expect(headerToggle).toHaveTextContent('1/3');

      // 在預設展開的 SPEAKER_01 輸入草稿並開始播放音訊
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 目標人物'), '__single__');
      await user.type(within(row1).getByLabelText('SPEAKER_01 單次顯示名稱'), '陳組長');
      await user.click(within(row1).getByRole('button', { name: '播放 SPEAKER_01 代表段落' }));
      expect(playSpy).toHaveBeenCalledTimes(1);

      // 點擊 Header 收合鈕 -> 隱藏右側欄並自動暫停音訊
      pauseSpy.mockClear();
      await user.click(headerToggle);
      expect(pauseSpy).toHaveBeenCalled();
      expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();

      const expandBtn = screen.getByRole('button', { name: '展開說話者與聲紋確認側欄' });
      expect(expandBtn).toHaveAttribute('aria-pressed', 'false');

      // 再點擊展開 -> 恢復顯示且保留先前輸入的草稿
      await user.click(expandBtn);
      const vpReopened = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      const row1After = within(vpReopened).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      expect(
        (within(row1After).getByLabelText('SPEAKER_01 單次顯示名稱') as HTMLInputElement).value,
      ).toBe('陳組長');

      // 點擊側欄頂部收合鈕也能收合側欄
      await user.click(within(vpReopened).getByRole('button', { name: '收合說話者側欄' }));
      expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();

      view1.unmount();

      // 進行中任務不顯示側欄與 Header 開關
      const viewRunning = renderAppAt(['/studio/jobs/job-split-running']);
      expect(await screen.findByRole('heading', { name: '進行中任務' })).toBeInTheDocument();
      expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /說話者與聲紋/ })).not.toBeInTheDocument();
      viewRunning.unmount();

      // 停用說話者辨識任務不顯示側欄與 Header 開關
      renderAppAt(['/studio/jobs/job-split-nodiar']);
      expect(await screen.findByRole('heading', { name: '停用辨識任務' })).toBeInTheDocument();
      expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /說話者與聲紋/ })).not.toBeInTheDocument();
    });

    it('預設僅展開首位待確認說話者（皆已確認時展開首位），支援全部／待確認篩選與全部展開／收合且跨操作保留草稿並於切換任務重置', async () => {
      const user = userEvent.setup();
      let capturedBody: Schemas['ConfirmJobSpeakersRequest'] | null = null;
      const profiles: Schemas['VoiceprintProfileOut'][] = [
        makeVoiceprintProfile({ profile_id: 'prof-wang', display_name: '王經理' }),
        makeVoiceprintProfile({ profile_id: 'prof-chen', display_name: '陳組長' }),
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () =>
          HttpResponse.json({
            profiles,
            total: profiles.length,
          } satisfies Schemas['VoiceprintProfilesResponse']),
        ),
        http.get('/api/v1/jobs/job-acc-1', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-acc-1',
              title: '摺疊篩選測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-acc-1/segments', () =>
          HttpResponse.json({ job_id: 'job-acc-1', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-acc-1/files/:kind', () => HttpResponse.text('1\n00:00:00,000 --> 00:00:02,000\n測試')),
        http.get('/api/v1/jobs/job-acc-1/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-acc-1',
              has_playable_audio: false,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: '王經理',
                  status: 'auto_matched',
                  matched_profile_id: 'prof-wang',
                  matched_display_name: '王經理',
                  score: 0.91,
                  margin: 0.22,
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: null,
                  status: 'unknown_low_confidence',
                  score: 0.59,
                  margin: 0.05,
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_02',
                  display_name: null,
                  status: 'unknown_ambiguous_margin',
                  score: 0.63,
                  margin: 0.02,
                }),
              ],
            }),
          ),
        ),
        http.post('/api/v1/jobs/job-acc-1/speakers/confirm', async ({ request }) => {
          capturedBody = (await request.json()) as Schemas['ConfirmJobSpeakersRequest'];
          return HttpResponse.json({
            job_id: 'job-acc-1',
            speakers: {
              SPEAKER_00: '王經理',
              SPEAKER_01: '陳組長',
              SPEAKER_02: '林專員',
            },
            re_exported_kinds: ['srt'],
            enrolled_sample_ids: [],
            created_profiles: [],
            voiceprints: [],
            warnings: [],
          } satisfies Schemas['ConfirmJobSpeakersResponse']);
        }),
        http.get('/api/v1/jobs/job-acc-allok', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-acc-allok',
              title: '全已確認會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              available_files: ['srt'],
              request_params: { parent_job_id: 'job-acc-1' },
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-acc-allok/segments', () =>
          HttpResponse.json({ job_id: 'job-acc-allok', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-acc-allok/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-acc-allok/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-acc-allok',
              has_playable_audio: false,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: '王經理',
                  status: 'human_confirmed',
                  matched_profile_id: 'prof-wang',
                  matched_display_name: '王經理',
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: '陳組長',
                  status: 'auto_matched',
                  matched_profile_id: 'prof-chen',
                  matched_display_name: '陳組長',
                }),
              ],
            }),
          ),
        ),
      );

      const view1 = renderAppAt(['/studio/jobs/job-acc-1']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });

      // 進度統計與預設僅展開第一位待確認（SPEAKER_01）
      expect(within(vpSection).getByText('已確認 1/3')).toBeInTheDocument();
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const row2 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02');

      expect(within(row0).getByRole('button', { name: /^SPEAKER_00/ })).toHaveAttribute('aria-expanded', 'false');
      expect(within(row1).getByRole('button', { name: /^SPEAKER_01/ })).toHaveAttribute('aria-expanded', 'true');
      expect(within(row2).getByRole('button', { name: /^SPEAKER_02/ })).toHaveAttribute('aria-expanded', 'false');

      expect(within(row0).queryByLabelText('SPEAKER_00 目標人物')).not.toBeInTheDocument();
      expect(within(row1).getByLabelText('SPEAKER_01 目標人物')).toBeInTheDocument();
      expect(within(row2).queryByLabelText('SPEAKER_02 目標人物')).not.toBeInTheDocument();

      // 編輯 SPEAKER_01，再展開 SPEAKER_02 並編輯
      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 目標人物'), 'prof-chen');
      await user.click(within(row2).getByRole('button', { name: /^SPEAKER_02/ }));
      expect(within(row2).getByRole('button', { name: /^SPEAKER_02/ })).toHaveAttribute('aria-expanded', 'true');
      await user.selectOptions(within(row2).getByLabelText('SPEAKER_02 目標人物'), '__single__');
      await user.type(within(row2).getByLabelText('SPEAKER_02 單次顯示名稱'), '林專員');

      // 切換篩選至「待確認 (2)」：隱藏 SPEAKER_00，保留 SPEAKER_01 與 SPEAKER_02 及草稿
      await user.click(within(vpSection).getByRole('button', { name: '待確認 (2)' }));
      expect(within(vpSection).queryByTestId('speaker-voiceprint-row-SPEAKER_00')).not.toBeInTheDocument();
      expect(within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01')).toBeInTheDocument();
      expect(within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02')).toBeInTheDocument();

      // 全部收合 → 再全部展開 → 草稿完整保留
      await user.click(within(vpSection).getByRole('button', { name: '全部收合' }));
      expect(within(vpSection).queryByLabelText('SPEAKER_01 目標人物')).not.toBeInTheDocument();
      expect(within(vpSection).queryByLabelText('SPEAKER_02 單次顯示名稱')).not.toBeInTheDocument();

      await user.click(within(vpSection).getByRole('button', { name: '全部 (3)' }));
      await user.click(within(vpSection).getByRole('button', { name: '全部展開' }));
      expect(
        (within(vpSection).getByLabelText('SPEAKER_01 目標人物') as HTMLSelectElement).value,
      ).toBe('prof-chen');
      expect(
        (within(vpSection).getByLabelText('SPEAKER_02 單次顯示名稱') as HTMLInputElement).value,
      ).toBe('林專員');

      // 送出時包含未更動的 SPEAKER_00 及修改後的 SPEAKER_01/02
      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));
      await waitFor(() => expect(capturedBody).not.toBeNull());
      expect(capturedBody!.speakers.map((s) => [s.speaker_label, s.display_name, s.profile_id])).toEqual([
        ['SPEAKER_00', '王經理', 'prof-wang'],
        ['SPEAKER_01', '陳組長', 'prof-chen'],
        ['SPEAKER_02', '林專員', null],
      ]);

      view1.unmount();

      // 全部皆已確認時預設展開第一位（SPEAKER_00），切換至「待確認 (0)」顯示提示且不隱藏表單
      renderAppAt(['/studio/jobs/job-acc-allok']);
      const vpAllOk = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      expect(within(vpAllOk).getByText('已確認 2/2')).toBeInTheDocument();
      expect(
        within(within(vpAllOk).getByTestId('speaker-voiceprint-row-SPEAKER_00')).getByRole('button', {
          name: /^SPEAKER_00/,
        }),
      ).toHaveAttribute('aria-expanded', 'true');
      expect(
        within(within(vpAllOk).getByTestId('speaker-voiceprint-row-SPEAKER_01')).getByRole('button', {
          name: /^SPEAKER_01/,
        }),
      ).toHaveAttribute('aria-expanded', 'false');

      await user.click(within(vpAllOk).getByRole('button', { name: '待確認 (0)' }));
      expect(within(vpAllOk).getByText('全部說話者皆已確認')).toBeInTheDocument();
      expect(within(vpAllOk).getByRole('button', { name: '套用顯示名稱並更新' })).toBeInTheDocument();

      // 透過「來源任務」連結切換回 job-acc-1 時，篩選與展開狀態應自動重置
      const infoSection = screen.getByRole('region', { name: '任務資訊' });
      await user.click(within(infoSection).getByRole('link', { name: 'job-acc-1' }));
      const vpReentered = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      expect(within(vpReentered).getByRole('button', { name: '全部 (3)' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(
        within(within(vpReentered).getByTestId('speaker-voiceprint-row-SPEAKER_01')).getByRole(
          'button',
          { name: /^SPEAKER_01/ },
        ),
      ).toHaveAttribute('aria-expanded', 'true');
    });

    it('收合列內嵌迷你播停鈕不誤觸展開、與展開列共享段落索引、全側欄互斥播停，且僅有乾淨片段時直接播停而不展開列', async () => {
      const user = userEvent.setup();
      const playedElements: HTMLMediaElement[] = [];
      const playSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'play')
        .mockImplementation(function (this: HTMLMediaElement) {
          playedElements.push(this);
          return Promise.resolve();
        });
      const pauseSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'pause')
        .mockImplementation(() => {});

      server.use(
        http.get('/api/v1/jobs/job-mini-play', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-mini-play',
              title: '迷你播放測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-mini-play/segments', () =>
          HttpResponse.json({ job_id: 'job-mini-play', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-mini-play/files/:kind', () => HttpResponse.text('測試')),
        http.get('/api/v1/jobs/job-mini-play/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-mini-play',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: '王經理',
                  status: 'auto_matched',
                  matched_profile_id: 'prof-wang',
                  matched_display_name: '王經理',
                  has_preview_clip: false,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 101,
                      start: 2.0,
                      end: 6.0,
                      text: '第一段發言。',
                    }),
                    makeSpeakerPreviewSegment({
                      segment_id: 102,
                      start: 20.0,
                      end: 25.0,
                      text: '第二段發言。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: null,
                  status: 'unknown_low_confidence',
                  has_preview_clip: false,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 201,
                      start: 10.0,
                      end: 15.0,
                      text: '待確認說話者發言。',
                    }),
                  ],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_02',
                  display_name: null,
                  status: 'unknown_ambiguous_margin',
                  has_preview_clip: true,
                  preview_segments: [],
                }),
              ],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/jobs/job-mini-play']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      const panelAudio = vpSection.querySelector('audio') as HTMLAudioElement;
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      const row2 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_02');

      // SPEAKER_00 預設收合，點迷你播放鈕直接從第一段 clipStart (1.85) 播放且不觸發展開
      expect(within(row0).getByRole('button', { name: /^SPEAKER_00/ })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      await user.click(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' }));
      expect(within(row0).getByRole('button', { name: /^SPEAKER_00/ })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      expect(within(row0).getByRole('button', { name: '暫停 SPEAKER_00' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(panelAudio.currentTime).toBeCloseTo(1.85, 2);
      expect(playSpy).toHaveBeenCalledTimes(1);

      // 改點 SPEAKER_01 迷你播放鈕 → SPEAKER_00 自動回到未播放態，SPEAKER_01 從 9.85 開播
      await user.click(within(row1).getByRole('button', { name: '快速播放 SPEAKER_01' }));
      expect(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      expect(within(row1).getByRole('button', { name: '暫停 SPEAKER_01' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      expect(panelAudio.currentTime).toBeCloseTo(9.85, 2);

      // 再點一次 SPEAKER_01 迷你暫停鈕 → 暫停播放
      pauseSpy.mockClear();
      await user.click(within(row1).getByRole('button', { name: '暫停 SPEAKER_01' }));
      expect(pauseSpy).toHaveBeenCalled();
      expect(within(row1).getByRole('button', { name: '快速播放 SPEAKER_01' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );

      // 展開 SPEAKER_00，點「下一段 (1/2)」，再收合後點迷你播放鈕應播放第 2 段 (19.85)
      await user.click(within(row0).getByRole('button', { name: /^SPEAKER_00/ }));
      await user.click(within(row0).getByRole('button', { name: /下一段 \(1\/2\)/ }));
      expect(within(row0).getByText('第二段發言。')).toBeInTheDocument();
      await user.click(within(row0).getByRole('button', { name: /^SPEAKER_00/ }));
      await user.click(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' }));
      expect(panelAudio.currentTime).toBeCloseTo(19.85, 2);

      // SPEAKER_02 無代表段落但有 has_preview_clip，點擊迷你播放鈕應保持收合並直接播停乾淨 WAV，且與代表段落雙向互斥
      expect(within(row2).getByRole('button', { name: /^SPEAKER_02/ })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      await user.click(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' }));
      expect(within(row2).getByRole('button', { name: /^SPEAKER_02/ })).toHaveAttribute(
        'aria-expanded',
        'false',
      );
      expect(within(row2).queryByLabelText('SPEAKER_02 乾淨語音預覽')).not.toBeInTheDocument();
      // 點播 SPEAKER_02 時應自動停播先前的 SPEAKER_00，並將 SPEAKER_02 切為暫停態
      expect(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      expect(within(row2).getByRole('button', { name: '暫停 SPEAKER_02' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      const cleanAudioEl = playedElements[playedElements.length - 1] as HTMLAudioElement;
      expect(cleanAudioEl).not.toBe(panelAudio);
      expect(cleanAudioEl.getAttribute('src')).toBe(
        '/api/v1/jobs/job-mini-play/speakers/SPEAKER_02/audio',
      );

      // 再點擊 SPEAKER_02 暫停鈕 -> 暫停並切回快速播放態
      pauseSpy.mockClear();
      await user.click(within(row2).getByRole('button', { name: '暫停 SPEAKER_02' }));
      expect(pauseSpy).toHaveBeenCalled();
      expect(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );

      // 再次播放 SPEAKER_02 後改點 SPEAKER_00 -> SPEAKER_02 應自動停播回到快速播放態
      await user.click(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' }));
      expect(within(row2).getByRole('button', { name: '暫停 SPEAKER_02' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );
      pauseSpy.mockClear();
      await user.click(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' }));
      expect(pauseSpy).toHaveBeenCalled();
      expect(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
      expect(within(row0).getByRole('button', { name: '暫停 SPEAKER_00' })).toHaveAttribute(
        'aria-pressed',
        'true',
      );

      // SPEAKER_02 自然播畢 (ended) 時應自動重設播放鈕狀態
      await user.click(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' }));
      const latestCleanAudio = playedElements[playedElements.length - 1] as HTMLAudioElement;
      fireEvent(latestCleanAudio, new Event('ended'));
      expect(within(row2).getByRole('button', { name: '快速播放 SPEAKER_02' })).toHaveAttribute(
        'aria-pressed',
        'false',
      );
    });

    it('資料延遲載入時 Hooks 數量順序穩定，切換「待確認」篩選隱藏播放中說話者時同步暫停音訊，且帶金鑰迷你播乾淨檔能正確釋放 ObjectURL', async () => {
      const user = userEvent.setup();
      window.localStorage.setItem(API_KEY_STORAGE_KEY, 'mini-clean-secret');

      const origCreateObjectURL = URL.createObjectURL;
      const origRevokeObjectURL = URL.revokeObjectURL;
      URL.createObjectURL = vi.fn(() => 'blob:mock-mini-clean-url');
      URL.revokeObjectURL = vi.fn();

      vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(() => Promise.resolve());
      const pauseSpy = vi
        .spyOn(HTMLMediaElement.prototype, 'pause')
        .mockImplementation(() => {});

      let releaseVoiceprints!: () => void;
      const vpGate = new Promise<void>((resolve) => {
        releaseVoiceprints = resolve;
      });
      let capturedCleanAuthHeader: string | null = null;

      server.use(
        http.get('/api/v1/jobs/job-hooks-filter', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-hooks-filter',
              title: '延遲載入與篩選停播測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-hooks-filter/segments', () =>
          HttpResponse.json({
            job_id: 'job-hooks-filter',
            segments: [],
          } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-hooks-filter/files/:kind', () => HttpResponse.text('測試')),
        http.post('/api/v1/jobs/job-hooks-filter/audio-token', () =>
          HttpResponse.json({ token: 'tok-hooks-1', expires_in_sec: 600 }),
        ),
        http.get('/api/v1/jobs/job-hooks-filter/speakers/SPEAKER_00/audio', ({ request }) => {
          capturedCleanAuthHeader = request.headers.get('authorization');
          return new HttpResponse(new Uint8Array([82, 73, 70, 70]), {
            status: 200,
            headers: { 'content-type': 'audio/wav' },
          });
        }),
        http.get('/api/v1/jobs/job-hooks-filter/speakers/voiceprints', async () => {
          await vpGate;
          return HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-hooks-filter',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: '王經理',
                  status: 'human_confirmed',
                  matched_profile_id: 'prof-wang',
                  matched_display_name: '王經理',
                  has_preview_clip: true,
                  preview_segments: [],
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: null,
                  status: 'unknown_low_confidence',
                  has_preview_clip: false,
                  preview_segments: [
                    makeSpeakerPreviewSegment({
                      segment_id: 301,
                      start: 3.0,
                      end: 7.0,
                      text: '待確認發言內容。',
                    }),
                  ],
                }),
              ],
            }),
          );
        }),
      );

      let view: ReturnType<typeof renderAppAt> | null = null;
      try {
        view = renderAppAt(['/studio/jobs/job-hooks-filter']);
        // 1) 先等待左側預覽區完成掛載（此時 voiceprints 尚未解析，panel 傳回 null）
        expect(await screen.findByRole('heading', { name: '延遲載入與篩選停播測試會議' })).toBeInTheDocument();
        expect(screen.queryByRole('region', { name: '說話者與聲紋確認' })).not.toBeInTheDocument();

        // 2) 解析 voiceprints 資料後，從 null 切換到完整渲染不觸發 React hooks 錯誤
        releaseVoiceprints();
        const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
        const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');

        // 3) 僅有乾淨檔的 SPEAKER_00 帶 Bearer token 取得 Blob URL 並開始播放，且維持收合
        await user.click(within(row0).getByRole('button', { name: '快速播放 SPEAKER_00' }));
        expect(await within(row0).findByRole('button', { name: '暫停 SPEAKER_00' })).toHaveAttribute(
          'aria-pressed',
          'true',
        );
        expect(within(row0).getByRole('button', { name: /^SPEAKER_00/ })).toHaveAttribute(
          'aria-expanded',
          'false',
        );
        expect(capturedCleanAuthHeader).toBe('Bearer mini-clean-secret');

        // 4) 切換至「待確認 (1)」隱藏正在播放的 SPEAKER_00 -> 自動暫停音訊且不殘留播放態
        pauseSpy.mockClear();
        await user.click(within(vpSection).getByRole('button', { name: '待確認 (1)' }));
        await waitFor(() => {
          expect(pauseSpy).toHaveBeenCalled();
        });
        expect(
          within(vpSection).queryByTestId('speaker-voiceprint-row-SPEAKER_00'),
        ).not.toBeInTheDocument();

        // 切回「全部 (2)」時 SPEAKER_00 應處於未播放態
        await user.click(within(vpSection).getByRole('button', { name: '全部 (2)' }));
        const row0After = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
        expect(
          within(row0After).getByRole('button', { name: '快速播放 SPEAKER_00' }),
        ).toHaveAttribute('aria-pressed', 'false');

        // 5) 卸載時釋放 ObjectURL
        view.unmount();
        view = null;
        expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mock-mini-clean-url');
      } finally {
        view?.unmount();
        window.localStorage.removeItem(API_KEY_STORAGE_KEY);
        URL.createObjectURL = origCreateObjectURL;
        URL.revokeObjectURL = origRevokeObjectURL;
      }
    });

    it('底部固定套用列即時顯示變更統計（已修改 X 位 · 將入庫 Y 位），送出後重置統計、保留展開狀態並刷新左側預覽', async () => {
      const user = userEvent.setup();
      let confirmed = false;
      const profiles: Schemas['VoiceprintProfileOut'][] = [
        makeVoiceprintProfile({ profile_id: 'prof-wang', display_name: '王經理' }),
      ];

      server.use(
        http.get('/api/v1/voiceprints/profiles', () =>
          HttpResponse.json({
            profiles,
            total: profiles.length,
          } satisfies Schemas['VoiceprintProfilesResponse']),
        ),
        http.get('/api/v1/jobs/job-footer-stats', () =>
          HttpResponse.json(
            makeJob({
              job_id: 'job-footer-stats',
              title: '底部統計測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
              available_files: ['srt', 'transcript'],
            }),
          ),
        ),
        http.get('/api/v1/jobs/job-footer-stats/segments', () =>
          HttpResponse.json({ job_id: 'job-footer-stats', segments: [] } satisfies Schemas['JobSegmentsResponse']),
        ),
        http.get('/api/v1/jobs/job-footer-stats/files/:kind', () =>
          HttpResponse.text(
            confirmed
              ? '1\n00:00:00,000 --> 00:00:03,000\n[王經理] 確認後內容。'
              : '1\n00:00:00,000 --> 00:00:03,000\n[SPEAKER_00] 確認前內容。',
          ),
        ),
        http.get('/api/v1/jobs/job-footer-stats/speakers/voiceprints', () =>
          HttpResponse.json(
            makeJobSpeakerVoiceprints({
              job_id: 'job-footer-stats',
              has_playable_audio: true,
              speakers: [
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_00',
                  display_name: confirmed ? '王經理' : null,
                  status: confirmed ? 'human_confirmed' : 'unknown_low_confidence',
                  matched_profile_id: confirmed ? 'prof-wang' : null,
                  matched_display_name: confirmed ? '王經理' : null,
                  has_preview_clip: true,
                  can_enroll_voiceprint: true,
                  confirmed_to_voiceprint: confirmed,
                }),
                makeJobSpeakerVoiceprint({
                  speaker_label: 'SPEAKER_01',
                  display_name: confirmed ? '來賓甲' : null,
                  status: confirmed ? 'human_confirmed' : 'unprocessed',
                  has_preview_clip: true,
                  can_enroll_voiceprint: true,
                }),
              ],
            }),
          ),
        ),
        http.post('/api/v1/jobs/job-footer-stats/speakers/confirm', () => {
          confirmed = true;
          return HttpResponse.json({
            job_id: 'job-footer-stats',
            speakers: { SPEAKER_00: '王經理', SPEAKER_01: '來賓甲' },
            re_exported_kinds: ['srt', 'transcript'],
            enrolled_sample_ids: ['smp-1'],
            created_profiles: [],
            voiceprints: [],
            warnings: ['SPEAKER_01 僅設單次顯示名稱未入庫'],
          } satisfies Schemas['ConfirmJobSpeakersResponse']);
        }),
      );

      renderAppAt(['/studio/jobs/job-footer-stats']);
      const vpSection = await screen.findByRole('region', { name: '說話者與聲紋確認' });
      expect(await screen.findByTestId('artifact-preview-content')).toHaveTextContent('[SPEAKER_00] 確認前內容。');

      // 初始無變更時顯示確認說明
      expect(
        within(vpSection).getByText('尚未變更設定 · 送出將依目前指派套用並更新輸出檔'),
      ).toBeInTheDocument();

      // 修改 SPEAKER_00 並勾選入庫
      const row0 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_00');
      await user.selectOptions(within(row0).getByLabelText('SPEAKER_00 目標人物'), 'prof-wang');
      await user.click(within(row0).getByLabelText(/確認後將此乾淨片段加入／更新聲紋/));

      expect(within(vpSection).getByText(/已修改 1 位/)).toBeInTheDocument();
      expect(within(vpSection).getByText(/將入庫 1 位/)).toBeInTheDocument();

      // 展開並修改 SPEAKER_01（不入庫）
      const row1 = within(vpSection).getByTestId('speaker-voiceprint-row-SPEAKER_01');
      await user.click(within(row1).getByRole('button', { name: /^SPEAKER_01/ }));
      await user.selectOptions(within(row1).getByLabelText('SPEAKER_01 目標人物'), '__single__');
      await user.type(within(row1).getByLabelText('SPEAKER_01 單次顯示名稱'), '來賓甲');

      expect(within(vpSection).getByText(/已修改 2 位/)).toBeInTheDocument();
      expect(within(vpSection).getByText(/將入庫 1 位/)).toBeInTheDocument();

      // 送出套用後恢復為無變更確認說明、顯示摘要與警告、保留展開狀態並刷新左側預覽
      await user.click(within(vpSection).getByRole('button', { name: '套用顯示名稱並更新' }));

      const statusBox = await within(vpSection).findByRole('status');
      expect(statusBox).toHaveTextContent('已套用顯示名稱並更新');
      expect(statusBox).toHaveTextContent('SPEAKER_01 僅設單次顯示名稱未入庫');
      expect(
        within(vpSection).getByText('尚未變更設定 · 送出將依目前指派套用並更新輸出檔'),
      ).toBeInTheDocument();
      expect(within(row1).getByRole('button', { name: /^SPEAKER_01/ })).toHaveAttribute(
        'aria-expanded',
        'true',
      );
      await waitFor(() => {
        expect(screen.getByTestId('artifact-preview-content')).toHaveTextContent('[王經理] 確認後內容。');
      });
    });
  });
});

it('總結評審以採用輪次顯示 94 分未通過，僅手動下載對應版本', async () => {
  const user = userEvent.setup();
  let version: string | null = null;
  server.use(
    http.get('/api/v1/jobs/review-example', () => HttpResponse.json(makeJob({
      job_id: 'review-example', job_status: 'llm_done', available_files: ['summary'],
      summary_review: { version: 'test-version', provider_spec: 'qwen4-checked', selected: 1,
        rounds: [
          {score: 94, passed: false, codes: ['RL-02'], issues: 15},
          {score: 72, passed: false, codes: [], issues: 1},
        ] },
    }))),
    http.get('/api/v1/jobs/review-example/files/summary', () => HttpResponse.text('測試總結')),
    http.get('/api/v1/jobs/review-example/files/summary_review', ({request}) => {
      version = new URL(request.url).searchParams.get('review_version');
      return HttpResponse.json({});
    }),
  );
  renderAppAt(['/studio/jobs/review-example']);
  await user.click(await screen.findByRole('tab', {name:'會議總結'}));
  const panel = within(await screen.findByRole('region', {name:'總結評審'}));
  expect(panel.getByText('未通過，需覆核')).toBeInTheDocument();
  expect(panel.getByText('94 分')).toBeInTheDocument();
  expect(panel.getByText('72 分')).toBeInTheDocument();
  expect(panel.getByText(/RL-02/)).toBeInTheDocument();
  expect(version).toBeNull();
  await user.click(panel.getByRole('button', {name:'下載評審紀錄 JSON'}));
  await waitFor(() => expect(version).toBe('test-version'));
});
