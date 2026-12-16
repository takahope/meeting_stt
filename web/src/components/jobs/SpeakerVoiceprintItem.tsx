import {
  ChevronDown,
  ChevronRight,
  Pause,
  Play,
  Sparkles,
} from 'lucide-react';
import type { Schemas } from '../../api/client';
import { Badge, type BadgeTone } from '../ui/Badge';
import { Button } from '../ui/Button';
import { SpeakerPreviewPlayer } from '../voiceprints/SpeakerPreviewPlayer';
import { formatVoiceprintModelLabel, jobSpeakerAudioUrl } from '../voiceprints/api';
import type { SpeakerPreviewAudioController } from '../voiceprints/useSpeakerPreviewAudio';

export type VoiceprintLang = 'zh' | 'en' | 'ja';

export interface SpeakerDraft {
  target: string; // '__unknown__' | '__single__' | '__new__' | profile_id
  displayName: string;
  newProfileName: string;
  addToVoiceprint: boolean;
  language: VoiceprintLang;
  dirty: boolean;
}

interface StatusBadgeConfig {
  label: string;
  tone: BadgeTone;
}

const STATUS_BADGE_MAP: Record<string, StatusBadgeConfig> = {
  auto_matched: { label: '高信心自動識別', tone: 'success' },
  human_confirmed: { label: '已人工確認', tone: 'primary' },
  unknown_japanese_unverified: { label: '日文尚未驗證保留未知', tone: 'warning' },
  unknown_low_confidence: { label: '相似度低於門檻', tone: 'warning' },
  unknown_ambiguous_margin: { label: '候選分數過近', tone: 'warning' },
  unknown_no_profiles: { label: '尚無聲紋人物', tone: 'neutral' },
  unknown_insufficient_speech: { label: '語音片段過短或皆為重疊發聲', tone: 'neutral' },
  disabled: { label: '已停用自動聲紋辨識', tone: 'neutral' },
  unprocessed: { label: '尚未執行聲紋比對', tone: 'neutral' },
};

const VOICEPRINT_LANG_OPTIONS: Array<{ value: VoiceprintLang; label: string }> = [
  { value: 'zh', label: '中文 (zh)' },
  { value: 'en', label: 'English (en)' },
  { value: 'ja', label: '日本語 (ja)' },
];

function getStatusBadge(status: string, reason: string): StatusBadgeConfig {
  return STATUS_BADGE_MAP[status] ?? { label: reason || status, tone: 'neutral' };
}

export function isTargetExistingProfile(target: string): boolean {
  return target !== '__unknown__' && target !== '__single__' && target !== '__new__';
}

export function buildInitialDraft(
  sp: Schemas['JobSpeakerVoiceprintOut'],
  profiles: Schemas['VoiceprintProfileOut'][],
  profilesLoaded: boolean,
  defaultLang: VoiceprintLang,
): SpeakerDraft {
  const matchedId = sp.matched_profile_id?.trim() || null;
  const hasMatchedProfile =
    matchedId !== null && (!profilesLoaded || profiles.some((p) => p.profile_id === matchedId));

  if (hasMatchedProfile && matchedId) {
    return {
      target: matchedId,
      displayName: sp.display_name?.trim() || sp.matched_display_name?.trim() || '',
      newProfileName: '',
      addToVoiceprint: false,
      language: defaultLang,
      dirty: false,
    };
  }

  if (sp.display_name && sp.display_name.trim()) {
    return {
      target: '__single__',
      displayName: sp.display_name.trim(),
      newProfileName: '',
      addToVoiceprint: false,
      language: defaultLang,
      dirty: false,
    };
  }

  return {
    target: '__unknown__',
    displayName: '',
    newProfileName: '',
    addToVoiceprint: false,
    language: defaultLang,
    dirty: false,
  };
}

function resolveHeaderDisplayName(
  sp: Schemas['JobSpeakerVoiceprintOut'],
  draft: SpeakerDraft,
): string {
  if (draft.target === '__new__') {
    return draft.newProfileName.trim();
  }
  if (draft.target === '__single__' || isTargetExistingProfile(draft.target)) {
    return draft.displayName.trim();
  }
  if (!draft.dirty) {
    return sp.display_name?.trim() || sp.matched_display_name?.trim() || '';
  }
  return '';
}

