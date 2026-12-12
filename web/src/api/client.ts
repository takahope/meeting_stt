import type { components, paths } from './schema';

export type { components, paths };
export type Schemas = components['schemas'];

export const API_KEY_STORAGE_KEY = 'meeting_service_api_key';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function getStoredApiKey(): string {
  if (typeof window === 'undefined') return '';
  try {
    return window.localStorage.getItem(API_KEY_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setStoredApiKey(key: string): void {
  if (typeof window === 'undefined') return;
  try {
    const trimmed = key.trim();
    if (trimmed) {
      window.localStorage.setItem(API_KEY_STORAGE_KEY, trimmed);
    } else {
      window.localStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  } catch {
    // 忽略儲存區存取錯誤
  }
}

type ErrorHandler = (err: ApiError) => void;
type UnauthorizedHandler = () => void;

let onUnauthorizedHandler: UnauthorizedHandler | null = null;
let onGlobalErrorHandler: ErrorHandler | null = null;

export function registerApiHandlers(handlers: {
  onUnauthorized?: UnauthorizedHandler | null;
  onError?: ErrorHandler | null;
}): void {
  if (handlers.onUnauthorized !== undefined) {
    onUnauthorizedHandler = handlers.onUnauthorized;
  }
  if (handlers.onError !== undefined) {
    onGlobalErrorHandler = handlers.onError;
  }
}

export interface ApiRequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  /** 指定不自動彈出 toast 的 HTTP 狀態碼（由頁面自行在欄位旁呈現） */
  silentStatuses?: number[];
  /** 傳給內部解析為文字（例如下載或預覽純文字） */
  responseType?: 'json' | 'text';
}

function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== '') {
      params.set(k, String(v));
    }
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

async function extractErrorDetail(resp: Response): Promise<string> {
  const fallback = `請求失敗（HTTP ${resp.status}）`;
  try {
    const contentType = resp.headers.get('content-type') ?? '';
    if (contentType.includes('application/json')) {
      const data = (await resp.json()) as { detail?: unknown; message?: unknown };
      if (typeof data?.detail === 'string' && data.detail.trim()) {
        return data.detail;
      }
      if (Array.isArray(data?.detail) && data.detail.length > 0) {
        return data.detail
          .map((item) => (typeof item === 'object' && item && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item)))
          .join('；');
      }
      if (typeof data?.message === 'string' && data.message.trim()) {
        return data.message;
      }
    } else {
      const text = await resp.text();
      if (text.trim()) return text.trim();
    }
  } catch {
    // 忽略解析失敗並使用預設訊息
  }
  return fallback;
}

export async function apiRequest<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const { body, query, silentStatuses = [], responseType = 'json', headers: customHeaders, ...rest } = options;

  const headers = new Headers(customHeaders);
  const apiKey = getStoredApiKey();
  if (apiKey && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${apiKey}`);
  }

  let finalBody: BodyInit | undefined;
  if (body instanceof FormData || body instanceof Blob || typeof body === 'string') {
    finalBody = body;
  } else if (body !== undefined) {
    if (!headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    finalBody = JSON.stringify(body);
  }

  const resp = await fetch(buildUrl(path, query), {
    ...rest,
    headers,
    body: finalBody,
  });

  if (!resp.ok) {
    const detail = await extractErrorDetail(resp);
    const err = new ApiError(resp.status, detail);
    if (resp.status === 401) {
      onUnauthorizedHandler?.();
    } else if (!silentStatuses.includes(resp.status)) {
      onGlobalErrorHandler?.(err);
    }
    throw err;
  }

  if (responseType === 'text') {
    return (await resp.text()) as T;
  }

  if (resp.status === 204) {
    return undefined as T;
  }

  return (await resp.json()) as T;
}

export function buildAuthHeaders(): Record<string, string> {
  const apiKey = getStoredApiKey();
  return apiKey ? { Authorization: `Bearer ${apiKey}` } : {};
}
