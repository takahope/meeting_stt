import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type PointerEvent } from 'react';
import { Pause, Play, SkipForward } from 'lucide-react';
import type { Schemas } from '../../api/client';
import { formatSeconds, formatTimeRange } from '../review/reviewUtils';
import { AuthorizedAudio } from './AuthorizedAudio';
import { jobSpeakerAudioUrl } from './api';
import {
  computePreviewClipWindow,
  type SpeakerPreviewAudioController,
} from './useSpeakerPreviewAudio';

export interface SpeakerPreviewPlayerProps {
  jobId: string;
  speakerLabel: string;
  hasPlayableAudio: boolean;
  hasPreviewClip: boolean;
  previewSegments: Schemas['SpeakerPreviewSegmentOut'][];
  controller: SpeakerPreviewAudioController;
}

/**
 * 說話者試聽列共用元件：
 * - 有可播放原始錄音與代表段落時，預設呈現精簡單行代表段落試聽列（支援進度控制與「下一段」切換）。
 * - 若同時有預切乾淨檔，提供「聽乾淨入庫片段」與「切回代表段落」切換鈕。
 * - 僅有預切乾淨檔時，直接顯示既有授權乾淨語音預覽；兩者皆無時顯示柔和提示。
 */
export function SpeakerPreviewPlayer({
  jobId,
  speakerLabel,
  hasPlayableAudio,
  hasPreviewClip,
  previewSegments,
  controller,
}: SpeakerPreviewPlayerProps) {
  const [segIndex, setSegIndex] = useState(0);
  const [useCleanClip, setUseCleanClip] = useState(false);

  const sliderRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  useEffect(() => {
    setSegIndex(0);
    setUseCleanClip(false);
  }, [jobId, speakerLabel]);

  const hasRepresentative = previewSegments.length > 0 && hasPlayableAudio;

  // 情況 B：使用預切乾淨片段（主動切換，或無可用代表段落但有乾淨片段）
  if ((useCleanClip && hasPreviewClip) || (!hasRepresentative && hasPreviewClip)) {
    return (
      <div className="flex items-center gap-2 flex-wrap">
        <AuthorizedAudio
          src={jobSpeakerAudioUrl(jobId, speakerLabel)}
          ariaLabel={`${speakerLabel} 乾淨語音預覽`}
        />
        {hasRepresentative ? (
          <button
            type="button"
            onClick={() => setUseCleanClip(false)}
            className="h-7 px-2 rounded-md border border-border bg-surface hover:bg-surface-hover text-ui-xs text-text-muted hover:text-text-main transition-colors whitespace-nowrap shrink-0"
          >
            切回代表段落
          </button>
        ) : null}
      </div>
    );
  }

  // 情況 C：無可用代表段落亦無預切乾淨片段
  if (!hasRepresentative) {
    return <span className="text-ui-xs text-text-muted">無可用預覽片段</span>;
  }

  // 情況 A：代表段落試聽列
  const safeIndex = Math.min(segIndex, previewSegments.length - 1);
  const curSeg = previewSegments[safeIndex];
  const clipWindow = computePreviewClipWindow(
    curSeg.start,
    curSeg.end,
    controller.mediaDuration,
  );
  const clipDuration = Math.max(0, clipWindow.clipEnd - clipWindow.clipStart);

  const isActiveSegment =
    controller.activeSpeakerLabel === speakerLabel &&
    controller.activeSegmentId === curSeg.segment_id;
  const isThisPlaying = isActiveSegment && controller.isPlaying;
  const relativeTime = isActiveSegment
    ? Math.max(0, Math.min(clipDuration, controller.currentTime - clipWindow.clipStart))
    : 0;
  const progressPct =
    clipDuration > 0 ? Math.max(0, Math.min(100, (relativeTime / clipDuration) * 100)) : 0;

  const controlsDisabled =
    clipDuration <= 0 || controller.isLoadingToken || Boolean(controller.audioError);
  const summaryText = curSeg.text.trim()
    ? curSeg.text.trim()
    : formatTimeRange(curSeg.start, curSeg.end);
  const showRowError =
    Boolean(controller.audioError) &&
    (controller.activeSpeakerLabel === null || controller.activeSpeakerLabel === speakerLabel);

  const seekByClientX = (clientX: number) => {
    const track = sliderRef.current;
    if (!track || controlsDisabled) return;
    const rect = track.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = (clientX - rect.left) / rect.width;
    controller.seekRelative(speakerLabel, curSeg, ratio);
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
      controller.seekRelative(speakerLabel, curSeg, relativeTime / clipDuration - stepRatio);
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      controller.seekRelative(speakerLabel, curSeg, relativeTime / clipDuration + stepRatio);
    } else if (e.key === 'Home') {
      e.preventDefault();
      controller.seekRelative(speakerLabel, curSeg, 0);
    } else if (e.key === 'End') {
      e.preventDefault();
      controller.seekRelative(speakerLabel, curSeg, 1);
    }
  };

  const handleCycleNext = () => {
    const nextIndex = (safeIndex + 1) % previewSegments.length;
    setSegIndex(nextIndex);
    if (isThisPlaying) {
      controller.playSegment(speakerLabel, previewSegments[nextIndex]);
    }
  };

  return (
    <div className="flex flex-col gap-1.5 flex-1 min-w-0">
      <div className="min-h-8 px-2.5 py-1 rounded-md bg-surface border border-border flex items-center gap-2 flex-wrap">
        {/* 播放／暫停 */}
        <button
          type="button"
          onClick={() => controller.toggleSegmentPlay(speakerLabel, curSeg)}
          disabled={controlsDisabled}
          aria-pressed={isThisPlaying}
          aria-label={isThisPlaying ? `暫停 ${speakerLabel} 代表段落` : `播放 ${speakerLabel} 代表段落`}
          className="h-7 w-7 rounded-md bg-primary hover:bg-primary-hover text-on-primary inline-flex items-center justify-center shrink-0 transition-colors disabled:opacity-45 disabled:cursor-not-allowed"
        >
          {isThisPlaying ? (
            <Pause className="w-3.5 h-3.5" aria-hidden="true" />
          ) : (
            <Play className="w-3.5 h-3.5 translate-x-[0.5px]" aria-hidden="true" />
          )}
        </button>

        {/* 段內相對進度條 */}
        <div className="flex items-center gap-2 min-w-[130px] w-[160px] shrink-0">
          <div
            ref={sliderRef}
            role="slider"
            tabIndex={controlsDisabled ? -1 : 0}
            aria-label={`${speakerLabel} 代表段落播放進度`}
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

        {/* 單行發話文字摘要 */}
        <span
          title={summaryText}
          className="flex-1 min-w-[120px] truncate text-ui-xs text-text-main"
        >
          {summaryText}
        </span>

        {/* 下一段切換（超過 1 段時顯示） */}
        {previewSegments.length > 1 ? (
          <button
            type="button"
            onClick={handleCycleNext}
            className="h-7 px-2 rounded-md border border-border bg-canvas hover:bg-surface-hover text-ui-xs text-text-main font-medium tabular-nums inline-flex items-center gap-1 shrink-0 transition-colors whitespace-nowrap"
          >
            <SkipForward className="w-3 h-3" aria-hidden="true" />
            <span>
              下一段 ({safeIndex + 1}/{previewSegments.length})
            </span>
          </button>
        ) : null}

        {/* 同時具備預切乾淨檔時，提供輕量切換鈕 */}
        {hasPreviewClip ? (
          <button
            type="button"
            onClick={() => {
              controller.pause();
              setUseCleanClip(true);
            }}
            className="h-7 px-2 rounded-md border border-border bg-canvas hover:bg-surface-hover text-ui-xs text-text-muted hover:text-text-main transition-colors shrink-0 whitespace-nowrap"
          >
            聽乾淨入庫片段
          </button>
        ) : null}
      </div>

      {showRowError ? (
        <div
          role="alert"
          className="flex items-center gap-1.5 text-ui-xs text-danger bg-danger-soft border border-danger/30 rounded px-2 py-0.5 self-start"
        >
          <span>{controller.audioError}</span>
          <button
            type="button"
            onClick={controller.retryAudio}
            className="underline font-medium hover:opacity-80"
          >
            重試
          </button>
        </div>
      ) : null}
    </div>
  );
}
