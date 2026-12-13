import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import type { Schemas } from '../../../api/client';
import { makeJob } from '../../../test/factories';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

const JOB_ID = 'job-demo-001';
const DRAFT_KEY = `review-draft:${JOB_ID}`;

function makeSegmentsResponse(
  overrides: Partial<Schemas['JobSegmentsResponse']> = {},
): Schemas['JobSegmentsResponse'] {
  return {
    job_id: JOB_ID,
    segments: [
      {
        segment_id: 1,
        start: 252,
        end: 285,
        speaker: 'SPEAKER_01',
        display_name: '資安組 林工程師',
        engine_texts: {
          cohere: '各位早，今天資安週會報告零新任架構進度。',
          breeze: '各位早，今天資安週會報告零信任架構進度。',
          qwen3: '各位早，今天資安週會報告零新任與 EDR 進度。',
        },
        llm_corrected_text: '各位早，今天資安週會報告零信任架構進度。',
        applied_corrections: [
          {
            wrong_span: '零新任',
            corrected_span: '零信任',
            correction_source: 'glossary',
            confidence: 0.92,
          },
        ],
      },
      {
        segment_id: 2,
        start: 288,
        end: 319,
        speaker: 'SPEAKER_02',
        display_name: null,
        engine_texts: {
          cohere: 'VPN 雙因素認證下週一上線。',
          breeze: 'VPN 雙因素認證下週二上線。',
        },
        llm_corrected_text: null,
        applied_corrections: [],
      },
      {
        segment_id: 3,
        start: 320,
        end: 350,
        speaker: 'SPEAKER_00',
        display_name: '主持人',
        engine_texts: {
          cohere: '請法遵稽核單位確認紀錄匯出。',
        },
        llm_corrected_text: '請法遵稽核單位確認紀錄匯出。',
        applied_corrections: [],
      },
    ],
    ...overrides,
  };
}

function setupReviewHandlers(
  segmentsData: Schemas['JobSegmentsResponse'] = makeSegmentsResponse(),
  jobData: Schemas['JobOut'] = makeJob({ job_id: JOB_ID, title: '資安週會' }),
) {
  server.use(
    http.get(`/api/v1/jobs/${JOB_ID}`, () => HttpResponse.json(jobData)),
    http.get(`/api/v1/jobs/${JOB_ID}/segments`, () => HttpResponse.json(segmentsData)),
  );
}

