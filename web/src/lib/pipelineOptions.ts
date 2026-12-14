export const KNOWN_ENGINES = ['cohere', 'breeze', 'qwen3'] as const;
export type EngineLanguageKey = (typeof KNOWN_ENGINES)[number];
export const KNOWN_DIARIZATIONS = ['nemotron3', 'pyannote-community-1'] as const;

export const COHERE_LANGUAGE_OPTIONS = [
  { value: 'zh', label: '繁體中文 (zh)' },
  { value: 'en', label: 'English (en)' },
  { value: 'ja', label: '日本語 (ja)' },
] as const;

export const LANGUAGE_OPTIONS = [
  ...COHERE_LANGUAGE_OPTIONS,
  { value: 'auto', label: '自動偵測 (auto)' },
] as const;
