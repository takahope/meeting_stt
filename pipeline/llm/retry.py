"""雲端 LLM 重試協調與 Retry-After 解析。

僅供雲端 OpenAI 相容 Provider 套用固定逾時與退避重試，
維持 FIFO 單線重送不插隊，並透過 ``CancelToken`` 支援於退避期間立即中止。
"""
from __future__ import annotations

import email.utils
import inspect
import time
from dataclasses import dataclass
from datetime import timezone
from typing import TYPE_CHECKING, Any, Callable, TypeVar

from pipeline.llm.base import ProviderError

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    """雲端 LLM 單次請求逾時與重試退避策略。"""

    timeout_sec: float
    max_attempts: int
    backoff_sec: tuple[float, ...]
    retry_after_cap_sec: float = 60.0


SUMMARY_RETRY_POLICY = RetryPolicy(
    timeout_sec=180.0,
    max_attempts=3,
    backoff_sec=(5.0, 15.0),
    retry_after_cap_sec=60.0,
)

CORRECTION_RETRY_POLICY = RetryPolicy(
    timeout_sec=60.0,
    max_attempts=2,
    backoff_sec=(5.0,),
    retry_after_cap_sec=60.0,
)


@dataclass(frozen=True)
class AttemptProgress:
    """重試嘗試進度快照（供 CLI stderr 與 Web API 回報）。"""

    attempt: int
    max_attempts: int
    retry_in_sec: float | None = None
    last_error: str | None = None


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """解析 HTTP ``Retry-After`` 標頭為等待秒數（支援整數秒與 HTTP-date）。

    無效或負值回傳 ``None``；已過去的 HTTP-date 回傳 ``0.0``。
    """
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None

    # 1. 整數秒
    try:
        secs = int(raw)
    except ValueError:
        secs = None
    if secs is not None:
        return float(secs) if secs >= 0 else None

    # 2. HTTP-date
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    current = time.time() if now is None else now
    delta = dt.timestamp() - current
    return max(0.0, delta)


def _sleep_with_cancel(
    wait_sec: float,
    cancel_token: CancelToken | None,
    sleep_fn: Callable[[float], None] | None,
) -> None:
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()
    if sleep_fn is not None:
        sleep_fn(wait_sec)
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        return
    if cancel_token is not None:
        cancel_token.sleep(wait_sec)
    elif wait_sec > 0:
        time.sleep(wait_sec)


def call_with_retry(
    fn: Callable[[], T],
    policy: RetryPolicy,
    *,
    cancel_token: CancelToken | None = None,
    on_attempt: Callable[[AttemptProgress], None] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> T:
    """依 ``policy`` 執行 ``fn`` 並於暫時性錯誤時退避重試。

    - 若 ``cancel_token`` 已取消或於等待期間被取消，立即拋出 ``CancelledError``。
    - 不可重試錯誤或 ``Retry-After`` 超過 ``policy.retry_after_cap_sec`` 時立刻失敗。
    - 全部嘗試皆失敗時拋出帶有 ``attempts`` 與最後錯誤摘要的 ``ProviderError``。
    """
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()

    last_error: str | None = None
    max_attempts = max(1, policy.max_attempts)

    for attempt in range(1, max_attempts + 1):
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        if on_attempt is not None:
            on_attempt(
                AttemptProgress(
                    attempt=attempt,
                    max_attempts=max_attempts,
                    retry_in_sec=None,
                    last_error=last_error,
                )
            )
        try:
            return fn()
        except ProviderError as exc:
            last_error = str(exc)

            # 429 Retry-After 超過上限：提前失敗，避免卡死共用佇列
            if exc.retry_after_sec is not None and exc.retry_after_sec > policy.retry_after_cap_sec:
                cap_int = int(policy.retry_after_cap_sec)
                wait_int = int(round(exc.retry_after_sec))
                raise ProviderError(
                    f"雲端服務限流要求等待 {wait_int} 秒（超過上限 {cap_int} 秒），提前停止重試：{last_error}",
                    http_status=exc.http_status,
                    retryable=False,
                    circuit_break=exc.circuit_break,
                    retry_after_sec=exc.retry_after_sec,
                    attempts=attempt,
                ) from exc

            if not exc.retryable:
                raise ProviderError(
                    last_error,
                    http_status=exc.http_status,
                    retryable=False,
                    circuit_break=exc.circuit_break,
                    retry_after_sec=exc.retry_after_sec,
                    attempts=attempt,
                ) from exc

            if attempt >= max_attempts:
                raise ProviderError(
                    f"已嘗試 {attempt}/{max_attempts} 次仍失敗：{last_error}",
                    http_status=exc.http_status,
                    retryable=exc.retryable,
                    circuit_break=exc.circuit_break,
                    retry_after_sec=exc.retry_after_sec,
                    attempts=attempt,
                ) from exc

            default_wait = (
                float(policy.backoff_sec[min(attempt - 1, len(policy.backoff_sec) - 1)])
                if policy.backoff_sec
                else 0.0
            )
            if (
                exc.retry_after_sec is not None
                and 1.0 <= exc.retry_after_sec <= policy.retry_after_cap_sec
            ):
                wait_sec = float(exc.retry_after_sec)
            else:
                wait_sec = default_wait

            if on_attempt is not None:
                on_attempt(
                    AttemptProgress(
                        attempt=attempt,
                        max_attempts=max_attempts,
                        retry_in_sec=wait_sec,
                        last_error=last_error,
                    )
                )
            _sleep_with_cancel(wait_sec, cancel_token, sleep_fn)

    raise AssertionError("unreachable")  # pragma: no cover


def invoke_provider_complete(
    provider: Any,
    *,
    system: str,
    user: str,
    json_schema: dict | None = None,
    cancel_token: CancelToken | None = None,
    on_attempt: Callable[[AttemptProgress], None] | None = None,
    retry_policy: RetryPolicy | None = None,
) -> str:
    """相容呼叫 ``provider.complete``，只傳遞目標實作支援的選填參數。"""
    kwargs: dict[str, Any] = {"system": system, "user": user}
    if json_schema is not None:
        kwargs["json_schema"] = json_schema

    extra: dict[str, Any] = {}
    if cancel_token is not None:
        extra["cancel_token"] = cancel_token
    if on_attempt is not None:
        extra["on_attempt"] = on_attempt
    if retry_policy is not None:
        extra["retry_policy"] = retry_policy

    if extra:
        try:
            sig = inspect.signature(provider.complete)
            params = sig.parameters
            accepts_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            )
            for key, val in extra.items():
                if accepts_var_kw or key in params:
                    kwargs[key] = val
        except (TypeError, ValueError):
            pass

    return provider.complete(**kwargs)