describe('Ticket 34 逐段審閱與定稿 (/studio/jobs/:id/review)', () => {
  it('呈現三欄資料、時間與說話者優先序、引擎 diffChars 差異標示，並支援帶入整段與片段', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    // 頁首標題與任務詳情連結
    expect(await screen.findByRole('heading', { name: /資安週會/ })).toBeInTheDocument();
    const detailLink = screen.getByRole('link', { name: /任務詳情/ });
    expect(detailLink).toHaveAttribute('href', `/studio/jobs/${JOB_ID}`);

    // 左欄：段落清單顯示時間區間、display_name 優先於 speaker、校正筆數
    const listSection = screen.getByRole('region', { name: '段落清單' });
    expect(within(listSection).getByText('04:12–04:45')).toBeInTheDocument();
    expect(within(listSection).getByText('資安組 林工程師')).toBeInTheDocument();
    expect(within(listSection).getByText('1 處校正')).toBeInTheDocument();
    expect(within(listSection).getByText('04:48–05:19')).toBeInTheDocument();
    expect(within(listSection).getByText('SPEAKER_02')).toBeInTheDocument();

    // 中欄：預設帶入 llm_corrected_text
    const editor = screen.getByLabelText('定稿編輯內容') as HTMLTextAreaElement;
    expect(editor.value).toBe('各位早，今天資安週會報告零信任架構進度。');

    // 右欄：各引擎原文與 diffChars 標示（cohere 有「零新任」del 與「零信任」add）
    const diffSection = screen.getByRole('region', { name: '引擎原文對照' });
    expect(within(diffSection).getByText('cohere')).toBeInTheDocument();
    expect(within(diffSection).getByText('breeze')).toBeInTheDocument();
    expect(within(diffSection).getByText('qwen3')).toBeInTheDocument();

    const cohereCard = within(diffSection).getByTestId('engine-card-cohere');
    expect(cohereCard.querySelector('.bg-diff-del-bg.text-diff-del-text')).toHaveTextContent('新');
    expect(cohereCard.querySelector('.bg-diff-add-bg.text-diff-add-text')).toHaveTextContent('信');

    // 點擊「帶入整段」將 qwen3 全文帶入定稿區
    const qwenCard = within(diffSection).getByTestId('engine-card-qwen3');
    await user.click(within(qwenCard).getByRole('button', { name: '帶入整段' }));
    expect(editor.value).toBe('各位早，今天資安週會報告零新任與 EDR 進度。');

    // 還原此段
    await user.click(screen.getByRole('button', { name: '還原此段' }));
    expect(editor.value).toBe('各位早，今天資安週會報告零信任架構進度。');

    // 透過片段範圍選取並取代定稿選取區
    await user.click(within(qwenCard).getByRole('button', { name: '範圍選取' }));
    const startInput = within(qwenCard).getByLabelText('起始字元');
    const endInput = within(qwenCard).getByLabelText('結束字元');
    await user.clear(startInput);
    await user.type(startInput, '17');
    await user.clear(endInput);
    await user.type(endInput, '20');
    // 預覽確認擷取到 "EDR"
    expect(within(qwenCard).getByTestId('snippet-preview')).toHaveTextContent('EDR');
    // 選取中欄定稿「零信任」範圍（位置 12..15）後點擊帶入選取片段
    editor.focus();
    editor.setSelectionRange(12, 15);
    await user.click(within(qwenCard).getByRole('button', { name: '帶入選取片段' }));
    expect(editor.value).toBe('各位早，今天資安週會報告EDR架構進度。');

    // 切換到第 2 段（llm_corrected_text 為 null → 取第一個非空 engine_texts）
    await user.click(within(listSection).getByRole('button', { name: /#2/ }));
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');
  });

  it('校正標記以琥珀底色標示，滑過或聚焦時顯示 tooltip（原文、來源、信心）', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const markBtn = await screen.findByRole('button', { name: '校正標記：零信任' });
    expect(markBtn).toHaveClass('bg-amber-bg', 'border-b-2', 'border-amber-line', 'text-amber-text');

    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();

    await user.hover(markBtn);
    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip).toHaveTextContent('零新任');
    expect(tooltip).toHaveTextContent('零信任');
    expect(tooltip).toHaveTextContent('glossary');
    expect(tooltip).toHaveTextContent('0.92');

    await user.unhover(markBtn);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();

    // 鍵盤聚焦時同樣顯示 tooltip，按 Escape 關閉
    act(() => {
      markBtn.focus();
    });
    expect(await screen.findByRole('tooltip')).toHaveTextContent('glossary');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
  });

  it('localStorage 草稿保存、頁首統計、重整還原與伺服器版本衝突處理', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();

    const firstRender = renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const editor = (await screen.findByLabelText('定稿編輯內容')) as HTMLTextAreaElement;

    // 編輯第 1 段並勾選第 2 段完成
    await user.clear(editor);
    await user.type(editor, '各位早，這是人工修訂後的第 1 段。');

    const listSection = screen.getByRole('region', { name: '段落清單' });
    const doneCheckbox2 = within(listSection).getByRole('checkbox', { name: '標記第 2 段為已完成' });
    await user.click(doneCheckbox2);

    // 頁首顯示「已修改 1 段」「已完成 1/N 段」
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已修改 1 段');
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已完成 1');

    // localStorage 已保存草稿與 baseline
    const savedRaw = window.localStorage.getItem(DRAFT_KEY);
    expect(savedRaw).not.toBeNull();
    const saved = JSON.parse(savedRaw!);
    expect(saved.edits['1']).toBe('各位早，這是人工修訂後的第 1 段。');
    expect(saved.doneIds).toContain('2');
    expect(saved.baseline['1']).toBe('各位早，今天資安週會報告零信任架構進度。');

    // 模擬重新整理：卸載後重新掛載（伺服器未變更）
    firstRender.unmount();
    const secondRender = renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const restoredEditor = (await screen.findByLabelText('定稿編輯內容')) as HTMLTextAreaElement;
    expect(restoredEditor.value).toBe('各位早，這是人工修訂後的第 1 段。');
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已修改 1 段');
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已完成 1');

    // 模擬伺服器 llm_corrected_text 更新 → 偵測衝突並提供「保留草稿」或「採用伺服器新版」
    secondRender.unmount();
    const updatedSegments = makeSegmentsResponse({
      segments: makeSegmentsResponse().segments.map((seg) =>
        seg.segment_id === 1
          ? { ...seg, llm_corrected_text: '伺服器重新校正後的第 1 段文字。' }
          : seg,
      ),
    });
    setupReviewHandlers(updatedSegments);

    const thirdRender = renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    expect(await screen.findByText(/草稿衝突|伺服器.*已更新/)).toBeInTheDocument();

    // 選擇「保留草稿」
    await user.click(screen.getByRole('button', { name: '保留草稿' }));
    expect((screen.getByLabelText('定稿編輯內容') as HTMLTextAreaElement).value).toBe(
      '各位早，這是人工修訂後的第 1 段。',
    );

    // 再次製造衝突並選擇「採用伺服器新版」
    thirdRender.unmount();
    const updatedAgain = makeSegmentsResponse({
      segments: makeSegmentsResponse().segments.map((seg) =>
        seg.segment_id === 1
          ? { ...seg, llm_corrected_text: '伺服器最新版第 1 段文字。' }
          : seg,
      ),
    });
    setupReviewHandlers(updatedAgain);

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    expect(await screen.findByText(/草稿衝突|伺服器.*已更新/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '採用伺服器新版' }));

    expect((screen.getByLabelText('定稿編輯內容') as HTMLTextAreaElement).value).toBe(
      '伺服器最新版第 1 段文字。',
    );
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已修改 0 段');
  });

  it('只送出有改動的段落至 PUT /final、防連點、清除草稿並顯示學習與 re_exported_kinds 結果', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();

    let capturedBody: unknown = null;
    let putCallCount = 0;
    let resolvePut: (() => void) | null = null;

    server.use(
      http.put(`/api/v1/jobs/${JOB_ID}/final`, async ({ request }) => {
        putCallCount += 1;
        capturedBody = await request.json();
        await new Promise<void>((resolve) => {
          resolvePut = resolve;
        });
        const response: Schemas['PutJobFinalResponse'] = {
          job_id: JOB_ID,
          exit_code: 0,
          transcript_path: '/tmp/out/sec_weekly_transcript.md',
          added_aliases: [
            {
              term_id: 12,
              canonical_term: '雙因素認證',
              alias_text: '雙因素驗證',
              action: 'added',
              is_new_term: false,
            },
          ],
          new_terms: ['EDR'],
          skipped: [
            {
              wrong_span: '週一',
              corrected_span: '週三',
              reason: '非專有名詞',
            },
          ],
          re_exported_kinds: ['transcript', 'srt'],
          warnings: ['docx 尚未開啟因此未產生'],
        };
        return HttpResponse.json(response);
      }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const submitBtn = await screen.findByRole('button', { name: '送出定稿' });
    // 未改動任何段落時停用送出
    expect(submitBtn).toBeDisabled();

    // 切換到第 2 段並只修改第 2 段
    const listSection = screen.getByRole('region', { name: '段落清單' });
    await user.click(within(listSection).getByRole('button', { name: /#2/ }));
    const editor = screen.getByLabelText('定稿編輯內容') as HTMLTextAreaElement;
    await user.clear(editor);
    await user.type(editor, 'VPN 雙因素認證改於下週三上線。');

    expect(submitBtn).toBeEnabled();

    // 連點測試：第一次送出後按鈕變為 disabled，只發出 1 次 PUT
    await user.click(submitBtn);
    await waitFor(() => {
      expect(putCallCount).toBe(1);
    });
    expect(screen.getByRole('button', { name: /送出中/ })).toBeDisabled();

    // 完成 PUT 回應
    resolvePut!();

    // 驗證 request JSON keys 與內容（只送有改動的 segment_id = "2"）
    expect(capturedBody).toEqual({
      segments: {
        '2': 'VPN 雙因素認證改於下週三上線。',
      },
    });
    expect(Object.keys(capturedBody as Record<string, unknown>)).toEqual(['segments']);

    // 成功後清除 localStorage 草稿
    await waitFor(() => {
      expect(window.localStorage.getItem(DRAFT_KEY)).toBeNull();
    });

    // 結果 Modal 顯示學習結果、re_exported_kinds、warnings 與前往待審詞庫連結
    const resultDialog = await screen.findByRole('dialog');
    expect(within(resultDialog).getByText('雙因素認證')).toBeInTheDocument();
    expect(within(resultDialog).getByText('雙因素驗證')).toBeInTheDocument();
    expect(within(resultDialog).getByText('EDR')).toBeInTheDocument();
    expect(within(resultDialog).getByText(/非專有名詞/)).toBeInTheDocument();
    expect(within(resultDialog).getByText(/逐字稿.*\(transcript\)/)).toBeInTheDocument();
    expect(within(resultDialog).getByText(/字幕.*\(srt\)/)).toBeInTheDocument();
    expect(within(resultDialog).getByText('docx 尚未開啟因此未產生')).toBeInTheDocument();

    const pendingLink = within(resultDialog).getByRole('link', { name: /待審/ });
    expect(pendingLink).toHaveAttribute('href', '/studio/glossary?tab=pending');
  });

  it('定稿成功後同一份內容不可重複送出（避免軌道 B 重複學習），再次修改後才可送出', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();
    let putCallCount = 0;
    server.use(
      http.put(`/api/v1/jobs/${JOB_ID}/final`, () => {
        putCallCount += 1;
        const response: Schemas['PutJobFinalResponse'] = {
          job_id: JOB_ID,
          exit_code: 0,
          transcript_path: '/tmp/out/sec_weekly_transcript.md',
          added_aliases: [],
          new_terms: [],
          skipped: [],
          re_exported_kinds: ['transcript', 'srt'],
          warnings: [],
        };
        return HttpResponse.json(response);
      }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const editor = (await screen.findByLabelText('定稿編輯內容')) as HTMLTextAreaElement;
    await user.clear(editor);
    await user.type(editor, '人工修訂第 1 段。');

    const submitBtn = screen.getByRole('button', { name: '送出定稿' });
    await user.click(submitBtn);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: '繼續檢視' }));

    expect(putCallCount).toBe(1);
    expect(screen.getByRole('button', { name: '送出定稿' })).toBeDisabled();

    await user.type(editor, '補充');
    expect(screen.getByRole('button', { name: '送出定稿' })).toBeEnabled();
  });

  it('任務沒有 LLM 校正稿時停用送出定稿並說明原因', async () => {
    const user = userEvent.setup();
    setupReviewHandlers(
      makeSegmentsResponse({
        segments: makeSegmentsResponse().segments.map((seg) => ({
          ...seg,
          llm_corrected_text: null,
          applied_corrections: [],
        })),
      }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const editor = (await screen.findByLabelText('定稿編輯內容')) as HTMLTextAreaElement;
    await user.clear(editor);
    await user.type(editor, '人工修訂第 1 段。');

    expect(screen.getByRole('button', { name: '送出定稿' })).toBeDisabled();
    expect(screen.getByText(/沒有 LLM 校正稿/)).toBeInTheDocument();
  });

  it('支援快捷鍵 J / K / ⌘↵ / ?，且輸入框內不觸發 J / K', async () => {
    const user = userEvent.setup();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editor = (await screen.findByLabelText('定稿編輯內容')) as HTMLTextAreaElement;
    expect(editor.value).toBe('各位早，今天資安週會報告零信任架構進度。');

    // 焦點不在輸入框時：J 下一段、K 上一段
    await user.keyboard('j');
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');

    await user.keyboard('k');
    expect(editor.value).toBe('各位早，今天資安週會報告零信任架構進度。');

    // ? 開啟與關閉快捷鍵說明 Modal
    await user.keyboard('?');
    expect(await screen.findByRole('dialog')).toHaveTextContent('快捷鍵說明');
    await user.keyboard('?');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    // 在 textarea 內輸入 j / k 不應切換段落
    await user.click(editor);
    await user.keyboard('jk');
    expect(editor.value).toContain('jk');
    expect(editor.value).toContain('零信任架構進度');

    // 在 textarea 內按 ⌘↵（Meta+Enter）應標記第 1 段完成並跳到第 2 段
    await user.keyboard('{Meta>}{Enter}{/Meta}');
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');

    const listSection = screen.getByRole('region', { name: '段落清單' });
    const doneCheckbox1 = within(listSection).getByRole('checkbox', { name: '標記第 1 段為已完成' });
    expect(doneCheckbox1).toBeChecked();

    // 在一般 <input> 內也不觸發 J / K / ?
    const diffSection = screen.getByRole('region', { name: '引擎原文對照' });
    const cohereCard = within(diffSection).getByTestId('engine-card-cohere');
    await user.click(within(cohereCard).getByRole('button', { name: '範圍選取' }));
    const startInput = within(cohereCard).getByLabelText('起始字元');
    await user.click(startInput);
    await user.keyboard('jk?');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');
  });

  it('當 llm_corrected_text 為 null 且 timing_engine 為 breeze 時，預設帶入 breeze 原文而非排在前面的 cohere', async () => {
    const user = userEvent.setup();
    setupReviewHandlers(
      makeSegmentsResponse(),
      makeJob({
        job_id: JOB_ID,
        title: '資安週會',
        request_params: { timing_engine: 'breeze', language: 'zh' },
      }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const listSection = await screen.findByRole('region', { name: '段落清單' });
    await user.click(within(listSection).getByRole('button', { name: /#2/ }));

    const editor = screen.getByLabelText('定稿編輯內容') as HTMLTextAreaElement;
    expect(editor.value).toBe('VPN 雙因素認證下週二上線。');
    expect(screen.getByTestId('review-stats')).toHaveTextContent('已修改 0 段');
  });

  it('diarization_backend 為 none 時，段落清單與編輯器均隱藏 SPEAKER_00 標籤，僅顯示段落編號與起訖時間', async () => {
    setupReviewHandlers(
      makeSegmentsResponse({
        diarization_backend: 'none',
        segments: [
          {
            segment_id: 1,
            start: 252,
            end: 285,
            speaker: 'SPEAKER_00',
            display_name: null,
            engine_texts: { cohere: '單人演講第一段內容。' },
            llm_corrected_text: '單人演講第一段內容。',
            applied_corrections: [],
          },
          {
            segment_id: 2,
            start: 288,
            end: 319,
            speaker: 'SPEAKER_00',
            display_name: null,
            engine_texts: { cohere: '單人演講第二段內容。' },
            llm_corrected_text: '單人演講第二段內容。',
            applied_corrections: [],
          },
        ],
      }),
      makeJob({ job_id: JOB_ID, title: '單人演講', diarization_enabled: true }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const listSection = await screen.findByRole('region', { name: '段落清單' });
    const editorSection = screen.getByRole('region', { name: '定稿編輯區' });

    expect(within(listSection).getByText('#1')).toBeInTheDocument();
    expect(within(listSection).getByText('04:12–04:45')).toBeInTheDocument();
    expect(within(listSection).queryByText('SPEAKER_00')).not.toBeInTheDocument();

    expect(within(editorSection).getByText('#1')).toBeInTheDocument();
    expect(within(editorSection).getByText('04:12–04:45')).toBeInTheDocument();
    expect(within(editorSection).queryByText('SPEAKER_00')).not.toBeInTheDocument();
  });

  it('job.diarization_enabled 為 false 時，即使 diarization_backend 未提供亦隱藏說話者標籤', async () => {
    setupReviewHandlers(
      makeSegmentsResponse({
        diarization_backend: null,
        segments: [
          {
            segment_id: 1,
            start: 10,
            end: 25,
            speaker: 'SPEAKER_00',
            display_name: null,
            engine_texts: { cohere: '無說話者模式測試。' },
            llm_corrected_text: '無說話者模式測試。',
            applied_corrections: [],
          },
        ],
      }),
      makeJob({ job_id: JOB_ID, title: '靜音切分任務', diarization_enabled: false }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const listSection = await screen.findByRole('region', { name: '段落清單' });
    const editorSection = screen.getByRole('region', { name: '定稿編輯區' });

    expect(within(listSection).getByText('00:10–00:25')).toBeInTheDocument();
    expect(within(listSection).queryByText('SPEAKER_00')).not.toBeInTheDocument();
    expect(within(editorSection).queryByText('SPEAKER_00')).not.toBeInTheDocument();
  });
});
