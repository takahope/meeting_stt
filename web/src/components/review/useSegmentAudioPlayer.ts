import { useCallback, useEffect, useMemo, useRef, useState, type SyntheticEvent } from 'react';
import { apiRequest, getStoredApiKey, type Schemas } from '../../api/client';

export const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5] as const;
export type PlaybackRate = (typeof PLAYBACK_RATES)[number];

export const PLAYBACK_RATE_STORAGE_KEY = 'review-audio-playback-rate';
export const AUTOPLAY_NEXT_STORAGE_KEY = 'review-audio-autoplay-on-next';

const BUFFER_SECONDS = 0.25;
const END_THRESHOLD_SECONDS = 0.05;

export interface SegmentClipWindow {
  clipStart: number;
  clipEnd: number;
}

/**
 * 計算段落的有效播放時間窗格（前後各保留 0.25 秒防吃字緩衝）。
 * 僅作為播放控制與相對時間顯示用，不修改資料庫或字幕輸出時間軸。
 */
export function computeSegmentClipWindow(
  start: number,
  end: number,
  mediaDuration: number | null,
): SegmentClipWindow {
  const safeStart = Number.isFinite(start) ? start : 0;
  const safeEnd = Number.isFinite(end) ? Math.max(safeStart, end) : safeStart;
  const clipStart = Math.max(0, safeStart - BUFFER_SECONDS);
  const maxBound =
    mediaDuration != null && Number.isFinite(mediaDuration) && mediaDuration > 0
      ? mediaDuration
      : Number.POSITIVE_INFINITY;
  const clipEnd = Math.min(maxBound, Math.max(safeStart, safeEnd) + BUFFER_SECONDS);
  return { clipStart, clipEnd };
}

function readStorageString(key: string): string | null {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorageString(key: string, value: string): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // 忽略儲存區寫入錯誤
  }
}

function loadStoredPlaybackRate(): PlaybackRate {
  const raw = readStorageString(PLAYBACK_RATE_STORAGE_KEY);
  if (!raw) return 1;
  const parsed = Number(raw);
  return (PLAYBACK_RATES as readonly number[]).includes(parsed)
    ? (parsed as PlaybackRate)
    : 1;
}

function saveStoredPlaybackRate(rate: PlaybackRate): void {
  writeStorageString(PLAYBACK_RATE_STORAGE_KEY, String(rate));
}

function loadStoredAutoPlayOnNext(): boolean {
  return readStorageString(AUTOPLAY_NEXT_STORAGE_KEY) === 'true';
}

function saveStoredAutoPlayOnNext(enabled: boolean): void {
  writeStorageString(AUTOPLAY_NEXT_STORAGE_KEY, enabled ? 'true' : 'false');
}

export interface UseSegmentAudioPlayerOptions {
  jobId: string;
  hasPlayableAudio: boolean;
  segment: Schemas['JobSegmentOut'] | undefined;
  onSelectSegment?: (segId: string) => void;
}

export interface SegmentAudioPlayerController {
  audioRef: React.RefObject<HTMLAudioElement | null>;
  audioSrc: string | null;
  isLoadingToken: boolean;
  audioError: string | null;
  isPlaying: boolean;
  currentTime: number;
  mediaDuration: number | null;
  clipStart: number;
  clipEnd: number;
  clipDuration: number;
  relativeTime: number;
  isClipPlayable: boolean;
  playbackRate: PlaybackRate;
  isLooping: boolean;
  autoPlayOnNext: boolean;
  togglePlayPause: () => void;
  replaySegment: () => void;
  seekBackward: (seconds?: number) => void;
  seekRelativeProgress: (ratio: number) => void;
  setPlaybackRate: (rate: PlaybackRate) => void;
  cyclePlaybackRate: () => void;
  toggleLoop: () => void;
  toggleAutoPlayOnNext: () => void;
  selectAndPlay: (targetSegment: Schemas['JobSegmentOut']) => void;
  retryAudio: () => void;
  audioEventHandlers: {
    onLoadedMetadata: (e: SyntheticEvent<HTMLAudioElement>) => void;
    onTimeUpdate: (e: SyntheticEvent<HTMLAudioElement>) => void;
    onPlay: () => void;
    onPause: () => void;
    onEnded: () => void;
    onError: () => void;
  };
}

