import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ApiError } from '../../api/client';
import { useToast } from '../../context/ToastContext';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import {
  useCreateGlossaryDomainMutation,
  useUpdateGlossaryDomainMutation,
  validateDomainName,
  type GlossaryDomain,
} from './api';

interface DomainFormModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  submitLabel: string;
  pendingLabel: string;
  initialName?: string;
  initialDescription?: string;
  isPending: boolean;
  fallbackError: string;
  onSubmitValues: (name: string, description: string) => Promise<void>;
}

function DomainFormModal({
  open,
  onClose,
  title,
  submitLabel,
  pendingLabel,
  initialName = '',
  initialDescription = '',
  isPending,
  fallbackError,
  onSubmitValues,
}: DomainFormModalProps) {
  const formId = useId();
  const nameInputId = useId();
  const nameHelpId = useId();
  const nameErrorId = useId();
  const descInputId = useId();
  const nameInputRef = useRef<HTMLInputElement | null>(null);

  const [name, setName] = useState(initialName);
  const [description, setDescription] = useState(initialDescription);
  const [editedName, setEditedName] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setName(initialName);
      setDescription(initialDescription);
      setEditedName(false);
      setValidationError(null);
      setServerError(null);
    }
  }, [open, initialName, initialDescription]);

  const activeError = validationError ?? serverError;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (isPending) return;

    const check = validateDomainName(name);
    if (!check.valid) {
      setValidationError(check.error);
      setServerError(null);
      nameInputRef.current?.focus();
      return;
    }

    setValidationError(null);
    setServerError(null);
    try {
      await onSubmitValues(check.name, description.trim());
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
            領域名稱 <span aria-hidden="true" className="text-danger">*</span>
          </label>
          <input
            ref={nameInputRef}
            id={nameInputId}
            name="domain_name"
            type="text"
            required
            maxLength={128}
            value={name}
            aria-invalid={Boolean(activeError)}
            aria-describedby={activeError ? `${nameErrorId} ${nameHelpId}` : nameHelpId}
            onChange={(e) => {
              setName(e.target.value);
              setEditedName(true);
              if (validationError) setValidationError(null);
              if (serverError) setServerError(null);
            }}
            onBlur={() => {
              if (!editedName) return;
              const check = validateDomainName(name);
              setValidationError(check.valid ? null : check.error);
            }}
            placeholder="例如：法務合規、半導體"
            autoFocus
            className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
          <span id={nameHelpId} className="text-ui-xs text-text-muted">
            不可為空、上限 64 字元，禁止控制字元與斜線（/ 或 \）
          </span>
          {activeError ? (
            <span id={nameErrorId} className="text-ui-xs text-danger" role="alert">
              {activeError}
            </span>
          ) : null}
        </div>

        <div className="flex flex-col gap-1">
          <label htmlFor={descInputId} className="text-ui-xs font-medium text-text-muted">
            領域說明（選填）
          </label>
          <textarea
            id={descInputId}
            name="domain_description"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="說明此領域適用的會議或專有名詞範圍"
            className="px-2.5 py-1.5 rounded-md bg-canvas border border-border text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
          />
        </div>
      </form>
    </Modal>
  );
}

interface CreateDomainModalProps {
  open: boolean;
  onClose: () => void;
  onCreated?: (domainName: string) => void;
}

export function CreateDomainModal({ open, onClose, onCreated }: CreateDomainModalProps) {
  const { pushToast } = useToast();
  const createMutation = useCreateGlossaryDomainMutation();

  return (
    <DomainFormModal
      open={open}
      onClose={onClose}
      title="新增領域"
      submitLabel="建立領域"
      pendingLabel="建立中…"
      isPending={createMutation.isPending}
      fallbackError="建立領域失敗，請稍後再試"
      onSubmitValues={async (validName, trimmedDesc) => {
        const created = await createMutation.mutateAsync({
          name: validName,
          description: trimmedDesc,
        });
        pushToast({ variant: 'success', title: `已新增領域「${created.name}」` });
        onCreated?.(created.name);
        onClose();
      }}
    />
  );
}

interface EditDomainModalProps {
  domain: GlossaryDomain | null;
  onClose: () => void;
}

export function EditDomainModal({ domain, onClose }: EditDomainModalProps) {
  const { pushToast } = useToast();
  const updateMutation = useUpdateGlossaryDomainMutation();

  return (
    <DomainFormModal
      open={domain !== null}
      onClose={onClose}
      title={domain ? `編輯領域「${domain.name}」` : '編輯領域'}
      submitLabel="儲存變更"
      pendingLabel="儲存中…"
      initialName={domain?.name ?? ''}
      initialDescription={domain?.description ?? ''}
      isPending={updateMutation.isPending}
      fallbackError="更新領域失敗，請稍後再試"
      onSubmitValues={async (validName, trimmedDesc) => {
        if (!domain) return;
        const nameChanged = validName !== domain.name;
        const descChanged = trimmedDesc !== (domain.description ?? '').trim();
        if (!nameChanged && !descChanged) {
          onClose();
          return;
        }
        const updated = await updateMutation.mutateAsync({
          name: domain.name,
          body: {
            ...(nameChanged ? { new_name: validName } : {}),
            ...(descChanged ? { description: trimmedDesc } : {}),
          },
        });
        pushToast({
          variant: 'success',
          title: nameChanged
            ? `已將領域「${domain.name}」更新為「${updated.name}」`
            : `已更新領域「${updated.name}」說明`,
        });
        onClose();
      }}
    />
  );
}
