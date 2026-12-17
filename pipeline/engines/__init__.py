"""ASR 引擎轉接層（ticket 02、16）。

``get_engine(name, platform=None)`` 是跨平台統一入口：
- ``platform=None``（預設）：自動偵測（darwin arm64 → mac，CUDA → cuda）。
- 明確指定 ``platform="mac"`` 或 ``platform="cuda"`` 可覆蓋自動偵測。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pipeline.engines.base import AsrEngine, EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

__all__ = ["AsrEngine", "EnginePrompt", "EngineResult", "SegmentAudio", "get_engine"]


def get_engine(
    name: str,
    platform: str | None = None,
    *,
    asr_profiles=None,
    secrets_path=None,
) -> "AsrEngine":
    """依名稱與平台取得 ASR 引擎實例（統一跨平台入口）。

    委派至 ``pipeline.engines.mac.get_engine``（已含平台自動偵測）。

    Args:
        name:     引擎名稱（``"cohere"``、``"breeze"``、``"qwen3"``、``"whisper"``）。
        platform: ``"mac"``、``"cuda"``；``None`` 時自動偵測。

    Returns:
        對應的 AsrEngine 實例（尚未 load）。

    Raises:
        KeyError: 名稱或平台不在登錄表中。
    """
    if name.startswith("asr:"):
        import os  # noqa: PLC0415
        from dataclasses import replace  # noqa: PLC0415
        from pipeline.config import load_config  # noqa: PLC0415
        from pipeline.engines.cloud import GeminiTranscribeEngine, OpenAiAudioCompatEngine  # noqa: PLC0415
        from pipeline.llm.secrets import read_asr_api_key  # noqa: PLC0415

        profile_name = name[4:]
        profiles = asr_profiles if asr_profiles is not None else load_config().asr_providers
        if profile_name not in profiles:
            raise KeyError(f"未知的 ASR 設定檔：{profile_name!r}")
        profile = profiles[profile_name]
        api_key = os.environ.get(profile.api_key_env) if profile.api_key_env else None
        if not api_key:
            api_key = read_asr_api_key(profile_name, secrets_path=secrets_path)
        resolved = replace(profile, api_key=api_key)
        if profile.kind == "gemini-transcribe":
            return GeminiTranscribeEngine(resolved)
        return OpenAiAudioCompatEngine(resolved)

    from pipeline.engines.mac import get_engine as _mac_get  # noqa: PLC0415
    return _mac_get(name, platform=platform)
