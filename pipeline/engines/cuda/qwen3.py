"""Qwen3-ASR CUDA 引擎（transformers AutoModelForSpeechSeq2Seq，spec §5.2）。

模型：``Qwen/Qwen3-ASR-1.7B``（transformers）。
特性：
- 支援詞彙偏置（``supports_biasing = True``）：context 作為 system 訊息（HF chat template）。
- 不支援 word-level timestamps（words=None）。
- 重型 import 延遲在 ``load()`` 內。
- ``release()`` 釋放 GPU 記憶體。

注意：Qwen3-ASR 使用 AutoModelForSpeechSeq2Seq + processor（與 Whisper 路徑類似）。
context 透過 chat template system message 注入（依 HF 文件）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID
DEFAULT_MODEL_ID = "Qwen/Qwen3-ASR-1.7B"


class Qwen3CudaEngine:
    """Qwen3-ASR CUDA ASR 引擎（transformers）。

    context 透過 HF chat template 中的 system message 注入。

    Args:
        model_id: HuggingFace 模型 ID，預設為 Qwen/Qwen3-ASR-1.7B。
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
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor  # noqa: PLC0415

        from pipeline.engines.cuda._gpu_profile import get_gpu_profile  # noqa: PLC0415

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        self._profile = get_gpu_profile()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        torch_dtype = self._profile.dtype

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
        """對所有 Segment 進行轉錄。

        context 透過 HF chat template 以 system message 形式注入。
        """
        import torch  # noqa: PLC0415

        device = next(self._model.parameters()).device
        torch_dtype = self._profile.dtype

        # 組裝 system message（若有 prompt）
        system_text = prompt.text if (prompt is not None and prompt.text is not None) else None

        results: list[EngineResult] = []
        for seg in segments:
            try:
                import soundfile as sf  # noqa: PLC0415
                audio_arr, sr = sf.read(seg.wav_path, dtype="float32")
                if audio_arr.ndim > 1:
                    audio_arr = audio_arr.mean(axis=1)

                # 組裝 chat messages（依 Qwen3-ASR HF 文件格式）
                messages: list[dict[str, Any]] = []
                if system_text:
                    messages.append({"role": "system", "content": system_text})

                # 語言指令（依 HF 範例，附加到 user 訊息）
                lang_note = f"請以{language}轉錄。" if language else ""
                messages.append({"role": "user", "content": lang_note or "請轉錄以下音訊。"})

                # 準備輸入（使用 processor 的 audio input 路徑）
                inputs = self._processor(
                    audio_arr,
                    sampling_rate=sr,
                    return_tensors="pt",
                )
                input_features = inputs.input_features.to(device, dtype=torch_dtype)

                # 嘗試套用 chat template（若 processor 支援）
                generate_kwargs: dict[str, Any] = {}
                try:
                    text_input = self._processor.tokenizer.apply_chat_template(
                        messages,
                        tokenize=False,
                        add_generation_prompt=True,
                    )
                    text_ids = self._processor.tokenizer(
                        text_input, return_tensors="pt"
                    ).input_ids.to(device)
                    generate_kwargs["decoder_input_ids"] = text_ids
                except Exception:  # noqa: BLE001
                    pass  # 不支援時直接略過 context

                with torch.inference_mode():
                    predicted_ids = self._model.generate(
                        input_features,
                        max_new_tokens=512,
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
