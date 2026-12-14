"""Cohere Transcribe 2.0 Mac MLX 引擎（mlx-audio 路徑，spec §5.2）。

模型：``nativ-community/cohere-transcribe-2.0-bf16``（bf16，無量化）。
特性：
- **不支援**詞彙偏置（``supports_biasing = False``；``generate()`` 無 prompt 參數）。
- 原生字元級時間戳記（CJK 每字元一筆，Latin 子詞級，精度約 80 ms）。
- 重型 import（mlx_audio）延遲在 ``load()`` 內；``release()`` 以 ``mx.metal.clear_cache()`` 釋放 MLX 記憶體。

M0 實測（docs/notes/2026-12-10-m0-mac-engine-findings.md §1.2）：
- 轉錄速度：0.22 s / 15 s 音訊（已快取）。
- 峰值 MLX 記憶體：4.4 GB。
- 為 ``timing_engine`` 推薦選項（速度最快、有字元級時間戳記）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pipeline.engines.base import EnginePrompt, EngineResult, SegmentAudio

if TYPE_CHECKING:
    pass

#: 預設模型 ID（HuggingFace）
DEFAULT_MODEL_ID = "nativ-community/cohere-transcribe-2.0-bf16"


class CohereMacEngine:
    """Cohere Transcribe 2.0 Mac MLX ASR 引擎。

    Args:
        model_id: HuggingFace 模型 ID，預設為 nativ-community/cohere-transcribe-2.0-bf16。
    """

    name: str = "cohere"
    supports_biasing: bool = False
    supports_word_timestamps: bool = True  # 字元級（CJK）/ 子詞級（Latin）

    def __init__(self, model_id: str = DEFAULT_MODEL_ID) -> None:
        self._model_id = model_id
        self._model: Any = None

    def load(self) -> None:
        """載入 Cohere Transcribe 2.0 MLX 模型（延遲 import mlx_audio）。"""
        import gc  # noqa: PLC0415

        gc.collect()
        try:
            import mlx.core as mx  # noqa: PLC0415
            mx.metal.clear_cache()
        except (ImportError, AttributeError):
            pass

        from mlx_audio.stt.utils import load_model  # noqa: PLC0415
        self._model = load_model(self._model_id)

    def transcribe(
        self,
        segments: list[SegmentAudio],
        prompt: EnginePrompt | None,
        language: str | None,
    ) -> list[EngineResult]:
        """對所有 Segment 進行轉錄（cohere 不使用 prompt）。

        ``result.segments[i]["words"]`` 是字元級時間戳記：
        ``[{"word": char, "text": char, "start": float, "end": float}, ...]``
        """
        from pipeline.models import WordToken  # noqa: PLC0415

        cleaned = language.strip() if isinstance(language, str) else ""
        lang = "zh" if (not cleaned or cleaned.lower() == "auto") else cleaned

        results: list[EngineResult] = []
        generate_kwargs: dict[str, Any] = {
            "word_timestamps": True,
            "language": lang,
        }

        for seg in segments:
            try:
                result = self._model.generate(seg.wav_path, **generate_kwargs)
                # 取全段文字
                text: str | None = None
                word_tokens: list[WordToken] | None = None

                # 段落文字：STTOutput 物件（mlx-audio）
                if hasattr(result, "text"):
                    text = (result.text or "").strip() or None
                elif hasattr(result, "segments"):
                    # 若回傳 dict-like
                    text = "".join(
                        s.get("text", "") if isinstance(s, dict) else getattr(s, "text", "")
                        for s in result.segments
                    ).strip() or None

                # 字元級時間戳記：從 segments[i]["words"] 取
                raw_words: list[Any] = []
                if hasattr(result, "segments"):
                    for s in result.segments:
                        if isinstance(s, dict):
                            raw_words.extend(s.get("words", []))
                        else:
                            raw_words.extend(getattr(s, "words", []) or [])

                if raw_words:
                    word_tokens = [
                        WordToken(
                            word=w.get("word", w.get("text", "")) if isinstance(w, dict) else getattr(w, "word", getattr(w, "text", "")),
                            start=float(w.get("start", 0.0) if isinstance(w, dict) else getattr(w, "start", 0.0)),
                            end=float(w.get("end", 0.0) if isinstance(w, dict) else getattr(w, "end", 0.0)),
                        )
                        for w in raw_words
                        if isinstance(w, dict) or hasattr(w, "word")
                    ]
                    if not word_tokens:
                        word_tokens = None

                results.append(EngineResult(segment_id=seg.segment_id, text=text, words=word_tokens, error=None))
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
