"""Qwen3-ASR Mac MLX 引擎（qwen3-asr-mlx 路徑，spec §5.2）。

模型：``mlx-community/Qwen3-ASR-1.7B-bf16``（bf16，無量化）。
特性：
- 支援詞彙偏置（``supports_biasing = True``）：``context=`` 作為 system 訊息。
- **不支援**單字時間戳記（``TranscriptionResult`` 只有 ``text``、``language``、``duration``）。
- 輸出簡體中文，``ensemble._postprocess`` 會套用 OpenCC 繁體化。
- 重型 import（qwen3_asr_mlx）延遲在 ``load()`` 內；
  ``release()`` 刪除模型並清除 MLX 快取。

M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §1.4）：
- 轉錄速度：0.5 s / 20 s 音訊（已快取）。
- 峰值 MLX 記憶體：5.3 GB。
- context 對 3/4 術語有效（「數發部」同音混淆無法修正）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID（HuggingFace）
DEFAULT_MODEL_ID = "mlx-community/Qwen3-ASR-1.7B-bf16"

#: 預設 context（system 訊息）
DEFAULT_CONTEXT = (
    "請將此音訊逐字轉錄為繁體中文。"
    "若聽見同音專有名詞，請優先參考：資安署、數發部、共契、GCB、ISMS、VANS。"
)


class Qwen3MacEngine:
    """Qwen3-ASR Mac MLX ASR 引擎（qwen3-asr-mlx）。

    Args:
        model_id: HuggingFace 模型 ID，預設為 mlx-community/Qwen3-ASR-1.7B-bf16。
        context:  覆蓋預設 system context（None 時使用 DEFAULT_CONTEXT）。
    """

    name: str = "qwen3"
    supports_biasing: bool = True
    supports_word_timestamps: bool = False  # TranscriptionResult 無 word-level timestamps

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        context: str | None = None,
    ) -> None:
        self._model_id = model_id
        self._context = context
        self._model: Any = None

    def load(self) -> None:
        """載入 Qwen3-ASR MLX 模型（延遲 import qwen3_asr_mlx）。"""
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass

        from qwen3_asr_mlx import Qwen3ASR  # noqa: PLC0415
        self._model = Qwen3ASR.from_pretrained(self._model_id)
        self._model.warm_up()

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄，透過 ``context=`` 注入詞彙偏置。"""
        # 決定 context：EnginePrompt > 建構子覆蓋 > DEFAULT_CONTEXT
        if prompt is not None and prompt.text is not None:
            context: str | None = prompt.text
        elif self._context is not None:
            context = self._context
        else:
            context = DEFAULT_CONTEXT

        cleaned = language.strip() if isinstance(language, str) else ""
        lang: str | None = None if (not cleaned or cleaned.lower() == "auto") else cleaned

        results: list[EngineResult] = []
        for seg in segments:
            try:
                result = self._model.transcribe(
                    seg.wav_path,
                    language=lang,
                    context=context,
                )
                # TranscriptionResult.text（str）
                text: str | None = None
                if hasattr(result, "text"):
                    text = (result.text or "").strip() or None
                elif isinstance(result, dict):
                    text = (result.get("text", "") or "").strip() or None

                results.append(EngineResult(segment_id=seg.segment_id, text=text, words=None, error=None))
            except Exception as exc:  # noqa: BLE001
                results.append(EngineResult(segment_id=seg.segment_id, text=None, words=None, error=str(exc)))

        return results

    def release(self) -> None:
        """釋放 MLX 記憶體（del model + gc + mx.metal.clear_cache）。"""
        import gc  # noqa: PLC0415

        if self._model is not None:
            del self._model
            self._model = None
        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass
