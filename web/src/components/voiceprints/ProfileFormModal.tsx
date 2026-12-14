import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import {
  useCreateVoiceprintProfileMutation,
  useUpdateVoiceprintProfileMutation,
  validateVoiceprintProfileName,
  type VoiceprintProfile,
} from './api';

interface ProfileFormModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  submitLabel: string;
  pendingLabel: string;
  initialDisplayName?: string;
  initialNotes?: string;
  isPending: boolean;
  fallbackError: string;
  onSubmitValues: (displayName: string, notes: string) => Promise<void>;
}

function ProfileFormModal({
  open,
  onClose,
  title,
  submitLabel,
  pendingLabel,
  initialDisplayName = '',
  initialNotes = '',
  isPending,
  fallbackError,
  onSubmitValues,
}: ProfileFormModalProps) {
  const formId = useId();
  const nameInputId = useId();
  const nameHelpId = useId();
  const nameErrorId = useId();
  const notesInputId = useId();
  const nameInputRef = useRef<HTMLInputElement | null>(null);

  const [displayName, setDisplayName] = useState(initialDisplayName);
  const [notes, setNotes] = useState(initialNotes);
  const [editedName, setEditedName] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setDisplayName(initialDisplayName);
      setNotes(initialNotes);
      setEditedName(false);
      setValidationError(null);
      setServerError(null);
    }
  }, [open, initialDisplayName, initialNotes]);

  const activeError = validationError ?? serverError;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (isPending) return;

    const check = validateVoiceprintProfileName(displayName);
    if (!check.valid) {
      setValidationError(check.error);
      setServerError(null);
      nameInputRef.current?.focus();
      return;
    }

    setValidationError(null);
    setServerError(null);
    try {
      await onSubmitValues(check.name, notes.trim());
    } catch (err) {
      if (err instanceof ApiError) {
        setServerError(err.detail);
      } else {
        setServerError(fallbackError);
      }
      nameInputRef.current?.focus();
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      maxWidthClass="max-w-md"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={isPending}>
            取消
          </Button>
          <Button variant="primary" type="submit" form={formId} disabled={isPending}>
            {isPending ? pendingLabel : submitLabel}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        noValidate
        onSubmit={(e) => void handleSubmit(e)}
        className="flex flex-col gap-3"
      >
        <div className="flex flex-col gap-1">
          <label htmlFor={nameInputId} className="text-ui-xs font-medium text-text-muted">
            人物名稱 <span aria-hidden="true" className="text-danger">*</span>
          </label>
          <input
            ref={nameInputRef}
            id={nameInputId}
            name="display_name"
            type="text"
            required
            maxLength={100}
            value={displayName}
            aria-invalid={Boolean(activeError)}
            aria-describedby={activeError ? `${nameErrorId} ${nameHelpId}` : nameHelpId}
            onChange={(e) => {
              setDisplayName(e.target.value);
              setEditedName(true);
              if (validationError) setValidationError(null);
              if (serverError) setServerError(null);
            }}
            onBlur={() => {
              if (!editedName) return;
              const check = validateVoiceprintProfileName(displayName);
              setValidationError(check.valid ? null : check.error);
            }}
            placeholder="例如：王經理、陳工程師"
            autoFocus
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
          <span id={nameHelpId} className="text-ui-xs text-text-muted">
            不可為空、上限 100 字元，禁止控制字元
          </span>
          {activeError ? (
            <span id={nameErrorId} className="text-ui-xs text-danger" role="alert">
              {activeError}
            </span>
          ) : null}
        </div>

        <div className="flex flex-col gap-1">
          <label htmlFor={notesInputId} className="text-ui-xs font-medium text-text-muted">
            備註（選填）
          </label>
          <textarea
            id={notesInputId}
            name="notes"
            rows={2}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="例如：部門、職稱或常見麥克風環境"
            className="px-2.5 py-1.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
        </div>
      </form>
    </Modal>
  );
}

interface CreateProfileModalProps {
  open: boolean;
  onClose: () => void;
  onCreated?: (profile: VoiceprintProfile) => void;
}

export function CreateProfileModal({ open, onClose, onCreated }: CreateProfileModalProps) {
  const { pushToast } = useToast();
  const createMutation = useCreateVoiceprintProfileMutation();

  return (
    <ProfileFormModal
      open={open}
      onClose={onClose}
      title="新增人物"
      submitLabel="建立人物"
      pendingLabel="建立中…"
      isPending={createMutation.isPending}
      fallbackError="建立人物失敗，請稍後再試"
      onSubmitValues={async (validName, trimmedNotes) => {
        const created = await createMutation.mutateAsync({
          display_name: validName,
          notes: trimmedNotes,
        });
        pushToast({ variant: 'success', title: `已建立人物「${created.display_name}」` });
        onCreated?.(created);
        onClose();
      }}
    />
  );
}

interface EditProfileModalProps {
  profile: VoiceprintProfile | null;
  onClose: () => void;
}

export function EditProfileModal({ profile, onClose }: EditProfileModalProps) {
  const { pushToast } = useToast();
  const updateMutation = useUpdateVoiceprintProfileMutation();

  return (
    <ProfileFormModal
      open={profile !== null}
      onClose={onClose}
      title={profile ? `編輯人物「${profile.display_name}」` : '編輯人物'}
      submitLabel="儲存變更"
      pendingLabel="儲存中…"
      initialDisplayName={profile?.display_name ?? ''}
      initialNotes={profile?.notes ?? ''}
      isPending={updateMutation.isPending}
      fallbackError="更新人物資料失敗，請稍後再試"
      onSubmitValues={async (validName, trimmedNotes) => {
        if (!profile) return;
        const nameChanged = validName !== profile.display_name;
        const notesChanged = trimmedNotes !== (profile.notes ?? '').trim();
        if (!nameChanged && !notesChanged) {
          onClose();
          return;
        }
        const updated = await updateMutation.mutateAsync({
          profileId: profile.profile_id,
          body: {
            display_name: validName,
            notes: trimmedNotes,
          },
        });
        pushToast({ variant: 'success', title: `已更新人物「${updated.display_name}」` });
        onClose();
      }}
    />
  );
}
