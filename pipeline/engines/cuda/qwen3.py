"""Qwen3-ASR CUDA 引擎（transformers ``Qwen3ASRForConditionalGeneration``，spec §5.2）。

模型：``Qwen/Qwen3-ASR-1.7B-hf``（transformers 原生格式；非 ``-hf`` 版本的權重
在 transformers 下會載入失敗，2026-12-10 Colab T4 實測）。
呼叫方式沿用原 notebook 已驗證的 ``apply_transcription_request`` + ``generate``
+ ``decode(return_format="transcription_only")``。

特性：
- 詞彙偏置：transformers 的 ``apply_transcription_request`` 以 ``prompt=`` 參數
  接收詞彙提示（2026-12-10 Colab T4 實測有效：「供氣」→「共契」）；
  依簽章偵測 ``prompt`` 或 ``context``，皆不支援時忽略並記錄警告。
- 不支援 word-level timestamps（words=None）。
- 重型 import 延遲在 ``load()`` 內；``release()`` 釋放 GPU 記憶體。
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

logger = logging.getLogger(__name__)

#: 預設模型 ID
DEFAULT_MODEL_ID = "Qwen/Qwen3-ASR-1.7B-hf"

#: 每段最多生成 token 數（≤28 s Segment 足夠）
MAX_NEW_TOKENS = 384


class Qwen3CudaEngine:
    """Qwen3-ASR CUDA ASR 引擎（transformers）。

    Args:
        model_id: HuggingFace 模型 ID，預設為 Qwen/Qwen3-ASR-1.7B-hf。
    """

    name: str = "qwen3"
    supports_biasing: bool = True
    supports_word_timestamps: bool = False

    def __init__(self, model_id: str = DEFAULT_MODEL_ID) -> None:
        self._model_id = model_id
        self._model: Any = None
        self._processor: Any = None
        self._profile: Any = None

    def load(self) -> None:
        """載入 Qwen3-ASR 模型（延遲 import torch/transformers）。"""
        import gc  # noqa: PLC0415

        import torch  # noqa: PLC0415
        from transformers import (  # noqa: PLC0415
            AutoProcessor,
            Qwen3ASRForConditionalGeneration,
        )

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        self._profile = get_gpu_profile()
        self._processor = AutoProcessor.from_pretrained(self._model_id)
        self._model = Qwen3ASRForConditionalGeneration.from_pretrained(
            self._model_id,
            dtype=self._profile.dtype,
            device_map="auto",
        )

    def _context_kwargs(self, prompt: EnginePrompt | None) -> dict[str, Any]:
        """依 processor 簽章回傳 {"prompt": ...} 或 {"context": ...}；皆不支援時回傳空 dict。"""
        if prompt is None or not prompt.text:
            return {}
        try:
            params = inspect.signature(self._processor.apply_transcription_request).parameters
        except (TypeError, ValueError):
            params = {}
        for key in ("prompt", "context"):
            if key in params:
                return {key: prompt.text}
        logger.warning("Qwen3 CUDA processor 不支援 prompt／context 參數，本次忽略詞彙提示")
        return {}

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """以批次轉錄所有 Segment。"""
        import torch  # noqa: PLC0415

        batch_size = max(1, int(getattr(self._profile, "qwen_bs", 1)))
        ctx_kwargs = self._context_kwargs(prompt)
        results: dict[int, EngineResult] = {}
        for start in range(0, len(segments), batch_size):
            batch = segments[start : start + batch_size]
            paths = [str(seg.wav_path) for seg in batch]
            inputs = output_ids = None
            try:
                inputs = self._processor.apply_transcription_request(
                    audio=paths, **ctx_kwargs
                ).to(self._model.device, self._model.dtype)
                with torch.inference_mode():
                    output_ids = self._model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS)
                generated_ids = output_ids[:, inputs["input_ids"].shape[1] :]
                decoded = self._processor.decode(
                    generated_ids, return_format="transcription_only"
                )
                if isinstance(decoded, str):
                    decoded = [decoded]
                for seg, txt in zip(batch, decoded):
                    text = str(txt).strip() or None
                    results[seg.segment_id] = EngineResult(seg.segment_id, text, None, None)
            except Exception as exc:  # noqa: BLE001
                for seg in batch:
                    results[seg.segment_id] = EngineResult(seg.segment_id, None, None, str(exc))
            finally:
                del inputs, output_ids
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
        return [results[seg.segment_id] for seg in segments]

    def release(self) -> None:
        """釋放 GPU 記憶體。"""
        import gc  # noqa: PLC0415

        self._model = None
        self._processor = None
        gc.collect()
        try:
            import torch  # noqa: PLC0415

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
