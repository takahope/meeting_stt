import { useEffect, useState } from 'react';
import { buildAuthHeaders, getStoredApiKey } from '../../api/client';

interface AuthorizedAudioProps {
  src: string;
  ariaLabel: string;
  className?: string;
}

/**
 * 若未設定 SERVICE_API_KEY，直接使用原生 <audio src>；
 * 若已有金鑰則改以夾帶 Bearer 的 fetch 取得 Blob URL 播放，避免瀏覽器原生音訊請求 401。
 */
export function AuthorizedAudio({ src, ariaLabel, className = 'h-8 max-w-full' }: AuthorizedAudioProps) {
  const apiKey = getStoredApiKey();
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!apiKey) {
      setBlobUrl(null);
      setErrorMsg(null);
      return;
    }

    let cancelled = false;
    let createdUrl: string | null = null;

    setBlobUrl(null);
    setErrorMsg(null);

    void fetch(src, {
      headers: buildAuthHeaders(),
    })
      .then(async (resp) => {
        if (!resp.ok) {
          throw new Error(`音訊載入失敗（HTTP ${resp.status}）`);
        }
        return resp.blob();
      })
      .then((blob) => {
        if (cancelled) return;
        if (typeof URL.createObjectURL === 'function') {
          createdUrl = URL.createObjectURL(blob);
          setBlobUrl(createdUrl);
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setErrorMsg(err instanceof Error ? err.message : '音訊載入失敗');
      });

    return () => {
      cancelled = true;
      if (createdUrl && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [src, apiKey]);

  if (!apiKey) {
    return (
      <audio
        controls
        preload="none"
        src={src}
        aria-label={ariaLabel}
        className={className}
      />
    );
  }

  if (errorMsg) {
    return <span className="text-ui-xs text-danger">{errorMsg}</span>;
  }

  if (!blobUrl) {
    return <span className="text-ui-xs text-text-muted">載入音訊試聽中…</span>;
  }

  return (
    <audio
      controls
      preload="metadata"
      src={blobUrl}
      aria-label={ariaLabel}
      className={className}
    />
  );
}
