import type { Schemas } from '../../api/client';

export type JobOut = Schemas['JobOut'];

export const SUPPORTED_AUDIO_EXTENSIONS = ['.m4a', '.mp3', '.mp4', '.wav'] as const;

export const STAGE_SEQUENCE = [
  { key: 'transcribing', label: '轉錄', shortLabel: '轉錄' },
  { key: 'diarizing', label: '說話者辨識', shortLabel: '辨識' },
  { key: 'correcting', label: '融合校正', shortLabel: '校正' },
  { key: 'summarizing', label: '會議總結', shortLabel: '總結' },
  { key: 'exporting', label: '匯出', shortLabel: '匯出' },
] as const;

export type StageKey = (typeof STAGE_SEQUENCE)[number]['key'];

export const STAGE_LABELS: Record<string, string> = Object.fromEntries(
  STAGE_SEQUENCE.map((s) => [s.key, s.label]),
);

const STAGE_SHORT_LABELS: Record<string, string> = Object.fromEntries(
  STAGE_SEQUENCE.map((s) => [s.key, s.shortLabel]),
);

export function getJobDisplayName(job: Pick<JobOut, 'title' | 'audio_uri'>): string {
  const title = job.title?.trim();
  return title || job.audio_uri;
}

export function stripFileExtension(filename: string): string {
  const lastDot = filename.lastIndexOf('.');
  if (lastDot <= 0) return filename;
  return filename.slice(0, lastDot);
}

export function hasSupportedAudioExtension(filename: string): boolean {
  const lower = filename.toLowerCase();
  return SUPPORTED_AUDIO_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '—';
  }
  const totalSec = Math.floor(seconds);
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  return [hrs, mins, secs].map((n) => String(n).padStart(2, '0')).join(':');
}

export function formatElapsed(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '00:00';
  }
  const totalSec = Math.floor(seconds);
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hrs > 0) {
    return [hrs, mins, secs].map((n) => String(n).padStart(2, '0')).join(':');
  }
  return [mins, secs].map((n) => String(n).padStart(2, '0')).join(':');
}

export function formatCreatedAt(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  const hour = String(date.getHours()).padStart(2, '0');
  const minute = String(date.getMinutes()).padStart(2, '0');
  return `${month}-${day} ${hour}:${minute}`;
}

export function parseStageProgress(
  raw: { [key: string]: unknown } | null | undefined,
): { done: number; total: number } | null {
  if (!raw || typeof raw !== 'object') return null;
  const done = raw.done;
  const total = raw.total;
  if (
    typeof done === 'number' &&
    typeof total === 'number' &&
    Number.isFinite(done) &&
    Number.isFinite(total) &&
    total > 0
  ) {
    return { done: Math.max(0, Math.floor(done)), total: Math.floor(total) };
  }
  return null;
}

export function formatStageProgressText(
  stage: string | null | undefined,
  progress: { done: number; total: number } | null,
): string | null {
  if (!stage || !progress) return null;
  const short = STAGE_SHORT_LABELS[stage] ?? STAGE_LABELS[stage] ?? stage;
  return `${short} ${progress.done}/${progress.total} 批`;
}

export function computeJobProgressPercent(job: JobOut): number {
  if (job.job_status === 'llm_done' || job.job_status === 'human_reviewed') {
    return 100;
  }
  if (job.job_status === 'queued' || job.job_status === 'pending' || !job.stage) {
    return 0;
  }
  const idx = STAGE_SEQUENCE.findIndex((s) => s.key === job.stage);
  if (idx < 0) return 0;
  const slice = 100 / STAGE_SEQUENCE.length;
  const base = idx * slice;
  const sp = parseStageProgress(job.stage_progress);
  if (sp) {
    const ratio = Math.min(1, Math.max(0, sp.done / sp.total));
    return Math.min(99, Math.round(base + ratio * slice));
  }
  return Math.round(base + slice * 0.5);
}

export function formatJobListStatus(job: JobOut): string {
  switch (job.job_status) {
    case 'queued':
      return typeof job.queue_position === 'number'
        ? `排隊中（前面 ${job.queue_position} 個）`
        : '排隊中';
    case 'pending':
      return '待處理';
    case 'running': {
      if (job.llm_loading) {
        return '處理中 · 載入模型中';
      }
      const stageLabel = job.stage ? STAGE_LABELS[job.stage] ?? job.stage : '';
      const sp = parseStageProgress(job.stage_progress);
      if (stageLabel && sp) {
        return `處理中 · ${stageLabel} ${sp.done}/${sp.total}`;
      }
      if (stageLabel) {
        return `處理中 · ${stageLabel}`;
      }
      return '處理中';
    }
    case 'llm_done':
      return '已完成';
    case 'human_reviewed':
      return '已審閱定稿';
    case 'failed':
      return '失敗';
    default:
      return job.job_status;
  }
}

export function isJobInProgress(status: string | undefined): boolean {
  return status === 'queued' || status === 'running' || status === 'pending';
}

export function parseSpeakersFromParams(raw: unknown): Record<string, string> {
  if (typeof raw !== 'string' || !raw.trim()) return {};
  const result: Record<string, string> = {};
  for (const part of raw.split(',')) {
    const eqIdx = part.indexOf('=');
    if (eqIdx <= 0) continue;
    const label = part.slice(0, eqIdx).trim();
    const name = part.slice(eqIdx + 1).trim();
    if (label) {
      result[label] = name;
    }
  }
  return result;
}

export interface TranscriptBlock {
  timeRange: string;
  speaker: string;
  text: string;
}

const TRANSCRIPT_HEADER_RE = /^\*\*\[([^\]]+)\] \[([^\]\n]+)\]\*\*$/;

export function parseTranscriptBlocks(markdown: string): TranscriptBlock[] {
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  const blocks: TranscriptBlock[] = [];
  let current: { timeRange: string; speaker: string; lines: string[] } | null = null;

  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('<!--') && trimmed.endsWith('-->')) {
      continue;
    }
    const match = TRANSCRIPT_HEADER_RE.exec(trimmed);
    if (match) {
      if (current) {
        blocks.push({
          timeRange: current.timeRange,
          speaker: current.speaker,
          text: current.lines.join('\n').trim(),
        });
      }
      current = {
        timeRange: match[1],
        speaker: match[2],
        lines: [],
      };
    } else if (current) {
      current.lines.push(line);
    }
  }

  if (current) {
    blocks.push({
      timeRange: current.timeRange,
      speaker: current.speaker,
      text: current.lines.join('\n').trim(),
    });
  }

  return blocks;
}

const SPEAKER_LABEL_RE = /\bSPEAKER_\d+\b/g;

export function extractSpeakerLabelsFromTranscript(markdown: string): string[] {
  const seen = new Set<string>();
  for (const block of parseTranscriptBlocks(markdown)) {
    if (block.speaker && /^SPEAKER_\d+$/.test(block.speaker)) {
      seen.add(block.speaker);
    }
  }
  if (seen.size === 0) {
    const matches = markdown.match(SPEAKER_LABEL_RE);
    if (matches) {
      for (const m of matches) {
        seen.add(m);
      }
    }
  }
  return Array.from(seen);
}
