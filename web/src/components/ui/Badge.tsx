import type { ReactNode } from 'react';

export type BadgeTone = 'neutral' | 'primary' | 'success' | 'warning' | 'danger' | 'cloud' | 'purple';

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: 'bg-surface-elevated text-text-muted border-border',
  primary: 'bg-primary-soft text-primary-accent border-primary/30',
  success: 'bg-success-soft text-success border-success/30',
  warning: 'bg-amber-bg text-amber-text border-amber-line/40',
  danger: 'bg-danger-soft text-danger border-danger/30',
  cloud: 'bg-cloud-soft text-cloud border-cloud/30',
  purple: 'bg-purple-soft text-purple border-purple/30',
};

const DOT_CLASSES: Record<BadgeTone, string> = {
  neutral: 'bg-text-muted',
  primary: 'bg-primary-accent',
  success: 'bg-success',
  warning: 'bg-amber-line',
  danger: 'bg-danger',
  cloud: 'bg-cloud',
  purple: 'bg-purple',
};

export function Badge({
  tone = 'neutral',
  dot = false,
  pulse = false,
  className = '',
  children,
}: {
  tone?: BadgeTone;
  dot?: boolean;
  pulse?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 py-0.5 rounded text-ui-xs font-medium whitespace-nowrap ${TONE_CLASSES[tone]} ${
        // 設計稿：帶狀態圓點的徽章有細框，其餘標籤只有底色
        dot ? 'px-2 border' : 'px-1.5 border-0'
      } ${className}`}
    >
      {dot ? (
        <span
          aria-hidden="true"
          className={`w-1.5 h-1.5 rounded-full ${DOT_CLASSES[tone]} ${pulse ? 'animate-pulse' : ''}`}
        />
      ) : null}
      {children}
    </span>
  );
}
