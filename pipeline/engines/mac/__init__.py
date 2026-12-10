"""Mac MLX ASR 引擎套件與引擎登錄表（spec §5.2）。

``get_engine(name, platform=None)`` 是統一入口：
- ``platform=None``（預設）：自動偵測；darwin + arm64 → ``"mac"``，CUDA 可用 → ``"cuda"``。
- 明確指定 ``platform="mac"`` 或 ``platform="cuda"`` 可覆蓋自動偵測。

延遲 import：本模組頂層不 import 重型套件（mlx_audio、mlx_whisper、qwen3_asr_mlx）。
"""

from __future__ import annotations

import platform
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.engines.base import AsrEngine

#: 支援的 Mac 引擎名稱
MAC_ENGINE_NAMES: tuple[str, ...] = ("cohere", "breeze", "qwen3", "whisper")


def _detect_platform() -> str:
    """自動偵測目前平台，回傳 ``"mac"`` 或 ``"cuda"``。

    判斷順序：
    1. ``sys.platform == "darwin"`` 且 ``platform.machine() == "arm64"`` → ``"mac"``。
    2. 否則嘗試 ``torch.cuda.is_available()`` → ``"cuda"``。
    3. 其他 → ``"cuda"``（以 CUDA 為預設）。
    """
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "mac"
    try:
        import torch  # noqa: PLC0415
        if torch.cuda.is_available():
            return "cuda"
    except ImportError:
        pass
    return "cuda"


def get_engine(name: str, platform: str | None = None) -> "AsrEngine":
    """依名稱與平台取得 ASR 引擎實例。

    Args:
        name:     引擎名稱（``"cohere"``、``"breeze"``、``"qwen3"``、``"whisper"``）。
        platform: ``"mac"`` 或 ``"cuda"``；``None`` 時自動偵測。

    Returns:
        對應的 AsrEngine 實例（尚未 load）。

    Raises:
        KeyError: 名稱或平台不在登錄表中。
    """
    resolved = platform if platform is not None else _detect_platform()

    if resolved == "mac":
        if name == "cohere":
            from pipeline.engines.mac.cohere import CohereMacEngine  # noqa: PLC0415
            return CohereMacEngine()
        elif name == "breeze":
            from pipeline.engines.mac.breeze import BreezeMacEngine  # noqa: PLC0415
            return BreezeMacEngine()
        elif name == "qwen3":
            from pipeline.engines.mac.qwen3 import Qwen3MacEngine  # noqa: PLC0415
            return Qwen3MacEngine()
        elif name == "whisper":
            from pipeline.engines.mac.whisper import WhisperMacEngine  # noqa: PLC0415
            return WhisperMacEngine()
        else:
            available = "、".join(MAC_ENGINE_NAMES)
            raise KeyError(
                f"未知的 Mac 引擎名稱：{name!r}。可用引擎：{available}"
            )
    elif resolved == "cuda":
        from pipeline.engines.cuda import get_engine as _cuda_get  # noqa: PLC0415
        return _cuda_get(name, platform="cuda")
    else:
        raise KeyError(
            f"不支援的平台：{resolved!r}。可用平台：\"mac\"、\"cuda\""
        )
