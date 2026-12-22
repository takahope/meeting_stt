"""CUDA GPU 規格偵測：依顯存容量決定 dtype 與批次大小（spec §5.2）。

延遲 import：本模組頂層不 import torch，``get_gpu_profile()`` 才呼叫。
非 CUDA 環境可安全 import 此模組，``get_gpu_profile()`` 在 CPU 環境回傳退化設定。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class GpuProfile:
    """GPU 規格偵測結果。

    Attributes:
        dtype:       適用於大多數模型的 torch dtype（bfloat16 或 float16）。
        breeze_dtype: Breeze Whisper 專用 dtype（float16）。
        cohere_bs:   Cohere 轉錄批次大小。
        breeze_bs:   Breeze 轉錄批次大小。
        qwen_bs:     Qwen3 轉錄批次大小。
        vram_gb:     顯存容量（GB）。
        name:        GPU 型號名稱，CPU 環境為 "CPU"。
    """

    dtype: Any          # torch.dtype（運行時才有型別）
    breeze_dtype: Any   # torch.dtype
    cohere_bs: int
    breeze_bs: int
    qwen_bs: int
    vram_gb: float
    name: str


def get_gpu_profile() -> GpuProfile:
    """偵測 CUDA GPU 規格，決定最佳 dtype 與批次大小。

    邏輯：
    - Ampere 架構（compute capability >= 8.0）：bfloat16；否則 float16。
    - Breeze 固定使用 float16（實測結果）。
    - 依顯存容量分四段設定批次大小：
      - ≤ 10.0 GiB：cohere=1, breeze=2, qwen=2
      - ≤ 16.5 GiB：cohere=2, breeze=4, qwen=4
      - ≤ 28.0 GiB：cohere=6, breeze=8, qwen=8
      - > 28.0 GiB：cohere=12, breeze=16, qwen=12

    非 CUDA 環境（CUDA 不可用）：回傳 CPU 退化設定（float32、batch=1）。

    Returns:
        GpuProfile 實例。
    """
    import torch  # noqa: PLC0415 — 延遲 import

    if not torch.cuda.is_available():
        return GpuProfile(
            dtype=torch.float32,
            breeze_dtype=torch.float32,
            cohere_bs=1,
            breeze_bs=1,
            qwen_bs=1,
            vram_gb=0.0,
            name="CPU",
        )

    props = torch.cuda.get_device_properties(0)
    vram_gb = props.total_memory / (1024 ** 3)
    dtype = torch.bfloat16 if props.major >= 8 else torch.float16

    if vram_gb <= 10.0:
        cohere_bs, breeze_bs, qwen_bs = 1, 2, 2
    elif vram_gb <= 16.5:
        cohere_bs, breeze_bs, qwen_bs = 2, 4, 4
    elif vram_gb <= 28.0:
        cohere_bs, breeze_bs, qwen_bs = 6, 8, 8
    else:
        cohere_bs, breeze_bs, qwen_bs = 12, 16, 12

    return GpuProfile(
        dtype=dtype,
        breeze_dtype=torch.float16,
        cohere_bs=cohere_bs,
        breeze_bs=breeze_bs,
        qwen_bs=qwen_bs,
        vram_gb=vram_gb,
        name=props.name,
    )