export function useSegmentAudioPlayer({
  jobId,
  hasPlayableAudio,
  segment,
  onSelectSegment,
}: UseSegmentAudioPlayerOptions): SegmentAudioPlayerController {
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [tokenSrc, setTokenSrc] = useState<string | null>(null);
  const [isLoadingToken, setIsLoadingToken] = useState(false);
  const [audioError, setAudioError] = useState<string | null>(null);
  const [retryCounter, setRetryCounter] = useState(0);

  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [mediaDuration, setMediaDuration] = useState<number | null>(null);
  const [playbackRate, setPlaybackRateState] = useState<PlaybackRate>(() => loadStoredPlaybackRate());
  const [isLooping, setIsLooping] = useState(false);
  const [autoPlayOnNext, setAutoPlayOnNext] = useState<boolean>(() => loadStoredAutoPlayOnNext());

  const autoRetriedTokenRef = useRef(false);
  const prevSegmentIdRef = useRef<string | null>(null);
  const pendingImmediatePlaySegIdRef = useRef<string | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const pendingPlayOnReadyRef = useRef(false);

  const clipWindow = useMemo(
    () =>
      segment && segment.start != null && segment.end != null
        ? computeSegmentClipWindow(segment.start, segment.end, mediaDuration)
        : { clipStart: 0, clipEnd: 0 },
    [segment, mediaDuration],
  );
  const clipDuration = Math.max(0, clipWindow.clipEnd - clipWindow.clipStart);
  const isClipPlayable = hasPlayableAudio && Boolean(segment) && clipDuration > 0;
  const relativeTime = Math.max(0, Math.min(clipDuration, currentTime - clipWindow.clipStart));

  // 使用 refs 保存最新狀態供事件監聽與非同步回呼讀取，避免閉包過期
  const clipWindowRef = useRef(clipWindow);
  clipWindowRef.current = clipWindow;
  const isPlayingRef = useRef(isPlaying);
  isPlayingRef.current = isPlaying;
  const isLoopingRef = useRef(isLooping);
  isLoopingRef.current = isLooping;
  const playbackRateRef = useRef(playbackRate);
  playbackRateRef.current = playbackRate;
  const autoPlayOnNextRef = useRef(autoPlayOnNext);
  autoPlayOnNextRef.current = autoPlayOnNext;
  const currentTimeRef = useRef(currentTime);
  currentTimeRef.current = currentTime;

  const hasStoredKey = Boolean(getStoredApiKey());
  const directAudioUrl =
    hasPlayableAudio && jobId && !hasStoredKey
      ? `/api/v1/jobs/${encodeURIComponent(jobId)}/audio`
      : null;
  const audioSrc = hasPlayableAudio && jobId ? (hasStoredKey ? tokenSrc : directAudioUrl) : null;

  // 切換任務時重設媒體狀態與自動換票旗標
  useEffect(() => {
    autoRetriedTokenRef.current = false;
    prevSegmentIdRef.current = null;
    pendingImmediatePlaySegIdRef.current = null;
    pendingSeekRef.current = null;
    pendingPlayOnReadyRef.current = false;
    setMediaDuration(null);
    setIsPlaying(false);
    setAudioError(null);
    setTokenSrc(null);
  }, [jobId, hasPlayableAudio]);

  // 啟用 SERVICE_API_KEY 時換發短效單任務音訊存取票券（絕不把主金鑰放進 URL）
  useEffect(() => {
    if (!hasPlayableAudio || !jobId) {
      setIsLoadingToken(false);
      setTokenSrc(null);
      return;
    }

    const apiKey = getStoredApiKey();
    if (!apiKey) {
      setIsLoadingToken(false);
      setTokenSrc(null);
      return;
    }

    let cancelled = false;
    setIsLoadingToken(true);
    setAudioError(null);

    void apiRequest<Schemas['AudioTokenResponse']>(
      `/api/v1/jobs/${encodeURIComponent(jobId)}/audio-token`,
      {
        method: 'POST',
        silentStatuses: [401, 404, 409, 500],
      },
    )
      .then((resp) => {
        if (cancelled) return;
        setTokenSrc(
          `/api/v1/jobs/${encodeURIComponent(jobId)}/audio?token=${encodeURIComponent(resp.token)}`,
        );
        setAudioError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setTokenSrc(null);
        setIsPlaying(false);
        isPlayingRef.current = false;
        setAudioError(err instanceof Error && err.message ? err.message : '無法取得音訊存取票券');
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoadingToken(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [jobId, hasPlayableAudio, retryCounter]);

  const safePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !audioSrc || !isClipPlayable) {
      if (hasPlayableAudio && isClipPlayable) {
        pendingPlayOnReadyRef.current = true;
      }
      return;
    }
    pendingPlayOnReadyRef.current = false;
    audio.playbackRate = playbackRateRef.current;
    isPlayingRef.current = true;
    setIsPlaying(true);
    try {
      const maybePromise = audio.play();
      if (maybePromise && typeof maybePromise.catch === 'function') {
        maybePromise.catch((err: unknown) => {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          isPlayingRef.current = false;
          setIsPlaying(false);
        });
      }
    } catch {
      isPlayingRef.current = false;
      setIsPlaying(false);
    }
  }, [audioSrc, hasPlayableAudio, isClipPlayable]);

  const pausePlayback = useCallback(() => {
    pendingPlayOnReadyRef.current = false;
    if (isPlayingRef.current) {
      audioRef.current?.pause();
    }
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

  const seekTo = useCallback((targetTime: number) => {
    const clamped = Math.max(0, targetTime);
    const audio = audioRef.current;
    if (audio) {
      audio.currentTime = clamped;
      if (audio.readyState === 0) {
        pendingSeekRef.current = clamped;
      }
    }
    currentTimeRef.current = clamped;
    setCurrentTime(clamped);
  }, []);

  // audioSrc 就緒後同步倍速並補上等待中的開播要求
  useEffect(() => {
    if (!audioSrc) return;
    if (audioRef.current) {
      audioRef.current.playbackRate = playbackRateRef.current;
    }
    if (pendingPlayOnReadyRef.current && isClipPlayable) {
      safePlay();
    }
  }, [audioSrc, isClipPlayable, safePlay]);

  // 切換段落時的音訊對齊與自動開播／暫停控制（直接複用 clipWindow）
  const { clipStart: currentClipStart } = clipWindow;
  useEffect(() => {
    if (!segment || !hasPlayableAudio) {
      prevSegmentIdRef.current = null;
      return;
    }

    const segId = String(segment.segment_id);
    const prevId = prevSegmentIdRef.current;
    prevSegmentIdRef.current = segId;

    if (pendingImmediatePlaySegIdRef.current === segId) {
      pendingImmediatePlaySegIdRef.current = null;
      seekTo(currentClipStart);
      safePlay();
      return;
    }

    if (prevId === null) {
      seekTo(currentClipStart);
      return;
    }

    if (prevId !== segId) {
      seekTo(currentClipStart);
      if (autoPlayOnNextRef.current) {
        safePlay();
      } else {
        pausePlayback();
      }
    }
  }, [currentClipStart, hasPlayableAudio, pausePlayback, safePlay, seekTo, segment]);

  // 元件卸載時確保暫停播放（React 19 卸載會先清空 ref，故保留最近掛載的 DOM 參照）
  const lastAudioElRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => {
    if (audioRef.current) {
      lastAudioElRef.current = audioRef.current;
    }
  });

  useEffect(() => {
    return () => {
      if (isPlayingRef.current) {
        lastAudioElRef.current?.pause();
      }
      lastAudioElRef.current = null;
    };
  }, []);

  const togglePlayPause = useCallback(() => {
    if (!isClipPlayable) return;
    if (isPlayingRef.current) {
      pausePlayback();
      return;
    }
    const { clipStart, clipEnd } = clipWindowRef.current;
    const nowTime = audioRef.current?.currentTime ?? currentTimeRef.current;
    if (nowTime >= clipEnd - END_THRESHOLD_SECONDS || nowTime < clipStart || nowTime > clipEnd) {
      seekTo(clipStart);
    }
    safePlay();
  }, [isClipPlayable, pausePlayback, safePlay, seekTo]);

  const replaySegment = useCallback(() => {
    if (!isClipPlayable) return;
    const { clipStart } = clipWindowRef.current;
    seekTo(clipStart);
    safePlay();
  }, [isClipPlayable, safePlay, seekTo]);

  const seekBackward = useCallback(
    (seconds = 2) => {
      if (!isClipPlayable) return;
      const { clipStart, clipEnd } = clipWindowRef.current;
      const nowTime = audioRef.current?.currentTime ?? currentTimeRef.current;
      const clampedNow = Math.min(clipEnd, Math.max(clipStart, nowTime));
      seekTo(Math.max(clipStart, clampedNow - seconds));
    },
    [isClipPlayable, seekTo],
  );

  const seekRelativeProgress = useCallback(
    (ratio: number) => {
      if (!isClipPlayable) return;
      const { clipStart, clipEnd } = clipWindowRef.current;
      const duration = Math.max(0, clipEnd - clipStart);
      const clampedRatio = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
      seekTo(clipStart + clampedRatio * duration);
    },
    [isClipPlayable, seekTo],
  );

  const setPlaybackRate = useCallback((rate: PlaybackRate) => {
    setPlaybackRateState(rate);
    playbackRateRef.current = rate;
    saveStoredPlaybackRate(rate);
    if (audioRef.current) {
      audioRef.current.playbackRate = rate;
    }
  }, []);

  const cyclePlaybackRate = useCallback(() => {
    const idx = PLAYBACK_RATES.indexOf(playbackRateRef.current);
    const nextRate = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length];
    setPlaybackRate(nextRate);
  }, [setPlaybackRate]);

  const toggleLoop = useCallback(() => {
    setIsLooping((prev) => {
      const next = !prev;
      isLoopingRef.current = next;
      return next;
    });
  }, []);

  const toggleAutoPlayOnNext = useCallback(() => {
    setAutoPlayOnNext((prev) => {
      const next = !prev;
      autoPlayOnNextRef.current = next;
      saveStoredAutoPlayOnNext(next);
      return next;
    });
  }, []);

  const selectAndPlay = useCallback(
    (targetSegment: Schemas['JobSegmentOut']) => {
      if (!hasPlayableAudio) return;
      const targetId = String(targetSegment.segment_id);
      if (segment && targetId === String(segment.segment_id)) {
        togglePlayPause();
        return;
      }
      pendingImmediatePlaySegIdRef.current = targetId;
      onSelectSegment?.(targetId);
    },
    [hasPlayableAudio, onSelectSegment, segment, togglePlayPause],
  );

  const retryAudio = useCallback(() => {
    autoRetriedTokenRef.current = false;
    setAudioError(null);
    if (getStoredApiKey()) {
      setRetryCounter((c) => c + 1);
    } else if (audioRef.current) {
      audioRef.current.load();
    }
  }, []);

  const onLoadedMetadata = useCallback((e: SyntheticEvent<HTMLAudioElement>) => {
    const audio = e.currentTarget;
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      setMediaDuration(audio.duration);
    }
    audio.playbackRate = playbackRateRef.current;
    if (pendingSeekRef.current !== null) {
      audio.currentTime = pendingSeekRef.current;
      currentTimeRef.current = pendingSeekRef.current;
      setCurrentTime(pendingSeekRef.current);
      pendingSeekRef.current = null;
    }
  }, []);

  const onTimeUpdate = useCallback(
    (e: SyntheticEvent<HTMLAudioElement>) => {
      const audio = e.currentTarget;
      const nowTime = audio.currentTime;
      currentTimeRef.current = nowTime;
      setCurrentTime(nowTime);

      const { clipStart, clipEnd } = clipWindowRef.current;
      if (isPlayingRef.current && clipEnd > clipStart && nowTime >= clipEnd) {
        if (isLoopingRef.current) {
          audio.currentTime = clipStart;
          currentTimeRef.current = clipStart;
          setCurrentTime(clipStart);
          if (audio.paused) {
            safePlay();
          }
        } else {
          audio.pause();
          audio.currentTime = clipEnd;
          currentTimeRef.current = clipEnd;
          setCurrentTime(clipEnd);
          isPlayingRef.current = false;
          setIsPlaying(false);
        }
      }
    },
    [safePlay],
  );

  const onPlay = useCallback(() => {
    isPlayingRef.current = true;
    setIsPlaying(true);
  }, []);

  const onPause = useCallback(() => {
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

  const onEnded = useCallback(() => {
    const { clipStart } = clipWindowRef.current;
    if (isLoopingRef.current && audioRef.current) {
      audioRef.current.currentTime = clipStart;
      currentTimeRef.current = clipStart;
      setCurrentTime(clipStart);
      safePlay();
      return;
    }
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, [safePlay]);

  const onError = useCallback(() => {
    if (getStoredApiKey() && !autoRetriedTokenRef.current) {
      autoRetriedTokenRef.current = true;
      setRetryCounter((c) => c + 1);
      return;
    }
    isPlayingRef.current = false;
    setIsPlaying(false);
    setAudioError('音訊載入失敗，請確認錄音檔案或點擊重試');
  }, []);

  const audioEventHandlers = useMemo(
    () => ({
      onLoadedMetadata,
      onTimeUpdate,
      onPlay,
      onPause,
      onEnded,
      onError,
    }),
    [onLoadedMetadata, onTimeUpdate, onPlay, onPause, onEnded, onError],
  );

  return useMemo(
    () => ({
      audioRef,
      audioSrc,
      isLoadingToken,
      audioError,
      isPlaying,
      currentTime,
      mediaDuration,
      clipStart: clipWindow.clipStart,
      clipEnd: clipWindow.clipEnd,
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
      setPlaybackRate,
      cyclePlaybackRate,
      toggleLoop,
      toggleAutoPlayOnNext,
      selectAndPlay,
      retryAudio,
      audioEventHandlers,
    }),
    [
      audioError,
      audioEventHandlers,
      audioSrc,
      autoPlayOnNext,
      clipDuration,
      clipWindow.clipEnd,
      clipWindow.clipStart,
      currentTime,
      cyclePlaybackRate,
      isClipPlayable,
      isLoadingToken,
      isLooping,
      isPlaying,
      mediaDuration,
      playbackRate,
      relativeTime,
      replaySegment,
      retryAudio,
      seekBackward,
      seekRelativeProgress,
      selectAndPlay,
      setPlaybackRate,
      toggleAutoPlayOnNext,
      toggleLoop,
      togglePlayPause,
    ],
  );
}
