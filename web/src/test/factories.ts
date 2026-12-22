import type { Schemas } from '../api/client';

export function makeJob(overrides: Partial<Schemas['JobOut']> = {}): Schemas['JobOut'] {
  const availableFiles = overrides.available_files ?? ['transcript', 'srt', 'summary'];
  const jobStatus = overrides.job_status ?? 'llm_done';
  const defaultCanSummarize =
    (jobStatus === 'llm_done' || jobStatus === 'human_reviewed') &&
    !availableFiles.includes('summary');
  const summaryActive =
    overrides.summary_status === 'queued' ||
    overrides.summary_status === 'running' ||
    overrides.summary_status === 'cancelling';
  const defaultCanResummarize =
    !summaryActive &&
    (overrides.can_summarize !== undefined && !availableFiles.includes('summary')
      ? overrides.can_summarize
      : jobStatus === 'llm_done' || jobStatus === 'human_reviewed');
  const defaultResummarizeReason = summaryActive
    ? '此任務已有會議總結正在排隊或產生中'
    : overrides.can_summarize === false && !availableFiles.includes('summary')
      ? (overrides.summarize_disabled_reason ?? null)
      : null;
  return {
    job_id: 'job-demo-001',
    audio_uri: 'sec_weekly.m4a',
    domain_tag: '資安',
    raw_asr_path: null,
    output_stem: 'sec_weekly',
    transcript_path: null,
    job_status: jobStatus,
    created_at: '2026-12-12T10:00:00+08:00',
    reviewed_at: null,
    available_files: availableFiles,
    error_message: null,
    started_at: '2026-12-12T10:00:02+08:00',
    finished_at: '2026-12-12T10:05:10+08:00',
    warnings: [],
    result_summary: null,
    request_params: {
      timing_engine: 'cohere',
      language: 'zh',
      domain: '資安',
    },
    asr_engines: [],
    title: '資安週會',
    kind: 'recording',
    audio_duration_sec: 1200,
    has_audio: true,
    has_playable_audio: true,
    stage: null,
    stage_progress: null,
    stage_started_at: null,
    llm_loading: false,
    queue_position: null,
    summary_status: null,
    summary_error: null,
    summary_updated_at: null,
    summary_queue_position: null,
    summary_retry_info: null,
    retry_info: null,
    can_summarize: defaultCanSummarize,
    summarize_disabled_reason: null,
    can_resummarize: defaultCanResummarize,
    resummarize_disabled_reason: defaultResummarizeReason,
    diarization_enabled: true,
    ...overrides,
  };
}

export function makeSystemStatus(
  overrides: Partial<Schemas['SystemStatusResponse']> = {},
): Schemas['SystemStatusResponse'] {
  return {
    ready: 'green',
    reasons: [],
    platform: {
      is_macos: true,
      mac_extras_ok: true,
      missing: [],
      os_platform: 'darwin',
      accelerator: 'mac',
      local_asr_ready: true,
    },
    engines: [
      { name: 'cohere', importable: true, model_cached: true },
      { name: 'breeze', importable: true, model_cached: true },
      { name: 'qwen3', importable: true, model_cached: true },
    ],
    diarization: {
      name: 'nemotron3',
      importable: true,
      model_cached: true,
    },
    llm: [
      {
        name: 'correction_llm',
        spec: 'profile:qwen4',
        kind: 'llama-server',
        locality: 'local',
        state: 'ready',
        model_path: '/models/qwen4.gguf',
        port: 18080,
        rss_mb: 12000,
        idle_remaining_sec: 540,
      },
    ],
    glossary: {
      configured: true,
      ok: true,
      domain: '資安',
      term_count: 128,
      error: null,
    },
    queue: {
      queued: 0,
      running_job_id: null,
      cancelling: 0,
    },
    disk: {
      free_bytes: 120 * 1024 * 1024 * 1024,
    },
    memory: {
      total_bytes: 128 * 1024 * 1024 * 1024,
      used_bytes: 42 * 1024 * 1024 * 1024,
    },
    ...overrides,
  };
}

