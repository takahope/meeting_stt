import { AudioLines, CheckCircle2, PanelRightClose } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, type Schemas } from '../../api/client';
import { Button } from '../ui/Button';
import { useSpeakerPreviewAudio } from '../voiceprints/useSpeakerPreviewAudio';
import {
  useConfirmJobSpeakersMutation,
  useJobSpeakersVoiceprintsQuery,
  useVoiceprintProfilesQuery,
} from '../voiceprints/api';
import {
  SpeakerVoiceprintItem,
  buildInitialDraft,
  getEnrollEligibility,
  type SpeakerDraft,
  type VoiceprintLang,
} from './SpeakerVoiceprintItem';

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

function resolveDefaultLanguage(job: Schemas['JobOut']): VoiceprintLang {
  const raw = job.request_params?.language;
  if (raw === 'zh' || raw === 'en' || raw === 'ja') {
    return raw;
  }
  return 'zh';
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

/**
 * 任務詳情頁右側「說話者與聲紋確認」面板：
 * 管理篩選、手風琴展開、草稿狀態與單一受控音訊控制器。
 */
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
  const speakers = useMemo(() => data?.speakers ?? [], [data?.speakers]);
  const profiles = useMemo(
    () => profilesQuery.data?.profiles ?? [],
    [profilesQuery.data?.profiles],
  );
  const profilesLoaded = profilesQuery.isSuccess;
  const hasPlayableAudio = Boolean(data?.has_playable_audio);

  const previewAudio = useSpeakerPreviewAudio({
    jobId: job.job_id,
    hasPlayableAudio,
  });

  const confirmMutation = useConfirmJobSpeakersMutation(job.job_id);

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

  useEffect(() => {
    if (!isOpen) {
      previewAudio.pause();
    }
  }, [isOpen, previewAudio.pause]);

  // 切換任務時重置表單草稿、篩選條件與手風琴狀態
  useEffect(() => {
    setDrafts({});
    setFilterMode('all');
    setExpandedLabels(new Set());
    setSegmentIndices({});
    autoExpandedJobRef.current = null;
    setFormError(null);
    setLastResult(null);
  }, [job.job_id]);

  // 初次載入說話者資料時預設展開首位待確認項目（若皆已確認則展開首位）並同步未修改草稿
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

  // 切換篩選隱藏目前正在播放的說話者時，立即暫停音訊避免狀態殘留
  useEffect(() => {
    if (!data || !data.diarization_enabled || speakers.length === 0) return;
    const visibleSet = new Set(visibleSpeakers.map((sp) => sp.speaker_label));
    const repHidden =
      previewAudio.activeSpeakerLabel !== null &&
      !visibleSet.has(previewAudio.activeSpeakerLabel);
    const cleanHidden =
      previewAudio.activeCleanSpeakerLabel !== null &&
      !visibleSet.has(previewAudio.activeCleanSpeakerLabel);
    if (repHidden || cleanHidden) {
      previewAudio.pause();
    }
  }, [
    data,
    speakers.length,
    visibleSpeakers,
    previewAudio.activeSpeakerLabel,
    previewAudio.activeCleanSpeakerLabel,
    previewAudio.pause,
  ]);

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

  const toggleExpand = (label: string) => {
    const willCollapse = expandedLabels.has(label);
    if (willCollapse && previewAudio.activeCleanSpeakerLabel === label) {
      previewAudio.pause();
    }
    setExpandedLabels((prev) => {
      const next = new Set(prev);
      if (next.has(label)) {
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

  const updatedEntries = lastResult ? Object.entries(lastResult.speakers) : [];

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
            return (
              <SpeakerVoiceprintItem
                key={sp.speaker_label}
                jobId={job.job_id}
                speaker={sp}
                draft={draft}
                profiles={profiles}
                profilesLoaded={profilesLoaded}
                hasPlayableAudio={hasPlayableAudio}
                isExpanded={expandedLabels.has(sp.speaker_label)}
                selectedSegmentIndex={segmentIndices[sp.speaker_label] ?? 0}
                previewAudio={previewAudio}
                onToggleExpand={toggleExpand}
                onSelectedSegmentIndexChange={(label, idx) =>
                  setSegmentIndices((prev) => ({ ...prev, [label]: idx }))
                }
                onUpdateDraft={updateDraft}
              />
            );
          })}
        </div>

        {formError || lastResult ? (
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
          <div className="text-ui-xs text-text-muted tabular-nums min-w-0">
            {dirtyCount === 0 && enrollCount === 0 ? (
              <span>尚未變更設定 · 送出將依目前指派套用並更新輸出檔</span>
            ) : (
              <>
                <span className={dirtyCount > 0 ? 'text-text-main font-medium' : ''}>
                  已修改 {dirtyCount} 位
                </span>
                {' · '}
                <span>將入庫 {enrollCount} 位</span>
              </>
            )}
          </div>
          <Button type="submit" variant="primary" disabled={confirmMutation.isPending}>
            {confirmMutation.isPending ? '套用並更新中…' : '套用顯示名稱並更新'}
          </Button>
        </div>
      </form>
    </section>
  );
}
