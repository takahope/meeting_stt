import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiRequest, type Schemas } from '../../api/client';

export type GlossaryTerm = Schemas['GlossaryTermOut'];
export type GlossaryAlias = Schemas['GlossaryAliasOut'];
export type GlossaryTermsResponse = Schemas['GlossaryTermsResponse'];
export type GlossaryStats = Schemas['GlossaryStatsResponse'];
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

export const ALIAS_SOURCE_OPTIONS = [
  'llm_auto',
  'human_review',
  'ground_truth',
  'manual_seed',
  'learn_reference',
] as const;

export const glossaryKeys = {
  all: ['glossary'] as const,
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
      void queryClient.invalidateQueries({ queryKey: glossaryKeys.all });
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
