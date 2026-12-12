import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import type { Schemas } from '../../../api/client';
import { server } from '../../../test/msw';
import { renderAppAt } from '../../../test/render';

function makeAlias(
  overrides: Partial<Schemas['GlossaryAliasOut']> = {},
): Schemas['GlossaryAliasOut'] {
  return {
    id: 101,
    alias_text: '零新任',
    source: 'llm_auto',
    occurrence_count: 5,
    confidence_score: 0.92,
    is_verified: true,
    created_by: 'llm_pipeline',
    last_seen_at: '2026-12-10T10:00:00Z',
    ...overrides,
  };
}

function makeTerm(
  overrides: Partial<Schemas['GlossaryTermOut']> = {},
): Schemas['GlossaryTermOut'] {
  return {
    id: 1,
    canonical_term: '零信任架構',
    domain_tag: '資安',
    language: 'zh',
    description: 'Zero Trust Architecture',
    priority_weight: 1.5,
    hit_count: 14,
    status: 'active',
    aliases: [makeAlias()],
    ...overrides,
  };
}

function setupGlossaryState(initialTerms: Schemas['GlossaryTermOut'][]) {
  let terms = structuredClone(initialTerms);
  let nextTermId = 100;
  let nextAliasId = 1000;

  const recordedRequests: {
    listQueries: Array<{
      q: string | null;
      status: string | null;
      domain: string | null;
      pending: string | null;
      language: string | null;
    }>;
    createTermBodies: Schemas['CreateGlossaryTermRequest'][];
    createAliasCalls: Array<{ termId: number; body: Schemas['CreateAliasRequest'] }>;
    verifyCalls: Array<{ termId: number; body: Schemas['VerifyAliasRequest'] }>;
    unverifyCalls: Array<{ termId: number; body: Schemas['VerifyAliasRequest'] }>;
    deleteAliasIds: number[];
    statusPatches: Array<{ termId: number; body: Schemas['UpdateTermStatusRequest'] }>;
  } = {
    listQueries: [],
    createTermBodies: [],
    createAliasCalls: [],
    verifyCalls: [],
    unverifyCalls: [],
    deleteAliasIds: [],
    statusPatches: [],
  };

  server.use(
    http.get('/api/v1/glossary/stats', () => {
      const stats: Schemas['GlossaryStatsResponse'] = {
        total_terms: terms.length,
        active_terms: terms.filter((t) => t.status === 'active').length,
        candidate_terms: terms.filter((t) => t.status === 'candidate').length,
        total_aliases: terms.reduce((acc, t) => acc + t.aliases.length, 0),
        verified_aliases: terms.reduce(
          (acc, t) => acc + t.aliases.filter((a) => a.is_verified).length,
          0,
        ),
        domains: ['資安', '半導體'],
      };
      return HttpResponse.json(stats);
    }),

    http.get('/api/v1/glossary/terms', ({ request }) => {
      const url = new URL(request.url);
      const q = url.searchParams.get('q');
      const status = url.searchParams.get('status');
      const domain = url.searchParams.get('domain');
      const pending = url.searchParams.get('pending');
      const language = url.searchParams.get('language');

      recordedRequests.listQueries.push({ q, status, domain, pending, language });

      const filtered = terms.filter((term) => {
        if (domain && term.domain_tag !== domain) return false;
        if (status && term.status !== status) return false;
        if (pending === 'true') {
          const hasPending =
            term.status === 'candidate' || term.aliases.some((a) => !a.is_verified);
          if (!hasPending) return false;
        }
        if (q) {
          const needle = q.toLowerCase();
          const matchTerm = term.canonical_term.toLowerCase().includes(needle);
          const matchAlias = term.aliases.some((a) =>
            a.alias_text.toLowerCase().includes(needle),
          );
          if (!matchTerm && !matchAlias) return false;
        }
        return true;
      });

      const resp: Schemas['GlossaryTermsResponse'] = {
        terms: filtered,
        total: filtered.length,
      };
      return HttpResponse.json(resp);
    }),

    http.post('/api/v1/glossary/terms', async ({ request }) => {
      const body = (await request.json()) as Schemas['CreateGlossaryTermRequest'];
      recordedRequests.createTermBodies.push(body);
      const termId = nextTermId++;
      const aliases: Schemas['GlossaryAliasOut'][] = (body.aliases ?? []).map((text) => ({
        id: nextAliasId++,
        alias_text: text,
        source: 'manual_seed',
        occurrence_count: 1,
        confidence_score: 1,
        is_verified: true,
        created_by: 'local_user',
        last_seen_at: '2026-12-12T10:00:00Z',
      }));
      const created = makeTerm({
        id: termId,
        canonical_term: body.canonical_term,
        domain_tag: body.domain ?? '資安',
        language: body.language ?? 'zh',
        description: body.description ?? '',
        priority_weight: body.priority_weight ?? 1,
        hit_count: 0,
        status: body.status ?? 'active',
        aliases,
      });
      terms = [...terms, created];
      return HttpResponse.json(created, { status: 201 });
    }),

    http.post('/api/v1/glossary/terms/:termId/aliases', async ({ params, request }) => {
      const termId = Number(params.termId);
      const body = (await request.json()) as Schemas['CreateAliasRequest'];
      recordedRequests.createAliasCalls.push({ termId, body });
      const created: Schemas['CreateAliasResponse'] = {
        id: nextAliasId++,
        term_id: termId,
        alias_text: body.alias_text,
        source: body.source ?? 'manual_seed',
        occurrence_count: 1,
        confidence_score: 1,
        is_verified: body.is_verified ?? true,
        created_by: 'local_user',
        last_seen_at: '2026-12-12T10:05:00Z',
      };
      terms = terms.map((t) =>
        t.id === termId
          ? {
              ...t,
              aliases: [
                ...t.aliases,
                {
                  id: created.id,
                  alias_text: created.alias_text,
                  source: created.source,
                  occurrence_count: created.occurrence_count,
                  confidence_score: created.confidence_score,
                  is_verified: created.is_verified,
                  created_by: created.created_by,
                  last_seen_at: created.last_seen_at,
                },
              ],
            }
          : t,
      );
      return HttpResponse.json(created, { status: 201 });
    }),

    http.post('/api/v1/glossary/terms/:termId/aliases/verify', async ({ params, request }) => {
      const termId = Number(params.termId);
      const body = (await request.json()) as Schemas['VerifyAliasRequest'];
      recordedRequests.verifyCalls.push({ termId, body });

      let updatedAliasId = 0;
      let canonical = '';
      terms = terms.map((t) => {
        if (t.id !== termId) return t;
        canonical = t.canonical_term;
        return {
          ...t,
          aliases: t.aliases.map((a) => {
            if (a.alias_text !== body.alias_text) return a;
            updatedAliasId = a.id;
            return { ...a, is_verified: true };
          }),
        };
      });

      const resp: Schemas['VerifyAliasResponse'] = {
        id: updatedAliasId,
        term_id: termId,
        canonical_term: canonical,
        alias_text: body.alias_text,
        is_verified: true,
      };
      return HttpResponse.json(resp);
    }),

    http.post('/api/v1/glossary/terms/:termId/aliases/unverify', async ({ params, request }) => {
      const termId = Number(params.termId);
      const body = (await request.json()) as Schemas['VerifyAliasRequest'];
      recordedRequests.unverifyCalls.push({ termId, body });

      let updatedAliasId = 0;
      let canonical = '';
      terms = terms.map((t) => {
        if (t.id !== termId) return t;
        canonical = t.canonical_term;
        return {
          ...t,
          aliases: t.aliases.map((a) => {
            if (a.alias_text !== body.alias_text) return a;
            updatedAliasId = a.id;
            return { ...a, is_verified: false };
          }),
        };
      });

      const resp: Schemas['VerifyAliasResponse'] = {
        id: updatedAliasId,
        term_id: termId,
        canonical_term: canonical,
        alias_text: body.alias_text,
        is_verified: false,
      };
      return HttpResponse.json(resp);
    }),

    http.delete('/api/v1/glossary/aliases/:aliasId', ({ params }) => {
      const aliasId = Number(params.aliasId);
      recordedRequests.deleteAliasIds.push(aliasId);

      let deletedText = '';
      let termId = 0;
      terms = terms.map((t) => {
        const hit = t.aliases.find((a) => a.id === aliasId);
        if (!hit) return t;
        deletedText = hit.alias_text;
        termId = t.id;
        return {
          ...t,
          aliases: t.aliases.filter((a) => a.id !== aliasId),
        };
      });

      const resp: Schemas['DeleteAliasResponse'] = {
        deleted: true,
        alias_id: aliasId,
        term_id: termId,
        alias_text: deletedText,
      };
      return HttpResponse.json(resp);
    }),

    http.patch('/api/v1/glossary/terms/:termId/status', async ({ params, request }) => {
      const termId = Number(params.termId);
      const body = (await request.json()) as Schemas['UpdateTermStatusRequest'];
      recordedRequests.statusPatches.push({ termId, body });

      let previousStatus = 'active';
      let canonical = '';
      terms = terms.map((t) => {
        if (t.id !== termId) return t;
        previousStatus = t.status;
        canonical = t.canonical_term;
        return { ...t, status: body.status };
      });

      const resp: Schemas['UpdateTermStatusResponse'] = {
        id: termId,
        canonical_term: canonical,
        previous_status: previousStatus,
        status: body.status,
      };
      return HttpResponse.json(resp);
    }),
  );

  return recordedRequests;
}