export function makeGlossaryDomain(
  overrides: Partial<Schemas['GlossaryDomainOut']> = {},
): Schemas['GlossaryDomainOut'] {
  return {
    name: '資安',
    description: '資訊安全與合規詞庫',
    term_count: 80,
    active_term_count: 72,
    alias_count: 200,
    verified_alias_count: 180,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-12T00:00:00Z',
    is_default: true,
    ...overrides,
  };
}

export function makeGlossaryDomainsResponse(
  domains: Schemas['GlossaryDomainOut'][] = [
    makeGlossaryDomain({ name: '資安', is_default: true }),
    makeGlossaryDomain({
      name: '半導體',
      description: '晶圓製造與封測術語',
      term_count: 48,
      active_term_count: 40,
      alias_count: 140,
      verified_alias_count: 115,
      is_default: false,
    }),
  ],
  overrides: Partial<Schemas['GlossaryDomainsResponse']> = {},
): Schemas['GlossaryDomainsResponse'] {
  const defaultDom = domains.find((d) => d.is_default)?.name ?? domains[0]?.name ?? '資安';
  return {
    domains,
    default_domain: defaultDom,
    total: domains.length,
    ...overrides,
  };
}

export function makeGlossaryStats(
  overrides: Partial<Schemas['GlossaryStatsResponse']> = {},
): Schemas['GlossaryStatsResponse'] {
  return {
    total_terms: 128,
    active_terms: 112,
    candidate_terms: 16,
    total_aliases: 340,
    verified_aliases: 295,
    domains: ['資安', '半導體'],
    ...overrides,
  };
}

export function makeSettingsLlm(
  overrides: Partial<Schemas['SettingsLlmResponse']> = {},
): Schemas['SettingsLlmResponse'] {
  return {
    privacy: 'local-only',
    llm: 'profile:lmstudio',
    correction_llm: 'profile:lmstudio',
    summary_llm: 'profile:lmstudio',
    config_path: '~/.config/meeting-stt/config.toml',
    presets: [
      { id: 'lmstudio', label: 'LM Studio', base_url: 'http://localhost:1234/v1' },
      { id: 'ollama', label: 'Ollama', base_url: 'http://localhost:11434/v1' },
    ],
    providers: [
      {
        name: 'lmstudio',
        kind: 'openai-compat',
        base_url: 'http://localhost:1234/v1',
        model: 'qwen3-14b',
        locality: null,
        effective_locality: 'local',
        api_key_set: false,
        api_key_masked: null,
        api_key_env: null,
        correction_reasoning_effort: null,
        summary_reasoning_effort: null,
        model_path: null,
        correction_thinking: false,
        summary_thinking: true,
        idle_timeout_min: 10,
        extra_args: [],
        temperature: null,
        top_p: null,
        top_k: null,
        min_p: null,
        max_tokens: null,
        context_size: null,
      },
    ],
    ...overrides,
  };
}

export function makeAsrProvider(
  overrides: Partial<Schemas['AsrProviderOut']> = {},
): Schemas['AsrProviderOut'] {
  return {
    name: 'remote-asr',
    kind: 'openai-audio-compat',
    model: 'whisper-1',
    auth_mode: 'ai-studio',
    project: null,
    location: null,
    mode: 'verbatim',
    base_url: 'https://api.openai.com/v1',
    api_key_env: null,
    locality: null,
    effective_locality: 'cloud',
    supports_word_timestamps: true,
    whole_audio: true,
    max_upload_mb: 24,
    timeout_sec: 120,
    has_api_key: false,
    api_key_masked: null,
    ...overrides,
  };
}

