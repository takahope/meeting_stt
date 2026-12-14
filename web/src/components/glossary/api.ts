import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { apiRequest, type Schemas } from '../../api/client';

export type GlossaryTerm = Schemas['GlossaryTermOut'];
export type GlossaryAlias = Schemas['GlossaryAliasOut'];
export type GlossaryTermsResponse = Schemas['GlossaryTermsResponse'];
export type GlossaryStats = Schemas['GlossaryStatsResponse'];
export type GlossaryDomain = Schemas['GlossaryDomainOut'];
export type GlossaryDomainsResponse = Schemas['GlossaryDomainsResponse'];
export type CreateGlossaryDomainRequest = Schemas['CreateGlossaryDomainRequest'];
export type UpdateGlossaryDomainRequest = Schemas['UpdateGlossaryDomainRequest'];
export type DeleteGlossaryDomainResponse = Schemas['DeleteGlossaryDomainResponse'];
export type TermStatus = Schemas['UpdateTermStatusRequest']['status'];
export type RevokeAliasesRequest = Schemas['RevokeAliasesRequest'];
export type RevokeAliasesResponse = Schemas['RevokeAliasesResponse'];

export interface GlossaryTermsQueryParams {
  domain?: string;
  /** 後端預設 zh；未帶時只會列出中文詞條 */
  language?: string;
  status?: string;
  q?: string;
  pending?: boolean;
}

export interface PendingAliasRow {
  term: GlossaryTerm;
  alias: GlossaryAlias;
}

export const TERM_STATUS_META: Record<
  string,
  { label: string; tone: 'success' | 'warning' | 'danger' | 'neutral' }
> = {
  active: { label: '啟用中', tone: 'success' },
  candidate: { label: '候選', tone: 'warning' },
  deprecated: { label: '已廢棄', tone: 'danger' },
};

export const CREATE_DOMAIN_OPTION_VALUE = '__create_domain__' as const;

export const ALIAS_SOURCE_OPTIONS = [
  'llm_auto',
  'human_review',
  'ground_truth',
  'manual_seed',
  'learn_reference',
] as const;

export const glossaryKeys = {
  all: ['glossary'] as const,
  domains: () => [...glossaryKeys.all, 'domains'] as const,
  stats: (domain?: string) => [...glossaryKeys.all, 'stats', domain ?? ''] as const,
  terms: (params: GlossaryTermsQueryParams) =>
    [
      ...glossaryKeys.all,
      'terms',
      {
        domain: params.domain ?? '',
        language: params.language ?? '',
        status: params.status ?? '',
        q: params.q ?? '',
        pending: Boolean(params.pending),
      },
    ] as const,
};

const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F\p{C}]/u;

export function validateDomainName(
  raw: string,
): { valid: true; name: string } | { valid: false; error: string } {
  if (CONTROL_CHAR_RE.test(raw)) {
    return { valid: false, error: '領域名稱不可包含控制字元' };
  }
  if (raw.includes('/') || raw.includes('\\')) {
    return { valid: false, error: '領域名稱不可包含斜線（/ 或 \\）' };
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, error: '請輸入領域名稱' };
  }
  if (trimmed.length > 64) {
    return { valid: false, error: '領域名稱長度不可超過 64 個字元' };
  }
  return { valid: true, name: trimmed };
}

function invalidateGlossaryAndPipeline(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: glossaryKeys.domains() });
  void queryClient.invalidateQueries({ queryKey: ['glossary', 'stats'] });
  void queryClient.invalidateQueries({ queryKey: ['glossary', 'terms'] });
  void queryClient.invalidateQueries({ queryKey: ['settings', 'pipeline'] });
}

export function useGlossaryDomainsQuery() {
  return useQuery({
    queryKey: glossaryKeys.domains(),
    queryFn: () => apiRequest<GlossaryDomainsResponse>('/api/v1/glossary/domains'),
  });
}

export function useCreateGlossaryDomainMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateGlossaryDomainRequest) =>
      apiRequest<GlossaryDomain>('/api/v1/glossary/domains', {
        method: 'POST',
        body: payload,
        silentStatuses: [400, 409, 422],
      }),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useUpdateGlossaryDomainMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ name, body }: { name: string; body: UpdateGlossaryDomainRequest }) =>
      apiRequest<GlossaryDomain>(`/api/v1/glossary/domains/${encodeURIComponent(name)}`, {
        method: 'PATCH',
        body,
        silentStatuses: [400, 404, 409, 422],
      }),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useDeleteGlossaryDomainMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      name,
      mode,
      target_domain,
    }: {
      name: string;
      mode: 'delete_terms' | 'migrate';
      target_domain?: string | null;
    }) =>
      apiRequest<DeleteGlossaryDomainResponse>(
        `/api/v1/glossary/domains/${encodeURIComponent(name)}`,
        {
          method: 'DELETE',
          query: {
            mode,
            target_domain: mode === 'migrate' ? target_domain : undefined,
          },
          silentStatuses: [400, 404, 409, 422],
        },
      ),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useGlossaryStatsQuery(domain?: string) {
  return useQuery({
    queryKey: glossaryKeys.stats(domain),
    queryFn: () =>
      apiRequest<GlossaryStats>('/api/v1/glossary/stats', {
        query: { domain: domain || undefined },
      }),
  });
}

export function useGlossaryTermsQuery(params: GlossaryTermsQueryParams, enabled = true) {
  return useQuery({
    queryKey: glossaryKeys.terms(params),
    enabled,
    queryFn: () =>
      apiRequest<GlossaryTermsResponse>('/api/v1/glossary/terms', {
        query: {
          domain: params.domain || undefined,
          language: params.language || undefined,
          status: params.status || undefined,
          q: params.q || undefined,
          pending: params.pending ? true : undefined,
        },
      }),
  });
}

export function useCreateGlossaryTermMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: Schemas['CreateGlossaryTermRequest']) =>
      apiRequest<GlossaryTerm>('/api/v1/glossary/terms', {
        method: 'POST',
        body: payload,
      }),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useCreateGlossaryAliasMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      termId,
      body,
    }: {
      termId: number;
      body: Schemas['CreateAliasRequest'];
    }) =>
      apiRequest<Schemas['CreateAliasResponse']>(`/api/v1/glossary/terms/${termId}/aliases`, {
        method: 'POST',
        body,
      }),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useVerifyAliasMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ termId, aliasText }: { termId: number; aliasText: string }) =>
      apiRequest<Schemas['VerifyAliasResponse']>(
        `/api/v1/glossary/terms/${termId}/aliases/verify`,
        {
          method: 'POST',
          body: { alias_text: aliasText } satisfies Schemas['VerifyAliasRequest'],
        },
      ),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useUnverifyAliasMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ termId, aliasText }: { termId: number; aliasText: string }) =>
      apiRequest<Schemas['VerifyAliasResponse']>(
        `/api/v1/glossary/terms/${termId}/aliases/unverify`,
        {
          method: 'POST',
          body: { alias_text: aliasText } satisfies Schemas['VerifyAliasRequest'],
        },
      ),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useDeleteAliasMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (aliasId: number) =>
      apiRequest<Schemas['DeleteAliasResponse']>(`/api/v1/glossary/aliases/${aliasId}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useUpdateTermStatusMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ termId, status }: { termId: number; status: TermStatus }) =>
      apiRequest<Schemas['UpdateTermStatusResponse']>(
        `/api/v1/glossary/terms/${termId}/status`,
        {
          method: 'PATCH',
          body: { status } satisfies Schemas['UpdateTermStatusRequest'],
        },
      ),
    onSuccess: () => {
      invalidateGlossaryAndPipeline(queryClient);
    },
  });
}

export function useRevokeAliasesMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: RevokeAliasesRequest) =>
      apiRequest<RevokeAliasesResponse>('/api/v1/glossary/revoke', {
        method: 'POST',
        body,
      }),
    onSuccess: (_data, variables) => {
      if (!variables.dry_run) {
        void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
      }
    },
  });
}

export function flattenPendingAliases(terms: GlossaryTerm[]): PendingAliasRow[] {
  const rows: PendingAliasRow[] = [];
  for (const term of terms) {
    for (const alias of term.aliases) {
      if (!alias.is_verified) {
        rows.push({ term, alias });
      }
    }
  }
  rows.sort((a, b) => b.alias.confidence_score - a.alias.confidence_score);
  return rows;
}
