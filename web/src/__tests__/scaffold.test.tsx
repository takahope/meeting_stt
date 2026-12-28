import { act, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { API_KEY_STORAGE_KEY, apiRequest } from '../api/client';
import { POLL_HIDDEN_MS, POLL_VISIBLE_MS, useSmartPollInterval } from '../hooks/useSmartPoll';
import { server } from '../test/msw';
import { renderAppAt } from '../test/render';

describe('Ticket 32 前端骨架', () => {
  it('一鍵首頁無側欄並顯示狀態燈與工作台入口；進入 /studio 顯示可收合側欄與回到一鍵首頁', async () => {
    const user = userEvent.setup();
    renderAppAt(['/']);

    expect(await screen.findByText('可以開始')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '工作台' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: '工作台導覽' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('link', { name: '工作台' }));

    const nav = await screen.findByRole('navigation', { name: '工作台導覽' });
    expect(nav).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '← 回到一鍵首頁' })).toBeInTheDocument();

    // 與設計稿一致：預設為收合的 52px 圖示列，導覽項目仍有可存取名稱
    const sidebar = nav.closest('aside');
    expect(sidebar).toHaveAttribute('data-collapsed', 'true');
    expect(within(nav).getByRole('link', { name: '任務' })).toBeInTheDocument();
    // 底部系統狀態燈連到系統狀態頁
    expect(await screen.findByRole('link', { name: /系統狀態：/ })).toHaveAttribute(
      'href',
      '/studio/system',
    );

    await user.click(screen.getByRole('button', { name: '展開側欄' }));
    expect(sidebar).toHaveAttribute('data-collapsed', 'false');
    expect(window.localStorage.getItem('studio-sidebar-collapsed')).toBe('false');
  });

  it('收到 HTTP 401 時彈出 SERVICE_API_KEY 對話框，儲存後以 Bearer 送出並重試查詢', async () => {
    const user = userEvent.setup();
    server.use(
      http.get('/api/v1/system/status', ({ request }) => {
        const auth = request.headers.get('authorization');
        if (auth !== 'Bearer secret-token-123') {
          return HttpResponse.json({ detail: '未授權' }, { status: 401 });
        }
        return HttpResponse.json({
          ready: 'green',
          reasons: [],
          platform: { is_macos: true, mac_extras_ok: true, missing: [] },
          engines: [],
          diarization: { name: 'nemotron3', importable: true, model_cached: true },
          llm: [],
          glossary: { configured: true, ok: true, domain: '資安', term_count: 0, error: null },
          queue: { queued: 0, running_job_id: null },
          disk: { free_bytes: 1000 },
          memory: { total_bytes: 1000, used_bytes: 500 },
        });
      }),
    );

    renderAppAt(['/']);

    expect(await screen.findByText('需要服務存取金鑰')).toBeInTheDocument();
    const input = screen.getByLabelText('SERVICE_API_KEY');
    await user.type(input, 'secret-token-123');
    await user.click(screen.getByRole('button', { name: '儲存並重試' }));

    expect(window.localStorage.getItem(API_KEY_STORAGE_KEY)).toBe('secret-token-123');
    await waitFor(() => {
      expect(screen.getByText('可以開始')).toBeInTheDocument();
    });
  });

  it('API 錯誤時在 toast 顯示後端回傳的繁體中文 detail', async () => {
    server.use(
      http.get('/api/v1/system/status', () =>
        HttpResponse.json({ detail: '磁碟空間不足，無法檢查狀態' }, { status: 500 }),
      ),
    );

    renderAppAt(['/']);

    expect(await screen.findByText('磁碟空間不足，無法檢查狀態')).toBeInTheDocument();
  });

  it('silentStatuses 可抑制全域 toast，交由頁面自行處理', async () => {
    server.use(
      http.put('/api/v1/settings/llm', () =>
        HttpResponse.json({ detail: '設定檔格式錯誤' }, { status: 409 }),
      ),
    );

    renderAppAt(['/studio']);
    await expect(
      apiRequest('/api/v1/settings/llm', {
        method: 'PUT',
        body: { providers: [] },
        silentStatuses: [409],
      }),
    ).rejects.toThrow('設定檔格式錯誤');

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('useSmartPollInterval 依進行狀態與 document.hidden 切換 2 秒 / 10 秒 / 停止', () => {
    let hiddenFlag = false;
    Object.defineProperty(document, 'hidden', {
      configurable: true,
      get: () => hiddenFlag,
    });

    const { result, rerender } = renderHook(({ active }) => useSmartPollInterval(active), {
      initialProps: { active: true },
    });

    expect(result.current).toBe(POLL_VISIBLE_MS);

    act(() => {
      hiddenFlag = true;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(result.current).toBe(POLL_HIDDEN_MS);

    act(() => {
      hiddenFlag = false;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(result.current).toBe(POLL_VISIBLE_MS);

    rerender({ active: false });
    expect(result.current).toBe(false);
  });
});

it('關於頁顯示本版授權並提供離線文件入口', async () => {
  server.use(http.get('/licenses/index.json', () => HttpResponse.json({
    version: '1.2.3', files: [{ file: 'frontend.txt', title: '網頁套件與字型' }],
  })));
  renderAppAt(['/studio/about']);
  expect(await screen.findByText('v1.2.3')).toBeVisible();
  expect(screen.getByRole('link', {name: /網頁套件與字型/})).toHaveAttribute('href', '/licenses/frontend.txt');
  expect(screen.getByText(/2026 takahope/)).toBeVisible();
});
