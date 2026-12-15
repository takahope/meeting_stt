import { useRef, type KeyboardEvent, type MouseEvent, type PointerEvent } from 'react';
import { formatAudioTime } from './audioUtils';

export interface AudioSeekSliderProps {
  relativeTime: number;
  clipDuration: number;
  disabled: boolean;
  ariaLabel: string;
  onSeekRatio: (ratio: number) => void;
  className?: string;
  sliderClassName?: string;
  showTimeLabel?: boolean;
  'data-testid'?: string;
}

/**
 * 共用無障礙音訊進度條元件，支援滑鼠點擊、指標拖曳與鍵盤方向鍵／Home／End 操作。
 */
export function AudioSeekSlider({
  relativeTime,
  clipDuration,
  disabled,
  ariaLabel,
  onSeekRatio,
  className = 'flex-1 min-w-[110px] flex items-center gap-2',
  sliderClassName = '',
  showTimeLabel = true,
  'data-testid': dataTestId,
}: AudioSeekSliderProps) {
  const sliderRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  const progressPct =
    clipDuration > 0 ? Math.max(0, Math.min(100, (relativeTime / clipDuration) * 100)) : 0;
  const timeText = `${formatAudioTime(relativeTime)} / ${formatAudioTime(clipDuration)}`;

  const seekByClientX = (clientX: number) => {
    const track = sliderRef.current;
    if (!track || disabled) return;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = (clientX - rect.left) / rect.width;
    onSeekRatio(ratio);
  };

  const handleSliderClick = (e: MouseEvent<HTMLDivElement>) => {
    seekByClientX(e.clientX);
  };

  const handlePointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (disabled) return;
    draggingRef.current = true;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    seekByClientX(e.clientX);
  };

  const handlePointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current || disabled) return;
    seekByClientX(e.clientX);
  };

  const handlePointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return;
    draggingRef.current = false;
    e.currentTarget.releasePointerCapture?.(e.pointerId);
  };

  const handleSliderKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (disabled || clipDuration <= 0) return;
    const stepRatio = Math.min(0.1, 1 / clipDuration);
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      onSeekRatio(relativeTime / clipDuration - stepRatio);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      onSeekRatio(relativeTime / clipDuration + stepRatio);
    } else if (e.key === 'Home') {
      e.preventDefault();
      onSeekRatio(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      onSeekRatio(1);
    }
  };

  return (
    <div className={className}>
      <div
        ref={sliderRef}
        role="slider"
        data-testid={dataTestId}
        tabIndex={disabled ? -1 : 0}
        aria-label={ariaLabel}
        aria-valuemin={0}
        aria-valuemax={Number(clipDuration.toFixed(2))}
        aria-valuenow={Number(relativeTime.toFixed(2))}
        aria-valuetext={timeText}
        aria-disabled={disabled}
        onClick={handleSliderClick}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onKeyDown={handleSliderKeyDown}
        className={`relative flex-1 h-4 flex items-center select-none focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded ${
          disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'
        } ${sliderClassName}`.trim()}
      >
        <div className="w-full h-1.5 rounded-full bg-canvas border border-border overflow-hidden">
          <div
            className="h-full bg-primary transition-[width] duration-75"
            style={{ width: `${progressPct}%` }}
          />
        </div>
        <span
          aria-hidden="true"
          className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full bg-primary border border-on-primary shadow-sm pointer-events-none"
          style={{ left: `${progressPct}%` }}
        />
      </div>

      {showTimeLabel ? (
        <span className="font-mono text-ui-xs text-text-muted tabular-nums whitespace-nowrap shrink-0">
          {timeText}
        </span>
      ) : null}
    </div>
  );
}
