import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { setStoredApiKey, type Schemas } from '../../../api/client';
import { computeSegmentClipWindow } from '../../../components/review/useSegmentAudioPlayer';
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
    await user.click(within(listSection).getByRole('button', { name: /^#2/ }));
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
    await user.click(within(listSection).getByRole('button', { name: /^#2/ }));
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
    await user.click(within(listSection).getByRole('button', { name: /^#2/ }));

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

describe('Ticket 66 逐段審閱頁段落音訊播放列、清單快速播放與校稿快捷鍵', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  function mockMediaElement() {
    const playSpy = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementation(() => Promise.resolve());
    const pauseSpy = vi
      .spyOn(HTMLMediaElement.prototype, 'pause')
      .mockImplementation(() => {});
    return { playSpy, pauseSpy };
  }

  it('computeSegmentClipWindow 正確計算前後 0.25s 緩衝並受 0 與 mediaDuration 邊界約束', () => {
    expect(computeSegmentClipWindow(0.1, 3.0, null)).toEqual({
      clipStart: 0,
      clipEnd: 3.25,
    });
    expect(computeSegmentClipWindow(252, 285, 285.1)).toEqual({
      clipStart: 251.75,
      clipEnd: 285.1,
    });
    expect(computeSegmentClipWindow(10, 20, 1200)).toEqual({
      clipStart: 9.75,
      clipEnd: 20.25,
    });
  });

  it('渲染段落音訊播放列，支援 0.25s 緩衝起播、相對進度條點擊跳轉、倒退 2 秒下限與重播本段', async () => {
    const user = userEvent.setup();
    const { playSpy, pauseSpy } = mockMediaElement();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    const audioEl = document.querySelector('audio') as HTMLAudioElement | null;
    expect(audioEl).not.toBeNull();
    expect(audioEl?.getAttribute('src')).toBe(`/api/v1/jobs/${JOB_ID}/audio`);

    // 相對時間初始為 00:00 / 00:33（251.75s ~ 285.25s = 33.5s）
    expect(within(editorSection).getByText('00:00 / 00:33')).toBeInTheDocument();

    // 播放本段：從 clipStart = 251.75 開始播放
    const playBtn = within(editorSection).getByRole('button', { name: '播放本段' });
    await user.click(playBtn);
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(audioEl!.currentTime).toBeCloseTo(251.75, 2);
    expect(within(editorSection).getByRole('button', { name: '暫停播放' })).toBeInTheDocument();

    // 點擊相對進度條 50% 位置 -> 跳轉至 251.75 + 33.5 * 0.5 = 268.50
    const slider = within(editorSection).getByRole('slider', { name: /本段.*進度/ });
    vi.spyOn(slider, 'getBoundingClientRect').mockReturnValue({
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
    fireEvent.click(slider, { clientX: 100 });
    expect(audioEl!.currentTime).toBeCloseTo(268.5, 2);

    // 倒退 2 秒 -> 266.50；接近段首再倒退下限不低於 clipStart (251.75)
    const backBtn = within(editorSection).getByRole('button', { name: '倒退 2 秒' });
    await user.click(backBtn);
    expect(audioEl!.currentTime).toBeCloseTo(266.5, 2);

    audioEl!.currentTime = 252.5;
    fireEvent(audioEl!, new Event('timeupdate'));
    await user.click(backBtn);
    expect(audioEl!.currentTime).toBeCloseTo(251.75, 2);

    // 暫停後再點擊重播本段 -> 跳回 clipStart 并呼叫 play
    await user.click(within(editorSection).getByRole('button', { name: '暫停播放' }));
    expect(pauseSpy).toHaveBeenCalled();

    audioEl!.currentTime = 260;
    await user.click(within(editorSection).getByRole('button', { name: '重播本段' }));
    expect(audioEl!.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(2);
  });

  it('has_playable_audio 為 false 時呈現單行無音訊提示條且不顯示播放控制或清單播放鈕', async () => {
    let tokenRequested = false;
    server.use(
      http.post(`/api/v1/jobs/${JOB_ID}/audio-token`, () => {
        tokenRequested = true;
        return HttpResponse.json({ token: 'unexpected', expires_in_sec: 600 });
      }),
    );
    setupReviewHandlers(
      makeSegmentsResponse(),
      makeJob({
        job_id: JOB_ID,
        title: '外部匯入任務',
        has_audio: false,
        has_playable_audio: false,
      }),
    );

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    const listSection = screen.getByRole('region', { name: '段落清單' });

    expect(
      within(editorSection).getByText(/未保留原始錄音|無法播放音訊/),
    ).toBeInTheDocument();
    expect(document.querySelector('audio')).toBeNull();
    expect(within(editorSection).queryByRole('button', { name: '播放本段' })).not.toBeInTheDocument();
    expect(within(listSection).queryByRole('button', { name: /播放第/ })).not.toBeInTheDocument();
    expect(tokenRequested).toBe(false);
  });

  it('倍速切換與切段自動播持久化於 localStorage，Loop 關閉時停於段尾再播重頭，開啟時自動循環，卸載自動暫停', async () => {
    const user = userEvent.setup();
    const { playSpy, pauseSpy } = mockMediaElement();
    setupReviewHandlers();

    const firstRender = renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    const audioEl = document.querySelector('audio') as HTMLAudioElement;

    // 預設 1.0x，切換至 1.25x 與切段自動播開啟
    const rateBtn = within(editorSection).getByRole('button', { name: /播放倍速/ });
    expect(rateBtn).toHaveTextContent('1.0x');
    await user.click(rateBtn);
    expect(rateBtn).toHaveTextContent('1.25x');
    expect(audioEl.playbackRate).toBe(1.25);

    const autoPlayBtn = within(editorSection).getByRole('button', { name: '切段自動播' });
    expect(autoPlayBtn).toHaveAttribute('aria-pressed', 'false');
    await user.click(autoPlayBtn);
    expect(autoPlayBtn).toHaveAttribute('aria-pressed', 'true');

    // 重新掛載後從 localStorage 還原 1.25x 與切段自動播開啟
    firstRender.unmount();

    const secondRender = renderAppAt([`/studio/jobs/${JOB_ID}/review`]);
    const editorSection2 = await screen.findByRole('region', { name: '定稿編輯區' });
    const audioEl2 = document.querySelector('audio') as HTMLAudioElement;
    expect(within(editorSection2).getByRole('button', { name: /播放倍速/ })).toHaveTextContent(
      '1.25x',
    );
    expect(
      within(editorSection2).getByRole('button', { name: '切段自動播' }),
    ).toHaveAttribute('aria-pressed', 'true');
    // 初始載入不自動播
    expect(playSpy).not.toHaveBeenCalled();

    // 開始播放第 1 段（clipStart = 251.75, clipEnd = 285.25）
    await user.click(within(editorSection2).getByRole('button', { name: '播放本段' }));
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(audioEl2.playbackRate).toBe(1.25);

    // Loop 關閉時到達 clipEnd -> 自動暫停停駐段尾
    pauseSpy.mockClear();
    audioEl2.currentTime = 285.25;
    fireEvent(audioEl2, new Event('timeupdate'));
    expect(pauseSpy).toHaveBeenCalledTimes(1);
    expect(audioEl2.currentTime).toBeCloseTo(285.25, 2);
    expect(within(editorSection2).getByRole('button', { name: '播放本段' })).toBeInTheDocument();

    // 在段尾再次按播放 -> 自動跳回 clipStart (251.75) 並開播
    await user.click(within(editorSection2).getByRole('button', { name: '播放本段' }));
    expect(audioEl2.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(2);

    // 停駐於距段尾 0.03s（< 0.05s 門檻）再按播放 -> 應視同段尾並跳回 clipStart 重播
    await user.click(within(editorSection2).getByRole('button', { name: '暫停播放' }));
    audioEl2.currentTime = 285.22; // clipEnd (285.25) - 0.03
    fireEvent(audioEl2, new Event('timeupdate'));
    await user.click(within(editorSection2).getByRole('button', { name: '播放本段' }));
    expect(audioEl2.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(3);

    // 開啟單段循環（Loop）-> 到達 clipEnd 不暫停，直接跳回 clipStart 續播
    const loopBtn = within(editorSection2).getByRole('button', { name: '單段循環' });
    expect(loopBtn).toHaveAttribute('aria-pressed', 'false');
    await user.click(loopBtn);
    expect(loopBtn).toHaveAttribute('aria-pressed', 'true');

    pauseSpy.mockClear();
    audioEl2.currentTime = 285.3;
    fireEvent(audioEl2, new Event('timeupdate'));
    expect(pauseSpy).not.toHaveBeenCalled();
    expect(audioEl2.currentTime).toBeCloseTo(251.75, 2);
    expect(within(editorSection2).getByRole('button', { name: '暫停播放' })).toBeInTheDocument();

    // 播放中卸載元件會自動呼叫 pause() 清理
    pauseSpy.mockClear();
    secondRender.unmount();
    expect(pauseSpy).toHaveBeenCalled();
  });

  it('左側段落清單快速播放鈕支援選段即播與同段暫停，並驗證切段自動播搭配 J / K / ⌘↵', async () => {
    const user = userEvent.setup();
    const { playSpy, pauseSpy } = mockMediaElement();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const listSection = await screen.findByRole('region', { name: '段落清單' });
    const editorSection = screen.getByRole('region', { name: '定稿編輯區' });
    const audioEl = document.querySelector('audio') as HTMLAudioElement;
    const editor = within(editorSection).getByLabelText('定稿編輯內容') as HTMLTextAreaElement;

    // 切段自動播預設關閉：點擊第 2 段文字列僅切段並對齊 clipStart (287.75)，不自動播放
    expect(within(listSection).getByRole('button', { name: '播放第 #1 段錄音' })).toBeInTheDocument();
    await user.click(within(listSection).getByRole('button', { name: /^#2/ }));
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');
    expect(audioEl.currentTime).toBeCloseTo(287.75, 2);
    expect(playSpy).not.toHaveBeenCalled();

    // 點擊第 3 段的清單快速播放鈕 -> 即使切段自動播關閉，仍立即選取第 3 段並從 319.75 開播
    const quickPlay3 = within(listSection).getByRole('button', { name: '播放第 #3 段錄音' });
    await user.click(quickPlay3);
    expect(editor.value).toBe('請法遵稽核單位確認紀錄匯出。');
    expect(audioEl.currentTime).toBeCloseTo(319.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(1);

    // 正在播放第 3 段時，該列按鈕變為「暫停第 #3 段錄音」，再點一次即暫停
    const quickPause3 = within(listSection).getByRole('button', { name: '暫停第 #3 段錄音' });
    expect(quickPause3).toHaveAttribute('aria-pressed', 'true');
    pauseSpy.mockClear();
    await user.click(quickPause3);
    expect(pauseSpy).toHaveBeenCalled();
    expect(within(listSection).getByRole('button', { name: '播放第 #3 段錄音' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    // 點擊第 1 段清單快速播放鈕 -> 變為「暫停第 #1 段錄音」，再切換回暫停
    await user.click(within(listSection).getByRole('button', { name: '播放第 #1 段錄音' }));
    const quickPause1 = within(listSection).getByRole('button', { name: '暫停第 #1 段錄音' });
    expect(quickPause1).toHaveAttribute('aria-pressed', 'true');
    await user.click(quickPause1);
    expect(within(listSection).getByRole('button', { name: '播放第 #1 段錄音' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(audioEl.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(2);

    // 開啟「切段自動播」後，測試 J / K / ⌘↵ 皆自動開播新段
    await user.click(within(editorSection).getByRole('button', { name: '切段自動播' }));
    playSpy.mockClear();

    // 讓焦點離開按鈕並按 J 切換到第 2 段 -> 自動開播 287.75
    (document.activeElement as HTMLElement | null)?.blur?.();
    await user.keyboard('j');
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');
    expect(audioEl.currentTime).toBeCloseTo(287.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(1);

    // 按 K 切回第 1 段 -> 自動開播 251.75
    await user.keyboard('k');
    expect(editor.value).toBe('各位早，今天資安週會報告零信任架構進度。');
    expect(audioEl.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(2);

    // 在編輯框內按 ⌘↵ 標記完成並跳至第 2 段 -> 自動開播 287.75
    await user.click(editor);
    await user.keyboard('{Meta>}{Enter}{/Meta}');
    expect(editor.value).toBe('VPN 雙因素認證下週一上線。');
    expect(audioEl.currentTime).toBeCloseTo(287.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(3);
  });

  it('雙層音訊快捷鍵：編輯框外單鍵、編輯框內 ⌥+e.code、防干擾 isComposing/⌘Space 與 ? 說明彈窗同步更新', async () => {
    const user = userEvent.setup();
    const { playSpy, pauseSpy } = mockMediaElement();
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    const editor = within(editorSection).getByLabelText('定稿編輯內容') as HTMLTextAreaElement;
    const audioEl = document.querySelector('audio') as HTMLAudioElement;
    const loopBtn = within(editorSection).getByRole('button', { name: '單段循環' });

    // 1. 編輯框外單鍵：Space 播/停、B 倒退 2s、R 重播、L 循環
    await user.keyboard(' ');
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(within(editorSection).getByRole('button', { name: '暫停播放' })).toBeInTheDocument();

    audioEl.currentTime = 260;
    await user.keyboard('b');
    expect(audioEl.currentTime).toBeCloseTo(258, 2);

    await user.keyboard('r');
    expect(audioEl.currentTime).toBeCloseTo(251.75, 2);
    expect(playSpy).toHaveBeenCalledTimes(2);

    expect(loopBtn).toHaveAttribute('aria-pressed', 'false');
    await user.keyboard('l');
    expect(loopBtn).toHaveAttribute('aria-pressed', 'true');

    await user.keyboard(' ');
    expect(pauseSpy).toHaveBeenCalledTimes(1);

    // 2. 焦點在編輯框內：單鍵 r/b/l/Space 正常輸入文字，不觸發播放器
    await user.click(editor);
    const originalText = editor.value;
    await user.keyboard('rbl ');
    expect(editor.value).toBe(`${originalText}rbl `);
    expect(playSpy).toHaveBeenCalledTimes(2);
    expect(loopBtn).toHaveAttribute('aria-pressed', 'true');

    // 3. 編輯框內 ⌥ + e.code（模擬 macOS Option 衍生字元 key 如 ®/∫/¬，並檢查 preventDefault）
    const altSpaceEvt = new KeyboardEvent('keydown', {
      key: '\u00a0',
      code: 'Space',
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      editor.dispatchEvent(altSpaceEvt);
    });
    expect(altSpaceEvt.defaultPrevented).toBe(true);
    expect(playSpy).toHaveBeenCalledTimes(3);

    audioEl.currentTime = 265;
    const altBEvt = new KeyboardEvent('keydown', {
      key: '∫',
      code: 'KeyB',
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      editor.dispatchEvent(altBEvt);
    });
    expect(altBEvt.defaultPrevented).toBe(true);
    expect(audioEl.currentTime).toBeCloseTo(263, 2);

    const altREvt = new KeyboardEvent('keydown', {
      key: '®',
      code: 'KeyR',
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      editor.dispatchEvent(altREvt);
    });
    expect(altREvt.defaultPrevented).toBe(true);
    expect(audioEl.currentTime).toBeCloseTo(251.75, 2);

    const altLEvt = new KeyboardEvent('keydown', {
      key: '¬',
      code: 'KeyL',
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      editor.dispatchEvent(altLEvt);
    });
    expect(altLEvt.defaultPrevented).toBe(true);
    expect(loopBtn).toHaveAttribute('aria-pressed', 'false');

    // 4. 不可干擾 ⌘Space / ⌃Space 與 isComposing 中文組字
    const metaSpaceEvt = new KeyboardEvent('keydown', {
      key: ' ',
      code: 'Space',
      metaKey: true,
      bubbles: true,
      cancelable: true,
    });
    const ctrlSpaceEvt = new KeyboardEvent('keydown', {
      key: ' ',
      code: 'Space',
      ctrlKey: true,
      bubbles: true,
      cancelable: true,
    });
    const composingEvt = new KeyboardEvent('keydown', {
      key: ' ',
      code: 'Space',
      altKey: true,
      isComposing: true,
      bubbles: true,
      cancelable: true,
    });
    const playCallsBefore = playSpy.mock.calls.length;
    const pauseCallsBefore = pauseSpy.mock.calls.length;
    act(() => {
      editor.dispatchEvent(metaSpaceEvt);
      editor.dispatchEvent(ctrlSpaceEvt);
      editor.dispatchEvent(composingEvt);
    });
    expect(metaSpaceEvt.defaultPrevented).toBe(false);
    expect(ctrlSpaceEvt.defaultPrevented).toBe(false);
    expect(composingEvt.defaultPrevented).toBe(false);
    expect(playSpy).toHaveBeenCalledTimes(playCallsBefore);
    expect(pauseSpy).toHaveBeenCalledTimes(pauseCallsBefore);

    // 5. 開啟 ? 說明 Modal 時停用音訊快捷鍵，且說明內容與頁尾提示列含雙層播放鍵
    const footer = screen.getByRole('contentinfo');
    expect(footer).toHaveTextContent(/Space/);
    expect(footer).toHaveTextContent(/⌥Space/);
    expect(footer).toHaveTextContent(/⌥R/);
    expect(footer).toHaveTextContent(/⌥B/);
    expect(footer).toHaveTextContent(/⌥L/);

    (document.activeElement as HTMLElement | null)?.blur?.();
    await user.keyboard('?');
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Space');
    expect(dialog).toHaveTextContent('⌥');
    expect(dialog).toHaveTextContent(/播放／暫停|播放/);
    expect(dialog).toHaveTextContent(/重播/);
    expect(dialog).toHaveTextContent(/倒退 2 秒/);
    expect(dialog).toHaveTextContent(/循環/);

    // Modal 開啟時按 Alt+Space 不應觸發播放控制
    const modalAltSpace = new KeyboardEvent('keydown', {
      key: ' ',
      code: 'Space',
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    act(() => {
      window.dispatchEvent(modalAltSpace);
    });
    expect(playSpy).toHaveBeenCalledTimes(playCallsBefore);
    expect(pauseSpy).toHaveBeenCalledTimes(pauseCallsBefore);
  });

  it('已設定 SERVICE_API_KEY 時換發短效票券（URL 不暴露主金鑰），audio 錯誤時自動換發一次，再失敗提供手動重試', async () => {
    const user = userEvent.setup();
    mockMediaElement();
    setStoredApiKey('super-secret-master-key');

    let tokenRequestCount = 0;
    let lastAuthHeader: string | null = null;
    server.use(
      http.post(`/api/v1/jobs/${JOB_ID}/audio-token`, ({ request }) => {
        tokenRequestCount += 1;
        lastAuthHeader = request.headers.get('authorization');
        return HttpResponse.json({
          token: `short-token-${tokenRequestCount}`,
          expires_in_sec: 600,
        });
      }),
    );
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    await waitFor(() => {
      const audioEl = document.querySelector('audio');
      expect(audioEl?.getAttribute('src')).toBe(
        `/api/v1/jobs/${JOB_ID}/audio?token=short-token-1`,
      );
    });
    expect(lastAuthHeader).toBe('Bearer super-secret-master-key');
    expect(document.querySelector('audio')?.getAttribute('src')).not.toContain(
      'super-secret-master-key',
    );

    // 第一次 audio error -> 自動重新換發票券一次，暫不顯示錯誤
    const audioEl = document.querySelector('audio') as HTMLAudioElement;
    fireEvent(audioEl, new Event('error'));
    await waitFor(() => {
      expect(tokenRequestCount).toBe(2);
      expect(audioEl.getAttribute('src')).toBe(
        `/api/v1/jobs/${JOB_ID}/audio?token=short-token-2`,
      );
    });
    expect(within(editorSection).queryByRole('alert')).not.toBeInTheDocument();

    // 第二次 audio error -> 不再自動重試，顯示錯誤與手動「重試」按鈕
    fireEvent(audioEl, new Event('error'));
    const alertBox = await within(editorSection).findByRole('alert');
    expect(alertBox).toHaveTextContent(/音訊載入失敗|請.*重試/);
    expect(tokenRequestCount).toBe(2);

    // 點擊手動「重試」-> 再次換發 short-token-3 並清除錯誤
    await user.click(within(alertBox).getByRole('button', { name: '重試' }));
    await waitFor(() => {
      expect(tokenRequestCount).toBe(3);
      expect(audioEl.getAttribute('src')).toBe(
        `/api/v1/jobs/${JOB_ID}/audio?token=short-token-3`,
      );
    });
    expect(within(editorSection).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('票券載入中或發生 audioError 時，單鍵與 Alt 音訊快捷鍵皆不得觸發 play()', async () => {
    const user = userEvent.setup();
    const { playSpy } = mockMediaElement();
    setStoredApiKey('super-secret-master-key');

    let resolveToken: (() => void) | null = null;
    server.use(
      http.post(`/api/v1/jobs/${JOB_ID}/audio-token`, async () => {
        if (!resolveToken) {
          await new Promise<void>((resolve) => {
            resolveToken = resolve;
          });
        }
        return HttpResponse.json({
          token: 'short-token-guard',
          expires_in_sec: 600,
        });
      }),
    );
    setupReviewHandlers();

    renderAppAt([`/studio/jobs/${JOB_ID}/review`]);

    const editorSection = await screen.findByRole('region', { name: '定稿編輯區' });
    const editor = within(editorSection).getByLabelText('定稿編輯內容') as HTMLTextAreaElement;
    const loopBtn = within(editorSection).getByRole('button', { name: '單段循環' });

    // 1. 票券換發中（isLoadingToken === true）：單鍵與 Alt 組合皆不得觸發 play() 或循環切換
    await waitFor(() => {
      expect(resolveToken).not.toBeNull();
    });
    const dispatchAudioKeys = (target: EventTarget) => {
      for (const code of ['Space', 'KeyR', 'KeyB', 'KeyL']) {
        act(() => {
          target.dispatchEvent(
            new KeyboardEvent('keydown', {
              key: code === 'Space' ? ' ' : code.replace('Key', '').toLowerCase(),
              code,
              bubbles: true,
              cancelable: true,
            }),
          );
          target.dispatchEvent(
            new KeyboardEvent('keydown', {
              key: code === 'Space' ? '\u00a0' : '®',
              code,
              altKey: true,
              bubbles: true,
              cancelable: true,
            }),
          );
        });
      }
    };

    dispatchAudioKeys(window);
    dispatchAudioKeys(editor);
    expect(playSpy).not.toHaveBeenCalled();
    expect(loopBtn).toHaveAttribute('aria-pressed', 'false');

    // 2. 票券換發完成，接著觸發兩次 audio error 進入 audioError 狀態
    resolveToken!();
    const audioEl = document.querySelector('audio') as HTMLAudioElement;
    await waitFor(() => {
      expect(audioEl.getAttribute('src')).toBe(
        `/api/v1/jobs/${JOB_ID}/audio?token=short-token-guard`,
      );
    });

    fireEvent(audioEl, new Event('error'));
    await waitFor(() => {
      expect(within(editorSection).queryByRole('alert')).not.toBeInTheDocument();
    });
    fireEvent(audioEl, new Event('error'));
    await within(editorSection).findByRole('alert');

    // 3. audioError 狀態下：單鍵 Space/R/B/L 與 Alt 組合皆不得觸發 play() 或變更狀態
    playSpy.mockClear();
    await user.keyboard(' rbl');
    dispatchAudioKeys(window);
    dispatchAudioKeys(editor);
    expect(playSpy).not.toHaveBeenCalled();
    expect(loopBtn).toHaveAttribute('aria-pressed', 'false');
  });
});
