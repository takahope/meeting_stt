import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { apiRequest, type Schemas } from '../../api/client';

export type VoiceprintProfile = Schemas['VoiceprintProfileOut'];
export type VoiceprintProfilesResponse = Schemas['VoiceprintProfilesResponse'];
export type VoiceprintProfileDetail = Schemas['VoiceprintProfileDetailOut'];
export type VoiceprintSample = Schemas['VoiceprintSampleOut'];
export type VoiceprintPrototypeSummary = Schemas['VoiceprintPrototypeSummaryOut'];
export type CreateVoiceprintProfileRequest = Schemas['CreateVoiceprintProfileRequest'];
export type UpdateVoiceprintProfileRequest = Schemas['UpdateVoiceprintProfileRequest'];
export type DeleteVoiceprintProfileResponse = Schemas['DeleteVoiceprintProfileResponse'];
export type UploadVoiceprintSampleResponse = Schemas['UploadVoiceprintSampleResponse'];
export type ImportJobSampleRequest = Schemas['ImportJobSampleRequest'];
export type DeleteVoiceprintSampleResponse = Schemas['DeleteVoiceprintSampleResponse'];
export type VoiceprintSettings = Schemas['VoiceprintSettingsOut'];
export type PutVoiceprintSettingsRequest = Schemas['PutVoiceprintSettingsRequest'];
export type VoiceprintTestMatchResponse = Schemas['VoiceprintTestMatchResponse'];
export type VoiceprintCandidate = Schemas['VoiceprintCandidateOut'];
export type RecomputeVoiceprintsResponse = Schemas['RecomputeVoiceprintsResponse'];
export type JobSpeakerVoiceprint = Schemas['JobSpeakerVoiceprintOut'];
export type JobSpeakersVoiceprintsResponse = Schemas['JobSpeakersVoiceprintsResponse'];
export type ConfirmJobSpeakerItem = Schemas['ConfirmJobSpeakerItem'];
export type ConfirmJobSpeakersRequest = Schemas['ConfirmJobSpeakersRequest'];
export type ConfirmJobSpeakersResponse = Schemas['ConfirmJobSpeakersResponse'];

export const SAMPLE_LANGUAGE_OPTIONS = [
  { value: 'zh', label: '中文 (zh)' },
  { value: 'en', label: '英文 (en)' },
  { value: 'ja', label: '日文 (ja)' },
  { value: 'unknown', label: '未指定 (unknown)' },
] as const;

export const TEST_MATCH_LANGUAGE_OPTIONS = [
  { value: 'zh', label: '中文 (zh)' },
  { value: 'en', label: '英文 (en)' },
  { value: 'ja', label: '日文 (ja)' },
  { value: 'auto', label: '自動偵測 (auto)' },
] as const;

export const VOICEPRINT_AUDIO_ACCEPT =
  '.m4a,.mp3,.wav,.mp4,.aac,.flac,.ogg,.mov,.webm,.mkv,.m4v';

export const VOICEPRINT_AUDIO_EXTENSIONS = [
  '.m4a',
  '.mp3',
  '.mp4',
  '.wav',
  '.aac',
  '.flac',
  '.ogg',
  '.mov',
  '.webm',
  '.mkv',
  '.m4v',
] as const;

export function hasSupportedVoiceprintAudioExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return VOICEPRINT_AUDIO_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export function formatVoiceprintModelLabel(model: string): string {
  switch (model) {
    case 'campplus_zh_en_advanced':
      return 'CAM++ 共用模型';
    case 'pyannote_community_1':
    case 'pyannote-community-1':
      return 'pyannote 原生模型';
    default:
      return model;
  }
}

export function formatSampleLanguageLabel(language: string): string {
  switch (language) {
    case 'zh':
      return '中文';
    case 'en':
      return '英文';
    case 'ja':
      return '日文';
    case 'unknown':
    default:
      return '未指定';
  }
}

export function formatSampleSourceLabel(sourceType: string): string {
  switch (sourceType) {
    case 'enrollment_upload':
      return '手動上傳';
    case 'job_confirmed':
      return '任務匯入／確認';
    default:
      return sourceType;
  }
}

