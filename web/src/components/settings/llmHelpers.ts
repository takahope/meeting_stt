import type { Schemas } from '../../api/client';
import type { BadgeTone } from '../ui/Badge';

export type Locality = 'local' | 'cloud';

export interface BuiltinLlmOption {
  value: string;
  label: string;
  locality: Locality;
}

export const BUILTIN_CLOUD_SPECS: BuiltinLlmOption[] = [
  { value: 'agy', label: 'agy（Antigravity CLI）', locality: 'cloud' },
  { value: 'claude', label: 'claude（Claude Code CLI）', locality: 'cloud' },
  { value: 'codex', label: 'codex（Codex CLI）', locality: 'cloud' },
];

export const LLAMA_STATE_META: Record<
  string,
  { label: string; tone: BadgeTone; pulse?: boolean }
> = {
  stopped: { label: '未啟動', tone: 'neutral' },
  loading: { label: '載入中', tone: 'warning', pulse: true },
  ready: { label: '就緒', tone: 'success' },
  busy: { label: '執行中', tone: 'primary', pulse: true },
  idle: { label: '閒置中', tone: 'warning' },
};

export function extractProfileNameFromSpec(spec: string | null | undefined): string | null {
  if (!spec) return null;
  if (qwenSummaryLabel(spec)) return 'qwen4';
  if (spec.startsWith('profile:')) {
    const name = spec.slice('profile:'.length).trim();
    return name || null;
  }
  return null;
}

function isLocalUrl(rawUrl: string): boolean {
  try {
    const u = new URL(rawUrl);
    const host = u.hostname.toLowerCase();
    return host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
  } catch {
    return false;
  }
}

export function resolveSpecLocality(
  spec: string | null | undefined,
  providers: Schemas['ProviderOut'][],
): Locality | null {
  if (!spec) return null;
  if (qwenSummaryLabel(spec)) return providers.some(isQwenSummaryProfile) ? 'local' : null;
  if (spec.startsWith('profile:')) {
    const name = extractProfileNameFromSpec(spec);
    const found = providers.find((p) => p.name === name);
    if (!found) return null;
    return found.effective_locality === 'local' ? 'local' : 'cloud';
  }
  if (spec === 'agy' || spec.startsWith('agy:') || spec === 'claude' || spec === 'codex') {
    return 'cloud';
  }
  if (spec.startsWith('local:')) {
    return 'local';
  }
  if (spec.startsWith('openai-compat:')) {
    const url = spec.slice('openai-compat:'.length);
    return isLocalUrl(url) ? 'local' : 'cloud';
  }
  return null;
}

export function formatIdleRemaining(sec: number | null | undefined): string {
  if (sec === null || sec === undefined || Number.isNaN(sec)) return '—';
  const clamped = Math.max(0, Math.round(sec));
  const mins = Math.floor(clamped / 60);
  const rem = clamped % 60;
  return `${mins}:${String(rem).padStart(2, '0')}`;
}

export function formatRssMb(rssMb: number | null | undefined): string {
  if (rssMb === null || rssMb === undefined || Number.isNaN(rssMb)) return '—';
  if (rssMb >= 1024) {
    return `${(rssMb / 1024).toFixed(1)} GB (${Math.round(rssMb).toLocaleString('en-US')} MB)`;
  }
  return `${Math.round(rssMb).toLocaleString('en-US')} MB`;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) {
    return `${gb >= 100 ? gb.toFixed(0) : gb.toFixed(1)} GB`;
  }
  const mb = bytes / (1024 * 1024);
  if (mb >= 1) {
    return `${mb.toFixed(0)} MB`;
  }
  return `${bytes} B`;
}

export function parseExtraArgs(raw: string): string[] {
  return raw
    .split(/[\n,]+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
}

export function formatExtraArgs(args: string[] | null | undefined): string {
  if (!args || args.length === 0) return '';
  return args.join('\n');
}

export const QWEN_SUMMARY_MODES = [
  { value: 'qwen4-checked', label: 'Qwen4 進階版（第六階段）' },
  { value: 'qwen4-calibrated', label: 'Qwen4 精準版（第七階段）' },
];

export function isQwenSummaryProfile(p: Schemas['ProviderOut']) {
  return p.name === 'qwen4' && p.kind === 'llama-server' && p.effective_locality === 'local' && Boolean(p.model_path);
}

export function qwenSummaryLabel(spec?: string | null) {
  return QWEN_SUMMARY_MODES.find((mode) => mode.value === spec)?.label;
}
