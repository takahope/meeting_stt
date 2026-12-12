import { ApiError, buildAuthHeaders, type Schemas } from '../../api/client';

export type JobOut = Schemas['JobOut'];

export const ACTIVE_JOB_STATUSES = new Set(['queued', 'running', 'pending']);

export function isJobActive(status: string): boolean {
  return ACTIVE_JOB_STATUSES.has(status);
}

export const STAGE_LABELS: Record<string, string> = {
  diarizing: '說話者辨識',
  transcribing: '多引擎轉錄',
  correcting: 'LLM 融合校正',
  exporting: '匯出產物',
  summarizing: '生成會議總結',
};

export function getStageLabel(stage: string): string {
  return STAGE_LABELS[stage] ?? stage;
}

export interface StageProgressInfo {
  done: number;
  total: number;
  percent: number;
}

export function parseStageProgress(
  progress?: Record<string, unknown> | null,
): StageProgressInfo | null {
  if (!progress) return null;
  const done = typeof progress.done === 'number' ? progress.done : null;
  const total = typeof progress.total === 'number' ? progress.total : null;
  if (done === null || total === null || total <= 0) return null;
  const percent = Math.min(100, Math.max(0, Math.round((done / total) * 100)));
  return { done, total, percent };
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

export function formatDuration(sec?: number | null): string {
  if (sec === null || sec === undefined || Number.isNaN(sec) || sec < 0) return '—';
  const totalSec = Math.round(sec);
  const hours = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const secs = totalSec % 60;
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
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

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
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

function parseFilenameFromDisposition(header: string | null): string | null {
  if (!header) return null;
  const starMatch = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (starMatch?.[1]) {
    try {
      return decodeURIComponent(starMatch[1]);
    } catch {
      // 忽略解碼失敗
    }
  }
  const plainMatch = /filename="([^"]+)"/i.exec(header);
  return plainMatch?.[1] ?? null;
}

/**
 * 夾帶 Bearer Auth 下載任務產物，避免直接使用 <a href> 遺失驗證標頭。
 */
export async function downloadJobFile(
  jobId: string,
  kind: string,
  fallbackFilename: string,
): Promise<void> {
  const url = `/api/v1/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(kind)}?download=true`;
  const resp = await fetch(url, {
    method: 'GET',
    headers: buildAuthHeaders(),
  });

  if (!resp.ok) {
    let detail = `下載失敗（HTTP ${resp.status}）`;
    try {
      const contentType = resp.headers.get('content-type') ?? '';
      if (contentType.includes('application/json')) {
        const data = (await resp.json()) as { detail?: string };
        if (data?.detail) detail = data.detail;
      }
    } catch {
      // 使用預設訊息
    }
    throw new ApiError(resp.status, detail);
  }

  const blob = await resp.blob();
  const filename = parseFilenameFromDisposition(resp.headers.get('content-disposition')) ?? fallbackFilename;

  if (typeof URL.createObjectURL === 'function') {
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(objectUrl);
  }
}
