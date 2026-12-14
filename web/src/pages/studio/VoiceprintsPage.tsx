import { Plus } from 'lucide-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Button } from '../../components/ui/Button';
import { CreateProfileModal } from '../../components/voiceprints/ProfileFormModal';
import { ProfilesTab } from '../../components/voiceprints/ProfilesTab';
import { VoiceprintSettingsTab } from '../../components/voiceprints/VoiceprintSettingsTab';
import { useVoiceprintProfilesQuery } from '../../components/voiceprints/api';

type VoiceprintsTab = 'profiles' | 'settings';

export function VoiceprintsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [createModalOpen, setCreateModalOpen] = useState(false);

  const tabParam = searchParams.get('tab');
  const activeTab: VoiceprintsTab = tabParam === 'settings' ? 'settings' : 'profiles';

  const profilesQuery = useVoiceprintProfilesQuery();
  const totalProfilesCount = profilesQuery.data?.total;

  function switchTab(nextTab: VoiceprintsTab) {
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set('tab', nextTab);
    setSearchParams(nextParams, { replace: true });
  }

  return (
    <div className="min-h-full flex flex-col">
      <header className="h-12 shrink-0 bg-surface border-b border-border px-5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-4 h-full">
          <h1 className="font-headline text-page-title text-text-main">聲紋管理</h1>
          <div className="flex items-center gap-1 h-full" role="tablist" aria-label="聲紋管理分頁">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'profiles'}
              onClick={() => switchTab('profiles')}
              className={`h-full px-3 text-ui-sm inline-flex items-center gap-1.5 border-b-2 transition-colors ${
                activeTab === 'profiles'
                  ? 'font-medium text-primary-accent border-primary-accent'
                  : 'text-text-muted hover:text-text-main border-transparent'
              }`}
            >
              <span>人物名冊</span>
              {totalProfilesCount !== undefined ? (
                <span className="px-1.5 py-0.5 rounded bg-surface-elevated text-text-muted text-ui-xs font-mono tabular-nums">
                  {totalProfilesCount.toLocaleString('zh-TW')}
                </span>
              ) : null}
            </button>

            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'settings'}
              onClick={() => switchTab('settings')}
              className={`h-full px-3 text-ui-sm inline-flex items-center gap-1.5 border-b-2 transition-colors ${
                activeTab === 'settings'
                  ? 'font-medium text-primary-accent border-primary-accent'
                  : 'text-text-muted hover:text-text-main border-transparent'
              }`}
            >
              <span>設定與驗證</span>
            </button>
          </div>
        </div>

        {activeTab === 'profiles' ? (
          <Button variant="primary" size="md" onClick={() => setCreateModalOpen(true)}>
            <Plus className="w-4 h-4" aria-hidden="true" />
            <span>新增人物</span>
          </Button>
        ) : null}
      </header>

      <div className="flex-1 p-5 flex flex-col gap-4 overflow-y-auto">
        {activeTab === 'profiles' ? (
          <ProfilesTab onOpenCreateModal={() => setCreateModalOpen(true)} />
        ) : (
          <VoiceprintSettingsTab />
        )}
      </div>

      <CreateProfileModal
        open={createModalOpen}
        onClose={() => setCreateModalOpen(false)}
      />
    </div>
  );
}
