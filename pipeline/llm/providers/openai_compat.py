"""OpenAI Chat Completions 相容 Provider（stdlib urllib，不引入第三方依賴）。"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Literal

from pipeline.llm.base import ProviderError

# localhost／127.0.0.1／::1 判定為 local
_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_local_host(url: str) -> bool:
    """判斷 URL 的 host 是否為本機位址。"""
    hostname = urllib.parse.urlparse(url).hostname or ""
    return hostname in _LOCAL_HOSTS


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
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._extra_body: dict = dict(extra_body or {})
        self._model = model
        self._api_key = api_key
        self._api_key_env = api_key_env
        self.name: str = f"openai-compat:{base_url}"
        self.locality: Literal["local", "cloud"] = (
            locality_override
            if locality_override is not None
            else ("local" if _is_local_host(base_url) else "cloud")
        )

    def complete(
        self,
        system: str,
        user: str,
        json_schema: dict | None = None,
    ) -> str:
        """POST 至 ``{base_url}/chat/completions``，回傳 choices[0].message.content。"""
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

        # 金鑰優先序：api_key_env 指定的環境變數 → api_key 參數（secrets 檔） → MEETING_LLM_API_KEY
        api_key: str | None = None
        if self._api_key_env:
            api_key = os.environ.get(self._api_key_env) or None
        if not api_key and self._api_key:
            api_key = self._api_key
        if not api_key:
            api_key = os.environ.get("MEETING_LLM_API_KEY") or None
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        url = f"{self._base_url}/chat/completions"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise ProviderError(f"HTTP {exc.code}（{url}）") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"連線失敗（{url}）：{exc.reason}") from exc

        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise ProviderError(f"回應格式異常（{url}）：{exc}") from exc
