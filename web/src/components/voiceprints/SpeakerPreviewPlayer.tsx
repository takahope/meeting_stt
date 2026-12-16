import { useEffect, useRef, useState } from 'react';
import { Pause, Play, SkipForward } from 'lucide-react';
import type { Schemas } from '../../api/client';
import { AudioSeekSlider } from '../audio/AudioSeekSlider';
import { formatTimeRange } from '../review/reviewUtils';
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
  selectedIndex?: number;
  onSelectedIndexChange?: (index: number) => void;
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
  selectedIndex,
  onSelectedIndexChange,
}: SpeakerPreviewPlayerProps) {
  const [internalSegIndex, setInternalSegIndex] = useState(0);
  const [useCleanClip, setUseCleanClip] = useState(false);
  const isControlledIndex = selectedIndex !== undefined;
  const segIndex = isControlledIndex ? selectedIndex : internalSegIndex;
  const updateSegIndex = (nextIndex: number) => {
    if (!isControlledIndex) {
      setInternalSegIndex(nextIndex);
    }
    onSelectedIndexChange?.(nextIndex);
  };

  const prevSpeakerLabelRef = useRef(speakerLabel);
  const prevJobIdRef = useRef(jobId);
  const controllerRef = useRef(controller);
  controllerRef.current = controller;

  useEffect(() => {
    const prevLabel = prevSpeakerLabelRef.current;
    const prevJobId = prevJobIdRef.current;
    prevSpeakerLabelRef.current = speakerLabel;
    prevJobIdRef.current = jobId;

    if (prevJobId === jobId && prevLabel !== speakerLabel) {
      const ctrl = controllerRef.current;
      if (
        ctrl.activeSpeakerLabel === prevLabel ||
        ctrl.activeCleanSpeakerLabel === prevLabel
      ) {
        ctrl.pause();
      }
    }
    setInternalSegIndex(0);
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
          onPlay={(audioEl) => controller.registerCleanAudioPlay(speakerLabel, audioEl)}
        />
        {hasRepresentative ? (
          <button
            type="button"
            onClick={() => {
              controller.pause();
              setUseCleanClip(false);
            }}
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
    const emptyMessage =
      !hasPlayableAudio && !hasPreviewClip && previewSegments.length === 0
        ? '此任務無可播放原始錄音且無可用預覽片段'
        : '無可用預覽片段';
    return <span className="text-ui-xs text-text-muted">{emptyMessage}</span>;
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

  const controlsDisabled =
    clipDuration <= 0 || controller.isLoadingToken || Boolean(controller.audioError);
  const summaryText = curSeg.text.trim()
    ? curSeg.text.trim()
    : formatTimeRange(curSeg.start, curSeg.end);
  const showRowError =
    Boolean(controller.audioError) &&
    (controller.activeSpeakerLabel === null || controller.activeSpeakerLabel === speakerLabel);

  const handleCycleNext = () => {
    const nextIndex = (safeIndex + 1) % previewSegments.length;
    updateSegIndex(nextIndex);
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
        <AudioSeekSlider
          relativeTime={relativeTime}
          clipDuration={clipDuration}
          disabled={controlsDisabled}
          ariaLabel={`${speakerLabel} 代表段落播放進度`}
          onSeekRatio={(ratio) => controller.seekRelative(speakerLabel, curSeg, ratio)}
          className="flex items-center gap-2 min-w-[130px] w-[160px] shrink-0"
        />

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
