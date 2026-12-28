import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Schemas } from '../../../api/client';
import {
  makeGlossaryDomain,
  makeGlossaryDomainsResponse,
  makeGlossaryStats,
  makePipelineSettings,
  makeSettingsAsr,
  makeSettingsLlm,
  makeSystemStatus,
} from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

function makeCloudProvider(
  overrides: Partial<Schemas['ProviderOut']> = {},
): Schemas['ProviderOut'] {
  return {
    name: 'litellm-cloud',
    kind: 'openai-compat',
    base_url: 'https://llm.example.com/v1',
    model: 'gpt-4o-mini',
    locality: null,
    effective_locality: 'cloud',
    api_key_set: true,
    api_key_masked: 'sk-…a3f',
    api_key_env: null,
    model_path: null,
    correction_thinking: null,
    summary_thinking: null,
    idle_timeout_min: null,
    extra_args: null,
    ...overrides,
  };
}

function makeLlamaProvider(
  overrides: Partial<Schemas['ProviderOut']> = {},
): Schemas['ProviderOut'] {
  return {
    name: 'qwen4',
    kind: 'llama-server',
    base_url: null,
    model: 'default',
    locality: null,
    effective_locality: 'local',
    api_key_set: false,
    api_key_masked: null,
    api_key_env: null,
    model_path: '/models/qwen4.gguf',
    correction_thinking: false,
    summary_thinking: true,
    idle_timeout_min: 10,
    extra_args: ['--ctx-size', '32768'],
    ...overrides,
  };
}

