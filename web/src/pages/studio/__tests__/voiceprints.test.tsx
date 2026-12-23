import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { API_KEY_STORAGE_KEY, type Schemas } from '../../../api/client';
import {
  makeJob,
  makeJobSpeakerVoiceprint,
  makeJobSpeakerVoiceprints,
  makeSpeakerPreviewSegment,
  makeVoiceprintProfile,
  makeVoiceprintProfileDetail,
  makeVoiceprintSample,
  makeVoiceprintSettings,
} from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

describe('Ticket 63：工作台「聲紋管理」專頁 (/studio/voiceprints)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('工作台側欄顯示「聲紋管理」入口並可導向雙分頁（支援 ?tab=profiles 與 ?tab=settings）', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/glossary/terms', () =>
        HttpResponse.json({ terms: [], total: 0 }),
      ),
    );
    renderAppAt(['/studio']);

    const nav = await screen.findByRole('navigation', { name: '工作台導覽' });
    const vpLink = within(nav).getByRole('link', { name: '聲紋管理' });
    expect(vpLink).toHaveAttribute('href', '/studio/voiceprints');

    await user.click(vpLink);

    expect(await screen.findByRole('heading', { name: '聲紋管理' })).toBeInTheDocument();
    const tablist = screen.getByRole('tablist', { name: '聲紋管理分頁' });
    const profilesTab = within(tablist).getByRole('tab', { name: /人物名冊/ });
    const settingsTab = within(tablist).getByRole('tab', { name: /設定與驗證/ });

    expect(profilesTab).toHaveAttribute('aria-selected', 'true');
    expect(settingsTab).toHaveAttribute('aria-selected', 'false');

    await user.click(settingsTab);
    expect(settingsTab).toHaveAttribute('aria-selected', 'true');
    expect(profilesTab).toHaveAttribute('aria-selected', 'false');
  });

  it('支援直接以 ?tab=settings 進入設定與驗證分頁', async () => {
    renderAppAt(['/studio/voiceprints?tab=settings']);

    expect(await screen.findByRole('heading', { name: '聲紋管理' })).toBeInTheDocument();
    const tablist = screen.getByRole('tablist', { name: '聲紋管理分頁' });
    expect(within(tablist).getByRole('tab', { name: /設定與驗證/ })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('人物名冊支援列表顯示、新增／編輯即時驗證（noValidate）與永久刪除強警告確認', async () => {
    const user = userEvent.setup();
    let profiles: Schemas['VoiceprintProfileOut'][] = [
      makeVoiceprintProfile({
        profile_id: 'vp-001',
        display_name: '王經理',
        notes: '資安主管',
        sample_count: 2,
        prototype_models: ['campplus_zh_en_advanced', 'pyannote_community_1'],
        updated_at: '2026-12-12T10:30:00+08:00',
      }),
    ];
    let createCalls = 0;
    let patchPayloads: Array<{ id: string; body: Schemas['UpdateVoiceprintProfileRequest'] }> = [];
    let deletedIds: string[] = [];

    server.use(
      http.get('/api/v1/voiceprints/profiles', () =>
        HttpResponse.json({ profiles, total: profiles.length }),
      ),
      http.post('/api/v1/voiceprints/profiles', async ({ request }) => {
        createCalls += 1;
        const body = (await request.json()) as Schemas['CreateVoiceprintProfileRequest'];
        const created = makeVoiceprintProfile({
          profile_id: 'vp-002',
          display_name: body.display_name,
          notes: body.notes ?? '',
          sample_count: 0,
          prototype_models: [],
        });
        profiles = [...profiles, created];
        return HttpResponse.json(created, { status: 201 });
      }),
      http.patch('/api/v1/voiceprints/profiles/:profileId', async ({ params, request }) => {
        const id = String(params.profileId);
        const body = (await request.json()) as Schemas['UpdateVoiceprintProfileRequest'];
        patchPayloads.push({ id, body });
        profiles = profiles.map((p) =>
          p.profile_id === id
            ? {
                ...p,
                display_name: body.display_name ?? p.display_name,
                notes: body.notes ?? p.notes,
              }
            : p,
        );
        return HttpResponse.json(profiles.find((p) => p.profile_id === id)!);
      }),
      http.delete('/api/v1/voiceprints/profiles/:profileId', ({ params }) => {
        const id = String(params.profileId);
        deletedIds.push(id);
        profiles = profiles.filter((p) => p.profile_id !== id);
        return HttpResponse.json({ deleted: true, profile_id: id });
      }),
    );

    renderAppAt(['/studio/voiceprints']);

    // 列表呈現姓名、備註、樣本數、模型原型標籤、更新時間
    expect(await screen.findByText('王經理')).toBeInTheDocument();
    expect(screen.getByText('資安主管')).toBeInTheDocument();
    expect(screen.getByText(/2\s*筆樣本/)).toBeInTheDocument();
    expect(screen.getByText(/CAM\+\+/)).toBeInTheDocument();
    expect(screen.getByText(/pyannote/)).toBeInTheDocument();
    const expectedUpdated = new Date('2026-12-12T10:30:00+08:00');
    const pad2 = (n: number) => String(n).padStart(2, '0');
    const expectedUpdatedText = `${expectedUpdated.getFullYear()}-${pad2(expectedUpdated.getMonth() + 1)}-${pad2(expectedUpdated.getDate())} ${pad2(expectedUpdated.getHours())}:${pad2(expectedUpdated.getMinutes())}`;
    expect(screen.getByText(new RegExp(expectedUpdatedText))).toBeInTheDocument();

    // 新增人物：空白名稱送出 → 顯示繁中驗證錯誤且不呼叫 API
    await user.click(screen.getByRole('button', { name: '新增人物' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: '建立人物' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('請輸入人物名稱');
    expect(createCalls).toBe(0);

    // 填入有效名稱與備註並建立
    await user.type(within(dialog).getByLabelText(/人物名稱/), '林副理');
    await user.type(within(dialog).getByLabelText(/備註/), '研發團隊');
    await user.click(within(dialog).getByRole('button', { name: '建立人物' }));

    await waitFor(() => expect(createCalls).toBe(1));
    expect(await screen.findByText('林副理')).toBeInTheDocument();
    expect(screen.getByText('研發團隊')).toBeInTheDocument();

    // 編輯林副理
    const linCard = screen.getByTestId('voiceprint-profile-vp-002');
    await user.click(within(linCard).getByRole('button', { name: '編輯' }));
    const editDialog = await screen.findByRole('dialog');
    const nameInput = within(editDialog).getByLabelText(/人物名稱/);
    await user.clear(nameInput);
    await user.type(nameInput, '林協理');
    await user.click(within(editDialog).getByRole('button', { name: '儲存變更' }));

    await waitFor(() => expect(patchPayloads).toHaveLength(1));
    expect(patchPayloads[0]).toEqual({
      id: 'vp-002',
      body: { display_name: '林協理', notes: '研發團隊' },
    });
    expect(await screen.findByText('林協理')).toBeInTheDocument();

    // 永久刪除王經理 → 顯示強警告確認對話框，取消不刪除，確認後才刪除
    const wangCard = screen.getByTestId('voiceprint-profile-vp-001');
    await user.click(within(wangCard).getByRole('button', { name: '刪除人物' }));
    const confirmDialog = await screen.findByRole('dialog');
    expect(
      within(confirmDialog).getByText(
        /將永久刪除該人物名稱、全部語音樣本音訊檔、向量、原型與任務映射紀錄（不可復原）；既往已產出之會議逐字稿、字幕與總結不受影響/,
      ),
    ).toBeInTheDocument();

    await user.click(within(confirmDialog).getByRole('button', { name: '取消' }));
    expect(deletedIds).toEqual([]);

    await user.click(within(wangCard).getByRole('button', { name: '刪除人物' }));
    const confirmDialog2 = await screen.findByRole('dialog');
    await user.click(within(confirmDialog2).getByRole('button', { name: '永久刪除' }));

    await waitFor(() => expect(deletedIds).toEqual(['vp-001']));
    await waitFor(() => expect(screen.queryByText('王經理')).not.toBeInTheDocument());
  });

  it('展開人物詳情：支援上傳自然語音樣本（FormData 非 JSON）、從歷史任務匯入樣本、試聽音訊與刪除單筆樣本', async () => {
    const user = userEvent.setup();
    let profile = makeVoiceprintProfile({
      profile_id: 'vp-001',
      display_name: '王經理',
      sample_count: 1,
      prototype_models: ['campplus_zh_en_advanced'],
    });
    let samples: Schemas['VoiceprintSampleOut'][] = [
      makeVoiceprintSample({
        sample_id: 'sample-init-1',
        profile_id: 'vp-001',
        language: 'zh',
        duration_sec: 9.2,
      }),
    ];

    const uploadRequests: Array<{ contentType: string | null; isFormData: boolean; language: string | null; filename: string | null }> = [];
    const importPayloads: Schemas['ImportJobSampleRequest'][] = [];
    const deletedSampleIds: string[] = [];

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/voiceprints/profiles/vp-001/samples') && init?.method === 'POST') {
        const hdrs = new Headers(init.headers);
        const isFormData = init.body instanceof FormData;
        const audioEntry = isFormData ? (init.body as FormData).get('audio') : null;
        const langEntry = isFormData ? (init.body as FormData).get('language') : null;
        uploadRequests.push({
          contentType: hdrs.get('content-type'),
          isFormData,
          language: typeof langEntry === 'string' ? langEntry : null,
          filename: audioEntry instanceof File ? audioEntry.name : null,
        });
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/voiceprints/profiles', () =>
        HttpResponse.json({
          profiles: [{ ...profile, sample_count: samples.length }],
          total: 1,
        }),
      ),
      http.get('/api/v1/voiceprints/profiles/:profileId', () =>
        HttpResponse.json(
          makeVoiceprintProfileDetail({
            ...profile,
            sample_count: samples.length,
            samples,
          }),
        ),
      ),
      http.get('/api/v1/jobs', () =>
        HttpResponse.json({
          jobs: [
            makeJob({
              job_id: 'job-history-1',
              title: '週一技術週會',
              job_status: 'llm_done',
              diarization_enabled: true,
            }),
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get('/api/v1/jobs/job-history-1/speakers/voiceprints', () =>
        HttpResponse.json(
          makeJobSpeakerVoiceprints({
            job_id: 'job-history-1',
            speakers: [
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_01',
                display_name: null,
                has_preview_clip: true,
              }),
            ],
          }),
        ),
      ),
      http.post('/api/v1/voiceprints/profiles/:profileId/samples', () => {
        const latest = uploadRequests[uploadRequests.length - 1];
        if (latest?.filename === 'too-short.wav') {
          return HttpResponse.json(
            { detail: '有效語音長度不足 2 秒，無法建立聲紋樣本' },
            { status: 400 },
          );
        }

        const created = makeVoiceprintSample({
          sample_id: 'sample-upload-2',
          profile_id: 'vp-001',
          source_type: 'enrollment_upload',
          language: latest?.language ?? 'zh',
          duration_sec: 11.4,
        });
        samples = [...samples, created];
        return HttpResponse.json(
          {
            sample: created,
            duration_sec: 11.4,
            embedding_model: 'campplus_zh_en_advanced',
            prototype_models: ['campplus_zh_en_advanced'],
            profile_sample_count: samples.length,
          } satisfies Schemas['UploadVoiceprintSampleResponse'],
          { status: 201 },
        );
      }),
      http.post('/api/v1/voiceprints/profiles/:profileId/samples/from-job', async ({ request }) => {
        const body = (await request.json()) as Schemas['ImportJobSampleRequest'];
        importPayloads.push(body);
        const created = makeVoiceprintSample({
          sample_id: 'sample-job-3',
          profile_id: 'vp-001',
          source_type: 'job_confirmed',
          source_job_id: body.job_id,
          source_speaker_label: body.speaker_label,
          language: body.language ?? 'zh',
          duration_sec: 14.0,
        });
        samples = [...samples, created];
        return HttpResponse.json(
          {
            sample: created,
            duration_sec: 14.0,
            embedding_model: 'campplus_zh_en_advanced',
            prototype_models: ['campplus_zh_en_advanced'],
            profile_sample_count: samples.length,
          } satisfies Schemas['UploadVoiceprintSampleResponse'],
          { status: 201 },
        );
      }),
      http.delete('/api/v1/voiceprints/samples/:sampleId', ({ params }) => {
        const sampleId = String(params.sampleId);
        deletedSampleIds.push(sampleId);
        samples = samples.filter((s) => s.sample_id !== sampleId);
        return HttpResponse.json({
          deleted: true,
          sample_id: sampleId,
          profile_id: 'vp-001',
          prototype_models: samples.length > 0 ? ['campplus_zh_en_advanced'] : [],
        });
      }),
    );

    renderAppAt(['/studio/voiceprints']);

    const card = await screen.findByTestId('voiceprint-profile-vp-001');
    await user.click(within(card).getByRole('button', { name: '樣本與上傳' }));

    // 既有一筆樣本與 <audio> 試聽元素
    const detailPanel = await within(card).findByTestId('voiceprint-detail-vp-001');
    expect(within(detailPanel).getByText(/9\.2\s*秒/)).toBeInTheDocument();
    const audioEl = within(detailPanel).getByLabelText(/試聽樣本/) as HTMLAudioElement;
    expect(audioEl.getAttribute('src')).toBe('/api/v1/voiceprints/samples/sample-init-1/audio');

    // 上傳過短檔案 → 顯示 400 錯誤訊息且不改為 JSON
    const fileInput = within(detailPanel).getByLabelText(/選擇語音檔案/) as HTMLInputElement;
    const shortFile = new File(['short'], 'too-short.wav', { type: 'audio/wav' });
    await user.upload(fileInput, shortFile);
    await user.selectOptions(within(detailPanel).getByLabelText(/樣本語言/), 'en');
    await user.click(within(detailPanel).getByRole('button', { name: '上傳並建立樣本' }));

    expect(await within(detailPanel).findByRole('alert')).toHaveTextContent('有效語音長度不足 2 秒');
    expect(uploadRequests[0].isFormData).toBe(true);
    expect(uploadRequests[0].contentType).toBeNull();
    expect(uploadRequests[0].language).toBe('en');

    // 上傳合格檔案 → 成功新增
    const validFile = new File(['valid-audio'], 'meeting-clip.m4a', { type: 'audio/mp4' });
    await user.upload(fileInput, validFile);
    await user.selectOptions(within(detailPanel).getByLabelText(/樣本語言/), 'zh');
    await user.click(within(detailPanel).getByRole('button', { name: '上傳並建立樣本' }));

    expect(await within(detailPanel).findByText(/11\.4\s*秒/)).toBeInTheDocument();
    expect(uploadRequests[1].isFormData).toBe(true);
    expect(uploadRequests[1].contentType).toBeNull();
    expect(uploadRequests[1].filename).toBe('meeting-clip.m4a');

    // 從歷史任務匯入樣本
    const jobSelect = within(detailPanel).getByLabelText(/來源歷史任務/);
    await user.selectOptions(jobSelect, 'job-history-1');
    const speakerSelect = within(detailPanel).getByLabelText(/說話者標籤/);
    await waitFor(() =>
      expect(within(speakerSelect).getByRole('option', { name: /SPEAKER_01/ })).toBeInTheDocument(),
    );
    await user.selectOptions(speakerSelect, 'SPEAKER_01');
    await user.click(within(detailPanel).getByRole('button', { name: '從任務匯入樣本' }));

    await waitFor(() => expect(importPayloads).toHaveLength(1));
    expect(importPayloads[0]).toEqual({
      job_id: 'job-history-1',
      speaker_label: 'SPEAKER_01',
      language: 'zh',
    });
    expect(await within(detailPanel).findByText(/14\.0\s*秒/)).toBeInTheDocument();

    // 刪除單筆樣本
    const deleteButtons = within(detailPanel).getAllByRole('button', { name: '刪除樣本' });
    await user.click(deleteButtons[0]);
    const confirmDel = await screen.findByRole('dialog');
    await user.click(within(confirmDel).getByRole('button', { name: '確認刪除' }));

    await waitFor(() => expect(deletedSampleIds).toEqual(['sample-init-1']));
    await waitFor(() =>
      expect(within(detailPanel).queryByText(/9\.2\s*秒/)).not.toBeInTheDocument(),
    );
  });

  it('設定與驗證分頁：驗證門檻／Margin、切換日文驗證閘門、單檔快速比對測試（FormData）與一鍵重算全部原型', async () => {
    const user = userEvent.setup();
    let currentSettings = makeVoiceprintSettings({
      enabled: true,
      campplus_threshold: 0.65,
      campplus_margin: 0.08,
      pyannote_threshold: 0.65,
      pyannote_margin: 0.08,
      ja_verified: false,
    });
    const putPayloads: Schemas['PutVoiceprintSettingsRequest'][] = [];
    const testMatchRequests: Array<{ isFormData: boolean; contentType: string | null; language: string | null; filename: string | null }> = [];
    let recomputeCalls = 0;

    const originalFetch = globalThis.fetch;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (url.endsWith('/api/v1/voiceprints/test-match') && init?.method === 'POST') {
        const hdrs = new Headers(init.headers);
        const isFormData = init.body instanceof FormData;
        const audioEntry = isFormData ? (init.body as FormData).get('audio') : null;
        const langEntry = isFormData ? (init.body as FormData).get('language') : null;
        testMatchRequests.push({
          isFormData,
          contentType: hdrs.get('content-type'),
          language: typeof langEntry === 'string' ? langEntry : null,
          filename: audioEntry instanceof File ? audioEntry.name : null,
        });
      }
      return originalFetch(input, init);
    });

    server.use(
      http.get('/api/v1/voiceprints/settings', () => HttpResponse.json(currentSettings)),
      http.put('/api/v1/voiceprints/settings', async ({ request }) => {
        const body = (await request.json()) as Schemas['PutVoiceprintSettingsRequest'];
        putPayloads.push(body);
        currentSettings = {
          ...currentSettings,
          ...body,
          enabled: body.enabled ?? currentSettings.enabled,
          campplus_threshold: body.campplus_threshold ?? currentSettings.campplus_threshold,
          campplus_margin: body.campplus_margin ?? currentSettings.campplus_margin,
          pyannote_threshold: body.pyannote_threshold ?? currentSettings.pyannote_threshold,
          pyannote_margin: body.pyannote_margin ?? currentSettings.pyannote_margin,
          ja_verified: body.ja_verified ?? currentSettings.ja_verified,
        };
        return HttpResponse.json(currentSettings);
      }),
      http.post('/api/v1/voiceprints/test-match', () => {
        const latest = testMatchRequests[testMatchRequests.length - 1];
        if (latest?.language === 'ja' && !currentSettings.ja_verified) {
          return HttpResponse.json({
            status: 'unknown_japanese_unverified',
            matched_profile_id: null,
            matched_display_name: null,
            score: 0.89,
            margin: 0.24,
            embedding_model: 'campplus_zh_en_advanced',
            reason: '日文聲紋尚未通過驗證',
            duration_sec: 6.4,
            candidates: [
              {
                profile_id: 'vp-001',
                display_name: '王經理',
                score: 0.89,
                embedding_model: 'campplus_zh_en_advanced',
              },
            ],
          } satisfies Schemas['VoiceprintTestMatchResponse']);
        }
        return HttpResponse.json({
          status: 'auto_matched',
          matched_profile_id: 'vp-001',
          matched_display_name: '王經理',
          score: 0.88,
          margin: 0.22,
          embedding_model: 'campplus_zh_en_advanced',
          reason: '高信心自動識別',
          duration_sec: 6.4,
          candidates: [
            {
              profile_id: 'vp-001',
              display_name: '王經理',
              score: 0.88,
              embedding_model: 'campplus_zh_en_advanced',
            },
            {
              profile_id: 'vp-002',
              display_name: '林副理',
              score: 0.66,
              embedding_model: 'campplus_zh_en_advanced',
            },
          ],
        } satisfies Schemas['VoiceprintTestMatchResponse']);
      }),
      http.post('/api/v1/voiceprints/recompute', () => {
        recomputeCalls += 1;
        return HttpResponse.json({
          total_samples: 5,
          recomputed_samples: 5,
          failed_samples: 0,
          total_prototypes: 3,
          embedding_model: 'campplus_zh_en_advanced',
          errors: [],
        } satisfies Schemas['RecomputeVoiceprintsResponse']);
      }),
    );

    renderAppAt(['/studio/voiceprints?tab=settings']);

    // 初始呈現設定與日文未驗證警語
    const campThreshold = (await screen.findByLabelText(/CAM\+\+ 相似度門檻/)) as HTMLInputElement;
    expect(campThreshold.value).toBe('0.65');
    expect(screen.getByText(/日文聲紋尚未通過驗證/)).toBeInTheDocument();

    // 前端即時驗證（noValidate）：輸入非法門檻 0 或 > 1 → 顯示繁中錯誤且不送 PUT
    await user.clear(campThreshold);
    await user.type(campThreshold, '1.2');
    await user.click(screen.getByRole('button', { name: '儲存聲紋設定' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/大於 0 且小於等於 1/);
    expect(putPayloads).toHaveLength(0);

    // 測試不合法 Margin（< 0）
    await user.clear(campThreshold);
    await user.type(campThreshold, '0.7');
    const campMargin = screen.getByLabelText(/CAM\+\+ 差距 Margin/) as HTMLInputElement;
    await user.clear(campMargin);
    await user.type(campMargin, '-0.1');
    await user.click(screen.getByRole('button', { name: '儲存聲紋設定' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/介於 0 與 1/);
    expect(putPayloads).toHaveLength(0);

    // 修正為合法數值並勾選 ja_verified → 送出 PUT
    await user.clear(campMargin);
    await user.type(campMargin, '0.12');
    const jaCheckbox = screen.getByLabelText(/日文聲紋驗證通過/) as HTMLInputElement;
    await user.click(jaCheckbox);
    await user.click(screen.getByRole('button', { name: '儲存聲紋設定' }));

    await waitFor(() => expect(putPayloads).toHaveLength(1));
    expect(putPayloads[0]).toEqual({
      enabled: true,
      campplus_threshold: 0.7,
      campplus_margin: 0.12,
      pyannote_threshold: 0.65,
      pyannote_margin: 0.08,
      ja_verified: true,
    });

    // 單檔快速比對測試
    const testFileInput = screen.getByLabelText(/測試語音檔案/) as HTMLInputElement;
    await user.upload(
      testFileInput,
      new File(['test-audio'], 'ja-sample.wav', { type: 'audio/wav' }),
    );
    await user.selectOptions(screen.getByLabelText(/模擬會議語言/), 'ja');
    await user.click(screen.getByRole('button', { name: '執行快速比對' }));

    await waitFor(() => expect(testMatchRequests).toHaveLength(1));
    expect(testMatchRequests[0].isFormData).toBe(true);
    expect(testMatchRequests[0].contentType).toBeNull();
    expect(testMatchRequests[0].language).toBe('ja');

    const resultRegion = await screen.findByTestId('voiceprint-test-match-result');
    expect(within(resultRegion).getByText('高信心自動識別')).toBeInTheDocument();
    expect(
      within(resultRegion).getByText(
        /單檔音訊僅評估 CAM\+\+ 共用模型；pyannote 原生向量僅於完整說話者辨識管線中抽取/,
      ),
    ).toBeInTheDocument();
    expect(within(resultRegion).getAllByText('王經理').length).toBeGreaterThanOrEqual(1);
    expect(within(resultRegion).getAllByText(/0\.88/).length).toBeGreaterThanOrEqual(1);
    expect(within(resultRegion).getByText('林副理')).toBeInTheDocument();

    // 一鍵重新計算全部聲紋向量與原型
    await user.click(screen.getByRole('button', { name: '一鍵重算全部向量與原型' }));
    await waitFor(() => expect(recomputeCalls).toBe(1));
    const recomputeBox = await screen.findByTestId('voiceprint-recompute-result');
    expect(within(recomputeBox).getByText(/5\s*\/\s*5/)).toBeInTheDocument();
    expect(within(recomputeBox).getByText(/3\s*個原型/)).toBeInTheDocument();
  });

  it('已設定 SERVICE_API_KEY 時以 Bearer 標頭串流樣本音訊試聽，且更新聲紋設定會失效流程設定快取', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem(API_KEY_STORAGE_KEY, 'vp-secret-key');

    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => 'blob:mock-vp-audio');
    URL.revokeObjectURL = vi.fn();

    let capturedAudioAuth: string | null = null;
    server.use(
      http.get('/api/v1/voiceprints/profiles', () =>
        HttpResponse.json({
          profiles: [makeVoiceprintProfile({ profile_id: 'vp-001' })],
          total: 1,
        }),
      ),
      http.get('/api/v1/voiceprints/profiles/vp-001', () =>
        HttpResponse.json(
          makeVoiceprintProfileDetail({
            profile_id: 'vp-001',
            samples: [makeVoiceprintSample({ sample_id: 's-auth-1', profile_id: 'vp-001' })],
          }),
        ),
      ),
      http.get('/api/v1/voiceprints/samples/s-auth-1/audio', ({ request }) => {
        capturedAudioAuth = request.headers.get('authorization');
        return new HttpResponse(new Uint8Array([82, 73, 70, 70]), {
          status: 200,
          headers: { 'Content-Type': 'audio/wav' },
        });
      }),
      http.put('/api/v1/voiceprints/settings', () =>
        HttpResponse.json(makeVoiceprintSettings({ enabled: false })),
      ),
    );

    try {
      const { queryClient } = renderAppAt(['/studio/voiceprints']);

      const card = await screen.findByTestId('voiceprint-profile-vp-001');
      await user.click(within(card).getByRole('button', { name: '樣本與上傳' }));

      const audioEl = (await within(card).findByLabelText(/試聽樣本/)) as HTMLAudioElement;
      expect(audioEl.getAttribute('src')).toBe('blob:mock-vp-audio');
      expect(capturedAudioAuth).toBe('Bearer vp-secret-key');

      // 驗證更新聲紋設定會同步使 ['settings', 'pipeline'] 失效
      const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');
      await user.click(screen.getByRole('tab', { name: /設定與驗證/ }));
      await user.click(await screen.findByLabelText(/啟用自動聲紋辨識/));
      await user.click(screen.getByRole('button', { name: '儲存聲紋設定' }));

      await waitFor(() =>
        expect(invalidateSpy).toHaveBeenCalledWith(
          expect.objectContaining({ queryKey: ['settings', 'pipeline'] }),
        ),
      );
    } finally {
      URL.createObjectURL = origCreateObjectURL;
      URL.revokeObjectURL = origRevokeObjectURL;
    }
  });

  it('Ticket 68：從歷史任務匯入區支援舊任務代表段落試聽、下一段切換、優先預設可匯入說話者與按需入庫／不足 3 秒錯誤提示', async () => {
    const user = userEvent.setup();
    const playSpy = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementation(() => Promise.resolve());
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});

    const profile = makeVoiceprintProfile({
      profile_id: 'vp-001',
      display_name: '王經理',
      sample_count: 0,
      prototype_models: [],
    });
    let samples: Schemas['VoiceprintSampleOut'][] = [];
    const importPayloads: Schemas['ImportJobSampleRequest'][] = [];

    server.use(
      http.get('/api/v1/voiceprints/profiles', () =>
        HttpResponse.json({
          profiles: [{ ...profile, sample_count: samples.length }],
          total: 1,
        }),
      ),
      http.get('/api/v1/voiceprints/profiles/vp-001', () =>
        HttpResponse.json(
          makeVoiceprintProfileDetail({
            ...profile,
            sample_count: samples.length,
            samples,
          }),
        ),
      ),
      http.get('/api/v1/jobs', () =>
        HttpResponse.json({
          jobs: [
            makeJob({
              job_id: 'job-old-01',
              title: '舊版資安週會',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
            }),
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get('/api/v1/jobs/job-old-01/speakers/voiceprints', () =>
        HttpResponse.json(
          makeJobSpeakerVoiceprints({
            job_id: 'job-old-01',
            has_playable_audio: true,
            speakers: [
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_00',
                display_name: null,
                has_preview_clip: false,
                can_enroll_voiceprint: false,
                preview_segments: [],
              }),
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_01',
                display_name: '資安組 林工程師',
                has_preview_clip: false,
                can_enroll_voiceprint: true,
                preview_segments: [
                  makeSpeakerPreviewSegment({
                    segment_id: 3,
                    start: 5.0,
                    end: 10.0,
                    text: 'EDR 代理程式已完成部署。',
                  }),
                  makeSpeakerPreviewSegment({
                    segment_id: 9,
                    start: 30.0,
                    end: 36.0,
                    text: '本週五前會提交弱點掃描複測報告。',
                  }),
                ],
              }),
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_02',
                display_name: null,
                has_preview_clip: true,
                can_enroll_voiceprint: true,
                preview_segments: [
                  makeSpeakerPreviewSegment({
                    segment_id: 11,
                    start: 40.0,
                    end: 42.0,
                    text: '同意。',
                  }),
                ],
              }),
            ],
          }),
        ),
      ),
      http.post('/api/v1/voiceprints/profiles/vp-001/samples/from-job', async ({ request }) => {
        const body = (await request.json()) as Schemas['ImportJobSampleRequest'];
        importPayloads.push(body);
        if (body.speaker_label === 'SPEAKER_02') {
          return HttpResponse.json(
            { detail: '該說話者非重疊乾淨語音不足 3 秒，無法建立聲紋樣本' },
            { status: 400 },
          );
        }
        const created = makeVoiceprintSample({
          sample_id: 'sample-ondemand-1',
          profile_id: 'vp-001',
          source_type: 'job_confirmed',
          source_job_id: body.job_id,
          source_speaker_label: body.speaker_label,
          language: body.language ?? 'zh',
          duration_sec: 8.6,
        });
        samples = [...samples, created];
        return HttpResponse.json(
          {
            sample: created,
            duration_sec: 8.6,
            embedding_model: 'campplus_zh_en_advanced',
            prototype_models: ['campplus_zh_en_advanced'],
            profile_sample_count: samples.length,
          } satisfies Schemas['UploadVoiceprintSampleResponse'],
          { status: 201 },
        );
      }),
    );

    renderAppAt(['/studio/voiceprints']);

    const card = await screen.findByTestId('voiceprint-profile-vp-001');
    await user.click(within(card).getByRole('button', { name: '樣本與上傳' }));
    const detailPanel = await within(card).findByTestId('voiceprint-detail-vp-001');

    // 選擇歷史任務
    await user.selectOptions(within(detailPanel).getByLabelText(/來源歷史任務/), 'job-old-01');

    const speakerSelect = within(detailPanel).getByLabelText(/說話者標籤/) as HTMLSelectElement;
    await waitFor(() => {
      expect(speakerSelect.value).toBe('SPEAKER_01');
    });

    // SPEAKER_00 無資格標記「無可用錄音／片段」；SPEAKER_01 雖 has_preview_clip=false 但 can_enroll_voiceprint=true 不標「無乾淨片段」
    const opt0 = within(speakerSelect).getByRole('option', { name: /SPEAKER_00/ });
    const opt1 = within(speakerSelect).getByRole('option', { name: /SPEAKER_01/ });
    expect(opt0).toHaveTextContent('SPEAKER_00 — 無可用錄音／片段');
    expect(opt1.textContent).not.toContain('無乾淨片段');
    expect(opt1.textContent).not.toContain('無可用錄音');

    // 匯入區直接渲染代表段落試聽列與單一 <audio>
    const previewAudio = detailPanel.querySelector('audio') as HTMLAudioElement;
    expect(previewAudio).toHaveAttribute('src', '/api/v1/jobs/job-old-01/audio');
    expect(within(detailPanel).getByText('EDR 代理程式已完成部署。')).toBeInTheDocument();

    // 試聽 SPEAKER_01 並點「下一段 (1/2)」
    await user.click(within(detailPanel).getByRole('button', { name: '播放 SPEAKER_01 代表段落' }));
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(previewAudio.currentTime).toBeCloseTo(4.85, 2);

    await user.click(within(detailPanel).getByRole('button', { name: /下一段 \(1\/2\)/ }));
    expect(within(detailPanel).getByText('本週五前會提交弱點掃描複測報告。')).toBeInTheDocument();
    expect(previewAudio.currentTime).toBeCloseTo(29.85, 2);

    // 送出匯入 SPEAKER_01（按需擷取成功）
    await user.click(within(detailPanel).getByRole('button', { name: '從任務匯入樣本' }));
    await waitFor(() => expect(importPayloads).toHaveLength(1));
    expect(importPayloads[0]).toEqual({
      job_id: 'job-old-01',
      speaker_label: 'SPEAKER_01',
      language: 'zh',
    });
    expect(await within(detailPanel).findByText(/8\.6\s*秒/)).toBeInTheDocument();

    // 改選 SPEAKER_02：既有預切檔可切換「聽乾淨入庫片段」，送出若不足 3 秒回傳 400 顯示錯誤
    await user.selectOptions(speakerSelect, 'SPEAKER_02');
    expect(within(detailPanel).getByText('同意。')).toBeInTheDocument();
    expect(within(detailPanel).getByRole('button', { name: '聽乾淨入庫片段' })).toBeInTheDocument();

    await user.click(within(detailPanel).getByRole('button', { name: '從任務匯入樣本' }));
    expect(await within(detailPanel).findByRole('alert')).toHaveTextContent(
      '該說話者非重疊乾淨語音不足 3 秒，無法建立聲紋樣本',
    );
  });

  it('從歷史任務匯入區播放 SPEAKER_00 代表段落後，切換說話者至 SPEAKER_01 時立即暫停前一位播放', async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(() => Promise.resolve());
    const pauseSpy = vi
      .spyOn(HTMLMediaElement.prototype, 'pause')
      .mockImplementation(() => {});

    const profile = makeVoiceprintProfile({
      profile_id: 'vp-switch-01',
      display_name: '陳副理',
      sample_count: 0,
      prototype_models: [],
    });

    server.use(
      http.get('/api/v1/voiceprints/profiles', () =>
        HttpResponse.json({
          profiles: [profile],
          total: 1,
        }),
      ),
      http.get('/api/v1/voiceprints/profiles/vp-switch-01', () =>
        HttpResponse.json(
          makeVoiceprintProfileDetail({
            ...profile,
            samples: [],
          }),
        ),
      ),
      http.get('/api/v1/jobs', () =>
        HttpResponse.json({
          jobs: [
            makeJob({
              job_id: 'job-switch-01',
              title: '切換說話者暫停測試會議',
              job_status: 'llm_done',
              diarization_enabled: true,
              has_playable_audio: true,
            }),
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      ),
      http.get('/api/v1/jobs/job-switch-01/speakers/voiceprints', () =>
        HttpResponse.json(
          makeJobSpeakerVoiceprints({
            job_id: 'job-switch-01',
            has_playable_audio: true,
            speakers: [
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_00',
                display_name: '王經理',
                has_preview_clip: false,
                can_enroll_voiceprint: true,
                preview_segments: [
                  makeSpeakerPreviewSegment({
                    segment_id: 1,
                    start: 3.0,
                    end: 8.0,
                    text: '第一位說話者測試片段。',
                  }),
                ],
              }),
              makeJobSpeakerVoiceprint({
                speaker_label: 'SPEAKER_01',
                display_name: '林工程師',
                has_preview_clip: false,
                can_enroll_voiceprint: true,
                preview_segments: [
                  makeSpeakerPreviewSegment({
                    segment_id: 2,
                    start: 15.0,
                    end: 21.0,
                    text: '第二位說話者測試片段。',
                  }),
                ],
              }),
            ],
          }),
        ),
      ),
    );

    renderAppAt(['/studio/voiceprints']);

    const card = await screen.findByTestId('voiceprint-profile-vp-switch-01');
    await user.click(within(card).getByRole('button', { name: '樣本與上傳' }));
    const detailPanel = await within(card).findByTestId('voiceprint-detail-vp-switch-01');

    await user.selectOptions(within(detailPanel).getByLabelText(/來源歷史任務/), 'job-switch-01');
    const speakerSelect = within(detailPanel).getByLabelText(/說話者標籤/) as HTMLSelectElement;
    await waitFor(() => {
      expect(speakerSelect.value).toBe('SPEAKER_00');
    });

    // 播放 SPEAKER_00 代表段落
    await user.click(within(detailPanel).getByRole('button', { name: '播放 SPEAKER_00 代表段落' }));
    expect(
      within(detailPanel).getByRole('button', { name: '暫停 SPEAKER_00 代表段落' }),
    ).toHaveAttribute('aria-pressed', 'true');

    // 切換至 SPEAKER_01 時立即呼叫 <audio>.pause() 停止前一位說話者播放
    pauseSpy.mockClear();
    await user.selectOptions(speakerSelect, 'SPEAKER_01');
    expect(pauseSpy).toHaveBeenCalledTimes(1);
    expect(within(detailPanel).getByText('第二位說話者測試片段。')).toBeInTheDocument();
    expect(
      within(detailPanel).getByRole('button', { name: '播放 SPEAKER_01 代表段落' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });
});
