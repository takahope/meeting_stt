import type { Schemas } from '../../api/client';

export const DRAFT_STORAGE_PREFIX = 'review-draft:';

export interface ReviewDraft {
  version: 1;
  updatedAt: string;
  edits: Record<string, string>;
  doneIds: string[];
  baseline: Record<string, string>;
}

export function getDraftStorageKey(jobId: string): string {
  return `${DRAFT_STORAGE_PREFIX}${jobId}`;
}

function isStringRecord(val: unknown): val is Record<string, string> {
  if (typeof val !== 'object' || val === null || Array.isArray(val)) return false;
  return Object.values(val).every((v) => typeof v === 'string');
}

export function loadReviewDraft(jobId: string): ReviewDraft | null {
  if (typeof window === 'undefined' || !jobId) return null;
  try {
    const raw = window.localStorage.getItem(getDraftStorageKey(jobId));
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null) return null;
    const obj = parsed as Record<string, unknown>;
    if (!isStringRecord(obj.edits)) return null;
    if (!Array.isArray(obj.doneIds) || !obj.doneIds.every((id) => typeof id === 'string')) {
      return null;
    }
    const baseline = isStringRecord(obj.baseline) ? obj.baseline : {};
    return {
      version: 1,
      updatedAt: typeof obj.updatedAt === 'string' ? obj.updatedAt : '',
      edits: obj.edits,
      doneIds: obj.doneIds,
      baseline,
    };
  } catch {
    return null;
  }
}

export function saveReviewDraft(jobId: string, draft: ReviewDraft): void {
  if (typeof window === 'undefined' || !jobId) return;
  try {
    window.localStorage.setItem(getDraftStorageKey(jobId), JSON.stringify(draft));
  } catch {
    // 忽略儲存空間不足或隱私模式存取錯誤
  }
}

export function clearReviewDraft(jobId: string): void {
  if (typeof window === 'undefined' || !jobId) return;
  try {
    window.localStorage.removeItem(getDraftStorageKey(jobId));
  } catch {
    // 忽略移除錯誤
  }
}

export function getInitialSegmentText(
  segment: Schemas['JobSegmentOut'],
  timingEngine?: string | null,
): string {
  if (segment.llm_corrected_text !== null && segment.llm_corrected_text !== undefined) {
    return segment.llm_corrected_text;
  }
  if (timingEngine) {
    const preferred = segment.engine_texts?.[timingEngine];
    if (typeof preferred === 'string' && preferred.length > 0) {
      return preferred;
    }
  }
  for (const value of Object.values(segment.engine_texts ?? {})) {
    if (typeof value === 'string' && value.length > 0) {
      return value;
    }
  }
  return '';
}

export function buildServerBaseline(
  segments: Schemas['JobSegmentOut'][],
  timingEngine?: string | null,
): Record<string, string> {
  const baseline: Record<string, string> = {};
  for (const seg of segments) {
    baseline[String(seg.segment_id)] = getInitialSegmentText(seg, timingEngine);
  }
  return baseline;
}

export function detectDraftConflict(
  draft: ReviewDraft,
  serverBaseline: Record<string, string>,
): boolean {
  const baselineKeys = Object.keys(draft.baseline);
  if (baselineKeys.length === 0) return false;
  const allKeys = new Set([...baselineKeys, ...Object.keys(serverBaseline)]);
  for (const key of allKeys) {
    if (draft.baseline[key] !== serverBaseline[key]) {
      return true;
    }
  }
  return false;
}

export function formatSeconds(sec: number | null | undefined): string {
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

export function formatTimeRange(
  start: number | null | undefined,
  end: number | null | undefined,
): string {
  if (start == null && end == null) {
    return '--:--';
  }
  return `${formatSeconds(start)}–${formatSeconds(end)}`;
}

export function getSpeakerLabel(segment: Schemas['JobSegmentOut']): string {
  if (segment.display_name && segment.display_name.trim()) {
    return segment.display_name;
  }
  if (segment.speaker && segment.speaker.trim()) {
    return segment.speaker;
  }
  return '未標記說話者';
}

export type TextHighlightRun =
  | { kind: 'text'; text: string; key: string }
  | {
      kind: 'correction';
      text: string;
      correction: Schemas['AppliedCorrectionOut'];
      key: string;
    };

export function splitTextWithCorrections(
  text: string,
  corrections: Schemas['AppliedCorrectionOut'][],
): TextHighlightRun[] {
  if (!text || corrections.length === 0) {
    return text ? [{ kind: 'text', text, key: 'plain-0' }] : [];
  }

  interface MatchSpan {
    start: number;
    end: number;
    correction: Schemas['AppliedCorrectionOut'];
  }

  const candidates: MatchSpan[] = [];
  for (const corr of corrections) {
    const span = corr.corrected_span;
    if (!span) continue;
    let searchFrom = 0;
    while (searchFrom < text.length) {
      const idx = text.indexOf(span, searchFrom);
      if (idx === -1) break;
      candidates.push({ start: idx, end: idx + span.length, correction: corr });
      searchFrom = idx + span.length;
    }
  }

  candidates.sort((a, b) => {
    if (a.start !== b.start) return a.start - b.start;
    return b.end - b.start - (a.end - a.start);
  });

  const accepted: MatchSpan[] = [];
  let cursor = 0;
  for (const item of candidates) {
    if (item.start >= cursor) {
      accepted.push(item);
      cursor = item.end;
    }
  }

  const runs: TextHighlightRun[] = [];
  let pos = 0;
  accepted.forEach((match, idx) => {
    if (match.start > pos) {
      runs.push({
        kind: 'text',
        text: text.slice(pos, match.start),
        key: `text-${idx}-${pos}`,
      });
    }
    runs.push({
      kind: 'correction',
      text: text.slice(match.start, match.end),
      correction: match.correction,
      key: `corr-${idx}-${match.start}`,
    });
    pos = match.end;
  });

  if (pos < text.length) {
    runs.push({
      kind: 'text',
      text: text.slice(pos),
      key: `text-tail-${pos}`,
    });
  }

  return runs;
}

export function applyTextInsertion(
  currentText: string,
  snippet: string,
  start: number,
  end: number,
): { nextText: string; nextCursor: number } {
  const safeStart = Math.max(0, Math.min(currentText.length, start));
  const safeEnd = Math.max(0, Math.min(currentText.length, end));
  const lo = Math.min(safeStart, safeEnd);
  const hi = Math.max(safeStart, safeEnd);
  const nextText = currentText.slice(0, lo) + snippet + currentText.slice(hi);
  return {
    nextText,
    nextCursor: lo + snippet.length,
  };
}
