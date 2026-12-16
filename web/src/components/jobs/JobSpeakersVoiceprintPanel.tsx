import {
  AudioLines,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  PanelRightClose,
  Pause,
  Play,
  Sparkles,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, type Schemas } from '../../api/client';
import { Badge, type BadgeTone } from '../ui/Badge';
import { Button } from '../ui/Button';
import { SpeakerPreviewPlayer } from '../voiceprints/SpeakerPreviewPlayer';
import { useSpeakerPreviewAudio } from '../voiceprints/useSpeakerPreviewAudio';
import {
  formatVoiceprintModelLabel,
  useConfirmJobSpeakersMutation,
  useJobSpeakersVoiceprintsQuery,
  useVoiceprintProfilesQuery,
} from '../voiceprints/api';

interface JobSpeakersVoiceprintPanelProps {
  job: Schemas['JobOut'];
  isOpen?: boolean;
  onCollapse?: () => void;
}

export function isSpeakerConfirmed(
  sp: Pick<Schemas['JobSpeakerVoiceprintOut'], 'status' | 'display_name'>,
): boolean {
  return (
    sp.status === 'human_confirmed' ||
    sp.status === 'auto_matched' ||
    Boolean(sp.display_name && sp.display_name.trim())
  );
}

interface StatusBadgeConfig {
  label: string;
  tone: BadgeTone;
}

type VoiceprintLang = 'zh' | 'en' | 'ja';