describe('Ticket 36 詞庫與維護', () => {
  it('標準詞分頁支援搜尋、狀態／領域篩選與展開查看別名明細', async () => {
    const user = userEvent.setup();
    const recorded = setupGlossaryState([
      makeTerm({
        id: 1,
        canonical_term: '零信任架構',
        domain_tag: '資安',
        status: 'active',
        aliases: [
          makeAlias({
            id: 11,
            alias_text: '零新任架構',
            source: 'llm_auto',
            occurrence_count: 7,
            confidence_score: 0.94,
            is_verified: true,
            created_by: 'llm_pipeline',
          }),
        ],
      }),
      makeTerm({
        id: 2,
        canonical_term: '晶圓良率',
        domain_tag: '半導體',
        status: 'candidate',
        aliases: [
          makeAlias({
            id: 12,
            alias_text: '精元良率',
            source: 'human_review',
            occurrence_count: 2,
            confidence_score: 0.81,
            is_verified: false,
            created_by: 'reviewer',
          }),
        ],
      }),
    ]);

    renderAppAt(['/studio/glossary']);

    expect(await screen.findByText('零信任架構')).toBeInTheDocument();
    expect(screen.getByText('晶圓良率')).toBeInTheDocument();

    // 展開第一列的別名明細
    await user.click(screen.getByRole('button', { name: '展開 零信任架構 別名明細' }));
    const aliasCell = await screen.findByText('零新任架構');
    const aliasRow = aliasCell.closest('tr')!;
    expect(within(aliasRow).getByText('llm_auto')).toBeInTheDocument();
    expect(within(aliasRow).getByText('7')).toBeInTheDocument();
    expect(within(aliasRow).getByText('0.94')).toBeInTheDocument();
    expect(within(aliasRow).getByText('llm_pipeline')).toBeInTheDocument();
    expect(within(aliasRow).getByText('已驗證')).toBeInTheDocument();

    // 篩選領域
    await user.selectOptions(screen.getByLabelText('篩選領域'), '半導體');
    await waitFor(() => {
      expect(screen.getByText('晶圓良率')).toBeInTheDocument();
      expect(screen.queryByText('零信任架構')).not.toBeInTheDocument();
    });

    // 篩選狀態
    await user.selectOptions(screen.getByLabelText('篩選狀態'), 'candidate');
    await waitFor(() => {
      expect(
        recorded.listQueries.some((q) => q.domain === '半導體' && q.status === 'candidate'),
      ).toBe(true);
    });

    // 篩選語言：預設 zh（與後端預設一致），切換 en 後以 language=en 查詢，避免 en／ja 詞條永遠看不到
    expect(screen.getByLabelText('篩選語言')).toHaveValue('zh');
    await user.selectOptions(screen.getByLabelText('篩選語言'), 'en');
    await waitFor(() => {
      expect(recorded.listQueries.some((q) => q.language === 'en')).toBe(true);
    });
    await user.selectOptions(screen.getByLabelText('篩選語言'), 'zh');

    // 搜尋關鍵字 q
    await user.selectOptions(screen.getByLabelText('篩選領域'), '');
    await user.selectOptions(screen.getByLabelText('篩選狀態'), '');
    await user.type(screen.getByLabelText('搜尋標準詞或別名'), '零信任');
    await waitFor(() => {
      expect(screen.getByText('零信任架構')).toBeInTheDocument();
      expect(screen.queryByText('晶圓良率')).not.toBeInTheDocument();
    });
  });

  it('可新增標準詞（含初始別名），也可替既有標準詞新增別名與取消驗證', async () => {
    const user = userEvent.setup();
    const recorded = setupGlossaryState([
      makeTerm({
        id: 1,
        canonical_term: '端點偵測與回應',
        aliases: [
          makeAlias({
            id: 21,
            alias_text: '一低阿',
            is_verified: true,
          }),
        ],
      }),
    ]);

    renderAppAt(['/studio/glossary']);
    expect(await screen.findByText('端點偵測與回應')).toBeInTheDocument();

    // 新增標準詞
    await user.click(screen.getByRole('button', { name: '新增標準詞' }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText(/標準詞/), '弱點掃描');
    await user.type(within(dialog).getByLabelText(/初始誤聽別名/), '弱點掃瞄, 肉點掃描');
    await user.click(within(dialog).getByRole('button', { name: '建立標準詞' }));

    await waitFor(() => {
      expect(recorded.createTermBodies).toHaveLength(1);
    });
    expect(recorded.createTermBodies[0]).toMatchObject({
      canonical_term: '弱點掃描',
      aliases: ['弱點掃瞄', '肉點掃描'],
      status: 'active',
    });
    expect(await screen.findByText('弱點掃描')).toBeInTheDocument();

    // 展開「端點偵測與回應」，取消驗證既有別名並新增一筆新別名
    await user.click(screen.getByRole('button', { name: '展開 端點偵測與回應 別名明細' }));
    expect(await screen.findByText('一低阿')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '取消驗證' }));
    await waitFor(() => {
      expect(recorded.unverifyCalls).toEqual([
        { termId: 1, body: { alias_text: '一低阿' } },
      ]);
    });
    expect(await screen.findByText('待審')).toBeInTheDocument();

    await user.type(screen.getByLabelText('為 端點偵測與回應 新增誤聽別名'), '以地阿');
    await user.click(screen.getByRole('button', { name: '新增別名' }));

    await waitFor(() => {
      expect(recorded.createAliasCalls).toHaveLength(1);
    });
    expect(recorded.createAliasCalls[0]).toEqual({
      termId: 1,
      body: { alias_text: '以地阿', source: 'manual_seed', is_verified: true },
    });
    expect(await screen.findByText('以地阿')).toBeInTheDocument();

    // 在展開明細中核准未驗證別名並刪除別名
    await user.click(screen.getByRole('button', { name: '核准' }));
    await waitFor(() => {
      expect(recorded.verifyCalls).toEqual([
        { termId: 1, body: { alias_text: '一低阿' } },
      ]);
    });

    await user.click(screen.getByRole('button', { name: '刪除別名 以地阿' }));
    // 刪除別名不可復原：須先經確認對話框
    const deleteDialog = await screen.findByRole('dialog', { name: /確認刪除別名「以地阿」/ });
    expect(recorded.deleteAliasIds).toEqual([]);
    await user.click(within(deleteDialog).getByRole('button', { name: '確認刪除' }));
    await waitFor(() => {
      expect(recorded.deleteAliasIds).toEqual([1002]);
    });
    await waitFor(() => {
      expect(screen.queryByText('以地阿')).not.toBeInTheDocument();
    });
  });

  it('變更標準詞狀態為 deprecated 時必先跳出 ConfirmDialog 警告「廢棄後不可復原」，確認後才送出', async () => {
    const user = userEvent.setup();
    const recorded = setupGlossaryState([
      makeTerm({ id: 5, canonical_term: '雙因素認證', status: 'candidate' }),
    ]);

    renderAppAt(['/studio/glossary']);
    expect(await screen.findByText('雙因素認證')).toBeInTheDocument();

    // 候選升格為啟用中不需要確認對話框
    await user.click(screen.getByRole('button', { name: '升格啟用' }));
    await waitFor(() => {
      expect(recorded.statusPatches).toContainEqual({
        termId: 5,
        body: { status: 'active' },
      });
    });

    // 切換為 deprecated：先取消 → 不應送出 PATCH
    const statusSelect = screen.getByLabelText('變更 雙因素認證 狀態');
    await user.selectOptions(statusSelect, 'deprecated');

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/廢棄後不可復原/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: '取消' }));

    expect(recorded.statusPatches).toHaveLength(1);
    expect(statusSelect).toHaveValue('active');

    // 再次切換為 deprecated 并確認送出
    await user.selectOptions(statusSelect, 'deprecated');
    const confirmDialog = await screen.findByRole('dialog');
    await user.click(within(confirmDialog).getByRole('button', { name: '確認廢棄' }));

    await waitFor(() => {
      expect(recorded.statusPatches).toHaveLength(2);
    });
    expect(recorded.statusPatches[1]).toEqual({
      termId: 5,
      body: { status: 'deprecated' },
    });
    await waitFor(() => {
      expect(screen.getByLabelText('變更 雙因素認證 狀態')).toBeDisabled();
    });
  });

  it('支援 ?tab=pending 直達待審別名分頁與鍵盤快捷鍵 J/K/A/R（輸入框內不觸發）', async () => {
    const user = userEvent.setup();
    const recorded = setupGlossaryState([
      makeTerm({
        id: 1,
        canonical_term: '零信任',
        aliases: [
          makeAlias({
            id: 201,
            alias_text: '零新任',
            source: 'llm_auto',
            occurrence_count: 7,
            confidence_score: 0.94,
            is_verified: false,
          }),
          makeAlias({
            id: 202,
            alias_text: '零信人',
            source: 'human_review',
            occurrence_count: 3,
            confidence_score: 0.78,
            is_verified: false,
          }),
        ],
      }),
      makeTerm({
        id: 2,
        canonical_term: 'EDR',
        aliases: [
          makeAlias({
            id: 203,
            alias_text: '一低阿',
            source: 'llm_auto',
            occurrence_count: 5,
            confidence_score: 0.91,
            is_verified: false,
          }),
        ],
      }),
    ]);

    renderAppAt(['/studio/glossary?tab=pending']);

    // 確認在待審分頁並依信心高至低排序：零新任 (0.94) -> 一低阿 (0.91) -> 零信人 (0.78)
    expect(await screen.findByText('零新任')).toBeInTheDocument();
    expect(screen.getByLabelText('快捷鍵說明')).toBeInTheDocument();
    expect(screen.getByText('目前焦點：第 1／3 筆')).toBeInTheDocument();

    const table = screen.getByRole('table', { name: '待審別名列表' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows[0]).toHaveAttribute('data-focused', 'true');
    expect(within(rows[0]).getByText('零新任')).toBeInTheDocument();
    expect(within(rows[1]).getByText('一低阿')).toBeInTheDocument();
    expect(within(rows[2]).getByText('零信人')).toBeInTheDocument();

    // 焦點在搜尋輸入框時，按 j / a / r 不應觸發快捷鍵
    const searchInput = screen.getByLabelText('搜尋待審別名或標準詞');
    await user.click(searchInput);
    await user.keyboard('jar');
    expect(searchInput).toHaveValue('jar');
    expect(recorded.verifyCalls).toHaveLength(0);
    expect(recorded.deleteAliasIds).toHaveLength(0);

    await user.clear(searchInput);
    searchInput.blur();

    // J 移到下一筆（第 2 筆：一低阿），K 移回上一筆，再 J 移回第 2 筆
    await user.keyboard('j');
    expect(screen.getByText('目前焦點：第 2／3 筆')).toBeInTheDocument();
    await user.keyboard('k');
    expect(screen.getByText('目前焦點：第 1／3 筆')).toBeInTheDocument();
    await user.keyboard('j');
    expect(screen.getByText('目前焦點：第 2／3 筆')).toBeInTheDocument();

    // A 核准目前選取列（一低阿）
    await user.keyboard('a');
    await waitFor(() => {
      expect(recorded.verifyCalls).toEqual([
        { termId: 2, body: { alias_text: '一低阿' } },
      ]);
    });
    await waitFor(() => {
      expect(screen.queryByText('一低阿')).not.toBeInTheDocument();
    });

    // J 移到「零信人」，R 駁回刪除
    await user.keyboard('j');
    expect(screen.getByText('目前焦點：第 2／2 筆')).toBeInTheDocument();
    await user.keyboard('r');
    await waitFor(() => {
      expect(recorded.deleteAliasIds).toEqual([202]);
    });
    await waitFor(() => {
      expect(screen.queryByText('零信人')).not.toBeInTheDocument();
    });
  });

  it('維護頁必先試算預覽（dry_run=true），條件變動清空預覽，確認對話框後才執行（dry_run=false）', async () => {
    const user = userEvent.setup();
    const revokePayloads: Schemas['RevokeAliasesRequest'][] = [];

    server.use(
      http.post('/api/v1/glossary/revoke', async ({ request }) => {
        const body = (await request.json()) as Schemas['RevokeAliasesRequest'];
        revokePayloads.push(body);

        if (body.dry_run) {
          const resp: Schemas['RevokeAliasesResponse'] = {
            dry_run: true,
            created_by: body.created_by,
            source: body.source,
            since: body.since ?? null,
            affected_count: 2,
            deleted: 0,
            aliases: [
              {
                id: 301,
                term_id: 1,
                alias_text: '身份證號',
                source: body.source,
                created_by: body.created_by,
                last_seen_at: '2026-12-10T18:12:00Z',
                canonical_term: '身分驗證',
                is_verified: false,
              },
              {
                id: 302,
                term_id: 2,
                alias_text: '高進分流',
                source: body.source,
                created_by: body.created_by,
                last_seen_at: '2026-12-08T11:05:00Z',
                canonical_term: 'SOC 告警分流',
                is_verified: true,
              },
            ],
          };
          return HttpResponse.json(resp);
        }

        const execResp: Schemas['RevokeAliasesResponse'] = {
          dry_run: false,
          created_by: body.created_by,
          source: body.source,
          since: body.since ?? null,
          affected_count: 2,
          deleted: 2,
          aliases: [],
        };
        return HttpResponse.json(execResp);
      }),
    );

    renderAppAt(['/studio/maintenance']);

    const executeBtn = screen.getByRole('button', { name: /確認執行撤銷/ });
    expect(executeBtn).toBeDisabled();

    const createdByInput = screen.getByLabelText(/建立者/);
    const sinceInput = screen.getByLabelText(/起始時間/);
    const sourceSelect = screen.getByLabelText(/來源/);

    await user.type(createdByInput, 'llm_pipeline');
    await user.type(sinceInput, '2026-12-01T00:00:00');
    await user.selectOptions(sourceSelect, 'llm_auto');

    // 第一步：試算預覽 (dry_run: true)
    await user.click(screen.getByRole('button', { name: '試算預覽' }));

    await waitFor(() => {
      expect(revokePayloads).toHaveLength(1);
    });
    expect(revokePayloads[0]).toEqual({
      created_by: 'llm_pipeline',
      since: '2026-12-01T00:00:00',
      source: 'llm_auto',
      dry_run: true,
    });
    expect(await screen.findByText('身份證號')).toBeInTheDocument();
    expect(screen.getByText('高進分流')).toBeInTheDocument();
    expect(screen.getByText('共 2 筆')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /確認執行撤銷/ })).toBeEnabled();

    // 條件變動時清空先前的試算結果，強制重新試算
    await user.selectOptions(sourceSelect, 'human_review');
    expect(screen.queryByText('身份證號')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /確認執行撤銷/ })).toBeDisabled();

    // 重新試算
    await user.click(screen.getByRole('button', { name: '試算預覽' }));
    expect(await screen.findByText('身份證號')).toBeInTheDocument();

    // 第二步：點擊執行並經 ConfirmDialog 二次確認 (dry_run: false)
    await user.click(screen.getByRole('button', { name: /確認執行撤銷/ }));
    const confirmDialog = await screen.findByRole('dialog');
    await user.click(within(confirmDialog).getByRole('button', { name: '確認執行撤銷' }));

    await waitFor(() => {
      expect(revokePayloads).toHaveLength(3);
    });
    expect(revokePayloads[2]).toEqual({
      created_by: 'llm_pipeline',
      since: '2026-12-01T00:00:00',
      source: 'human_review',
      dry_run: false,
    });
    expect(await screen.findByText('已完成批次撤銷，共刪除 2 筆別名')).toBeInTheDocument();
  });

  it('維護頁試算結果為 0 筆時，不可執行撤銷', async () => {
    const user = userEvent.setup();
    server.use(
      http.post('/api/v1/glossary/revoke', async ({ request }) => {
        const body = (await request.json()) as Schemas['RevokeAliasesRequest'];
        const resp: Schemas['RevokeAliasesResponse'] = {
          dry_run: true,
          created_by: body.created_by,
          source: body.source,
          since: body.since ?? null,
          affected_count: 0,
          deleted: 0,
          aliases: [],
        };
        return HttpResponse.json(resp);
      }),
    );

    renderAppAt(['/studio/maintenance']);
    await user.type(screen.getByLabelText(/建立者/), 'nobody');
    await user.click(screen.getByRole('button', { name: '試算預覽' }));

    expect(await screen.findByText('沒有符合條件的誤聽別名')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /確認執行撤銷/ })).toBeDisabled();
  });
});
