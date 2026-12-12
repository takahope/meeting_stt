import { useState, type FormEvent } from 'react';
import { getStoredApiKey, setStoredApiKey } from '../../api/client';
import { Button } from './Button';
import { Modal } from './Modal';

interface ApiKeyDialogProps {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}

export function ApiKeyDialog({ open, onClose, onSaved }: ApiKeyDialogProps) {
  const [value, setValue] = useState(() => getStoredApiKey());

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    setStoredApiKey(value);
    onSaved();
  };

  return (
    <Modal open={open} onClose={onClose} title="需要服務存取金鑰" maxWidthClass="max-w-md">
      <form onSubmit={handleSubmit} className="flex flex-col gap-3">
        <p className="text-ui-sm text-text-muted leading-relaxed">
          本服務已啟用 <code className="font-mono text-text-main">SERVICE_API_KEY</code>{' '}
          Bearer 驗證。請輸入存取金鑰，金鑰僅儲存在瀏覽器本機的{' '}
          <code className="font-mono text-text-main">localStorage</code>。
        </p>
        <div className="flex flex-col gap-1.5">
          <label htmlFor="service-api-key-input" className="text-ui-sm font-medium text-text-main">
            SERVICE_API_KEY
          </label>
          <input
            id="service-api-key-input"
            type="password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="請貼上 Bearer 金鑰"
            autoFocus
            className="h-9 px-3 rounded-md bg-canvas border border-border text-ui-base font-mono text-text-main"
          />
        </div>
        <div className="flex items-center justify-end gap-2 pt-2">
          <Button variant="secondary" onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="primary">
            儲存並重試
          </Button>
        </div>
      </form>
    </Modal>
  );
}
