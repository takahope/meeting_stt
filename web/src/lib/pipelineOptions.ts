import type { Schemas } from '../api/client';

export const KNOWN_ENGINES = ['cohere', 'breeze', 'qwen3'] as const;
export type EngineLanguageKey = string;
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

export interface AsrEngineOption {
  spec: string;
  model: string | null;
  effective_locality: 'local' | 'cloud';
  supports_word_timestamps: boolean;
  supports_auto_language: boolean;
}

export function buildAsrEngineOptions(
  settings: Schemas['SettingsAsrResponse'] | undefined,
  additionalSpecs: string[] = [],
): AsrEngineOption[] {
  const options: AsrEngineOption[] = (settings?.builtins ?? KNOWN_ENGINES.map((name) => ({
    name,
    effective_locality: 'local' as const,
    supports_biasing: name !== 'cohere',
    supports_word_timestamps: true,
    supports_auto_language: name !== 'cohere',
  }))).map((engine) => ({
    spec: engine.name,
    model: null,
    effective_locality: engine.effective_locality,
    supports_word_timestamps: engine.supports_word_timestamps,
    supports_auto_language: engine.supports_auto_language,
  }));

  for (const provider of settings?.providers ?? []) {
    options.push({
      spec: `asr:${provider.name}`,
      model: provider.model,
      effective_locality: provider.effective_locality,
      supports_word_timestamps: provider.supports_word_timestamps,
      supports_auto_language: true,
    });
  }

  const knownSpecs = new Set(options.map((option) => option.spec));
  for (const spec of additionalSpecs) {
    if (!spec || knownSpecs.has(spec)) continue;
    options.push({
      spec,
      model: null,
      effective_locality: spec.startsWith('asr:') ? 'cloud' : 'local',
      supports_word_timestamps: true,
      supports_auto_language: spec !== 'cohere',
    });
    knownSpecs.add(spec);
  }
  return options;
}

export function cloudEngineSpecs(
  engines: string[],
  options: AsrEngineOption[],
): string[] {
  const cloud = new Set(
    options.filter((option) => option.effective_locality === 'cloud').map((option) => option.spec),
  );
  return engines.filter((engine) => cloud.has(engine));
}
