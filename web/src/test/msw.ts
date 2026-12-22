import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import {
  makeGlossaryDomainsResponse,
  makeGlossaryStats,
  makeJob,
  makeJobSpeakerVoiceprints,
  makePipelineSettings,
  makeSettingsAsr,
  makeSettingsLlm,
  makeSystemStatus,
  makeVoiceprintProfileDetail,
  makeVoiceprintSettings,
} from './factories';

export const defaultHandlers = [
  http.get('/health', () => HttpResponse.json({ status: 'ok' })),
  http.get('/api/v1/system/status', () => HttpResponse.json(makeSystemStatus())),
  http.get('/api/v1/settings/llm', () => HttpResponse.json(makeSettingsLlm())),
  http.post('/api/v1/settings/llm/models', () =>
    HttpResponse.json({
      ok: true,
      models: ['qwen3-14b'],
      latency_ms: 10,
      locality: 'local',
      error: null,
    }),
  ),
  http.get('/api/v1/settings/asr', () => HttpResponse.json(makeSettingsAsr())),
  http.put('/api/v1/settings/asr', () => HttpResponse.json(makeSettingsAsr())),
  http.post('/api/v1/settings/asr/models', () =>
    HttpResponse.json({
      ok: true,
      models: ['gemini-transcribe-1', 'whisper-1'],
      recommended_models: ['gemini-transcribe-1', 'whisper-1'],
      latency_ms: 11,
      locality: 'cloud',
      error: null,
    }),
  ),
  http.post('/api/v1/settings/asr/test', () =>
    HttpResponse.json({
      ok: true,
      latency_ms: 12,
      message: '模型 gemini-transcribe-1 驗證成功',
      summary: 'gemini-transcribe-1',
      locality: 'cloud',
      error: null,
    }),
  ),
  http.get('/api/v1/settings/pipeline', () =>
    HttpResponse.json(
      makePipelineSettings({
        domain: null,
        docx: false,
        effective_docx: false,
        no_summary: false,
        effective_no_summary: false,
      }),
    ),
  ),
  http.get('/api/v1/jobs', () =>
    HttpResponse.json({
      jobs: [makeJob()],
      total: 1,
      limit: 50,
      offset: 0,
    }),
  ),
  http.get('/api/v1/glossary/stats', () => HttpResponse.json(makeGlossaryStats())),
  http.get('/api/v1/glossary/domains', () => HttpResponse.json(makeGlossaryDomainsResponse())),
  http.get('/api/v1/voiceprints/profiles', () =>
    HttpResponse.json({ profiles: [], total: 0 }),
  ),
  http.get('/api/v1/voiceprints/profiles/:profileId', ({ params }) =>
    HttpResponse.json(
      makeVoiceprintProfileDetail({ profile_id: String(params.profileId) }),
    ),
  ),
  http.get('/api/v1/voiceprints/settings', () =>
    HttpResponse.json(makeVoiceprintSettings()),
  ),
  http.get('/api/v1/jobs/:jobId/speakers/voiceprints', ({ params }) =>
    HttpResponse.json(
      makeJobSpeakerVoiceprints({ job_id: String(params.jobId) }),
    ),
  ),
  http.post('/api/v1/jobs/:jobId/audio-token', ({ params }) =>
    HttpResponse.json({
      token: `mock-audio-token-${String(params.jobId)}`,
      expires_in_sec: 600,
    }),
  ),
  http.post('/api/v1/jobs/:jobId/cancel', ({ params }) =>
    HttpResponse.json(
      {
        job_id: String(params.jobId),
        job_status: 'cancelling',
      },
      { status: 202 },
    ),
  ),
  http.post('/api/v1/jobs/:jobId/summarize/cancel', ({ params }) =>
    HttpResponse.json(
      {
        job_id: String(params.jobId),
        summary_status: 'cancelling',
      },
      { status: 202 },
    ),
  ),
];

export const server = setupServer(...defaultHandlers);
