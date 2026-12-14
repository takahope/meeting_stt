import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AudioLines, CheckCircle2, Sparkles } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, apiRequest, type Schemas } from '../../api/client';
import { Badge, type BadgeTone } from '../ui/Badge';
import { Button } from '../ui/Button';

interface JobSpeakersVoiceprintPanelProps {
  job: Schemas['JobOut'];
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

function formatEmbeddingModel(model?: string | null): string | null {
  if (!model) return null;
  const lower = model.toLowerCase();
  if (lower.includes('pyannote')) return 'pyannote 原生';
  if (lower.includes('campplus') || lower.includes('cam++')) return 'CAM++ 共用';
  return model;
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

function getEnrollEligibility(
  sp: Schemas['JobSpeakerVoiceprintOut'],
  draft: SpeakerDraft,
): { canEnroll: boolean; disabledReason: string | null } {
  if (!sp.has_preview_clip) {
    return {
      canEnroll: false,
      disabledReason: '無可用乾淨預覽片段，無法加入聲紋庫',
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

export function JobSpeakersVoiceprintPanel({ job }: JobSpeakersVoiceprintPanelProps) {
  const queryClient = useQueryClient();
  const defaultLang = resolveDefaultLanguage(job);
  const [drafts, setDrafts] = useState<Record<string, SpeakerDraft>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<Schemas['ConfirmJobSpeakersResponse'] | null>(null);

  const voiceprintsQuery = useQuery({
    queryKey: ['job-speakers-voiceprints', job.job_id],
    enabled: Boolean(job.job_id),
    queryFn: () =>
      apiRequest<Schemas['JobSpeakersVoiceprintsResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/speakers/voiceprints`,
        { silentStatuses: [404] },
      ),
  });

  const profilesQuery = useQuery({
    queryKey: ['voiceprints', 'profiles'],
    enabled: Boolean(job.job_id),
    queryFn: () =>
      apiRequest<Schemas['VoiceprintProfilesResponse']>('/api/v1/voiceprints/profiles', {
        silentStatuses: [404],
      }),
  });

  const data = voiceprintsQuery.data;
  const speakers = data?.speakers ?? [];
  const profiles = profilesQuery.data?.profiles ?? [];
  const profilesLoaded = profilesQuery.isSuccess;

  useEffect(() => {
    setDrafts({});
    setFormError(null);
    setLastResult(null);
  }, [job.job_id]);

  useEffect(() => {
    if (!data?.speakers) return;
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
  }, [data, profiles, profilesLoaded, defaultLang]);

  const confirmMutation = useMutation({
    mutationFn: (payload: Schemas['ConfirmJobSpeakersRequest']) =>
      apiRequest<Schemas['ConfirmJobSpeakersResponse']>(
        `/api/v1/jobs/${encodeURIComponent(job.job_id)}/speakers/confirm`,
        {
          method: 'POST',
          body: payload,
          silentStatuses: [400, 404, 409],
        },
      ),
    onSuccess: async (res) => {
      setFormError(null);
      setLastResult(res);
      setDrafts((prev) => {
        const cleared: Record<string, SpeakerDraft> = {};
        for (const [label, draft] of Object.entries(prev)) {
          cleared[label] = { ...draft, dirty: false, addToVoiceprint: false };
        }
        return cleared;
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['job', job.job_id] }),
        queryClient.invalidateQueries({ queryKey: ['job-file', job.job_id], refetchType: 'all' }),
        queryClient.invalidateQueries({ queryKey: ['job-speakers-voiceprints', job.job_id] }),
        queryClient.invalidateQueries({ queryKey: ['voiceprints'] }),
        queryClient.invalidateQueries({ queryKey: ['job-segments', job.job_id] }),
      ]);
    },
    onError: (err) => {
      setLastResult(null);
      setFormError(err instanceof ApiError ? err.detail : '更新說話者與聲紋失敗');
    },
  });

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
    confirmMutation.mutate({ speakers: items });
  };

  const updatedEntries = lastResult ? Object.entries(lastResult.speakers) : [];

  return (
    <section
      aria-label="說話者與聲紋確認"
      className="rounded-md bg-surface border border-border p-4 flex flex-col gap-3.5"
    >
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <AudioLines className="w-4 h-4 text-primary-accent shrink-0" aria-hidden="true" />
          <h2 className="text-ui-md font-semibold text-text-main">說話者與聲紋確認</h2>
        </div>
        <span className="text-ui-xs text-text-muted">
          試聽乾淨片段、核對聲紋比對結果並可選擇入庫更新
        </span>
      </div>

      <form onSubmit={handleSubmit} className="flex flex-col gap-3">
        {speakers.map((sp) => {
          const draft =
            drafts[sp.speaker_label] ??
            buildInitialDraft(sp, profiles, profilesLoaded, defaultLang);
          const badge = getStatusBadge(sp.status, sp.reason);
          const modelLabel = formatEmbeddingModel(sp.embedding_model);
          const audioSrc = `/api/v1/jobs/${encodeURIComponent(job.job_id)}/speakers/${encodeURIComponent(sp.speaker_label)}/audio`;
          const { canEnroll, disabledReason } = getEnrollEligibility(sp, draft);
          const isChecked = canEnroll && draft.addToVoiceprint;
          const isExisting = isTargetExistingProfile(draft.target);

          return (
            <div
              key={sp.speaker_label}
              data-testid={`speaker-voiceprint-row-${sp.speaker_label}`}
              className="rounded-md bg-canvas border border-border p-3.5 flex flex-col gap-3"
            >
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-mono text-ui-sm font-semibold text-text-main">
                    {sp.speaker_label}
                  </span>
                  <Badge tone={badge.tone} dot>
                    {badge.label}
                  </Badge>
                  {sp.confirmed_to_voiceprint ? (
                    <Badge tone="success">已入庫</Badge>
                  ) : null}
                  {modelLabel ? <Badge tone="neutral">{modelLabel}</Badge> : null}
                </div>

                <div className="flex items-center gap-3 text-ui-xs text-text-muted tabular-nums">
                  {sp.score !== null && sp.score !== undefined ? (
                    <span>Top-1 分數：{sp.score.toFixed(3)}</span>
                  ) : null}
                  {sp.margin !== null && sp.margin !== undefined ? (
                    <span>候選差距：{sp.margin.toFixed(3)}</span>
                  ) : null}
                </div>
              </div>

              <div className="flex items-center gap-3 flex-wrap">
                {sp.has_preview_clip ? (
                  <audio
                    controls
                    preload="none"
                    src={audioSrc}
                    aria-label={`${sp.speaker_label} 乾淨語音預覽`}
                    className="h-8 max-w-full"
                  />
                ) : (
                  <span className="text-ui-xs text-text-muted">無可用預覽片段</span>
                )}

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
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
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
                  <div className="flex items-end pb-1.5 text-ui-xs text-text-muted">
                    輸出物將維持使用匿名標籤 {sp.speaker_label}
                  </div>
                )}
              </div>

              <div className="flex items-center justify-between gap-3 flex-wrap pt-2 border-t border-border/60">
                <div className="flex flex-col gap-0.5">
                  <label
                    className={`inline-flex items-center gap-2 text-ui-xs ${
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
                    <span className="text-ui-xs text-text-muted pl-6">{disabledReason}</span>
                  ) : null}
                </div>

                <label className="inline-flex items-center gap-2 text-ui-xs text-text-muted">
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
          );
        })}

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
              <div className="text-amber-text">提醒：{lastResult.warnings!.join('；')}</div>
            ) : null}
          </div>
        ) : null}

        <div className="flex items-center justify-end gap-2 pt-1">
          <Button type="submit" variant="primary" disabled={confirmMutation.isPending}>
            {confirmMutation.isPending ? '套用並更新中…' : '套用顯示名稱並更新'}
          </Button>
        </div>
      </form>
    </section>
  );
}
