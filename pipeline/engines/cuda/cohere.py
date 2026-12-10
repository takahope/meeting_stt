"""Cohere Transcribe 2.0 CUDA 引擎（transformers 路徑，spec §5.2）。

模型：``CohereLabs/cohere-transcribe-2.0``（transformers AutoModelForSpeechSeq2Seq）。
特性：
- 不支援詞彙偏置（``supports_biasing = False``）。
- 重型 import（torch、transformers）延遲在 ``load()`` 內。
- 若 HF 提供 word-level timestamps，回傳之；否則 words=None。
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
    supports_word_timestamps: bool = True  # transformers pipeline 支援；若 HF 未提供則回傳 None

    def __init__(self, model_id: str = DEFAULT_MODEL_ID) -> None:
        self._model_id = model_id
        self._pipe: Any = None
        self._processor: Any = None

    def load(self) -> None:
        """載入 Cohere Transcribe 2.0 模型（延遲 import torch/transformers）。"""
        import gc  # noqa: PLC0415

        import torch  # noqa: PLC0415
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline  # noqa: PLC0415

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        gc.collect()
        torch.cuda.empty_cache() if torch.cuda.is_available() else None

        profile = get_gpu_profile()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        torch_dtype = profile.dtype

        model = AutoModelForSpeechSeq2Seq.from_pretrained(
            self._model_id,
            dtype=torch_dtype,
            low_cpu_mem_usage=True,
        )
        model.to(device)

        self._processor = AutoProcessor.from_pretrained(self._model_id)
        self._pipe = pipeline(
            "automatic-speech-recognition",
            model=model,
            tokenizer=self._processor.tokenizer,
            feature_extractor=self._processor.feature_extractor,
            torch_dtype=torch_dtype,
            device=device,
            return_timestamps="word",
            chunk_length_s=30,
        )
        self._profile = profile

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄（cohere 不使用 prompt）。"""
        # prompt 忽略（cohere 不支援詞彙注入）
        results: list[EngineResult] = []
        generate_kwargs: dict[str, Any] = {}
        if language:
            generate_kwargs["language"] = language

        for seg in segments:
            try:
                out = self._pipe(
                    seg.wav_path,
                    generate_kwargs=generate_kwargs,
                    batch_size=self._profile.cohere_bs,
                )
                text: str | None = (out.get("text") or "").strip() or None
                # 嘗試取 word-level timestamps
                words_raw = out.get("chunks") or []
                word_tokens = None
                if words_raw:
                    from pipeline.models import WordToken  # noqa: PLC0415
                    word_tokens = [
                        WordToken(
                            word=w.get("text", ""),
                            start=float(w["timestamp"][0]) if w.get("timestamp") and w["timestamp"][0] is not None else 0.0,
                            end=float(w["timestamp"][1]) if w.get("timestamp") and w["timestamp"][1] is not None else 0.0,
                        )
                        for w in words_raw
                        if isinstance(w, dict)
                    ]
                results.append(EngineResult(segment_id=seg.segment_id, text=text, words=word_tokens, error=None))
            except Exception as exc:  # noqa: BLE001
                results.append(EngineResult(segment_id=seg.segment_id, text=None, words=None, error=str(exc)))

        return results

    def release(self) -> None:
        """釋放 GPU 記憶體（del model + gc + cuda.empty_cache）。"""
        import gc  # noqa: PLC0415

        if self._pipe is not None:
            if hasattr(self._pipe, "model"):
                del self._pipe.model
            del self._pipe
            self._pipe = None
        if self._processor is not None:
            del self._processor
            self._processor = None
        gc.collect()
        try:
            import torch  # noqa: PLC0415
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
