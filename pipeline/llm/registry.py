"""LLM Provider 規格字串解析器。

支援格式：
  agy                               → AgyProvider()
  agy:<model>                       → AgyProvider(model=<model>)
  claude                            → ClaudeProvider()
  codex                             → CodexProvider()
  openai-compat:<base_url>          → OpenAICompatProvider(base_url)
  local:<model_path>                → LocalProvider(model_path)
  profile:<name>                    → 依 providers 表中的具名設定建出 Provider
  qwen4-calibrated                  → 本機逐段複核使用低溫取樣
  qwen4-checked                     → 本機逐段複核決議與待辦
  qwen4-topics                      → 本機分段、議題整合與來源查核
  qwen4-evidence                    → 先擷取原句，按證據整理及審核總結
  qwen4-review                      → 本機總結並對照逐字稿評審及修正，最多三輪
  qwen4-draft                       → 使用本機 qwen4 設定檔產生供覆核的總結草稿
"""
from __future__ import annotations

from dataclasses import replace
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
    spec: str, *, purpose: str | None = None,
    profiles: Mapping[str, "ProviderProfile"] | None = None,
    llama_manager: "LlamaServerManager | None" = None,
    summary_options: dict | None = None,
) -> Provider:
    from pipeline.summary_method import ALIASES, BASE, LOW, layer, safe_name

    if purpose != "summary" and not (purpose is None and spec in ALIASES):
        return _parse_provider(spec, purpose=purpose, profiles=profiles, llama_manager=llama_manager)
    options = layer(spec, summary_options)
    original = spec
    if spec in {"qwen4-draft", "qwen4-review", "qwen4-evidence", "qwen4-topics"}:
        return _parse_provider(spec, purpose=purpose, profiles=profiles, llama_manager=llama_manager)
    if spec in ALIASES:
        spec = "profile:qwen4"
    name = spec.removeprefix("profile:") if spec.startswith("profile:") else ""
    if name and profiles is None:
        from pipeline.config import load_config
        profiles = load_config().providers
    profile = (profiles or {}).get(name)
    llama = spec.startswith("local:") or (profile and profile.kind == "llama-server")
    checked = options.get("method") == "checked"
    low = options.get("low_temperature", False)
    custom = options.get("sampling")
    if original in ALIASES and profile and not llama:
        raise ValueError(f"{original} 只接受本機 llama-server 的 qwen4 設定檔")
    if checked and not (llama or (profile and profile.supports_summary_json)):
        raise ValueError("分段複核需要支援 JSON Schema 的本機模型，請改選模型或標準整理")
    sampling = llama or (profile and profile.supports_sampling)
    if (low or custom) and not sampling:
        raise ValueError("此模型未宣告支援四項取樣參數，請改選模型或關閉低溫並恢復預設值")
    base = BASE if checked and sampling else {}
    override = custom or (LOW if low else {})
    if not checked:
        base = override
    assessment = override if checked else {}
    provider = _parse_provider(spec, purpose=purpose, profiles=profiles, llama_manager=llama_manager,
                               checked=checked, base=base, assessment=assessment)
    if (checked or low or custom) and provider.locality != "local":
        raise ValueError("分段複核、低溫與自訂取樣僅開放本機模型，請改選模型或調整設定")
    if original in ALIASES and checked and not custom and low == (original == ALIASES[1]):
        provider.name = original
    if llama:
        model = profile.model_path if profile else spec[6:]
        if not base:
            base = {k: getattr(provider, "_" + k) for k in BASE}
    else:
        model = profile.model if profile else ("openai-compat" if spec.startswith("openai-compat:") else spec)
    provider.summary_spec = original
    provider.summary_options = options
    provider.summary_settings = dict(model=safe_name(model), profile=safe_name(name),
                                     method="checked" if checked else "standard",
                                     low_temperature=low, base=base, assessment=(assessment or base) if checked else {})
    return provider


def _parse_provider(
    spec: str, *, checked: bool = False, base: dict | None = None, assessment: dict | None = None,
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
        return LocalProvider(path, purpose=purpose, **(base or {}), disable_json_thinking=checked,
                             assess_sampling=assessment or None)
    qwen_summary = spec in {"qwen4-draft", "qwen4-review", "qwen4-evidence", "qwen4-topics", "qwen4-checked", "qwen4-calibrated"}
    if spec.startswith("profile:") or qwen_summary:
        if qwen_summary and purpose == "correction":
            raise ValueError(f"{spec} 僅供會議總結使用")
        name = "qwen4" if qwen_summary else spec[len("profile:"):]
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
        if qwen_summary or (checked and profile.kind == "llama-server"):
            if profile.kind != "llama-server":
                raise ValueError(f"{spec} 只接受本機 llama-server 的 qwen4 設定檔")
            # 僅覆寫本次請求，不改動校正、原設定檔或常駐服務的啟動參數。
            profile = replace(
                profile, temperature=0.3, top_p=0.85, top_k=15, min_p=0.02,
                summary_thinking=True, max_tokens=None,
            )

        if profile.kind == "llama-server":
            if base:
                profile = replace(profile, **base)
            assess_sampling = assessment or None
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
                provider: Provider = ResidentLlamaProvider(
                    model_path=model_path,
                    thinking=thinking,
                    assess_sampling=assess_sampling,
                    disable_json_thinking=checked or spec in {"qwen4-review", "qwen4-evidence", "qwen4-topics", "qwen4-checked", "qwen4-calibrated"},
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
                provider = LocalProvider(
                    model_path,
                    purpose=purpose,
                    thinking=thinking,
                    assess_sampling=assess_sampling,
                    disable_json_thinking=checked or spec in {"qwen4-review", "qwen4-evidence", "qwen4-topics", "qwen4-checked", "qwen4-calibrated"},
                    extra_args=list(profile.extra_args),
                    temperature=profile.temperature,
                    top_p=profile.top_p,
                    top_k=profile.top_k,
                    min_p=profile.min_p,
                    max_tokens=profile.max_tokens,
                    context_size=profile.context_size,
                )
            if qwen_summary:
                provider.name = spec
            return provider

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
                extra_body={**(extra_body or {}), **(base or {})} or None,
                assess_sampling=assessment or None,
                api_key=secrets_key,
                api_key_env=profile.api_key_env,
            )
    raise ValueError(
        f"無法辨識的 LLM Provider 規格：{spec!r}；"
        f"支援格式：agy、agy:<model>、claude、codex、"
        f"openai-compat:<url>、local:<path>、profile:<name>、qwen4-draft、qwen4-review、qwen4-evidence、qwen4-topics、qwen4-checked、qwen4-calibrated"
    )
