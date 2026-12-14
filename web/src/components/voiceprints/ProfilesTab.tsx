import { ChevronDown, ChevronRight, Pencil, Plus, Search, Trash2, User } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useToast } from '../../context/ToastContext';
import { formatDateTime } from '../jobs/jobFormatters';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/ConfirmDialog';
import { EmptyState } from '../ui/EmptyState';
import { Spinner } from '../ui/Spinner';
import { ProfileDetailPanel } from './ProfileDetailPanel';
import { EditProfileModal } from './ProfileFormModal';
import {
  formatVoiceprintModelLabel,
  useDeleteVoiceprintProfileMutation,
  useVoiceprintProfilesQuery,
  type VoiceprintProfile,
} from './api';

interface ProfilesTabProps {
  onOpenCreateModal: () => void;
}

export function ProfilesTab({ onOpenCreateModal }: ProfilesTabProps) {
  const { pushToast } = useToast();
  const profilesQuery = useVoiceprintProfilesQuery();
  const deleteProfileMutation = useDeleteVoiceprintProfileMutation();

  const [searchText, setSearchText] = useState('');
  const [expandedProfileId, setExpandedProfileId] = useState<string | null>(null);
  const [editingProfile, setEditingProfile] = useState<VoiceprintProfile | null>(null);
  const [deletingProfile, setDeletingProfile] = useState<VoiceprintProfile | null>(null);

  const profiles = useMemo(() => profilesQuery.data?.profiles ?? [], [profilesQuery.data]);

  const filteredProfiles = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return profiles;
    return profiles.filter(
      (p) =>
        p.display_name.toLowerCase().includes(q) ||
        (p.notes ?? '').toLowerCase().includes(q),
    );
  }, [profiles, searchText]);

  async function handleConfirmDelete() {
    if (!deletingProfile || deleteProfileMutation.isPending) return;
    const target = deletingProfile;
    await deleteProfileMutation.mutateAsync(target.profile_id);
    if (expandedProfileId === target.profile_id) {
      setExpandedProfileId(null);
    }
    setDeletingProfile(null);
    pushToast({
      variant: 'info',
      title: `已永久刪除「${target.display_name}」及全部語音樣本`,
    });
  }

  if (profilesQuery.isPending) {
    return (
      <div className="py-10 flex justify-center">
        <Spinner label="載入人物聲紋名冊中…" />
      </div>
    );
  }

  if (profilesQuery.isError) {
    return (
      <EmptyState
        title="無法載入人物聲紋名冊"
        description={
          profilesQuery.error instanceof Error ? profilesQuery.error.message : '發生未知錯誤'
        }
        action={
          <Button variant="secondary" onClick={() => void profilesQuery.refetch()}>
            重新嘗試
          </Button>
        }
      />
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="relative flex-1 min-w-[220px] max-w-sm">
          <Search
            className="w-4 h-4 text-text-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            aria-label="搜尋人物名稱或備註"
            placeholder="搜尋人物名稱或備註…"
            className="w-full h-8 pl-8 pr-3 rounded-md bg-surface border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
        </div>
        <span className="text-ui-xs text-text-muted tabular-nums">
          共 {profiles.length} 位人物
        </span>
      </div>

      {profiles.length === 0 ? (
        <EmptyState
          title="尚未建立任何人物聲紋"
          description="新增團隊成員後即可上傳自然語音檔或從歷史會議匯入乾淨說話片段，作為後續轉錄自動預填人名的依據。"
          action={
            <Button variant="primary" onClick={onOpenCreateModal}>
              <Plus className="w-4 h-4" aria-hidden="true" />
              <span>新增人物</span>
            </Button>
          }
        />
      ) : filteredProfiles.length === 0 ? (
        <EmptyState
          title="沒有符合條件的人物"
          description={`找不到包含「${searchText.trim()}」的人物紀錄。`}
          action={
            <Button variant="secondary" onClick={() => setSearchText('')}>
              清除搜尋條件
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-3">
          {filteredProfiles.map((profile) => {
            const isExpanded = expandedProfileId === profile.profile_id;
            const protoModels = profile.prototype_models ?? [];
            return (
              <article
                key={profile.profile_id}
                data-testid={`voiceprint-profile-${profile.profile_id}`}
                className="rounded-md bg-surface border border-border overflow-hidden"
              >
                <div className="px-4 py-3 flex items-start justify-between gap-4 flex-wrap">
                  <div className="flex items-start gap-3 min-w-0 flex-1">
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedProfileId(isExpanded ? null : profile.profile_id)
                      }
                      aria-expanded={isExpanded}
                      aria-label={
                        isExpanded
                          ? `收合「${profile.display_name}」詳情`
                          : `展開「${profile.display_name}」詳情`
                      }
                      className="mt-0.5 w-7 h-7 rounded-md flex items-center justify-center text-text-muted hover:text-text-main hover:bg-surface-hover shrink-0"
                    >
                      {isExpanded ? (
                        <ChevronDown className="w-4 h-4" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="w-4 h-4" aria-hidden="true" />
                      )}
                    </button>

                    <div className="min-w-0 flex-1 flex flex-col gap-1.5">
                      <div className="flex items-center gap-2 flex-wrap">
                        <User className="w-4 h-4 text-primary-accent shrink-0" aria-hidden="true" />
                        <h2 className="text-ui-md font-semibold text-text-main truncate">
                          {profile.display_name}
                        </h2>
                        <Badge tone={profile.sample_count > 0 ? 'primary' : 'neutral'}>
                          {profile.sample_count} 筆樣本
                        </Badge>
                        {protoModels.length > 0 ? (
                          protoModels.map((model) => (
                            <Badge key={model} tone="success">
                              {formatVoiceprintModelLabel(model)}
                            </Badge>
                          ))
                        ) : (
                          <Badge tone="warning">尚無可用原型</Badge>
                        )}
                      </div>

                      <div className="flex items-center gap-4 text-ui-xs text-text-muted flex-wrap">
                        <span>{profile.notes?.trim() ? profile.notes : '（無備註）'}</span>
                        <span className="font-mono tabular-nums">
                          更新：{formatDateTime(profile.updated_at)}
                        </span>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        setExpandedProfileId(isExpanded ? null : profile.profile_id)
                      }
                    >
                      {isExpanded ? '收合樣本' : '樣本與上傳'}
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setEditingProfile(profile)}
                    >
                      <Pencil className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>編輯</span>
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      onClick={() => setDeletingProfile(profile)}
                    >
                      <Trash2 className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>刪除人物</span>
                    </Button>
                  </div>
                </div>

                {isExpanded ? <ProfileDetailPanel profileId={profile.profile_id} /> : null}
              </article>
            );
          })}
        </div>
      )}

      <EditProfileModal
        profile={editingProfile}
        onClose={() => setEditingProfile(null)}
      />

      <ConfirmDialog
        open={deletingProfile !== null}
        title={
          deletingProfile
            ? `確認永久刪除人物「${deletingProfile.display_name}」`
            : '確認永久刪除人物'
        }
        description="將永久刪除該人物名稱、全部語音樣本音訊檔、向量、原型與任務映射紀錄（不可復原）；既往已產出之會議逐字稿、字幕與總結不受影響。"
        confirmLabel="永久刪除"
        cancelLabel="取消"
        danger
        busy={deleteProfileMutation.isPending}
        onConfirm={() => void handleConfirmDelete()}
        onCancel={() => {
          if (!deleteProfileMutation.isPending) setDeletingProfile(null);
        }}
      />
    </div>
  );
}