export function getEnrollEligibility(
  sp: Schemas['JobSpeakerVoiceprintOut'],
  draft: SpeakerDraft,
): { canEnroll: boolean; disabledReason: string | null } {
  const canEnrollFromAudio = sp.can_enroll_voiceprint ?? sp.has_preview_clip;
  if (!canEnrollFromAudio) {
    return {
      canEnroll: false,
      disabledReason: '此任務無可播放錄音或預覽片段，無法加入聲紋庫',
    };
  }
  const hasTarget =
    isTargetExistingProfile(draft.target) ||
    (draft.target === '__new__' && draft.newProfileName.trim().length > 0);
  if (!hasTarget) {
    return {
      canEnroll: false,
      disabledReason: '請先綁定既有聲紋人物或輸入新人物名稱，方可勾選加入聲紋',
    };
  }
  return { canEnroll: true, disabledReason: null };
}

export interface SpeakerVoiceprintItemProps {
  jobId: string;
  speaker: Schemas['JobSpeakerVoiceprintOut'];
  draft: SpeakerDraft;
  profiles: Schemas['VoiceprintProfileOut'][];
  profilesLoaded: boolean;
  hasPlayableAudio: boolean;
  isExpanded: boolean;
  selectedSegmentIndex: number;
  previewAudio: SpeakerPreviewAudioController;
  onToggleExpand: (label: string) => void;
  onSelectedSegmentIndexChange: (label: string, index: number) => void;
  onUpdateDraft: (label: string, updater: (cur: SpeakerDraft) => SpeakerDraft) => void;
}

/**
 * 單一說話者手風琴項目：提供收合狀態迷你播停控制，以及展開後的試聽列、候選帶入與身分指派表單。
 */
