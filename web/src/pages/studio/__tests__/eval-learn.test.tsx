import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import type { Schemas } from '../../../api/client';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

function makeEvalResponse(
  overrides: Partial<Schemas['JobEvalResponse']> = {},
): Schemas['JobEvalResponse'] {
  return {
    raw_asr_path: '/tmp/jobs/job-sec-01/raw_asr.json',
    gold_chars: 142,
    stages: [
      {
        stage: 'raw:cohere',
        cer: 0.078,
        term_hit_rate: 0.75,
        term_hits: 3,
        term_total: 4,
        missed_terms: [
          {
            term: '零信任架構',
            expected: 2,
            found: 1,
            misheard: ['林信任架構'],
          },
          {
            term: 'CSIRT',
            expected: 1,
            found: 0,
            misheard: ['C S I R T'],
          },
        ],
        rule_overcorrections: [],
      },
      {
        stage: 'rule:cohere',
        cer: 0.052,
        term_hit_rate: 0.75,
        term_hits: 3,
        term_total: 4,
        missed_terms: [
          {
            term: 'CSIRT',
            expected: 1,
            found: 0,
            misheard: ['C S I R T'],
          },
        ],
        rule_overcorrections: [
          {
            alias: '治安',
            canonical: '資安',
            context: '社會治安問題',
          },
        ],
      },
      {
        stage: 'llm',
        cer: 0.021,
        term_hit_rate: 1.0,
        term_hits: 4,
        term_total: 4,
        missed_terms: [],
        rule_overcorrections: [],
      },
    ],
    ...overrides,
  };
}

function makeLearnResponse(
  overrides: Partial<Schemas['JobLearnReferenceResponse']> = {},
): Schemas['JobLearnReferenceResponse'] {
  return {
    raw_asr_path: '/tmp/jobs/job-sec-01/raw_asr.json',
    gold_path: '<http-request>',
    exit_code: 0,
    new_terms: ['微隔離'],
    added_aliases: [
      {
        alias_text: '林信任',
        canonical_term: '零信任',
        term_id: 101,
        action: 'inserted',
        is_new_term: false,
      },
    ],
    promoted: [
      {
        alias_text: '治安署',
        canonical_term: '資安署',
      },
    ],
    pending: [
      {
        alias_text: '資訊安全',
        canonical_term: '資通安全',
        reason: 'in_reference',
      },
    ],
    skipped: [
      {
        wrong_span: '國防部',
        corrected_span: '資安署',
        reason: '音韻相似度不足',
      },
    ],
    ...overrides,
  };
}

