"""LLM Provider 規格字串解析器。

支援格式：
  agy                               → AgyProvider()
  agy:<model>                       → AgyProvider(model=<model>)
  claude                            → ClaudeProvider()
  codex                             → CodexProvider()
  openai-compat:<base_url>          → OpenAICompatProvider(base_url)
  local:<model_path>                → LocalProvider(model_path)
"""
from pipeline.llm.base import Provider
from pipeline.llm.providers.agy import AgyProvider
from pipeline.llm.providers.claude import ClaudeProvider
from pipeline.llm.providers.codex import CodexProvider
from pipeline.llm.providers.local import LocalProvider
from pipeline.llm.providers.openai_compat import OpenAICompatProvider


def parse_provider(spec: str, *, purpose: str | None = None) -> Provider:
    """將規格字串解析為 Provider 實例。

    Parameters
    ----------
    spec:
        Provider 規格字串（見模組說明）。
    purpose:
        ``"correction"`` 或 ``"summary"``；目前只影響 ``local:`` 的思考模式預設值。

    Raises
    ------
    ValueError
        無法辨識的規格字串，或格式缺少必要部分。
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
    raise ValueError(
        f"無法辨識的 LLM Provider 規格：{spec!r}；"
        f"支援格式：agy、agy:<model>、claude、codex、"
        f"openai-compat:<url>、local:<path>"
    )
