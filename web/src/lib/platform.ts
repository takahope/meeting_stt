import type { Schemas } from '../api/client';

type PlatformStatus = Schemas['PlatformStatus'];
type SystemStatus = Schemas['SystemStatusResponse'];

type PlatformLike = Pick<PlatformStatus, 'is_macos' | 'mac_extras_ok' | 'missing'> &
  Partial<Pick<PlatformStatus, 'os_platform' | 'accelerator' | 'local_asr_ready'>>;

/**
 * 判斷目前平台環境是否支援從錄音轉錄或重跑。
 * 優先採用跨平台 `local_asr_ready`，缺席時退回舊欄位 `is_macos && mac_extras_ok`。
 */
export function isTranscriptionReady(platform: PlatformLike): boolean {
  if (typeof platform.local_asr_ready === 'boolean') {
    return platform.local_asr_ready;
  }
  return Boolean(platform.is_macos && platform.mac_extras_ok);
}

/** 取得作業系統顯示名稱。 */
export function formatOsLabel(platform: PlatformStatus): string {
  switch (platform.os_platform) {
    case 'darwin':
      return 'macOS';
    case 'win32':
      return 'Windows';
    case 'linux':
      return 'Linux';
    default:
      if (platform.os_platform) return platform.os_platform;
      return platform.is_macos ? 'macOS' : '非 macOS';
  }
}

/** 判斷目前系統狀態設定是否為純雲端轉錄組合。 */
export function isPureCloudStatus(status: SystemStatus): boolean {
  return (
    status.engines.length > 0 &&
    status.engines.every((eng) => eng.name.startsWith('asr:')) &&
    status.diarization.name === 'none'
  );
}

/** 依跨平台狀態與純雲端設定產生系統狀態頁徽章文案與語氣。 */
export function formatPlatformBadge(status: SystemStatus): {
  label: string;
  tone: 'success' | 'danger';
} {
  const { platform } = status;
  const osLabel = formatOsLabel(platform);
  const ready = isTranscriptionReady(platform);
  const tone: 'success' | 'danger' = ready ? 'success' : 'danger';

  if (ready && isPureCloudStatus(status)) {
    return { label: `${osLabel} · 純雲端`, tone };
  }
  if (platform.accelerator === 'cuda') {
    return { label: `${osLabel} · CUDA · ${ready ? '已安裝' : '缺少套件'}`, tone };
  }
  if (platform.accelerator === 'mac') {
    return { label: `${osLabel} · Apple Silicon · ${ready ? '已安裝' : '缺少套件'}`, tone };
  }
  if (platform.accelerator === 'cpu') {
    return { label: `${osLabel} · 無 GPU · ${ready ? '已安裝' : '缺少套件'}`, tone };
  }
  return { label: `${osLabel} · ${ready ? '已安裝' : '缺少套件'}`, tone };
}

/** 產生 ASR 設定頁內建本機引擎卡片的執行環境副標題。 */
export function formatBuiltinEngineRuntime(platform?: PlatformStatus): string {
  if (platform?.accelerator === 'cuda') return 'NVIDIA CUDA';
  if (platform?.accelerator === 'mac') return 'Apple Silicon MLX';
  if (platform?.accelerator === 'cpu') return '需 GPU 加速（可改用雲端 ASR）';
  return platform?.is_macos ? 'Apple Silicon MLX' : '本機推論環境';
}
