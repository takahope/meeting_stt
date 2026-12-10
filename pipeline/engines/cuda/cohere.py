"""Cohere Transcribe 2.0 CUDA 引擎（transformers 路徑，spec §5.2）。

模型：``CohereLabs/cohere-transcribe-2.0``（transformers AutoModelForSpeechSeq2Seq）。
特性：
- 不支援詞彙偏置（``supports_biasing = False``）。
- 重型 import（torch、transformers）延遲在 ``load()`` 內。
- transformers 路徑沒有單字時間戳記（2026-12-10 Colab T4 實測：pipeline 的
  ``return_timestamps="word"`` 不支援非 Whisper 模型），words 一律為 None；
  （Colab 三個引擎都沒有逐字時間，``meeting import-raw`` 會走 timing fallback）。
  呼叫方式沿用原 notebook 已驗證的
  ``apply_transcription_request`` + ``generate``。
- ``release()`` 釋放 GPU 記憶體（del model/processor + gc + cuda.empty_cache）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID（HuggingFace）
DEFAULT_MODEL_ID = "CohereLabs/cohere-transcribe-2.0"


class CohereCudaEngine:
    """Cohere Transcribe 2.0 CUDA ASR 引擎。

    Args:
        model_id: HuggingFace 模型 ID，預設為 CohereLabs/cohere-transcribe-2.0。
    """

    name: str = "cohere"
    supports_biasing: bool = False
    supports_word_timestamps: bool = False

    def __init__(self, model_id: str = DEFAULT_MODEL_ID) -> None:
        self._model_id = model_id
        self._model: Any = None
        self._processor: Any = None
        self._profile: Any = None

    def load(self) -> None:
        """載入 Cohere Transcribe 2.0 模型（延遲 import torch/transformers）。"""
        import gc  # noqa: PLC0415

        import torch  # noqa: PLC0415
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor  # noqa: PLC0415

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        self._profile = get_gpu_profile()
        self._processor = AutoProcessor.from_pretrained(self._model_id)
        self._model = AutoModelForSpeechSeq2Seq.from_pretrained(
            self._model_id,
            dtype=self._profile.dtype,
            device_map="auto",
        )

    def _generate(self, inputs: Any) -> Any:
        """呼叫 generate；cuDNN 引擎不相容時改用 PyTorch 原生核心重試（沿用原 notebook）。"""
        import torch  # noqa: PLC0415

        try:
            with torch.inference_mode():
                return self._model.generate(**inputs)
        except RuntimeError as exc:
            msg = str(exc).lower()
            if "unable to find an engine" in msg or "cudnn" in msg:
                with torch.backends.cudnn.flags(enabled=False), torch.inference_mode():
                    return self._model.generate(**inputs)
            raise

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """以批次轉錄所有 Segment（cohere 不使用 prompt）。"""
        import torch  # noqa: PLC0415

        batch_size = max(1, int(getattr(self._profile, "cohere_bs", 1)))
        results: dict[int, EngineResult] = {}
        for start in range(0, len(segments), batch_size):
            batch = segments[start : start + batch_size]
            paths = [str(seg.wav_path) for seg in batch]
            inputs = outputs = None
            try:
                req_kwargs = {"language": [language] * len(paths)} if language else {}
                inputs = self._processor.apply_transcription_request(paths, **req_kwargs).to(
                    self._model.device, dtype=self._model.dtype
                )
                outputs = self._generate(inputs)
                decode_kwargs: dict[str, Any] = {"skip_special_tokens": True}
                if "audio_chunk_index" in inputs:
                    decode_kwargs["audio_chunk_index"] = inputs["audio_chunk_index"]
                decoded = self._processor.decode(outputs, **decode_kwargs)
                if isinstance(decoded, str):
                    decoded = [decoded]
                for seg, txt in zip(batch, decoded):
                    text = str(txt).strip() or None
                    results[seg.segment_id] = EngineResult(seg.segment_id, text, None, None)
            except Exception as exc:  # noqa: BLE001
                for seg in batch:
                    results[seg.segment_id] = EngineResult(seg.segment_id, None, None, str(exc))
            finally:
                del inputs, outputs
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
        return [results[seg.segment_id] for seg in segments]

    def release(self) -> None:
        """釋放 GPU 記憶體（del model/processor + gc + cuda.empty_cache）。"""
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
