"""LLM Provider 規格字串解析器。

支援格式：
  agy                               → AgyProvider()
  agy:<model>                       → AgyProvider(model=<model>)
  claude                            → ClaudeProvider()
  codex                             → CodexProvider()
  openai-compat:<base_url>          → OpenAICompatProvider(base_url)
  local:<model_path>                → LocalProvider(model_path)
  profile:<name>                    → 依 providers 表中的具名設定建出 Provider
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

from pipeline.llm.base import Provider
from pipeline.llm.providers.agy import AgyProvider
from pipeline.llm.providers.claude import ClaudeProvider
from pipeline.llm.providers.codex import CodexProvider
from pipeline.llm.providers.local import LocalProvider
from pipeline.llm.providers.openai_compat import OpenAICompatProvider

if TYPE_CHECKING:
    from pipeline.config import ProviderProfile


def parse_provider(
    spec: str,
    *,
    purpose: str | None = None,
    profiles: Mapping[str, "ProviderProfile"] | None = None,
) -> Provider:
    """將規格字串解析為 Provider 實例。

    Parameters
    ----------
    spec:
        Provider 規格字串（見模組說明）。
    purpose:
        ``"correction"`` 或 ``"summary"``；目前只影響 ``local:`` 的思考模式預設值。
    profiles:
        具名 Provider 設定檔映射（``{name: ProviderProfile}``）。
        ``None`` 時，若遇到 ``profile:<name>`` 格式會自動呼叫 ``load_config()`` 載入。

    Raises
    ------
    ValueError
        無法辨識的規格字串、格式缺少必要部分，或引用了不存在的設定檔名稱。
    """
    if spec == "agy":
        return AgyProvider()
    if spec.startswith("agy:"):
        model = spec[4:]
        if not model:
            raise ValueError(
                "agy: 格式需要模型名稱，例如 agy:Gemini 3.8 Flash (High)"
            )
        return AgyProvider(model=model)
    if spec == "claude":
        return ClaudeProvider()
    if spec == "codex":
        return CodexProvider()
    if spec.startswith("openai-compat:"):
        base_url = spec[len("openai-compat:"):]
        if not base_url:
            raise ValueError(
                "openai-compat: 格式需要 base_url，例如 openai-compat:http://localhost:8080/v1"
            )
        return OpenAICompatProvider(base_url)
    if spec.startswith("local:"):
        path = spec[len("local:"):]
        if not path:
            raise ValueError(
                "local: 格式需要模型路徑，例如 local:/path/to/model.gguf"
            )
        return LocalProvider(path, purpose=purpose)
    if spec.startswith("profile:"):
        name = spec[len("profile:"):]
        if not name:
            raise ValueError(
                "profile: 格式需要設定檔名稱，例如 profile:lmstudio"
            )
        # 若未傳入 profiles，自動從設定檔載入
        if profiles is None:
            from pipeline.config import load_config  # noqa: PLC0415
            profiles = load_config().providers
        if name not in profiles:
            raise ValueError(
                f"找不到 LLM 設定檔：{name!r}；"
                f"請在 meeting_stt.toml 的 [providers.{name}] 新增設定"
            )
        profile = profiles[name]
        # 從 secrets 檔讀取金鑰（profile.api_key_env 則由 Provider 在 complete 時查找）
        from pipeline.llm.secrets import read_api_key  # noqa: PLC0415
        secrets_key = read_api_key(name)
        return OpenAICompatProvider(
            base_url=profile.base_url,
            model=profile.model,
            locality_override=profile.locality,
            api_key=secrets_key,
            api_key_env=profile.api_key_env,
        )
    raise ValueError(
        f"無法辨識的 LLM Provider 規格：{spec!r}；"
        f"支援格式：agy、agy:<model>、claude、codex、"
        f"openai-compat:<url>、local:<path>、profile:<name>"
    )