describe('Ticket 37 + 46：LLM 設定、流程設定與系統狀態', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  describe('LLM 設定頁 (/studio/settings/llm)', () => {
    it('顯示設定檔清單、預設模型與 llama-server 即時狀態；local-only 時雲端選項 disabled', async () => {
      const user = userEvent.setup();
      const settingsData = makeSettingsLlm({
        privacy: 'local-only',
        llm: 'profile:lmstudio',
        correction_llm: 'profile:qwen4',
        summary_llm: 'profile:qwen4',
        providers: [
          makeSettingsLlm().providers![0],
          makeLlamaProvider(),
          makeCloudProvider(),
        ],
      });

      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(settingsData)),
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(
            makeSystemStatus({
              llm: [
                {
                  name: 'correction_llm',
                  spec: 'profile:qwen4',
                  kind: 'llama-server',
                  locality: 'local',
                  state: 'idle',
                  model_path: '/models/qwen4.gguf',
                  port: 51234,
                  rss_mb: 12288,
                  idle_remaining_sec: 372,
                },
              ],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/settings/llm']);

      expect(await screen.findByRole('heading', { name: 'LLM 設定' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'qwen4' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'litellm-cloud' })).toBeInTheDocument();
      expect(screen.getByText('雲端 · 已鎖定')).toBeInTheDocument();

      // 預設 LLM 下拉選單：local-only 時雲端選項不可選
      const summarySelect = screen.getByLabelText('預設總結 LLM（summary_llm）');
      expect(within(summarySelect).queryByRole('option', {name: /進階版|精準版/})).toBeNull();
      expect(screen.getByLabelText('整理方法')).toHaveValue('standard');
      expect(screen.getByLabelText('低溫取樣')).not.toBeChecked();
      const cloudProfileOpt = within(summarySelect).getByRole('option', {
        name: /litellm-cloud/,
      }) as HTMLOptionElement;
      const agyOpt = within(summarySelect).getByRole('option', {
        name: /agy/,
      }) as HTMLOptionElement;
      const localProfileOpt = within(summarySelect).getByRole('option', {
        name: /lmstudio/,
      }) as HTMLOptionElement;

      expect(cloudProfileOpt.disabled).toBe(true);
      expect(agyOpt.disabled).toBe(true);
      expect(localProfileOpt.disabled).toBe(false);

      // 切換為「允許雲端」後，雲端選項可選
      await user.click(screen.getByRole('button', { name: '允許雲端' }));
      expect(cloudProfileOpt.disabled).toBe(false);
      expect(agyOpt.disabled).toBe(false);

      // 點擊 qwen4 顯示 llama-server 欄位與即時狀態
      await user.click(screen.getByRole('button', { name: 'qwen4' }));
      expect(screen.getByDisplayValue('/models/qwen4.gguf')).toBeInTheDocument();
      expect(screen.getByText('51234')).toBeInTheDocument();
      expect(screen.getByText('6:12 後關閉')).toBeInTheDocument();
      expect(screen.getByText(/12\.0 GB/)).toBeInTheDocument();
    });

    it('絕對不可把 effective_locality 回寫成 locality：自動判定維持送 null，明確覆寫才送 local/cloud', async () => {
      const user = userEvent.setup();
      let capturedPut: Schemas['PutSettingsLlmRequest'] | null = null;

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
                },
              ],
            }),
          ),
        ),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          capturedPut = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                {
                  name: 'lmstudio',
                  kind: 'openai-compat',
                  base_url: 'https://remote.example.com/v1',
                  model: 'qwen3-14b',
                  locality: capturedPut.providers?.[0]?.locality ?? null,
                  effective_locality:
                    capturedPut.providers?.[0]?.locality ?? 'cloud',
                  api_key_set: false,
                  api_key_masked: null,
                  api_key_env: null,
                },
              ],
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      await user.click(await screen.findByRole('button', { name: 'lmstudio' }));

      // 確認「連線位置覆寫」初始為空（自動），不是 'local'
      const localitySelect = screen.getByLabelText(
        /連線位置覆寫/,
      ) as HTMLSelectElement;
      expect(localitySelect.value).toBe('');

      // 修改 base_url 成遠端網址，不碰 locality，儲存後 locality 必須仍為 null
      const baseUrlInput = screen.getByLabelText('Base URL');
      await user.clear(baseUrlInput);
      await user.type(baseUrlInput, 'https://remote.example.com/v1');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      await waitFor(() => expect(capturedPut).not.toBeNull());
      expect(capturedPut!.providers![0].locality).toBeNull();
      expect(capturedPut!.providers![0]).not.toHaveProperty('effective_locality');

      // 再明確選擇「本機（local）」並儲存，此時才送 locality: 'local'
      await user.selectOptions(screen.getByLabelText(/連線位置覆寫/), 'local');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      await waitFor(() => expect(capturedPut!.providers![0].locality).toBe('local'));
    });

    it('api_key 三種狀態：不變時省略、清除金鑰送空字串、輸入新值送新字串', async () => {
      const user = userEvent.setup();
      const putPayloads: Schemas['PutSettingsLlmRequest'][] = [];

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              llm: 'profile:litellm-cloud',
              correction_llm: 'profile:litellm-cloud',
              summary_llm: 'profile:litellm-cloud',
              providers: [makeCloudProvider()],
            }),
          ),
        ),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          const body = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          putPayloads.push(body);
          const sent = body.providers![0];
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              llm: 'profile:litellm-cloud',
              correction_llm: 'profile:litellm-cloud',
              summary_llm: 'profile:litellm-cloud',
              providers: [
                makeCloudProvider({
                  model: sent.model,
                  api_key_set: sent.api_key === '' ? false : true,
                  api_key_masked:
                    sent.api_key === ''
                      ? null
                      : sent.api_key
                        ? 'sk-…999'
                        : 'sk-…a3f',
                }),
              ],
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      await user.click(await screen.findByRole('button', { name: 'litellm-cloud' }));
      const drawer = screen.getByRole('complementary', { name: /編輯連線設定檔/ });
      expect(within(drawer).getByText('sk-…a3f')).toBeInTheDocument();

      // 1) 未改金鑰直接儲存 → api_key 必須省略
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect(putPayloads).toHaveLength(1));
      expect('api_key' in putPayloads[0].providers![0]).toBe(false);

      // 2) 點「清除金鑰」儲存 → api_key 必須為 ""
      await user.click(screen.getByRole('button', { name: '清除金鑰' }));
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect(putPayloads).toHaveLength(2));
      expect(putPayloads[1].providers![0].api_key).toBe('');

      // 3) 輸入新金鑰儲存 → api_key 必須為新值
      const keyInput = screen.getByLabelText('新 API 金鑰');
      await user.type(keyInput, 'sk-new-secret-999');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect(putPayloads).toHaveLength(3));
      expect(putPayloads[2].providers![0].api_key).toBe('sk-new-secret-999');
    });

    it('支援從範本新增、載入模型與測試模型分離、以及新增 llama-server（無載入模型按鈕）', async () => {
      const user = userEvent.setup();
      const modelBodies: Schemas['ListLlmModelsRequest'][] = [];
      const testBodies: Schemas['TestConnectionRequest'][] = [];
      const putPayloads: Schemas['PutSettingsLlmRequest'][] = [];

      let currentSettings = makeSettingsLlm({ privacy: 'allow-cloud', providers: [] });

      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(currentSettings)),
        http.post('/api/v1/settings/llm/models', async ({ request }) => {
          const body = (await request.json()) as Schemas['ListLlmModelsRequest'];
          modelBodies.push(body);
          return HttpResponse.json({
            ok: true,
            models: ['qwen3:14b', 'gemma3:27b'],
            latency_ms: 21.5,
            locality: 'local',
            error: null,
          } satisfies Schemas['ListLlmModelsResponse']);
        }),
        http.post('/api/v1/settings/llm/test', async ({ request }) => {
          const body = (await request.json()) as Schemas['TestConnectionRequest'];
          testBodies.push(body);
          return HttpResponse.json({
            ok: true,
            model: body.model ?? 'qwen3:14b',
            models: [],
            latency_ms: 42.3,
            locality: 'local',
            error: null,
          } satisfies Schemas['TestConnectionResponse']);
        }),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          const body = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          putPayloads.push(body);
          currentSettings = makeSettingsLlm({
            privacy: body.privacy ?? 'allow-cloud',
            providers: (body.providers ?? []).map((p) => ({
              name: p.name,
              kind: p.kind,
              base_url: p.base_url ?? null,
              model: p.model ?? 'default',
              locality: p.locality ?? null,
              effective_locality: p.locality ?? 'local',
              api_key_set: Boolean(p.api_key),
              api_key_masked: p.api_key ? 'sk-…new' : null,
              api_key_env: p.api_key_env ?? null,
              model_path: p.model_path ?? null,
              correction_thinking: p.correction_thinking ?? false,
              summary_thinking: p.summary_thinking ?? true,
              idle_timeout_min: p.idle_timeout_min ?? 10,
              extra_args: p.extra_args ?? [],
            })),
          });
          return HttpResponse.json(currentSettings);
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      // 從範本新增 Ollama
      await user.click(await screen.findByRole('button', { name: '從範本新增' }));
      await user.click(screen.getByRole('menuitem', { name: /Ollama/ }));

      expect(screen.getByDisplayValue('ollama')).toBeInTheDocument();
      expect(screen.getByDisplayValue('http://localhost:11434/v1')).toBeInTheDocument();

      // 點擊「載入模型」（草稿）：僅呼叫 /models，不呼叫 /test
      await user.click(screen.getByRole('button', { name: '載入模型' }));
      expect(await screen.findByText(/已載入 2 個可用模型/)).toBeInTheDocument();
      expect(modelBodies).toEqual([
        {
          base_url: 'http://localhost:11434/v1',
          api_key_env: null,
          locality: null,
        },
      ]);
      expect(testBodies).toHaveLength(0);

      // 從載入的模型下拉選取模型
      await user.selectOptions(
        screen.getByLabelText('從已載入模型選擇'),
        'qwen3:14b',
      );
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      await waitFor(() => expect(putPayloads).toHaveLength(1));
      expect(putPayloads[0].providers![0]).toMatchObject({
        name: 'ollama',
        kind: 'openai-compat',
        base_url: 'http://localhost:11434/v1',
        model: 'qwen3:14b',
        locality: null,
      });

      // 已存設定檔未修改時「測試模型」走 { name }，不重打 /models
      await user.click(screen.getByRole('button', { name: '測試模型' }));
      expect(await screen.findByText(/模型 qwen3:14b 驗證成功/)).toBeInTheDocument();
      expect(screen.getByText('42 ms')).toBeInTheDocument();
      expect(testBodies[0]).toEqual({ name: 'ollama' });
      expect(modelBodies).toHaveLength(1);

      // 已存設定檔僅改模型名稱時，「測試模型」帶 name + 新 model 沿用舊金鑰
      const modelInput = screen.getByLabelText('模型名稱（model）');
      await user.clear(modelInput);
      await user.type(modelInput, 'gemma3:27b');
      await user.click(screen.getByRole('button', { name: '測試模型' }));
      await waitFor(() => expect(testBodies).toHaveLength(2));
      expect(testBodies[1]).toEqual(
        expect.objectContaining({
          name: 'ollama',
          model: 'gemma3:27b',
        }),
      );

      // 新增 llama-server 設定檔：不顯示「載入模型」，僅保留「測試模型」
      await user.click(screen.getByRole('button', { name: '新增 llama-server' }));
      expect(screen.queryByRole('button', { name: '載入模型' })).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: '測試模型' })).toBeInTheDocument();
      const nameInput = screen.getByLabelText(/設定檔名稱/);
      await user.clear(nameInput);
      await user.type(nameInput, 'qwen4-local');
      await user.type(
        screen.getByLabelText(/model_path/),
        '/models/qwen4-35b.gguf',
      );
      await user.click(screen.getByLabelText('融合校正思考模式')); // false -> true
      const timeoutInput = screen.getByLabelText('閒置逾時（分鐘）');
      await user.clear(timeoutInput);
      await user.type(timeoutInput, '15');
      await user.type(
        screen.getByLabelText(/extra_args/),
        '--ctx-size, 32768\n--flash-attn',
      );
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      await waitFor(() => expect(putPayloads).toHaveLength(2));
      const llamaSent = putPayloads[1].providers!.find((p) => p.name === 'qwen4-local');
      expect(llamaSent).toMatchObject({
        name: 'qwen4-local',
        kind: 'llama-server',
        model_path: '/models/qwen4-35b.gguf',
        correction_thinking: true,
        summary_thinking: true,
        idle_timeout_min: 15,
        extra_args: ['--ctx-size', '32768', '--flash-attn'],
      });
    });

    it('PUT /api/v1/settings/llm 回 409 時顯示顯眼手動修正警告，不彈 toast 且絕不自動重試', async () => {
      const user = userEvent.setup();
      let putCount = 0;

      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/llm', () => {
          putCount += 1;
          return HttpResponse.json(
            { detail: '現有設定檔無法解析，已拒絕寫入以免覆蓋：line 12 語法錯誤' },
            { status: 409 },
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      // 切換隱私模式以標記 dirty，才能點擊「儲存預設設定」
      await user.click(await screen.findByRole('button', { name: '允許雲端' }));
      await user.click(screen.getByRole('button', { name: '儲存預設設定' }));

      const alert = await screen.findByRole('alert');
      expect(within(alert).getByText(/line 12 語法錯誤/)).toBeInTheDocument();
      expect(within(alert).getByText(/請手動修正設定檔後重新載入/)).toBeInTheDocument();
      expect(putCount).toBe(1);
    });

    it('測試連線失敗顯示 error 訊息；刪除設定檔會自清單移除並清除參照它的預設值', async () => {
      const user = userEvent.setup();
      let capturedPut: Schemas['PutSettingsLlmRequest'] | null = null;

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              llm: 'profile:lmstudio',
              correction_llm: 'profile:lmstudio',
              summary_llm: 'agy',
            }),
          ),
        ),
        http.post('/api/v1/settings/llm/test', () =>
          HttpResponse.json({
            ok: false,
            models: [],
            latency_ms: 15,
            locality: 'local',
            error: '無法連線至 http://localhost:1234/v1',
          } satisfies Schemas['TestConnectionResponse']),
        ),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          capturedPut = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: capturedPut.privacy ?? 'allow-cloud',
              llm: capturedPut.llm ?? null,
              correction_llm: capturedPut.correction_llm ?? null,
              summary_llm: capturedPut.summary_llm ?? null,
              providers: [],
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      await user.click(await screen.findByRole('button', { name: 'lmstudio' }));
      await user.click(screen.getByRole('button', { name: '測試模型' }));
      expect(await screen.findByText('無法連線至 http://localhost:1234/v1')).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: '刪除' }));
      await user.click(await screen.findByRole('button', { name: '確認刪除' }));

      await waitFor(() => expect(capturedPut).not.toBeNull());
      expect(capturedPut!.providers).toEqual([]);
      expect(capturedPut!.llm).toBeNull();
      expect(capturedPut!.correction_llm).toBeNull();
      expect(capturedPut!.summary_llm).toBe('agy');
    });

    it('llama-server 抽屜顯示六項推論與上下文參數、驗證非法輸入並送出正確 payload（含 max_tokens 留空送 null）', async () => {
      const user = userEvent.setup();
      const putPayloads: Schemas['PutSettingsLlmRequest'][] = [];

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud', providers: [] })),
        ),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          const body = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          putPayloads.push(body);
          const p = body.providers![0];
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: 'allow-cloud',
              providers: [
                makeLlamaProvider({
                  name: p.name,
                  model_path: p.model_path ?? '/models/qwen4.gguf',
                  temperature: p.temperature ?? 1.0,
                  top_p: p.top_p ?? 0.95,
                  top_k: p.top_k ?? 20,
                  min_p: p.min_p ?? 0.0,
                  max_tokens: p.max_tokens ?? null,
                  context_size: p.context_size ?? 128000,
                  extra_args: p.extra_args ?? [],
                }),
              ],
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      await user.click(await screen.findByRole('button', { name: '新增 llama-server' }));

      // 驗證新預設值顯示
      const tempInput = screen.getByLabelText(/temperature/i) as HTMLInputElement;
      const topPInput = screen.getByLabelText(/top_p/i) as HTMLInputElement;
      const topKInput = screen.getByLabelText(/top_k/i) as HTMLInputElement;
      const minPInput = screen.getByLabelText(/min_p/i) as HTMLInputElement;
      const maxTokensInput = screen.getByLabelText(/max_tokens/i) as HTMLInputElement;
      const ctxInput = screen.getByLabelText(/context_size/i) as HTMLInputElement;

      expect(tempInput.value).toBe('1.0');
      expect(topPInput.value).toBe('0.95');
      expect(topKInput.value).toBe('20');
      expect(minPInput.value).toBe('0.0');
      expect(maxTokensInput.value).toBe('');
      expect(ctxInput.value).toBe('128000');

      await user.type(screen.getByLabelText(/model_path/), '/models/qwen4.gguf');

      // 輸入不合法 top_p（> 1）→ 顯示驗證錯誤且不送出 PUT
      await user.clear(topPInput);
      await user.type(topPInput, '1.5');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(/top_p/);
      expect(putPayloads).toHaveLength(0);

      // 修正合法數值，max_tokens 留空 → max_tokens 送 null
      await user.clear(tempInput);
      await user.type(tempInput, '0.7');
      await user.clear(topPInput);
      await user.type(topPInput, '0.9');
      await user.clear(topKInput);
      await user.type(topKInput, '40');
      await user.clear(minPInput);
      await user.type(minPInput, '0.05');
      await user.clear(ctxInput);
      await user.type(ctxInput, '65536');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      await waitFor(() => expect(putPayloads).toHaveLength(1));
      expect(putPayloads[0].providers![0]).toMatchObject({
        name: 'llama-local',
        kind: 'llama-server',
        temperature: 0.7,
        top_p: 0.9,
        top_k: 40,
        min_p: 0.05,
        max_tokens: null,
        context_size: 65536,
      });

      // 填入 max_tokens = 4096 儲存 → 送出 4096
      await user.type(screen.getByLabelText(/max_tokens/i), '4096');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect(putPayloads).toHaveLength(2));
      expect(putPayloads[1].providers![0].max_tokens).toBe(4096);
    });

    it('修改啟動參數於執行中顯示「啟動參數已更新，重啟 llama-server 後生效」與「立即重啟」（依序 stop→warmup；busy 停用；僅改取樣不顯示）', async () => {
      const user = userEvent.setup();
      let liveState: 'ready' | 'busy' | 'stopped' = 'ready';
      const actionOrder: string[] = [];
      let statusFetchCount = 0;

      let currentProvider = makeLlamaProvider({
        name: 'qwen4',
        temperature: 1.0,
        top_p: 0.95,
        top_k: 20,
        min_p: 0.0,
        max_tokens: null,
        context_size: 128000,
        extra_args: [],
      });

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [currentProvider],
            }),
          ),
        ),
        http.get('/api/v1/system/status', () => {
          statusFetchCount += 1;
          return HttpResponse.json(
            makeSystemStatus({
              llm: [
                {
                  name: 'correction_llm',
                  spec: 'profile:qwen4',
                  kind: 'llama-server',
                  locality: 'local',
                  state: liveState,
                  model_path: currentProvider.model_path,
                  port: liveState === 'stopped' ? null : 51234,
                  rss_mb: liveState === 'stopped' ? null : 12000,
                  idle_remaining_sec: null,
                },
              ],
            }),
          );
        }),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          const body = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          const sent = body.providers![0];
          currentProvider = makeLlamaProvider({
            ...currentProvider,
            model_path: sent.model_path ?? currentProvider.model_path,
            temperature: sent.temperature ?? 1.0,
            top_p: sent.top_p ?? 0.95,
            top_k: sent.top_k ?? 20,
            min_p: sent.min_p ?? 0.0,
            max_tokens: sent.max_tokens ?? null,
            context_size: sent.context_size ?? 128000,
            extra_args: sent.extra_args ?? [],
          });
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [currentProvider],
            }),
          );
        }),
        http.post('/api/v1/system/llm/:name/stop', ({ params }) => {
          actionOrder.push(`stop:${String(params.name)}`);
          liveState = 'stopped';
          return HttpResponse.json({ name: String(params.name), state: 'stopped', ok: true });
        }),
        http.post('/api/v1/system/llm/:name/warmup', ({ params }) => {
          actionOrder.push(`warmup:${String(params.name)}`);
          liveState = 'ready';
          return HttpResponse.json({ name: String(params.name), state: 'loading', ok: true }, { status: 202 });
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      // 1) 僅修改 temperature（ready 狀態）→ 不顯示重啟提示
      const tempInput = await screen.findByLabelText(/temperature/i);
      await user.clear(tempInput);
      await user.type(tempInput, '0.6');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect((screen.getByLabelText(/temperature/i) as HTMLInputElement).value).toBe('0.6'));
      expect(screen.queryByText(/啟動參數已更新，重啟 llama-server 後生效/)).not.toBeInTheDocument();

      // 2) 修改 context_size（ready 狀態）→ 顯示重啟提示與「立即重啟」
      const ctxInput = screen.getByLabelText(/context_size/i);
      await user.clear(ctxInput);
      await user.type(ctxInput, '32768');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      expect(await screen.findByText(/啟動參數已更新，重啟 llama-server 後生效/)).toBeInTheDocument();
      const restartBtn = screen.getByRole('button', { name: '立即重啟' });
      expect(restartBtn).toBeEnabled();

      const statusBeforeRestart = statusFetchCount;
      await user.click(restartBtn);
      await waitFor(() => expect(actionOrder).toEqual(['stop:qwen4', 'warmup:qwen4']));
      await waitFor(() => expect(statusFetchCount).toBeGreaterThan(statusBeforeRestart));
      await waitFor(() =>
        expect(screen.queryByText(/啟動參數已更新，重啟 llama-server 後生效/)).not.toBeInTheDocument(),
      );

      // 3) busy 狀態下修改 extra_args → 按鈕停用並提示稍後再重啟
      liveState = 'busy';
      // 觸發系統狀態重新取得以反映 busy
      await user.click(screen.getByLabelText(/context_size/i));
      await user.clear(screen.getByLabelText(/context_size/i));
      await user.type(screen.getByLabelText(/context_size/i), '65536');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      expect(await screen.findByText(/啟動參數已更新，重啟 llama-server 後生效/)).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.getByRole('button', { name: '立即重啟' })).toBeDisabled(),
      );
      expect(screen.getByText(/稍後再重啟/)).toBeInTheDocument();
    });

    it('更換 model_path 儲存後即使新路徑狀態為 stopped 仍保留重啟提示，點擊立即重啟先帶舊 model_path 呼叫 stop 再 warmup', async () => {
      const user = userEvent.setup();
      const recordedCalls: string[] = [];
      let runningModelPath: string | null = '/models/qwen4.gguf';
      let currentProvider = makeLlamaProvider({
        name: 'qwen4',
        model_path: '/models/qwen4.gguf',
        temperature: 1.0,
        top_p: 0.95,
        top_k: 20,
        min_p: 0.0,
        max_tokens: null,
        context_size: 128000,
        extra_args: [],
      });

      server.use(
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [currentProvider],
            }),
          ),
        ),
        http.get('/api/v1/system/status', () => {
          const isCurrentRunning =
            runningModelPath !== null && runningModelPath === currentProvider.model_path;
          return HttpResponse.json(
            makeSystemStatus({
              llm: [
                {
                  name: 'correction_llm',
                  spec: 'profile:qwen4',
                  kind: 'llama-server',
                  locality: 'local',
                  state: isCurrentRunning ? 'ready' : 'stopped',
                  model_path: currentProvider.model_path,
                  port: isCurrentRunning ? 51234 : null,
                  rss_mb: isCurrentRunning ? 12000 : null,
                  idle_remaining_sec: null,
                },
              ],
            }),
          );
        }),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          const body = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          const sent = body.providers![0];
          currentProvider = makeLlamaProvider({
            ...currentProvider,
            model_path: sent.model_path ?? currentProvider.model_path,
          });
          return HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [currentProvider],
            }),
          );
        }),
        http.post('/api/v1/system/llm/:name/stop', ({ request, params }) => {
          const url = new URL(request.url);
          recordedCalls.push(`${url.pathname}${url.search}`);
          const targetMp = url.searchParams.get('model_path');
          if (targetMp && targetMp === runningModelPath) {
            runningModelPath = null;
          }
          return HttpResponse.json({ name: String(params.name), state: 'stopped', ok: true });
        }),
        http.post('/api/v1/system/llm/:name/warmup', ({ request, params }) => {
          const url = new URL(request.url);
          recordedCalls.push(`${url.pathname}${url.search}`);
          runningModelPath = currentProvider.model_path ?? null;
          return HttpResponse.json(
            { name: String(params.name), state: 'loading', ok: true },
            { status: 202 },
          );
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      const modelPathInput = await screen.findByLabelText(/model_path/);
      expect((modelPathInput as HTMLInputElement).value).toBe('/models/qwen4.gguf');
      // 確認初始即時狀態為 ready
      expect(await screen.findByText('51234')).toBeInTheDocument();

      await user.clear(modelPathInput);
      await user.type(modelPathInput, '/models/qwen4-new.gguf');
      await user.click(screen.getByRole('button', { name: '儲存設定' }));

      // 新路徑 system/status 回傳 stopped（Port 變為 —），但重啟提示與「立即重啟」按鈕仍須保持顯示
      await waitFor(() =>
        expect((screen.getByLabelText(/model_path/) as HTMLInputElement).value).toBe(
          '/models/qwen4-new.gguf',
        ),
      );
      expect(await screen.findByText(/啟動參數已更新，重啟 llama-server 後生效/)).toBeInTheDocument();
      const restartBtn = screen.getByRole('button', { name: '立即重啟' });
      expect(restartBtn).toBeEnabled();

      await user.click(restartBtn);

      await waitFor(() =>
        expect(recordedCalls).toEqual([
          '/api/v1/system/llm/qwen4/stop?model_path=%2Fmodels%2Fqwen4.gguf',
          '/api/v1/system/llm/qwen4/warmup',
        ]),
      );
      expect(runningModelPath).toBe('/models/qwen4-new.gguf');
      await waitFor(() =>
        expect(
          screen.queryByText(/啟動參數已更新，重啟 llama-server 後生效/),
        ).not.toBeInTheDocument(),
      );
    });

    it('openai-compat 支援設定、保留回寫與測試連線帶入 reasoning_effort', async () => {
      const user = userEvent.setup();
      let lastPut: Schemas['PutSettingsLlmRequest'] | null = null;
      let lastTestBody: Schemas['TestConnectionRequest'] | null = null;
      let currentSettings = makeSettingsLlm({
        privacy: 'allow-cloud',
        llm: 'profile:nchc',
        correction_llm: 'profile:nchc',
        summary_llm: 'profile:nchc',
        providers: [
          {
            name: 'nchc',
            kind: 'openai-compat',
            base_url: 'https://api.example.com/v1',
            model: 'Kimi-K3.1-Pro',
            locality: 'cloud',
            effective_locality: 'cloud',
            api_key_set: true,
            api_key_masked: 'sk-***123',
            api_key_env: null,
            correction_reasoning_effort: null,
            summary_reasoning_effort: null,
            model_path: null,
            correction_thinking: null,
            summary_thinking: null,
            idle_timeout_min: null,
            extra_args: null,
            temperature: null,
            top_p: null,
            top_k: null,
            min_p: null,
            max_tokens: null,
            context_size: null,
          },
        ],
      });

      server.use(
        http.get('/api/v1/settings/llm', () => HttpResponse.json(currentSettings)),
        http.post('/api/v1/settings/llm/test', async ({ request }) => {
          lastTestBody = (await request.json()) as Schemas['TestConnectionRequest'];
          return HttpResponse.json({
            ok: true,
            models: ['Kimi-K3.1-Pro'],
            latency_ms: 120,
            locality: 'cloud',
            error: null,
          });
        }),
        http.put('/api/v1/settings/llm', async ({ request }) => {
          lastPut = (await request.json()) as Schemas['PutSettingsLlmRequest'];
          const p = lastPut.providers![0];
          currentSettings = makeSettingsLlm({
            ...currentSettings,
            privacy: lastPut.privacy ?? currentSettings.privacy,
            providers: [
              {
                ...currentSettings.providers![0],
                correction_reasoning_effort: p.correction_reasoning_effort ?? null,
                summary_reasoning_effort: p.summary_reasoning_effort ?? null,
              },
            ],
          });
          return HttpResponse.json(currentSettings);
        }),
      );

      renderAppAt(['/studio/settings/llm']);

      const corrSelect = (await screen.findByLabelText('融合校正思考強度')) as HTMLSelectElement;
      const sumSelect = screen.getByLabelText('會議總結思考強度') as HTMLSelectElement;
      expect(corrSelect.value).toBe('');
      expect(sumSelect.value).toBe('');

      await user.selectOptions(corrSelect, 'none');
      await user.selectOptions(sumSelect, 'medium');

      // 更改草稿後按「測試模型」應帶入草稿的 reasoning_effort
      await user.click(screen.getByRole('button', { name: '測試模型' }));
      await waitFor(() => expect(lastTestBody).not.toBeNull());
      expect(lastTestBody!.reasoning_effort).toBe('none');
      expect(lastTestBody!.base_url).toBe('https://api.example.com/v1');

      // 儲存設定應寫入兩個 reasoning_effort 欄位
      await user.click(screen.getByRole('button', { name: '儲存設定' }));
      await waitFor(() => expect(lastPut).not.toBeNull());
      expect(lastPut!.providers![0].correction_reasoning_effort).toBe('none');
      expect(lastPut!.providers![0].summary_reasoning_effort).toBe('medium');

      // 修改全域隱私設定並儲存時，toPutProvider 應保留兩欄不被清空
      lastPut = null;
      await user.click(screen.getByRole('button', { name: '僅限本機' }));
      await user.click(screen.getByRole('button', { name: '儲存預設設定' }));
      await waitFor(() => expect(lastPut).not.toBeNull());
      expect(lastPut!.providers![0].correction_reasoning_effort).toBe('none');
      expect(lastPut!.providers![0].summary_reasoning_effort).toBe('medium');
    });
  });

  describe('流程設定頁 (/studio/settings/pipeline)', () => {
    it('以 effective_* 展開值為預設並僅送出使用者實際改過的欄位（PATCH 語意）；local-only 停用雲端選項', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              engines: null,
              timing_engine: null,
              diarization: null,
              engine_concurrency: null,
              language: null,
              domain: '資安',
              correction_llm: 'profile:lmstudio',
              summary_llm: null,
              no_summary: null,
              no_correction: null,
              docx: null,
              effective_engines: ['cohere', 'breeze', 'qwen3'],
              effective_timing_engine: 'cohere',
              effective_diarization: 'nemotron3',
              effective_engine_concurrency: 3,
              effective_language: 'zh',
              effective_no_summary: true,
              effective_no_correction: false,
              effective_docx: false,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              privacy: 'local-only',
              providers: [makeSettingsLlm().providers![0], makeCloudProvider()],
            }),
          ),
        ),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            makePipelineSettings({
              language: (capturedPut.language as string) ?? 'zh',
              docx: (capturedPut.docx as boolean) ?? false,
              domain: 'domain' in capturedPut ? (capturedPut.domain as string | null) : '資安',
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      expect(await screen.findByRole('heading', { name: '流程設定' })).toBeInTheDocument();

      // 預設顯示 effective_* 值
      const langSelect = screen.getByLabelText(/語言/) as HTMLSelectElement;
      expect(langSelect.value).toBe('zh');
      const docxCheckbox = screen.getByLabelText(/輸出 Word 文件/) as HTMLInputElement;
      expect(docxCheckbox.checked).toBe(false);

      // local-only 時 LLM 下拉選單的雲端選項 disabled
      const summarySelect = screen.getByLabelText('會議總結 LLM（summary_llm）');
      const cloudOpt = within(summarySelect).getByRole('option', {
        name: /litellm-cloud/,
      }) as HTMLOptionElement;
      expect(cloudOpt.disabled).toBe(true);

      // 只修改 language 與 docx
      await user.selectOptions(langSelect, 'en');
      await user.click(docxCheckbox);
      await user.click(screen.getByRole('button', { name: '儲存' }));

      await waitFor(() => expect(capturedPut).not.toBeNull());
      // PATCH 語意：只能包含改過的欄位，沒改的欄位絕對不能出現
      expect(capturedPut).toEqual({
        language: 'en',
        docx: true,
      });
    });

    it('內建預設下校正與總結以正向狀態顯示，操作後僅送出修改的反向旗標', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              no_summary: null,
              no_correction: null,
              effective_no_summary: true,
              effective_no_correction: false,
            }),
          ),
        ),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(makePipelineSettings());
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const correctionToggle = await screen.findByRole('checkbox', { name: /^校正/ });
      const summaryToggle = screen.getByRole('checkbox', { name: /^總結/ });
      expect(correctionToggle).toBeChecked();
      expect(summaryToggle).not.toBeChecked();
      expect(correctionToggle.closest('label')).toHaveTextContent('預設：開啟');
      expect(summaryToggle.closest('label')).toHaveTextContent('預設：關閉');

      await user.click(correctionToggle);
      await user.click(summaryToggle);
      await user.click(screen.getByRole('button', { name: '儲存' }));

      await waitFor(() => expect(capturedPut).not.toBeNull());
      expect(capturedPut).toEqual({ no_correction: true, no_summary: false });
    });

    it('明確設定沿用正向勾選方向且不顯示預設提示，反向操作仍僅送出 dirty 旗標', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              no_summary: false,
              no_correction: true,
              effective_no_summary: false,
              effective_no_correction: true,
            }),
          ),
        ),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(makePipelineSettings());
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const correctionToggle = await screen.findByRole('checkbox', { name: '校正' });
      const summaryToggle = screen.getByRole('checkbox', { name: '總結' });
      expect(correctionToggle).not.toBeChecked();
      expect(summaryToggle).toBeChecked();
      expect(correctionToggle.closest('label')).not.toHaveTextContent('預設：');
      expect(summaryToggle.closest('label')).not.toHaveTextContent('預設：');

      await user.click(correctionToggle);
      await user.click(summaryToggle);
      await user.click(screen.getByRole('button', { name: '儲存' }));

      await waitFor(() => expect(capturedPut).not.toBeNull());
      expect(capturedPut).toEqual({ no_correction: false, no_summary: true });
    });

    it('清空 domain 時送出 { domain: null }；PUT 回 409 時顯示手動修正警告且不重試', async () => {
      const user = userEvent.setup();
      let putCount = 0;
      let lastPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(makePipelineSettings({ domain: '資安' })),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          putCount += 1;
          lastPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            { detail: 'config.toml 無法解析' },
            { status: 409 },
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const domainSelect = await screen.findByLabelText('領域（預設詞庫）');
      await user.selectOptions(domainSelect, '');
      await user.click(screen.getByRole('button', { name: '儲存' }));

      await waitFor(() => expect(putCount).toBe(1));
      expect(lastPut).toEqual({ domain: null });

      const alert = await screen.findByRole('alert');
      expect(within(alert).getByText(/config\.toml 無法解析/)).toBeInTheDocument();
      expect(within(alert).getByText(/請手動修正設定檔後重新載入/)).toBeInTheDocument();
      expect(putCount).toBe(1);
    });

    it('correction_llm / summary_llm / domain 為 null 時顯示頂層 LLM 繼承與實際生效領域預設提示，並同步顯示空領域清單', async () => {
      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              domain: null,
              effective_domain: '半導體',
              correction_llm: null,
              summary_llm: null,
            }),
          ),
        ),
        http.get('/api/v1/glossary/domains', () =>
          HttpResponse.json(
            makeGlossaryDomainsResponse([
              makeGlossaryDomain({ name: '資安', is_default: false }),
              makeGlossaryDomain({ name: '半導體', is_default: true }),
              makeGlossaryDomain({
                name: '尚未建詞空領域',
                term_count: 0,
                active_term_count: 0,
                alias_count: 0,
                verified_alias_count: 0,
                is_default: false,
              }),
            ]),
          ),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(
            makeSettingsLlm({
              llm: 'profile:lmstudio',
              correction_llm: null,
              summary_llm: 'agy',
            }),
          ),
        ),
      );

      renderAppAt(['/studio/settings/pipeline']);

      expect(await screen.findByText('目前繼承系統預設：profile:lmstudio')).toBeInTheDocument();
      expect(screen.getByText('目前繼承系統預設：agy')).toBeInTheDocument();
      expect(screen.getByText('目前實際生效預設：半導體')).toBeInTheDocument();

      const domainSelect = screen.getByLabelText('領域（預設詞庫）') as HTMLSelectElement;
      expect(Array.from(domainSelect.options).map((o) => o.value)).toEqual([
        '',
        '資安',
        '半導體',
        '尚未建詞空領域',
      ]);
    });

    it('領域下拉選單聯集 stats.domains 遺留領域（即使尚未登記於 glossary_domains）與當前 form.domain', async () => {
      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              domain: '設定檔既有領域',
              effective_domain: '設定檔既有領域',
            }),
          ),
        ),
        http.get('/api/v1/glossary/domains', () =>
          HttpResponse.json(
            makeGlossaryDomainsResponse([makeGlossaryDomain({ name: '資安', is_default: false })]),
          ),
        ),
        http.get('/api/v1/glossary/stats', () =>
          HttpResponse.json(
            makeGlossaryStats({
              domains: ['資安', '遺留舊領域'],
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const domainSelect = (await screen.findByLabelText('領域（預設詞庫）')) as HTMLSelectElement;
      await waitFor(() => {
        expect(Array.from(domainSelect.options).map((o) => o.value)).toEqual([
          '',
          '資安',
          '遺留舊領域',
          '設定檔既有領域',
        ]);
      });
      expect(domainSelect.value).toBe('設定檔既有領域');
    });

    it('啟用說話者辨識勾選框與後端選單（含 pyannote-community-1）、停用送 none、重勾恢復前次選項並保留自訂值', async () => {
      const user = userEvent.setup();
      const putPayloads: Record<string, unknown>[] = [];
      let currentDiarization = 'nemotron3-cuda';

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              diarization: currentDiarization,
              effective_diarization: currentDiarization,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          putPayloads.push(body);
          if (typeof body.diarization === 'string') {
            currentDiarization = body.diarization;
          }
          return HttpResponse.json(
            makePipelineSettings({
              diarization: currentDiarization,
              effective_diarization: currentDiarization,
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const enableCheckbox = (await screen.findByLabelText('啟用說話者辨識')) as HTMLInputElement;
      const backendSelect = screen.getByLabelText(/說話者辨識後端/) as HTMLSelectElement;

      expect(enableCheckbox.checked).toBe(true);
      expect(backendSelect).toBeEnabled();
      expect(backendSelect.value).toBe('nemotron3-cuda');

      // 選單含 nemotron3、pyannote-community-1 與既有的自訂值 nemotron3-cuda，不含舊的 pyannote-3.1 或 none
      const optionValues = Array.from(backendSelect.options).map((o) => o.value);
      expect(optionValues).toContain('nemotron3');
      expect(optionValues).toContain('pyannote-community-1');
      expect(optionValues).toContain('nemotron3-cuda');
      expect(optionValues).not.toContain('pyannote-3.1');
      expect(optionValues).not.toContain('none');

      // 切換為 pyannote-community-1，再取消勾選 → 選單停用，儲存送出 { diarization: 'none' }
      await user.selectOptions(backendSelect, 'pyannote-community-1');
      expect(backendSelect.value).toBe('pyannote-community-1');

      await user.click(enableCheckbox);
      expect(enableCheckbox.checked).toBe(false);
      expect(backendSelect).toBeDisabled();

      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(putPayloads).toHaveLength(1));
      expect(putPayloads[0]).toEqual({ diarization: 'none' });

      // 重新勾選 → 恢復先前選取的 pyannote-community-1
      await user.click(enableCheckbox);
      expect(enableCheckbox.checked).toBe(true);
      expect(backendSelect).toBeEnabled();
      expect(backendSelect.value).toBe('pyannote-community-1');

      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(putPayloads).toHaveLength(2));
      expect(putPayloads[1]).toEqual({ diarization: 'pyannote-community-1' });
    });

    it('初始設定為 diarization=none 時取消勾選且停用選單，重新勾選預設恢復 nemotron3', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              diarization: 'none',
              effective_diarization: 'none',
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            makePipelineSettings({
              diarization: (capturedPut.diarization as string) ?? 'nemotron3',
              effective_diarization: (capturedPut.diarization as string) ?? 'nemotron3',
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const enableCheckbox = (await screen.findByLabelText('啟用說話者辨識')) as HTMLInputElement;
      const backendSelect = screen.getByLabelText(/說話者辨識後端/) as HTMLSelectElement;

      expect(enableCheckbox.checked).toBe(false);
      expect(backendSelect).toBeDisabled();

      await user.click(enableCheckbox);
      expect(enableCheckbox.checked).toBe(true);
      expect(backendSelect).toBeEnabled();
      expect(backendSelect.value).toBe('nemotron3');

      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(capturedPut).toEqual({ diarization: 'nemotron3' }));
    });

    it('各引擎語言覆寫選單：Cohere 不含 auto 並顯示不支援說明、跟隨全域預覽退回 zh、PATCH 送出與清除為 null', async () => {
      const user = userEvent.setup();
      const putPayloads: Record<string, unknown>[] = [];
      let currentEngineLanguages: Record<string, string> | null = { breeze: 'auto' };
      let currentLanguage = 'auto';

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              language: currentLanguage,
              effective_language: currentLanguage,
              engine_languages: currentEngineLanguages,
              effective_engine_languages: {
                cohere: currentEngineLanguages?.cohere ?? (currentLanguage === 'auto' ? 'zh' : currentLanguage),
                breeze: currentEngineLanguages?.breeze ?? currentLanguage,
                qwen3: currentEngineLanguages?.qwen3 ?? currentLanguage,
              },
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          const body = (await request.json()) as Record<string, unknown>;
          putPayloads.push(body);
          if (typeof body.language === 'string') {
            currentLanguage = body.language;
          }
          if ('engine_languages' in body) {
            if (body.engine_languages === null) {
              currentEngineLanguages = null;
            } else {
              const next: Record<string, string> = { ...(currentEngineLanguages ?? {}) };
              for (const [k, v] of Object.entries(body.engine_languages as Record<string, string | null>)) {
                if (v === null || v === '') {
                  delete next[k];
                } else {
                  next[k] = v;
                }
              }
              currentEngineLanguages = Object.keys(next).length > 0 ? next : null;
            }
          }
          return HttpResponse.json(
            makePipelineSettings({
              language: currentLanguage,
              effective_language: currentLanguage,
              engine_languages: currentEngineLanguages,
              effective_engine_languages: {
                cohere: currentEngineLanguages?.cohere ?? (currentLanguage === 'auto' ? 'zh' : currentLanguage),
                breeze: currentEngineLanguages?.breeze ?? currentLanguage,
                qwen3: currentEngineLanguages?.qwen3 ?? currentLanguage,
              },
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const cohereSelect = (await screen.findByLabelText('cohere 覆寫')) as HTMLSelectElement;
      const breezeSelect = screen.getByLabelText('breeze 覆寫') as HTMLSelectElement;
      const qwen3Select = screen.getByLabelText('qwen3 覆寫') as HTMLSelectElement;

      // 初始值：breeze=auto，cohere/qwen3 跟隨全域（''）
      expect(cohereSelect.value).toBe('');
      expect(breezeSelect.value).toBe('auto');
      expect(qwen3Select.value).toBe('');

      // Cohere 不提供 auto 選項且顯示提示，跟隨全域於全域為 auto 時顯示退回 zh
      const cohereOpts = Array.from(cohereSelect.options).map((o) => o.value);
      expect(cohereOpts).toEqual(['', 'zh', 'en', 'ja']);
      expect(cohereSelect.options[0].textContent).toContain('zh');
      expect(screen.getByText(/Cohere 不支援自動偵測/)).toBeInTheDocument();

      // Breeze 與 Qwen3 提供 auto 選項，跟隨全域顯示目前全域值 auto
      const breezeOpts = Array.from(breezeSelect.options).map((o) => o.value);
      const qwen3Opts = Array.from(qwen3Select.options).map((o) => o.value);
      expect(breezeOpts).toEqual(['', 'zh', 'en', 'ja', 'auto']);
      expect(qwen3Opts).toEqual(['', 'zh', 'en', 'ja', 'auto']);
      expect(qwen3Select.options[0].textContent).toContain('auto');

      // 1. 只修改 qwen3 為 ja → PATCH 僅送出 { engine_languages: { qwen3: 'ja' } }
      await user.selectOptions(qwen3Select, 'ja');
      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(putPayloads).toHaveLength(1));
      expect(putPayloads[0]).toEqual({ engine_languages: { qwen3: 'ja' } });

      // 2. 將 breeze 改回跟隨全域（''）→ PATCH 送出 { engine_languages: { breeze: null } }
      await user.selectOptions(breezeSelect, '');
      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(putPayloads).toHaveLength(2));
      expect(putPayloads[1]).toEqual({ engine_languages: { breeze: null } });
    });

    it('流程設定頁顯示「啟用自動聲紋辨識」開關與「前往聲紋管理 →」連結，切換後僅送出 voiceprint_enabled', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;

      server.use(
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(
            makePipelineSettings({
              voiceprint_enabled: null,
              effective_voiceprint_enabled: true,
            }),
          ),
        ),
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            makePipelineSettings({
              voiceprint_enabled: Boolean(capturedPut.voiceprint_enabled),
              effective_voiceprint_enabled: Boolean(capturedPut.voiceprint_enabled),
            }),
          );
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);

      const vpCheckbox = (await screen.findByLabelText(/啟用自動聲紋辨識/)) as HTMLInputElement;
      expect(vpCheckbox.checked).toBe(true);
      expect(screen.getByRole('link', { name: '前往聲紋管理 →' })).toHaveAttribute(
        'href',
        '/studio/voiceprints',
      );

      await user.click(vpCheckbox);
      expect(vpCheckbox.checked).toBe(false);

      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(capturedPut).toEqual({ voiceprint_enabled: false }));
    });

    it('動態混搭雲端 ASR、連動計時與語言覆寫並提示比例時間分配', async () => {
      const user = userEvent.setup();
      let capturedPut: Record<string, unknown> | null = null;
      const providers: Schemas['AsrProviderOut'][] = [
        {
          name: 'gemini-t1', kind: 'gemini-transcribe', model: 'gemini-transcribe-1',
          effective_locality: 'cloud', locality: null, supports_word_timestamps: true,
          whole_audio: true, has_api_key: true, api_key_masked: 'key-…', api_key_env: null,
          auth_mode: 'ai-studio', base_url: null, project: null, location: null,
          max_upload_mb: 24, timeout_sec: 120, mode: 'verbatim',
        },
        {
          name: 'openai-w1', kind: 'openai-audio-compat', model: 'whisper-1',
          effective_locality: 'cloud', locality: 'cloud', supports_word_timestamps: false,
          whole_audio: false, has_api_key: true, api_key_masked: 'key-…', api_key_env: null,
          auth_mode: 'ai-studio', base_url: 'https://api.openai.com/v1', project: null, location: null,
          max_upload_mb: 24, timeout_sec: 120, mode: 'verbatim',
        },
      ];
      server.use(
        http.get('/api/v1/settings/asr', () =>
          HttpResponse.json(makeSettingsAsr({ privacy: 'allow-cloud', providers })),
        ),
        http.get('/api/v1/settings/llm', () =>
          HttpResponse.json(makeSettingsLlm({ privacy: 'allow-cloud' })),
        ),
        http.put('/api/v1/settings/pipeline', async ({ request }) => {
          capturedPut = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(makePipelineSettings(capturedPut));
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);
      const gemini = await screen.findByRole('checkbox', { name: '啟用 asr:gemini-t1 引擎' });
      expect(screen.getByRole('link', { name: '管理 ASR 引擎' })).toHaveAttribute(
        'href', '/studio/settings/asr',
      );
      await user.click(gemini);
      for (const engine of ['cohere', 'breeze', 'qwen3']) {
        await user.click(screen.getByRole('checkbox', { name: `啟用 ${engine} 引擎` }));
      }
      await user.selectOptions(screen.getByLabelText('asr:gemini-t1 覆寫'), 'auto');
      await user.click(screen.getByRole('checkbox', { name: '啟用 asr:openai-w1 引擎' }));
      await user.selectOptions(screen.getByLabelText('計時引擎'), 'asr:openai-w1');
      expect(screen.getByText(/字幕將自動改用段落比例時間分配/)).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: '儲存' }));
      await waitFor(() => expect(capturedPut).not.toBeNull());
      expect(capturedPut).toEqual({
        engines: ['asr:gemini-t1', 'asr:openai-w1'],
        timing_engine: 'asr:openai-w1',
        engine_languages: { 'asr:gemini-t1': 'auto' },
      });
    });

    it('全域 local-only 阻擋含雲端 ASR 的預設儲存', async () => {
      const user = userEvent.setup();
      let putCount = 0;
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
        http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm({ privacy: 'local-only' }))),
        http.get('/api/v1/settings/pipeline', () =>
          HttpResponse.json(makePipelineSettings({
            engines: ['asr:gemini-t1'], effective_engines: ['asr:gemini-t1'],
            timing_engine: 'asr:gemini-t1', effective_timing_engine: 'asr:gemini-t1',
          })),
        ),
        http.put('/api/v1/settings/pipeline', () => {
          putCount += 1;
          return HttpResponse.json(makePipelineSettings());
        }),
      );

      renderAppAt(['/studio/settings/pipeline']);
      await user.selectOptions(await screen.findByLabelText(/^語言/), 'en');
      await user.click(screen.getByRole('button', { name: '儲存' }));
      expect(await screen.findByRole('alert')).toHaveTextContent(/僅限本機.*asr:gemini-t1/);
      expect(putCount).toBe(0);
    });
  });

  describe('系統狀態頁 (/studio/system)', () => {
    it('完整顯示系統各項狀態，並從 spec 抽出設定檔名稱呼叫 stop / warmup 與自動輪詢', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });

      let statusCallCount = 0;
      let currentState: 'stopped' | 'loading' | 'ready' = 'stopped';
      const calledUrls: string[] = [];

      const buildStatus = (): Schemas['SystemStatusResponse'] =>
        makeSystemStatus({
          ready: currentState === 'loading' ? 'yellow' : 'green',
          reasons:
            currentState === 'loading'
              ? ['LLM correction_llm 正在載入模型']
              : [],
          platform: {
            is_macos: true,
            mac_extras_ok: false,
            missing: ['qwen3-asr-mlx'],
            os_platform: 'darwin',
            accelerator: 'mac',
            local_asr_ready: false,
          },
          engines: [
            { name: 'cohere', importable: true, model_cached: true },
            { name: 'breeze', importable: true, model_cached: false },
          ],
          diarization: {
            name: 'nemotron3',
            importable: true,
            model_cached: true,
          },
          glossary: {
            configured: true,
            ok: true,
            domain: '資安',
            term_count: 256,
            error: null,
          },
          queue: {
            queued: 0,
            running_job_id: null,
            cancelling: 0,
          },
          disk: { free_bytes: 200 * 1024 * 1024 * 1024 },
          memory: {
            total_bytes: 128 * 1024 * 1024 * 1024,
            used_bytes: 64 * 1024 * 1024 * 1024,
          },
          llm: [
            {
              name: 'correction_llm',
              spec: 'profile:qwen4',
              kind: 'llama-server',
              locality: 'local',
              state: currentState,
              model_path: '/models/qwen4.gguf',
              port: currentState === 'ready' ? 51234 : null,
              rss_mb: currentState === 'ready' ? 16384 : null,
              idle_remaining_sec: currentState === 'ready' ? 580 : null,
            },
          ],
        });

      server.use(
        http.get('/api/v1/system/status', () => {
          statusCallCount += 1;
          return HttpResponse.json(buildStatus());
        }),
        http.post('/api/v1/system/llm/:name/warmup', ({ params }) => {
          calledUrls.push(`warmup:${String(params.name)}`);
          currentState = 'loading';
          return HttpResponse.json(
            { name: String(params.name), state: 'loading', ok: true },
            { status: 202 },
          );
        }),
        http.post('/api/v1/system/llm/:name/stop', ({ params }) => {
          calledUrls.push(`stop:${String(params.name)}`);
          currentState = 'stopped';
          return HttpResponse.json({
            name: String(params.name),
            state: 'stopped',
            ok: true,
          });
        }),
      );

      renderAppAt(['/studio/system']);

      expect(await screen.findByRole('heading', { name: '系統狀態' })).toBeInTheDocument();
      // 驗證完整顯示各區塊
      expect(screen.getByText(/缺少元件：qwen3-asr-mlx/)).toBeInTheDocument();
      expect(screen.getByText('cohere')).toBeInTheDocument();
      expect(screen.getByText('尚未快取')).toBeInTheDocument();
      expect(screen.getByText('nemotron3')).toBeInTheDocument();
      expect(screen.getByText('256 個標準詞')).toBeInTheDocument();
      expect(screen.getByText('200 GB')).toBeInTheDocument();
      expect(screen.getByText('64.0 GB / 128 GB')).toBeInTheDocument();

      // 停止狀態時，「立即關閉」應停用，「預先載入」可用
      const stopBtn = screen.getByRole('button', { name: '立即關閉' });
      const warmupBtn = screen.getByRole('button', { name: '預先載入' });
      expect(stopBtn).toBeDisabled();
      expect(warmupBtn).toBeEnabled();

      // 點「預先載入」：必須抽出 qwen4（非 correction_llm），並開始輪詢
      await user.click(warmupBtn);
      await waitFor(() => expect(calledUrls).toContain('warmup:qwen4'));
      expect(await screen.findByText('載入中')).toBeInTheDocument();

      // 後端進入 ready，下一次輪詢取得 ready 後應停止輪詢
      currentState = 'ready';
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });

      expect((await screen.findAllByText('就緒')).length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText('51234')).toBeInTheDocument();
      expect(screen.getByText('9:40 後關閉')).toBeInTheDocument();

      const settledCount = statusCallCount;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      // 模型已就緒且無排隊任務 → 輪詢應已停止
      expect(statusCallCount).toBe(settledCount);

      // 點「立即關閉」：呼叫 /system/llm/qwen4/stop
      await user.click(screen.getByRole('button', { name: '立即關閉' }));
      await waitFor(() => expect(calledUrls).toContain('stop:qwen4'));
      expect(await screen.findByText('未啟動')).toBeInTheDocument();
    });

    it('佇列有排隊或執行中任務時啟動輪詢，排隊清空後自動停止', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      let calls = 0;
      let queueActive = true;

      server.use(
        http.get('/api/v1/system/status', () => {
          calls += 1;
          return HttpResponse.json(
            makeSystemStatus({
              ready: queueActive ? 'yellow' : 'green',
              reasons: queueActive ? ['任務 job-999 正在執行中'] : [],
              queue: queueActive
                ? { queued: 1, running_job_id: 'job-999', cancelling: 0 }
                : { queued: 0, running_job_id: null, cancelling: 0 },
              llm: [],
            }),
          );
        }),
      );

      renderAppAt(['/studio/system']);

      expect(await screen.findByText('job-999')).toBeInTheDocument();
      const afterInit = calls;

      // 輪詢觸發
      queueActive = false;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });

      await waitFor(() => expect(screen.getByText('目前無執行中任務')).toBeInTheDocument());
      const settledCalls = calls;
      expect(settledCalls).toBeGreaterThan(afterInit);

      // 任務結束後停止輪詢
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      expect(calls).toBe(settledCalls);
    });

    it('佇列有 cancelling（含 summarize: 總結任務）時顯示停止中數量、正確導向詳情並持續輪詢', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      let cancellingActive = true;

      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(
            makeSystemStatus({
              ready: cancellingActive ? 'yellow' : 'green',
              reasons: cancellingActive ? ['任務 summarize:job-sum-9 正在停止中'] : [],
              queue: cancellingActive
                ? { queued: 0, running_job_id: 'summarize:job-sum-9', cancelling: 1 }
                : { queued: 0, running_job_id: null, cancelling: 0 },
              llm: [],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/system']);

      const jobLink = await screen.findByRole('link', { name: 'summarize:job-sum-9' });
      expect(jobLink).toHaveAttribute('href', '/studio/jobs/job-sum-9');
      expect(screen.getByText(/停止中 1/)).toBeInTheDocument();

      cancellingActive = false;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });

      await waitFor(() => expect(screen.getByText('目前無執行中任務')).toBeInTheDocument());
    });

    it('ready 為 red 且詞庫連線失敗時顯示錯誤訊息與原因清單', async () => {
      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(
            makeSystemStatus({
              ready: 'red',
              reasons: ['詞庫已設定但無法連線：connection refused'],
              glossary: {
                configured: true,
                ok: false,
                domain: '資安',
                term_count: null,
                error: 'connection refused',
              },
              llm: [],
            }),
          ),
        ),
      );

      renderAppAt(['/studio/system']);

      expect(await screen.findByText('部分必要元件未就緒，請檢視下方原因')).toBeInTheDocument();
      expect(screen.getByText('詞庫已設定但無法連線：connection refused')).toBeInTheDocument();
      expect(screen.getByText('連線異常')).toBeInTheDocument();
      expect(screen.getByText('connection refused')).toBeInTheDocument();
    });

    it('diarization 為 none 時以中性色顯示「已停用（靜音切分）」', async () => {
      server.use(
        http.get('/api/v1/system/status', () =>
          HttpResponse.json(
            makeSystemStatus({
              ready: 'green',
              diarization: {
                name: 'none',
                importable: true,
                model_cached: true,
              },
            }),
          ),
        ),
      );

      renderAppAt(['/studio/system']);

      const diarCard = await screen.findByRole('region', { name: '說話者辨識' });
      expect(within(diarCard).getByText('none')).toBeInTheDocument();
      const statusEl = within(diarCard).getByText('已停用（靜音切分）');
      expect(statusEl).toBeInTheDocument();
      expect(statusEl.className).toContain('text-text-muted');
      expect(within(diarCard).queryByText('就緒')).not.toBeInTheDocument();
    });
  });
});