export function SpeakerVoiceprintItem({
  jobId,
  speaker: sp,
  draft,
  profiles,
  profilesLoaded,
  hasPlayableAudio,
  isExpanded,
  selectedSegmentIndex,
  previewAudio,
  onToggleExpand,
  onSelectedSegmentIndexChange,
  onUpdateDraft,
}: SpeakerVoiceprintItemProps) {
  const badge = getStatusBadge(sp.status, sp.reason);
  const modelLabel = sp.embedding_model ? formatVoiceprintModelLabel(sp.embedding_model) : null;
  const { canEnroll, disabledReason } = getEnrollEligibility(sp, draft);
  const isChecked = canEnroll && draft.addToVoiceprint;
  const isExisting = isTargetExistingProfile(draft.target);
  const headerDisplayName = resolveHeaderDisplayName(sp, draft);

  const segments = sp.preview_segments ?? [];
  const hasRepresentative = segments.length > 0 && hasPlayableAudio;
  const canMiniPlay = hasRepresentative || sp.has_preview_clip;
  const safeSegIdx = segments.length > 0 ? Math.min(selectedSegmentIndex, segments.length - 1) : 0;
  const activeSeg = hasRepresentative ? segments[safeSegIdx] : undefined;

  const isRepPlaying = Boolean(
    activeSeg &&
      previewAudio.activeSpeakerLabel === sp.speaker_label &&
      previewAudio.activeSegmentId === activeSeg.segment_id &&
      previewAudio.isPlaying,
  );
  const isCleanPlaying = previewAudio.activeCleanSpeakerLabel === sp.speaker_label;
  const isMiniPlaying = isRepPlaying || isCleanPlaying;

  const handleMiniPlayClick = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    if (isCleanPlaying) {
      previewAudio.pause();
      return;
    }
    if (hasRepresentative && activeSeg) {
      previewAudio.toggleSegmentPlay(sp.speaker_label, activeSeg);
      return;
    }
    if (sp.has_preview_clip) {
      previewAudio.toggleCleanClipPlay(
        sp.speaker_label,
        jobSpeakerAudioUrl(jobId, sp.speaker_label),
      );
    }
  };

  const handleTargetChange = (val: string) => {
    onUpdateDraft(sp.speaker_label, (cur) => {
      if (val === '__unknown__') {
        return {
          ...cur,
          target: '__unknown__',
          displayName: '',
          newProfileName: '',
          addToVoiceprint: false,
        };
      }
      if (val === '__single__') {
        return {
          ...cur,
          target: '__single__',
          newProfileName: '',
          addToVoiceprint: false,
        };
      }
      if (val === '__new__') {
        return {
          ...cur,
          target: '__new__',
          addToVoiceprint:
            cur.newProfileName.trim().length > 0 ? cur.addToVoiceprint : false,
        };
      }
      const prof = profiles.find((p) => p.profile_id === val);
      return {
        ...cur,
        target: val,
        displayName: prof?.display_name ?? cur.displayName,
        newProfileName: '',
      };
    });
  };

  return (
    <div
      data-testid={`speaker-voiceprint-row-${sp.speaker_label}`}
      className={`rounded-md bg-canvas border overflow-hidden transition-colors ${
        isExpanded ? 'border-primary/60' : 'border-border'
      }`}
    >
      <div
        className={`px-2.5 min-h-[48px] py-1.5 flex items-center justify-between gap-2 ${
          isExpanded ? 'bg-primary-soft/25' : 'hover:bg-surface-hover/60'
        }`}
      >
        <button
          type="button"
          aria-expanded={isExpanded}
          onClick={() => onToggleExpand(sp.speaker_label)}
          className="flex-1 min-w-0 flex items-center gap-1.5 text-left"
        >
          {isExpanded ? (
            <ChevronDown className="w-4 h-4 text-primary-accent shrink-0" aria-hidden="true" />
          ) : (
            <ChevronRight className="w-4 h-4 text-text-muted shrink-0" aria-hidden="true" />
          )}
          <span
            className={`font-mono text-ui-xs font-semibold shrink-0 ${
              isExpanded ? 'text-primary-accent' : 'text-text-main'
            }`}
          >
            {sp.speaker_label}
          </span>
          {headerDisplayName ? (
            <span className="text-ui-xs font-medium text-text-main truncate min-w-0">
              {headerDisplayName}
            </span>
          ) : null}
          <Badge tone={badge.tone} dot className="shrink-0">
            {badge.label}
          </Badge>
          {sp.confirmed_to_voiceprint ? (
            <Badge tone="success" className="shrink-0">
              已入庫
            </Badge>
          ) : null}
          {sp.score !== null && sp.score !== undefined ? (
            <span className="font-mono text-ui-xs text-text-muted tabular-nums shrink-0">
              {sp.score.toFixed(3)}
            </span>
          ) : null}
        </button>

        {canMiniPlay ? (
          <button
            type="button"
            aria-pressed={isMiniPlaying}
            aria-label={isMiniPlaying ? `暫停 ${sp.speaker_label}` : `快速播放 ${sp.speaker_label}`}
            disabled={
              !isMiniPlaying &&
              hasRepresentative &&
              (previewAudio.isLoadingToken || Boolean(previewAudio.audioError))
            }
            onClick={handleMiniPlayClick}
            className={`w-7 h-7 rounded-md border inline-flex items-center justify-center shrink-0 transition-colors disabled:opacity-45 disabled:cursor-not-allowed ${
              isMiniPlaying
                ? 'border-primary bg-primary text-on-primary hover:bg-primary-hover'
                : 'border-border bg-surface hover:bg-surface-hover text-text-main'
            }`}
          >
            {isMiniPlaying ? (
              <Pause className="w-3.5 h-3.5" aria-hidden="true" />
            ) : (
              <Play className="w-3.5 h-3.5 translate-x-[0.5px]" aria-hidden="true" />
            )}
          </button>
        ) : null}
      </div>

      {isExpanded ? (
        <div className="px-3 pb-3 pt-2.5 border-t border-border bg-surface/35 flex flex-col gap-2.5">
          {modelLabel ||
          (sp.score !== null && sp.score !== undefined) ||
          (sp.margin !== null && sp.margin !== undefined) ? (
            <div className="flex items-center justify-between gap-2 flex-wrap text-ui-xs text-text-muted tabular-nums">
              {modelLabel ? <Badge tone="neutral">{modelLabel}</Badge> : <span />}
              <div className="flex items-center gap-2.5">
                {sp.score !== null && sp.score !== undefined ? (
                  <span>Top-1 分數：{sp.score.toFixed(3)}</span>
                ) : null}
                {sp.margin !== null && sp.margin !== undefined ? (
                  <span>候選差距：{sp.margin.toFixed(3)}</span>
                ) : null}
              </div>
            </div>
          ) : null}

          <SpeakerPreviewPlayer
            jobId={jobId}
            speakerLabel={sp.speaker_label}
            hasPlayableAudio={hasPlayableAudio}
            hasPreviewClip={sp.has_preview_clip}
            previewSegments={sp.preview_segments ?? []}
            controller={previewAudio}
            selectedIndex={safeSegIdx}
            onSelectedIndexChange={(idx) => onSelectedSegmentIndexChange(sp.speaker_label, idx)}
          />

          {sp.candidates && sp.candidates.length > 0 ? (
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-ui-xs text-text-muted inline-flex items-center gap-1">
                <Sparkles className="w-3.5 h-3.5 text-primary-accent" aria-hidden="true" />
                候選帶入：
              </span>
              {sp.candidates.map((cand) => (
                <Button
                  key={`${cand.profile_id}-${cand.embedding_model}`}
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    const existsInList =
                      !profilesLoaded || profiles.some((p) => p.profile_id === cand.profile_id);
                    onUpdateDraft(sp.speaker_label, (cur) => ({
                      ...cur,
                      target: existsInList ? cand.profile_id : '__single__',
                      displayName: cand.display_name,
                    }));
                  }}
                >
                  {cand.display_name} ({cand.score.toFixed(3)})
                </Button>
              ))}
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-2">
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs text-text-muted">身分指派／人物綁定</span>
              <select
                aria-label={`${sp.speaker_label} 目標人物`}
                value={draft.target}
                onChange={(e) => handleTargetChange(e.target.value)}
                className="h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="__unknown__">保留未知（使用匿名標籤）</option>
                <option value="__single__">僅輸入單次顯示名稱（不建名冊）</option>
                <option value="__new__">＋ 新增人物（就地建立）</option>
                {profiles.length > 0 ? (
                  <optgroup label="既有聲紋人物">
                    {profiles.map((p) => (
                      <option key={p.profile_id} value={p.profile_id}>
                        {p.display_name}
                      </option>
                    ))}
                  </optgroup>
                ) : null}
              </select>
            </label>

            {draft.target === '__single__' ? (
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">單次顯示名稱（不寫入名冊）</span>
                <input
                  type="text"
                  aria-label={`${sp.speaker_label} 單次顯示名稱`}
                  value={draft.displayName}
                  placeholder="輸入本次顯示名稱…"
                  onChange={(e) =>
                    onUpdateDraft(sp.speaker_label, (cur) => ({
                      ...cur,
                      displayName: e.target.value,
                    }))
                  }
                  className="h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>
            ) : draft.target === '__new__' ? (
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">新人物名稱（將就地建立名冊）</span>
                <input
                  type="text"
                  aria-label={`${sp.speaker_label} 新人物名稱`}
                  value={draft.newProfileName}
                  placeholder="輸入新人物名稱…"
                  onChange={(e) => {
                    const val = e.target.value;
                    onUpdateDraft(sp.speaker_label, (cur) => ({
                      ...cur,
                      newProfileName: val,
                      addToVoiceprint: val.trim().length > 0 ? cur.addToVoiceprint : false,
                    }));
                  }}
                  className="h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>
            ) : isExisting ? (
              <label className="flex flex-col gap-1">
                <span className="text-ui-xs text-text-muted">本次顯示名稱（預設帶入人物姓名）</span>
                <input
                  type="text"
                  aria-label={`${sp.speaker_label} 顯示名稱`}
                  value={draft.displayName}
                  placeholder="輸入顯示名稱…"
                  onChange={(e) =>
                    onUpdateDraft(sp.speaker_label, (cur) => ({
                      ...cur,
                      displayName: e.target.value,
                    }))
                  }
                  className="h-8 px-2.5 rounded-md bg-surface border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
                />
              </label>
            ) : (
              <div className="text-ui-xs text-text-muted">
                輸出物將維持使用匿名標籤 {sp.speaker_label}
              </div>
            )}
          </div>

          <div className="flex items-center justify-between gap-2 flex-wrap pt-2 border-t border-border/60">
            <div className="flex flex-col gap-0.5 min-w-0">
              <label
                className={`inline-flex items-center gap-1.5 text-ui-xs ${
                  canEnroll ? 'text-text-main cursor-pointer' : 'text-text-muted cursor-not-allowed'
                }`}
              >
                <input
                  type="checkbox"
                  checked={isChecked}
                  disabled={!canEnroll}
                  onChange={(e) =>
                    onUpdateDraft(sp.speaker_label, (cur) => ({
                      ...cur,
                      addToVoiceprint: e.target.checked,
                    }))
                  }
                  className="rounded border-border text-primary focus:ring-primary/30 disabled:opacity-50"
                />
                <span>確認後將此乾淨片段加入／更新聲紋</span>
              </label>
              {disabledReason ? (
                <span className="text-ui-xs text-text-muted pl-5">{disabledReason}</span>
              ) : null}
            </div>

            <label className="inline-flex items-center gap-1.5 text-ui-xs text-text-muted shrink-0">
              <span>語音語言</span>
              <select
                aria-label={`${sp.speaker_label} 聲紋語音語言`}
                value={draft.language}
                disabled={!canEnroll}
                onChange={(e) =>
                  onUpdateDraft(sp.speaker_label, (cur) => ({
                    ...cur,
                    language: e.target.value as VoiceprintLang,
                  }))
                }
                className="h-7 px-2 rounded-md bg-surface border border-border text-ui-xs text-text-main disabled:opacity-50"
              >
                {VOICEPRINT_LANG_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
      ) : null}
    </div>
  );
}
