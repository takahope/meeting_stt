import { ApiError, buildAuthHeaders } from '../api/client';

export interface SrtBlock {
  index: string;
  timeRange: string;
  text: string;
}

export function parseSrtBlocks(srt: string): SrtBlock[] {
  const blocks = srt.trim().split(/\n\n+/);
  return blocks.flatMap((block) => {
    const lines = block.split('\n');
    if (lines.length < 2) return [];
    const index = lines[0].trim();
    const timeRange = lines[1].trim();
    if (!timeRange.includes('-->')) return [];
    const text = lines.slice(2).join('\n').trim();
    return [{ index, timeRange, text }];
  });
}

export const ACTIVE_JOB_STATUSES = new Set(['queued', 'running', 'cancelling']);

export function isJobActive(status: string | undefined): boolean {
  return status !== undefined && ACTIVE_JOB_STATUSES.has(status);
}

export function isSummaryActive(summaryStatus?: string | null): boolean {
  return (
    summaryStatus === 'queued' ||
    summaryStatus === 'running' ||
    summaryStatus === 'cancelling'
  );
}

export const STAGE_LABELS: Record<string, string> = {
  diarizing: '說話者辨識',
  transcribing: '多引擎轉錄',
  correcting: 'LLM 融合校正',
  exporting: '匯出產物',
  summarizing: '生成會議總結',
};

export interface StageProgressInfo {
  done: number;
  total: number;
  percent: number;
}

export function parseStageProgress(
  progress?: Record<string, unknown> | null,
): StageProgressInfo | null {
  if (!progress || typeof progress !== 'object') return null;
  const done = typeof progress.done === 'number' ? progress.done : null;
  const total = typeof progress.total === 'number' ? progress.total : null;
  if (
    done === null ||
    total === null ||
    !Number.isFinite(done) ||
    !Number.isFinite(total) ||
    total <= 0
  ) {
    return null;
  }
  const safeDone = Math.max(0, Math.floor(done));
  const safeTotal = Math.floor(total);
  if (safeTotal <= 0) return null;
  const percent = Math.min(100, Math.max(0, Math.round((safeDone / safeTotal) * 100)));
  return { done: safeDone, total: safeTotal, percent };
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

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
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
  reviewVersion?: string,
): Promise<void> {
  const url = `/api/v1/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(kind)}?download=true`;
  const target = reviewVersion ? `${url}&review_version=${encodeURIComponent(reviewVersion)}` : url;
  const resp = await fetch(target, {
    method: 'GET',
    headers: buildAuthHeaders(),
  });

  if (!resp.ok) {
    let detail = `下載失敗（HTTP ${resp.status}）`;
    try {
      const data = (await resp.json()) as { detail?: unknown };
      if (typeof data?.detail === 'string' && data.detail.trim()) {
        detail = data.detail;
      }
    } catch {
      // 忽略非 JSON 回應，使用預設訊息
    }
    throw new ApiError(resp.status, detail);
  }

  const blob = await resp.blob();
  const filename =
    parseFilenameFromDisposition(resp.headers.get('content-disposition')) ?? fallbackFilename;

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
