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

from typing import TYPE_CHECKING, Any, Mapping

from pipeline.llm.base import Provider
from pipeline.llm.providers.agy import AgyProvider
from pipeline.llm.providers.claude import ClaudeProvider
from pipeline.llm.providers.codex import CodexProvider
from pipeline.llm.providers.local import LocalProvider
from pipeline.llm.providers.openai_compat import OpenAICompatProvider

if TYPE_CHECKING:
    from pipeline.config import ProviderProfile
    from pipeline.llm.llama_server_manager import LlamaServerManager


def parse_provider(
    spec: str,
    *,
    purpose: str | None = None,
    profiles: Mapping[str, "ProviderProfile"] | None = None,
    llama_manager: "LlamaServerManager | None" = None,
) -> Provider:
    """將規格字串解析為 Provider 實例。

    Parameters
    ----------
    spec:
        Provider 規格字串（見模組說明）。
    purpose:
        ``"correction"`` 或 ``"summary"``；影響 ``local:`` 與 ``profile:`` llama-server 的思考模式。
    profiles:
        具名 Provider 設定檔映射（``{name: ProviderProfile}``）。
        ``None`` 時，若遇到 ``profile:<name>`` 格式會自動呼叫 ``load_config()`` 載入。
    llama_manager:
        選填 LlamaServerManager 實例；提供時 ``profile:`` llama-server 使用常駐模式，
        否則使用 LocalProvider 一次性模式。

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

        if profile.kind == "llama-server":
            # llama-server 設定檔
            model_path = profile.model_path
            if not model_path:
                raise ValueError(
                    f"設定檔 {name!r} 的 model_path 為空，無法建立 llama-server Provider"
                )
            # 決定思考模式
            if purpose == "correction":
                thinking = profile.correction_thinking
            else:  # summary 或 None
                thinking = profile.summary_thinking

            if llama_manager is not None:
                # 常駐模式（meeting serve）
                from pipeline.llm.llama_server_manager import ResidentLlamaProvider  # noqa: PLC0415
                return ResidentLlamaProvider(
                    model_path=model_path,
                    thinking=thinking,
                    manager=llama_manager,
                    idle_timeout_min=profile.idle_timeout_min,
                    extra_args=list(profile.extra_args),
                    temperature=profile.temperature,
                    top_p=profile.top_p,
                    top_k=profile.top_k,
                    min_p=profile.min_p,
                    max_tokens=profile.max_tokens,
                    context_size=profile.context_size,
                )
            else:
                # 一次性模式（CLI）：沿用 LocalProvider 行為
                return LocalProvider(
                    model_path,
                    purpose=purpose,
                    thinking=thinking,
                    extra_args=list(profile.extra_args),
                    temperature=profile.temperature,
                    top_p=profile.top_p,
                    top_k=profile.top_k,
                    min_p=profile.min_p,
                    max_tokens=profile.max_tokens,
                    context_size=profile.context_size,
                )

        else:  # openai-compat
            # 從 secrets 檔讀取金鑰（profile.api_key_env 則由 Provider 在 complete 時查找）
            from pipeline.llm.secrets import read_api_key  # noqa: PLC0415
            secrets_key = read_api_key(name)
            effort = (
                profile.correction_reasoning_effort
                if purpose == "correction"
                else profile.summary_reasoning_effort
            )
            extra_body = {"reasoning_effort": effort} if effort is not None else None
            return OpenAICompatProvider(
                base_url=profile.base_url,
                model=profile.model,
                locality_override=profile.locality,
                extra_body=extra_body,
                api_key=secrets_key,
                api_key_env=profile.api_key_env,
            )
    raise ValueError(
        f"無法辨識的 LLM Provider 規格：{spec!r}；"
        f"支援格式：agy、agy:<model>、claude、codex、"
        f"openai-compat:<url>、local:<path>、profile:<name>"
    )