export function makeSettingsAsr(
  overrides: Partial<Schemas['SettingsAsrResponse']> = {},
): Schemas['SettingsAsrResponse'] {
  return {
    privacy: 'local-only',
    builtins: [
      { name: 'cohere', effective_locality: 'local', supports_biasing: false, supports_word_timestamps: true, supports_auto_language: false },
      { name: 'breeze', effective_locality: 'local', supports_biasing: true, supports_word_timestamps: true, supports_auto_language: true },
      { name: 'qwen3', effective_locality: 'local', supports_biasing: true, supports_word_timestamps: true, supports_auto_language: true },
    ],
    providers: [],
    presets: [
      { id: 'gemini-ai-studio', label: 'Google AI Studio', kind: 'gemini-transcribe', model: 'gemini-transcribe-1', auth_mode: 'ai-studio', base_url: null, project: null, location: null, supports_word_timestamps: true, whole_audio: true },
      { id: 'gemini-vertex', label: 'Google Vertex AI', kind: 'gemini-transcribe', model: 'gemini-transcribe-1', auth_mode: 'vertex-ai', base_url: null, project: null, location: 'global', supports_word_timestamps: true, whole_audio: true },
      { id: 'openai-whisper', label: 'OpenAI Whisper', kind: 'openai-audio-compat', model: 'whisper-1', auth_mode: 'ai-studio', base_url: 'https://api.openai.com/v1', project: null, location: null, supports_word_timestamps: true, whole_audio: true },
      { id: 'openai-gpt4o', label: 'OpenAI GPT-4o Transcribe', kind: 'openai-audio-compat', model: 'gpt-4o-transcribe', auth_mode: 'ai-studio', base_url: 'https://api.openai.com/v1', project: null, location: null, supports_word_timestamps: true, whole_audio: true },
      { id: 'groq-whisper', label: 'Groq Whisper', kind: 'openai-audio-compat', model: 'whisper-large-v3-turbo', auth_mode: 'ai-studio', base_url: 'https://api.groq.com/openai/v1', project: null, location: null, supports_word_timestamps: true, whole_audio: true },
    ],
    config_path: '~/.config/meeting-stt/config.toml',
    ...overrides,
  };
}

export function makePipelineSettings(
  overrides: Partial<Schemas['PipelineSettingsOut']> = {},
): Schemas['PipelineSettingsOut'] {
  return {
    engines: ['cohere', 'breeze', 'qwen3'],
    timing_engine: 'cohere',
    diarization: 'nemotron3',
    engine_concurrency: 3,
    language: 'zh',
    domain: '資安',
    correction_llm: 'profile:lmstudio',
    summary_llm: 'profile:lmstudio',
    no_summary: false,
    no_correction: false,
    docx: true,
    engine_languages: null,
    voiceprint_enabled: null,
    effective_engines: ['cohere', 'breeze', 'qwen3'],
    effective_timing_engine: 'cohere',
    effective_diarization: 'nemotron3',
    effective_engine_concurrency: 3,
    effective_language: 'zh',
    effective_domain: '資安',
    effective_no_summary: false,
    effective_no_correction: false,
    effective_docx: true,
    effective_engine_languages: {
      cohere: 'zh',
      breeze: 'zh',
      qwen3: 'zh',
    },
    effective_voiceprint_enabled: true,
    ...overrides,
  };
}

export function makeVoiceprintSample(
  overrides: Partial<Schemas['VoiceprintSampleOut']> = {},
): Schemas['VoiceprintSampleOut'] {
  return {
    sample_id: 'sample-001',
    profile_id: 'vp-001',
    source_type: 'enrollment_upload',
    source_job_id: null,
    source_speaker_label: null,
    language: 'zh',
    duration_sec: 8.5,
    embedding_models: ['campplus_zh_en_advanced'],
    created_at: '2026-12-12T10:30:00+08:00',
    ...overrides,
  };
}

