import type { Schemas } from '../../api/client';
import {
  STAGE_LABELS,
  downloadJobFile,
  formatDuration,
  formatFileSize,
  parseSrtBlocks,
  parseStageProgress,
  type SrtBlock,
  type StageProgressInfo,
} from '../../lib/jobUtils';

export {
  STAGE_LABELS,
  downloadJobFile,
  formatDuration,
  formatFileSize,
  parseSrtBlocks,
  parseStageProgress,
  type SrtBlock,
  type StageProgressInfo,
};

export type JobOut = Schemas['JobOut'];

export const ACTIVE_JOB_STATUSES = new Set(['queued', 'running', 'pending']);

export function isJobActive(status: string): boolean {
  return ACTIVE_JOB_STATUSES.has(status);
}

export function isSummaryActive(summaryStatus?: string | null): boolean {
  return summaryStatus === 'queued' || summaryStatus === 'running';
}

export function isJobBusy(job: Pick<JobOut, 'job_status' | 'summary_status'>): boolean {
  return isJobActive(job.job_status) || isSummaryActive(job.summary_status);
}

export function getStageLabel(stage: string): string {
  return STAGE_LABELS[stage] ?? stage;
}

export function getJobDisplayTitle(job: Pick<JobOut, 'title' | 'output_stem' | 'audio_uri' | 'job_id'>): string {
  return job.title?.trim() || job.output_stem?.trim() || job.audio_uri?.trim() || job.job_id;
}

export function getJobKindLabel(kind: string): string {
  return kind === 'recording' ? '錄音' : 'raw_asr';
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const dd = String(d.getDate()).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const min = String(d.getMinutes()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd} ${hh}:${min}`;
}

export function formatElapsed(startedAt?: string | null, finishedAt?: string | null): string | null {
  if (!startedAt || !finishedAt) return null;
  const startMs = Date.parse(startedAt);
  const endMs = Date.parse(finishedAt);
  if (Number.isNaN(startMs) || Number.isNaN(endMs) || endMs < startMs) return null;
  const totalSec = Math.round((endMs - startMs) / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  if (mins === 0) return `${secs}s`;
  return `${String(mins).padStart(2, '0')}m ${String(secs).padStart(2, '0')}s`;
}

export const PREVIEW_ARTIFACT_TABS = [
  { kind: 'srt', label: '字幕 (.srt)', ext: 'srt' },
  { kind: 'transcript', label: '逐字稿 (.md)', ext: 'md' },
  { kind: 'summary', label: '會議總結', ext: 'md' },
  { kind: 'ensemble_report', label: '引擎比對報告', ext: 'md' },
] as const;

export type PreviewArtifactKind = (typeof PREVIEW_ARTIFACT_TABS)[number]['kind'];

export const DOCX_ARTIFACT_KINDS = [
  { kind: 'transcript_docx', label: '逐字稿 (.docx)', filenameSuffix: '_transcript.docx' },
  { kind: 'summary_docx', label: '會議總結 (.docx)', filenameSuffix: '_summary.docx' },
  { kind: 'ensemble_report_docx', label: '引擎比對報告 (.docx)', filenameSuffix: '_ensemble_report.docx' },
] as const;

export function getDefaultArtifactFilename(job: Pick<JobOut, 'output_stem' | 'job_id'>, kind: string): string {
  const stem = job.output_stem?.trim() || job.job_id;
  switch (kind) {
    case 'srt':
      return `${stem}.srt`;
    case 'transcript':
      return `${stem}_transcript.md`;
    case 'summary':
      return `${stem}_summary.md`;
    case 'ensemble_report':
      return `${stem}_ensemble_report.md`;
    case 'transcript_docx':
      return `${stem}_transcript.docx`;
    case 'summary_docx':
      return `${stem}_summary.docx`;
    case 'ensemble_report_docx':
      return `${stem}_ensemble_report.docx`;
    default:
      return `${stem}_${kind}`;
  }
}
