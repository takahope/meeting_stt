"""OpenAI Chat Completions 相容 Provider（stdlib http.client，支援可中止傳輸與雲端重試）。"""
from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import urllib.parse
from typing import Callable, Literal, Mapping

from pipeline.cancellation import CancelledError, CancelToken
from pipeline.llm.base import ProviderError
from pipeline.llm.retry import (
    SUMMARY_RETRY_POLICY,
    AttemptProgress,
    RetryPolicy,
    call_with_retry,
    parse_retry_after,
)

# localhost／127.0.0.1／::1 判定為 local
_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})

_RETRYABLE_HTTP_STATUSES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
_CIRCUIT_BREAK_HTTP_STATUSES: frozenset[int] = frozenset({401, 403, 404})

TransportFn = Callable[
    ...,
    tuple[int, Mapping[str, str], bytes],
]


def _is_local_host(url: str) -> bool:
    """判斷 URL 的 host 是否為本機位址。"""
    hostname = urllib.parse.urlparse(url).hostname or ""
    return hostname in _LOCAL_HOSTS


def _redact_secret(text: str, api_key: str | None) -> str:
    """確保錯誤訊息與日誌中絕不包含 API 金鑰。"""
    if not api_key:
        return text
    return text.replace(api_key, "***")


def _extract_error_detail(raw_body: bytes, api_key: str | None) -> str | None:
    if not raw_body:
        return None
    try:
        parsed = json.loads(raw_body.decode("utf-8", errors="replace"))
    except (ValueError, TypeError):
        return None
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str) and msg.strip():
                return _redact_secret(msg.strip()[:200], api_key)
        msg = parsed.get("message")
        if isinstance(msg, str) and msg.strip():
            return _redact_secret(msg.strip()[:200], api_key)
    return None


class _AbortableConnMixin:
    """為 http.client 連線提供可安全關閉底層 socket 的中止能力。"""

    def _init_abortable(self, cancel_token: CancelToken | None) -> None:
        self._cancel_token = cancel_token
        self.active_sock: socket.socket | None = None

    def _after_connect(self, super_connect: Callable[[], None]) -> None:
        super_connect()
        self.active_sock = getattr(self, "sock", None)
        if self._cancel_token is not None and self._cancel_token.is_cancelled:
            self.abort()
            raise CancelledError("使用者已手動停止處理")

    def abort(self) -> None:
        for s in (getattr(self, "sock", None), self.active_sock):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    s.close()
                except OSError:
                    pass
        try:
            self.close()  # type: ignore[attr-defined]
        except Exception:
            pass


class _AbortableHTTPConnection(_AbortableConnMixin, http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        cancel_token: CancelToken | None = None,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout)  # type: ignore[arg-type]
        self._init_abortable(cancel_token)

    def connect(self) -> None:
        self._after_connect(super().connect)


class _AbortableHTTPSConnection(_AbortableConnMixin, http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        cancel_token: CancelToken | None = None,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout)  # type: ignore[arg-type]
        self._init_abortable(cancel_token)

    def connect(self) -> None:
        self._after_connect(super().connect)


