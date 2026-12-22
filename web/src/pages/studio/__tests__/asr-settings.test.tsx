import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import type { Schemas } from '../../../api/client';
import { makeAsrProvider, makeSettingsAsr } from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

const savedCloud = makeAsrProvider({
  name: 'gemini-prod',
  kind: 'gemini-transcribe',
  model: 'gemini-transcribe-1',
  auth_mode: 'ai-studio',
  base_url: null,
  effective_locality: 'cloud',
  has_api_key: true,
  api_key_masked: 'AI…xyz9',
});

describe('Ticket 72：ASR 引擎設定管理頁', () => {
  it('顯示內建與自訂引擎、遮罩金鑰及 local-only 限制，且金鑰絕不回填', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'local-only', providers: [savedCloud] })),
      ),
    );

    renderAppAt(['/studio/settings/asr']);

    expect(await screen.findByRole('heading', { name: 'ASR 引擎設定' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'ASR 引擎' })).toHaveAttribute(
      'href',
      '/studio/settings/asr',
    );
    expect(screen.getByRole('heading', { name: '內建本機引擎' })).toBeInTheDocument();
    expect(screen.getByText('cohere')).toBeInTheDocument();
    expect(screen.getByText('breeze')).toBeInTheDocument();
    expect(screen.getByText('qwen3')).toBeInTheDocument();
    expect(screen.getByText('雲端 · 已鎖定')).toBeInTheDocument();
    expect(screen.getByText(/僅限本機.*無法選用雲端 ASR/)).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'gemini-prod' }));
    const editor = screen.getByRole('complementary', { name: '編輯 ASR 設定檔 gemini-prod' });
    expect(within(editor).getByText('AI…xyz9')).toBeInTheDocument();
    const secret = within(editor).getByLabelText('新 API 金鑰') as HTMLInputElement;
    expect(secret.type).toBe('password');
    expect(secret.value).toBe('');
    expect(secret.value).not.toContain('AI…xyz9');
  });

  it('從 AI Studio 範本新增 Gemini，只傳使用者剛輸入的秘密', async () => {
    const user = userEvent.setup();
    let captured: Schemas['PutSettingsAsrRequest'] | null = null;
    server.use(
      http.put('/api/v1/settings/asr', async ({ request }) => {
        captured = (await request.json()) as Schemas['PutSettingsAsrRequest'];
        return HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud' }));
      }),
    );

    renderAppAt(['/studio/settings/asr']);
    await user.click(await screen.findByRole('button', { name: 'Google AI Studio' }));

    expect(screen.getByLabelText(/^設定檔名稱/)).toHaveValue('gemini-ai-studio');
    expect(screen.getByLabelText('模型名稱')).toHaveValue('gemini-transcribe-1');
    expect(screen.getByLabelText('認證模式')).toHaveValue('ai-studio');
    expect(screen.queryByLabelText('GCP Project ID')).not.toBeInTheDocument();
    await user.type(screen.getByLabelText('新 API 金鑰'), 'new-secret-value');
    await user.click(screen.getByRole('button', { name: '儲存設定' }));

    await waitFor(() => expect(captured).not.toBeNull());
    expect(captured!.providers).toEqual([
      expect.objectContaining({
        name: 'gemini-ai-studio',
        kind: 'gemini-transcribe',
        model: 'gemini-transcribe-1',
        auth_mode: 'ai-studio',
        mode: 'verbatim',
        locality: 'cloud',
        supports_word_timestamps: true,
        whole_audio: true,
        api_key: 'new-secret-value',
      }),
    ]);
  });

  it('切換 Vertex AI 欄位，未修改的已存設定僅以名稱測試，修改後送完整草稿', async () => {
    const user = userEvent.setup();
    const tests: Schemas['TestAsrConnectionRequest'][] = [];
    const vertex = makeAsrProvider({
      ...savedCloud,
      name: 'vertex-prod',
      auth_mode: 'vertex-ai',
      project: 'my-project',
      location: 'global',
    });
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [vertex] })),
      ),
      http.post('/api/v1/settings/asr/test', async ({ request }) => {
        tests.push((await request.json()) as Schemas['TestAsrConnectionRequest']);
        return HttpResponse.json({
          ok: true,
          latency_ms: 87.4,
          message: '憑證與模型皆可用',
          summary: 'gemini-transcribe-1',
          locality: 'cloud',
          error: null,
        });
      }),
    );

    renderAppAt(['/studio/settings/asr']);
    await user.click(await screen.findByRole('button', { name: 'vertex-prod' }));
    expect(screen.getByLabelText('GCP Project ID')).toHaveValue('my-project');
    expect(screen.getByLabelText('Vertex AI Region')).toHaveValue('global');

    await user.click(screen.getByRole('button', { name: '測試模型' }));
    expect(await screen.findByText('憑證與模型皆可用')).toBeInTheDocument();
    expect(screen.getByText('87 ms')).toBeInTheDocument();
    expect(tests[0]).toEqual({ name: 'vertex-prod' });

    const model = screen.getByLabelText('模型名稱');
    await user.clear(model);
    await user.type(model, 'gemini-transcribe-preview');
    await user.click(screen.getByRole('button', { name: '測試模型' }));
    await waitFor(() => expect(tests).toHaveLength(2));
    expect(tests[1]).toEqual(
      expect.objectContaining({
        name: 'vertex-prod',
        model: 'gemini-transcribe-preview',
        project: 'my-project',
        location: 'global',
      }),
    );
    expect(tests[1]).not.toHaveProperty('api_key');
  });

  it('載入模型與測試模型為獨立按鈕：免填 model 即可載入、支援分組下拉選取且清除金鑰送 api_key=""', async () => {
    const user = userEvent.setup();
    const listBodies: Schemas['ListAsrModelsRequest'][] = [];
    const testBodies: Schemas['TestAsrConnectionRequest'][] = [];
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [savedCloud] })),
      ),
      http.post('/api/v1/settings/asr/models', async ({ request }) => {
        listBodies.push((await request.json()) as Schemas['ListAsrModelsRequest']);
        return HttpResponse.json({
          ok: true,
          models: ['whisper-1', 'gpt-4o-transcribe', 'gpt-4o'],
          recommended_models: ['whisper-1', 'gpt-4o-transcribe'],
          latency_ms: 33,
          locality: 'cloud',
          error: null,
        } satisfies Schemas['ListAsrModelsResponse']);
      }),
      http.post('/api/v1/settings/asr/test', async ({ request }) => {
        testBodies.push((await request.json()) as Schemas['TestAsrConnectionRequest']);
        return HttpResponse.json({
          ok: true,
          latency_ms: 52,
          message: '模型 gpt-4o-transcribe 驗證成功',
          summary: 'gpt-4o-transcribe',
          locality: 'cloud',
          error: null,
        } satisfies Schemas['TestAsrConnectionResponse']);
      }),
    );

    renderAppAt(['/studio/settings/asr']);
    await user.click(await screen.findByRole('button', { name: 'gemini-prod' }));

    // 先清空模型名稱仍可點擊「載入模型」，且不會觸發 /test
    const modelInput = screen.getByLabelText('模型名稱');
    await user.clear(modelInput);
    await user.click(screen.getByRole('button', { name: '載入模型' }));

    const select = await screen.findByLabelText('從已載入模型選擇');
    expect(listBodies).toEqual([{ name: 'gemini-prod' }]);
    expect(testBodies).toHaveLength(0);
    expect(within(select).getByRole('group', { name: '建議語音轉錄模型' })).toBeInTheDocument();
    expect(within(select).getByRole('group', { name: '其他可用模型' })).toBeInTheDocument();

    // 選擇模型後回填輸入框
    await user.selectOptions(select, 'gpt-4o-transcribe');
    expect(modelInput).toHaveValue('gpt-4o-transcribe');

    // 清除金鑰後點擊「測試模型」，須送 api_key: '' 避免後端偷用舊金鑰
    await user.click(screen.getByRole('button', { name: '清除金鑰' }));
    await user.click(screen.getByRole('button', { name: '測試模型' }));
    await waitFor(() => expect(testBodies).toHaveLength(1));
    expect(testBodies[0]).toEqual(
      expect.objectContaining({
        name: 'gemini-prod',
        model: 'gpt-4o-transcribe',
        api_key: '',
      }),
    );
  });

  it('OpenAI 相容欄位可保存自建端點、分段限制與整場／時間戳記設定', async () => {
    const user = userEvent.setup();
    let captured: Schemas['PutSettingsAsrRequest'] | null = null;
    server.use(
      http.put('/api/v1/settings/asr', async ({ request }) => {
        captured = (await request.json()) as Schemas['PutSettingsAsrRequest'];
        return HttpResponse.json(makeSettingsAsr());
      }),
    );

    renderAppAt(['/studio/settings/asr']);
    await user.click(await screen.findByRole('button', { name: '自建內網 Whisper' }));
    const baseUrl = screen.getByLabelText('Base URL');
    expect(baseUrl).toHaveValue('http://192.168.1.20:8000/v1');
    expect(screen.getByLabelText('連線位置覆寫')).toHaveValue('local');
    const maxUpload = screen.getByLabelText('單檔分段上限（MB）');
    await user.clear(maxUpload);
    await user.type(maxUpload, '18');
    await user.click(screen.getByLabelText('支援單字時間戳記'));
    await user.click(screen.getByLabelText('整場音訊一次轉錄'));
    await user.click(screen.getByRole('button', { name: '儲存設定' }));

    await waitFor(() => expect(captured).not.toBeNull());
    expect(captured!.providers![0]).toEqual(
      expect.objectContaining({
        kind: 'openai-audio-compat',
        base_url: 'http://192.168.1.20:8000/v1',
        locality: 'local',
        max_upload_mb: 18,
        supports_word_timestamps: false,
        whole_audio: false,
      }),
    );
    expect(captured!.providers![0]).not.toHaveProperty('effective_locality');
  });

  it('成功儲存後立即清空新秘密輸入，即使回應遮罩沒有改變', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ providers: [savedCloud] })),
      ),
      http.put('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ providers: [savedCloud] })),
      ),
    );

    renderAppAt(['/studio/settings/asr']);
    const secret = await screen.findByLabelText('新 API 金鑰');
    await user.type(secret, 'one-time-new-secret');
    await user.click(screen.getByRole('button', { name: '儲存設定' }));

    await waitFor(() => expect(screen.getByLabelText('新 API 金鑰')).toHaveValue(''));
  });

  it('保留／清空金鑰三態正確，並在刪除衝突時保留明確錯誤', async () => {
    const user = userEvent.setup();
    const puts: Schemas['PutSettingsAsrRequest'][] = [];
    server.use(
      http.get('/api/v1/settings/asr', () =>
        HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers: [savedCloud] })),
      ),
      http.put('/api/v1/settings/asr', async ({ request }) => {
        const body = (await request.json()) as Schemas['PutSettingsAsrRequest'];
        puts.push(body);
        if (body.providers!.length === 0) {
          return HttpResponse.json(
            { detail: '流程預設仍引用 asr:gemini-prod，請先調整流程設定' },
            { status: 409 },
          );
        }
        return HttpResponse.json(makeSettingsAsr({ providers: [savedCloud] }));
      }),
    );

    renderAppAt(['/studio/settings/asr']);
    await user.click(await screen.findByRole('button', { name: 'gemini-prod' }));
    await user.click(screen.getByRole('button', { name: '儲存設定' }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0].providers![0]).not.toHaveProperty('api_key');

    await user.click(screen.getByRole('button', { name: '清除金鑰' }));
    await user.click(screen.getByRole('button', { name: '儲存設定' }));
    await waitFor(() => expect(puts).toHaveLength(2));
    expect(puts[1].providers![0].api_key).toBe('');

    await user.click(screen.getByRole('button', { name: '刪除' }));
    const dialog = screen.getByRole('dialog', { name: '刪除 ASR 設定檔' });
    await user.click(within(dialog).getByRole('button', { name: '確認刪除' }));
    expect(await screen.findByText(/流程預設仍引用 asr:gemini-prod/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'gemini-prod' })).toBeInTheDocument();
  });
});
