import type { Schemas } from '../../api/client';
import {
  STAGE_LABELS,
  downloadJobFile,
  formatDuration,
  formatFileSize,
  isJobActive,
  isSummaryActive,
  parseStageProgress,
} from '../../lib/jobUtils';

export {
  STAGE_LABELS,
  downloadJobFile,
  formatDuration,
  formatFileSize,
  isSummaryActive,
  parseStageProgress,
};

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

export function getStageSequenceForJob(job: Pick<JobOut, 'diarization_enabled'>) {
  if (job.diarization_enabled === false) {
    return STAGE_SEQUENCE.filter((s) => s.key !== 'diarizing');
  }
  return STAGE_SEQUENCE;
}

const ONECLICK_STAGE_LABELS: Record<string, string> = Object.fromEntries(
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

export function formatStageProgressText(
  stage: string | null | undefined,
  progress: { done: number; total: number } | null,
): string | null {
  if (!stage || !progress) return null;
  const short =
    STAGE_SHORT_LABELS[stage] ?? ONECLICK_STAGE_LABELS[stage] ?? STAGE_LABELS[stage] ?? stage;
  return `${short} ${progress.done}/${progress.total} 批`;
}

export function computeJobProgressPercent(job: JobOut): number {
  if (job.job_status === 'llm_done' || job.job_status === 'human_reviewed') {
    return 100;
  }
  if (
    job.job_status === 'queued' ||
    job.job_status === 'pending' ||
    job.job_status === 'cancelled' ||
    !job.stage
  ) {
    return 0;
  }
  const stages = getStageSequenceForJob(job);
  const idx = stages.findIndex((s) => s.key === job.stage);
  if (idx < 0) return 0;
  const slice = 100 / stages.length;
  const base = idx * slice;
  const sp = parseStageProgress(job.stage_progress);
  if (sp) {
    const ratio = Math.min(1, Math.max(0, sp.done / sp.total));
    return Math.min(99, Math.round(base + ratio * slice));
  }
  return Math.round(base + slice * 0.5);
}

export function formatJobListStatus(job: JobOut): string {
  if (!isJobActive(job.job_status) && isSummaryActive(job.summary_status)) {
    switch (job.summary_status) {
      case 'cancelling':
        return '停止總結中…';
      case 'queued':
        return typeof job.summary_queue_position === 'number'
          ? `總結排隊中（前面 ${job.summary_queue_position} 個）`
          : '總結排隊中';
      case 'running':
        return job.llm_loading ? '補產總結 · 載入模型中' : '補產總結中';
      default:
        break;
    }
  }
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
      const stageLabel = job.stage
        ? ONECLICK_STAGE_LABELS[job.stage] ?? STAGE_LABELS[job.stage] ?? job.stage
        : '';
      const sp = parseStageProgress(job.stage_progress);
      if (stageLabel && sp) {
        return `處理中 · ${stageLabel} ${sp.done}/${sp.total}`;
      }
      if (stageLabel) {
        return `處理中 · ${stageLabel}`;
      }
      return '處理中';
    }
    case 'cancelling':
      return '停止中…';
    case 'cancelled':
      return '已停止';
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
  return isJobActive(status);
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

const TRANSCRIPT_HEADER_RE = /^\*\*\[([^\]]+)\](?: \[([^\]\n]+)\])?\*\*$/;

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
        speaker: match[2] ?? '',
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

export function extractStartTime(timeRange: string): string {
  // timeRange: "00:03:51,000 - 00:08:12,000"  → "00:03:51"
  const match = /^(\d{2}:\d{2}:\d{2})/.exec(timeRange);
  return match ? match[1] : timeRange;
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
