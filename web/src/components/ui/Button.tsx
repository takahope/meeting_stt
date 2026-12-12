import type { ButtonHTMLAttributes, ReactNode } from 'react';

export type ButtonVariant = 'primary' | 'secondary' | 'danger' | 'danger-solid' | 'ghost';
export type ButtonSize = 'sm' | 'md' | 'lg';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  children: ReactNode;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary:
    'bg-primary hover:bg-primary-hover text-on-primary border border-transparent disabled:opacity-50',
  secondary:
    'bg-surface-elevated hover:bg-surface-hover text-text-main border border-border disabled:opacity-50',
  danger:
    'bg-transparent hover:bg-danger-soft text-danger border border-danger/60 disabled:opacity-50',
  'danger-solid':
    'bg-danger hover:opacity-90 text-on-primary border border-transparent disabled:opacity-50',
  ghost:
    'bg-transparent hover:bg-surface-hover text-text-muted hover:text-text-main border border-transparent disabled:opacity-50',
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  // 與設計稿一致：一般按鈕 12px、小按鈕 11px
  sm: 'h-7 px-2.5 text-ui-xs',
  md: 'h-8 px-3 text-ui-sm',
  lg: 'h-10 px-5 text-ui-md',
};

export function Button({
  variant = 'secondary',
  size = 'md',
  type = 'button',
  className = '',
  children,
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={`rounded-md font-medium inline-flex items-center justify-center gap-1.5 transition-colors cursor-pointer disabled:cursor-not-allowed ${VARIANT_CLASSES[variant]} ${SIZE_CLASSES[size]} ${className}`}
      {...rest}
    >
      {children}
    </button>
  );
}
