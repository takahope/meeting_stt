"""LLM Provider 轉接介面定義。"""
from typing import Literal, Protocol, runtime_checkable


class ProviderError(Exception):
    """LLM Provider 呼叫失敗時拋出，reason 應為人類可讀的中文說明。"""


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

        Raises
        ------
        ProviderError
            呼叫失敗時，reason 為人類可讀的中文說明。
        """
        ...