describe('Ticket 35 正確稿量測與學習 (/studio/jobs/:id/eval)', () => {
  it('貼上正確稿後執行唯讀量測，呈現各階段 CER、詞庫命中率、漏詞與過度校正並支援階段篩選', async () => {
    const user = userEvent.setup();
    let capturedBody: Schemas['JobEvalRequest'] | null = null;

    server.use(
      http.post('/api/v1/jobs/:jobId/eval', async ({ request, params }) => {
        expect(params.jobId).toBe('job-sec-01');
        capturedBody = (await request.json()) as Schemas['JobEvalRequest'];
        return HttpResponse.json(makeEvalResponse());
      }),
    );

    renderAppAt(['/studio/jobs/job-sec-01/eval']);

    expect(await screen.findByRole('heading', { name: '正確稿量測與學習' })).toBeInTheDocument();
    const evalBtn = screen.getByRole('button', { name: '執行唯讀量測' });
    const learnBtn = screen.getByRole('button', { name: '從參考稿學習別名' });
    expect(evalBtn).toBeDisabled();
    expect(learnBtn).toBeDisabled();

    const textarea = screen.getByLabelText('正確稿文字區');
    const goldText = '[主持人] 本週資安週會討論零信任架構與 CSIRT 應變流程，留意社會治安問題。';
    await user.click(textarea);
    await user.paste(goldText);

    expect(evalBtn).toBeEnabled();
    await user.click(evalBtn);

    await waitFor(() => {
      expect(capturedBody).toEqual({ reference_text: goldText });
    });

    // 狀態統計與比較表
    const stats = await screen.findByLabelText('量測狀態統計');
    expect(within(stats).getByText('142')).toBeInTheDocument();
    expect(within(stats).getByText('2.1%')).toBeInTheDocument();
    expect(within(stats).getByText('100.0%')).toBeInTheDocument();

    const table = screen.getByRole('table');
    expect(within(table).getByText('raw:cohere')).toBeInTheDocument();
    expect(within(table).getByText('rule:cohere')).toBeInTheDocument();
    expect(within(table).getByText('llm')).toBeInTheDocument();
    expect(within(table).getByText('7.8%')).toBeInTheDocument();
    expect(within(table).getByText('5.2%')).toBeInTheDocument();

    // 預設顯示全部階段之漏詞與規則過度校正
    expect(screen.getByText('零信任架構')).toBeInTheDocument();
    expect(screen.getByText('誤聽：林信任架構')).toBeInTheDocument();
    expect(screen.getAllByText('CSIRT').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('治安 → 資安')).toBeInTheDocument();
    expect(screen.getByText('前後文：社會治安問題')).toBeInTheDocument();

    // 點擊 rule:cohere 階段按鈕篩選
    await user.click(screen.getByRole('button', { name: /rule:cohere/ }));
    expect(screen.queryByText('零信任架構')).not.toBeInTheDocument();
    expect(screen.getByText('治安 → 資安')).toBeInTheDocument();

    // 切回全部階段
    await user.click(screen.getByRole('button', { name: '顯示全部階段' }));
    expect(screen.getByText('零信任架構')).toBeInTheDocument();
  });

  it('透過檔案選擇上傳 .txt 檔，於瀏覽器端讀成文字填入輸入框並以 JSON 送出給後端', async () => {
    const user = userEvent.setup();
    let capturedBody: Schemas['JobEvalRequest'] | null = null;
    let capturedContentType: string | null = null;

    server.use(
      http.post('/api/v1/jobs/:jobId/eval', async ({ request }) => {
        capturedContentType = request.headers.get('content-type');
        capturedBody = (await request.json()) as Schemas['JobEvalRequest'];
        return HttpResponse.json(makeEvalResponse({ gold_chars: 28 }));
      }),
    );

    renderAppAt(['/studio/jobs/job-sec-02/eval']);

    const fileContent = '[資安組 林工程師] 已完成 EDR 代理程式與微隔離規則部署。';
    const file = new File([fileContent], 'gold_transcript.txt', { type: 'text/plain' });

    const fileInput = screen.getByLabelText('上傳正確稿檔案');
    await user.upload(fileInput, file);

    const textarea = screen.getByLabelText('正確稿文字區') as HTMLTextAreaElement;
    await waitFor(() => {
      expect(textarea.value).toBe(fileContent);
    });
    expect(screen.getByText('gold_transcript.txt')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '執行唯讀量測' }));

    await waitFor(() => {
      expect(capturedBody).toEqual({ reference_text: fileContent });
    });
    expect(capturedContentType).toContain('application/json');
  });

  it('支援拖放 .md 檔案讀取，且拒絕不支援的檔案格式', async () => {
    renderAppAt(['/studio/jobs/job-sec-03/eval']);

    const dropzone = screen.getByTestId('ground-truth-dropzone');

    // 不支援的副檔名應顯示錯誤
    const badFile = new File(['binary'], 'notes.pdf', { type: 'application/pdf' });
    fireEvent.drop(dropzone, { dataTransfer: { files: [badFile] } });
    expect(await screen.findByRole('alert')).toHaveTextContent('請選擇 .txt 或 .md 純文字檔');

    // 拖放 .md 檔案應成功讀入 textarea
    const mdContent = '# 資安週會正確稿\n\n[網管 陳組長] VPN 雙因素認證下週上線。';
    const mdFile = new File([mdContent], 'gold.md', { type: 'text/markdown' });
    fireEvent.drop(dropzone, { dataTransfer: { files: [mdFile] } });

    const textarea = screen.getByLabelText('正確稿文字區') as HTMLTextAreaElement;
    await waitFor(() => {
      expect(textarea.value).toBe(mdContent);
    });
    expect(screen.getByText('gold.md')).toBeInTheDocument();
  });

  it('勾選 terms_only 後執行從參考稿學習，顯示新增、自動升格、待人工確認（含前往詞庫待審連結）與略過四類結果', async () => {
    const user = userEvent.setup();
    let capturedLearnBody: Schemas['JobLearnReferenceRequest'] | null = null;

    server.use(
      http.post('/api/v1/jobs/:jobId/learn-reference', async ({ request, params }) => {
        expect(params.jobId).toBe('job-sec-04');
        capturedLearnBody = (await request.json()) as Schemas['JobLearnReferenceRequest'];
        return HttpResponse.json(makeLearnResponse());
      }),
    );

    renderAppAt(['/studio/jobs/job-sec-04/eval']);

    const textarea = screen.getByLabelText('正確稿文字區');
    const goldText = '今天資安署推動零信任架構與資通安全法。';
    await user.click(textarea);
    await user.paste(goldText);

    const termsOnlyCheckbox = screen.getByRole('checkbox', { name: /terms_only/ });
    expect(termsOnlyCheckbox).not.toBeChecked();
    await user.click(termsOnlyCheckbox);
    expect(termsOnlyCheckbox).toBeChecked();

    await user.click(screen.getByRole('button', { name: '從參考稿學習別名' }));

    await waitFor(() => {
      expect(capturedLearnBody).toEqual({
        reference_text: goldText,
        terms_only: true,
      });
    });

    // 四類結果呈現
    const learnStats = await screen.findByLabelText('學習結果統計');
    expect(within(learnStats).getByText('新增')).toBeInTheDocument();
    expect(within(learnStats).getByText('自動升格')).toBeInTheDocument();
    expect(within(learnStats).getByText('待人工確認')).toBeInTheDocument();
    expect(within(learnStats).getByText('略過')).toBeInTheDocument();

    expect(screen.getByText('林信任 → 零信任')).toBeInTheDocument();
    expect(screen.getByText('治安署 → 資安署')).toBeInTheDocument();
    expect(screen.getByText('資訊安全 → 資通安全')).toBeInTheDocument();
    expect(screen.getByText('in_reference')).toBeInTheDocument();
    expect(screen.getByText('國防部 → 資安署')).toBeInTheDocument();
    expect(screen.getByText('音韻相似度不足')).toBeInTheDocument();
    expect(screen.getByText('微隔離')).toBeInTheDocument();

    // 前往詞庫待審分頁連結
    const pendingLink = screen.getByRole('link', { name: /前往詞庫待審分頁/ });
    expect(pendingLink).toHaveAttribute('href', '/studio/glossary?tab=pending');
  });

  it('量測與學習各自擁有獨立 loading 狀態並防止連點重複送出', async () => {
    const user = userEvent.setup();
    let evalCallCount = 0;
    let resolveEval!: (value: Response) => void;

    server.use(
      http.post('/api/v1/jobs/:jobId/eval', () => {
        evalCallCount += 1;
        return new Promise<Response>((resolve) => {
          resolveEval = resolve;
        });
      }),
    );

    renderAppAt(['/studio/jobs/job-sec-05/eval']);

    await user.click(screen.getByLabelText('正確稿文字區'));
    await user.paste('資安署推動零信任架構');

    const evalBtn = screen.getByRole('button', { name: '執行唯讀量測' });
    const learnBtn = screen.getByRole('button', { name: '從參考稿學習別名' });

    await user.dblClick(evalBtn);

    expect(evalCallCount).toBe(1);
    expect(evalBtn).toBeDisabled();
    expect(evalBtn).toHaveAttribute('aria-busy', 'true');
    // 學習按鈕維持獨立狀態、不受量測 loading 影響
    expect(learnBtn).toBeEnabled();

    resolveEval(HttpResponse.json(makeEvalResponse()));

    await waitFor(() => {
      expect(evalBtn).toBeEnabled();
    });
    expect(evalCallCount).toBe(1);
  });
});
