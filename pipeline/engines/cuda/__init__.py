"""CUDA ASR 引擎套件與引擎登錄表（spec §5.2）。

``get_engine(name, platform="cuda")`` 是統一入口，依名稱回傳引擎實例。
目前僅實作 CUDA 平台（platform="cuda"）；Mac 路徑（platform="mac"）由 ticket 16 負責。

延遲 import：本模組頂層不 import 重型套件（torch/transformers），
``get_engine()`` 才建立引擎實例（引擎類別本身在 import 時也不載入 torch）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pipeline.engines.base import AsrEngine

#: 支援的 CUDA 引擎名稱
CUDA_ENGINE_NAMES: tuple[str, ...] = ("cohere", "breeze", "qwen3")


def get_engine(name: str, platform: str = "cuda") -> "AsrEngine":
    """依名稱與平台取得 ASR 引擎實例。

    目前僅支援 ``platform="cuda"``。

    Args:
        name:     引擎名稱（``"cohere"``、``"breeze"``、``"qwen3"``）。
        platform: 平台名稱（目前僅 ``"cuda"`` 有實作）。

    Returns:
        對應的 AsrEngine 實例（尚未 load）。

    Raises:
        KeyError: 名稱或平台不在登錄表中。
    """
    if platform == "cuda":
        if name == "cohere":
            from pipeline.engines.cuda.cohere import CohereCudaEngine  # noqa: PLC0415
            return CohereCudaEngine()
        elif name == "breeze":
            from pipeline.engines.cuda.breeze import BreezeCudaEngine  # noqa: PLC0415
            return BreezeCudaEngine()
        elif name == "qwen3":
            from pipeline.engines.cuda.qwen3 import Qwen3CudaEngine  # noqa: PLC0415
            return Qwen3CudaEngine()
        else:
            available = "、".join(CUDA_ENGINE_NAMES)
            raise KeyError(
                f"未知的 CUDA 引擎名稱：{name!r}。可用引擎：{available}"
            )
    else:
        raise KeyError(
            f"不支援的平台：{platform!r}。目前僅支援 \"cuda\"（Mac 平台由 ticket 16 實作）。"
        )
