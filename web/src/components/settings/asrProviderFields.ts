import type { Schemas } from '../../api/client';

export type AsrProviderEditablePayload = Omit<Schemas['PutAsrProviderIn'], 'api_key'>;

export const ASR_PROVIDER_CAPABILITIES = {
  'gemini-transcribe': {
    fixedLocality: 'cloud',
    requiresBaseUrl: false,
    requiresVertexProject: true,
    apiKeyEnvPlaceholder: 'GEMINI_API_KEY',
  },
  'openai-audio-compat': {
    fixedLocality: null,
    requiresBaseUrl: true,
    requiresVertexProject: false,
    apiKeyEnvPlaceholder: 'OPENAI_API_KEY',
  },
} as const;

/** 共用 API 邊界投影，避免設定頁與編輯器各自維護欄位清單。 */
export function toPutAsrProvider(
  provider: AsrProviderEditablePayload,
): Schemas['PutAsrProviderIn'] {
  return {
    name: provider.name,
    kind: provider.kind,
    model: provider.model,
    auth_mode: provider.auth_mode,
    project: provider.project ?? null,
    location: provider.location ?? null,
    mode: provider.mode,
    base_url: provider.base_url ?? null,
    api_key_env: provider.api_key_env ?? null,
    locality: provider.locality ?? null,
    supports_word_timestamps: provider.supports_word_timestamps,
    whole_audio: provider.whole_audio,
    max_upload_mb: provider.max_upload_mb,
    timeout_sec: provider.timeout_sec,
  };
}

/** 未修改判定的唯一比較格式；秘密與唯讀中繼資料不納入。 */
export function comparableAsrProviderPayload(
  provider: AsrProviderEditablePayload,
): Schemas['PutAsrProviderIn'] {
  const editable = toPutAsrProvider(provider);
  const capability = ASR_PROVIDER_CAPABILITIES[editable.kind];
  return {
    ...editable,
    locality: capability.fixedLocality ?? editable.locality ?? null,
  };
}
