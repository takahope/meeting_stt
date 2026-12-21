"""LLM Provider 轉接介面定義。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pipeline.cancellation import CancelToken
    from pipeline.llm.retry import AttemptProgress


class ProviderError(Exception):
    """LLM Provider 呼叫失敗時拋出，reason 應為人類可讀的中文說明。"""

    def __init__(
        self,
        message: str = "",
        *,
        http_status: int | None = None,
        retryable: bool = False,
        circuit_break: bool = False,
        retry_after_sec: float | None = None,
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retryable = retryable
        self.circuit_break = circuit_break
        self.retry_after_sec = retry_after_sec
        self.attempts = attempts


@runtime_checkable
class Provider(Protocol):
    """LLM Provider 轉接介面。

    每個 Provider 標記為 ``local`` 或 ``cloud``；
    ``local-only`` 隱私開關在選到 ``cloud`` Provider 時拒絕執行。
    """

    name: str
    locality: Literal["local", "cloud"]
    max_prompt_bytes: int | None

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
        *,
        cancel_token: CancelToken | None = None,
        on_attempt: Callable[[AttemptProgress], None] | None = None,
    ) -> str:
        """呼叫 LLM，回傳文字結果。

        Parameters
        ----------
        system:
            系統提示詞（可為空字串）。
        user:
            使用者提示詞。
        json_schema:
            若指定，要求 Provider 以 JSON Schema 格式輸出（支援時）。
        cancel_token:
            選填取消權杖；支援中止的 Provider 應在阻塞等待時掛載此權杖。
        on_attempt:
            選填嘗試進度回呼；執行重試時通知呼叫端目前嘗試次數與退避倒數。

        Raises
        ------
        ProviderError
            呼叫失敗時，reason 為人類可讀的中文說明。
        """
        ...
