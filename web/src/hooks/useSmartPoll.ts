import { useEffect, useState } from 'react';

export const POLL_VISIBLE_MS = 2000;
export const POLL_HIDDEN_MS = 10000;

/**
 * 依據任務是否仍在進行中與瀏覽器分頁可見度決定輪詢間隔（毫秒）。
 * - 非進行中（終止狀態）→ false（停止輪詢）
 * - 分頁可見 → 2000 ms
 * - 分頁不可見（document.hidden）→ 10000 ms
 */
export function useSmartPollInterval(active: boolean): number | false {
  const [hidden, setHidden] = useState<boolean>(() =>
    typeof document !== 'undefined' ? document.hidden : false,
  );

  useEffect(() => {
    if (!active || typeof document === 'undefined') {
      return;
    }
    setHidden(document.hidden);
    const onVisibilityChange = () => {
      setHidden(document.hidden);
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [active]);

  if (!active) return false;
  return hidden ? POLL_HIDDEN_MS : POLL_VISIBLE_MS;
}
