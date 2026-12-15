import { useRef, type KeyboardEvent, type MouseEvent, type PointerEvent } from 'react';
import {
  Pause,
  Play,
  Repeat,
  RotateCcw,
  SkipBack,
  VolumeX,
} from 'lucide-react';
import { formatSeconds } from './reviewUtils';
import type { SegmentAudioPlayerController } from './useSegmentAudioPlayer';

interface SegmentAudioBarProps {
  hasPlayableAudio: boolean;
  player: SegmentAudioPlayerController;
}

export function SegmentAudioBar({ hasPlayableAudio, player }: SegmentAudioBarProps) {
  const sliderRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  if (!hasPlayableAudio) {
    return (
      <div
        role="status"
        aria-label="段落音訊狀態"
        className="px-4 py-2 border-b border-border bg-surface/60 text-ui-xs text-text-muted flex items-center gap-2 shrink-0"
      >
        <VolumeX className="w-3.5 h-3.5 shrink-0 text-text-muted" aria-hidden="true" />
        <span>此任務未保留原始錄音，無法播放音訊</span>
      </div>
    );
  }

  const {
    isPlaying,
    isLoadingToken,
    audioError,
    clipDuration,
    relativeTime,
    isClipPlayable,
    playbackRate,
    isLooping,
    autoPlayOnNext,
    togglePlayPause,
    replaySegment,
    seekBackward,
    seekRelativeProgress,
    cyclePlaybackRate,
    toggleLoop,
    toggleAutoPlayOnNext,
    retryAudio,
  } = player;

  const controlsDisabled = !isClipPlayable || isLoadingToken || Boolean(audioError);
  const progressPct =
    clipDuration > 0 ? Math.max(0, Math.min(100, (relativeTime / clipDuration) * 100)) : 0;
  const rateLabel = `${playbackRate === 1 ? '1.0' : playbackRate}x`;

  const seekByClientX = (clientX: number) => {
    const track = sliderRef.current;
    if (!track || controlsDisabled) return;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = (clientX - rect.left) / rect.width;
    seekRelativeProgress(ratio);
  };

  const handleSliderClick = (e: MouseEvent<HTMLDivElement>) => {
    seekByClientX(e.clientX);
  };

  const handlePointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (controlsDisabled) return;
    draggingRef.current = true;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    seekByClientX(e.clientX);
  };

  const handlePointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current || controlsDisabled) return;
    seekByClientX(e.clientX);
  };

  const handlePointerUp = (e: PointerEvent<HTMLDivElement>) => {
    if (!draggingRef.current) return;
    draggingRef.current = false;
    e.currentTarget.releasePointerCapture?.(e.pointerId);
  };

  const handleSliderKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (controlsDisabled || clipDuration <= 0) return;
    const stepRatio = Math.min(0.1, 1 / clipDuration);
    if (e.key === 'ArrowLeft') {
      e.preventDefault();
      seekRelativeProgress(relativeTime / clipDuration - stepRatio);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      seekRelativeProgress(relativeTime / clipDuration + stepRatio);
    } else if (e.key === 'Home') {
      e.preventDefault();
      seekRelativeProgress(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      seekRelativeProgress(1);
    }
  };

  return (
    <div
      aria-label="段落音訊播放列"
      className="px-4 py-1.5 border-b border-border bg-surface-elevated/80 flex items-center gap-2 shrink-0 flex-wrap"
    >
      {/* 播放／暫停 */}
      <button
        type="button"
        onClick={togglePlayPause}
        disabled={controlsDisabled}
        aria-label={isPlaying ? '暫停播放' : '播放本段'}
        title={isPlaying ? '暫停播放 (Space / ⌥Space)' : '播放本段 (Space / ⌥Space)'}
        className="h-7 w-7 rounded-md bg-primary hover:bg-primary-hover text-on-primary inline-flex items-center justify-center shrink-0 transition-colors disabled:opacity-45 disabled:cursor-not-allowed"
      >
        {isPlaying ? (
          <Pause className="w-3.5 h-3.5" aria-hidden="true" />
        ) : (
          <Play className="w-3.5 h-3.5 translate-x-[0.5px]" aria-hidden="true" />
        )}
      </button>

      {/* 重播本段 */}
      <button
        type="button"
        onClick={replaySegment}
        disabled={controlsDisabled}
        aria-label="重播本段"
        title="從段首重播本段 (R / ⌥R)"
        className="h-7 px-2 rounded-md border border-border bg-surface hover:bg-surface-hover text-text-main text-ui-xs font-medium inline-flex items-center gap-1 shrink-0 transition-colors disabled:opacity-45 disabled:cursor-not-allowed"
      >
        <SkipBack className="w-3 h-3" aria-hidden="true" />
        <span>重播</span>
      </button>

      {/* 倒退 2 秒 */}
      <button
        type="button"
        onClick={() => seekBackward(2)}
        disabled={controlsDisabled}
        aria-label="倒退 2 秒"
        title="倒退 2 秒 (B / ⌥B)"
        className="h-7 px-2 rounded-md border border-border bg-surface hover:bg-surface-hover text-text-main text-ui-xs font-mono font-medium inline-flex items-center gap-1 shrink-0 transition-colors disabled:opacity-45 disabled:cursor-not-allowed"
      >
        <RotateCcw className="w-3 h-3" aria-hidden="true" />
        <span>-2s</span>
      </button>

      {/* 本段相對時間進度條 */}
      <div className="flex-1 min-w-[110px] flex items-center gap-2">
        <div
          ref={sliderRef}
          role="slider"
          tabIndex={controlsDisabled ? -1 : 0}
          aria-label="本段相對播放進度"
          aria-valuemin={0}
          aria-valuemax={Number(clipDuration.toFixed(2))}
          aria-valuenow={Number(relativeTime.toFixed(2))}
          aria-valuetext={`${formatSeconds(relativeTime)} / ${formatSeconds(clipDuration)}`}
          aria-disabled={controlsDisabled}
          onClick={handleSliderClick}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onKeyDown={handleSliderKeyDown}
          className={`relative flex-1 h-4 flex items-center select-none focus:outline-none focus-visible:ring-2 focus-visible:ring-primary rounded ${
            controlsDisabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'
          }`}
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

        <span className="font-mono text-ui-xs text-text-muted tabular-nums whitespace-nowrap shrink-0">
          {formatSeconds(relativeTime)} / {formatSeconds(clipDuration)}
        </span>
      </div>

      {/* 倍速切換 */}
      <button
        type="button"
        onClick={cyclePlaybackRate}
        aria-label={`播放倍速 ${rateLabel}`}
        title="切換播放倍速（0.75x / 1.0x / 1.25x / 1.5x）"
        className="h-7 px-2 rounded-md border border-border bg-surface hover:bg-surface-hover text-text-main text-ui-xs font-mono font-medium tabular-nums shrink-0 transition-colors"
      >
        {rateLabel}
      </button>

      {/* 單段循環（Loop） */}
      <button
        type="button"
        onClick={toggleLoop}
        aria-pressed={isLooping}
        aria-label="單段循環"
        title="切換單段循環播放 (L / ⌥L)"
        className={`h-7 px-2 rounded-md border text-ui-xs font-medium inline-flex items-center gap-1 shrink-0 transition-colors ${
          isLooping
            ? 'bg-primary-soft text-primary-accent border-primary/40'
            : 'bg-surface hover:bg-surface-hover text-text-muted hover:text-text-main border-border'
        }`}
      >
        <Repeat className="w-3 h-3" aria-hidden="true" />
        <span>循環</span>
      </button>

      {/* 切段自動播 */}
      <button
        type="button"
        onClick={toggleAutoPlayOnNext}
        aria-pressed={autoPlayOnNext}
        aria-label="切段自動播"
        title="切換段落時自動從頭開播"
        className={`h-7 px-2 rounded-md border text-ui-xs font-medium inline-flex items-center shrink-0 transition-colors whitespace-nowrap ${
          autoPlayOnNext
            ? 'bg-primary-soft text-primary-accent border-primary/40'
            : 'bg-surface hover:bg-surface-hover text-text-muted hover:text-text-main border-border'
        }`}
      >
        <span>切段自動播</span>
      </button>

      {/* 票券或載入錯誤提示與手動重試 */}
      {audioError ? (
        <div
          role="alert"
          className="flex items-center gap-1.5 text-ui-xs text-danger bg-danger-soft border border-danger/30 rounded px-2 py-0.5 shrink-0"
        >
          <span>{audioError}</span>
          <button
            type="button"
            onClick={retryAudio}
            className="underline font-medium hover:opacity-80"
          >
            重試
          </button>
        </div>
      ) : null}
    </div>
  );
}