interface SpeakerDraft {
  target: string; // '__unknown__' | '__single__' | '__new__' | profile_id
  displayName: string;
  newProfileName: string;
  addToVoiceprint: boolean;
  language: VoiceprintLang;
  dirty: boolean;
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

function resolveDefaultLanguage(job: Schemas['JobOut']): VoiceprintLang {
  const raw = job.request_params?.language;
  if (raw === 'zh' || raw === 'en' || raw === 'ja') {
    return raw;
  }
  return 'zh';
}

function buildInitialDraft(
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

function isTargetExistingProfile(target: string): boolean {
  return target !== '__unknown__' && target !== '__single__' && target !== '__new__';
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

function getEnrollEligibility(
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

function buildConfirmItems(
  speakers: Schemas['JobSpeakerVoiceprintOut'][],
  drafts: Record<string, SpeakerDraft>,
  profiles: Schemas['VoiceprintProfileOut'][],
  profilesLoaded: boolean,
  defaultLang: VoiceprintLang,
): { items?: Schemas['ConfirmJobSpeakerItem'][]; error?: string } {
  const items: Schemas['ConfirmJobSpeakerItem'][] = [];

  for (const sp of speakers) {
    const draft =
      drafts[sp.speaker_label] ??
      buildInitialDraft(sp, profiles, profilesLoaded, defaultLang);
    const { canEnroll } = getEnrollEligibility(sp, draft);
    const enroll = canEnroll && draft.addToVoiceprint;

    if (draft.target === '__new__') {
      const newName = draft.newProfileName.trim();
      if (!newName) {
        return { error: `請為 ${sp.speaker_label} 輸入新人物名稱，或改選其他身分指派方式` };
      }
      items.push({
        speaker_label: sp.speaker_label,
        display_name: null,
        profile_id: null,
        new_profile_name: newName,
        new_profile_notes: '',
        add_to_voiceprint: enroll,
        language: enroll ? draft.language : null,
      });
      continue;
    }

    if (draft.target === '__single__') {
      const singleName = draft.displayName.trim();
      if (!singleName) {
        return { error: `請為 ${sp.speaker_label} 輸入單次顯示名稱，或改選「保留未知」` };
      }
      items.push({
        speaker_label: sp.speaker_label,
        display_name: singleName,
        profile_id: null,
        new_profile_name: null,
        new_profile_notes: '',
        add_to_voiceprint: false,
        language: null,
      });
      continue;
    }

    if (draft.target === '__unknown__') {
      items.push({
        speaker_label: sp.speaker_label,
        display_name: '',
        profile_id: null,
        new_profile_name: null,
        new_profile_notes: '',
        add_to_voiceprint: false,
        language: null,
      });
      continue;
    }

    // 綁定既有 profile_id
    items.push({
      speaker_label: sp.speaker_label,
      display_name: draft.displayName.trim() || null,
      profile_id: draft.target,
      new_profile_name: null,
      new_profile_notes: '',
      add_to_voiceprint: enroll,
      language: enroll ? draft.language : null,
    });
  }

  return { items };
}

export function JobSpeakersVoiceprintPanel({
  job,
  isOpen = true,
  onCollapse,
}: JobSpeakersVoiceprintPanelProps) {
  const defaultLang = resolveDefaultLanguage(job);
  const [drafts, setDrafts] = useState<Record<string, SpeakerDraft>>({});
  const [filterMode, setFilterMode] = useState<'all' | 'pending'>('all');
  const [expandedLabels, setExpandedLabels] = useState<Set<string>>(() => new Set());
  const [segmentIndices, setSegmentIndices] = useState<Record<string, number>>({});
  const autoExpandedJobRef = useRef<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<Schemas['ConfirmJobSpeakersResponse'] | null>(null);

  const voiceprintsQuery = useJobSpeakersVoiceprintsQuery(job.job_id, Boolean(job.job_id));
  const profilesQuery = useVoiceprintProfilesQuery(Boolean(job.job_id));

  const data = voiceprintsQuery.data;
  const speakers = data?.speakers ?? [];
  const profiles = profilesQuery.data?.profiles ?? [];
  const profilesLoaded = profilesQuery.isSuccess;
  const hasPlayableAudio = Boolean(data?.has_playable_audio);

  const previewAudio = useSpeakerPreviewAudio({
    jobId: job.job_id,
    hasPlayableAudio,
  });

  useEffect(() => {
    if (!isOpen) {
      previewAudio.pause();
    }
  }, [isOpen, previewAudio.pause]);

  useEffect(() => {
    setDrafts({});
    setFormError(null);
    setLastResult(null);
  }, [job.job_id]);

  useEffect(() => {
    setDrafts({});
    setFilterMode('all');
    setExpandedLabels(new Set());
    setSegmentIndices({});
    autoExpandedJobRef.current = null;
    setFormError(null);
    setLastResult(null);
  }, [job.job_id]);

  useEffect(() => {
    if (!data?.speakers) return;
    if (data.speakers.length > 0 && autoExpandedJobRef.current !== job.job_id) {
      autoExpandedJobRef.current = job.job_id;
      const firstPending = data.speakers.find((sp) => !isSpeakerConfirmed(sp));
      const initialTarget = firstPending ?? data.speakers[0];
      setExpandedLabels(new Set([initialTarget.speaker_label]));
    }
    setDrafts((prev) => {
      const next: Record<string, SpeakerDraft> = {};
      for (const sp of data.speakers ?? []) {
        const existing = prev[sp.speaker_label];
        if (existing && existing.dirty) {
          next[sp.speaker_label] = existing;
        } else {
          next[sp.speaker_label] = buildInitialDraft(sp, profiles, profilesLoaded, defaultLang);
        }
      }
      return next;
    });
  }, [data, job.job_id, profiles, profilesLoaded, defaultLang]);

  const confirmMutation = useConfirmJobSpeakersMutation(job.job_id);

  if (!data || !data.diarization_enabled || speakers.length === 0) {
    return null;
  }

  const updateDraft = (label: string, updater: (cur: SpeakerDraft) => SpeakerDraft) => {
    setFormError(null);
    setDrafts((prev) => {
      const sp = speakers.find((s) => s.speaker_label === label);
      const base =
        prev[label] ??
        (sp
          ? buildInitialDraft(sp, profiles, profilesLoaded, defaultLang)
          : {
              target: '__unknown__',
              displayName: '',
              newProfileName: '',
              addToVoiceprint: false,
              language: defaultLang,
              dirty: false,
            });
      return {
        ...prev,
        [label]: { ...updater(base), dirty: true },
      };
    });
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (confirmMutation.isPending) return;
    const { items, error } = buildConfirmItems(
      speakers,
      drafts,
      profiles,
      profilesLoaded,
      defaultLang,
    );
    if (error || !items) {
      setFormError(error ?? '請檢查說話者設定');
      return;
    }
    setFormError(null);
    confirmMutation.mutate(
      { speakers: items },
      {
        onSuccess: (res) => {
          setFormError(null);
          setLastResult(res);
          setDrafts((prev) => {
            const cleared: Record<string, SpeakerDraft> = {};
            for (const [label, draft] of Object.entries(prev)) {
              cleared[label] = { ...draft, dirty: false, addToVoiceprint: false };
            }
            return cleared;
          });
        },
        onError: (err) => {
          setLastResult(null);
          setFormError(err instanceof ApiError ? err.detail : '更新說話者與聲紋失敗');
        },
      },
    );
  };

  const updatedEntries = lastResult ? Object.entries(lastResult.speakers) : [];
  const confirmedCount = useMemo(
    () => speakers.filter((sp) => isSpeakerConfirmed(sp)).length,
    [speakers],
  );
  const pendingCount = speakers.length - confirmedCount;
  const { dirtyCount, enrollCount } = useMemo(() => {
    let dirty = 0;
    let enroll = 0;
    for (const sp of speakers) {
      const draft =
        drafts[sp.speaker_label] ??
        buildInitialDraft(sp, profiles, profilesLoaded, defaultLang);
      if (draft.dirty) dirty += 1;
      const { canEnroll } = getEnrollEligibility(sp, draft);
      if (canEnroll && draft.addToVoiceprint) enroll += 1;
    }
    return { dirtyCount: dirty, enrollCount: enroll };
  }, [speakers, drafts, profiles, profilesLoaded, defaultLang]);
  const visibleSpeakers = useMemo(
    () =>
      filterMode === 'pending' ? speakers.filter((sp) => !isSpeakerConfirmed(sp)) : speakers,
    [filterMode, speakers],
  );

  const toggleExpand = (label: string) => {
    setExpandedLabels((prev) => {
      const next = new Set(prev);
      if (next.has(label)) {
        if (previewAudio.activeCleanSpeakerLabel === label) {
          previewAudio.pause();
        }
        next.delete(label);
      } else {
        next.add(label);
      }
      return next;
    });
  };

  const handleExpandAll = () => {
    setExpandedLabels(new Set(speakers.map((s) => s.speaker_label)));
  };

  const handleCollapseAll = () => {
    if (previewAudio.activeCleanSpeakerLabel) {
      previewAudio.pause();
    }
    setExpandedLabels(new Set());
  };

  return (
    <section
      aria-label="說話者與聲紋確認"
      className="rounded-md bg-surface border border-border flex flex-col overflow-hidden xl:flex-1 xl:min-h-0"
    >
      <audio
        ref={previewAudio.audioRef}
        preload="metadata"
        src={previewAudio.audioSrc ?? undefined}
        {...previewAudio.audioEventHandlers}
        className="hidden"
        aria-hidden="true"
      />

      <form onSubmit={handleSubmit} className="flex flex-col flex-1 min-h-0 overflow-hidden">
        <div className="shrink-0 px-3.5 py-2.5 border-b border-border bg-surface-elevated/50 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <AudioLines className="w-4 h-4 text-primary-accent shrink-0" aria-hidden="true" />
              <h2 className="text-ui-md font-semibold text-text-main truncate">說話者與聲紋確認</h2>
              <span className="px-1.5 py-0.5 rounded bg-primary-soft text-primary-accent font-mono text-ui-xs tabular-nums shrink-0">
                已確認 {confirmedCount}/{speakers.length}
              </span>
            </div>
            {onCollapse ? (
              <button
                type="button"
                onClick={onCollapse}
                aria-label="收合說話者側欄"
                title="收合說話者側欄"
                className="w-7 h-7 rounded-md flex items-center justify-center text-text-muted hover:bg-surface-hover hover:text-text-main transition-colors shrink-0"
              >
                <PanelRightClose className="w-4 h-4" aria-hidden="true" />
              </button>
            ) : null}
          </div>

          <div className="flex items-center justify-between gap-2 flex-wrap">
            <div
              className="inline-flex items-center rounded-md bg-canvas border border-border p-0.5 text-ui-xs"
              role="group"
              aria-label="說話者篩選"
            >
              <button
                type="button"
                aria-pressed={filterMode === 'all'}
                onClick={() => setFilterMode('all')}
                className={`px-2 py-0.5 rounded tabular-nums transition-colors ${
                  filterMode === 'all'
                    ? 'font-medium bg-primary-soft text-primary-accent'
                    : 'text-text-muted hover:text-text-main'
                }`}
              >
                全部 ({speakers.length})
              </button>
              <button
                type="button"
                aria-pressed={filterMode === 'pending'}
                onClick={() => setFilterMode('pending')}
                className={`px-2 py-0.5 rounded tabular-nums transition-colors ${
                  filterMode === 'pending'
                    ? 'font-medium bg-primary-soft text-primary-accent'
                    : 'text-text-muted hover:text-text-main'
                }`}
              >
                待確認 ({pendingCount})
              </button>
            </div>

            <div className="flex items-center gap-1 text-ui-xs">
              <button
                type="button"
                onClick={handleExpandAll}
                className="h-6 px-2 rounded border border-border bg-canvas hover:bg-surface-hover text-text-muted hover:text-text-main transition-colors"
              >
                全部展開
              </button>
              <button
                type="button"
                onClick={handleCollapseAll}
                className="h-6 px-2 rounded border border-border bg-canvas hover:bg-surface-hover text-text-muted hover:text-text-main transition-colors"
              >
                全部收合
              </button>
            </div>
          </div>
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto p-2.5 flex flex-col gap-1.5">
          {filterMode === 'pending' && pendingCount === 0 ? (
            <div className="rounded-md bg-success-soft/50 border border-success/30 px-3 py-2.5 text-ui-xs text-success flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>全部說話者皆已確認</span>
            </div>
          ) : null}

          {visibleSpeakers.map((sp) => {
          const draft =
            drafts[sp.speaker_label] ??
            buildInitialDraft(sp, profiles, profilesLoaded, defaultLang);
          const badge = getStatusBadge(sp.status, sp.reason);
          const modelLabel = sp.embedding_model ? formatVoiceprintModelLabel(sp.embedding_model) : null;
          const { canEnroll, disabledReason } = getEnrollEligibility(sp, draft);
          const isChecked = canEnroll && draft.addToVoiceprint;
          const isExisting = isTargetExistingProfile(draft.target);
          const isExpanded = expandedLabels.has(sp.speaker_label);
          const headerDisplayName = resolveHeaderDisplayName(sp, draft);
          const segments = sp.preview_segments ?? [];
          const hasRepresentative = segments.length > 0 && hasPlayableAudio;
          const canMiniPlay = hasRepresentative || sp.has_preview_clip;
          const rawSegIdx = segmentIndices[sp.speaker_label] ?? 0;
          const safeSegIdx = segments.length > 0 ? Math.min(rawSegIdx, segments.length - 1) : 0;
          const activeSeg = hasRepresentative ? segments[safeSegIdx] : undefined;
          const isMiniPlaying = Boolean(
            activeSeg &&
              previewAudio.activeSpeakerLabel === sp.speaker_label &&
              previewAudio.activeSegmentId === activeSeg.segment_id &&
              previewAudio.isPlaying,
          );

          return (
            <div
              key={sp.speaker_label}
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
                  onClick={() => toggleExpand(sp.speaker_label)}
                  className="flex-1 min-w-0 flex items-center gap-1.5 text-left"
                >
                  {isExpanded ? (
                    <ChevronDown
                      className="w-4 h-4 text-primary-accent shrink-0"
                      aria-hidden="true"
                    />
                  ) : (
                    <ChevronRight
                      className="w-4 h-4 text-text-muted shrink-0"
                      aria-hidden="true"
                    />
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
                    aria-label={
                      isMiniPlaying
                        ? `暫停 ${sp.speaker_label}`
                        : `快速播放 ${sp.speaker_label}`
                    }
                    disabled={
                      hasRepresentative &&
                      (previewAudio.isLoadingToken || Boolean(previewAudio.audioError))
                    }
                    onClick={(e) => {
                      e.stopPropagation();
                      if (hasRepresentative && activeSeg) {
                        previewAudio.toggleSegmentPlay(sp.speaker_label, activeSeg);
                      } else {
                        setExpandedLabels((prev) => {
                          const next = new Set(prev);
                          next.add(sp.speaker_label);
                          return next;
                        });
                      }
                    }}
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
                    jobId={job.job_id}
                    speakerLabel={sp.speaker_label}
                    hasPlayableAudio={hasPlayableAudio}
                    hasPreviewClip={sp.has_preview_clip}
                    previewSegments={sp.preview_segments ?? []}
                    controller={previewAudio}
                    selectedIndex={safeSegIdx}
                    onSelectedIndexChange={(idx) =>
                      setSegmentIndices((prev) => ({ ...prev, [sp.speaker_label]: idx }))
                    }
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
                              !profilesLoaded ||
                              profiles.some((p) => p.profile_id === cand.profile_id);
                            updateDraft(sp.speaker_label, (cur) => ({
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
                        onChange={(e) => {
                          const val = e.target.value;
                          updateDraft(sp.speaker_label, (cur) => {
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
                        }}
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
                            updateDraft(sp.speaker_label, (cur) => ({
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
                            updateDraft(sp.speaker_label, (cur) => ({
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
                            updateDraft(sp.speaker_label, (cur) => ({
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
                            updateDraft(sp.speaker_label, (cur) => ({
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
                          updateDraft(sp.speaker_label, (cur) => ({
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
        })}

        </div>

        {(formError || lastResult) ? (
          <div className="shrink-0 max-h-40 overflow-y-auto px-3.5 py-2 border-t border-border bg-surface flex flex-col gap-2">
            {formError ? (
              <p role="alert" className="text-ui-xs text-danger break-words">
                {formError}
              </p>
            ) : null}

            {lastResult ? (
              <div
                role="status"
                className="rounded-md bg-success-soft/60 border border-success/40 px-3.5 py-2.5 text-ui-xs text-text-main flex flex-col gap-1"
              >
                <div className="flex items-center gap-1.5 font-semibold text-success">
                  <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>已套用顯示名稱並更新</span>
                </div>
                <div>
                  已更新顯示名稱：
                  {updatedEntries.length > 0
                    ? updatedEntries.map(([lbl, name]) => `${lbl} → ${name}`).join('、')
                    : '皆維持匿名標籤'}
                </div>
                {(lastResult.created_profiles?.length ?? 0) > 0 ? (
                  <div>
                    已就地新建人物：
                    {lastResult.created_profiles!.map((p) => p.display_name).join('、')}
                  </div>
                ) : null}
                <div>
                  已重匯出產物：{lastResult.re_exported_kinds.join('、') || '無'} · 已入庫／更新聲紋{' '}
                  {lastResult.enrolled_sample_ids?.length ?? 0} 筆
                </div>
                {(lastResult.warnings?.length ?? 0) > 0 ? (
                  <div className="mt-1 rounded border border-amber-line/50 bg-amber-bg/40 px-2.5 py-1.5 text-amber-text flex flex-col gap-1">
                    <span className="font-medium">入庫與處理提醒：</span>
                    <ul className="list-disc pl-4 space-y-0.5">
                      {lastResult.warnings!.map((warning, idx) => (
                        <li key={`${idx}-${warning}`}>{warning}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="shrink-0 px-3.5 py-2.5 border-t border-border bg-surface-elevated/70 flex items-center justify-between gap-2">
          <div className="text-ui-xs text-text-muted tabular-nums">
            <span className={dirtyCount > 0 ? 'text-text-main font-medium' : ''}>
              已修改 {dirtyCount} 位
            </span>
            {' · '}
            <span>將入庫 {enrollCount} 位</span>
          </div>
          <Button type="submit" variant="primary" disabled={confirmMutation.isPending}>
            {confirmMutation.isPending ? '套用並更新中…' : '套用顯示名稱並更新'}
          </Button>
        </div>
      </form>
    </section>
  );
}
