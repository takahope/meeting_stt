"""Breeze-ASR-25 CUDA 引擎（transformers Whisper 路徑，spec §5.2）。

模型：``MediaTek-Research/Breeze-ASR-25``（transformers WhisperForConditionalGeneration）。
特性：
- 支援詞彙偏置（``supports_biasing = True``）：透過 ``prompt_ids`` 注入 initial_prompt。
- word_timestamps 在 transformers Breeze 路徑**無效**（M0 §1.3 路徑 B），words=None。
- 重型 import 延遲在 ``load()`` 內。
- ``release()`` 釋放 GPU 記憶體。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID
DEFAULT_MODEL_ID = "MediaTek-Research/Breeze-ASR-25"


class BreezeCudaEngine:
    """Breeze-ASR-25 CUDA ASR 引擎（transformers）。

    Args:
        model_id: HuggingFace 模型 ID，預設為 MediaTek-Research/Breeze-ASR-25。
    """

    name: str = "breeze"
    supports_biasing: bool = True
    supports_word_timestamps: bool = False  # transformers Breeze 路徑無 word-level timestamps

    def __init__(self, model_id: str = DEFAULT_MODEL_ID) -> None:
        self._model_id = model_id
        self._model: Any = None
        self._processor: Any = None
        self._profile: Any = None

    def load(self) -> None:
        """載入 Breeze-ASR-25 模型（延遲 import torch/transformers）。"""
        import gc  # noqa: PLC0415

        import torch  # noqa: PLC0415
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor  # noqa: PLC0415

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        self._profile = get_gpu_profile()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        torch_dtype = self._profile.breeze_dtype  # Breeze 使用 float16

        self._model = AutoModelForSpeechSeq2Seq.from_pretrained(
            self._model_id,
            dtype=torch_dtype,
            low_cpu_mem_usage=True,
        )
        self._model.to(device)
        self._processor = AutoProcessor.from_pretrained(self._model_id)

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄，透過 prompt_ids 注入 initial_prompt。"""
        import torch  # noqa: PLC0415

        device = next(self._model.parameters()).device
        torch_dtype = self._profile.breeze_dtype

        # 編譯 prompt_ids（initial_prompt）
        prompt_ids: Any = None
        if prompt is not None and prompt.text is not None:
            try:
                prompt_ids = self._processor.get_prompt_ids(
                    prompt.text, return_tensors="pt"
                ).to(device)
            except Exception:  # noqa: BLE001
                prompt_ids = None

        # 語言設定
        forced_decoder_ids = None
        if language:
            try:
                forced_decoder_ids = self._processor.get_decoder_prompt_ids(
                    language=language, task="transcribe"
                )
            except Exception:  # noqa: BLE001
                forced_decoder_ids = None

        results: list[EngineResult] = []
        for seg in segments:
            try:
                # 讀取音訊
                import soundfile as sf  # noqa: PLC0415
                audio_arr, sr = sf.read(seg.wav_path, dtype="float32")
                if audio_arr.ndim > 1:
                    audio_arr = audio_arr.mean(axis=1)

                inputs = self._processor(
                    audio_arr,
                    sampling_rate=sr,
                    return_tensors="pt",
                )
                input_features = inputs.input_features.to(device, dtype=torch_dtype)

                generate_kwargs: dict[str, Any] = {}
                if prompt_ids is not None:
                    generate_kwargs["prompt_ids"] = prompt_ids
                if forced_decoder_ids is not None:
                    generate_kwargs["forced_decoder_ids"] = forced_decoder_ids

                with torch.inference_mode():
                    predicted_ids = self._model.generate(
                        input_features,
                        **generate_kwargs,
                    )

                transcription = self._processor.batch_decode(
                    predicted_ids, skip_special_tokens=True
                )
                text = (transcription[0] if transcription else "").strip() or None
                results.append(
                    EngineResult(segment_id=seg.segment_id, text=text, words=None, error=None)
                )
            except Exception as exc:  # noqa: BLE001
                results.append(
                    EngineResult(segment_id=seg.segment_id, text=None, words=None, error=str(exc))
                )

        return results

    def release(self) -> None:
        """釋放 GPU 記憶體。"""
        import gc  # noqa: PLC0415

        if self._model is not None:
            del self._model
            self._model = None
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
