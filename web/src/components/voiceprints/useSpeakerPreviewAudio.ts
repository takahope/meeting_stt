import { useCallback, useEffect, useMemo, useRef, useState, type SyntheticEvent } from 'react';
import { buildAuthHeaders, getStoredApiKey, type Schemas } from '../../api/client';
import {
  buildDirectJobAudioUrl,
  computeClipWindow,
  resolveJobAudioStreamUrl,
  type ClipWindow,
} from '../audio/audioUtils';

const PREVIEW_BUFFER_SECONDS = 0.15;
const END_THRESHOLD_SECONDS = 0.05;

export type PreviewClipWindow = ClipWindow;

/**
 * 計算代表性段落試聽窗格（前後各保留 0.15 秒緩衝，並受 0 與媒體總長邊界夾限）。
 */
export function computePreviewClipWindow(
  start: number,
  end: number,
  mediaDuration: number | null,
): PreviewClipWindow {
  return computeClipWindow(start, end, mediaDuration, PREVIEW_BUFFER_SECONDS);
}

export interface UseSpeakerPreviewAudioOptions {
  jobId: string;
  hasPlayableAudio: boolean;
}

export interface SpeakerPreviewAudioController {
  audioRef: React.RefObject<HTMLAudioElement | null>;
  audioSrc: string | null;
  activeSpeakerLabel: string | null;
  activeCleanSpeakerLabel: string | null;
  activeSegmentId: number | null;
  isPlaying: boolean;
  currentTime: number;
  mediaDuration: number | null;
  isLoadingToken: boolean;
  audioError: string | null;
  toggleSegmentPlay: (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut']) => void;
  playSegment: (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut']) => void;
  toggleCleanClipPlay: (speakerLabel: string, cleanAudioUrl: string) => void;
  registerCleanAudioPlay: (speakerLabel: string, audioEl: HTMLAudioElement | null) => void;
  pause: () => void;
  seekRelative: (
    speakerLabel: string,
    seg: Schemas['SpeakerPreviewSegmentOut'],
    ratio: number,
  ) => void;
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

/**
 * 面板級單一受控 <audio> 控制器，供任務詳情頁「說話者與聲紋確認」及聲紋庫「從歷史任務匯入」共用。
 * 同一面板／區塊僅維持單一播放實例，跨說話者切換時自動中斷前一位並對齊段落緩衝起點。
 */
export function useSpeakerPreviewAudio({
  jobId,
  hasPlayableAudio,
}: UseSpeakerPreviewAudioOptions): SpeakerPreviewAudioController {
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const [tokenSrc, setTokenSrc] = useState<string | null>(null);
  const [isLoadingToken, setIsLoadingToken] = useState(false);
  const [audioError, setAudioError] = useState<string | null>(null);
  const [retryCounter, setRetryCounter] = useState(0);

  const [activeSpeakerLabel, setActiveSpeakerLabel] = useState<string | null>(null);
  const [activeCleanSpeakerLabel, setActiveCleanSpeakerLabel] = useState<string | null>(null);
  const [activeSegmentId, setActiveSegmentId] = useState<number | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [mediaDuration, setMediaDuration] = useState<number | null>(null);

  const activeSpeakerLabelRef = useRef<string | null>(null);
  const activeCleanAudioRef = useRef<HTMLAudioElement | null>(null);
  const internalCleanAudioRef = useRef<HTMLAudioElement | null>(null);
  const activeCleanSpeakerLabelRef = useRef<string | null>(null);
  const loadingCleanSpeakerRef = useRef<string | null>(null);
  const cleanRequestSeqRef = useRef(0);
  const cleanBlobCacheRef = useRef<{ url: string; blobUrl: string } | null>(null);
  const activeSegmentIdRef = useRef<number | null>(null);
  const activeSegmentRef = useRef<Schemas['SpeakerPreviewSegmentOut'] | null>(null);
  const isPlayingRef = useRef(false);
  const currentTimeRef = useRef(0);
  const mediaDurationRef = useRef<number | null>(null);

  const autoRetriedTokenRef = useRef(false);
  const pendingSeekRef = useRef<number | null>(null);
  const pendingPlayOnReadyRef = useRef(false);

  const hasStoredKey = Boolean(getStoredApiKey());
  const directAudioUrl =
    hasPlayableAudio && jobId && !hasStoredKey ? buildDirectJobAudioUrl(jobId) : null;
  const audioSrc = hasPlayableAudio && jobId ? (hasStoredKey ? tokenSrc : directAudioUrl) : null;

  // 切換任務或可播放狀態時立即停播並重設控制器狀態
  useEffect(() => {
    if (isPlayingRef.current) {
      audioRef.current?.pause();
    }
    cleanRequestSeqRef.current += 1;
    loadingCleanSpeakerRef.current = null;

    const prevClean = activeCleanAudioRef.current;
    activeCleanAudioRef.current = null;
    internalCleanAudioRef.current = null;
    activeCleanSpeakerLabelRef.current = null;
    if (prevClean) {
      prevClean.pause();
    }
    if (cleanBlobCacheRef.current && typeof URL.revokeObjectURL === 'function') {
      URL.revokeObjectURL(cleanBlobCacheRef.current.blobUrl);
      cleanBlobCacheRef.current = null;
    }

    autoRetriedTokenRef.current = false;
    pendingSeekRef.current = null;
    pendingPlayOnReadyRef.current = false;
    activeSpeakerLabelRef.current = null;
    activeSegmentIdRef.current = null;
    activeSegmentRef.current = null;
    isPlayingRef.current = false;
    currentTimeRef.current = 0;
    mediaDurationRef.current = null;

    setActiveSpeakerLabel(null);
    setActiveCleanSpeakerLabel(null);
    setActiveSegmentId(null);
    setIsPlaying(false);
    setCurrentTime(0);
    setMediaDuration(null);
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

    void resolveJobAudioStreamUrl(jobId)
      .then((url) => {
        if (cancelled) return;
        setTokenSrc(url);
        setAudioError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setTokenSrc(null);
        isPlayingRef.current = false;
        setIsPlaying(false);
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

  const seekTo = useCallback((targetTime: number) => {
    const clamped = Math.max(0, targetTime);
    const audio = audioRef.current;
    if (audio) {
      audio.currentTime = clamped;
      if (audio.readyState === 0) {
        pendingSeekRef.current = clamped;
      } else {
        pendingSeekRef.current = null;
      }
    }
    currentTimeRef.current = clamped;
    setCurrentTime(clamped);
  }, []);

  const safePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !audioSrc) {
      if (hasPlayableAudio && jobId && activeSegmentRef.current) {
        pendingPlayOnReadyRef.current = true;
      }
      return;
    }
    pendingPlayOnReadyRef.current = false;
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
  }, [audioSrc, hasPlayableAudio, jobId]);

  const pauseRepresentative = useCallback(() => {
    pendingPlayOnReadyRef.current = false;
    if (isPlayingRef.current) {
      audioRef.current?.pause();
    }
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

  const pauseCleanAudio = useCallback(() => {
    cleanRequestSeqRef.current += 1;
    loadingCleanSpeakerRef.current = null;

    const prev = activeCleanAudioRef.current;
    activeCleanAudioRef.current = null;
    internalCleanAudioRef.current = null;
    activeCleanSpeakerLabelRef.current = null;
    setActiveCleanSpeakerLabel(null);
    if (prev) {
      prev.pause();
    }
  }, []);

  const pause = useCallback(() => {
    pauseRepresentative();
    pauseCleanAudio();
  }, [pauseCleanAudio, pauseRepresentative]);

  const playInternalCleanUrl = useCallback(
    (speakerLabel: string, srcUrl: string) => {
      pauseRepresentative();
      pauseCleanAudio();

      const audio = new Audio();
      audio.preload = 'auto';
      audio.src = srcUrl;

      const clearIfCurrent = () => {
        if (activeCleanAudioRef.current === audio) {
          activeCleanAudioRef.current = null;
          activeCleanSpeakerLabelRef.current = null;
          setActiveCleanSpeakerLabel(null);
        }
        if (internalCleanAudioRef.current === audio) {
          internalCleanAudioRef.current = null;
        }
      };

      audio.addEventListener('ended', clearIfCurrent);
      audio.addEventListener('pause', clearIfCurrent);
      audio.addEventListener('error', clearIfCurrent);

      internalCleanAudioRef.current = audio;
      activeCleanAudioRef.current = audio;
      activeCleanSpeakerLabelRef.current = speakerLabel;
      setActiveCleanSpeakerLabel(speakerLabel);

      try {
        const maybePromise = audio.play();
        if (maybePromise && typeof maybePromise.catch === 'function') {
          maybePromise.catch((err: unknown) => {
            if (err instanceof DOMException && err.name === 'AbortError') return;
            clearIfCurrent();
          });
        }
      } catch {
        clearIfCurrent();
      }
    },
    [pauseCleanAudio, pauseRepresentative],
  );

  const toggleCleanClipPlay = useCallback(
    (speakerLabel: string, cleanAudioUrl: string) => {
      if (!cleanAudioUrl || !jobId) return;

      if (
        activeCleanSpeakerLabelRef.current === speakerLabel ||
        loadingCleanSpeakerRef.current === speakerLabel
      ) {
        pauseCleanAudio();
        return;
      }

      const apiKey = getStoredApiKey();
      if (!apiKey) {
        playInternalCleanUrl(speakerLabel, cleanAudioUrl);
        return;
      }

      if (cleanBlobCacheRef.current?.url === cleanAudioUrl) {
        playInternalCleanUrl(speakerLabel, cleanBlobCacheRef.current.blobUrl);
        return;
      }

      pauseRepresentative();
      pauseCleanAudio();

      loadingCleanSpeakerRef.current = speakerLabel;
      const reqSeq = ++cleanRequestSeqRef.current;

      void fetch(cleanAudioUrl, {
        headers: buildAuthHeaders(),
      })
        .then(async (resp) => {
          if (!resp.ok) {
            throw new Error(`乾淨音訊載入失敗（HTTP ${resp.status}）`);
          }
          return resp.blob();
        })
        .then((blob) => {
          if (cleanRequestSeqRef.current !== reqSeq) {
            return;
          }
          if (cleanBlobCacheRef.current && typeof URL.revokeObjectURL === 'function') {
            URL.revokeObjectURL(cleanBlobCacheRef.current.blobUrl);
            cleanBlobCacheRef.current = null;
          }
          let playableUrl = cleanAudioUrl;
          if (typeof URL.createObjectURL === 'function') {
            playableUrl = URL.createObjectURL(blob);
            cleanBlobCacheRef.current = { url: cleanAudioUrl, blobUrl: playableUrl };
          }
          loadingCleanSpeakerRef.current = null;
          playInternalCleanUrl(speakerLabel, playableUrl);
        })
        .catch(() => {
          if (cleanRequestSeqRef.current !== reqSeq) return;
          loadingCleanSpeakerRef.current = null;
          activeCleanAudioRef.current = null;
          activeCleanSpeakerLabelRef.current = null;
          setActiveCleanSpeakerLabel(null);
        });
    },
    [jobId, pauseCleanAudio, pauseRepresentative, playInternalCleanUrl],
  );

  const registerCleanAudioPlay = useCallback(
    (speakerLabel: string, audioEl: HTMLAudioElement | null) => {
      pauseRepresentative();
      cleanRequestSeqRef.current += 1;
      loadingCleanSpeakerRef.current = null;

      const prev = activeCleanAudioRef.current;
      activeCleanAudioRef.current = audioEl;
      internalCleanAudioRef.current = null;
      activeCleanSpeakerLabelRef.current = audioEl ? speakerLabel : null;
      setActiveCleanSpeakerLabel(audioEl ? speakerLabel : null);
      if (prev && prev !== audioEl) {
        prev.pause();
      }
    },
    [pauseRepresentative],
  );

  // audioSrc 就緒後補上待播放的開播要求
  useEffect(() => {
    if (!audioSrc) return;
    if (pendingSeekRef.current !== null && audioRef.current) {
      audioRef.current.currentTime = pendingSeekRef.current;
    }
    if (pendingPlayOnReadyRef.current && activeSegmentRef.current) {
      safePlay();
    }
  }, [audioSrc, safePlay]);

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
      cleanRequestSeqRef.current += 1;
      loadingCleanSpeakerRef.current = null;

      const prevClean = activeCleanAudioRef.current;
      activeCleanAudioRef.current = null;
      internalCleanAudioRef.current = null;
      activeCleanSpeakerLabelRef.current = null;
      if (prevClean) {
        prevClean.pause();
      }
      if (cleanBlobCacheRef.current && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(cleanBlobCacheRef.current.blobUrl);
        cleanBlobCacheRef.current = null;
      }
    };
  }, []);

  const activateAndPlay = useCallback(
    (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut']) => {
      pauseCleanAudio();
      const { clipStart } = computePreviewClipWindow(
        seg.start,
        seg.end,
        mediaDurationRef.current,
      );
      activeSpeakerLabelRef.current = speakerLabel;
      activeSegmentIdRef.current = seg.segment_id;
      activeSegmentRef.current = seg;
      setActiveSpeakerLabel(speakerLabel);
      setActiveSegmentId(seg.segment_id);
      seekTo(clipStart);
      safePlay();
    },
    [pauseCleanAudio, safePlay, seekTo],
  );

  const toggleSegmentPlay = useCallback(
    (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut']) => {
      if (!hasPlayableAudio || !jobId) return;

      const isSame =
        activeSpeakerLabelRef.current === speakerLabel &&
        activeSegmentIdRef.current === seg.segment_id;

      if (isSame) {
        if (isPlayingRef.current) {
          pauseRepresentative();
          return;
        }
        pauseCleanAudio();
        const { clipStart, clipEnd } = computePreviewClipWindow(
          seg.start,
          seg.end,
          mediaDurationRef.current,
        );
        const nowTime = audioRef.current?.currentTime ?? currentTimeRef.current;
        if (nowTime >= clipEnd - END_THRESHOLD_SECONDS || nowTime < clipStart || nowTime > clipEnd) {
          seekTo(clipStart);
        }
        activeSegmentRef.current = seg;
        safePlay();
        return;
      }

      activateAndPlay(speakerLabel, seg);
    },
    [activateAndPlay, hasPlayableAudio, jobId, pauseCleanAudio, pauseRepresentative, safePlay, seekTo],
  );

  const playSegment = useCallback(
    (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut']) => {
      if (!hasPlayableAudio || !jobId) return;
      activateAndPlay(speakerLabel, seg);
    },
    [activateAndPlay, hasPlayableAudio, jobId],
  );

  const seekRelative = useCallback(
    (speakerLabel: string, seg: Schemas['SpeakerPreviewSegmentOut'], ratio: number) => {
      if (!hasPlayableAudio || !jobId) return;
      const { clipStart, clipEnd } = computePreviewClipWindow(
        seg.start,
        seg.end,
        mediaDurationRef.current,
      );
      const duration = Math.max(0, clipEnd - clipStart);
      const clampedRatio = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
      const isSame =
        activeSpeakerLabelRef.current === speakerLabel &&
        activeSegmentIdRef.current === seg.segment_id;
      if (!isSame) {
        if (isPlayingRef.current) {
          pause();
        }
        activeSpeakerLabelRef.current = speakerLabel;
        activeSegmentIdRef.current = seg.segment_id;
        activeSegmentRef.current = seg;
        setActiveSpeakerLabel(speakerLabel);
        setActiveSegmentId(seg.segment_id);
      }
      seekTo(clipStart + clampedRatio * duration);
    },
    [hasPlayableAudio, jobId, pause, seekTo],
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
      mediaDurationRef.current = audio.duration;
      setMediaDuration(audio.duration);
    }
    if (pendingSeekRef.current !== null) {
      audio.currentTime = pendingSeekRef.current;
      currentTimeRef.current = pendingSeekRef.current;
      setCurrentTime(pendingSeekRef.current);
      pendingSeekRef.current = null;
    }
  }, []);

  const onTimeUpdate = useCallback((e: SyntheticEvent<HTMLAudioElement>) => {
    const audio = e.currentTarget;
    const nowTime = audio.currentTime;
    currentTimeRef.current = nowTime;
    setCurrentTime(nowTime);

    const activeSeg = activeSegmentRef.current;
    if (isPlayingRef.current && activeSeg) {
      const { clipStart, clipEnd } = computePreviewClipWindow(
        activeSeg.start,
        activeSeg.end,
        mediaDurationRef.current,
      );
      if (clipEnd > clipStart && nowTime >= clipEnd) {
        audio.pause();
        audio.currentTime = clipEnd;
        currentTimeRef.current = clipEnd;
        setCurrentTime(clipEnd);
        isPlayingRef.current = false;
        setIsPlaying(false);
      }
    }
  }, []);

  const onPlay = useCallback(() => {
    pauseCleanAudio();
    isPlayingRef.current = true;
    setIsPlaying(true);
  }, [pauseCleanAudio]);

  const onPause = useCallback(() => {
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

  const onEnded = useCallback(() => {
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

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
      activeSpeakerLabel,
      activeCleanSpeakerLabel,
      activeSegmentId,
      isPlaying,
      currentTime,
      mediaDuration,
      isLoadingToken,
      audioError,
      toggleSegmentPlay,
      playSegment,
      toggleCleanClipPlay,
      registerCleanAudioPlay,
      pause,
      seekRelative,
      retryAudio,
      audioEventHandlers,
    }),
    [
      activeCleanSpeakerLabel,
      activeSegmentId,
      activeSpeakerLabel,
      audioError,
      audioEventHandlers,
      audioSrc,
      currentTime,
      isLoadingToken,
      isPlaying,
      mediaDuration,
      pause,
      playSegment,
      registerCleanAudioPlay,
      retryAudio,
      seekRelative,
      toggleCleanClipPlay,
      toggleSegmentPlay,
    ],
  );
}
