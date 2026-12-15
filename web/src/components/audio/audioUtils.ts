import { apiRequest, getStoredApiKey, type Schemas } from '../../api/client';

export interface ClipWindow {
  clipStart: number;
  clipEnd: number;
}

/**
 * 計算音訊片段的播放時間窗格（前後各自加上 paddingSec 緩衝，並受 0 與媒體總長邊界夾限）。
 */
export function computeClipWindow(
  start: number,
  end: number,
  mediaDuration: number | null,
  paddingSec = 0,
): ClipWindow {
  const safeStart = Number.isFinite(start) ? start : 0;
  const safeEnd = Number.isFinite(end) ? Math.max(safeStart, end) : safeStart;
  const safePadding = Number.isFinite(paddingSec) && paddingSec > 0 ? paddingSec : 0;
  const clipStart = Math.max(0, safeStart - safePadding);
  const maxBound =
    mediaDuration != null && Number.isFinite(mediaDuration) && mediaDuration > 0
      ? mediaDuration
      : Number.POSITIVE_INFINITY;
  const clipEnd = Math.min(maxBound, safeEnd + safePadding);
  return { clipStart, clipEnd };
}

/**
 * 將秒數格式化為 mm:ss（若達 1 小時以上則為 hh:mm:ss），無效值回傳 --:--。
 */
export function formatAudioTime(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || Number.isNaN(sec)) {
    return '--:--';
  }
  const total = Math.max(0, Math.floor(sec));
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  if (hours > 0) {
    return `${pad(hours)}:${pad(mins)}:${pad(secs)}`;
  }
  return `${pad(mins)}:${pad(secs)}`;
}

/**
 * 取得無主金鑰時直接串流任務音訊的端點 URL。
 */
export function buildDirectJobAudioUrl(jobId: string): string {
  return `/api/v1/jobs/${encodeURIComponent(jobId)}/audio`;
}

/**
 * 解析任務音訊串流 URL：
 * - 若未設定 SERVICE_API_KEY，直接回傳原生串流路徑；
 * - 若已啟用 SERVICE_API_KEY，先換發短效單任務音訊存取票券（絕不把主金鑰放進 URL）。
 */
export async function resolveJobAudioStreamUrl(jobId: string): Promise<string> {
  if (!getStoredApiKey()) {
    return buildDirectJobAudioUrl(jobId);
  }
  const resp = await apiRequest<Schemas['AudioTokenResponse']>(
    `/api/v1/jobs/${encodeURIComponent(jobId)}/audio-token`,
    {
      method: 'POST',
      silentStatuses: [401, 404, 409, 500],
    },
  );
  return `/api/v1/jobs/${encodeURIComponent(jobId)}/audio?token=${encodeURIComponent(resp.token)}`;
}
