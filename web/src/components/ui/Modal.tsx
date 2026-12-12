import { useEffect, useId, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  maxWidthClass?: string;
}

export function Modal({
  open,
  onClose,
  title,
  children,
  footer,
  maxWidthClass = 'max-w-lg',
}: ModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  if (!open) {
    return null;
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialogRef.current) {
          onClose();
        }
      }}
      className={`${maxWidthClass} w-full rounded-lg bg-surface-elevated border border-border text-text-main p-0 shadow-2xl backdrop:bg-black/65`}
    >
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <h1 id={titleId} className="text-ui-title text-text-main">
          {title}
        </h1>
        <button
          type="button"
          onClick={onClose}
          aria-label="關閉對話框"
          className="w-7 h-7 rounded-md flex items-center justify-center text-text-muted hover:text-text-main hover:bg-surface-hover"
        >
          <X className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>
      <div className="p-4 text-ui-base">{children}</div>
      {footer ? (
        <div className="px-4 py-3 border-t border-border bg-surface/60 flex items-center justify-end gap-2">
          {footer}
        </div>
      ) : null}
    </dialog>
  );
}