export function voiceprintSampleAudioUrl(sampleId: string): string {
  return `/api/v1/voiceprints/samples/${encodeURIComponent(sampleId)}/audio`;
}

export function jobSpeakerAudioUrl(jobId: string, speakerLabel: string): string {
  return `/api/v1/jobs/${encodeURIComponent(jobId)}/speakers/${encodeURIComponent(speakerLabel)}/audio`;
}

// eslint-disable-next-line no-control-regex
const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F\p{C}]/u;

export function validateVoiceprintProfileName(
  raw: string,
): { valid: true; name: string } | { valid: false; error: string } {
  if (CONTROL_CHAR_RE.test(raw)) {
    return { valid: false, error: '人物名稱不可包含控制字元' };
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, error: '請輸入人物名稱' };
  }
  if (trimmed.length > 100) {
    return { valid: false, error: '人物名稱長度不可超過 100 個字元' };
  }
  return { valid: true, name: trimmed };
}

export function validateThresholdValue(
  raw: string,
  label: string,
): { valid: true; value: number } | { valid: false; error: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, error: `請輸入${label}` };
  }
  const n = Number(trimmed);
  if (!Number.isFinite(n) || n <= 0 || n > 1) {
    return { valid: false, error: `${label}須為大於 0 且小於等於 1 的數值` };
  }
  return { valid: true, value: n };
}

export function validateMarginValue(
  raw: string,
  label: string,
): { valid: true; value: number } | { valid: false; error: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { valid: false, error: `請輸入${label}` };
  }
  const n = Number(trimmed);
  if (!Number.isFinite(n) || n < 0 || n > 1) {
    return { valid: false, error: `${label}須為介於 0 與 1 之間的數值` };
  }
  return { valid: true, value: n };
}

export const voiceprintKeys = {
  all: ['voiceprints'] as const,
  profiles: () => [...voiceprintKeys.all, 'profiles'] as const,
  profile: (profileId: string) => [...voiceprintKeys.all, 'profile', profileId] as const,
  settings: () => [...voiceprintKeys.all, 'settings'] as const,
  jobSpeakers: (jobId: string) => ['job', jobId, 'speakers', 'voiceprints'] as const,
};

function invalidateVoiceprintQueries(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: voiceprintKeys.all });
}

export function useVoiceprintProfilesQuery(enabled = true) {
  return useQuery({
    queryKey: voiceprintKeys.profiles(),
    enabled,
    queryFn: () =>
      apiRequest<VoiceprintProfilesResponse>('/api/v1/voiceprints/profiles', {
        silentStatuses: [404],
      }),
  });
}

export function useVoiceprintProfileDetailQuery(profileId: string | null, enabled = true) {
  return useQuery({
    queryKey: voiceprintKeys.profile(profileId ?? ''),
    enabled: Boolean(profileId) && enabled,
    queryFn: () =>
      apiRequest<VoiceprintProfileDetail>(
        `/api/v1/voiceprints/profiles/${encodeURIComponent(profileId!)}`,
      ),
  });
}

export function useCreateVoiceprintProfileMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateVoiceprintProfileRequest) =>
      apiRequest<VoiceprintProfile>('/api/v1/voiceprints/profiles', {
        method: 'POST',
        body: payload,
        silentStatuses: [400, 422],
      }),
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useUpdateVoiceprintProfileMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      profileId,
      body,
    }: {
      profileId: string;
      body: UpdateVoiceprintProfileRequest;
    }) =>
      apiRequest<VoiceprintProfile>(
        `/api/v1/voiceprints/profiles/${encodeURIComponent(profileId)}`,
        {
          method: 'PATCH',
          body,
          silentStatuses: [400, 404, 422],
        },
      ),
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useDeleteVoiceprintProfileMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (profileId: string) =>
      apiRequest<DeleteVoiceprintProfileResponse>(
        `/api/v1/voiceprints/profiles/${encodeURIComponent(profileId)}`,
        {
          method: 'DELETE',
        },
      ),
    onSuccess: (_res, profileId) => {
      queryClient.removeQueries({ queryKey: voiceprintKeys.profile(profileId) });
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useUploadVoiceprintSampleMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      profileId,
      audio,
      language,
    }: {
      profileId: string;
      audio: File;
      language: string;
    }) => {
      const formData = new FormData();
      formData.append('audio', audio);
      formData.append('language', language);
      return apiRequest<UploadVoiceprintSampleResponse>(
        `/api/v1/voiceprints/profiles/${encodeURIComponent(profileId)}/samples`,
        {
          method: 'POST',
          body: formData,
          silentStatuses: [400, 404, 422],
        },
      );
    },
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useImportVoiceprintSampleFromJobMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      profileId,
      body,
    }: {
      profileId: string;
      body: ImportJobSampleRequest;
    }) =>
      apiRequest<UploadVoiceprintSampleResponse>(
        `/api/v1/voiceprints/profiles/${encodeURIComponent(profileId)}/samples/from-job`,
        {
          method: 'POST',
          body,
          silentStatuses: [400, 404, 409, 422],
        },
      ),
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useDeleteVoiceprintSampleMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sampleId: string) =>
      apiRequest<DeleteVoiceprintSampleResponse>(
        `/api/v1/voiceprints/samples/${encodeURIComponent(sampleId)}`,
        {
          method: 'DELETE',
        },
      ),
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useVoiceprintSettingsQuery() {
  return useQuery({
    queryKey: voiceprintKeys.settings(),
    queryFn: () => apiRequest<VoiceprintSettings>('/api/v1/voiceprints/settings'),
  });
}

export function useUpdateVoiceprintSettingsMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: PutVoiceprintSettingsRequest) =>
      apiRequest<VoiceprintSettings>('/api/v1/voiceprints/settings', {
        method: 'PUT',
        body: payload,
        silentStatuses: [400, 422],
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(voiceprintKeys.settings(), updated);
      invalidateVoiceprintQueries(queryClient);
      void queryClient.invalidateQueries({ queryKey: ['settings', 'pipeline'] });
    },
  });
}

export function useTestVoiceprintMatchMutation() {
  return useMutation({
    mutationFn: ({ audio, language }: { audio: File; language: string }) => {
      const formData = new FormData();
      formData.append('audio', audio);
      formData.append('language', language);
      return apiRequest<VoiceprintTestMatchResponse>('/api/v1/voiceprints/test-match', {
        method: 'POST',
        body: formData,
        silentStatuses: [400, 422],
      });
    },
  });
}

export function useRecomputeVoiceprintsMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<RecomputeVoiceprintsResponse>('/api/v1/voiceprints/recompute', {
        method: 'POST',
      }),
    onSuccess: () => {
      invalidateVoiceprintQueries(queryClient);
    },
  });
}

export function useJobSpeakersVoiceprintsQuery(jobId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: voiceprintKeys.jobSpeakers(jobId ?? ''),
    enabled: Boolean(jobId) && enabled,
    queryFn: () =>
      apiRequest<JobSpeakersVoiceprintsResponse>(
        `/api/v1/jobs/${encodeURIComponent(jobId!)}/speakers/voiceprints`,
        { silentStatuses: [404] },
      ),
  });
}

export function useConfirmJobSpeakersMutation(jobId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ConfirmJobSpeakersRequest) =>
      apiRequest<ConfirmJobSpeakersResponse>(
        `/api/v1/jobs/${encodeURIComponent(jobId)}/speakers/confirm`,
        {
          method: 'POST',
          body: payload,
          silentStatuses: [400, 404, 409, 422],
        },
      ),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', jobId] }),
        queryClient.invalidateQueries({ queryKey: ['jobs'] }),
        queryClient.invalidateQueries({ queryKey: ['job-file', jobId], refetchType: 'all' }),
        queryClient.invalidateQueries({ queryKey: ['job-segments', jobId] }),
        queryClient.invalidateQueries({ queryKey: voiceprintKeys.jobSpeakers(jobId) }),
        queryClient.invalidateQueries({ queryKey: voiceprintKeys.all }),
      ]);
    },
  });
}