def _http_client_transport(
    *,
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: float | None,
    cancel_token: CancelToken | None,
) -> tuple[int, Mapping[str, str], bytes]:
    """預設可中止 HTTP 傳輸（使用 stdlib http.client，可關閉底層 socket）。"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProviderError(f"不支援的端點網址：{url}", retryable=False)

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    conn: _AbortableHTTPConnection | _AbortableHTTPSConnection
    if parsed.scheme == "https":
        conn = _AbortableHTTPSConnection(
            parsed.hostname,
            port=parsed.port,
            timeout=timeout,
            cancel_token=cancel_token,
        )
    else:
        conn = _AbortableHTTPConnection(
            parsed.hostname,
            port=parsed.port,
            timeout=timeout,
            cancel_token=cancel_token,
        )

    resp_holder: list[http.client.HTTPResponse] = []

    def _abort() -> None:
        conn.abort()
        for r in list(resp_holder):
            try:
                r.close()
            except Exception:
                pass

    unregister = cancel_token.register_hook(_abort) if cancel_token is not None else (lambda: None)
    try:
        conn.request("POST", path, body=body, headers=dict(headers))
        resp = conn.getresponse()
        resp_holder.append(resp)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        resp_headers = {k: v for k, v in resp.getheaders()}
        raw_body = resp.read()
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        return resp.status, resp_headers, raw_body
    except CancelledError:
        raise
    except Exception as exc:
        if cancel_token is not None and cancel_token.is_cancelled:
            raise CancelledError("使用者已手動停止處理") from exc
        raise
    finally:
        unregister()
        try:
            conn.close()
        except Exception:
            pass


class OpenAICompatProvider:
    """OpenAI Chat Completions 相容 Provider。

    locality 依網址決定：localhost／127.0.0.1／::1 → local，其他 → cloud。
    可透過 ``locality_override`` 覆寫（供設定檔使用）。
    API key 從環境變數 ``MEETING_LLM_API_KEY`` 讀取（若有）。
    """

    max_prompt_bytes: int | None = None

    def __init__(
        self,
        base_url: str,
        model: str = "default",
        locality_override: Literal["local", "cloud"] | None = None,
        extra_body: dict | None = None,
        api_key: str | None = None,
        api_key_env: str | None = None,
        *,
        transport: TransportFn | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._extra_body: dict = dict(extra_body or {})
        self._model = model
        self._api_key = api_key
        self._api_key_env = api_key_env
        self._transport = transport or _http_client_transport
        self.name: str = f"openai-compat:{base_url}"
        self.locality: Literal["local", "cloud"] = (
            locality_override
            if locality_override is not None
            else ("local" if _is_local_host(base_url) else "cloud")
        )

    def _resolve_api_key(self) -> str | None:
        # 金鑰優先序：api_key_env 指定的環境變數 → api_key 參數（secrets 檔） → MEETING_LLM_API_KEY
        api_key: str | None = None
        if self._api_key_env:
            api_key = os.environ.get(self._api_key_env) or None
        if not api_key and self._api_key:
            api_key = self._api_key
        if not api_key:
            api_key = os.environ.get("MEETING_LLM_API_KEY") or None
        return api_key

    def _send_once(
        self,
        *,
        url: str,
        headers: Mapping[str, str],
        body: bytes,
        timeout: float | None,
        cancel_token: CancelToken | None,
        api_key: str | None,
    ) -> str:
        try:
            status, resp_headers, raw_body = self._transport(
                url=url,
                headers=headers,
                body=body,
                timeout=timeout,
                cancel_token=cancel_token,
            )
        except CancelledError:
            raise
        except ProviderError as exc:
            raise ProviderError(
                _redact_secret(str(exc), api_key),
                http_status=exc.http_status,
                retryable=exc.retryable,
                circuit_break=exc.circuit_break,
                retry_after_sec=exc.retry_after_sec,
                attempts=exc.attempts,
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderError(
                _redact_secret(f"請求逾時（{url}）：{exc}", api_key),
                retryable=True,
            ) from exc
        except (ConnectionError, http.client.HTTPException, ssl.SSLError, OSError) as exc:
            if cancel_token is not None and cancel_token.is_cancelled:
                raise CancelledError("使用者已手動停止處理") from exc
            raise ProviderError(
                _redact_secret(f"連線失敗（{url}）：{exc}", api_key),
                retryable=True,
            ) from exc

        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        if status >= 400:
            retry_after_raw = next(
                (v for k, v in resp_headers.items() if k.lower() == "retry-after"),
                None,
            )
            retry_after_sec = parse_retry_after(retry_after_raw) if status == 429 else None
            detail = _extract_error_detail(raw_body, api_key)
            msg = f"HTTP {status}（{url}）" + (f"：{detail}" if detail else "")
            raise ProviderError(
                msg,
                http_status=status,
                retryable=status in _RETRYABLE_HTTP_STATUSES,
                circuit_break=status in _CIRCUIT_BREAK_HTTP_STATUSES,
                retry_after_sec=retry_after_sec,
            )

        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError(
                _redact_secret(f"回應格式異常（{url}）：{exc}", api_key),
                retryable=False,
            ) from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                _redact_secret(f"回應格式異常（{url}）：{exc}", api_key),
                retryable=False,
            ) from exc

        if not isinstance(content, str):
            raise ProviderError(f"回應格式異常（{url}）：content 非字串", retryable=False)
        return content

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> str:
        """POST 至 ``{base_url}/chat/completions``，回傳 choices[0].message.content。"""
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()

        messages: list[dict] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})

        payload: dict = {"model": self._model, "messages": messages, **self._extra_body}
        if json_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": json_schema,
            }

        body = json.dumps(payload).encode("utf-8")
        headers: dict[str, str] = {"Content-Type": "application/json"}

        api_key = self._resolve_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        url = f"{self._base_url}/chat/completions"

        # 僅 locality == "cloud" 套用雲端逾時與重試；local 不設雲端逾時也不自動重試
        if self.locality == "cloud":
            effective_policy = retry_policy or SUMMARY_RETRY_POLICY
            return call_with_retry(
                lambda: self._send_once(
                    url=url,
                    headers=headers,
                    body=body,
                    timeout=effective_policy.timeout_sec,
                    cancel_token=cancel_token,
                    api_key=api_key,
                ),
                effective_policy,
                cancel_token=cancel_token,
                on_attempt=on_attempt,
                sleep_fn=sleep_fn,
            )

        if on_attempt is not None:
            on_attempt(AttemptProgress(attempt=1, max_attempts=1, retry_in_sec=None))
        return self._send_once(
            url=url,
            headers=headers,
            body=body,
            timeout=None,
            cancel_token=cancel_token,
            api_key=api_key,
        )
