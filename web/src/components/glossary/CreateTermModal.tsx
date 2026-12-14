import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useToast } from '../../context/ToastContext';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { CreateDomainModal } from './CreateDomainModal';
import { CREATE_DOMAIN_OPTION_VALUE, useCreateGlossaryTermMutation } from './api';

interface CreateTermModalProps {
  open: boolean;
  onClose: () => void;
  domains: string[];
  defaultDomain?: string;
}

export function CreateTermModal({
  open,
  onClose,
  domains,
  defaultDomain = '',
}: CreateTermModalProps) {
  const { pushToast } = useToast();
  const createMutation = useCreateGlossaryTermMutation();

  const [canonicalTerm, setCanonicalTerm] = useState('');
  const [domain, setDomain] = useState(defaultDomain);
  const [language, setLanguage] = useState('zh');
  const [status, setStatus] = useState<'active' | 'candidate'>('active');
  const [priorityWeight, setPriorityWeight] = useState('1');
  const [description, setDescription] = useState('');
  const [aliasesInput, setAliasesInput] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);
  const [createDomainOpen, setCreateDomainOpen] = useState(false);

  useEffect(() => {
    if (open) {
      setCanonicalTerm('');
      setDomain(defaultDomain);
      setLanguage('zh');
      setStatus('active');
      setPriorityWeight('1');
      setDescription('');
      setAliasesInput('');
      setValidationError(null);
      setCreateDomainOpen(false);
    }
  }, [open, defaultDomain]);

  const domainOptions = useMemo(
    () => Array.from(new Set([...domains, ...(domain ? [domain] : [])])),
    [domains, domain],
  );

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmedTerm = canonicalTerm.trim();
    if (!trimmedTerm) {
      setValidationError('請輸入標準詞名稱');
      return;
    }

    const parsedWeight = Number(priorityWeight);
    const safeWeight = Number.isFinite(parsedWeight) && parsedWeight > 0 ? parsedWeight : 1;
    const aliases = aliasesInput
      .split(/[,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean);

    setValidationError(null);
    try {
      await createMutation.mutateAsync({
        canonical_term: trimmedTerm,
        domain: domain.trim() || null,
        language: language.trim() || 'zh',
        status,
        priority_weight: safeWeight,
        description: description.trim(),
        aliases,
      });
      pushToast({ variant: 'success', title: `已新增標準詞「${trimmedTerm}」` });
      onClose();
    } catch {
      // 全域 ApiWiring 已透過 toast 顯示後端 detail
    }
  }

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title="新增標準詞"
        maxWidthClass="max-w-lg"
        footer={
          <>
            <Button variant="secondary" onClick={onClose} disabled={createMutation.isPending}>
              取消
            </Button>
            <Button
              variant="primary"
              type="submit"
              form="create-glossary-term-form"
              disabled={createMutation.isPending}
            >
              {createMutation.isPending ? '新增中…' : '建立標準詞'}
            </Button>
          </>
        }
      >
        <form
          id="create-glossary-term-form"
          noValidate
          onSubmit={handleSubmit}
          className="flex flex-col gap-3"
        >
          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              標準詞 <span className="text-danger">*</span>
            </span>
            <input
              type="text"
              value={canonicalTerm}
              onChange={(e) => {
                setCanonicalTerm(e.target.value);
                if (validationError) setValidationError(null);
              }}
              placeholder="例如：零信任架構"
              autoFocus
              className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
            {validationError ? (
              <span className="text-ui-xs text-danger" role="alert">
                {validationError}
              </span>
            ) : null}
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">領域</span>
              <select
                aria-label="領域"
                value={domain}
                onChange={(e) => {
                  const val = e.target.value;
                  if (val === CREATE_DOMAIN_OPTION_VALUE) {
                    setCreateDomainOpen(true);
                    return;
                  }
                  setDomain(val);
                }}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="">（使用預設領域）</option>
                {domainOptions.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
                <option value={CREATE_DOMAIN_OPTION_VALUE}>＋ 新增領域…</option>
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">初始狀態</span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value as 'active' | 'candidate')}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="active">啟用中（active）</option>
                <option value="candidate">候選（candidate）</option>
              </select>
            </label>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">語言</span>
              <select
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main focus:border-primary focus:ring-2 focus:ring-primary/30"
              >
                <option value="zh">zh（繁體中文）</option>
                <option value="en">en（英文）</option>
                <option value="ja">ja（日文）</option>
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="text-ui-xs font-medium text-text-muted">優先權重</span>
              <input
                type="number"
                min="0.1"
                step="0.1"
                value={priorityWeight}
                onChange={(e) => setPriorityWeight(e.target.value)}
                className="h-8 px-2.5 rounded-md bg-canvas border border-border font-mono text-ui-base text-text-main tabular-nums focus:border-primary focus:ring-2 focus:ring-primary/30"
              />
            </label>
          </div>

          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">語意說明（選填）</span>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="協助 LLM 判斷詞義的簡短說明"
              className="h-8 px-2.5 rounded-md bg-canvas border border-border text-ui-base text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>

          <label className="flex flex-col gap-1">
            <span className="text-ui-xs font-medium text-text-muted">
              初始誤聽別名（選填，以逗號或換行分隔）
            </span>
            <textarea
              rows={2}
              value={aliasesInput}
              onChange={(e) => setAliasesInput(e.target.value)}
              placeholder="例如：零新任, 靈信任"
              className="px-2.5 py-1.5 rounded-md bg-canvas border border-border font-mono text-ui-sm text-text-main placeholder:text-text-muted focus:border-primary focus:ring-2 focus:ring-primary/30"
            />
          </label>
        </form>
      </Modal>

      <CreateDomainModal
        open={createDomainOpen}
        onClose={() => setCreateDomainOpen(false)}
        onCreated={(createdName) => setDomain(createdName)}
      />
    </>
  );
}