export function makeVoiceprintProfile(
  overrides: Partial<Schemas['VoiceprintProfileOut']> = {},
): Schemas['VoiceprintProfileOut'] {
  return {
    profile_id: 'vp-001',
    display_name: '王經理',
    notes: '資安部門主管',
    sample_count: 1,
    prototype_models: ['campplus_zh_en_advanced'],
    created_at: '2026-12-12T10:00:00+08:00',
    updated_at: '2026-12-12T10:30:00+08:00',
    ...overrides,
  };
}

export function makeVoiceprintProfileDetail(
  overrides: Partial<Schemas['VoiceprintProfileDetailOut']> = {},
): Schemas['VoiceprintProfileDetailOut'] {
  const sampleCount = overrides.sample_count ?? overrides.samples?.length ?? 1;
  const protoModels = overrides.prototype_models ?? ['campplus_zh_en_advanced'];
  return {
    ...makeVoiceprintProfile({
      sample_count: sampleCount,
      prototype_models: protoModels,
      ...overrides,
    }),
    samples: overrides.samples ?? [makeVoiceprintSample()],
    prototypes:
      overrides.prototypes ??
      protoModels.map((model) => ({
        embedding_model: model,
        embedding_dim: model === 'pyannote_community_1' ? 256 : 192,
        sample_count: sampleCount,
        updated_at: '2026-12-12T10:30:00+08:00',
      })),
    ...overrides,
  };
}

export function makeVoiceprintSettings(
  overrides: Partial<Schemas['VoiceprintSettingsOut']> = {},
): Schemas['VoiceprintSettingsOut'] {
  return {
    enabled: true,
    campplus_threshold: 0.65,
    campplus_margin: 0.08,
    pyannote_threshold: 0.65,
    pyannote_margin: 0.08,
    ja_verified: false,
    ...overrides,
  };
}

export function makeSpeakerPreviewSegment(
  overrides: Partial<Schemas['SpeakerPreviewSegmentOut']> = {},
): Schemas['SpeakerPreviewSegmentOut'] {
  return {
    segment_id: 0,
    start: 1.0,
    end: 5.5,
    text: '各位同仁大家好，今天我們討論資安演練計畫。',
    ...overrides,
  };
}

export function makeJobSpeakerVoiceprint(
  overrides: Partial<Schemas['JobSpeakerVoiceprintOut']> = {},
): Schemas['JobSpeakerVoiceprintOut'] {
  const hasPreviewClip = overrides.has_preview_clip ?? true;
  const previewSegments = overrides.preview_segments ?? [];
  return {
    speaker_label: 'SPEAKER_00',
    display_name: null,
    status: 'unknown_low_confidence',
    matched_profile_id: null,
    matched_display_name: null,
    score: 0.52,
    margin: 0.04,
    embedding_model: 'campplus_zh_en_advanced',
    reason: '相似度低於門檻',
    candidates: [],
    has_preview_clip: hasPreviewClip,
    preview_segments: previewSegments,
    can_enroll_voiceprint:
      overrides.can_enroll_voiceprint ?? (hasPreviewClip || previewSegments.length > 0),
    confirmed_to_voiceprint: false,
    ...overrides,
  };
}

export function makeJobSpeakerVoiceprints(
  overrides: Partial<Schemas['JobSpeakersVoiceprintsResponse']> = {},
): Schemas['JobSpeakersVoiceprintsResponse'] {
  return {
    job_id: 'job-demo-001',
    diarization_enabled: true,
    has_playable_audio: true,
    speakers: [
      makeJobSpeakerVoiceprint({
        speaker_label: 'SPEAKER_00',
        display_name: '王經理',
        status: 'auto_matched',
        matched_profile_id: 'vp-001',
        matched_display_name: '王經理',
        score: 0.84,
        margin: 0.21,
        reason: '高信心自動識別',
        preview_segments: [makeSpeakerPreviewSegment()],
      }),
    ],
    ...overrides,
  };
}
